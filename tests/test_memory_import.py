"""``agentao memory import`` and ``/memory import`` (``file-based-memory.md`` §4.8)."""

from __future__ import annotations

import os
import sqlite3
import stat
from contextlib import closing
from pathlib import Path, PureWindowsPath
from types import SimpleNamespace

import pytest
from rich.console import Console

from agentao.memory import MemoryRecord, SessionSummaryRecord, SQLiteMemoryStore, migration
from agentao.memory.files import MemoryFiles
from agentao.memory.migration import import_legacy


def _seed(db: Path, *rows) -> Path:
    """A database as 0.5.x wrote it. ``rows``: ``(scope, key, content)``, oldest first."""
    store = SQLiteMemoryStore.open(db)
    for i, (scope, key, content) in enumerate(rows):
        store.upsert_memory(MemoryRecord(
            id=f"{scope}{i}", scope=scope, type="note", key_normalized=key, title=key,
            content=content, created_at=f"2026-01-01T00:00:{i:02d}",
        ))
    return db


def _sql(db: Path, *statements) -> None:
    with closing(sqlite3.connect(db)) as conn, conn:
        for statement in statements:
            conn.execute(statement)


@pytest.fixture
def places(tmp_path, monkeypatch):
    """The user's database, a project's, and the files each is imported into."""
    home, wd = tmp_path / "home", tmp_path / "proj"
    home.mkdir()
    wd.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.chdir(wd)
    files = MemoryFiles(home / ".agentao" / "memory", wd)
    return SimpleNamespace(
        home=home, wd=wd, files=files, user=files.user_path, project=files.project_path,
        user_db=home / ".agentao" / "memory.db", project_db=wd / ".agentao" / "memory.db",
    )


@pytest.fixture
def terminal(monkeypatch, capsys):
    """Run ``agentao ...`` and return ``(exit status, stdout)``."""
    def run(*argv):
        import agentao.cli

        monkeypatch.setattr("sys.argv", ["agentao", *argv])
        with pytest.raises(SystemExit) as exc:
            agentao.cli.entrypoint()
        return exc.value.code, capsys.readouterr().out

    return run


# -- import_legacy ----------------------------------------------------------------


def test_rows_become_bullets_oldest_first_and_the_database_is_unchanged(tmp_path):
    db = _seed(
        tmp_path / "memory.db",
        ("user", "language", "speaks Chinese 中文"),
        ("project", "tests", "uses uv"),
        ("user", "steps", "first\n\nsecond"),
        ("user", "gone", "deleted fact"),
    )
    SQLiteMemoryStore.open(db).save_session_summary(SessionSummaryRecord(
        id="s", session_id="s", summary_text="old summary", tokens_before=1,
        messages_summarized=1, created_at="2026-01-01T00:00:00",
    ))
    _sql(db, "UPDATE memories SET deleted_at = 'x' WHERE key_normalized = 'gone'")
    before = db.read_bytes()
    target = tmp_path / "new" / "user.md"

    result = import_legacy(db, "user", target)

    assert (result.status, result.rows, result.error) == ("imported", 2, "")
    assert target.read_bytes().decode("utf-8") == (
        "- speaks Chinese 中文 (language)\n- first\n\n  second (steps)\n"
    )
    assert db.read_bytes() == before
    if os.name != "nt":
        assert stat.S_IMODE(target.stat().st_mode) == 0o600
        assert stat.S_IMODE(target.parent.stat().st_mode) == 0o700


def test_a_row_is_redacted_also_when_a_tag_character_hides_the_secret(tmp_path):
    key = "sk-" + "a" * 30
    db = _seed(
        tmp_path / "memory.db", ("user", "k1", key),
        ("user", "k2", key[:10] + "\U000e0041" + key[10:]),
    )
    import_legacy(db, "user", tmp_path / "user.md")
    text = (tmp_path / "user.md").read_text(encoding="utf-8")
    assert text.count("[REDACTED:openai_api_key]") == 2 and "aaaa" not in text


