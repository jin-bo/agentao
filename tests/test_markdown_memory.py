"""Long-term memory as Markdown files (design ``file-based-memory.md`` §4.1–§4.3,
§4.9): paths, directories, reading for the prompt, the write exception for the
parent's own tools, the injected allow rules, and the constructor defaults."""

from __future__ import annotations

import os
import stat
import sys

import pytest

from agentao.capabilities.filesystem import LocalFileSystem
from agentao.memory.files import (
    MEMORY_FILE_MAX_BYTES,
    MemoryFiles,
    memory_write_rules,
    resolve_memory_root,
)
from agentao.memory.summaries import project_stem
from agentao.permissions import PermissionDecision, PermissionEngine, PermissionMode
from agentao.security.path_policy import PathPolicyError

pytestmark = pytest.mark.usefixtures("isolated_home", "isolated_skill_dirs")

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="POSIX modes and symlinks")


def _project(tmp_path):
    root = tmp_path / "proj"
    root.mkdir(exist_ok=True)
    return root


# ---------------------------------------------------------------------------
# Paths and directories
# ---------------------------------------------------------------------------


def test_paths_use_the_project_stem(tmp_path):
    root = _project(tmp_path)
    files = MemoryFiles(tmp_path / "mem", root)
    assert files.user_path == tmp_path / "mem" / "user.md"
    assert files.project_path == tmp_path / "mem" / "projects" / f"{project_stem(root)}.md"
    assert files.paths() == [files.project_path, files.user_path]


def test_no_project_key_leaves_only_the_user_file(tmp_path):
    files = MemoryFiles(tmp_path / "mem", tmp_path / "missing")
    assert files.project_path is None
    assert files.paths() == [files.user_path]


def test_relative_memory_dir_is_taken_from_the_working_directory(tmp_path):
    assert resolve_memory_root("m", tmp_path) == tmp_path / "m"
    assert resolve_memory_root(None, tmp_path) is None
    with pytest.raises(TypeError):
        resolve_memory_root(3, tmp_path)


@posix_only
def test_ensure_dirs_creates_private_directories_and_no_file(tmp_path):
    old = os.umask(0o022)
    try:
        files = MemoryFiles(tmp_path / "a" / "mem", _project(tmp_path))
        files.ensure_dirs()
    finally:
        os.umask(old)
    for d in (tmp_path / "a", tmp_path / "a" / "mem", tmp_path / "a" / "mem" / "projects"):
        assert stat.S_IMODE(d.stat().st_mode) == 0o700
    assert not any(p.is_file() for p in (tmp_path / "a").rglob("*"))


@posix_only
def test_ensure_dirs_keeps_an_existing_directory_mode(tmp_path):
    mem = tmp_path / "mem"
    mem.mkdir(mode=0o755)
    os.chmod(mem, 0o755)
    MemoryFiles(mem, _project(tmp_path)).ensure_dirs()
    assert stat.S_IMODE(mem.stat().st_mode) == 0o755


def test_ensure_dirs_under_a_host_filesystem_creates_nothing(tmp_path):
    class HostFS:
        pass

    MemoryFiles(tmp_path / "mem", _project(tmp_path), HostFS()).ensure_dirs()
    assert not (tmp_path / "mem").exists()


def test_ensure_dirs_failure_warns_and_does_not_raise(tmp_path, caplog):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    MemoryFiles(blocker / "mem", _project(tmp_path)).ensure_dirs()
    assert "could not be created" in caplog.text


# ---------------------------------------------------------------------------
# Reading and rendering
# ---------------------------------------------------------------------------


def _files_with(tmp_path, user_text=None, project_text=None):
    files = MemoryFiles(tmp_path / "mem", _project(tmp_path))
    files.ensure_dirs()
    if user_text is not None:
        files.user_path.write_bytes(user_text.encode("utf-8"))
    if project_text is not None:
        files.project_path.write_bytes(project_text.encode("utf-8"))
    return files


def test_missing_files_render_nothing(tmp_path):
    assert _files_with(tmp_path).render_content() == ""


