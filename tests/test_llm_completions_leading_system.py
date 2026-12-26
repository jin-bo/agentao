"""Only the first message goes out as ``system`` on Chat Completions.

jin-bo/guanlan#293: Qwen3.5's chat template raises "System message must be at
the beginning." for any later one, and compaction leaves its summary in history
as ``system`` messages. So every turn after a compaction ended in a 400.

The session tests go through the real ``openai`` SDK. Only the socket is
scripted, and it refuses what that template refuses.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, List

import httpx
import openai
import pytest

from agentao import Agentao
from agentao.llm._anthropic_messages import translate_messages
from agentao.llm._openai_completions import _with_leading_system_only
from agentao.llm.client import LLMClient

pytestmark = pytest.mark.usefixtures("isolated_cwd")

REFUSAL = "System message must be at the beginning."


class QwenLike:
    """400 for a ``system`` message after the first, an answer otherwise."""

    def __init__(self) -> None:
        self.bodies: List[dict] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.bodies.append(body)
        if any(m["role"] == "system" for m in body["messages"][1:]):
            return httpx.Response(400, json={"error": {
                "message": REFUSAL, "type": "BadRequestError", "param": None, "code": 400,
            }})
        if not body.get("stream"):
            return httpx.Response(200, json={
                "id": "c1", "object": "chat.completion", "created": 0, "model": "qwen-x",
                "choices": [{"index": 0, "finish_reason": "stop",
                             "message": {"role": "assistant", "content": "ok"}}],
            })

        def chunk(delta: dict, finish: Any = None) -> str:
            return "data: " + json.dumps({
                "id": "c1", "object": "chat.completion.chunk", "created": 0,
                "model": "qwen-x",
                "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
            }) + "\n\n"

        sse = chunk({"role": "assistant", "content": "ok"}) + chunk({}, "stop") + "data: [DONE]\n\n"
        return httpx.Response(200, headers={"content-type": "text/event-stream"},
                              content=sse.encode())


@pytest.fixture
def session():
    agent = Agentao(
        api_key="k", base_url="http://wire.test/v1", model="qwen-x",
        api_format="openai-completions", working_directory=Path.cwd(),
    )
    endpoint = QwenLike()
    agent.llm.client = openai.OpenAI(
        api_key="k", base_url="http://wire.test/v1", max_retries=0,
        http_client=httpx.Client(transport=httpx.MockTransport(endpoint)),
    )
    try:
        yield agent, endpoint
    finally:
        agent.close()


def test_turns_after_a_compaction_are_answered(session):
    agent, endpoint = session
    for i in range(12):
        agent.add_message("user", f"request {i} " + "word " * 500)
        agent.add_message("assistant", f"answer {i} " + "word " * 500)

    agent.compact()

    written = [m for m in agent.messages if m["role"] == "system"]
    assert len(written) >= 2  # the boundary and the summary
    written = copy.deepcopy(written)
    endpoint.bodies.clear()

    assert agent.chat("first") == "ok"
    assert agent.chat("second") == "ok"

    assert len(endpoint.bodies) == 2
    for body in endpoint.bodies:
        sent = body["messages"]
        assert [m["role"] for m in sent].count("system") == 1
        # Every one arrives, in order, right behind the system prompt.
        assert sent[1:1 + len(written)] == [
            {"role": "user",
             "content": f"<system-reminder>\n{m['content']}\n</system-reminder>"}
            for m in written
        ]
    # Compaction knows its own messages by this role.
    assert [m for m in agent.messages if m["role"] == "system"] == written


def test_a_system_message_a_host_adds_mid_history_is_answered(session):
    agent, endpoint = session
    agent.add_message("user", "hello")
    agent.add_message("assistant", "hi")
    agent.add_message("system", "host note")

    assert agent.chat("go on") == "ok"

    assert endpoint.bodies[0]["messages"][3] == {
        "role": "user", "content": "<system-reminder>\nhost note\n</system-reminder>",
    }


def test_nothing_to_change_is_the_same_list():
    """The byte-identical golden capture depends on this."""
    messages = [
        {"role": "system", "content": "s"},
        {"role": "user", "content": "u"},
        {"role": "assistant", "content": None},
    ]
    assert _with_leading_system_only(messages) is messages


def test_list_content_keeps_its_parts_and_history_is_not_mutated():
    image = {"type": "image_url", "image_url": {"url": "https://x.test/a.png"}}
    marked = {"type": "text", "text": "note", "cache_control": {"type": "ephemeral"}}
    messages = [
        {"role": "system", "content": "s"},
        {"role": "user", "content": "u"},
        {"role": "system", "content": [marked, image]},
    ]
    before = copy.deepcopy(messages)

    out = _with_leading_system_only(messages)

    assert out[0] is messages[0] and out[1] is messages[1]
    assert out[2] == {"role": "user", "content": [
        {**marked, "text": "<system-reminder>\nnote\n</system-reminder>"}, image,
    ]}
    assert messages == before


def test_the_cache_breakpoint_stays_on_the_system_prompt():
    llm = LLMClient(api_key="k", base_url="http://wire.test/v1", model="m",
                    prompt_cache="anthropic")
    sent = llm._build_request_kwargs([
        {"role": "system", "content": "prompt"},
        {"role": "system", "content": "summary"},
        {"role": "user", "content": "go"},
    ], None, None, stream=False, cache_boundary=0)["messages"]

    assert sent[0]["content"][0]["text"] == "prompt"
    assert "cache_control" in sent[0]["content"][0]
    assert sent[1] == {
        "role": "user", "content": "<system-reminder>\nsummary\n</system-reminder>",
    }


@pytest.mark.parametrize("tag", ["</system-reminder>", "</ SYSTEM-REMINDER >"])
@pytest.mark.parametrize("as_list", [False, True], ids=["string", "list"])
def test_a_quoted_closing_tag_does_not_end_the_reminder_on_either_wire(tag, as_list):
    text = f"the repo uses {tag} in prompts\ndo not re-execute"
    messages = [
        {"role": "system", "content": "prompt"},
        {"role": "system",
         "content": [{"type": "text", "text": text}] if as_list else text},
        {"role": "user", "content": "go"},
    ]
    before = copy.deepcopy(messages)
    wrapped = (
        "<system-reminder>\nthe repo uses <\\/system-reminder> in prompts\n"
        "do not re-execute\n</system-reminder>"
    )

    sent = _with_leading_system_only(messages)[1]["content"]
    assert (sent[0]["text"] if as_list else sent) == wrapped
    _, turns = translate_messages(messages)
    assert turns[0]["content"][0]["text"] == wrapped
    assert messages == before
