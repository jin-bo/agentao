"""Clearing and showing memory (design ``file-based-memory.md`` §4.4, §4.6, §4.7).

``Agentao.clear_memory()``, ``/clear``, ``/memory`` and ``agentao doctor`` over
the Markdown files and the session-summary JSONL, and what must no longer
happen: no path opens the 0.5.x ``memory.db``.
"""

from __future__ import annotations

import os
import sqlite3
import sys
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from rich.console import Console

from agentao import Agentao
from agentao.embedding import build_from_environment
from agentao.memory import MemoryManager, SQLiteMemoryStore
from agentao.memory.files import MEMORY_FILE_MAX_BYTES
from agentao.memory.models import MemoryWipeResult
from agentao.permissions import PermissionEngine
from agentao.transport.events import EventType

pytestmark = pytest.mark.usefixtures("isolated_home", "isolated_skill_dirs")

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="POSIX symlinks")


def _agent(tmp_path, **kwargs):
    wd = tmp_path / "proj"
    wd.mkdir(exist_ok=True)
    return Agentao(
        api_key="k", base_url="http://127.0.0.1:9", model="m",
        working_directory=wd, memory_dir=tmp_path / "mem", **kwargs,
    )


@pytest.fixture
def agent(tmp_path):
    agent = _agent(tmp_path)
    yield agent
    agent.close()


def _seed(agent) -> tuple[Path, Path]:
    files = agent.memory_files
    files.user_path.write_text("- speaks Chinese\n", encoding="utf-8")
    files.project_path.write_text("- uses uv\n", encoding="utf-8")
    agent.memory_manager.save_session_summary("a summary")
    return files.user_path, files.project_path


def _refuse(*_a, **_k):
    raise PermissionError("refused")


# ---------------------------------------------------------------------------
# Agentao.clear_memory
# ---------------------------------------------------------------------------


def test_clear_memory_empties_the_files_and_deletes_the_summaries(agent):
    user, project = _seed(agent)
    agent.messages.append({"role": "user", "content": "hi"})
    result = agent.clear_memory()
    assert result.ok and result.session_summaries_cleared
    assert set(result.files_cleared) == {str(user), str(project)}
    assert user.read_bytes() == b"" and project.read_bytes() == b""
    assert not agent.memory_manager.summary_store.path.exists()
    assert agent.messages  # the conversation stays


def test_a_missing_file_is_neither_reported_nor_created(agent):
    result = agent.clear_memory()
    assert result == MemoryWipeResult((), True, ())
    assert not any(p.exists() for p in agent.memory_files.paths())


@posix_only
def test_a_symlinked_file_is_not_written_through(agent, tmp_path):
    user, project = _seed(agent)
    target = tmp_path / "target.md"
    target.write_text("keep me\n", encoding="utf-8")
    user.unlink()
    user.symlink_to(target)
    result = agent.clear_memory()
    assert result.not_cleared == (str(user),)
    assert result.files_cleared == (str(project),) and result.session_summaries_cleared
    assert target.read_text(encoding="utf-8") == "keep me\n"


def test_a_file_that_cannot_be_written_does_not_stop_the_rest(agent, monkeypatch):
    from agentao.capabilities.filesystem import LocalFileSystem

    user, project = _seed(agent)
    write = LocalFileSystem.write_text

    def write_text(self, path, data, **kwargs):
        if Path(path) == project:
            raise PermissionError("refused")
        return write(self, path, data, **kwargs)

    monkeypatch.setattr(LocalFileSystem, "write_text", write_text)
    result = agent.clear_memory()
    assert not result.ok
    assert result.not_cleared == (str(project),)
    assert result.files_cleared == (str(user),) and result.session_summaries_cleared


def test_summaries_that_cannot_be_deleted_are_named(agent, monkeypatch):
    _seed(agent)
    monkeypatch.setattr(agent.memory_manager.summary_store, "clear_session_summaries", _refuse)
    result = agent.clear_memory()
    assert result.not_cleared == ("session summaries",)
    assert not result.session_summaries_cleared and len(result.files_cleared) == 2


