"""Data models for the memory subsystem."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Literal

# --- Type aliases ---
MemoryScope = Literal["user", "project"]
MemoryType = Literal["preference", "profile", "project_fact", "workflow", "decision", "constraint", "note"]
MemorySource = Literal["explicit", "auto", "crystallized"]
MemoryConfidence = Literal["explicit_user", "inferred", "auto_summary"]
MemorySensitivity = Literal["normal", "sensitive", "blocked"]
ReviewStatus = Literal["pending", "approved", "rejected"]

# --- Constants ---
SESSION_TAIL_CHARS = 800


@dataclass
class MemoryRecord:
    """A 0.5.x long-term memory entry (``MemoryStore``; deprecated in 0.6.0)."""

    id: str
    scope: MemoryScope
    type: MemoryType
    key_normalized: str
    title: str
    content: str
    tags: List[str] = field(default_factory=list)
    keywords: List[str] = field(default_factory=list)
    source: MemorySource = "explicit"
    confidence: MemoryConfidence = "explicit_user"
    sensitivity: MemorySensitivity = "normal"
    created_at: str = ""
    updated_at: str = ""
    deleted_at: str | None = None


@dataclass
class SessionSummaryRecord:
    """A single session compaction summary."""

    id: str
    session_id: str
    summary_text: str
    tokens_before: int
    messages_summarized: int
    created_at: str


@dataclass
class MemoryReviewItem:
    """A 0.5.x crystallization candidate (``MemoryStore``; deprecated in 0.6.0)."""

    id: str
    scope: MemoryScope
    type: MemoryType
    key_normalized: str
    title: str
    content: str
    tags: List[str] = field(default_factory=list)
    evidence: str = ""
    source_session: str = ""
    occurrences: int = 1
    confidence: MemoryConfidence = "auto_summary"
    status: ReviewStatus = "pending"
    created_at: str = ""
    updated_at: str = ""


@dataclass(frozen=True)
class MemoryWipeResult:
    """Outcome of :meth:`agentao.agent.Agentao.clear_memory`.

    ``ok`` is the success signal. ``files_cleared`` holds the paths of the
    Markdown files that were emptied; a file that did not exist is in neither
    list. ``not_cleared`` names each part not confirmed cleared: a file's
    path, or ``"session summaries"``. Both kinds are confirmed by reading them
    back, so a part that cannot be read also counts as not cleared.
    """

    files_cleared: tuple[str, ...] = ()
    session_summaries_cleared: bool = False
    not_cleared: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        """Whether every part was confirmed cleared."""
        return not self.not_cleared
