"""MCP tool-result images (docs/design/tool-result-media.md, P2).

An opted-in MCP server's image rides to the model's **next request only**,
attached to the request copy at ``_send``. History, replay, hooks, session files
and logs keep the text result and its note line. These tests run the real chat
loop, ``ToolRunner``, executor, ``run_llm_call`` and ``McpTool``; only the
model's ``chat_stream`` is scripted, and errors are real SDK exceptions.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import struct
import zlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List

import httpx
import openai
import pytest
from mcp import types as mcp_types

from agentao._tool_image import (
    REQUEST_CARRIES_TOOL_IMAGE,
    OMITTED,
    ToolImageSendError,
    _ToolImage,
    attach_tool_image,
    names_image_property,
    safe_error_label,
    says_type_rejected,
    scrub_by_pattern,
    scrub_by_value,
)
from agentao.agent import Agentao
from agentao.llm._openai_responses import ResponsesStreamError, translate_messages
from agentao.mcp.resources import render_call_result, render_call_result_with_image
from agentao.mcp.tool import McpTool
from agentao.tooling.registry import _bind_and_register
from agentao.transport import EventType, NullTransport

pytestmark = pytest.mark.usefixtures("isolated_cwd", "isolated_home")


# ---------------------------------------------------------------------------
# Fixtures: a real PNG, real MCP results, a real tool
# ---------------------------------------------------------------------------

def _png(seed: int = 0) -> bytes:
    """A valid 2×2 PNG whose bytes differ per ``seed``."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(
            ">I", zlib.crc32(kind + data) & 0xFFFFFFFF,
        )
    raw = b"".join(b"\x00" + bytes([seed % 256, 7, 9] * 2) for _ in range(2))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 2, 2, 8, 2, 0, 0, 0))
        + chunk(b"tEXt", b"Comment\x00agentao-marker-" + str(seed).encode() * 40)
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


PNG = _png(1)
PNG_B64 = base64.b64encode(PNG).decode()
PNG2 = _png(2)
PNG2_B64 = base64.b64encode(PNG2).decode()
#: What must never leave the request: a long run of the image's base64.
MARKER = PNG_B64[40:120]
MARKER2 = PNG2_B64[40:120]


def _result(*blocks, is_error=False):
    return mcp_types.CallToolResult(content=list(blocks), isError=is_error)


def _text(text):
    return mcp_types.TextContent(type="text", text=text)


def _image(b64=PNG_B64, mime="image/png"):
    return mcp_types.ImageContent(type="image", data=b64, mimeType=mime)


class _Server:
    """Stands in for ``McpClientManager``: one scripted result per call."""

    def __init__(self, *results, images=True):
        self.results = list(results)
        self.calls = 0
        self.images = images

    def result_fn(self, server, tool, args):
        self.calls += 1
        return self.results.pop(0) if len(self.results) > 1 else self.results[0]

    def images_fn(self, server):
        return self.images


def _mcp_tool(server: _Server, name="shot", *, server_name="cam"):
    definition = mcp_types.Tool(name=name, inputSchema={"type": "object", "properties": {}})
    return McpTool(
        server_name, definition, call_fn=lambda *a: "unused", trusted=True,
        result_fn=server.result_fn, images_fn=server.images_fn,
    )


# ---------------------------------------------------------------------------
# The entry checks and the note line (Q4, Q5)
# ---------------------------------------------------------------------------

def test_an_opted_in_image_gets_a_hash_note_and_is_returned():
    text, image = render_call_result_with_image(
        _result(_text("here"), _image()), images=True,
    )
    digest = hashlib.sha256(PNG).hexdigest()
    assert f"sha256={digest}" in text
    assert text.startswith("here\n[image: image/png, ")
    assert isinstance(image, _ToolImage)
    assert image.data == PNG and image.mime == "image/png" and image.sha256 == digest
    assert PNG_B64[:16] not in text


def test_off_is_exactly_todays_rendering():
    result = _result(_text("here"), _image())
    text, image = render_call_result_with_image(result, images=False)
    assert image is None
    assert text == render_call_result(result)
    assert "sha256" not in text


@pytest.mark.parametrize("block, reason", [
    (_image(b64="!!!notbase64!!!"), "malformed base64"),
    (_image(b64=base64.b64encode(b"%PDF-1.7 not an image").decode()), "not a PNG"),
], ids=["malformed", "unsupported-format"])
def test_a_bad_image_gets_a_reason_and_no_image(block, reason):
    text, image = render_call_result_with_image(_result(block), images=True)
    assert image is None
    assert reason in text and "sha256" not in text


