"""A memory store that cannot be read must not stop the session (codex #49701 / #49710).

A ``memory.db`` with a valid header and corrupt pages opens fine and then
fails every query. A host that injects one as ``project_store`` keeps its
session summaries there, and the cross-session tail reads them while building
the system prompt, so every ``chat()`` raised ``DatabaseError`` before the model was
called. A file that cannot be opened at all fell back to a transient store with
only a log line. Both now run without the store and give the host one notice.
"""

from __future__ import annotations

import logging
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from agentao.agent import Agentao
from agentao.memory import MemoryManager
from agentao.memory.storage import SQLiteMemoryStore


def _corrupt_db(path: Path) -> None:
    """A database whose header and schema survive and whose data pages do not."""
    store = SQLiteMemoryStore.open(path)
    manager = MemoryManager(project_store=store)
    for i in range(300):
        manager.save_session_summary(f"summary {i} " + "value " * 50)
    manager.close()
    data = bytearray(path.read_bytes())
    page = int.from_bytes(data[16:18], "big")
    for off in range(len(data) // 2 // page * page, len(data), page):
        data[off:off + page] = b"\xde\xad" * (page // 2)
    path.write_bytes(bytes(data))


def _reply(messages, tools, token):
    message = SimpleNamespace(content="ok", tool_calls=None, reasoning_content=None)
    return SimpleNamespace(
        choices=[SimpleNamespace(message=message, finish_reason="stop")],
        usage=None, model="m",
    )


def _agent(wd: Path, manager: MemoryManager) -> Agentao:
    agent = Agentao(
        api_key="k", base_url="https://api.example.test", model="m",
        working_directory=wd, logger=logging.getLogger("t"), memory_manager=manager,
    )
    agent._llm_call = _reply
    return agent


@pytest.fixture
def corrupt_store(tmp_path):
    db = tmp_path / ".agentao" / "memory.db"
    db.parent.mkdir(parents=True)
    _corrupt_db(db)
    store = SQLiteMemoryStore.open_or_memory(db)
    assert store.fallback_reason is None   # it opened: the damage is past the header
    return store


def test_a_store_with_corrupt_pages_does_not_fail_the_turn(tmp_path, corrupt_store, caplog):
    manager = MemoryManager(project_store=corrupt_store)
    agent = _agent(tmp_path, manager)
    try:
        with caplog.at_level(logging.WARNING, logger="agentao.memory.manager"):
            assert agent.chat("hi") == "ok"
            assert agent.chat("again") == "ok"
    finally:
        agent.close()
    warnings = [r for r in caplog.records if "cannot be read" in r.getMessage()]
    assert len(warnings) == 1                       # once, not once per read
    problems = manager.take_store_problems()
    assert len(problems) == 1 and "session summary store" in problems[0]
    assert manager.take_store_problems() == []      # each notice is taken once


def test_a_store_that_cannot_be_opened_gives_a_notice(tmp_path):
    db = tmp_path / "memory.db"
    db.write_bytes(b"this is not a database" * 100)
    store = SQLiteMemoryStore.open_or_memory(db)
    assert store.db_path == ":memory:"
    manager = MemoryManager(project_store=store)
    problems = manager.take_store_problems()
    assert len(problems) == 1 and str(db) in problems[0]


def test_the_cli_prints_each_notice_once(tmp_path, corrupt_store, capsys):
    from agentao.cli.input_loop import _report_memory_problems

    manager = MemoryManager(project_store=corrupt_store)
    manager.get_cross_session_tail()
    cli = SimpleNamespace(agent=SimpleNamespace(memory_manager=manager))
    _report_memory_problems(cli)
    _report_memory_problems(cli)
    out = " ".join(capsys.readouterr().out.split())
    assert out.count("cannot be read") == 1


def test_the_cli_ignores_a_mock_agent(capsys):
    from agentao.cli.input_loop import _report_memory_problems

    _report_memory_problems(SimpleNamespace(agent=MagicMock()))
    assert capsys.readouterr().out == ""
