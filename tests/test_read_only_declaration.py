"""Read-only mode runs a tool only when ``is_read_only`` is a real ``True``.

A host tool that forgets ``@property`` answers a bound method. That is truthy,
so the gate took a tool that writes for a read-only one. The runs go through
the real ``ToolRunner``, and the default transport approves every
confirmation, so a tool that did not run was denied, not declined.
"""

from __future__ import annotations

import pytest

from agentao.permissions import PermissionEngine, PermissionMode

from .support.permissions import allow
from .support.tool_calls import make_tool_call
from .support.tools import NamedTool, make_dummy_agent

NAME = "host_act"


def _method(answer):
    def is_read_only(self):
        return answer
    return is_read_only


def _raises(self):
    raise RuntimeError("no answer")


def _run(tmp_path, declaration, enter):
    calls = []

    class _Host(NamedTool):
        is_read_only = declaration

        def execute(self, **kwargs):
            calls.append(kwargs)
            return "ran"

    agent = make_dummy_agent(
        tmp_path,
        permission_engine=PermissionEngine(project_root=tmp_path, rules=[allow(NAME)]),
    )
    try:
        agent.tools.register(_Host(NAME))
        enter(agent)
        _, messages = agent.tool_runner.execute([make_tool_call("c1", NAME, "{}")])
    finally:
        agent.close()
    return calls, messages[0]["content"]


#: Both switches enforce the mode: the engine alone (ACP, a host), or the flag.
SWITCHES = {
    "engine": lambda a: a.permission_engine.set_mode(PermissionMode.READ_ONLY),
    "flag": lambda a: a.tool_runner.set_readonly_mode(True),
}


@pytest.mark.parametrize("switch", SWITCHES)
@pytest.mark.parametrize(
    "declaration",
    [_method(False), _method(True), property(_raises), property(_method(1)), False],
    ids=["bare-method", "bare-method-true", "raises", "truthy", "false"],
)
def test_a_tool_without_a_real_true_is_blocked(tmp_path, declaration, switch):
    calls, content = _run(tmp_path, declaration, SWITCHES[switch])
    assert calls == []
    assert content.startswith("[Readonly mode]")


@pytest.mark.parametrize("switch", SWITCHES)
@pytest.mark.parametrize(
    "declaration", [property(_method(True)), True], ids=["property", "attribute"],
)
def test_a_read_only_tool_still_runs(tmp_path, declaration, switch):
    calls, content = _run(tmp_path, declaration, SWITCHES[switch])
    assert len(calls) == 1
    assert "ran" in content


def test_other_modes_do_not_read_the_declaration(tmp_path):
    calls, _ = _run(tmp_path, property(_raises), lambda a: None)
    assert len(calls) == 1