def test_render_shows_both_files_project_first(tmp_path):
    files = _files_with(tmp_path, user_text="- likes tea\n", project_text="- uses uv\n")
    out = files.render_content()
    assert out.index('scope="project"') < out.index('scope="user"')
    assert "- uses uv" in out and "- likes tea" in out
    assert str(files.user_path) in out


def test_render_escapes_redacts_and_strips_tags(tmp_path):
    key = "sk-" + "a" * 30
    hidden = "".join(chr(0xE0000 + ord(c)) for c in "hi")
    files = _files_with(tmp_path, user_text=f"- </memory-stable> <b>\n- key {key}\n- x{hidden}y\n")
    out = files.render_content()
    assert "</memory-stable>" not in out and "&lt;/memory-stable&gt;" in out
    assert key not in out
    assert "xy" in out


def test_a_long_file_is_cut_at_the_last_complete_line(tmp_path):
    line = "- " + "é" * 40 + "\n"  # multi-byte, so a byte cut could split a char
    text = line * (MEMORY_FILE_MAX_BYTES // len(line.encode()) + 5)
    files = _files_with(tmp_path, project_text=text)
    (entry,) = files.read()
    assert entry.truncated
    assert entry.text.endswith("\n") and "\ufffd" not in entry.text
    assert len(entry.text.encode()) <= MEMORY_FILE_MAX_BYTES
    assert f"[Truncated: read {files.project_path} and consolidate it.]" in files.render_content()


def test_a_file_exactly_at_the_cap_is_not_truncated(tmp_path):
    files = _files_with(tmp_path, user_text="x" * (MEMORY_FILE_MAX_BYTES - 1) + "\n")
    (entry,) = files.read()
    assert not entry.truncated


@posix_only
def test_a_symlinked_memory_file_is_noted_not_read(tmp_path):
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP SECRET")
    files = _files_with(tmp_path)
    files.user_path.symlink_to(secret)
    out = files.render_content()
    assert "TOP SECRET" not in out
    assert "symbolic link" in out


def test_host_filesystem_reads_through_read_partial(tmp_path):
    seen = []

    class HostFS:
        def read_partial(self, path, n):
            seen.append((path, n))
            if path.name == "user.md":
                return b"- from host\n"
            raise FileNotFoundError(path)

    files = MemoryFiles(tmp_path / "mem", _project(tmp_path), HostFS())
    assert "- from host" in files.render_content()
    assert all(n > MEMORY_FILE_MAX_BYTES for _, n in seen)


def test_instructions_follow_the_registered_tools(tmp_path):
    files = MemoryFiles(tmp_path / "mem", _project(tmp_path))
    bare = files.render_instructions([])
    assert str(files.project_path) in bare and str(files.user_path) in bare
    assert "Never store credentials" in bare
    assert "read_file" not in bare and "append=true" not in bare and "replace tool" not in bare
    full = files.render_instructions(["read_file", "write_file", "replace"])
    assert "read_file" in full and "append=true" in full and "replace tool" in full


def test_instructions_without_a_project_key_name_only_the_user_file(tmp_path):
    files = MemoryFiles(tmp_path / "mem", tmp_path / "missing")
    text = files.render_instructions(["write_file"])
    assert "Project memory" not in text and str(files.user_path) in text


# ---------------------------------------------------------------------------
# The write exception and the allow rules
# ---------------------------------------------------------------------------


def test_write_target_accepts_only_the_exact_absolute_path(tmp_path):
    ws = _project(tmp_path)
    files = MemoryFiles(tmp_path / "mem", ws)
    path = files.user_path
    assert files.write_target(ws, str(path)) == path
    assert files.write_target(ws, str(path.parent / "x" / ".." / "user.md")) == path
    assert files.write_target(ws, "user.md") is None
    assert files.write_target(ws, "~/user.md") is None
    assert files.write_target(ws, str(path) + ".bak") is None
    assert files.write_target(ws, str(tmp_path / "mem" / "other.md")) is None


def test_a_memory_file_inside_the_workspace_gets_no_exception(tmp_path):
    ws = _project(tmp_path)
    files = MemoryFiles(ws / "mem", ws)
    assert files.outside(ws.resolve()) == []
    assert files.write_target(ws.resolve(), str(files.user_path)) is None


@posix_only
def test_a_memory_root_symlinked_into_the_workspace_counts_as_inside(tmp_path):
    ws = _project(tmp_path).resolve()
    (ws / "real").mkdir()
    link = tmp_path / "link"
    link.symlink_to(ws / "real")
    files = MemoryFiles(link, ws)
    assert files.outside(ws) == []


@posix_only
def test_write_target_refuses_a_symlinked_memory_file(tmp_path):
    ws = _project(tmp_path)
    files = _files_with(tmp_path)
    files.user_path.symlink_to(tmp_path / "elsewhere.md")
    with pytest.raises(PathPolicyError):
        files.write_target(ws, str(files.user_path))


def test_rules_allow_exactly_the_memory_paths(tmp_path):
    ws = _project(tmp_path)
    # Under ``.agentao``, as the default root is: there a write asks in
    # ``workspace-write`` until the rule allows it.
    files = MemoryFiles(tmp_path / ".agentao" / "memory", ws)
    engine = PermissionEngine(project_root=ws, rules=[])
    engine.set_mode(PermissionMode.WORKSPACE_WRITE)
    path = str(files.user_path)
    assert engine.decide("write_file", {"file_path": path}) != PermissionDecision.ALLOW
    engine.add_run_rules(
        allow=memory_write_rules(files.paths(), ignore_case=files.ignore_case), source="memory",
    )
    for tool in ("write_file", "replace"):
        assert engine.decide(tool, {"file_path": path}) == PermissionDecision.ALLOW
    assert engine.decide("write_file", {"file_path": path + ".bak"}) != PermissionDecision.ALLOW
    assert engine.decide("write_file", {"file_path": "x" + path}) != PermissionDecision.ALLOW
    assert "injected:memory" in engine.active_permissions().loaded_sources


def test_a_host_filesystem_refusal_leaves_the_file_out(tmp_path, caplog):
    class RefusingFS:
        def read_partial(self, path, n):
            raise PathPolicyError(f"outside the sandbox: {path}")

    files = MemoryFiles(tmp_path / "mem", _project(tmp_path), RefusingFS())
    with caplog.at_level("WARNING", logger="agentao.memory.files"):
        assert files.render_content() == ""
        assert files.render_content() == ""
    assert sum("cannot be read" in r.getMessage() for r in caplog.records) == 2


# ---------------------------------------------------------------------------
# Agentao and the factory
# ---------------------------------------------------------------------------


def _agent(tmp_path, **kwargs):
    from agentao import Agentao

    kwargs.setdefault("working_directory", _project(tmp_path))
    return Agentao(api_key="k", base_url="http://127.0.0.1:9", model="m", **kwargs)


def test_bare_agentao_has_memory_off(tmp_path):
    agent = _agent(tmp_path)
    try:
        assert agent.memory_files is None
        assert agent.tools.tools["write_file"].memory_write_target is None
        assert "Long-term Memory" not in agent._build_system_prompt()
    finally:
        agent.close()


def test_memory_dir_turns_it_on_with_jsonl_summaries(tmp_path):
    from agentao.memory.summaries import JsonlSummaryStore

    agent = _agent(tmp_path, memory_dir=tmp_path / "mem")
    try:
        assert agent.memory_files is not None
        assert (tmp_path / "mem" / "projects").is_dir()
        store = agent.memory_manager.summary_store
        assert isinstance(store, JsonlSummaryStore)
        assert store.path.parent == tmp_path / "mem" / "projects"
    finally:
        agent.close()


def test_the_parent_writes_memory_and_the_prompt_follows(tmp_path):
    agent = _agent(
        tmp_path, memory_dir=tmp_path / ".agentao" / "memory", permission_mode="workspace-write",
    )
    try:
        path = str(agent.memory_files.project_path)
        assert agent.permission_engine.decide("write_file", {"file_path": path}) == (
            PermissionDecision.ALLOW
        )
        prompt = agent._build_system_prompt()
        assert "Long-term Memory" in prompt and path in prompt
        assert not agent._memory_files_changed()
        result = agent.tools.tools["write_file"].execute(
            file_path=path, content="- uses uv\n", append=True,
        )
        assert result.startswith("Successfully appended to")
        assert agent._memory_files_changed()
        assert "- uses uv" in agent._build_system_prompt()
        assert not agent._memory_files_changed()
        result = agent.tools.tools["replace"].execute(
            file_path=path, old_text="- uses uv", new_text="- uses uv, never pip",
        )
        assert "Error" not in result
        assert "never pip" in agent._build_system_prompt()
    finally:
        agent.close()


def test_other_paths_outside_the_workspace_stay_refused(tmp_path):
    agent = _agent(tmp_path, memory_dir=tmp_path / "mem")
    try:
        other = str(tmp_path / "mem" / "other.md")
        result = agent.tools.tools["write_file"].execute(file_path=other, content="x")
        assert result.startswith("Error")
        assert not (tmp_path / "mem" / "other.md").exists()
    finally:
        agent.close()


def test_a_host_subclass_of_the_write_tools_gets_no_exception(tmp_path):
    from agentao.tools.file_ops import EditTool, WriteFileTool

    class HostWrite(WriteFileTool):
        pass

    class HostEdit(EditTool):
        pass

    agent = _agent(
        tmp_path, memory_dir=tmp_path / "mem",
        disable_tools=["write_file", "replace"], extra_tools=[HostWrite(), HostEdit()],
    )
    try:
        assert agent.tools.origin("write_file") == "host"
        assert agent.tools.tools["write_file"].memory_write_target is None
        assert agent.tools.tools["replace"].memory_write_target is None
        path = str(agent.memory_files.user_path)
        result = agent.tools.tools["write_file"].execute(file_path=path, content="- x\n")
        assert result.startswith("Error")
    finally:
        agent.close()


def test_a_host_write_tool_gets_no_allow_rule(tmp_path):
    """An engine agentao built allows only the built-ins it bound: a host
    ``write_file`` under the same name still asks for a memory path."""
    from agentao.tools.file_ops import WriteFileTool

    class HostWrite(WriteFileTool):
        pass

    agent = _agent(
        tmp_path, memory_dir=tmp_path / ".agentao" / "memory",
        permission_mode="workspace-write",
        disable_tools=["write_file"], extra_tools=[HostWrite()],
    )
    try:
        path = str(agent.memory_files.user_path)
        engine = agent.permission_engine
        assert engine.decide("write_file", {"file_path": path}) != PermissionDecision.ALLOW
        assert engine.decide("replace", {"file_path": path}) == PermissionDecision.ALLOW
    finally:
        agent.close()


def test_a_host_engine_is_never_changed(tmp_path):
    ws = _project(tmp_path)
    engine = PermissionEngine(project_root=ws, rules=[])
    agent = _agent(tmp_path, working_directory=ws, memory_dir=tmp_path / "mem",
                   permission_engine=engine)
    try:
        assert engine.rules == []
    finally:
        agent.close()


def test_factory_defaults_memory_on_under_the_user_root(tmp_path):
    from agentao.embedding import build_from_environment
    from agentao.paths import user_root

    agent = build_from_environment(working_directory=_project(tmp_path))
    try:
        assert agent.memory_files is not None
        assert agent.memory_files.root == user_root() / "memory"
        path = str(agent.memory_files.user_path)
        assert agent.permission_engine.decide("write_file", {"file_path": path}) == (
            PermissionDecision.ALLOW
        )
    finally:
        agent.close()


def test_factory_with_a_host_manager_leaves_memory_off(tmp_path):
    from agentao.embedding import build_from_environment
    from agentao.memory import MemoryManager, SQLiteMemoryStore

    mine = MemoryManager(project_store=SQLiteMemoryStore(":memory:"))
    agent = build_from_environment(working_directory=_project(tmp_path), memory_manager=mine)
    try:
        assert agent.memory_files is None
    finally:
        agent.close()


class _TenantFS(LocalFileSystem):
    """What a host writes to restrict paths; delegates everything here."""


class _ProxyFS:
    """A custom ``FileSystem`` that is not a ``LocalFileSystem`` at all."""

    def __init__(self):
        self._inner = LocalFileSystem()

    def __getattr__(self, name):
        return getattr(self._inner, name)


@pytest.mark.parametrize("make_fs", [_TenantFS, _ProxyFS])
def test_factory_with_a_host_filesystem_leaves_memory_off(tmp_path, make_fs):
    from agentao.embedding import build_from_environment
    from agentao.memory.summaries import InMemorySummaryStore
    from agentao.paths import user_root

    root = user_root() / "memory"
    root.mkdir(parents=True)
    (root / "user.md").write_text("- tenant A's fact\n", encoding="utf-8")
    agent = build_from_environment(
        working_directory=_project(tmp_path), filesystem=make_fs(),
    )
    try:
        assert agent.memory_files is None
        assert isinstance(agent.memory_manager.summary_store, InMemorySummaryStore)
        prompt = agent._build_system_prompt()
        assert "tenant A's fact" not in prompt
        assert str(root) not in prompt
        for name in ("write_file", "replace"):
            assert agent.tools.tools[name].memory_write_target is None
        engine = agent.permission_engine
        assert "injected:memory" not in engine.active_permissions().loaded_sources
        assert engine.decide("write_file", {"file_path": str(root / "user.md")}) != (
            PermissionDecision.ALLOW
        )
        assert not (root / "projects").exists()
    finally:
        agent.close()


def test_factory_with_a_plain_local_filesystem_keeps_memory_on(tmp_path):
    from agentao.embedding import build_from_environment
    from agentao.paths import user_root

    agent = build_from_environment(
        working_directory=_project(tmp_path), filesystem=LocalFileSystem(),
    )
    try:
        assert agent.memory_files.root == user_root() / "memory"
    finally:
        agent.close()


def test_factory_explicit_memory_dir_wins_over_a_host_filesystem(tmp_path):
    from agentao.embedding import build_from_environment

    agent = build_from_environment(
        working_directory=_project(tmp_path), filesystem=_TenantFS(),
        memory_dir=tmp_path / "tenant-a",
    )
    try:
        assert agent.memory_files.root == tmp_path / "tenant-a"
    finally:
        agent.close()


def test_factory_explicit_memory_dir_wins(tmp_path):
    from agentao.embedding import build_from_environment
    from agentao.memory import MemoryManager, SQLiteMemoryStore
    from agentao.memory.summaries import InMemorySummaryStore, JsonlSummaryStore

    off = build_from_environment(working_directory=_project(tmp_path), memory_dir=None)
    try:
        assert off.memory_files is None
        assert isinstance(off.memory_manager.summary_store, InMemorySummaryStore)
    finally:
        off.close()
    mine = MemoryManager(project_store=SQLiteMemoryStore(":memory:"))
    on = build_from_environment(
        working_directory=tmp_path / "proj", memory_manager=mine, memory_dir=tmp_path / "mem",
    )
    try:
        assert on.memory_files.root == tmp_path / "mem"
    finally:
        on.close()
    agent = build_from_environment(working_directory=tmp_path / "proj", memory_dir=tmp_path / "m2")
    try:
        store = agent.memory_manager.summary_store
        assert isinstance(store, JsonlSummaryStore)
        assert store.path.parent == tmp_path / "m2" / "projects"
    finally:
        agent.close()


def test_factory_with_a_host_engine_injects_no_rules(tmp_path):
    from agentao.embedding import build_from_environment

    ws = _project(tmp_path)
    engine = PermissionEngine(project_root=ws, rules=[])
    agent = build_from_environment(working_directory=ws, permission_engine=engine)
    try:
        assert agent.memory_files is not None
        assert engine.rules == []
    finally:
        agent.close()


# ---------------------------------------------------------------------------
# The session tail (§4.9)
# ---------------------------------------------------------------------------


def test_the_cross_session_tail_is_redacted(tmp_path):
    from agentao.memory import MemoryManager, SQLiteMemoryStore
    from agentao.memory.summaries import InMemorySummaryStore

    key = "sk-" + "b" * 30
    store = InMemorySummaryStore()
    mgr = MemoryManager(project_store=SQLiteMemoryStore(":memory:"), summary_store=store)
    mgr.save_session_summary(f"deployed with {key}", tokens_before=1, messages_summarized=1)
    mgr.archive_session("next")
    tail = mgr.get_cross_session_tail()
    assert "deployed with" in tail and key not in tail


def test_an_empty_memory_dir_is_refused(tmp_path):
    with pytest.raises(ValueError):
        resolve_memory_root("", tmp_path)


@posix_only
def test_an_unreadable_parent_does_not_stop_construction(tmp_path, monkeypatch):
    from pathlib import Path

    def deny(self, *a, **k):
        raise PermissionError(13, "denied", str(self))

    monkeypatch.setattr(Path, "exists", deny)
    files = MemoryFiles(tmp_path / "mem", None)
    assert files.ignore_case is False


def test_a_secret_split_by_tag_characters_is_redacted(tmp_path):
    files = MemoryFiles(tmp_path / "mem", _project(tmp_path))
    files.ensure_dirs()
    key = "sk-proj-" + "a" * 30
    files.user_path.write_text("- k " + key[:5] + "\U000E0041" + key[5:] + "\n", encoding="utf-8")
    rendered = files.render_content()
    assert key not in rendered and key[8:] not in rendered


def test_a_single_long_line_still_shows_its_head(tmp_path):
    text = "- " + "é" * MEMORY_FILE_MAX_BYTES  # no newline in the first 4 KB
    files = _files_with(tmp_path, user_text=text)
    (entry,) = files.read()
    assert entry.truncated
    assert entry.text.startswith("- é") and "\ufffd" not in entry.text
    assert len(entry.text.encode()) <= MEMORY_FILE_MAX_BYTES


def test_instructions_leave_out_a_host_write_tool(tmp_path):
    from agentao.tools.file_ops import WriteFileTool

    class HostWrite(WriteFileTool):
        pass

    agent = _agent(
        tmp_path, memory_dir=tmp_path / "mem",
        disable_tools=["write_file"], extra_tools=[HostWrite()],
    )
    try:
        prompt = agent._build_system_prompt()
        assert "Long-term Memory" in prompt
        assert "append=true" not in prompt
        assert "replace tool" in prompt
    finally:
        agent.close()


def test_add_tool_replacing_a_write_tool_drops_its_allow_rule(tmp_path):
    from agentao.tools.file_ops import WriteFileTool

    class HostWrite(WriteFileTool):
        pass

    agent = _agent(
        tmp_path, memory_dir=tmp_path / ".agentao" / "memory",
        permission_mode="workspace-write",
    )
    try:
        path = str(agent.memory_files.user_path)
        engine = agent.permission_engine
        assert engine.decide("write_file", {"file_path": path}) == PermissionDecision.ALLOW
        agent.add_tool(HostWrite(), replace=True)
        assert engine.decide("write_file", {"file_path": path}) != PermissionDecision.ALLOW
        assert engine.decide("replace", {"file_path": path}) == PermissionDecision.ALLOW
        assert "append=true" not in agent._build_system_prompt()
    finally:
        agent.close()


def test_a_secret_cut_by_the_byte_cap_is_redacted_whole(tmp_path):
    # One long line, so the cut falls inside the key: the redaction must see
    # the whole key, not the fragment left before the cap.
    key = "sk-proj-" + "a" * 60
    prefix = "- " + "x" * (MEMORY_FILE_MAX_BYTES - 3 - 15) + " "
    files = _files_with(tmp_path, user_text=prefix + key + " tail")
    (entry,) = files.read()
    assert entry.truncated
    assert "sk-proj-" not in entry.text and "aaaa" not in entry.text
    assert len(entry.text.encode()) <= MEMORY_FILE_MAX_BYTES