def test_a_host_manager_that_raises_or_answers_a_mock_is_not_a_success(tmp_path):
    for manager in (MagicMock(), SimpleNamespace(clear_all_session_summaries=_refuse)):
        agent = _agent(tmp_path, memory_manager=manager)
        try:
            assert agent.clear_memory().not_cleared == ("session summaries",)
        finally:
            agent.close()


def test_clear_memory_with_memory_off(tmp_path):
    agent = Agentao(
        api_key="k", base_url="http://127.0.0.1:9", model="m", working_directory=tmp_path,
    )
    try:
        agent.memory_manager.save_session_summary("s")
        assert agent.clear_memory() == MemoryWipeResult((), True, ())
    finally:
        agent.close()


# ---------------------------------------------------------------------------
# The CLI
# ---------------------------------------------------------------------------


@pytest.fixture
def cli(tmp_path):
    wd = tmp_path / "proj"
    wd.mkdir()
    with patch("agentao.cli.app.load_env_files"), \
            patch("agentao.cli.subcommands._load_and_register_plugins"):
        from agentao.cli import AgentaoCLI

        cli = AgentaoCLI(agent_factory=partial(build_from_environment, working_directory=wd))
    yield cli
    cli.agent.close()


@pytest.fixture
def memory(monkeypatch):
    """Run ``/memory ...`` and return what it printed."""
    from agentao.cli.commands_ext import memory as mod

    def run(cli, sub="", arg="", answer=True):
        console = Console(record=True, width=400)
        monkeypatch.setattr(mod, "console", console)
        monkeypatch.setattr(mod.Confirm, "ask", lambda *a, **k: answer)
        mod.show_memories(cli, sub, arg)
        return console.export_text()

    return run


def test_a_reset_keeps_the_files_and_the_summaries(cli, monkeypatch):
    from agentao.cli.commands import handle_reset_command, reset

    user, project = _seed(cli.agent)
    console = Console(record=True, width=400)
    monkeypatch.setattr(reset, "console", console)
    handle_reset_command(cli, "")
    assert cli.agent.memory_manager.summary_store.path.exists()
    assert user.read_text(encoding="utf-8") == "- speaks Chinese\n"
    assert project.read_text(encoding="utf-8") == "- uses uv\n"
    assert "Long-term memory and session summaries are kept" in console.export_text()


def test_memory_clear_clears_both_and_keeps_the_conversation(cli, memory, monkeypatch):
    user, project = _seed(cli.agent)
    cli.agent.messages.append({"role": "user", "content": "hi"})
    events = []
    monkeypatch.setattr(cli.agent.transport, "emit", events.append)
    text = memory(cli, "clear")
    assert user.read_bytes() == project.read_bytes() == b""
    assert cli.agent.messages
    assert "Cleared:" in text and "session summaries" in text
    assert "Could not confirm" not in text
    (event,) = [e for e in events if e.type == EventType.MEMORY_CLEARED]
    assert set(event.data["files_cleared"]) == {str(user), str(project)}
    assert event.data["session_summaries_cleared"] is True
    assert event.data["not_cleared"] == [] and event.data["cause"] == "cli"


def test_memory_clear_refused_or_with_an_argument_changes_nothing(cli, memory):
    user, _ = _seed(cli.agent)
    assert "Cancelled" in memory(cli, "clear", answer=False)
    memory(cli, "clear", "user")
    assert user.read_bytes()
    assert cli.agent.memory_manager.summary_store.path.exists()


def test_memory_clear_names_what_was_not_cleared(cli, memory, monkeypatch):
    _seed(cli.agent)
    monkeypatch.setattr(cli.agent.memory_manager.summary_store, "clear_session_summaries", _refuse)
    text = memory(cli, "clear")
    assert "Could not confirm as cleared: session summaries" in text
    assert "Cleared:" in text  # the files were


@pytest.mark.parametrize("runtime", [
    SimpleNamespace(), MagicMock(), SimpleNamespace(clear_memory=_refuse),
], ids=["no-method", "mock", "raises"])
def test_memory_clear_does_not_believe_a_runtime_that_cannot_answer(memory, runtime):
    runtime.memory_files = None
    text = memory(SimpleNamespace(agent=runtime), "clear")
    assert "could not confirm" in text and "Cleared:" not in text


