"""What a reader needs to explain a cache miss (docs/design/llm-cache-diagnostics.md).

Three facts per request, recorded and nothing judged:

- whether the tool definitions changed (D1–D4): a digest over the whole
  definitions, the same one in the replay event and in ``agentao.log``;
- which model the provider served (D5): read wherever a wire states it, and
  ``None`` when it states none;
- whether each cache count was stated (D6): a stated 0 is a miss, an unstated
  count is not.

The wire tests use the real SDKs with only the socket replaced.
"""

from __future__ import annotations

import json
import logging
from types import SimpleNamespace
from typing import Any, Dict, List
from unittest.mock import MagicMock

import httpx
import openai
import pytest
from rich.console import Console

from agentao.cli.replay_render import _summarize_replay_event
from agentao.cli.replay_render._views import _render_replay_raw
from agentao.llm._stream_response import _StreamAccumulator, served_model
from agentao.llm._tool_digest import tool_schema_digest
from agentao.llm._usage import cache_token_counts, cache_token_reports
from agentao.llm.client import LLMClient
from agentao.runtime.llm_call import run_llm_call
from agentao.transport import EventType
from tests.support import anthropic_wire as aw
from tests.support import openai_responses_wire as rw


def _tool(name: str, param: str = "query", description: str = "Search.") -> Dict[str, Any]:
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": {param: {"type": "string"}}},
    }}