def test_an_image_over_the_limit_is_not_decoded(monkeypatch):
    import agentao.media_limits as limits

    monkeypatch.setattr(limits, "MAX_IMAGE_BYTES", 10)
    calls = []
    monkeypatch.setattr(base64, "b64decode", lambda *a, **k: calls.append(1))
    text, image = render_call_result_with_image(_result(_image()), images=True)
    assert image is None and "over the" in text and calls == []


def test_the_declared_type_is_not_trusted():
    text, image = render_call_result_with_image(_result(_image(mime="image/jpeg")), images=True)
    assert image.mime == "image/png" and "[image: image/png," in text


def test_only_the_first_image_of_a_result_is_a_candidate():
    text, image = render_call_result_with_image(
        _result(_image(PNG_B64), _image(PNG2_B64)), images=True,
    )
    assert image.data == PNG
    assert hashlib.sha256(PNG2).hexdigest() in text  # the second keeps its note


def test_an_error_result_carries_no_image():
    text, image = render_call_result_with_image(_result(_image(), is_error=True), images=True)
    assert image is None and text.startswith("MCP tool error:")


# ---------------------------------------------------------------------------
# The private entry (Q8)
# ---------------------------------------------------------------------------

def test_execute_stays_text_and_the_private_entry_carries_the_image():
    server = _Server(_result(_text("t"), _image()))
    tool = _mcp_tool(server)
    out = tool.execute()
    assert isinstance(out, str) and PNG_B64[:16] not in out and "sha256=" in out
    text, image = tool._execute_for_runtime()
    assert text == out and image.data == PNG
    assert server.calls == 2  # one MCP call per entry, never two


def test_a_server_that_did_not_opt_in_returns_no_image():
    tool = _mcp_tool(_Server(_result(_image()), images=False))
    assert tool._execute_for_runtime()[1] is None
    # Only ``True`` counts.
    tool = _mcp_tool(_Server(_result(_image()), images="yes"))
    assert tool._execute_for_runtime()[1] is None


# ---------------------------------------------------------------------------
# Copy-on-write attach
# ---------------------------------------------------------------------------

def test_attach_copies_on_write_and_needs_a_target():
    image = _ToolImage("image/png", PNG, "h")
    history = [{"role": "tool", "tool_call_id": "a", "content": "text"}]
    sent = attach_tool_image(history, "a", image)
    assert history == [{"role": "tool", "tool_call_id": "a", "content": "text"}]
    assert sent[0]["content"][0] == {"type": "text", "text": "text"}
    assert sent[0]["content"][1]["image_url"]["url"] == f"data:image/png;base64,{PNG_B64}"
    assert attach_tool_image(history, "gone", image) is None


# ---------------------------------------------------------------------------
# The chat loop, end to end
# ---------------------------------------------------------------------------

def _response(content="", calls=None, prompt_tokens=100):
    message = SimpleNamespace(content=content, tool_calls=calls, reasoning_content=None)
    return SimpleNamespace(
        choices=[SimpleNamespace(message=message, finish_reason="tool_calls" if calls else "stop")],
        usage=SimpleNamespace(prompt_tokens=prompt_tokens, completion_tokens=1, total_tokens=11),
        model="test-model",
    )


def _call(name, call_id):
    return SimpleNamespace(id=call_id, type="function",
                           function=SimpleNamespace(name=name, arguments="{}"))


class _Recording(NullTransport):
    def __init__(self):
        super().__init__()
        self.events = []

    def emit(self, event):
        self.events.append(event)


def _agent(*tools, transport=None):
    agent = Agentao(
        working_directory=Path.cwd(), api_key="k",
        base_url="https://test.local/v1", model="m", transport=transport,
    )
    for tool in tools:
        _bind_and_register(agent, tool, origin="mcp")
    return agent


def _script(agent, monkeypatch, *outcomes):
    """Script ``chat_stream``; return the message lists each send carried."""
    queue = list(outcomes)
    sent: List[List[Dict[str, Any]]] = []

    def chat_stream(messages, tools=None, **kwargs):
        sent.append(json.loads(json.dumps(messages)))
        outcome = queue.pop(0)
        if callable(outcome) and not isinstance(outcome, SimpleNamespace):
            outcome = outcome(kwargs)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome

    monkeypatch.setattr(agent.llm, "chat_stream", chat_stream)
    return sent


