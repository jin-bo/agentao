"""A tool result that is not a ``str`` becomes one at the executor (#695).

``Tool.execute()`` and ``AsyncToolBase.async_execute()`` promise ``str``. The
formatter spills, caps and strips Unicode tags only from a string, so a list or
dict a host tool returned used to reach history as it was. A list of OpenAI text
parts was the worst case: every wire sends it to the model as text, with no size
bound and no tag strip.

These tests run the real ``ToolRunner`` (planner, executor, formatter). Only the
tools are fakes.

**The tag assertions use an object whose ``__str__`` returns literal tags.**
``str()`` of a list or dict goes through ``repr``, which already escapes a tag
as ``\\U000e0041``. A tag test built on a list passes with the strip removed.
"""

from __future__ import annotations

import asyncio
import json
import logging
import threading
from typing import Any, Dict, List

import pytest

from agentao.agents.tools._complete import CompleteTaskTool
from agentao.cancellation import CancellationToken
from agentao.permissions import PermissionEngine
from agentao.plugins.hooks._profile import PROFILE_ID
from agentao.plugins.models import ParsedHookRule
from agentao.runtime.tool_executor import ToolExecutor
from agentao.runtime.tool_result_formatter import (
    MAX_TOOL_RESULT_CHARS,
    TOOL_OUTPUT_SAVE_THRESHOLD,
)
from agentao.tools.base import AsyncToolBase, Tool, ToolRegistry

from ._hook_commands import as_kwargs, emits_json
from tests.support.tool_calls import make_tool_call

TAG_TEXT = "visible\U000E0041\U000E0042\U000E007F tail"
TAG_RANGE = range(0xE0000, 0xE0080)


def _has_tag(text: str) -> bool:
    return any(ord(ch) in TAG_RANGE for ch in text)


class _Tagged:
    """``str()`` gives text with literal tag characters, unlike a list's repr."""

    def __init__(self, text: str = TAG_TEXT) -> None:
        self.text = text

    def __str__(self) -> str:
        return self.text


class _BadStr:
    def __str__(self) -> str:
        raise ValueError("no text for you")


class _Returns(Tool):
    """Returns whatever the test gave it."""

    def __init__(self, value: Any) -> None:
        self.value = value

    @property
    def name(self) -> str:
        return "returns"

    @property
    def description(self) -> str:
        return "returns a fixed value"

    @property
    def parameters(self) -> Dict[str, Any]:
        return {"type": "object", "properties": {}, "required": []}

    def execute(self) -> str:
        return self.value


class _AsyncReturns(AsyncToolBase):
    def __init__(self, value: Any) -> None:
        self.value = value
        self.ran_on = None

    @property
    def name(self) -> str:
        return "returns"

    @property
    def description(self) -> str:
        return "returns a fixed value"

    @property
    def parameters(self) -> Dict[str, Any]:
        return {"type": "object", "properties": {}, "required": []}

    async def async_execute(self, **kwargs) -> str:
        self.ran_on = asyncio.get_running_loop()
        return self.value


class _Transport:
    def __init__(self) -> None:
        self.events: List[Any] = []

    def emit(self, event) -> None:
        self.events.append(event)


@pytest.fixture
def hooks_seen(monkeypatch):
    """Every ``PostToolUse`` / ``PostToolUseFailure`` dispatch: (event, text)."""
    seen: List[tuple] = []
    post = ToolExecutor._dispatch_post_tool_hook
    failure = ToolExecutor._dispatch_post_tool_failure_hook

    def spy_post(self, fn, args, result, **kwargs):
        seen.append(("PostToolUse", result))
        return post(self, fn, args, result, **kwargs)

    def spy_failure(self, fn, args, error_msg, **kwargs):
        seen.append(("PostToolUseFailure", error_msg))
        return failure(self, fn, args, error_msg, **kwargs)

    monkeypatch.setattr(ToolExecutor, "_dispatch_post_tool_hook", spy_post)
    monkeypatch.setattr(ToolExecutor, "_dispatch_post_tool_failure_hook", spy_failure)
    return seen


