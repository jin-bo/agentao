"""The prompt in plan mode, and what a sub-agent started there gets."""

from __future__ import annotations

import json
import time
import warnings
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
from openai.types.chat import ChatCompletionMessageToolCall

import agentao
from agentao.agent import Agentao
from agentao.agents.bg_store import BackgroundTaskStore
from agentao.embedding import build_from_environment
from agentao.plan import PlanPhase, PlanSession

from .support.permissions import put_in_plan_mode
from .support.subagents import make_parent

# Agentao here writes to the process cwd: see ``isolated_cwd`` in conftest.py.
pytestmark = pytest.mark.usefixtures("isolated_cwd", "isolated_home", "isolated_skill_dirs")


def _make_agent():
    with patch("agentao.agent.LLMClient") as mock_llm_client:
        mock_llm_client.return_value.logger = Mock()
        mock_llm_client.return_value.model = "gpt-4"
        return Agentao(working_directory=Path.cwd())


def test_plan_mode_prompt_replaces_autonomous_completion_language():
    agent = _make_agent()

    normal_prompt = agent._build_system_prompt()
    assert "Work autonomously until the task is complete." in normal_prompt
    assert "Use a tool only when it materially improves correctness" in normal_prompt

    put_in_plan_mode(agent)
    plan_prompt = agent._build_system_prompt()
    assert "Work autonomously until the task is complete." not in plan_prompt
    assert "Use a tool only when it materially improves correctness" not in plan_prompt
    assert "In plan mode, stop when the research and the proposal are complete." in plan_prompt
    assert "use tools only to research, inspect, and check facts" in plan_prompt


def test_plan_mode_lists_the_agents(tmp_path):
    """Delegation is allowed: a sub-agent inherits the PLAN preset."""
    parent = make_parent(tmp_path)
    try:
        parent.set_permission_mode("plan")
        assert "generalist" in parent._build_system_prompt()
    finally:
        parent.close()


def _call(name, **args):
    return ChatCompletionMessageToolCall(
        id=f"call-{name}", type="function",
        function={"name": name, "arguments": json.dumps(args)},
    )


@pytest.mark.parametrize("background", [False, True])
def test_a_sub_agent_in_plan_mode_plans_too(tmp_path, monkeypatch, background):
    """Launched through the parent's planner, it gets the plan prompt, reads,
    and cannot write."""
    (tmp_path / "notes.txt").write_text("the notes")
    target = tmp_path / "written.txt"
    seen = {}

    def chat(self, user_message, max_iterations=100, cancellation_token=None, images=None):
        seen["prompt"] = self._build_system_prompt() + self._build_volatile_tail()
        _, messages = self.tool_runner.execute([
            _call("read_file", file_path=str(tmp_path / "notes.txt")),
            _call("write_file", file_path=str(target), content="x"),
        ])
        seen["read"], seen["write"] = (m["content"] for m in messages)
        return ""

    monkeypatch.setattr(Agentao, "chat", chat)
    store = BackgroundTaskStore(persistence_dir=None)
    parent = make_parent(tmp_path, bg_store=store)
    try:
        parent.set_permission_mode("plan")
        parent.tool_runner.execute(
            [_call("agent_generalist", task="look", run_in_background=background)],
        )
        deadline = time.monotonic() + 10
        while "write" not in seen and time.monotonic() < deadline:
            time.sleep(0.02)
        while store.count_in_flight() and time.monotonic() < deadline:
            time.sleep(0.02)
    finally:
        parent.close()

    assert "You are in plan mode." in seen["prompt"]
    assert "Work autonomously until the task is complete." not in seen["prompt"]
    assert "the notes" in seen["read"]
    assert "not permitted" in seen["write"]
    assert not target.exists()


# ── ``plan_session=`` is accepted and ignored until 0.7.0 ─────────────────


def _bare(tmp_path, **kwargs):
    return Agentao(working_directory=tmp_path, api_key="k",
                   base_url="https://test.local/v1", model="m", **kwargs)


def _factory(tmp_path, **kwargs):
    return build_from_environment(tmp_path, api_key="k",
                                  base_url="https://test.local/v1", model="m", **kwargs)


@pytest.mark.parametrize("build", [_bare, _factory])
def test_a_plan_session_warns_once_and_has_no_effect(tmp_path, build):
    session = PlanSession(phase=PlanPhase.ACTIVE)
    with pytest.warns(DeprecationWarning) as caught:
        agent = build(tmp_path, plan_session=session)
    try:
        (warning,) = [w for w in caught if "plan_session" in str(w.message)]
        assert 'set_permission_mode("plan")' in str(warning.message)
        # The caller's line, not the package's: Python hides the latter.
        assert Path(agentao.__file__).parent not in Path(warning.filename).parents
        assert agent._plan_mode is False
        assert "plan mode" not in agent._build_volatile_tail()
    finally:
        agent.close()


@pytest.mark.parametrize("build", [_bare, _factory])
@pytest.mark.parametrize("kwargs", [{}, {"plan_session": None}])
def test_no_plan_session_does_not_warn(tmp_path, build, kwargs):
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        build(tmp_path, **kwargs).close()
    assert not [w for w in caught if "plan_session" in str(w.message)]
