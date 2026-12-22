"""A :class:`MemoryManager` over a SQLite store, as a host may inject one.

agentao itself writes session summaries to a JSONL (``memory/summaries.py``).
"""

from __future__ import annotations

from pathlib import Path

from agentao.memory import MemoryManager, SQLiteMemoryStore


def make_memory_manager(tmp_path) -> MemoryManager:
    """A manager whose store is ``<tmp_path>/.agentao/memory.db``."""
    return MemoryManager(
        project_store=SQLiteMemoryStore.open_or_memory(Path(tmp_path) / ".agentao" / "memory.db"),
    )