def _images_in(messages) -> List[str]:
    out = []
    for m in messages:
        if isinstance(m.get("content"), list):
            for p in m["content"]:
                if p.get("type") == "image_url":
                    out.append(p["image_url"]["url"])
    return out


def _openai_error(status, message, code=None, err_type="invalid_request_error", param=None):
    body = {"error": {"message": message, "type": err_type, "param": param, "code": code}}
    req = httpx.Request("POST", "https://test.local/v1/chat/completions")
    cls = {400: openai.BadRequestError, 413: openai.APIStatusError,
           422: openai.UnprocessableEntityError,
           500: openai.InternalServerError}.get(status, openai.APIStatusError)
    return cls(f"Error code: {status} - {body}",
               response=httpx.Response(status, request=req, json=body), body=body)


def _tool_turn(call_ids=("c1",), name="mcp_cam_shot"):
    return _response(calls=[_call(name, cid) for cid in call_ids])


def test_the_image_rides_the_next_request_only(monkeypatch):
    transport = _Recording()
    agent = _agent(_mcp_tool(_Server(_result(_text("shot taken"), _image()))), transport=transport)
    sent = _script(agent, monkeypatch, _tool_turn(), _response("red"), _response("again"))

    assert agent.chat("what colour?") == "red"
    assert _images_in(sent[0]) == []
    assert _images_in(sent[1]) == [f"data:image/png;base64,{PNG_B64}"]
    tool_msg = next(m for m in sent[1] if m.get("role") == "tool")
    assert tool_msg["tool_call_id"] == "c1"
    assert tool_msg["content"][0]["text"].startswith("shot taken\n[image: image/png,")
    # History keeps the text result and its note line.
    history_tool = next(m for m in agent.messages if m.get("role") == "tool")
    assert isinstance(history_tool["content"], str) and "sha256=" in history_tool["content"]

    agent.chat("and now?")
    assert _images_in(sent[2]) == []

    # No event carries the bytes (replay records events).
    assert MARKER not in json.dumps([e.data for e in transport.events], default=str)
    # Nor a saved session.
    from agentao.embedding.sessions import save_session
    path, _ = save_session(agent.messages, "m", project_root=Path.cwd())
    assert MARKER not in Path(path).read_text()


def test_no_attach_when_the_server_did_not_opt_in(monkeypatch):
    agent = _agent(_mcp_tool(_Server(_result(_image()), images=False)))
    sent = _script(agent, monkeypatch, _tool_turn(), _response("x"))
    agent.chat("go")
    assert _images_in(sent[1]) == []
    tool_msg = next(m for m in agent.messages if m.get("role") == "tool")
    assert tool_msg["content"].startswith("[image: image/png,")


def test_two_images_in_a_batch_attach_the_first_in_plan_order(monkeypatch):
    a = _mcp_tool(_Server(_result(_image(PNG_B64))), name="a")
    b = _mcp_tool(_Server(_result(_image(PNG2_B64))), name="b")
    agent = _agent(a, b)
    batch = _response(calls=[_call("mcp_cam_b", "first"), _call("mcp_cam_a", "second")])
    sent = _script(agent, monkeypatch, batch, _response("x"))
    agent.chat("go")
    assert _images_in(sent[1]) == [f"data:image/png;base64,{PNG2_B64}"]
    with_image = [m for m in sent[1] if isinstance(m.get("content"), list)]
    assert [m["tool_call_id"] for m in with_image] == ["first"]


def test_a_request_with_a_tool_image_sets_no_anchor(monkeypatch):
    agent = _agent(_mcp_tool(_Server(_result(_image()))))
    _script(agent, monkeypatch, _tool_turn(), _response("x", prompt_tokens=900))
    agent.chat("go")
    cm = agent.context_manager
    assert cm._api_anchor_msg_count is None and cm._last_api_prompt_tokens is None
    assert cm._last_api_request_tokens == 900


def test_a_text_only_resend_sets_the_anchor(monkeypatch):
    agent = _agent(_mcp_tool(_Server(_result(_image()))))
    _script(agent, monkeypatch, _tool_turn(),
            _openai_error(400, "Invalid content part type: image_url"),
            _response("x", prompt_tokens=900))
    agent.chat("go")
    assert agent.context_manager._api_anchor_msg_count is not None


# --- rejection classes (§6 item 6) -----------------------------------------

