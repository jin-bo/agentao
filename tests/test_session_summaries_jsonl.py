"""Session summaries in a project JSONL file (design ``file-based-memory.md`` §4.7).

The store (``agentao/memory/summaries.py``), which store a session gets
(``memory/summaries.py::default_summary_store``), and the manager state the
prompt and replay read instead of the store (``_tail_cache``,
``last_saved_summary``).
"""

from __future__ import annotations

import json
import logging
import os
import stat
import sys

import pytest

from agentao.memory import MemoryManager, SQLiteMemoryStore
from agentao.memory.models import SessionSummaryRecord
from agentao.memory.summaries import (
    InMemorySummaryStore,
    JsonlSummaryStore,
    project_sessions_path,
    project_stem,
)

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="POSIX modes and symlinks")


def _record(rid: str, session: str = "s1", text: str = "text") -> SessionSummaryRecord:
    return SessionSummaryRecord(
        id=rid, session_id=session, summary_text=text,
        tokens_before=10, messages_summarized=2, created_at="2026-12-21T10:30:00",
    )


def _manager(store) -> MemoryManager:
    return MemoryManager(project_store=SQLiteMemoryStore(":memory:"), summary_store=store)


def _boom(*args, **kwargs):
    raise RuntimeError("boom")


# ---------------------------------------------------------------------------
# The JSONL store
# ---------------------------------------------------------------------------


def test_multiline_and_chinese_text_round_trip_and_stay_readable(tmp_path):
    path = tmp_path / "mem" / "projects" / "p.sessions.jsonl"
    store = JsonlSummaryStore(path)
    text = "用 uv 跑测试。\n第二行 \"quoted\""
    store.save_session_summary(_record("a", text=text))

    assert store.list_session_summaries()[0].summary_text == text
    raw = path.read_text(encoding="utf-8")
    assert "用 uv 跑测试" in raw  # ensure_ascii=False
    assert raw.count("\n") == 1  # one record, one line
    assert set(json.loads(raw)) == {
        "id", "session_id", "summary_text", "tokens_before",
        "messages_summarized", "created_at",
    }


def test_newest_first_limit_and_session_filter_before_counting(tmp_path):
    store = JsonlSummaryStore(tmp_path / "s.jsonl")
    for i in range(5):
        store.save_session_summary(_record(f"a{i}", session="A"))
        store.save_session_summary(_record(f"b{i}", session="B"))

    assert [r.id for r in store.list_session_summaries(limit=3)] == ["b4", "a4", "b3"]
    assert [r.id for r in store.list_session_summaries(session_id="A", limit=3)] == [
        "a4", "a3", "a2",
    ]
    assert store.list_session_summaries(limit=0) == []


def test_unreadable_lines_are_skipped_and_valid_ones_kept(tmp_path, caplog):
    path = tmp_path / "s.jsonl"
    store = JsonlSummaryStore(path)
    store.save_session_summary(_record("first"))
    with open(path, "ab") as fh:
        fh.write(b"\xff\xfe not utf-8 SECRET-LINE\n")
        fh.write(b"{not json\n")
        fh.write(b'{"id": "x"}\n')  # wrong fields
        fh.write(b"[1, 2]\n")  # not an object
        fh.write(b'{"id":"y","session_id":1,"summary_text":2,"tokens_before":0,'
                 b'"messages_summarized":0,"created_at":""}\n')
        fh.write(b"\n")
    store.save_session_summary(_record("last"))

    with caplog.at_level(logging.WARNING, logger="agentao.memory.summaries"):
        ids = [r.id for r in store.list_session_summaries()]
    assert ids == ["last", "first"]
    assert "skipped 5 unreadable line(s)" in caplog.text
    assert "SECRET-LINE" not in caplog.text


def test_missing_file_reads_empty_and_clears_successfully(tmp_path):
    store = JsonlSummaryStore(tmp_path / "absent.jsonl")
    assert store.list_session_summaries() == []
    store.clear_session_summaries()
    assert not (tmp_path / "absent.jsonl").exists()


def test_clear_deletes_the_file(tmp_path):
    path = tmp_path / "s.jsonl"
    store = JsonlSummaryStore(path)
    store.save_session_summary(_record("a"))
    store.clear_session_summaries()
    assert not path.exists()
    assert store.list_session_summaries() == []


