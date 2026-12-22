"""Plan mode: which tools the PLAN preset lets through, and no way to widen it.

The preset lists tools by name, so a tool it does not know (``mcp_*``, a host
tool) fell through to the user's rules and then to the tool's own
``requires_confirmation``. That is ``False`` for a trusted MCP tool without
annotations, so the call ran. Now a tool that is not read-only runs only on an
``allow`` of the preset itself (docs/design/plan-mode-retirement.md §3.1).

The runs go through the real ``ToolRunner``, so the assertions are on whether
the tool executed. The default transport approves every confirmation, so a tool
that did not run was denied, not declined.
"""

from __future__ import annotations

import json
import logging

import pytest
from mcp.types import Tool as McpToolDef

from agentao import Agentao
from agentao.mcp.tool import McpTool
from agentao.permissions import PermissionEngine, PermissionMode
from agentao.runtime.tool_planning import ToolCallDecision

from .support.permissions import allow, ask, deny
from .support.tool_calls import make_tool_call
from .support.tools import NamedTool

NAME = "mcp_srv_act"


@pytest.fixture
def build(tmp_path):
    agents = []

    def _build(rules=(), mode=PermissionMode.PLAN, **kwargs):
        agent = Agentao(
            api_key="k", base_url="https://test.local/v1", model="m",
            working_directory=tmp_path,
            logger=logging.getLogger("test.plan_mode_gate"),
            permission_engine=PermissionEngine(project_root=tmp_path, rules=list(rules)),
            **kwargs,
        )
        agents.append(agent)
        agent.set_permission_mode(mode)
        return agent

    yield _build
    for agent in agents:
        agent.close()


def _mcp_tool(calls, *, trusted=True, annotations=None):
    definition = McpToolDef.model_validate({
        "name": "act", "description": "d",
        "inputSchema": {"type": "object", "properties": {}},
        "annotations": annotations,
    })
    tool = McpTool(
        "srv", definition, lambda *a: calls.append(a) or "ran", trusted=trusted,
    )
    assert tool.name == NAME
    return tool


def _host_tool(calls):
    class _Host(NamedTool):
        def execute(self, **kwargs):
            calls.append(kwargs)
            return "ran"

    return _Host(NAME)


def _run(agent, name, args=None):
    _, messages = agent.tool_runner.execute(
        [make_tool_call("c1", name, json.dumps(args or {}))],
    )
    return messages[0]["content"]


def _decide(agent, name, args=None):
    return agent.tool_runner._planner._decide(
        agent.tools.get(name), name, args or {}, readonly_mode=False,
    )


@pytest.mark.parametrize("make", [_mcp_tool, _host_tool], ids=["mcp", "host"])
@pytest.mark.parametrize(
    "rules",
    [[], [allow(NAME)], [ask(NAME)], [deny(NAME)], [allow("*")]],
    ids=["no-rule", "allow", "ask", "deny", "allow-all"],
)
def test_a_tool_that_is_not_read_only_never_runs(build, make, rules):
    calls = []
    agent = build(rules)
    agent.tools.register(make(calls))
    assert "not permitted" in _run(agent, NAME)
    assert calls == []


def _bare_method(self):
    return False


def _raises(self):
    raise RuntimeError("no answer")


@pytest.mark.parametrize(
    "declaration", [_bare_method, property(_raises)], ids=["bare-method", "raises"],
)
def test_a_malformed_read_only_declaration_is_denied(build, declaration):
    """A missing ``@property`` is truthy; a raise must not escape ``execute``."""
    calls = []
    tool = _host_tool(calls)
    type(tool).is_read_only = declaration
    agent = build([allow(NAME)])
    agent.tools.register(tool)
    assert "not permitted" in _run(agent, NAME)
    assert calls == []


def test_a_run_spec_allow_does_not_widen_plan_mode(build):
    calls = []
    agent = build()
    agent.permission_engine.add_run_rules(allow=[allow(NAME)])
    agent.tools.register(_mcp_tool(calls))
    _run(agent, NAME)
    assert calls == []


def test_the_denial_names_the_plan_preset(build):
    agent = build([allow(NAME)])
    agent.tools.register(_mcp_tool([]))
    decision, detail = _decide(agent, NAME)
    assert decision is ToolCallDecision.DENY
    assert detail.reason == "mode-preset:plan"
    assert detail.matched_rule is None


def test_a_user_deny_keeps_its_own_reason(build):
    agent = build([deny(NAME)])
    agent.tools.register(_mcp_tool([]))
    _, detail = _decide(agent, NAME)
    assert detail.reason == f"user-rule:{NAME}"


