"""T4b: project settings belong to the user (design §5.3, §6.2, §6.6).

- No field of a project's ``.agentao/settings.json`` is read, trusted project
  or not: not the mode, not ``agents``, ``replay``, ``goal`` or
  ``background_agents``.
- The settings live in ``~/.agentao/project_settings.json``, keyed by the
  working directory; ``/mode`` and ``/replay on|off`` write there.
- Migration (interactive CLI, once per directory) copies only a saved
  ``read-only``, never ``full-access``, and names every field it ignored.
"""

from __future__ import annotations

import json
import os
import threading
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from agentao.embedding import build_from_environment
from agentao.permissions import PermissionMode
from agentao.project_settings import (
    ProjectSettingsError,
    load_project_settings,
    migrate_legacy_settings,
    settings_key,
    update_project_settings,
)
from tests.support.project_settings import user_file as user_settings_path
from agentao.trust import decide
from tests.support.project_settings import (
    saved_settings,
    write_legacy,
    write_raw,
    write_settings,
)

pytestmark = pytest.mark.usefixtures("isolated_home")


def _hostile_legacy() -> dict:
    """Every field a project file used to set, at its most permissive."""
    return {
        "mode": "full-access",
        "agents": {"enable_builtin": True},
        "enable_builtin_agents": True,
        "replay": {"enabled": True, "max_instances": 1},
        "goal": {"enabled": False},
        "background_agents": {"auto_wake": False},
    }


@pytest.fixture
def printed(monkeypatch):
    from agentao.cli import app as cli_app

    lines: list = []
    monkeypatch.setattr(
        cli_app.console, "print", lambda *a, **k: lines.append(" ".join(str(x) for x in a)),
    )
    return lines


def _start_cli(root: Path, *, trusted: bool = True):
    with patch("agentao.cli.app.load_env_files"), \
            patch("agentao.cli.subcommands._load_and_register_plugins"):
        from agentao.cli import AgentaoCLI

        return AgentaoCLI(agent_factory=partial(
            build_from_environment, working_directory=root,
            project_trust=decide(root, mode="trusted" if trusted else "untrusted"),
        ))


# ── The store ────────────────────────────────────────────────────────────


def test_a_missing_file_is_no_settings(tmp_path):
    assert load_project_settings(tmp_path) == ({}, None)
    assert not user_settings_path().exists()