def _runner(tool, tmp_path, hook_rules=()):
    from agentao.runtime.tool_runner import ToolRunner

    registry = ToolRegistry()
    registry.register(tool)
    transport = _Transport()
    runner = ToolRunner(
        registry, PermissionEngine(project_root=tmp_path), transport,
        logging.getLogger("test.tool_result_text"), working_directory=tmp_path,
    )
    runner._plugin_hook_rules = list(hook_rules)
    return runner, transport


def _context_hook(text="hook says hi"):
    payload = json.dumps({"hookSpecificOutput": {
        "hookEventName": "PostToolUse", "additionalContext": text,
    }})
    return ParsedHookRule(
        event="PostToolUse", hook_type="command", **as_kwargs(emits_json(payload)),
        timeout=30, contract=PROFILE_ID, plugin_name="p", matcher_pattern=None,
    )


def _run(runner, token=None, name="returns", arguments="{}"):
    _, messages = runner.execute([make_tool_call("c1", name, arguments)], token)
    assert len(messages) == 1
    return messages[0]


def _replay_event(transport):
    events = [e for e in transport.events if getattr(e.type, "name", "") == "TOOL_RESULT"]
    assert len(events) == 1
    return events[0].data


# ---------------------------------------------------------------------------
# Sync tools
# ---------------------------------------------------------------------------

def test_a_string_result_is_unchanged(tmp_path, hooks_seen, caplog):
    runner, _ = _runner(_Returns("plain text"), tmp_path)
    with caplog.at_level(logging.WARNING, logger="test.tool_result_text"):
        message = _run(runner)
    assert message["content"] == "plain text"
    assert hooks_seen == [("PostToolUse", "plain text")]
    assert "converted with str()" not in caplog.text


def test_a_dict_becomes_its_str_and_is_logged(tmp_path, hooks_seen, caplog):
    value = {"answer": 42}
    runner, transport = _runner(_Returns(value), tmp_path)
    with caplog.at_level(logging.WARNING, logger="test.tool_result_text"):
        message = _run(runner)
    assert message["content"] == str(value)
    assert hooks_seen == [("PostToolUse", str(value))]
    assert _replay_event(transport)["content"] == str(value)
    assert "Tool returns returned dict, not str" in caplog.text


def test_bytes_keep_their_b_form_and_are_logged(tmp_path, caplog):
    runner, _ = _runner(_Returns(b"raw"), tmp_path)
    with caplog.at_level(logging.WARNING, logger="test.tool_result_text"):
        message = _run(runner)
    assert message["content"] == "b'raw'"
    assert "returned bytes, not str" in caplog.text


def test_literal_tags_in_converted_text_are_stripped(tmp_path, hooks_seen):
    runner, transport = _runner(_Returns(_Tagged()), tmp_path)
    message = _run(runner)
    assert isinstance(message["content"], str)
    assert not _has_tag(message["content"])
    assert message["content"].startswith("visible")
    # The hook and replay get the original text, as for a string result.
    assert hooks_seen == [("PostToolUse", TAG_TEXT)]
    assert _replay_event(transport)["content"] == TAG_TEXT


def test_literal_tags_are_stripped_when_a_hook_appends_context(tmp_path, hooks_seen):
    """Before the fix this case was a repr made *after* the strip was skipped."""
    runner, _ = _runner(_Returns(_Tagged()), tmp_path, [_context_hook()])
    message = _run(runner)
    content = message["content"]
    assert not _has_tag(content)
    assert content.startswith("visible")
    assert "<system-reminder>\nhook says hi\n</system-reminder>" in content