def _logger(records: List[str]) -> logging.Logger:
    class _Collect(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            records.append(record.getMessage())

    logger = logging.getLogger(f"test_llm_cache_diagnostics.{id(records)}")
    logger.propagate = False
    logger.setLevel(logging.INFO)
    logger.handlers[:] = [_Collect()]
    return logger


# -- Chat Completions over a scripted socket -----------------------------------


def _chunk(model: Any = None, **body: Any) -> str:
    base: Dict[str, Any] = {"id": "c1", "object": "chat.completion.chunk", "created": 0}
    if model is not None:
        base["model"] = model
    return f"data: {json.dumps({**base, **body})}\n\n"


def _chat_sse(*, text_model: Any = None, usage_model: Any = None,
              usage: Any = None) -> bytes:
    """One answer, then the usage-only chunk (no ``choices``) the stream ends on."""
    sse = _chunk(text_model, choices=[{"index": 0, "delta": {"role": "assistant",
                                                              "content": "ok"},
                                       "finish_reason": None}])
    sse += _chunk(text_model, choices=[{"index": 0, "delta": {}, "finish_reason": "stop"}])
    sse += _chunk(usage_model, choices=[], usage=usage or {
        "prompt_tokens": 10, "completion_tokens": 1, "total_tokens": 11,
    })
    return (sse + "data: [DONE]\n\n").encode()


def _chat_llm(*responses: bytes, records: List[str] | None = None,
              bodies: List[Dict[str, Any]] | None = None, **kwargs: Any) -> LLMClient:
    llm = LLMClient(api_key="k", base_url="http://wire.test/v1", model="gpt-test",
                    log_file=None, logger=_logger(records if records is not None else []),
                    **kwargs)
    queue = list(responses)

    def handler(request: httpx.Request) -> httpx.Response:
        if bodies is not None:
            bodies.append(json.loads(request.content))
        return httpx.Response(200, headers={"content-type": "text/event-stream"},
                              content=queue.pop(0))

    llm.client = openai.OpenAI(
        api_key="k", base_url="http://wire.test/v1", max_retries=0,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    return llm


def _agent(llm: Any) -> SimpleNamespace:
    events: List[Any] = []
    return SimpleNamespace(
        llm=llm, replay_manager=None,
        transport=SimpleNamespace(emit=events.append), events=events,
    )


def _payload(agent: SimpleNamespace, kind: EventType) -> Dict[str, Any]:
    return [e.data for e in agent.events if e.type == kind][-1]


HELLO = [{"role": "system", "content": "sys"}, {"role": "user", "content": "hi"}]


# -- D1: the digest -----------------------------------------------------------


def test_the_digest_covers_parameters_descriptions_and_order():
    a, b = _tool("search"), _tool("fetch")
    base = tool_schema_digest([a, b])
    assert tool_schema_digest([a, b]) == base
    assert len(base) == 16
    assert tool_schema_digest([_tool("search", param="keywords"), b]) != base
    assert tool_schema_digest([_tool("search", description="Find."), b]) != base
    assert tool_schema_digest([b, a]) != base
    assert tool_schema_digest(None) == tool_schema_digest([])


def test_a_parameter_rename_moves_the_schema_digest_and_not_tools_hash():
    llm = _chat_llm(_chat_sse(), _chat_sse())
    agent = _agent(llm)
    run_llm_call(agent, HELLO, [_tool("mcp_demo_search", param="query")])
    first = _payload(agent, EventType.LLM_CALL_STARTED)
    run_llm_call(agent, HELLO, [_tool("mcp_demo_search", param="keywords")])
    second = _payload(agent, EventType.LLM_CALL_STARTED)
    assert first["tools_hash"] == second["tools_hash"]
    assert first["tools_schema_hash"] != second["tools_schema_hash"]
    assert first["api_format"] == "openai-completions"


# -- D2: one input for both readers -------------------------------------------


def test_the_log_digests_the_list_the_event_digests_while_the_body_keeps_its_markers():
    records: List[str] = []
    bodies: List[Dict[str, Any]] = []
    llm = _chat_llm(_chat_sse(), records=records, bodies=bodies, prompt_cache="anthropic")
    agent = _agent(llm)
    agent._llm_request_tail_count = 0
    tools = [_tool("search"), _tool("fetch")]
    run_llm_call(agent, HELLO, tools)

    digest = _payload(agent, EventType.LLM_CALL_STARTED)["tools_schema_hash"]
    assert digest == tool_schema_digest(tools)
    assert f"Tools (2 available, changed, {digest}): search, fetch" in records
    # Only the log view changed: the request still carries the breakpoint.
    assert any("cache_control" in t for t in bodies[0]["tools"])
    assert all("cache_control" not in t for t in tools)


# -- D4: the tools line --------------------------------------------------------


def _tools_lines(records: List[str]) -> List[str]:
    return [r for r in records if r.startswith("Tools (")]


def test_the_tools_line_says_changed_or_unchanged_and_a_rename_is_a_change():
    records: List[str] = []
    llm = _chat_llm(records=records)
    a = [_tool("search")]
    renamed = [_tool("search", param="keywords")]
    for i, tools in enumerate((a, a, renamed)):
        llm._log_request(f"req_{i}", {"model": "m", "messages": [], "tools": tools})
    lines = _tools_lines(records)
    assert lines[0] == f"Tools (1 available, changed, {tool_schema_digest(a)}): search"
    assert lines[1] == "Tools (1 available, unchanged)"
    assert lines[2] == f"Tools (1 available, changed, {tool_schema_digest(renamed)}): search"


def test_a_list_that_goes_empty_and_back_is_a_change_each_time():
    records: List[str] = []
    llm = _chat_llm(records=records)
    a = [_tool("search")]
    for i, tools in enumerate((a, [], a)):
        kwargs: Dict[str, Any] = {"model": "m", "messages": []}
        if tools:
            kwargs["tools"] = tools
        llm._log_request(f"req_{i}", kwargs)
    assert [line.split(")")[0] for line in _tools_lines(records)] == [
        "Tools (1 available, changed, " + tool_schema_digest(a),
        "Tools (0 available, changed, " + tool_schema_digest([]),
        "Tools (1 available, changed, " + tool_schema_digest(a),
    ]


def test_an_empty_list_that_stays_empty_logs_no_tools_line():
    records: List[str] = []
    llm = _chat_llm(records=records)
    llm._log_request("req_1", {"model": "m", "messages": []})
    assert _tools_lines(records) == []


def test_a_side_call_does_not_move_the_turns_tool_state():
    records: List[str] = []
    llm = _chat_llm(records=records)
    a = [_tool("search")]
    llm._log_request("req_1", {"model": "m", "messages": [], "tools": a})
    llm._log_request("req_2", {"model": "m", "messages": [], "tools": [_tool("x")]},
                     channel="side")
    llm._log_request("req_3", {"model": "m", "messages": [], "tools": a})
    assert _tools_lines(records)[-1] == "Tools (1 available, unchanged)"


# -- D5: the served model ------------------------------------------------------


def test_chat_reads_a_model_named_only_on_the_usage_only_chunk():
    llm = _chat_llm(_chat_sse(usage_model="served"))
    response = llm.chat_stream(messages=HELLO)
    assert response.model == "served"
    assert served_model(response) == "served"


def test_chat_takes_the_last_model_named():
    llm = _chat_llm(_chat_sse(text_model="early", usage_model="served"))
    assert served_model(llm.chat_stream(messages=HELLO)) == "served"


def test_a_model_never_named_is_none_and_the_log_marks_the_fallback():
    records: List[str] = []
    llm = _chat_llm(_chat_sse(), records=records)
    response = llm.chat_stream(messages=HELLO)
    # The response object keeps its fallback for other readers.
    assert response.model == "gpt-test"
    assert served_model(response) is None
    assert "Model: gpt-test (fallback)" in records


def test_a_named_model_is_logged_without_the_fallback_mark():
    records: List[str] = []
    llm = _chat_llm(_chat_sse(text_model="served"), records=records)
    llm.chat_stream(messages=HELLO)
    block = records[records.index("[req_1] LLM RESPONSE"):]
    assert "Model: served" in block


def _responses_llm(body: bytes) -> LLMClient:
    llm = LLMClient(api_key="k", base_url="http://wire.test/v1", model="m",
                    api_format="openai-responses", log_file=None,
                    logger=logging.getLogger("test.cache_diag.responses"))
    rw.attach(llm, rw.Wire(body))
    return llm


def _responses_sse(events: List[Dict[str, Any]]) -> bytes:
    return b"".join(
        f"event: {e['type']}\ndata: {json.dumps(e)}\n\n".encode() for e in events
    )


def _validated_then(edit, *parts: Any) -> bytes:
    """Each event validated by the SDK's own union, then ``edit`` applied:
    the deviation the test scripts is the only one the fixture carries."""
    flat: List[Dict[str, Any]] = []
    for part in parts:
        flat.extend(part if isinstance(part, list) else [part])
    events = rw.validated(flat)
    edit(events)
    return _responses_sse(events)


def _without_created_model(events: List[Dict[str, Any]]) -> None:
    del events[0]["response"]["model"]


def test_responses_reads_a_model_named_only_on_the_terminal_event():
    body = _validated_then(
        _without_created_model,
        rw.created(), rw.text_events(0, "ok"),
        rw.completed([rw.message_item("ok")], model="served"),
    )
    response = _responses_llm(body).chat_stream(messages=HELLO)
    assert response.model == "served"
    assert served_model(response) == "served"


def test_responses_takes_the_terminal_model_over_the_created_one():
    body = rw.stream_of(
        rw.created(model="early"), rw.text_events(0, "ok"),
        rw.completed([rw.message_item("ok")], model="served"),
    )
    assert served_model(_responses_llm(body).chat_stream(messages=HELLO)) == "served"


def test_responses_with_no_model_anywhere_reads_none():
    def edit(events):
        del events[0]["response"]["model"]
        del events[-1]["response"]["model"]

    body = _validated_then(edit, rw.created(), rw.text_events(0, "ok"),
                           rw.completed([rw.message_item("ok")]))
    response = _responses_llm(body).chat_stream(messages=HELLO)
    assert response.model == "m"
    assert served_model(response) is None


def _anthropic_llm(body: bytes) -> LLMClient:
    llm = LLMClient(api_key="k", base_url="https://api.example.test", model="claude-m",
                    api_format="anthropic-messages", log_file=None,
                    logger=logging.getLogger("test.cache_diag.anthropic"))
    aw.attach(llm, aw.Wire(body))
    return llm


def test_anthropic_reads_the_model_from_message_start():
    body = aw.stream_of(aw.message_start(model="claude-served"), aw.text_block(0, "ok"),
                        aw.message_end())
    assert served_model(_anthropic_llm(body).chat_stream(messages=HELLO)) == "claude-served"


def test_an_empty_build_reports_no_model():
    """The cancel exits build an empty accumulator: no model was named."""
    assert served_model(_StreamAccumulator("m").build()) is None


@pytest.mark.parametrize("response, expected", [
    (SimpleNamespace(model="gpt-real"), "gpt-real"),       # a real ChatCompletion
    (SimpleNamespace(model=""), None),
    (SimpleNamespace(model=None), None),
    (MagicMock(), None),                                    # answers any attribute
    (SimpleNamespace(model="x", response_model_reported=False), None),
    (SimpleNamespace(model="x", response_model_reported=True), "x"),
])
def test_served_model_reads_any_response_shape(response, expected):
    assert served_model(response) == expected


# -- D6: was each cache count stated? -------------------------------------------


@pytest.mark.parametrize("fields, reports", [
    ({}, (False, False)),
    ({"cache_read_input_tokens": 0}, (True, False)),
    ({"cache_creation_input_tokens": 0}, (False, True)),
    ({"cache_read_input_tokens": 0, "cache_creation_input_tokens": 0}, (True, True)),
    ({"cache_read_input_tokens": 80, "cache_creation_input_tokens": 20}, (True, True)),
])
def test_anthropic_tells_an_unstated_count_from_a_stated_zero(fields, reports):
    body = aw.stream_of(aw.message_start(**fields), aw.text_block(0, "ok"), aw.message_end())
    usage = _anthropic_llm(body).chat_stream(messages=HELLO).usage
    assert cache_token_reports(usage) == reports
    if not fields.get("cache_read_input_tokens"):
        assert cache_token_counts(usage) == (0, 0)


@pytest.mark.parametrize("drop, reports", [
    (("cached_tokens", "cache_write_tokens"), (False, False)),
    (("cache_write_tokens",), (True, False)),
    (("cached_tokens",), (False, True)),
    ((), (True, True)),
])
def test_responses_tells_an_unstated_count_from_a_stated_zero(drop, reports):
    def edit(events):
        details = events[-1]["response"]["usage"]["input_tokens_details"]
        for key in drop:
            del details[key]

    body = _validated_then(edit, rw.created(), rw.text_events(0, "ok"),
                           rw.completed([rw.message_item("ok")]))
    usage = _responses_llm(body).chat_stream(messages=HELLO).usage
    assert cache_token_reports(usage) == reports
    assert cache_token_counts(usage) == (0, 0)


@pytest.mark.parametrize("details, reports", [
    (None, (False, False)),
    ({"cached_tokens": 0}, (True, False)),
    ({"cache_write_tokens": 0}, (False, True)),
    ({"cached_tokens": 0, "cache_write_tokens": 0}, (True, True)),
    ({"cached_tokens": 80}, (True, False)),
])
def test_chat_tells_an_unstated_count_from_a_stated_zero(details, reports):
    usage: Dict[str, Any] = {"prompt_tokens": 100, "completion_tokens": 1, "total_tokens": 101}
    if details is not None:
        usage["prompt_tokens_details"] = details
    response = _chat_llm(_chat_sse(usage=usage)).chat_stream(messages=HELLO)
    assert cache_token_reports(response.usage) == reports


@pytest.mark.parametrize("value", [True, False, "42", -1, 1.0, None])
def test_a_value_that_is_not_a_count_is_not_reported(value):
    """The real SDK coerces such values before an adapter sees them (openai
    turns ``true`` into ``1``), so they are tested here, not on a wire."""
    assert cache_token_reports(SimpleNamespace(cache_read_input_tokens=value)) == (False, False)
    nested = SimpleNamespace(prompt_tokens_details=SimpleNamespace(
        cached_tokens=value, cache_write_tokens=value))
    assert cache_token_reports(nested) == (False, False)


def test_the_flags_an_adapter_recorded_win_and_must_be_real_bools():
    usage = SimpleNamespace(cache_read_input_tokens=0, cache_creation_input_tokens=0,
                            cache_read_tokens_reported=False,
                            cache_creation_tokens_reported=True)
    assert cache_token_reports(usage) == (False, True)
    assert cache_token_reports(MagicMock()) == (False, False)


def test_the_log_says_not_reported_for_an_unstated_count_and_0_for_a_stated_one():
    records: List[str] = []
    usage = {"prompt_tokens": 100, "completion_tokens": 1, "total_tokens": 101,
             "prompt_tokens_details": {"cached_tokens": 0}}
    _chat_llm(_chat_sse(usage=usage), records=records).chat_stream(messages=HELLO)
    assert "  Cache Read Tokens: 0" in records
    assert "  Cache Creation Tokens: not reported" in records


# -- LLM_CALL_COMPLETED ----------------------------------------------------------


def test_the_completed_event_carries_the_served_model_and_both_flags():
    usage = {"prompt_tokens": 100, "completion_tokens": 1, "total_tokens": 101,
             "prompt_tokens_details": {"cached_tokens": 0}}
    agent = _agent(_chat_llm(_chat_sse(usage_model="served", usage=usage)))
    run_llm_call(agent, HELLO, [])
    done = _payload(agent, EventType.LLM_CALL_COMPLETED)
    assert done["response_model"] == "served"
    assert done["cache_read_tokens"] == 0 and done["cache_read_tokens_reported"] is True
    assert done["cache_creation_tokens_reported"] is False


def test_the_completed_event_says_none_when_no_model_was_named():
    agent = _agent(_chat_llm(_chat_sse()))
    run_llm_call(agent, HELLO, [])
    assert _payload(agent, EventType.LLM_CALL_COMPLETED)["response_model"] is None


def test_a_failed_call_carries_the_new_fields_as_none():
    llm = MagicMock()
    llm.chat_stream.side_effect = RuntimeError("boom")
    agent = _agent(llm)
    with pytest.raises(RuntimeError):
        run_llm_call(agent, HELLO, [])
    done = _payload(agent, EventType.LLM_CALL_COMPLETED)
    for key in ("response_model", "cache_read_tokens_reported",
                "cache_creation_tokens_reported"):
        assert done[key] is None
    # A mock answers ``api_format`` with a mock: not a wire, so None.
    assert _payload(agent, EventType.LLM_CALL_STARTED)["api_format"] is None


# -- D9: replay rendering ----------------------------------------------------------


def _completed(**payload: Any) -> str:
    base = {"status": "ok", "finish_reason": "stop", "duration_ms": 5,
            "prompt_tokens": 100, "completion_tokens": 1}
    return _summarize_replay_event({"kind": "llm_call_completed",
                                    "payload": {**base, **payload}})


def test_a_reported_zero_shows_and_an_unreported_count_does_not():
    line = _completed(cache_read_tokens=0, cache_read_tokens_reported=True,
                      cache_creation_tokens=0, cache_creation_tokens_reported=False)
    assert "cached=0" in line
    assert "cache-write" not in line


def test_an_old_replay_shows_a_count_only_when_it_is_not_zero():
    assert "cached" not in _completed(cache_read_tokens=0, cache_creation_tokens=0)
    assert "cached=80" in _completed(cache_read_tokens=80, cache_creation_tokens=0)


def test_the_served_model_shows_when_named():
    assert "model=served-v2" in _completed(response_model="served-v2")
    assert "model=" not in _completed(response_model=None)


def _started(seq: int, parent: Any = None, **payload: Any) -> Dict[str, Any]:
    return {"seq": seq, "kind": "llm_call_started", "ts": "", "turn_id": "t1",
            "parent_turn_id": parent,
            "payload": {"attempt": seq, "model": "m", "n_messages": 1,
                        "tool_count": 1, **payload}}


def _raw(events: List[Dict[str, Any]]) -> str:
    console = Console(record=True, width=200)
    _render_replay_raw(events, SimpleNamespace(full_id="r"), console)
    return console.export_text()


def test_the_raw_view_marks_what_changed_since_the_previous_started_call():
    out = _raw([
        _started(1, system_prompt_hash="s1", tools_schema_hash="t1", api_format="a"),
        _started(2, system_prompt_hash="s1", tools_schema_hash="t2", api_format="a"),
        _started(3, system_prompt_hash="s2", tools_schema_hash="t2", api_format="b"),
        _started(4, system_prompt_hash="s2", tools_schema_hash="t2", api_format="b"),
    ])
    lines = [line for line in out.splitlines() if "attempt=" in line]
    assert "Δ" not in lines[0]
    assert "Δtools" in lines[1] and "Δsystem" not in lines[1]
    assert "Δsystem" in lines[2] and "Δwire" in lines[2] and "Δtools" not in lines[2]
    assert "Δ" not in lines[3]


def test_an_old_replay_marks_a_system_change_and_nothing_it_did_not_record():
    """``system_prompt_hash`` was always recorded; the other two fields are new."""
    out = _raw([_started(1, system_prompt_hash="s1"), _started(2, system_prompt_hash="s2"),
                _started(3, system_prompt_hash="s2", tools_schema_hash="t9")])
    lines = [line for line in out.splitlines() if "attempt=" in line]
    assert "Δsystem" in lines[1]
    assert "Δtools" not in out and "Δwire" not in out


def test_a_sub_agents_calls_are_compared_with_its_own():
    out = _raw([
        _started(1, system_prompt_hash="parent"),
        _started(2, parent="p1", system_prompt_hash="child"),
        _started(3, system_prompt_hash="parent"),
    ])
    assert "Δ" not in out


def test_sibling_sub_agents_of_one_parent_turn_are_not_compared():
    """Two sub-agents of one parent turn share ``parent_turn_id``; each has its own ``turn_id``."""
    first = _started(1, parent="p1", system_prompt_hash="a", tools_schema_hash="ta")
    second = _started(2, parent="p1", system_prompt_hash="b", tools_schema_hash="tb")
    second["turn_id"] = "t2"
    again = _started(3, parent="p1", system_prompt_hash="a", tools_schema_hash="tb")
    out = _raw([first, second, again])
    lines = [line for line in out.splitlines() if "attempt=" in line]
    assert "Δ" not in lines[1]
    assert "Δtools" in lines[2] and "Δsystem" not in lines[2]


# -- a digest that cannot be taken never stops the request ------------------------


def _deep_schema(depth: int = 5000) -> Dict[str, Any]:
    schema: Dict[str, Any] = {"type": "string"}
    for _ in range(depth):
        schema = {"type": "object", "properties": {"x": schema}}
    return schema


def _cyclic() -> List[Dict[str, Any]]:
    tool = _tool("loop")
    tool["function"]["parameters"]["self"] = tool
    return [tool]


@pytest.mark.parametrize("tools", [
    _cyclic(),                                                    # ValueError
    [{"type": "function", "function": {"name": "t", "parameters": {(1, 2): "x"}}}],  # TypeError
    [{"type": "function", "function": {"name": "deep", "parameters": _deep_schema()}}],
], ids=["cycle", "tuple-key", "too-deep"])
def test_a_list_that_cannot_be_serialized_has_no_digest(tools):
    assert tool_schema_digest(tools) is None


def test_a_deep_schema_still_reaches_the_client_and_the_event_says_no_digest():
    llm = MagicMock()
    llm.chat_stream.return_value = _StreamAccumulator("m").build()
    agent = _agent(llm)
    deep = [{"type": "function", "function": {"name": "deep", "parameters": _deep_schema()}}]
    run_llm_call(agent, HELLO, deep)
    assert llm.chat_stream.called
    assert _payload(agent, EventType.LLM_CALL_STARTED)["tools_schema_hash"] is None


def test_the_log_lists_the_names_and_keeps_its_last_digest_when_none_can_be_taken():
    records: List[str] = []
    llm = _chat_llm(records=records)
    a = [_tool("search")]
    for i, tools in enumerate((a, _cyclic(), a)):
        llm._log_request(f"req_{i}", {"model": "m", "messages": [], "tools": tools})
    lines = _tools_lines(records)
    assert lines[1] == "Tools (1 available, digest unavailable): loop"
    assert lines[2] == "Tools (1 available, unchanged)"


# -- Responses: every event that carries the response names the model -------------


def _whole_response_event(kind: str, status: str, model: str) -> Dict[str, Any]:
    return {"type": kind, "response": rw.response_obj(status=status, model=model)}


@pytest.mark.parametrize("kind, status", [
    ("response.in_progress", "in_progress"),
    ("response.queued", "queued"),
])
def test_responses_reads_a_model_named_only_on_a_progress_event(kind, status):
    def edit(events):
        del events[0]["response"]["model"]
        del events[-1]["response"]["model"]

    body = _validated_then(
        edit, rw.created(), _whole_response_event(kind, status, "seen"),
        rw.text_events(0, "ok"), rw.completed([rw.message_item("ok")]),
    )
    assert served_model(_responses_llm(body).chat_stream(messages=HELLO)) == "seen"


def test_responses_ignores_an_empty_model_after_a_named_one():
    body = rw.stream_of(
        rw.created(model="early"),
        _whole_response_event("response.in_progress", "in_progress", "seen"),
        rw.text_events(0, "ok"), rw.completed([rw.message_item("ok")], model=""),
    )
    assert served_model(_responses_llm(body).chat_stream(messages=HELLO)) == "seen"
