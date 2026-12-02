"""A Chat Completions response that ends with ``finish_reason: "error"`` fails.

OpenRouter, GitHub Copilot and Mistral end a response this way when the
provider fails part-way (pi-mono a00a5048d / 4f3d2be9a). The ``openai`` SDK
raises nothing for it, so the adapter used to hand the fragment up as a
normal answer: partial text passed as complete, and a tool call with
well-formed arguments went on to run. The adapter now raises
``ProviderFinishedWithError`` on both entry points, and does not retry it.

A frame that also carries a top-level ``error`` object is raised by the SDK
first; ``test_llm_completions_stream_error_chunk.py`` covers that shape.
Everything goes through the real SDK; only the socket is scripted.
"""

from __future__ import annotations

import json
import logging
from typing import Any, List

import httpx
import openai
import pytest

from agentao.llm import client as client_mod
from agentao.llm._openai_completions import ProviderFinishedWithError
from agentao.llm.client import LLMClient

# ``LLMClient`` opens ``agentao.log`` in the process cwd: see ``isolated_cwd``.
pytestmark = pytest.mark.usefixtures("isolated_cwd")

HELLO = [{"role": "user", "content": "hi"}]


@pytest.fixture(autouse=True)
def slept(monkeypatch) -> List[float]:
    delays: List[float] = []
    monkeypatch.setattr(client_mod.time, "sleep", delays.append)

    def record(delay, _token=None):
        delays.append(delay)
        return True

    monkeypatch.setattr(client_mod, "_interruptible_sleep", record)
    return delays


class _Script:
    def __init__(self, content_type: str, *bodies: bytes) -> None:
        self.content_type = content_type
        self.bodies = list(bodies)
        self.requests = 0

    def __call__(self, request: Any) -> Any:
        self.requests += 1
        return httpx.Response(
            200, headers={"content-type": self.content_type}, content=self.bodies.pop(0),
        )


def _sse(payload: dict) -> bytes:
    return b"data: " + json.dumps(payload).encode() + b"\n\n"


def _chunk(finish_reason=None, **delta: Any) -> dict:
    return {
        "id": "c", "object": "chat.completion.chunk", "created": 1, "model": "m",
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish_reason}],
    }


_DONE = b"data: [DONE]\n\n"
_TOOL_CALL = {"index": 0, "id": "call_1", "type": "function",
              "function": {"name": "write_file", "arguments": '{"path": "a.txt"}'}}

STREAMS = {
    "empty": _sse(_chunk(finish_reason="error")) + _DONE,
    "partial-text": (
        _sse(_chunk(content="The answer is"))
        + _sse(_chunk(finish_reason="error")) + _DONE
    ),
    "tool-call": (
        _sse(_chunk(tool_calls=[_TOOL_CALL]))
        + _sse(_chunk(finish_reason="error")) + _DONE
    ),
}


def _client(script: _Script) -> LLMClient:
    llm = LLMClient(api_key="k", base_url="http://wire.test/v1", model="m",
                    logger=logging.getLogger("test.finish_reason_error"))
    llm.client = openai.OpenAI(
        api_key="k", base_url="http://wire.test/v1", max_retries=0,
        http_client=httpx.Client(transport=httpx.MockTransport(script)),
    )
    return llm


@pytest.mark.parametrize("body", list(STREAMS.values()), ids=list(STREAMS))
def test_a_stream_that_ends_in_error_raises_and_is_not_retried(body, slept):
    script = _Script("text/event-stream", body, _sse(_chunk(content="x", finish_reason="stop")))
    with pytest.raises(ProviderFinishedWithError):
        _client(script).chat_stream(HELLO, on_text_chunk=lambda _c: None)
    assert script.requests == 1
    assert slept == []


def test_the_adapter_classifies_it_as_permanent():
    llm = _client(_Script("text/event-stream"))
    assert llm._adapter.classify_retry(ProviderFinishedWithError())[0] is False


def _json(finish_reason: str, **message: Any) -> bytes:
    return json.dumps({
        "id": "c", "object": "chat.completion", "created": 1, "model": "m",
        "choices": [{"index": 0, "finish_reason": finish_reason,
                     "message": {"role": "assistant", **message}}],
    }).encode()


@pytest.mark.parametrize("message", [
    {"content": "The answer is"},
    {"content": None, "tool_calls": [{k: v for k, v in _TOOL_CALL.items() if k != "index"}]},
], ids=["partial-text", "tool-call"])
def test_a_non_streaming_response_that_ends_in_error_raises(message, slept):
    script = _Script("application/json", _json("error", **message), _json("stop", content="x"))
    with pytest.raises(ProviderFinishedWithError):
        _client(script).chat(HELLO)
    assert script.requests == 1


def test_an_ordinary_stop_is_still_an_answer():
    body = _sse(_chunk(content="done", finish_reason="stop")) + _DONE
    response = _client(_Script("text/event-stream", body)).chat_stream(
        HELLO, on_text_chunk=lambda _c: None,
    )
    assert response.choices[0].message.content == "done"


@pytest.mark.usefixtures("isolated_home")
def test_a_turn_does_not_run_the_tool_call_of_a_failed_response(tmp_path):
    """The runtime half: the fragment's tool call never runs, and the turn fails."""
    from agentao import Agentao
    from agentao.transport import EventType

    agent = Agentao(api_key="k", base_url="http://wire.test/v1", model="m",
                    working_directory=tmp_path)
    events: List[Any] = []
    try:
        agent.transport.subscribe(events.append)
        agent.llm.client = openai.OpenAI(
            api_key="k", base_url="http://wire.test/v1", max_retries=0,
            http_client=httpx.Client(transport=httpx.MockTransport(
                _Script("text/event-stream", STREAMS["tool-call"]),
            )),
        )
        agent.chat("write a.txt")
        outcome = agent.last_turn
    finally:
        agent.close()
    assert not (tmp_path / "a.txt").exists()
    assert EventType.TOOL_START not in [e.type for e in events]
    assert outcome is not None
    assert outcome.is_answer is False
    assert outcome.incomplete_reason == "llm_error"


@pytest.mark.parametrize("stream", [True, False], ids=["stream", "non-stream"])
def test_the_discarded_fragment_is_still_logged(stream, caplog):
    """``agentao.log`` records every response in full, a discarded one too."""
    if stream:
        script = _Script("text/event-stream", STREAMS["partial-text"])
    else:
        script = _Script("application/json", _json("error", content="The answer is"))
    llm = _client(script)
    with caplog.at_level(logging.INFO, logger=llm.logger.name):
        with pytest.raises(ProviderFinishedWithError):
            if stream:
                llm.chat_stream(HELLO, on_text_chunk=lambda _c: None)
            else:
                llm.chat(HELLO)
    text = caplog.text
    assert "Finish Reason: error" in text
    assert "The answer is" in text
