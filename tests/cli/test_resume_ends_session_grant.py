"""``/sessions resume`` ends the "2 = allow all this session" grant.

Answering "2" at a confirmation prompt switches the session to full-access
without saving it. ``/clear`` and ``/new`` end that grant, but a resume kept
it, so the resumed conversation ran every tool without asking. A successful
resume now restores the saved mode (the grant was never saved); a failed one
changes nothing; the saved settings are never written.
"""

from __future__ import annotations

from functools import partial
from pathlib import Path
from unittest.mock import patch

import pytest

from tests.support.project_settings import saved_settings, user_file, write_settings

from agentao.cli.plan_mode import enter_plan_mode, leave_plan_mode
from agentao.embedding import build_from_environment, save_session
from agentao.permissions import PermissionDecision, PermissionMode
from agentao.runtime.permission_mode import apply_permission_mode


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


def _grant_all(cli) -> None:
    """What answering "2" at the confirmation prompt does (``cli/transport.py``)."""
    cli.allow_all_tools = True
    cli.current_mode = PermissionMode.FULL_ACCESS
    apply_permission_mode(cli.agent, PermissionMode.FULL_ACCESS, cause="cli-allow-all")
    cli.readonly_mode = False


def _saved(cli) -> Path:
    save_session([{"role": "user", "content": "from yesterday"}], "m",
                 session_id="older", project_root=cli.agent.working_directory)
    # The user's settings for the project (T4b), not the project's file.
    return user_file()


@pytest.mark.parametrize(("saved", "expected"), [
    ({"mode": "read-only"}, PermissionMode.READ_ONLY),
    ({"mode": "plan"}, PermissionMode.WORKSPACE_WRITE),
    ({"mode": "bogus"}, PermissionMode.WORKSPACE_WRITE),
    ({}, PermissionMode.WORKSPACE_WRITE),
])
def test_a_resume_ends_the_grant_and_restores_the_saved_mode(cli, saved, expected):
    from agentao.cli.commands import resume_session

    settings = _saved(cli)
    write_settings(cli.agent.working_directory, saved)
    before = settings.read_text()
    _grant_all(cli)

    resume_session(cli, "older")

    assert cli.allow_all_tools is False
    assert cli.current_mode is expected
    assert cli.agent.permission_engine.active_mode is expected
    assert cli.agent.tool_runner.readonly_active() is (expected is PermissionMode.READ_ONLY)
    assert cli.readonly_mode is (expected is PermissionMode.READ_ONLY)
    assert settings.read_text() == before                  # nothing written


def test_a_failed_resume_keeps_the_grant(cli):
    from agentao.cli.commands import resume_session

    _saved(cli)
    _grant_all(cli)

    resume_session(cli, "no-such-session")

    assert cli.allow_all_tools is True
    assert cli.agent.permission_engine.active_mode == PermissionMode.FULL_ACCESS


def test_a_resume_without_a_grant_leaves_the_mode_alone(cli):
    from agentao.cli.commands import resume_session

    _saved(cli)
    cli._apply_mode(PermissionMode.FULL_ACCESS)             # chosen with /mode, and saved

    resume_session(cli, "older")

    assert cli.current_mode == PermissionMode.FULL_ACCESS
    assert cli.agent.permission_engine.active_mode == PermissionMode.FULL_ACCESS


def test_a_grant_held_for_plan_exit_is_dropped_too(cli):
    from agentao.cli.commands import resume_session

    settings = _saved(cli)
    write_settings(cli.agent.working_directory, {"mode": "workspace-write"})
    _grant_all(cli)
    enter_plan_mode(cli)

    resume_session(cli, "older")
    assert cli.agent.permission_engine.active_mode is PermissionMode.PLAN

    assert leave_plan_mode(cli) is PermissionMode.WORKSPACE_WRITE
    assert cli.allow_all_tools is False


def test_the_mode_restored_is_the_one_in_force_when_2_was_pressed(cli):
    """Not a re-read of the saved settings, which may not hold it (a save that
    failed, another process's edit): restoring that could loosen the mode."""
    from agentao.cli.commands import resume_session

    settings = _saved(cli)
    write_settings(cli.agent.working_directory, {"mode": "workspace-write"})
    cli.current_mode = PermissionMode.READ_ONLY            # in force, not saved
    apply_permission_mode(cli.agent, PermissionMode.READ_ONLY, cause="cli")
    _press_2(cli)

    resume_session(cli, "older")

    assert cli.current_mode == PermissionMode.READ_ONLY
    assert cli.agent.permission_engine.active_mode == PermissionMode.READ_ONLY