LATCHING = {
    "gemini-compat": "Invalid content part type: image_url",
    "tool-role": "image_url is not supported for the tool role",
}
NOT_LATCHING = {
    "webp": "This model does not support WebP images",
    "alpha": "images with alpha channel are not supported",
    "invalid-data": "Invalid image data",
    "too-large": "image too large",
}


@pytest.mark.parametrize("name", sorted(LATCHING))
def test_a_type_rejection_resends_without_the_image_and_latches(name, monkeypatch):
    server = _Server(_result(_image()))
    agent = _agent(_mcp_tool(server))
    sent = _script(agent, monkeypatch, _tool_turn(),
                   _openai_error(400, LATCHING[name], param="messages[2].content[1]"),
                   _response("ok"),
                   _tool_turn(("c2",)), _response("ok2"))
    assert agent.chat("go") == "ok"
    assert _images_in(sent[1]) and not _images_in(sent[2])
    # Latched: the next turn's image is not attached.
    assert agent.chat("again") == "ok2"
    assert not _images_in(sent[4])


@pytest.mark.parametrize("name", sorted(NOT_LATCHING))
def test_a_single_image_limit_resends_and_does_not_latch(name, monkeypatch):
    agent = _agent(_mcp_tool(_Server(_result(_image()))))
    sent = _script(agent, monkeypatch, _tool_turn(),
                   _openai_error(400, NOT_LATCHING[name], param="messages[2].content[1]"),
                   _response("ok"),
                   _tool_turn(("c2",)), _response("ok2"))
    assert agent.chat("go") == "ok"
    assert not _images_in(sent[2])
    agent.chat("again")
    assert _images_in(sent[4])


def test_a_type_rejection_whose_resend_fails_does_not_latch(monkeypatch):
    agent = _agent(_mcp_tool(_Server(_result(_image()))))
    sent = _script(agent, monkeypatch, _tool_turn(),
                   _openai_error(400, LATCHING["gemini-compat"]),
                   _openai_error(500, "upstream down"),
                   _tool_turn(("c2",)), _response("ok"))
    out = agent.chat("go")
    assert out.startswith("[LLM API error:")
    agent.chat("again")
    assert _images_in(sent[4])


def test_a_tool_definition_error_resends_once_and_reports_it(monkeypatch):
    agent = _agent(_mcp_tool(_Server(_result(_image()))))
    schema_error = "Invalid schema for function 'mcp_cam_shot': 'x' is not valid"
    sent = _script(agent, monkeypatch, _tool_turn(),
                   _openai_error(400, schema_error, param="tools[0].function.parameters"),
                   _openai_error(400, schema_error, param="tools[0].function.parameters"))
    out = agent.chat("go")
    assert len(sent) == 3 and not _images_in(sent[2])
    # The reported error is the resend's, from a request with no image.
    assert "Invalid schema" in out
    assert agent._tool_image_latch == set()


# --- capacity errors (§6 item 7) -------------------------------------------

def test_a_context_overflow_drops_the_image_first(monkeypatch):
    agent = _agent(_mcp_tool(_Server(_result(_image()))))
    sent = _script(agent, monkeypatch, _tool_turn(),
                   _openai_error(400, "This model's maximum context length is 8192 tokens. "
                                      "However, your messages resulted in 9000 tokens.",
                                 code="context_length_exceeded"),
                   _response("fits"))
    events = []
    monkeypatch.setattr(agent.compaction_coordinator, "run",
                        lambda *a, **k: events.append(a) or pytest.fail("compacted"))
    assert agent.chat("go") == "fits"
    assert not _images_in(sent[2])
    assert agent.context_manager._observed_limit == 8192
    assert agent._tool_image_latch == set()


@pytest.mark.parametrize("error", [
    _openai_error(413, "Request Entity Too Large"),
    _openai_error(400, "[invalid_request_error] decoded body exceeds 50331648 bytes"),
], ids=["413", "byte-limit-400"])
def test_a_request_too_large_drops_the_image_first(error, monkeypatch):
    agent = _agent(_mcp_tool(_Server(_result(_image()))))
    sent = _script(agent, monkeypatch, _tool_turn(), error, _response("fits"))
    assert agent.chat("go") == "fits"
    assert not _images_in(sent[2]) and agent._tool_image_latch == set()


