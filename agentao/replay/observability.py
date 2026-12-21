"""Replay-observability helpers (v1.1) extracted from ``agentao/agent.py``.

These emit ``CONTEXT_COMPRESSED`` and ``SESSION_SUMMARY_WRITTEN``
transport events each time the chat loop rewrites history. Keeping
them here (rather than inline on ``Agentao``) lets new observability
events live in one place alongside other replay primitives.

Callers import these functions directly — ``runtime/turn.py`` for the
turn-start snapshot, ``compaction/coordinator.py`` for the two events. The
three delegating methods ``Agentao`` used to carry were removed in 0.5.0.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from ..memory.models import SessionSummaryRecord
from ..transport import AgentEvent, EventType

if TYPE_CHECKING:  # pragma: no cover - import-time only
    from ..agent import Agentao


def _last_saved_summary(agent: "Agentao") -> Optional[SessionSummaryRecord]:
    """The manager's last successfully saved summary. Reads no store.

    Type-checked, so a host manager without the attribute (or a mock) counts
    as "none saved" rather than emitting from whatever it answers.
    """
    record = getattr(agent.memory_manager, "last_saved_summary", None)
    return record if isinstance(record, SessionSummaryRecord) else None


def latest_session_summary_id(agent: "Agentao") -> Optional[str]:
    """Return the id of this session's last saved summary, or ``None``."""
    record = _last_saved_summary(agent)
    return record.id if record is not None else None


def emit_context_compressed(
    agent: "Agentao",
    *,
    compression_type: str,
    reason: str,
    pre_msgs: int,
    post_msgs: int,
    pre_tokens: Optional[int] = None,
    post_tokens: Optional[int] = None,
    duration_ms: Optional[int] = None,
) -> None:
    """Emit a ``CONTEXT_COMPRESSED`` event over the agent's transport."""
    agent.transport.emit(AgentEvent(EventType.CONTEXT_COMPRESSED, {
        "type": compression_type,
        "reason": reason,
        "pre_msgs": pre_msgs,
        "post_msgs": post_msgs,
        "pre_est_tokens": pre_tokens,
        "post_est_tokens": post_tokens,
        "duration_ms": duration_ms,
    }))


def emit_session_summary_if_new(
    agent: "Agentao",
    previous_summary_id: Optional[str],
) -> Optional[str]:
    """Emit ``SESSION_SUMMARY_WRITTEN`` when the latest summary id changed.

    Returns the (possibly unchanged) latest summary id so a caller can
    keep polling across multiple compression events in one turn.
    """
    current = _last_saved_summary(agent)
    if current is None:
        return previous_summary_id
    if current.id == previous_summary_id:
        return previous_summary_id
    agent.transport.emit(AgentEvent(EventType.SESSION_SUMMARY_WRITTEN, {
        "summary_id": current.id,
        "session_id": agent._session_id,
        "tokens_before": current.tokens_before,
        "messages_summarized": current.messages_summarized,
        "summary_size": len(current.summary_text or ""),
    }))
    return current.id
