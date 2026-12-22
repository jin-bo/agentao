"""Memory management subpackage for Agentao.

Note: the :class:`MemoryStore` Protocol lives in
:mod:`agentao.capabilities.memory` and is re-exported from
:mod:`agentao.capabilities` only — pulling it through
``agentao.memory`` here would force ``import agentao.memory`` to load
the rest of ``agentao.capabilities`` (which after Issue #17 includes
the MCP registry concretes that drag the MCP SDK). Keeping memory
import-light is asserted by ``tests/test_memory_decoupling.py``.
"""

from .manager import MemoryManager
from .crystallizer import SkillCrystallizer
from .storage import SQLiteMemoryStore
from .models import (
    MemoryRecord,
    MemoryReviewItem,
    MemoryWipeResult,
    SessionSummaryRecord,
)

__all__ = [
    "MemoryManager",
    "SkillCrystallizer",
    "SQLiteMemoryStore",
    "MemoryRecord",
    "MemoryReviewItem",
    "MemoryWipeResult",
    "SessionSummaryRecord",
]