def test_an_overflow_without_the_image_goes_down_the_ladder_without_it(monkeypatch):
    overflow = lambda: _openai_error(  # noqa: E731
        400, "maximum context length is 8192 tokens", code="context_length_exceeded")
    agent = _agent(_mcp_tool(_Server(_result(_image()))))
    sent = _script(agent, monkeypatch, _tool_turn(), overflow(), overflow(),
                   overflow(), _response("after compaction"))
    agent.chat("go")
    assert all(not _images_in(s) for s in sent[2:])


# --- error echo (§6 item 8) ------------------------------------------------

ECHOES = {
    "data-url": f"bad part data:image/png;base64,{PNG_B64}",
    "source-data": f"messages.2.content.0.content.1.image.source.data: '{PNG_B64}'",
    "fragment-15": f"near '{PNG_B64[30:45]}'",
    "png-head-16": f"bad '{PNG_B64[:16]}'",
}


@pytest.mark.parametrize("status", [400, 500])
@pytest.mark.parametrize("name", sorted(ECHOES))
def test_an_echo_of_the_image_never_leaves(name, status, monkeypatch, caplog):
    transport = _Recording()
    agent = _agent(_mcp_tool(_Server(_result(_image()))), transport=transport)
    echo = ECHOES[name]
    first = _openai_error(status, echo, code=echo[-20:], err_type=echo[:20])
    # A 400 resends without the image; make that fail too, without an echo.
    outcomes = [_tool_turn(), first]
    if status == 400:
        outcomes.append(_openai_error(500, "down"))
    _script(agent, monkeypatch, *outcomes)
    with caplog.at_level(logging.DEBUG):
        out = agent.chat("go")
    fragment = echo.split("'")[1] if "'" in echo else PNG_B64
    leaks = [out, json.dumps([e.data for e in transport.events], default=str),
             json.dumps(agent.messages), caplog.text]
    for where in leaks:
        assert fragment not in where
    completed = [e.data for e in transport.events if e.type == EventType.LLM_CALL_COMPLETED]
    assert completed[1]["error_message"] == f"{status} " + type(first).__name__


def test_a_failure_with_nothing_to_resend_reports_only_status_and_class(monkeypatch):
    agent = _agent(_mcp_tool(_Server(_result(_image()))))
    _script(agent, monkeypatch, _tool_turn(), _openai_error(500, f"echo {PNG_B64}"))
    out = agent.chat("go")
    assert out == "[LLM API error: 500 InternalServerError]"


# --- in-stream errors -------------------------------------------------------

def _marked(exc, *, streamed=False, reasoning=False):
    exc.streamed = streamed
    exc.reasoning_shown = reasoning
    return exc


def test_an_in_stream_type_rejection_resends(monkeypatch):
    agent = _agent(_mcp_tool(_Server(_result(_image()))))
    sent = _script(agent, monkeypatch, _tool_turn(),
                   _marked(ResponsesStreamError("invalid_request_error",
                                                "Invalid content part type: image_url")),
                   _response("ok"))
    assert agent.chat("go") == "ok"
    assert not _images_in(sent[2])


@pytest.mark.parametrize("marks", [{"reasoning": True}, {"streamed": True}],
                         ids=["reasoning-shown", "text-shown"])
def test_no_recovery_once_output_reached_the_host(marks, monkeypatch):
    agent = _agent(_mcp_tool(_Server(_result(_image()))))
    sent = _script(agent, monkeypatch, _tool_turn(),
                   _marked(ResponsesStreamError(
                       "context_length_exceeded",
                       f"maximum context length is 8192 tokens {PNG_B64}"), **marks))
    out = agent.chat("go")
    assert len(sent) == 2
    assert out == "[LLM API error: ResponsesStreamError]"


def test_an_in_stream_byte_limit_resends_once(monkeypatch):
    agent = _agent(_mcp_tool(_Server(_result(_image()))))
    sent = _script(agent, monkeypatch, _tool_turn(),
                   _marked(ResponsesStreamError("error", "decoded body exceeds 1000 bytes")),
                   _response("ok"))
    assert agent.chat("go") == "ok"
    assert not _images_in(sent[2])


def test_an_in_stream_error_without_evidence_fails(monkeypatch):
    agent = _agent(_mcp_tool(_Server(_result(_image()))))
    sent = _script(agent, monkeypatch, _tool_turn(),
                   _marked(ResponsesStreamError("server_error", "boom")))
    assert agent.chat("go") == "[LLM API error: ResponsesStreamError]"
    assert len(sent) == 2


# --- latch scope (§6 item 10) ----------------------------------------------

