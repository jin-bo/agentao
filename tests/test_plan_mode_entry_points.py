"""Every way into plan mode tells the model it is planning.

Only ``/plan`` used to: ``agentao run --permission-mode plan``, ACP
``session/set_mode`` and ``set_permission_mode("plan")`` switched the engine
and left the prompt saying "work autonomously until the task is complete"
(docs/design/plan-mode-retirement.md §2, §4.2). The assertions are on the
request that reaches the model.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from agentao import Agentao
from agentao.acp import session_set_mode as acp_set_mode
from agentao.acp.models import AcpSessionState
from agentao.permissions import PermissionEngine, PermissionMode, is_plan_mode

from .support.acp_server import make_initialized_server

AUTONOMOUS = "Work autonomously until the task is complete."
SHORT_PROMPT = (
    "You are in plan mode.\n"
    "Research the task and propose an approach.\n"
    "Use tools only to inspect and verify information.\n"
    "The shell accepts one simple read-only command per call, for example "
    "`git --no-pager diff`, `ls` or `grep`. It denies pipes, `&&`, quotes, "
    "redirection, globs, and commands that run programs or tests.\n"
    "List unresolved decisions as open questions in the proposal.\n"
    "Do not implement changes. Stop when the proposal is ready for review."
)


def _agent(tmp_path, sent, **kwargs):
    kwargs.setdefault("permission_engine", PermissionEngine(project_root=tmp_path, rules=[]))
    agent = Agentao(
        api_key="k", base_url="https://test.local/v1", model="m",
        working_directory=tmp_path, **kwargs,
    )

    def _call(messages, tools, token):
        sent.append("\n".join(str(m.get("content", "")) for m in messages))
        message = SimpleNamespace(content="done", tool_calls=None, reasoning_content=None)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=message, finish_reason="stop")],
            usage=None, model="m",
        )

    agent._llm_call = _call
    return agent


def _via_sdk(tmp_path, sent, monkeypatch):
    agent = _agent(tmp_path, sent)
    agent.set_permission_mode("plan")
    agent.chat("go")
    agent.close()


def _via_acp(tmp_path, sent, monkeypatch):
    agent = _agent(tmp_path, sent)
    server = make_initialized_server()
    state = AcpSessionState(session_id="s")
    state.agent = agent
    server.sessions.create(state)
    acp_set_mode.handle_session_set_mode(server, {"sessionId": "s", "modeId": "plan"})
    agent.chat("go")
    agent.close()


def _via_run(tmp_path, sent, monkeypatch):
    from agentao.cli import run

    from .test_run_subcommand import _build_args, _no_stdin

    monkeypatch.setattr(
        "agentao.embedding.build_from_environment",
        lambda **kw: _agent(tmp_path, sent, transport=kw["transport"]),
    )
    _no_stdin(monkeypatch)
    args = _build_args(prompt="go", permission_mode="plan", output_format="text")
    assert run._execute_with_args(args) == 0


@pytest.mark.parametrize("enter", [_via_sdk, _via_acp, _via_run])
def test_the_request_says_it_is_planning(tmp_path, monkeypatch, enter):
    monkeypatch.chdir(tmp_path)
    sent = []
    enter(tmp_path, sent, monkeypatch)

    (request,) = sent
    assert SHORT_PROMPT in request
    assert AUTONOMOUS not in request


def test_leaving_plan_mode_drops_the_prompt(tmp_path):
    sent = []
    agent = _agent(tmp_path, sent)
    before = agent._build_system_prompt()
    agent.set_permission_mode("plan")
    agent.set_permission_mode("workspace-write")
    agent.chat("go")
    assert SHORT_PROMPT not in sent[0] and AUTONOMOUS in sent[0]
    assert agent._build_system_prompt() == before
    agent.close()


def test_plan_mode_does_not_ask_for_todo_write(tmp_path):
    """The preset denies it. The list itself still shows."""
    agent = _agent(tmp_path, [])
    agent.todo_tool.execute(todos=[{"content": "step one", "status": "pending"}])
    assert "3. Use todo_write" in agent._build_system_prompt()
    assert "todo_write" in agent._build_volatile_tail()

    agent.set_permission_mode("plan")
    prompt, tail = agent._build_system_prompt(), agent._build_volatile_tail()

    assert "todo_write" not in prompt and "todo_write" not in tail
    assert "step one" in tail
    protocol = prompt.split("=== Execution Protocol ===")[1].split("###")[0]
    assert [line[:2] for line in protocol.splitlines() if line[:1].isdigit()] == [
        "1.", "2.", "3.", "4.",
    ]
    agent.close()


def test_a_history_with_the_old_plan_tools_still_runs(tmp_path):
    """A session saved before 0.6.1 can hold calls to ``plan_save``."""
    sent = []
    agent = _agent(tmp_path, sent)
    agent.messages = [
        {"role": "user", "content": "plan it"},
        {"role": "assistant", "content": "", "tool_calls": [{
            "id": "c1", "type": "function",
            "function": {"name": "plan_save", "arguments": '{"content": "# Plan"}'},
        }]},
        {"role": "tool", "tool_call_id": "c1", "name": "plan_save",
         "content": "Draft saved. draft_id: 1"},
        {"role": "assistant", "content": "saved"},
    ]
    assert agent.chat("go on") == "done"
    assert "Draft saved. draft_id: 1" in sent[0]
    agent.close()


def test_without_an_engine_it_is_not_plan_mode(tmp_path):
    agent = _agent(tmp_path, [], permission_engine=None)
    assert agent.permission_engine is None and agent._plan_mode is False
    agent.close()


def test_is_plan_mode_reads_only_a_real_mode():
    class _Raises:
        @property
        def active_mode(self):
            raise RuntimeError("no mode")

    assert is_plan_mode(SimpleNamespace(active_mode=PermissionMode.PLAN)) is True
    assert is_plan_mode(SimpleNamespace(active_mode="plan")) is False
    assert is_plan_mode(SimpleNamespace()) is False
    assert is_plan_mode(_Raises()) is True