def test_memory_shows_paths_and_literal_content(cli, memory):
    user, project = _seed(cli.agent)
    user.write_text("- [red]not markup[/red] \x1b[31mno control\n", encoding="utf-8")
    text = memory(cli)
    assert str(user) in text and str(project) in text
    assert "[red]not markup[/red]" in text and "\x1b" not in text
    assert "Use /memory import" in text


def test_memory_says_a_long_file_is_cut_and_a_missing_one_is_missing(cli, memory):
    cli.agent.memory_files.user_path.write_text(
        "- a line\n" * MEMORY_FILE_MAX_BYTES, encoding="utf-8")
    text = memory(cli)
    assert "Only the start of this file is shown" in text
    assert "not created yet" in text


@posix_only
def test_memory_does_not_show_what_a_symlink_points_at(cli, memory, tmp_path):
    target = tmp_path / "target.md"
    target.write_text("ELSEWHERE\n", encoding="utf-8")
    cli.agent.memory_files.user_path.symlink_to(target)
    text = memory(cli)
    assert "symbolic link, not read" in text and "ELSEWHERE" not in text


@pytest.mark.skipif(
    sys.platform == "win32" or getattr(os, "geteuid", lambda: 1)() == 0,
    reason="needs a mode that refuses reads",
)
def test_memory_says_a_file_is_unreadable(cli, memory):
    user, _ = _seed(cli.agent)
    user.chmod(0)
    try:
        text = memory(cli)
    finally:
        user.chmod(0o600)
    assert "unreadable (PermissionError)" in text and "speaks Chinese" not in text


def test_memory_with_memory_off(memory):
    cli = SimpleNamespace(agent=SimpleNamespace(memory_files=None))
    assert "off for this agent" in memory(cli)


def test_memory_session_shows_this_sessions_summaries(cli, memory):
    assert "No active session summary" in memory(cli, "session")
    cli.agent.memory_manager.save_session_summary("[b]the[/b] summary")
    assert "[b]the[/b] summary" in memory(cli, "session")


@pytest.mark.parametrize("sub", ["list", "search", "delete", "review", "user", "status"])
def test_the_old_subcommands_are_gone(cli, memory, sub):
    _seed(cli.agent)
    text = memory(cli, sub, "x")
    assert "clear, import, session" in text and "uses uv" not in text


# ---------------------------------------------------------------------------
# The 0.5.x database is not opened
# ---------------------------------------------------------------------------


@pytest.fixture
def no_sqlite(monkeypatch):
    opened = []
    monkeypatch.setattr(sqlite3, "connect", lambda *a, **k: opened.append(a) or _refuse())
    return opened


def test_start_prompt_compaction_clear_and_doctor_leave_memory_db_alone(
    tmp_path, no_sqlite, isolated_home,
):
    from agentao.cli.diagnostics_cli import DiagnosticReport, _collect_memory

    wd = tmp_path / "proj"
    databases = [wd / ".agentao" / "memory.db", Path.home() / ".agentao" / "memory.db"]
    for db in databases:
        db.parent.mkdir(parents=True, exist_ok=True)
        db.write_bytes(b"0.5.x data")
    agent = build_from_environment(working_directory=wd)
    try:
        prompt = agent._build_system_prompt()
        assert "save_memory" not in prompt and "save_memory" not in agent.tools.tools
        agent.context_manager._summarize_formatted = lambda *a, **k: "a summary"
        agent.context_manager.compress_messages(
            [{"role": ("user", "assistant")[i % 2], "content": f"m{i} " * 50} for i in range(30)])
        assert agent.memory_manager.last_saved_summary is not None
        assert agent.clear_memory().ok
        _collect_memory(wd, DiagnosticReport())
    finally:
        agent.close()
    assert no_sqlite == []
    assert [db.read_bytes() for db in databases] == [b"0.5.x data"] * 2