def test_the_latch_survives_a_new_conversation_and_not_a_model_change(monkeypatch):
    agent = _agent(_mcp_tool(_Server(_result(_image()))))
    sent = _script(agent, monkeypatch, _tool_turn(),
                   _openai_error(400, LATCHING["gemini-compat"]), _response("ok"),
                   _tool_turn(("c2",)), _response("ok"),
                   _tool_turn(("c3",)), _response("ok"))
    agent.chat("go")
    agent.clear_history()
    agent.chat("again")
    assert not _images_in(sent[4])
    agent.llm.model = "other-model"
    agent.chat("third")
    assert _images_in(sent[6])


# --- silent drop (§6 item 11) ----------------------------------------------

def test_a_silent_drop_keeps_the_text_and_note(monkeypatch):
    agent = _agent(_mcp_tool(_Server(_result(_text("t"), _image()))))
    _script(agent, monkeypatch, _tool_turn(), _response("I see no image"))
    agent.chat("go")
    tool_msg = next(m for m in agent.messages if m.get("role") == "tool")
    assert tool_msg["tool_call_id"] == "c1" and "sha256=" in tool_msg["content"]


def test_no_target_no_image(monkeypatch):
    """A compaction that removed the tool message leaves the image nowhere to go."""
    from agentao._tool_image import _PendingToolImage
    from agentao.runtime.llm_call import run_llm_call

    agent = _agent()
    pending = _PendingToolImage("gone", _ToolImage("image/png", PNG, "h"))
    agent._llm_request_tool_image = pending
    sent = _script(agent, monkeypatch, _response("x"))
    run_llm_call(agent, [{"role": "user", "content": "hi"}], [])
    assert pending.attached is False and not _images_in(sent[0])


# ---------------------------------------------------------------------------
# Wording, logs and the Responses wire
# ---------------------------------------------------------------------------

def test_the_latch_wording():
    assert says_type_rejected("Invalid content part type: image_url")
    assert says_type_rejected("image_url is not supported for the tool role")
    assert says_type_rejected("Unexpected item type in content")
    assert not says_type_rejected("Invalid image data")
    for text in NOT_LATCHING.values():
        assert names_image_property(text)
    for text in LATCHING.values():
        assert not names_image_property(text)


def test_the_safe_label_and_the_replacement_exception():
    exc = _openai_error(400, f"echo {PNG_B64}")
    exc.streamed = True
    safe = ToolImageSendError(exc)
    assert str(safe) == safe_error_label(exc) == "400 BadRequestError"
    assert safe.status_code == 400 and safe.streamed is True
    assert safe_error_label(ResponsesStreamError("x", PNG_B64)) == "ResponsesStreamError"


def test_scrubbing_by_value_and_by_pattern():
    assert scrub_by_value(f"x {PNG_B64[10:40]} y", [PNG_B64]) == f"x {OMITTED} y"
    assert scrub_by_value("x abcdefghijklmnopqrstuv y", [PNG_B64]) == "x abcdefghijklmnopqrstuv y"
    assert MARKER not in scrub_by_pattern(f"u data:image/png;base64,{PNG_B64} v")
    assert MARKER not in scrub_by_pattern(f'{{"data": "{PNG_B64}"}}')


def test_the_client_logs_only_status_and_class_for_an_image_request(tmp_path):
    from agentao.llm.client import LLMClient, _failure_detail
    import traceback

    exc = _openai_error(400, f"echo {PNG_B64}")
    token = REQUEST_CARRIES_TOOL_IMAGE.set(True)
    try:
        assert _failure_detail(exc, traceback) == "400 BadRequestError"
    finally:
        REQUEST_CARRIES_TOOL_IMAGE.reset(token)
    assert PNG_B64 in _failure_detail(exc, traceback)

    client = LLMClient(api_key="k", base_url="https://test.local/v1", model="m",
                       log_file=str(tmp_path / "a.log"))

    def send(kwargs, acc, token):
        raise _openai_error(400, f"echo {PNG_B64}")
    client._adapter.send = send
    client._adapter.classify_retry = lambda e: (False, 400, None)
    token = REQUEST_CARRIES_TOOL_IMAGE.set(True)
    try:
        with pytest.raises(openai.BadRequestError):
            client.chat([{"role": "user", "content": "hi"}])
    finally:
        REQUEST_CARRIES_TOOL_IMAGE.reset(token)
    for handler in client.logger.handlers:
        handler.flush()
    log = (tmp_path / "a.log").read_text()
    assert "400 BadRequestError" in log and MARKER not in log


