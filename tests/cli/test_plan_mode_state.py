"""The CLI reads "are we planning" from the engine, and remembers the way back.

docs/design/plan-mode-retirement.md §4.1: one test per place in its table, with
plan mode entered by ``/plan`` and by a host that only switched the engine.
"""

from __future__ import annotations

from functools import partial
from unittest.mock import patch

import pytest

from tests.support.project_settings import saved_settings, write_settings

from agentao.cli.commands import handle_mode_command, handle_plan_command
from agentao.cli.commands.goal import _loop_blocked_reason
from agentao.cli.commands.reset import _reset_session
from agentao.cli.input_loop import _bg_wake_sequence, get_status_toolbar, get_user_input
from agentao.cli.plan_mode import in_plan_mode, leave_plan_mode
from agentao.embedding import build_from_environment
from agentao.permissions import PermissionMode

READ_ONLY = PermissionMode.READ_ONLY
WRITE = PermissionMode.WORKSPACE_WRITE
FULL = PermissionMode.FULL_ACCESS


@pytest.fixture
def cli(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    with patch("agentao.cli.app.load_env_files"), \
            patch("agentao.cli.subcommands._load_and_register_plugins"):
        from agentao.cli import AgentaoCLI
        cli = AgentaoCLI(agent_factory=partial(
            build_from_environment, working_directory=tmp_path / "proj"))
    yield cli
    cli.agent.close()


def _by_command(cli):
    handle_plan_command(cli, "")


def _by_host(cli):
    cli.agent.set_permission_mode("plan")


@pytest.fixture(params=[_by_command, _by_host], ids=["command", "host"])
def planning(cli, request):
    request.param(cli)
    assert in_plan_mode(cli)
    return cli


@pytest.fixture
def said():
    """What the plan command prints, one string per ``print``."""
    lines = []
    with patch("agentao.cli.commands.planning.console") as console:
        console.print.side_effect = lambda *a, **k: lines.append(" ".join(map(str, a)))
        yield lines


def _mode(cli):
    engine = cli.agent.permission_engine.active_mode
    assert cli.agent.tool_runner.readonly_active() is (engine is READ_ONLY)
    return engine


# ── the readers ──────────────────────────────────────────────────────────


def test_mode_is_refused(planning):
    handle_mode_command(planning, "full-access")
    assert _mode(planning) is PermissionMode.PLAN


def test_goal_is_refused(planning):
    assert "plan mode is active" in _loop_blocked_reason(planning)


def test_the_confirmation_prompt_always_asks_and_grants_nothing(planning):
    planning.allow_all_tools = True
    with patch("agentao.cli.transport.readchar.readkey", side_effect=["2", "3"]):
        assert planning.confirm_tool_execution("web_fetch", "d", {}) is False
    assert _mode(planning) is PermissionMode.PLAN


def test_the_prompt_and_the_toolbar_say_plan(planning):
    with patch.object(planning, "_prompt_session") as session:
        get_user_input(planning)
    assert "[plan]" in session.prompt.call_args.args[0].value
    assert "plan" in get_status_toolbar(planning).value


def test_a_background_agent_does_not_wake_the_prompt(cli):
    store = cli.agent.bg_store
    store.register("a", "worker", "task")
    store.mark_running("a")
    store.update("a", status="completed", result="r")
    assert _bg_wake_sequence(cli) is not None
    _by_host(cli)
    assert _bg_wake_sequence(cli) is None


def test_a_reset_ends_plan_mode_and_a_held_grant(planning):
    planning._plan_held_grant = True
    with patch.object(planning, "on_session_end"), patch.object(planning, "on_session_start"):
        _reset_session(planning)
    assert _mode(planning) is WRITE
    assert planning.current_mode is WRITE
    assert planning.allow_all_tools is False
    assert planning._plan_held_grant is False


# ── the way back ─────────────────────────────────────────────────────────


@pytest.mark.parametrize("mode", [READ_ONLY, WRITE, FULL])
def test_leaving_restores_the_mode_from_before(cli, mode, said):
    cli._apply_mode(mode)
    handle_plan_command(cli, "")
    assert _mode(cli) is PermissionMode.PLAN
    said.clear()
    with patch.object(cli.agent, "chat") as chat:
        handle_plan_command(cli, "")
    chat.assert_not_called()            # leaving starts no implementation
    assert _mode(cli) is mode and cli.current_mode is mode
    assert cli.allow_all_tools is False
    text = " ".join(said)
    assert "Plan mode OFF" in text and mode.value in text
    assert "allow all tools" not in text


@pytest.mark.parametrize("mode", [READ_ONLY, WRITE])
def test_leaving_says_that_a_held_grant_is_in_force_again(cli, mode, said):
    cli._apply_mode(mode)
    with patch("agentao.cli.transport.readchar.readkey", return_value="2"):
        assert cli.confirm_tool_execution("web_fetch", "d", {}) is True
    handle_plan_command(cli, "")
    assert cli.allow_all_tools is False
    said.clear()
    handle_plan_command(cli, "")
    assert _mode(cli) is mode and cli.allow_all_tools is True
    assert "allow all tools" in " ".join(said)


@pytest.mark.parametrize("args", ["show", "implement", "clear", "history", "add OAuth [/x]"])
@pytest.mark.parametrize("enter", [None, _by_command, _by_host], ids=["off", "command", "host"])
def test_an_argument_changes_nothing(cli, said, args, enter):
    root = cli.agent.working_directory
    plan = root / ".agentao" / "plan.md"
    old = root / ".agentao" / "plan-history" / "20260101-000000.md"
    old.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text("old plan")
    old.write_text("older plan")
    if enter:
        enter(cli)
    before = (_mode(cli), cli.current_mode, cli.allow_all_tools)
    said.clear()
    with patch.object(cli.agent, "chat") as chat:
        handle_plan_command(cli, args)
    chat.assert_not_called()
    assert (_mode(cli), cli.current_mode, cli.allow_all_tools) == before
    text = " ".join(said)
    assert "did not change" in text
    assert ("was removed" in text) is (args in ("show", "implement", "clear", "history"))
    assert f"Plan mode is {'ON' if enter else 'OFF'}" in text
    assert (plan.read_text(), old.read_text()) == ("old plan", "older plan")


@pytest.mark.parametrize("mode", [READ_ONLY, WRITE, FULL])
def test_leaving_a_hosts_plan_mode_restores_the_sessions_own_mode(cli, mode):
    """Not the saved mode: another session of the project may have widened it."""
    cli._apply_mode(mode)
    other = FULL if mode is READ_ONLY else READ_ONLY
    write_settings(cli.agent.working_directory, {"mode": other.value})
    _by_host(cli)
    handle_plan_command(cli, "")
    assert _mode(cli) is mode and cli.current_mode is mode


def test_leaving_a_hosts_plan_mode_ends_a_live_grant(cli):
    """The grant's own full access was never saved, so it is not restored."""
    with patch("agentao.cli.transport.readchar.readkey", return_value="2"):
        assert cli.confirm_tool_execution("write_file", "d", {}) is True
    _by_host(cli)
    leave_plan_mode(cli)
    assert _mode(cli) is WRITE
    assert cli.allow_all_tools is False


def test_plan_mode_is_never_restored(cli):
    _by_command(cli)
    cli.current_mode = PermissionMode.PLAN
    leave_plan_mode(cli)
    assert _mode(cli) is WRITE


def test_an_error_reading_the_mode_under_the_grant_still_leaves(cli):
    write_settings(cli.agent.working_directory, {"mode": "read-only"})
    _by_host(cli)
    cli.current_mode, cli.allow_all_tools = FULL, True
    with patch.object(cli, "_mode_before_grant", side_effect=RuntimeError("boom")):
        leave_plan_mode(cli)
    assert _mode(cli) is READ_ONLY


def test_a_host_can_end_plan_mode(cli):
    _by_command(cli)
    cli.agent.set_permission_mode("read-only")      # a host, not the CLI
    assert not in_plan_mode(cli)
    handle_plan_command(cli, "")            # so this enters, it does not leave
    assert in_plan_mode(cli)

    leave_plan_mode(cli)
    cli._apply_mode(READ_ONLY)
    _by_command(cli)
    assert cli.current_mode is READ_ONLY
    handle_plan_command(cli, "")
    assert _mode(cli) is READ_ONLY


def test_plan_mode_is_not_saved(cli):
    write_settings(cli.agent.working_directory, {"mode": "read-only"})
    _by_command(cli)
    assert saved_settings(cli.agent.working_directory) == {"mode": "read-only"}


# ── the prompt ───────────────────────────────────────────────────────────


def test_the_model_gets_the_short_prompt_and_no_plan_tools(planning):
    tail = planning.agent._build_volatile_tail()
    assert "You are in plan mode." in tail and "plan_save" not in tail
    assert not {"plan_save", "plan_finalize"} & set(planning.agent.tools.tools)


# ── a held grant left behind when a host ended plan mode ─────────────────────


def _grant_then_plan_then_host_leaves(cli):
    with patch("agentao.cli.transport.readchar.readkey", return_value="2"):
        assert cli.confirm_tool_execution("write_file", "d", {}) is True
    _by_command(cli)
    assert cli._plan_held_grant is True
    cli.agent.set_permission_mode("workspace-write")


def test_a_mode_switch_ends_a_held_grant(cli):
    """Else a later exit would bring back a grant that ``/mode`` ended."""
    _grant_then_plan_then_host_leaves(cli)
    handle_mode_command(cli, "read-only")
    _by_host(cli)
    leave_plan_mode(cli)
    assert _mode(cli) is READ_ONLY
    assert cli.allow_all_tools is False


def test_resume_ends_a_held_grant(cli):
    """The grant in it belongs to the previous conversation."""
    from agentao.cli.commands.sessions import _drop_session_grant

    _grant_then_plan_then_host_leaves(cli)
    _drop_session_grant(cli)
    assert cli.current_mode is WRITE       # not the grant's full access
    _by_host(cli)
    leave_plan_mode(cli)
    assert cli.allow_all_tools is False


def test_a_held_grant_does_not_approve_after_a_host_ends_plan_mode(cli):
    """``current_mode`` said full-access, so the prompt was skipped."""
    _grant_then_plan_then_host_leaves(cli)
    with patch("agentao.cli.transport.readchar.readkey", return_value="3"):
        assert cli.confirm_tool_execution("web_fetch", "d", {}) is False


@pytest.mark.parametrize("through_plan", [False, True])
def test_the_prompt_is_not_skipped_once_a_host_narrows_the_mode(cli, through_plan):
    """The shortcut read ``current_mode``, which a host's switch leaves behind."""
    handle_mode_command(cli, "full-access")
    assert cli.confirm_tool_execution("run_shell_command", "d", {}) is True
    if through_plan:
        _by_command(cli)
    cli.agent.set_permission_mode("workspace-write")
    with patch("agentao.cli.transport.readchar.readkey", return_value="3"):
        assert cli.confirm_tool_execution("run_shell_command", "d", {}) is False