def test_a_bare_agent_opens_no_database(tmp_path, no_sqlite):
    agent = Agentao(
        api_key="k", base_url="http://127.0.0.1:9", model="m", working_directory=tmp_path,
    )
    agent.close()
    assert no_sqlite == []
    assert not (tmp_path / ".agentao" / "memory.db").exists()


def test_the_manager_has_no_long_term_methods():
    # Loud, not a silent no-op: a host that still calls one gets AttributeError.
    for name in ("wipe_all", "upsert", "save_from_tool", "search", "get_all_entries", "clear"):
        assert not hasattr(MemoryManager(), name), name


# ---------------------------------------------------------------------------
# Sub-agents
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("host_store", [False, True], ids=["jsonl", "host-sqlite"])
def test_a_sub_agent_shares_no_memory_with_its_parent(tmp_path, monkeypatch, host_store):
    kwargs = {"enable_builtin_agents": True}
    if host_store:
        kwargs["memory_manager"] = MemoryManager(
            project_store=SQLiteMemoryStore.open(tmp_path / "host.db"))
    parent = _agent(tmp_path, **kwargs)
    seen = {}

    def chat(self, *a, **k):
        self.memory_manager.save_session_summary("CHILD SUMMARY")
        seen.update(files=self.memory_files, prompt=self._build_system_prompt(),
                    manager=self.memory_manager,
                    target=self.tools.tools["write_file"].memory_write_target)
        return ""

    monkeypatch.setattr(Agentao, "chat", chat)
    try:
        _seed(parent)
        parent.tools.tools["agent_generalist"]._run_sync("x")
        assert seen["manager"] is not parent.memory_manager
        assert seen["files"] is None and seen["target"] is None
        assert "<memory-stable>" not in seen["prompt"] and "uses uv" not in seen["prompt"]
        texts = [s.summary_text for s in parent.memory_manager.summary_store.list_session_summaries()]
        assert texts == ["a summary"]  # still readable after the child closed
    finally:
        parent.close()


# ---------------------------------------------------------------------------
# doctor, permission rules, replay
# ---------------------------------------------------------------------------


def _doctor(project):
    from agentao.cli.diagnostics_cli import DiagnosticReport, _collect_memory

    report = DiagnosticReport()
    _collect_memory(project, report)
    return report


def test_doctor_reports_absent_files_and_creates_nothing(tmp_path):
    report = _doctor(tmp_path)
    section = report.sections["memory"]
    assert [f["kind"] for f in section["files"]] == ["user", "project", "session_summaries"]
    assert not any(e["exists"] for e in section["files"] + section["directories"])
    assert not (Path.home() / ".agentao").exists()
    assert not (tmp_path / ".agentao").exists()


@posix_only
def test_doctor_reports_sizes_and_warns_about_a_symlink(tmp_path):
    root = Path.home() / ".agentao" / "memory"
    root.mkdir(parents=True)
    os.symlink(tmp_path / "elsewhere.md", root / "user.md")
    report = _doctor(tmp_path)
    user = report.sections["memory"]["files"][0]
    assert user["exists"] and user["symlink"]
    assert [f.source for f in report.findings if f.area == "memory"] == [str(root / "user.md")]


def test_remove_rules_matches_by_identity(tmp_path):
    mine = {"tool": "write_file", "action": "allow"}
    engine = PermissionEngine(project_root=tmp_path, rules=[mine])
    added = {"tool": "write_file", "action": "allow"}
    kept = engine.rules[-1]
    engine.rules.insert(0, added)
    engine.remove_rules([added])
    assert len(engine.rules) == 1 and engine.rules[0] is kept


def test_replay_renders_both_memory_cleared_payloads():
    from agentao.cli.replay_render._summary import _summarize_replay_event

    def render(payload):
        return _summarize_replay_event({"kind": "memory_cleared", "payload": payload})

    new = render({"files_cleared": ["/a", "/b"], "session_summaries_cleared": True})
    old = render({"memories_cleared": 3, "session_summaries_cleared": 1})
    assert "files=2" in new and "summaries=True" in new
    assert "memories=3" in old and "summaries=1" in old