def test_a_large_list_of_text_parts_is_spilled_and_bounded(tmp_path):
    parts = [{"type": "text", "text": TAG_TEXT * 40} for _ in range(400)]
    assert len(str(parts)) > TOOL_OUTPUT_SAVE_THRESHOLD
    runner, transport = _runner(_Returns(parts), tmp_path, [_context_hook()])
    message = _run(runner)
    content = message["content"]
    assert isinstance(content, str)
    assert content.startswith("[Output truncated: ")
    assert len(content) < MAX_TOOL_RESULT_CHARS
    assert not _has_tag(content)
    assert "hook says hi" in content
    assert _replay_event(transport)["saved_to_disk"] is True


def test_a_large_tagged_object_is_spilled_and_stripped(tmp_path):
    big = _Tagged(TAG_TEXT * (TOOL_OUTPUT_SAVE_THRESHOLD // len(TAG_TEXT) + 10))
    runner, _ = _runner(_Returns(big), tmp_path)
    content = _run(runner)["content"]
    assert content.startswith("[Output truncated: ")
    assert not _has_tag(content)


def test_a_str_that_raises_is_a_tool_failure(tmp_path, hooks_seen):
    runner, transport = _runner(_Returns(_BadStr()), tmp_path)
    message = _run(runner)
    assert message["content"] == "Error executing returns: no text for you"
    assert _replay_event(transport)["status"] == "error"
    assert hooks_seen == [("PostToolUseFailure", "no text for you")]


# ---------------------------------------------------------------------------
# Async tools: both execution paths
# ---------------------------------------------------------------------------

def test_async_tool_without_a_host_loop(tmp_path, hooks_seen):
    """The ``asyncio.run`` fallback (sync ``chat()``)."""
    tool = _AsyncReturns(_Tagged())
    runner, _ = _runner(tool, tmp_path)
    message = _run(runner)
    assert tool.ran_on is not None
    assert message["content"].startswith("visible")
    assert not _has_tag(message["content"])
    assert hooks_seen == [("PostToolUse", TAG_TEXT)]


@pytest.fixture
def host_loop():
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    try:
        yield loop
    finally:
        loop.call_soon_threadsafe(loop.stop)
        thread.join(timeout=5)
        if not thread.is_alive():
            loop.close()


def test_async_tool_on_the_host_loop(tmp_path, hooks_seen, host_loop):
    tool = _AsyncReturns({"answer": 42})
    runner, _ = _runner(tool, tmp_path)
    message = _run(runner, CancellationToken(runtime_loop=host_loop))
    assert tool.ran_on is host_loop
    assert message["content"] == "{'answer': 42}"
    assert hooks_seen == [("PostToolUse", "{'answer': 42}")]


def test_async_str_that_raises_is_a_tool_failure(tmp_path, hooks_seen, host_loop):
    runner, transport = _runner(_AsyncReturns(_BadStr()), tmp_path)
    message = _run(runner, CancellationToken(runtime_loop=host_loop))
    assert message["content"] == "Error executing returns: no text for you"
    assert _replay_event(transport)["status"] == "error"
    assert hooks_seen == [("PostToolUseFailure", "no text for you")]


# ---------------------------------------------------------------------------
# complete_task: the answer is the model's argument
# ---------------------------------------------------------------------------

def test_complete_task_with_a_dict_completes_with_text(tmp_path, hooks_seen):
    runner, _ = _runner(CompleteTaskTool(), tmp_path)
    answer = {"findings": ["a", "b"]}
    message = _run(runner, name="complete_task", arguments=json.dumps({"result": answer}))
    assert runner.last_task_complete == str(answer)
    assert message["content"] == str(answer)
    assert hooks_seen == [("PostToolUse", str(answer))]


def test_complete_task_with_a_string_is_unchanged(tmp_path, hooks_seen):
    runner, _ = _runner(CompleteTaskTool(), tmp_path)
    message = _run(runner, name="complete_task", arguments=json.dumps({"result": "done"}))
    assert runner.last_task_complete == "done"
    assert message["content"] == "done"