@posix_only
def test_first_save_creates_missing_directories_0700(tmp_path):
    path = tmp_path / "mem" / "projects" / "p.sessions.jsonl"
    old = os.umask(0o022)
    try:
        JsonlSummaryStore(path).save_session_summary(_record("a"))
    finally:
        os.umask(old)
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE((tmp_path / "mem").stat().st_mode) == 0o700
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


@posix_only
def test_existing_directories_keep_their_mode(tmp_path):
    projects = tmp_path / "mem" / "projects"
    projects.mkdir(parents=True)
    projects.chmod(0o755)
    JsonlSummaryStore(projects / "p.sessions.jsonl").save_session_summary(_record("a"))
    assert stat.S_IMODE(projects.stat().st_mode) == 0o755


@posix_only
def test_a_symlinked_file_is_not_read_not_appended_and_clear_removes_only_the_link(tmp_path):
    target = tmp_path / "other-project.sessions.jsonl"
    JsonlSummaryStore(target).save_session_summary(_record("foreign", text="FOREIGN"))
    before = target.read_bytes()
    link = tmp_path / "this.sessions.jsonl"
    link.symlink_to(target)
    store = JsonlSummaryStore(link)

    with pytest.raises(OSError):
        store.list_session_summaries()
    with pytest.raises(OSError):
        store.save_session_summary(_record("mine"))
    assert target.read_bytes() == before

    store.clear_session_summaries()
    assert not link.exists() and not link.is_symlink()
    assert target.read_bytes() == before


def test_in_memory_store(tmp_path):
    store = InMemorySummaryStore()
    store.save_session_summary(_record("a", session="A"))
    store.save_session_summary(_record("b", session="B"))
    assert [r.id for r in store.list_session_summaries()] == ["b", "a"]
    assert [r.id for r in store.list_session_summaries(session_id="A")] == ["a"]
    assert store.clear_session_summaries() == 2
    assert store.list_session_summaries() == []


# ---------------------------------------------------------------------------
# The project file name
# ---------------------------------------------------------------------------


def test_project_stem_is_stable_distinct_and_absent_without_a_key(tmp_path):
    one = tmp_path / "My Project!"
    two = tmp_path / "other" / "My Project!"
    one.mkdir()
    two.mkdir(parents=True)

    stem = project_stem(one)
    assert stem == project_stem(one)
    assert stem.startswith("my-project-")
    assert len(stem.rsplit("-", 1)[1]) == 12
    assert project_stem(two) != stem
    assert project_stem(tmp_path / "missing") is None
    assert project_sessions_path(tmp_path / "mem", one) == (
        tmp_path / "mem" / "projects" / f"{stem}.sessions.jsonl"
    )


def test_a_name_with_no_ascii_still_gets_a_stem(tmp_path):
    root = tmp_path / "观澜"
    root.mkdir()
    assert project_stem(root).startswith("project-")


# ---------------------------------------------------------------------------
# Which store a session gets
# ---------------------------------------------------------------------------


def test_store_selection(tmp_path):
    from agentao.capabilities.filesystem import LocalFileSystem
    from agentao.memory.summaries import default_summary_store as _default_summary_store

    class Restricted(LocalFileSystem):
        pass

    root = tmp_path / "proj"
    root.mkdir()
    mem = tmp_path / "mem"

    assert isinstance(_default_summary_store(mem, root, None), JsonlSummaryStore)
    assert isinstance(_default_summary_store(mem, root, LocalFileSystem()), JsonlSummaryStore)
    assert isinstance(_default_summary_store(mem, root, Restricted()), InMemorySummaryStore)
    assert isinstance(_default_summary_store(mem, root, object()), InMemorySummaryStore)
    assert isinstance(_default_summary_store(None, root, None), InMemorySummaryStore)
    assert isinstance(
        _default_summary_store(mem, tmp_path / "missing", None), InMemorySummaryStore,
    )
    assert not mem.exists()  # choosing creates nothing