def test_an_existing_target_is_skipped_and_a_second_run_imports_nothing(tmp_path):
    db = _seed(tmp_path / "memory.db", ("user", "a", "one"))
    target = tmp_path / "user.md"
    target.write_text("", encoding="utf-8")  # as ``/memory clear`` leaves it
    result = import_legacy(db, "user", target)
    assert (result.status, result.rows) == ("skipped", 1) and target.read_bytes() == b""

    target.unlink()
    assert import_legacy(db, "user", target).status == "imported"
    target.write_text("- mine\n", encoding="utf-8")
    assert import_legacy(db, "user", target).status == "skipped"
    assert target.read_text(encoding="utf-8") == "- mine\n"


@pytest.mark.skipif(os.name == "nt", reason="needs symlinks")
def test_a_symlinked_target_is_not_written_through(tmp_path):
    db = _seed(tmp_path / "memory.db", ("user", "a", "one"))
    (tmp_path / "user.md").symlink_to(tmp_path / "elsewhere")
    assert import_legacy(db, "user", tmp_path / "user.md").status == "skipped"
    assert not (tmp_path / "elsewhere").exists()


def test_a_source_with_nothing_to_import_creates_no_file(tmp_path):
    missing = tmp_path / "none" / "memory.db"
    foreign = tmp_path / "foreign.db"
    _sql(foreign, "CREATE TABLE other (a)")
    other_scope = _seed(tmp_path / "memory.db", ("project", "a", "one"))
    for db in (missing, foreign, other_scope):
        target = tmp_path / "out" / "user.md"
        assert import_legacy(db, "user", target).status == "empty"
        assert not target.parent.exists()
    assert not missing.parent.exists()


def test_a_database_that_cannot_be_read_is_reported_and_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(migration, "_BUSY_TIMEOUT_S", 0.05)
    corrupt = tmp_path / "corrupt.db"
    corrupt.write_bytes(b"not a database, but long enough to look at" * 40)
    directory = tmp_path / "dir.db"
    directory.mkdir()
    locked = tmp_path / "locked.db"
    _sql(
        locked, "CREATE TABLE memories (content, key_normalized, scope, created_at, deleted_at)",
        "INSERT INTO memories VALUES ('one', 'a', 'user', '', NULL)",
    )
    target = tmp_path / "user.md"
    with closing(sqlite3.connect(locked, isolation_level=None)) as holder:
        holder.execute("BEGIN EXCLUSIVE")
        for db in (corrupt, directory, locked):
            result = import_legacy(db, "user", target)
            assert result.status == "failed" and result.error, db
            assert not target.exists()
    assert import_legacy(locked, "user", target).status == "imported"


def test_damaged_text_and_blobs_do_not_stop_the_import(tmp_path):
    db = _seed(tmp_path / "memory.db", ("user", "a", "x"), ("user", "b", "y"))
    _sql(
        db, "UPDATE memories SET content = CAST(X'6FFF6B' AS TEXT) WHERE key_normalized = 'a'",
        "UPDATE memories SET content = X'626C6F62' WHERE key_normalized = 'b'",
    )
    assert import_legacy(db, "user", tmp_path / "user.md").status == "imported"
    assert (tmp_path / "user.md").read_text(encoding="utf-8") == "- o\ufffdk (a)\n- blob (b)\n"


def test_a_database_on_a_windows_share_has_no_server_name_in_its_uri():
    # SQLite: "invalid uri authority: srv".
    uri = migration._read_only_uri
    assert uri(PureWindowsPath(r"\\srv\home\a b\memory.db")) == "file:////srv/home/a%20b/memory.db?mode=ro"
    assert uri(PureWindowsPath(r"C:\me\memory.db")) == "file:///C:/me/memory.db?mode=ro"


def _fail_the_write(monkeypatch, meanwhile=lambda: None):
    """The import writes three bytes, ``meanwhile`` runs, then the disk is full."""
    fdopen = os.fdopen

    class Full:
        def __init__(self, fh):
            self.fh = fh

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            self.fh.close()

        def write(self, data):
            self.fh.write(data[:3])
            monkeypatch.undo()
            meanwhile()
            raise OSError(28, "No space left on device")

    monkeypatch.setattr(migration.os, "fdopen", lambda *a, **k: Full(fdopen(*a, **k)))


def test_a_failed_write_leaves_no_partial_file(tmp_path, monkeypatch):
    db = _seed(tmp_path / "memory.db", ("user", "a", "one"))
    target = tmp_path / "out" / "user.md"
    _fail_the_write(monkeypatch)
    result = import_legacy(db, "user", target)
    assert result.status == "failed" and "No space" in result.error
    assert list(target.parent.iterdir()) == []
    assert import_legacy(db, "user", target).status == "imported"
    assert list(target.parent.iterdir()) == [target]