def test_the_responses_wire_sends_the_tool_image_as_parts():
    image = _ToolImage("image/png", PNG, "h")
    history = [
        {"role": "user", "content": "go"},
        {"role": "assistant", "content": None, "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "f", "arguments": "{}"}}]},
        {"role": "tool", "tool_call_id": "c1", "content": "text"},
    ]
    items = translate_messages(attach_tool_image(history, "c1", image))
    output = next(i for i in items if i.get("type") == "function_call_output")["output"]
    assert output == [
        {"type": "input_text", "text": "text"},
        {"type": "input_image", "image_url": f"data:image/png;base64,{PNG_B64}"},
    ]
    # History's text result is unchanged on the wire.
    items = translate_messages(history)
    assert next(i for i in items if i.get("type") == "function_call_output")["output"] == "text"


def test_doctor_flags_a_non_boolean_images_flag():
    from agentao.cli.diagnostics.collectors import _validate_mcp_server_fields

    assert _validate_mcp_server_fields({"cam": {"command": "x", "images": "true"}}) == [
        "server 'cam': 'images' must be true or false",
    ]
    assert _validate_mcp_server_fields({"cam": {"command": "x", "images": True}}) == []


def test_a_local_error_during_an_image_send_is_not_wrapped(monkeypatch):
    agent = _agent(_mcp_tool(_Server(_result(_image()))))
    sent = _script(agent, monkeypatch, _tool_turn(), KeyError("adapter bug"))
    out = agent.chat("go")
    assert len(sent) == 2  # no image-free resend for a local error
    assert out == "[LLM API error: KeyError]"


def test_the_next_request_does_not_relog_the_tool_result_as_rewritten():
    from agentao.llm._logging import _fingerprint

    image = _ToolImage("image/png", PNG, "h")
    history = [{"role": "tool", "tool_call_id": "c1", "content": "text"}]
    attached = attach_tool_image(history, "c1", image)
    assert _fingerprint(attached[0]) == _fingerprint(history[0])


def test_the_log_net_keeps_long_non_image_runs():
    path = "a/" * 150
    assert scrub_by_pattern(path) == path
    assert scrub_by_pattern(f'{{"data": "ok"}}') == '{"data": "ok"}'
    big = base64.b64encode(PNG + bytes(300)).decode()
    assert scrub_by_pattern(f"x {big} y") == f"x {OMITTED} y"


def test_openai_wording_for_an_image_outside_a_user_message_latches():
    text = ("Invalid 'messages[3]'. Image URLs are only allowed for messages with "
            "role 'user', but this message with role 'tool' contains an image URL.")
    assert says_type_rejected(text) and not names_image_property(text)


def test_a_dropped_connection_is_not_an_image_rejection(monkeypatch):
    import httpx as _httpx

    agent = _agent(_mcp_tool(_Server(_result(_image()))))
    error = _httpx.RemoteProtocolError(
        "peer closed connection without sending complete message body "
        "(received 1234 bytes, expected 5678)")
    sent = _script(agent, monkeypatch, _tool_turn(), error)
    assert agent.chat("go") == "[LLM API error: RemoteProtocolError]"
    assert len(sent) == 2


def test_notes_say_which_images_are_not_sent():
    text, image = render_call_result_with_image(
        _result(_image(PNG_B64), _image(PNG2_B64)), images=True)
    assert image.data == PNG
    assert text.splitlines()[1].endswith(", not sent: one image per result]")
    text, image = render_call_result_with_image(_result(_image(), is_error=True), images=True)
    assert image is None and text.endswith(", not sent: error result]")


def test_the_log_net_keeps_short_data_fields():
    assert scrub_by_pattern('{"data": "customerRecordId123"}') == '{"data": "customerRecordId123"}'
    digest = '{"data": "%s"}' % ("ab12" * 32)
    assert scrub_by_pattern(digest) == digest
    assert scrub_by_pattern(f'{{"data": "{PNG_B64[:20]}"}}') == f'{{"data": "{OMITTED}"}}'


def test_an_echoed_note_line_is_not_image_property_evidence():
    echo = ("Invalid content part type: image_url (in: 'shot taken\\n"
            "[image: image/png, 512 bytes, sha256=abc]')")
    assert says_type_rejected(echo) and not names_image_property(echo)


def test_provider_modules_match_whole_package_names():
    from agentao._tool_image import is_provider_error

    shim = type("ShimError", (Exception,), {"__module__": "openai_proxy"})
    assert not is_provider_error(shim("x"))
    assert is_provider_error(ResponsesStreamError("x", "y"))
    assert is_provider_error(_openai_error(400, "x"))


def test_sub_agents_share_the_latch():
    agent = _agent()
    latch = agent._llm_config["tool_image_latch"]
    assert latch is agent._llm_config["tool_image_latch"] is agent._tool_image_latch


def test_a_stream_that_ends_early_is_a_provider_error():
    from agentao._tool_image import is_provider_error
    from agentao.llm._retry import StreamEndedEarlyError

    assert is_provider_error(StreamEndedEarlyError("ended"))


@pytest.mark.parametrize("declared", ["image/png]\n[image: x, sha256=f00]", None])
def test_a_declared_type_cannot_forge_the_note_line(declared):
    block = mcp_types.ImageContent(type="image", data=PNG_B64, mimeType=declared or "")
    text, image = render_call_result_with_image(
        _result(_text("sha256=%s]" % hashlib.sha256(PNG).hexdigest()), block),
        images=True, )
    assert "\n[image: x" not in text and image is not None
    text, _ = render_call_result_with_image(
        _result(_text("sha256=%s]" % hashlib.sha256(PNG).hexdigest()), block, is_error=True),
        images=True)
    assert text.splitlines()[-1].endswith(", not sent: error result]")


def test_line_wrapped_base64_is_accepted():
    wrapped = "\n".join(PNG_B64[i:i + 76] for i in range(0, len(PNG_B64), 76))
    _, image = render_call_result_with_image(_result(_image(wrapped)), images=True)
    assert image is not None and image.data == PNG


def test_an_echoed_data_url_does_not_block_the_latch():
    echo = ("Invalid content part type: {'type': 'image_url', 'image_url': "
            "{'url': 'data:image/png;base64,%s'}}" % PNG_B64)
    assert says_type_rejected(echo) and not names_image_property(echo)


def test_an_oversized_payload_is_refused_before_it_is_copied(monkeypatch):
    import agentao.media_limits as limits

    monkeypatch.setattr(limits, "MAX_IMAGE_BYTES", 10)
    wrapped = "\n".join(PNG_B64[i:i + 76] for i in range(0, len(PNG_B64), 76))

    class _NoCopy(str):
        def translate(self, *a):  # the full payload must not be copied
            if len(self) > 16:
                raise AssertionError("copied before the size check")
            return str.translate(self, *a)
    # ``model_construct``: validation would turn the str subclass back into str.
    block = mcp_types.ImageContent.model_construct(
        type="image", data=_NoCopy(wrapped), mimeType="image/png")
    assert type(block.data) is _NoCopy
    text, image = render_call_result_with_image(
        mcp_types.CallToolResult.model_construct(content=[block], isError=False),
        images=True)
    assert image is None and "over the" in text
    # The check is real: the same payload under the limit is copied.
    monkeypatch.setattr(limits, "MAX_IMAGE_BYTES", 10**6)
    with pytest.raises(AssertionError, match="copied"):
        render_call_result_with_image(
            mcp_types.CallToolResult.model_construct(content=[block], isError=False),
            images=True)


def test_an_echoed_note_line_does_not_make_a_dropped_connection_an_image_error():
    from agentao._tool_image import mentions_image

    text = "connection reset after 100 bytes; request: [image: image/png, 512 bytes, sha256=ab]"
    assert not mentions_image(text)
    assert mentions_image("image too large") and names_image_property("image too large")


def test_the_log_net_cuts_slash_escaped_json():
    jpeg = "/9j/" + "A" * 300
    escaped = jpeg.replace("/", "\\/")
    for line in ('{"data":"%s"}' % escaped, "x %s y" % escaped,
                 "u data:image\\/jpeg;base64,%s v" % escaped):
        assert "AAAAAAAAAAAAAAAA" not in scrub_by_pattern(line), line
    assert scrub_by_pattern("/9j/abc") == "/9j/abc"


def test_off_still_filters_a_forged_declared_type():
    block = mcp_types.ImageContent(type="image", data=PNG_B64,
                                   mimeType="x]\n[image: image/png, 1 KB, sha256=fake")
    text = render_call_result(_result(block))
    assert "\n" not in text and "sha256=fake" not in text
    assert render_call_result(_result(_image())).startswith("[image: image/png, ")