@pytest.fixture
def _factory_env(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setattr("agentao.embedding.factory.load_user_env", lambda *a, **kw: None)
    monkeypatch.setenv("LLM_PROVIDER", "OPENAI")
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://test.local/v1")
    monkeypatch.setenv("OPENAI_MODEL", "m")
    return home


def test_the_factory_writes_summaries_to_the_project_jsonl(tmp_path, _factory_env):
    from agentao.embedding import build_from_environment

    project = tmp_path / "proj"
    (project / "sub").mkdir(parents=True)
    (project / ".git").mkdir()
    agent = build_from_environment(working_directory=project / "sub")
    try:
        store = agent.memory_manager.summary_store
        assert isinstance(store, JsonlSummaryStore)
        expected = project_sessions_path(_factory_env / ".agentao" / "memory", project)
        assert store.path == expected
        assert not expected.exists()  # created by the first save, not at start
        agent.memory_manager.save_session_summary("first.")
        assert expected.exists()
    finally:
        agent.close()


def test_a_host_manager_keeps_its_summaries(tmp_path, _factory_env):
    from agentao.embedding import build_from_environment

    mine = MemoryManager(project_store=SQLiteMemoryStore(":memory:"))
    agent = build_from_environment(working_directory=tmp_path, memory_manager=mine)
    try:
        assert agent.memory_manager is mine
        assert mine.summary_store is mine.project_store
        mine.save_session_summary("host.")
        assert not (_factory_env / ".agentao" / "memory").exists()
    finally:
        agent.close()


def test_a_bare_agent_keeps_summaries_in_memory(tmp_path, monkeypatch):
    from agentao import Agentao

    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    agent = Agentao(
        api_key="k", base_url="https://test.local/v1", model="m",
        working_directory=tmp_path,
    )
    try:
        assert isinstance(agent.memory_manager.summary_store, InMemorySummaryStore)
    finally:
        agent.close()


# ---------------------------------------------------------------------------
# Manager state: the tail is read once a session; replay reads no store
# ---------------------------------------------------------------------------


class _CountingStore(InMemorySummaryStore):
    def __init__(self) -> None:
        super().__init__()
        self.reads = 0

    def list_session_summaries(self, session_id=None, limit=20):
        self.reads += 1
        return super().list_session_summaries(session_id, limit)


def test_the_tail_is_read_once_per_session_and_again_after_archive_or_clear():
    store = _CountingStore()
    store.save_session_summary(_record("old", session="earlier", text="EARLIER"))
    mgr = _manager(store)

    assert "EARLIER" in mgr.get_cross_session_tail()
    mgr.save_session_summary("current.")
    assert "EARLIER" in mgr.get_cross_session_tail()
    assert store.reads == 1

    mgr.archive_session()
    mgr.get_cross_session_tail()
    assert store.reads == 2

    mgr.clear_all_session_summaries()
    assert mgr.get_cross_session_tail() == ""
    assert store.reads == 3


def test_ten_are_taken_before_the_current_session_is_excluded():
    store = InMemorySummaryStore()
    store.save_session_summary(_record("old", session="earlier", text="EARLIER"))
    for i in range(10):
        store.save_session_summary(_record(f"c{i}", session="now", text=f"NOW{i}"))
    mgr = _manager(store)
    mgr.archive_session("now")
    assert mgr.get_cross_session_tail() == ""


def test_an_unreadable_store_leaves_the_tail_out_with_a_notice(tmp_path):
    store = JsonlSummaryStore(tmp_path / "s.jsonl")
    store.path.mkdir()  # a directory: opening it as the file fails
    mgr = _manager(store)
    assert mgr.get_cross_session_tail() == ""
    problems = mgr.take_store_problems()
    assert len(problems) == 1 and "session summary store" in problems[0]


def test_a_failed_save_logs_and_sets_no_last_save(caplog):
    store = InMemorySummaryStore()
    store.save_session_summary = _boom
    mgr = _manager(store)
    with caplog.at_level(logging.WARNING, logger="agentao.memory.manager"):
        assert mgr.save_session_summary("lost.") is None
    assert mgr.last_saved_summary is None
    assert "saving the session summary failed" in caplog.text


class _Transport:
    def __init__(self) -> None:
        self.events = []

    def emit(self, event) -> None:
        self.events.append(event)


class _Agent:
    def __init__(self, mgr) -> None:
        self.memory_manager = mgr
        self.transport = _Transport()
        self._session_id = "s"


def test_replay_reads_the_last_save_not_the_store():
    from agentao.replay.observability import (
        emit_session_summary_if_new,
        latest_session_summary_id,
    )

    store = InMemorySummaryStore()
    mgr = _manager(store)
    agent = _Agent(mgr)
    store.list_session_summaries = _boom  # replay must not read it

    before = latest_session_summary_id(agent)
    assert before is None
    record = mgr.save_session_summary("saved.")
    assert emit_session_summary_if_new(agent, before) == record.id
    assert emit_session_summary_if_new(agent, record.id) == record.id
    assert len(agent.transport.events) == 1
    assert agent.transport.events[0].data["summary_id"] == record.id


def test_a_failed_save_emits_no_event():
    from agentao.replay.observability import emit_session_summary_if_new

    store = InMemorySummaryStore()
    store.save_session_summary = _boom
    mgr = _manager(store)
    agent = _Agent(mgr)
    mgr.save_session_summary("lost.")
    assert emit_session_summary_if_new(agent, None) is None
    assert agent.transport.events == []


def test_a_host_manager_without_the_attribute_emits_nothing():
    from unittest.mock import MagicMock

    from agentao.replay.observability import latest_session_summary_id

    agent = _Agent(MagicMock())
    assert latest_session_summary_id(agent) is None


# ---------------------------------------------------------------------------
# Clearing
# ---------------------------------------------------------------------------


def test_a_failing_unlink_is_a_failure_though_the_read_back_is_empty(tmp_path, monkeypatch):
    path = tmp_path / "s.jsonl"
    path.write_bytes(b"{corrupt\n")
    store = JsonlSummaryStore(path)
    assert store.list_session_summaries() == []  # reads back empty

    def refuse(p, *a, **kw):
        raise PermissionError("unlink refused")

    monkeypatch.setattr("agentao.memory.summaries.os.unlink", refuse)
    result = _manager(store).wipe_all()
    assert not result.ok
    assert "session summaries" in result.not_cleared


def test_wipe_all_clears_the_jsonl(tmp_path):
    store = JsonlSummaryStore(tmp_path / "s.jsonl")
    mgr = _manager(store)
    mgr.save_session_summary("gone.")
    result = mgr.wipe_all()
    assert result.ok
    assert not store.path.exists()


# ---------------------------------------------------------------------------
# Two tenants under one project root (accepted design, §4.1 / §4.7)
#
# The factory keys the summary file by the project root, so working
# directories under one root share it — on purpose, for the CLI. A
# multi-tenant host isolates tenants by injecting a manager per tenant
# (developer-guide part-6/4-multi-tenant-fs.md). Both halves are pinned.
# ---------------------------------------------------------------------------


def _tenants(tmp_path):
    app = tmp_path / "app"
    (app / ".git").mkdir(parents=True)
    alice = app / "users" / "alice"
    bob = app / "users" / "bob"
    alice.mkdir(parents=True)
    bob.mkdir(parents=True)
    return alice, bob


def test_factory_tenants_under_one_project_share_summaries(tmp_path, _factory_env):
    from agentao.embedding import build_from_environment

    alice_wd, bob_wd = _tenants(tmp_path)
    alice = build_from_environment(working_directory=alice_wd)
    bob = build_from_environment(working_directory=bob_wd)
    try:
        assert alice.memory_manager.summary_store.path == bob.memory_manager.summary_store.path
        alice.memory_manager.save_session_summary("ALICE-SUMMARY")
        assert "ALICE-SUMMARY" in bob.memory_manager.get_cross_session_tail()

        bob.memory_manager.clear_all_session_summaries()
        alice.memory_manager.archive_session()
        assert alice.memory_manager.session_summaries_remain() is False
    finally:
        alice.close()
        bob.close()


def test_injected_managers_isolate_tenants_for_reads_and_clears(tmp_path, _factory_env):
    from agentao.embedding import build_from_environment

    alice_wd, bob_wd = _tenants(tmp_path)

    def manager(wd):
        return MemoryManager(
            project_store=SQLiteMemoryStore.open(wd / ".agentao" / "memory.db"),
        )

    alice = build_from_environment(working_directory=alice_wd, memory_manager=manager(alice_wd))
    bob = build_from_environment(working_directory=bob_wd, memory_manager=manager(bob_wd))
    try:
        alice.memory_manager.save_session_summary("ALICE-SUMMARY")
        assert bob.memory_manager.get_cross_session_tail() == ""

        bob.memory_manager.save_session_summary("BOB-SUMMARY")
        bob.memory_manager.clear_all_session_summaries()
        assert alice.memory_manager.session_summaries_remain() is True
        assert not (_factory_env / ".agentao" / "memory").exists()
    finally:
        alice.close()
        bob.close()
        alice.memory_manager.close()
        bob.memory_manager.close()