def test_a_temporary_file_that_cannot_be_deleted_is_named_and_changes_no_outcome(
    tmp_path, monkeypatch,
):
    from agentao.cli.memory_import import result_lines

    db = _seed(tmp_path / "memory.db", ("user", "a", "one"))
    target = tmp_path / "out" / "user.md"

    def refuse(path, *args, **kwargs):
        raise PermissionError(13, "Permission denied", str(path))

    # ``link`` on every platform: ``rename`` leaves no temporary file behind.
    monkeypatch.setattr(migration.os, "rename", os.link)
    with monkeypatch.context() as patched:
        patched.setattr(migration.os, "unlink", refuse)
        done = import_legacy(db, "user", target)
    assert (done.status, done.error) == ("imported", "")
    assert target.read_text(encoding="utf-8") == "- one (a)\n"
    assert done.leftover.name.startswith(".import-") and done.leftover.exists()
    report = "\n".join(result_lines([done]))
    assert "imported 1 memory" in report and "failed" not in report
    assert str(done.leftover) in report

    # The same when the import itself failed: the first error, and the file.
    other = tmp_path / "other" / "user.md"
    with monkeypatch.context() as patched:
        patched.setattr(migration.os, "unlink", refuse)
        patched.setattr(migration.os, "link", refuse)
        patched.setattr(migration.os, "rename", refuse)
        failed = import_legacy(db, "user", other)
    assert failed.status == "failed" and "Permission denied" in failed.error
    assert failed.leftover.exists() and not other.exists()


def test_a_file_a_session_writes_meanwhile_survives(tmp_path, monkeypatch):
    from agentao.capabilities.filesystem import LocalFileSystem

    db = _seed(tmp_path / "memory.db", ("user", "a", "one"))
    target = tmp_path / "out" / "user.md"

    def session():
        LocalFileSystem().write_text(target, "- mine\n")

    # The write fails after the session wrote the file.
    _fail_the_write(monkeypatch, session)
    assert import_legacy(db, "user", target).status == "failed"
    assert target.read_text(encoding="utf-8") == "- mine\n"

    # The write succeeds, and the file appeared after the first look.
    target.unlink()
    mkstemp = migration.tempfile.mkstemp

    def late(*args, **kwargs):
        session()
        return mkstemp(*args, **kwargs)

    monkeypatch.setattr(migration.tempfile, "mkstemp", late)
    assert import_legacy(db, "user", target).status == "skipped"
    assert target.read_text(encoding="utf-8") == "- mine\n"
    assert list(target.parent.iterdir()) == [target]


def test_the_report_says_when_the_model_sees_only_the_start(places, terminal):
    _seed(places.user_db, *(("user", f"k{i}", "x" * 100) for i in range(50)))
    _seed(places.project_db, ("project", "b", "short"))
    status, out = terminal("memory", "import", "--project")
    assert status == 0 and out.count("Only the start of this file") == 1
    assert out.index("Only the start") < out.index("Project memory")
    assert "Only the start" not in terminal("memory", "import")[1]  # skipped


def test_an_unknown_scope_is_refused(tmp_path):
    with pytest.raises(ValueError):
        import_legacy(tmp_path / "memory.db", "session", tmp_path / "user.md")


# -- agentao memory import ----------------------------------------------------------


def test_the_project_store_needs_the_argument(places, terminal):
    _seed(places.user_db, ("user", "a", "of the user"))
    _seed(places.project_db, ("project", "b", "of the project"))

    status, out = terminal("memory", "import")
    assert status == 0 and f"imported 1 memory into {places.user}" in out
    assert places.user.read_text(encoding="utf-8") == "- of the user (a)\n"
    assert not places.project.exists()

    status, out = terminal("memory", "import", "--project")
    assert status == 0 and "User memory: skipped" in out
    assert places.project.read_text(encoding="utf-8") == "- of the project (b)\n"