def test_a_grant_live_during_plan_is_dropped_and_plan_stays(cli):
    """The prompt no longer gives a grant inside /plan. If one is live there
    anyway, resume puts the engine back on the PLAN preset, and the grant held
    for plan exit goes too."""
    from agentao.cli.commands import resume_session

    _saved(cli)
    write_settings(cli.agent.working_directory, {"mode": "workspace-write"})
    cli.current_mode = PermissionMode.READ_ONLY            # in force, not saved
    apply_permission_mode(cli.agent, PermissionMode.READ_ONLY, cause="cli")
    _press_2(cli)
    enter_plan_mode(cli)
    _grant_all(cli)
    # The grant moved the engine out of PLAN; put it back, grant still live.
    apply_permission_mode(cli.agent, PermissionMode.PLAN, cause="host")

    resume_session(cli, "older")

    assert cli.allow_all_tools is False
    assert cli.agent.permission_engine.active_mode == PermissionMode.PLAN
    # The mode before the "2", not the saved one and not full-access.
    assert leave_plan_mode(cli) is PermissionMode.READ_ONLY
    assert cli.allow_all_tools is False


def _confirm(cli, *keys):
    """Answer the real prompt with ``keys``; return the answer and what it printed.

    A key past the last one raises, so an ignored key cannot loop forever.
    """
    from agentao.cli.transport import confirm_tool_execution

    with patch("agentao.cli.transport.readchar.readkey", side_effect=list(keys)), \
            patch("agentao.cli.transport.console") as console:
        answer = confirm_tool_execution(cli, "web_fetch", "d", {"url": "https://example.com"})
    return answer, "\n".join(str(c.args[0]) for c in console.print.call_args_list if c.args)


@pytest.mark.parametrize("held", [False, True], ids=["no-grant", "grant-before-plan"])
def test_plan_mode_offers_no_session_grant(cli, held):
    """"2" inside /plan moved the engine to full-access, so the next write ran."""
    from agentao.cli.commands import handle_plan_command

    if held:
        _press_2(cli)
    handle_plan_command(cli, "")

    # "2" is ignored, so "3" is the answer. Neither auto-approved nor granted.
    answer, printed = _confirm(cli, "2", "3")

    assert answer is False
    assert "allow all tools" not in printed and "Press 1 or 3" in printed
    assert cli.allow_all_tools is False
    engine = cli.agent.permission_engine
    assert engine.active_mode is PermissionMode.PLAN
    assert engine.decide("write_file", {"file_path": "x"}) is PermissionDecision.DENY
    # "1" still approves the one call, and the mode stays.
    assert _confirm(cli, "1")[0] is True
    assert engine.active_mode is PermissionMode.PLAN


def _press_2(cli) -> None:
    """Press "2" through the real prompt in ``cli/transport.py``."""
    from agentao.cli.transport import confirm_tool_execution

    with patch("agentao.cli.transport.readchar.readkey", return_value="2"):
        assert confirm_tool_execution(cli, "write_file", "d", {"file_path": "x"}) is True


@pytest.mark.parametrize("leave", ["clear", "implement"])
def test_leaving_plan_restores_the_same_mode_as_a_resume(cli, leave):
    """Both ways of ending the grant restore the mode before "2" (#676).

    The save of ``read-only`` failed, so the saved settings still say
    ``workspace-write``. Leaving ``/plan`` used to read the file.
    """
    from agentao.cli.commands import handle_plan_command, resume_session

    settings = _saved(cli)
    write_settings(cli.agent.working_directory, {"mode": "workspace-write"})
    with patch.object(cli, "_save_settings"):              # every save fails
        cli._apply_mode(PermissionMode.READ_ONLY)
        _press_2(cli)
        handle_plan_command(cli, "")
        handle_plan_command(cli, leave)

        assert cli.current_mode is PermissionMode.READ_ONLY
        assert cli.agent.permission_engine.active_mode is PermissionMode.READ_ONLY
        assert cli.allow_all_tools is True                 # the grant goes on
        # ...and a resume that ends it later still knows the mode under it.
        resume_session(cli, "older")

    assert cli.allow_all_tools is False
    assert cli.current_mode is PermissionMode.READ_ONLY
    assert cli.agent.permission_engine.active_mode is PermissionMode.READ_ONLY
    assert saved_settings(cli.agent.working_directory) == {"mode": "workspace-write"}


def test_a_resume_after_approving_a_plan_keeps_the_approved_mode(cli):
    """Approving a plan leaves read-only for workspace-write under the grant;
    a resume that ends the grant later keeps workspace-write (#676 review)."""
    from agentao.cli.commands import handle_plan_command, resume_session
    from agentao.cli.input_loop import _handle_plan_approval

    _saved(cli)
    with patch.object(cli, "_save_settings"):
        cli._apply_mode(PermissionMode.READ_ONLY)
        _press_2(cli)
        handle_plan_command(cli, "")
        with patch("agentao.cli.input_loop.readchar.readkey", return_value="y"), \
                patch.object(cli.agent, "chat", return_value="done"):
            _handle_plan_approval(cli)
        assert cli.allow_all_tools is True
        assert cli.agent.permission_engine.active_mode is PermissionMode.WORKSPACE_WRITE

        resume_session(cli, "older")

    assert cli.allow_all_tools is False
    assert cli.current_mode is PermissionMode.WORKSPACE_WRITE
    assert cli.agent.permission_engine.active_mode is PermissionMode.WORKSPACE_WRITE
