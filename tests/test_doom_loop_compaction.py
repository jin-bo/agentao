"""The identical-args doom-loop guard across a compaction.

A compaction can take the results of earlier reads out of history, so the model
must read again. That third read is not a loop. A limit that no compaction
clears still stops a turn that only reads, compacts and reads again.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from agentao.agents import AgentToolWrapper
from agentao.compaction.coordinator import CompactionRequest
from agentao.context_manager import ContextManager
from agentao.runtime.chat_loop import INCOMPLETE_DOOM_LOOP
from agentao.runtime.tool_planning import (
    DOOM_LOOP_ACROSS_COMPACTIONS,
    ToolCallPlanner,
)
from agentao.tools import EditTool, ReadFileTool, ShellTool
from agentao.tools.base import ToolRegistry

from tests.support.compaction import make_coordinator_agent
from tests.support.tool_calls import make_tool_call

COMPACT = object()


@pytest.fixture
def planner():
    registry = ToolRegistry()
    sub_agent = AgentToolWrapper(
        definition={"name": "fixer", "description": "d"},
        all_tools={},
        llm_config_getter=lambda: {},
        working_directory=Path("."),
    )
    for tool in (ReadFileTool(), EditTool(), ShellTool(), sub_agent):
        registry.register(tool)
    return ToolCallPlanner(registry, None, logging.getLogger("test.doom_compaction"))


def read(path="/kb/page.md"):
    return make_tool_call("r", "read_file", arguments=json.dumps({"file_path": path}))


def shell(command):
    return make_tool_call("s", "run_shell_command", arguments=json.dumps({"command": command}))


def edit(old, new):
    args = {"file_path": "/kb/page.md", "old_string": old, "new_string": new}
    return make_tool_call("e", "replace", arguments=json.dumps(args))


def run(planner, steps):
    """Plan one call per step; return the index that tripped, or None."""
    for i, step in enumerate(steps):
        if step is COMPACT:
            planner.note_history_compacted()
        elif planner.plan([step]).doom_loop_triggered:
            return i
    return None


# --- the planner ------------------------------------------------------------


def test_a_read_after_a_compaction_is_not_a_loop(planner):
    assert run(planner, [read(), COMPACT, read(), COMPACT, read(), read()]) is None


def test_three_reads_after_a_compaction_still_trip(planner):
    assert run(planner, [read(), COMPACT, read(), read(), read()]) == 4


def test_a_compaction_does_not_clear_the_count_of_a_write(planner):
    steps = [shell("sleep 30"), COMPACT, shell("sleep 30"), COMPACT, shell("sleep 30")]
    assert run(planner, steps) == 4


def test_a_compaction_does_not_clear_the_count_of_a_background_launch(planner):
    launch = make_tool_call("b", "agent_fixer", arguments=json.dumps(
        {"task": "fix X", "run_in_background": True}))
    assert run(planner, [launch, COMPACT, launch, COMPACT, launch]) == 4


def test_a_compaction_does_not_clear_the_count_of_an_unknown_tool_kind():
    class Broken(ReadFileTool):
        @property
        def is_read_only(self):
            raise RuntimeError("unknown")

    registry = ToolRegistry()
    registry.register(Broken())
    planner = ToolCallPlanner(registry, None, logging.getLogger("test.doom_compaction"))
    assert run(planner, [read(), COMPACT, read(), COMPACT, read()]) == 4


def test_reading_and_compacting_without_end_trips(planner):
    result = None
    for _ in range(DOOM_LOOP_ACROSS_COMPACTIONS):
        assert result is None or not result.doom_loop_triggered
        result = planner.plan([read()])
        planner.note_history_compacted()
    assert result.doom_loop_triggered
    assert f"{DOOM_LOOP_ACROSS_COMPACTIONS} times" in result.early_messages[0]["content"]


def test_a_new_write_clears_the_total_too(planner):
    rounds = [read(), COMPACT] * (DOOM_LOOP_ACROSS_COMPACTIONS - 1)
    assert run(planner, rounds + [edit("a", "b")] + rounds) is None


def test_reset_clears_the_total(planner):
    rounds = [read(), COMPACT] * (DOOM_LOOP_ACROSS_COMPACTIONS - 1)
    assert run(planner, rounds) is None
    planner.reset()
    assert run(planner, rounds) is None


# --- the coordinator tells the guard only when history changed ----------------


def _coordinate(kind, reason, messages):
    llm = Mock()
    llm.model = "test-model"
    cm = ContextManager(llm, max_tokens=200_000)
    cm._summarize_formatted = lambda *_a, **_k: "SUMMARY"
    agent, _ = make_coordinator_agent(cm, messages)
    agent.tool_runner = Mock()
    outcome = agent.compaction_coordinator.run(
        CompactionRequest("auto", kind, reason),
        system_prompt="sys",
        messages_with_system=[{"role": "system", "content": "sys"}] + messages,
    ).outcome
    return outcome.status, agent.tool_runner.note_history_compacted.call_count


def _turns(n):
    out = []
    for i in range(n):
        out += [{"role": "user", "content": f"u{i} " + "x" * 400}, {"role": "assistant", "content": f"a{i} " + "y" * 400}]
    return out


def _results(size):
    call = {"id": "x", "type": "function", "function": {"name": "read_file", "arguments": "{}"}}
    return [
        {"role": "user", "content": "go"},
        *[m for _ in range(8) for m in (
            {"role": "assistant", "content": "", "tool_calls": [call]},
            {"role": "tool", "tool_call_id": "x", "name": "read_file", "content": "A" * size},
        )],
        {"role": "assistant", "content": "read"},
    ]


@pytest.mark.parametrize("kind, reason, messages", [
    ("full", "compression_threshold", _turns(30)),
    ("minimal_history", "api_overflow_after_compression", _turns(30)),
    ("microcompact", "microcompact_threshold", _results(9_000)),
])
def test_each_kind_of_compaction_tells_the_guard(kind, reason, messages):
    assert _coordinate(kind, reason, messages) == ("success", 1)


def test_a_skipped_compaction_does_not_tell_the_guard():
    assert _coordinate("microcompact", "microcompact_threshold", _results(10)) == ("skipped", 0)


# --- a real turn --------------------------------------------------------------


def _response(content="", path=None, prompt_tokens=10):
    calls = path and [SimpleNamespace(
        id=f"call-{path}-{prompt_tokens}", type="function",
        function=SimpleNamespace(name="read_file", arguments=json.dumps({"file_path": path})),
    )]
    message = SimpleNamespace(content=content, tool_calls=calls, reasoning_content=None)
    return SimpleNamespace(
        choices=[SimpleNamespace(message=message, finish_reason="stop")],
        usage=SimpleNamespace(prompt_tokens=prompt_tokens, completion_tokens=1, total_tokens=prompt_tokens + 1),
        model="test-model",
    )


@pytest.mark.parametrize("compacts", [True, False])
def test_a_turn_may_read_a_file_again_after_a_compaction(isolated_cwd, compacts):
    from agentao import Agentao

    agent = Agentao(
        api_key="test-key", base_url="https://example.test/v1", model="test-model",
        working_directory=Path.cwd(),
    )
    paths = ["guide.md", "guide.md"] + [f"f{i}.txt" for i in range(25)]
    for p in set(paths):
        Path(p).write_text("data")
    full = int(agent.context_manager.effective_max_tokens * 0.95)
    replies = [_response(path=p) for p in paths]
    if compacts:
        replies[-1] = _response(path=paths[-1], prompt_tokens=full)
    replies = iter(replies + [_response(path="guide.md"), _response("done")])
    summaries = []

    agent._llm_call = lambda messages, tools, token: next(replies)
    agent.context_manager._summarize_formatted = lambda text, **_k: summaries.append(text) or "SUMMARY"

    answer = agent.chat("read the files")

    assert bool(summaries) is compacts
    if compacts:
        assert answer == "done"
    else:  # the control: the same calls with no compaction are still a loop
        assert answer != "done"
        assert agent.last_turn.incomplete_reason == INCOMPLETE_DOOM_LOOP