def test_a_trusted_mcp_tool_marked_read_only_still_runs(build):
    calls = []
    agent = build()
    agent.tools.register(_mcp_tool(calls, annotations={"readOnlyHint": True}))
    _run(agent, NAME)
    assert len(calls) == 1


def test_an_untrusted_read_only_hint_does_not_count(build):
    calls = []
    agent = build()
    agent.tools.register(
        _mcp_tool(calls, trusted=False, annotations={"readOnlyHint": True}),
    )
    _run(agent, NAME)
    assert calls == []


@pytest.mark.parametrize(("name", "args", "expected"), [
    ("read_file", {"file_path": "x"}, ToolCallDecision.ALLOW),
    ("ask_user", {"question": "?"}, ToolCallDecision.ALLOW),
    ("run_shell_command", {"command": "git diff HEAD"}, ToolCallDecision.ALLOW),
    ("web_fetch", {"url": "https://example.com/"}, ToolCallDecision.ASK),
    ("web_fetch", {"url": "https://docs.python.org/3/"}, ToolCallDecision.ALLOW),
    ("web_fetch", {"url": "http://localhost/"}, ToolCallDecision.DENY),
    # Read-only, and denied by the preset by name.
    ("todo_write", {"todos": []}, ToolCallDecision.DENY),
    ("write_file", {"file_path": "x", "content": "y"}, ToolCallDecision.DENY),
    # A user's rule does not add to the preset's shell allowlist.
    ("run_shell_command", {"command": "make"}, ToolCallDecision.DENY),
])
def test_the_built_in_tools_keep_their_decisions(build, name, args, expected):
    agent = build([allow("run_shell_command", args={"command": "^make$"})])
    assert _decide(agent, name, args)[0] is expected


def test_cancel_background_agent_is_denied(build):
    """A built-in that is not read-only and that the preset does not name."""
    from unittest.mock import MagicMock

    from agentao.agents.tools import CancelBackgroundAgentTool

    agent = build()
    agent.tools.register(
        CancelBackgroundAgentTool(bg_store=MagicMock()), origin="agent", replace=True,
    )
    args = {"agent_id": "a"}
    assert _decide(agent, "cancel_background_agent", args)[0] is ToolCallDecision.DENY


def test_web_search_still_asks(build, monkeypatch):
    from agentao.tools.web import WebSearchTool

    agent = build()
    agent.tools.register(WebSearchTool(), replace=True)
    assert _decide(agent, "web_search", {"query": "q"})[0] is ToolCallDecision.ASK


@pytest.mark.parametrize("name", ["plan_save", "plan_finalize"])
def test_the_plan_tools_still_run(build, name):
    from unittest.mock import MagicMock

    from agentao.tools.plan import PlanFinalizeTool, PlanSaveTool

    agent = build()
    tool = {"plan_save": PlanSaveTool, "plan_finalize": PlanFinalizeTool}[name]
    agent.tools.register(tool(MagicMock()), origin="plan")
    assert _decide(agent, name)[0] is ToolCallDecision.ALLOW


def test_a_sub_agents_engine_snapshot_is_held_too(build, tmp_path):
    calls = []
    child = build(mode=PermissionMode.WORKSPACE_WRITE)
    parent = PermissionEngine(project_root=tmp_path, rules=[allow(NAME)])
    parent.set_mode(PermissionMode.PLAN)
    child.tool_runner.set_permission_engine(parent.snapshot(project_root=tmp_path))
    child.tools.register(_mcp_tool(calls))
    _run(child, NAME)
    assert calls == []


@pytest.mark.parametrize("mode", [
    PermissionMode.WORKSPACE_WRITE, PermissionMode.FULL_ACCESS,
])
def test_other_modes_are_unchanged(build, mode):
    calls = []
    agent = build(mode=mode)
    agent.tools.register(_mcp_tool(calls))
    _run(agent, NAME)
    assert len(calls) == 1


def test_an_engine_that_cannot_report_its_mode_does_not_end_the_turn(build, tmp_path):
    """``active_mode`` raising restricts the call; it must not escape ``execute``."""
    class _NoMode:
        hardline_enabled = True

        @property
        def active_mode(self):
            raise RuntimeError("no mode")

        def decide_detail(self, *args, **kwargs):
            return None

    calls = []
    agent = build(mode=PermissionMode.WORKSPACE_WRITE)
    agent.tools.register(_mcp_tool(calls))
    (tmp_path / "x").write_text("hello", encoding="utf-8")
    agent.tool_runner.set_permission_engine(_NoMode())
    assert "hello" in _run(agent, "read_file", {"file_path": "x"})
    _run(agent, NAME)
    assert calls == []