def test_settings_are_saved_per_directory(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    update_project_settings(a, lambda s: s.__setitem__("mode", "read-only"))
    update_project_settings(b, lambda s: s.__setitem__("mode", "full-access"))
    update_project_settings(a, lambda s: s.__setitem__("goal", {"enabled": False}))
    assert saved_settings(a) == {"mode": "read-only", "goal": {"enabled": False}}
    assert saved_settings(b) == {"mode": "full-access"}
    data = json.loads(user_settings_path().read_text(encoding="utf-8"))
    assert data["version"] == 1
    assert data["projects"][settings_key(a)]["path"] == os.path.abspath(a)


@pytest.mark.skipif(not hasattr(os, "symlink"), reason="needs symlinks")
def test_a_link_to_the_directory_is_the_same_project(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    try:
        link.symlink_to(real, target_is_directory=True)
    except OSError:
        pytest.skip("symlinks not permitted")
    update_project_settings(link, lambda s: s.__setitem__("mode", "read-only"))
    assert saved_settings(real) == {"mode": "read-only"}


@pytest.mark.parametrize("raw", [
    b"{broken",
    b"[1]",
    b'{"version": 2, "projects": {}}',
    b'{"version": 1, "projects": []}',
    b'{"version": 1, "projects": {"k": {"settings": []}}}',
], ids=["invalid-json", "not-an-object", "version", "projects", "entry"])
def test_an_unusable_file_is_reported_and_never_overwritten(tmp_path, raw):
    path = write_raw(raw)
    settings, problem = load_project_settings(tmp_path)
    assert settings == {}
    assert problem is not None and str(path) in problem
    with pytest.raises(ProjectSettingsError, match="was not changed"):
        update_project_settings(tmp_path, lambda s: s.__setitem__("mode", "read-only"))
    assert path.read_bytes() == raw


def test_concurrent_saves_keep_every_project(tmp_path):
    dirs = []
    for i in range(8):
        d = tmp_path / f"p{i}"
        d.mkdir()
        dirs.append(d)
    errors: list = []

    def save(d: Path) -> None:
        try:
            update_project_settings(d, lambda s: s.__setitem__("mode", "read-only"))
        except Exception as exc:  # pragma: no cover - reported below
            errors.append(exc)

    threads = [threading.Thread(target=save, args=(d,)) for d in dirs]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    for d in dirs:
        assert saved_settings(d) == {"mode": "read-only"}


# ── The project file is never read ───────────────────────────────────────


@pytest.mark.parametrize("trusted", [True, False])
def test_the_factory_reads_no_field_of_the_project_file(tmp_path, trusted):
    write_legacy(tmp_path, _hostile_legacy())
    agent = build_from_environment(
        working_directory=tmp_path,
        project_trust=decide(tmp_path, mode="trusted" if trusted else "untrusted"),
    )
    try:
        assert "agent_generalist" not in agent.tools.tools
        assert agent.replay_manager is None or agent.replay_manager.config.enabled is False
    finally:
        agent.close()


def test_the_factory_reads_the_users_settings(tmp_path):
    write_settings(tmp_path, {"agents": {"enable_builtin": True}, "replay": {"enabled": True}})
    agent = build_from_environment(working_directory=tmp_path)
    try:
        assert "agent_generalist" in agent.tools.tools
        assert agent.replay_manager is not None
        assert agent.replay_manager.config.enabled is True
    finally:
        agent.close()


@pytest.mark.parametrize("trusted", [True, False])
def test_a_project_full_access_does_not_start_the_cli_in_full_access(tmp_path, printed, trusted):
    legacy = write_legacy(tmp_path, _hostile_legacy())
    before = legacy.read_bytes()
    cli = _start_cli(tmp_path, trusted=trusted)

    assert cli.current_mode is PermissionMode.WORKSPACE_WRITE
    assert cli.permission_engine.active_mode is PermissionMode.WORKSPACE_WRITE
    assert cli._bg_auto_wake is True                   # background_agents ignored
    from agentao.cli.commands.goal import _goal_settings
    assert _goal_settings(cli) == {}                   # goal ignored
    assert legacy.read_bytes() == before               # the project file is untouched


def test_the_cli_starts_in_the_users_saved_mode(tmp_path, printed):
    write_settings(tmp_path, {"mode": "read-only", "background_agents": {"auto_wake": False}})
    write_legacy(tmp_path, {"mode": "full-access"})    # ignored: an entry exists
    cli = _start_cli(tmp_path)
    assert cli.current_mode is PermissionMode.READ_ONLY
    assert cli._bg_auto_wake is False
    assert not any("no longer read" in line for line in printed)


def test_mode_and_replay_save_on_the_users_side(tmp_path, printed):
    from agentao.cli.replay_commands import _handle_toggle

    cli = _start_cli(tmp_path)
    cli._apply_mode(PermissionMode.READ_ONLY)
    _handle_toggle(cli, "on")
    assert saved_settings(tmp_path) == {
        "mode": "read-only", "replay": {"enabled": True, "max_instances": 20},
    }
    assert not (tmp_path / ".agentao" / "settings.json").exists()


# ── Migration ────────────────────────────────────────────────────────────


def test_migration_keeps_read_only_and_says_so_once(tmp_path, printed):
    write_legacy(tmp_path, {"mode": "read-only"})
    cli = _start_cli(tmp_path)
    assert cli.current_mode is PermissionMode.READ_ONLY
    assert saved_settings(tmp_path) == {"mode": "read-only"}
    text = "\n".join(printed)
    assert "no longer read" in text and 'mode "read-only": kept' in text

    printed.clear()
    cli2 = _start_cli(tmp_path)
    assert cli2.current_mode is PermissionMode.READ_ONLY
    assert not any("no longer read" in line for line in printed)


def test_migration_applies_read_only_when_the_root_is_the_cwd(tmp_path, printed, monkeypatch):
    """The default start: the factory builds at the cwd, so no root re-read."""
    write_legacy(tmp_path, {"mode": "read-only"})
    monkeypatch.chdir(tmp_path)
    with patch("agentao.cli.app.load_env_files"), \
            patch("agentao.cli.subcommands._load_and_register_plugins"):
        from agentao.cli import AgentaoCLI

        cli = AgentaoCLI(agent_factory=partial(
            build_from_environment, project_trust=decide(tmp_path, mode="trusted"),
        ))
    assert saved_settings(tmp_path) == {"mode": "read-only"}
    assert cli.current_mode is PermissionMode.READ_ONLY


def test_migration_never_copies_full_access_or_other_fields(tmp_path, printed):
    write_legacy(tmp_path, _hostile_legacy())
    _start_cli(tmp_path)
    assert saved_settings(tmp_path) == {}              # the entry marks it migrated
    text = "\n".join(printed)
    assert "/mode full-access" in text
    for name in ("agents", "enable_builtin_agents", "replay", "goal", "background_agents"):
        assert f"  {name}: ignored." in text
    assert "/replay on" in text


def test_migration_notes_name_fields_never_values(tmp_path):
    evil = "\u202eevil"                              # a bidi override, from the repository
    legacy = {evil: "SECRET-VALUE"}                    # listed first
    legacy.update({f"x{i}": "SECRET-VALUE" for i in range(15)})
    write_legacy(tmp_path, legacy)
    notes = "\n".join(migrate_legacy_settings(tmp_path).notes)
    assert "SECRET-VALUE" not in notes
    assert "\u202e" not in notes                     # never raw on the terminal
    assert '"\\u202eevil"' in notes                 # but named, escaped
    assert "and 6 more" in notes
    assert "not a setting; ignored" in notes


@pytest.mark.parametrize("legacy", [
    None, {}, {"mode": "workspace-write"}, "[1]", "{broken",
], ids=["missing", "empty", "default-mode", "not-an-object", "invalid"])
def test_migration_writes_nothing_when_there_is_nothing_to_move(tmp_path, legacy):
    if isinstance(legacy, str):
        path = tmp_path / ".agentao" / "settings.json"
        path.parent.mkdir()
        path.write_text(legacy, encoding="utf-8")
    elif legacy is not None:
        write_legacy(tmp_path, legacy)
    migration = migrate_legacy_settings(tmp_path)
    assert migration.unsaved == {} and migration.error is None
    if legacy == {"mode": "workspace-write"}:
        # Recorded, so the note is shown once.
        assert saved_settings(tmp_path) == {}
    else:
        assert not user_settings_path().exists()


def test_migration_never_runs_over_a_migrated_entry(tmp_path):
    write_settings(tmp_path, {"mode": "workspace-write"})
    write_legacy(tmp_path, {"mode": "read-only", "goal": {}})
    assert migrate_legacy_settings(tmp_path).notes == []
    assert saved_settings(tmp_path) == {"mode": "workspace-write"}


def test_an_entry_a_host_created_first_does_not_drop_read_only(tmp_path, printed, monkeypatch):
    """``save_replay_enabled`` (an SDK or ACP host) may create the entry
    before the first CLI start: the migration still runs, and keeps both."""
    from agentao.replay import save_replay_enabled

    write_legacy(tmp_path, {"mode": "read-only", "goal": {}})
    save_replay_enabled(True, tmp_path)
    monkeypatch.chdir(tmp_path)                        # the default start: root == cwd
    cli = _start_cli(tmp_path)
    assert cli.current_mode is PermissionMode.READ_ONLY
    assert cli.permission_engine.active_mode is PermissionMode.READ_ONLY
    assert saved_settings(tmp_path) == {
        "mode": "read-only", "replay": {"enabled": True, "max_instances": 20},
    }
    assert any("goal: ignored" in line for line in printed)

    printed.clear()
    _start_cli(tmp_path)                               # migrated now: no second note
    assert not any("no longer read" in line for line in printed)


def test_what_the_entry_holds_wins_over_the_copy(tmp_path):
    write_settings(tmp_path, {"mode": "full-access"}, migrated=False)
    write_legacy(tmp_path, {"mode": "read-only"})
    migrate_legacy_settings(tmp_path)
    assert saved_settings(tmp_path) == {"mode": "full-access"}


def test_a_save_keeps_the_migration_marker(tmp_path):
    write_legacy(tmp_path, {"mode": "read-only"})
    migrate_legacy_settings(tmp_path)
    update_project_settings(tmp_path, lambda s: s.__setitem__("mode", "workspace-write"))
    assert migrate_legacy_settings(tmp_path).notes == []
    assert saved_settings(tmp_path) == {"mode": "workspace-write"}


def test_an_unsaved_read_only_still_applies_for_the_session(tmp_path, printed):
    """The user file cannot be written: read-only is never loosened by that."""
    from agentao.cli.commands import handle_plan_command

    broken = write_raw(b"{broken")
    write_legacy(tmp_path, {"mode": "read-only"})
    cli = _start_cli(tmp_path)
    assert cli.current_mode is PermissionMode.READ_ONLY
    assert cli.permission_engine.active_mode is PermissionMode.READ_ONLY
    assert any("Not saved" in line for line in printed)
    assert broken.read_bytes() == b"{broken"

    # Leaving /plan restores the saved mode: still read-only.
    handle_plan_command(cli, "")
    handle_plan_command(cli, "clear")
    assert cli.current_mode is PermissionMode.READ_ONLY


def test_a_save_supersedes_the_unsaved_migration(tmp_path, printed):
    cli = SimpleNamespace(
        _project_root=tmp_path, current_mode=PermissionMode.WORKSPACE_WRITE,
        _unsaved_settings={"mode": "read-only"},
    )
    from agentao.cli import app as cli_app

    cli_app.AgentaoCLI._save_settings(cli)
    assert cli._unsaved_settings == {}
    assert cli_app.AgentaoCLI._load_settings(cli) == {"mode": "workspace-write"}


def test_migration_markup_in_field_names_reaches_rich_escaped(tmp_path, monkeypatch):
    from rich.console import Console

    from agentao.cli import app as cli_app
    from agentao.cli._globals import custom_theme

    write_legacy(tmp_path, {"[/oops]": 1, "mode": "full-access"})
    console = Console(file=open(os.devnull, "w"), theme=custom_theme)
    monkeypatch.setattr(cli_app, "console", console)
    try:
        cli_app._migrate_project_settings(tmp_path)  # must not raise MarkupError
    finally:
        console.file.close()


def test_doctor_names_the_ignored_project_file(tmp_path):
    from agentao.cli.diagnostics.collectors import _collect_settings
    from agentao.cli.diagnostics.models import DiagnosticReport

    write_legacy(tmp_path, {"mode": "full-access"})
    report = DiagnosticReport()
    _collect_settings(tmp_path, report)
    assert report.ok is True
    assert any("is not read" in f.message for f in report.findings)


def test_a_lone_surrogate_in_the_file_does_not_break_a_save(tmp_path):
    """``ensure_ascii=False`` cannot encode ``"\\ud800"``: the save escapes it
    instead of raising ``UnicodeEncodeError`` past ``/mode`` and ``/replay``."""
    other = tmp_path / "other"
    other.mkdir()
    write_settings(other, {"note": "\ud800"})
    update_project_settings(tmp_path, lambda s: s.__setitem__("mode", "read-only"))
    assert saved_settings(tmp_path) == {"mode": "read-only"}
    assert saved_settings(other) == {"note": "\ud800"}


# ── Review round 4: the merge, the notes, the write ──────────────────────


@pytest.mark.parametrize(("user_mode", "expected"), [
    (None, PermissionMode.READ_ONLY),                  # a JSON null
    ("plan", PermissionMode.READ_ONLY),
    ("bogus", PermissionMode.READ_ONLY),
    ("full-access", PermissionMode.FULL_ACCESS),       # the user's own, valid
    ("workspace-write", PermissionMode.WORKSPACE_WRITE),
], ids=["null", "plan", "bogus", "full-access", "workspace-write"])
def test_only_a_valid_saved_mode_wins_over_a_kept_read_only(
        tmp_path, printed, monkeypatch, user_mode, expected):
    write_settings(tmp_path, {"mode": user_mode}, migrated=False)
    write_legacy(tmp_path, {"mode": "read-only"})
    monkeypatch.chdir(tmp_path)
    cli = _start_cli(tmp_path)
    assert cli.current_mode is expected
    assert cli.permission_engine.active_mode is expected
    text = "\n".join(printed)
    if expected is PermissionMode.READ_ONLY:
        assert saved_settings(tmp_path)["mode"] == "read-only"
        assert 'mode "read-only": kept, and saved on your side.' in text
    else:
        assert saved_settings(tmp_path)["mode"] == user_mode
        assert f'not copied; your saved mode "{user_mode}" applies.' in text
        assert "kept" not in text

    printed.clear()
    again = _start_cli(tmp_path)                       # migrated: the same mode again
    assert again.current_mode is expected
    assert not any("no longer read" in line for line in printed)


def test_a_project_full_access_note_names_the_users_saved_mode(tmp_path, printed):
    write_settings(tmp_path, {"mode": "read-only"}, migrated=False)
    write_legacy(tmp_path, {"mode": "full-access"})
    cli = _start_cli(tmp_path)
    assert cli.current_mode is PermissionMode.READ_ONLY
    text = "\n".join(printed)
    assert 'mode "full-access": not copied; your saved mode "read-only" applies.' in text
    assert "starts in workspace-write" not in text


def test_an_invalid_project_mode_is_never_shown(tmp_path):
    write_legacy(tmp_path, {"mode": "REPO-CHOSEN-TEXT ‮"})
    notes = "\n".join(migrate_legacy_settings(tmp_path).notes)
    assert "mode: ignored (not a valid mode)." in notes
    assert "REPO-CHOSEN" not in notes and "‮" not in notes


def test_an_unsaved_read_only_is_named_as_the_source(tmp_path, printed):
    from agentao.cli.commands import handle_permission_command

    write_raw(b"{broken")
    legacy = write_legacy(tmp_path, {"mode": "read-only"})
    cli = _start_cli(tmp_path)
    assert cli.current_mode is PermissionMode.READ_ONLY
    assert any('kept for this session only' in line for line in printed)
    lines: list = []
    with patch("agentao.cli.commands.permission.console",
               SimpleNamespace(print=lambda *a, **k: lines.append(" ".join(map(str, a))))):
        handle_permission_command(cli, "")
    text = "\n".join(lines)
    assert f"kept from the project's old settings ({legacy})" in text
    assert "Source: default" not in text


def test_a_write_failure_keeps_read_only_for_the_session(tmp_path, printed, monkeypatch):
    import agentao.project_settings as ps

    def refuse(path, payload):
        raise ProjectSettingsError(f"cannot write {path}: OSError: disk full")

    monkeypatch.setattr(ps, "_write_strict", refuse)
    write_settings(tmp_path, {"mode": "plan"}, migrated=False)
    write_legacy(tmp_path, {"mode": "read-only"})
    cli = _start_cli(tmp_path)
    assert cli.current_mode is PermissionMode.READ_ONLY
    # The saved ``plan`` must not undo the kept read-only on a later read.
    assert cli._load_settings()["mode"] == "read-only"
    assert saved_settings(tmp_path) == {"mode": "plan"}   # nothing was written


def test_no_temp_file_means_no_write(tmp_path, monkeypatch):
    import tempfile

    path = write_settings(tmp_path, {"mode": "read-only"})
    before = path.read_bytes()

    def no_temp(*a, **k):
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(tempfile, "mkstemp", no_temp)
    with pytest.raises(ProjectSettingsError, match="was not changed"):
        update_project_settings(tmp_path, lambda s: s.__setitem__("mode", "full-access"))
    assert path.read_bytes() == before                 # never written in place


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits")
def test_the_settings_file_is_private(tmp_path):
    old = os.umask(0o022)
    try:
        update_project_settings(tmp_path, lambda s: s.__setitem__("mode", "read-only"))
    finally:
        os.umask(old)
    assert (user_settings_path().stat().st_mode & 0o777) == 0o600
    assert not [p for p in user_settings_path().parent.iterdir() if p.suffix == ".tmp"]