@pytest.mark.parametrize("argv", [
    ("memory", "import", "--pro"),
    ("--stdio", "memory", "import"),
    ("--no-plugins", "memory", "import"),
    ("--trust-project", ".", "memory", "import"),
])
def test_a_bad_command_line_exits_2_and_imports_nothing(places, terminal, argv):
    _seed(places.user_db, ("user", "a", "of the user"))
    _seed(places.project_db, ("project", "b", "of the project"))
    assert terminal(*argv)[0] == 2
    assert not places.files.root.exists()


def test_in_the_home_directory_each_scope_goes_to_its_own_file(places, terminal, monkeypatch):
    monkeypatch.chdir(places.home)
    _seed(places.user_db, ("user", "a", "of the user"), ("project", "b", "of the project"))
    assert terminal("memory", "import", "--project")[0] == 0
    project = MemoryFiles(places.home / ".agentao" / "memory", places.home).project_path
    assert places.user.read_text(encoding="utf-8") == "- of the user (a)\n"
    assert project.read_text(encoding="utf-8") == "- of the project (b)\n"


def test_a_subdirectory_store_goes_to_the_project_file(places, terminal, monkeypatch):
    (places.wd / ".git").mkdir()
    sub = places.wd / "sub"
    _seed(sub / ".agentao" / "memory.db", ("project", "b", "from the subdirectory"))
    monkeypatch.chdir(sub)
    assert terminal("memory", "import", "--project")[0] == 0
    assert "from the subdirectory" in places.project.read_text(encoding="utf-8")


def test_a_failure_exits_1_and_the_other_store_is_still_imported(places, terminal):
    places.user_db.parent.mkdir()
    places.user_db.write_bytes(b"garbage" * 200)
    _seed(places.project_db, ("project", "b", "of the project"))
    status, out = terminal("memory", "import", "--project")
    assert status == 1 and "User memory: failed" in out and "DatabaseError" in out
    assert places.project.exists() and not places.user.exists()


def test_pending_review_items_are_counted_not_imported(places, terminal):
    _seed(places.user_db)
    _sql(
        places.user_db,
        "INSERT INTO memory_review_queue "
        "(id, scope, type, key_normalized, title, content, created_at, updated_at) "
        "VALUES ('r', 'user', 'note', 'k', 'k', 'maybe', '', '')",
    )
    status, out = terminal("memory", "import")
    assert status == 0 and "nothing to import" in out and "1 pending review item" in out
    assert not places.user.exists()


def test_the_error_text_of_a_database_cannot_reach_the_terminal_raw():
    from agentao.cli.memory_import import result_lines

    (line,) = result_lines([migration.ImportResult(
        Path("m.db"), "user", Path("u.md"), "failed", error="bad \x1b]0;title\x07 name",
    )])
    assert "\x1b" not in line and "\x07" not in line


# -- /memory import -------------------------------------------------------------------


@pytest.fixture
def slash(monkeypatch):
    from agentao.cli.commands_ext import memory as mod

    def run(places, arg="", **agent):
        console = Console(record=True, width=400)
        monkeypatch.setattr(mod, "console", console)
        monkeypatch.setattr("agentao.cli._utils.console", console)
        agent = {"memory_files": places.files, "working_directory": places.wd, **agent}
        mod.show_memories(SimpleNamespace(agent=SimpleNamespace(**agent)), "import", arg)
        return console.export_text()

    return run


def test_slash_import_writes_the_files_this_agent_reads(places, slash, tmp_path):
    _seed(places.user_db, ("user", "a", "of the user"))
    _seed(places.project_db, ("project", "b", "of the project"))
    own = MemoryFiles(tmp_path / "own", places.wd)
    assert "Project memory" not in slash(places, memory_files=own)
    assert own.user_path.exists() and not own.project_path.exists()
    assert "Project memory: imported 1" in slash(places, "project", memory_files=own)
    assert own.project_path.exists() and not places.files.root.exists()


def test_slash_import_refuses_other_arguments_and_agents_without_local_files(places, slash):
    from agentao.capabilities.filesystem import LocalFileSystem

    class HostFS(LocalFileSystem):
        pass

    _seed(places.user_db, ("user", "a", "of the user"))
    assert "nothing was imported" in slash(places, "projct")
    assert "nothing was imported" in slash(places, memory_files=None)
    hosted = MemoryFiles(places.files.root, places.wd, HostFS())
    assert "nothing was imported" in slash(places, memory_files=hosted)
    assert not places.user.exists()
