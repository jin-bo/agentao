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


def test_plan_shows_the_status_and_does_not_enter_twice(planning):
    planning._plan_held_grant = True
    handle_plan_command(planning, "")
    assert planning._plan_held_grant is True
    assert _mode(planning) is PermissionMode.PLAN


def test_a_reset_ends_plan_mode_and_a_held_grant(planning):
    planning._plan_held_grant = True
    with patch.object(planning, "on_session_end"), patch.object(planning, "on_session_start"):
        _reset_session(planning)
    assert _mode(planning) is WRITE
    assert planning.current_mode is WRITE
    assert planning.allow_all_tools is False
    assert planning._plan_held_grant is False
    assert not planning._plan_session.is_active


# ── the way back ─────────────────────────────────────────────────────────


@pytest.mark.parametrize("leave", ["implement", "clear"])
@pytest.mark.parametrize("mode", [READ_ONLY, WRITE, FULL])
def test_leaving_restores_the_mode_from_before(cli, mode, leave):
    cli._apply_mode(mode)
    handle_plan_command(cli, "")
    assert _mode(cli) is PermissionMode.PLAN
    handle_plan_command(cli, leave)
    assert _mode(cli) is mode and cli.current_mode is mode
    assert cli.allow_all_tools is False
    assert not cli._plan_session.is_active


@pytest.mark.parametrize("leave", ["implement", "clear"])
@pytest.mark.parametrize("mode", [READ_ONLY, WRITE, FULL])
def test_leaving_a_hosts_plan_mode_restores_the_sessions_own_mode(cli, mode, leave):
    """Not the saved mode: another session of the project may have widened it."""
    cli._apply_mode(mode)
    other = FULL if mode is READ_ONLY else READ_ONLY
    write_settings(cli.agent.working_directory, {"mode": other.value})
    _by_host(cli)
    handle_plan_command(cli, leave)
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
    handle_plan_command(cli, "implement")           # "Not in plan mode."
    assert _mode(cli) is READ_ONLY

    cli._apply_mode(READ_ONLY)
    _by_command(cli)
    assert cli.current_mode is READ_ONLY
    handle_plan_command(cli, "implement")
    assert _mode(cli) is READ_ONLY


def test_plan_mode_is_not_saved(cli):
    write_settings(cli.agent.working_directory, {"mode": "read-only"})
    _by_command(cli)
    assert saved_settings(cli.agent.working_directory) == {"mode": "read-only"}


# ── the prompt ───────────────────────────────────────────────────────────


def test_only_a_draft_session_gets_the_old_prompt(cli):
    """It demands ``plan_save``. A host's switch opened no draft."""
    _by_host(cli)
    assert "You are in plan mode." in cli.agent._build_volatile_tail()
    leave_plan_mode(cli)
    _by_command(cli)
    assert "=== PLAN MODE ===" in cli.agent._build_volatile_tail()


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


def test_the_draft_tools_are_offered_only_to_a_draft_session(cli):
    """Without one, both answer "Error: not in plan mode."."""
    def offered():
        tools = cli.agent.tools.to_openai_format(plan_mode=cli.agent._plan_draft_open)
        return {t["function"]["name"] for t in tools} & {"plan_save", "plan_finalize"}

    _by_host(cli)
    assert offered() == set()
    leave_plan_mode(cli)
    _by_command(cli)
    assert offered() == {"plan_save", "plan_finalize"}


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
