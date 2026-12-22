"""MemoryManager: the session summaries of one agent.

Keeps one compaction summary per successful compaction in the injected
:class:`~agentao.capabilities.memory.SessionSummaryStore`, and reads recent
ones of *earlier* sessions back as the cross-session tail. Long-term memory is
not here: it is two Markdown files (:mod:`agentao.memory.files`; design
``docs/design/file-based-memory.md``). The manager is storage-agnostic: it
never imports :mod:`sqlite3` and builds no path.
"""

from __future__ import annotations

import logging
import threading
import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Dict, List, Optional

from .models import SESSION_TAIL_CHARS, SessionSummaryRecord
from .summaries import InMemorySummaryStore

if TYPE_CHECKING:
    from ..capabilities.memory import MemoryStore, SessionSummaryStore

logger = logging.getLogger(__name__)


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


class MemoryManager:
    """Session summaries, on a store the caller chooses.

    Args:
        project_store: a :class:`MemoryStore` a host injects; it keeps the
            summaries unless ``summary_store`` is given. Its long-term memory
            and review-queue methods are not called (deprecated in 0.6.0).
        user_store: accepted for hosts written for 0.5.x and only closed by
            :meth:`close`; nothing reads or writes it.
        summary_store: where session summaries go (keyword-only). The embedding
            factory passes a project JSONL or an in-memory store
            (``agentao.memory.summaries``; design §4.7). With neither store,
            summaries stay in memory.
    """

    def __init__(
        self,
        project_store: Optional["MemoryStore"] = None,
        user_store: Optional["MemoryStore"] = None,
        *,
        summary_store: Optional["SessionSummaryStore"] = None,
    ) -> None:
        self.project_store = project_store
        self.user_store = user_store
        if summary_store is None:
            summary_store = project_store if project_store is not None else InMemorySummaryStore()
        self.summary_store: "SessionSummaryStore" = summary_store

        # Session tracking
        self._session_id: str = uuid.uuid4().hex[:12]
        # The cross-session tail, computed at the first prompt build of a
        # session and kept until ``archive_session()`` or a clear: ``None``
        # means not computed yet, ``""`` computed and empty. A turn and a
        # compaction never read the summary store.
        self._tail_cache: Optional[str] = None
        # The record the last *successful* save wrote, for replay's
        # ``SESSION_SUMMARY_WRITTEN``; reset with the tail cache.
        self._last_saved_summary: Optional[SessionSummaryRecord] = None

        # One notice per store that could not be opened or read,
        # in report order; ``_store_problems_taken`` counts the ones a host
        # has already shown. See :meth:`take_store_problems`.
        self._store_problems: Dict[str, str] = {}
        self._store_problems_taken = 0
        self._store_problems_lock = threading.Lock()
        fallback = getattr(project_store, "fallback_reason", None)
        if isinstance(fallback, str) and fallback:
            self.note_store_problem("project", fallback)

    # =========================================================================
    # Store health
    # =========================================================================

    def note_store_problem(self, label: str, message: str) -> bool:
        """Record that the ``label`` store is unusable.

        The first message per store is kept; later ones are dropped, so a store
        that fails every session produces one notice. Returns ``True`` when
        this call recorded the store's first notice.
        """
        with self._store_problems_lock:
            if label in self._store_problems:
                return False
            self._store_problems[label] = message
            return True

    def take_store_problems(self) -> List[str]:
        """Notices about unusable stores that no caller has taken yet.

        A host shows these to the user: a store that cannot be read means the
        session runs without its summaries, and the log alone is easy to miss.
        Each notice is returned once.
        """
        with self._store_problems_lock:
            problems = list(self._store_problems.values())
            new = problems[self._store_problems_taken:]
            self._store_problems_taken = len(problems)
        return new

    def close(self) -> None:
        """Release the stores' resources. Safe to call more than once.

        Only the transient ``:memory:`` backing actually holds a connection between
        calls; this exists so a host can let go of it deterministically rather than
        waiting for the collector.
        """
        stores = [self.project_store, self.user_store]
        if all(self.summary_store is not s for s in stores):
            stores.append(self.summary_store)
        for store in stores:
            closer = getattr(store, "close", None)
            if closer is None:
                continue
            try:
                closer()
            except Exception:   # a store that cannot close must not fail a shutdown
                logger.debug("memory store close failed", exc_info=True)

    # =========================================================================
    # Session summaries
    # =========================================================================

    def save_session_summary(
        self,
        summary: str,
        tokens_before: int = 0,
        messages_summarized: int = 0,
    ) -> Optional[SessionSummaryRecord]:
        """Persist one compaction summary. Never raises.

        Returns the saved record, or ``None`` when the save failed (logged as
        a warning; the compaction stays committed). Only a successful save
        becomes :attr:`last_saved_summary`.
        """
        try:
            record = SessionSummaryRecord(
                id=uuid.uuid4().hex[:12],
                session_id=self._session_id,
                summary_text=summary.strip(),
                tokens_before=tokens_before,
                messages_summarized=messages_summarized,
                created_at=_now(),
            )
            self.summary_store.save_session_summary(record)
        except Exception as exc:
            logger.warning(
                "saving the session summary failed (%s: %s); the compaction "
                "is kept, the summary is not persisted",
                type(exc).__name__, exc,
            )
            return None
        self._last_saved_summary = record
        return record

    @property
    def last_saved_summary(self) -> Optional[SessionSummaryRecord]:
        """The record of this session's last successful save, or ``None``."""
        return self._last_saved_summary

    def get_recent_session_summaries(
        self,
        session_id: Optional[str] = None,
        limit: int = 5,
    ) -> List[SessionSummaryRecord]:
        sid = session_id or self._session_id
        return self.summary_store.list_session_summaries(session_id=sid, limit=limit)

    def archive_session(self, session_id: Optional[str] = None) -> None:
        """Start a new session: set its id and drop the tail cache and last save.

        Reads no store. ``session_id`` is the conversation's own id, and
        callers that have one pass it: summaries are written under this id,
        and the cross-session tail excludes only this id, so a manager keyed
        by a fresh random id reads a *resumed* conversation's own summaries
        back as an earlier session's — injected into ``<memory-stable>``
        while the same text is already in history as ``[Conversation
        Summary]``. Keyed by the conversation id, resuming it (``--resume``,
        ``/sessions resume``, ACP ``session/load``) adopts the id its
        summaries were written under. Anything but a non-empty string falls
        back to a fresh random id.
        """
        if isinstance(session_id, str) and session_id:
            self._session_id = session_id
        else:
            self._session_id = uuid.uuid4().hex[:12]
        self._reset_summary_state()

    def _reset_summary_state(self) -> None:
        self._tail_cache = None
        self._last_saved_summary = None

    def clear_all_session_summaries(self) -> bool:
        """Delete every session summary, from **all** sessions. Never raises.

        ``True`` only when the store raised nothing and a read-back finds no
        summary. An exception from the clear is a failure whatever the
        read-back says: a JSONL whose unlink failed can hold only unreadable
        lines and still read back empty. A surviving record is not inert, it
        comes back in a later prompt through :meth:`get_cross_session_tail`.
        The tail cache and the last saved record are reset either way.
        """
        try:
            self.summary_store.clear_session_summaries()
            return not self.summary_store.list_session_summaries(session_id=None, limit=1)
        except Exception:
            logger.warning("clearing session summaries failed", exc_info=True)
            return False
        finally:
            self._reset_summary_state()

    def get_cross_session_tail(self) -> str:
        """Return a formatted tail of summaries from previous sessions (not the current one).

        Current session's summaries already live in self.messages as [Conversation Summary]
        blocks — they need no separate channel. Summaries from previous sessions have no
        other path to the LLM after a restart, so this method surfaces them for
        cross-session continuity via the <memory-stable> block.

        Read once per session and cached (see ``_tail_cache``): another session's
        later writes or clear show up after the next :meth:`archive_session`.
        A store that cannot be read leaves the tail out, with a notice.

        Returns empty string when there are no prior-session summaries.
        """
        if self._tail_cache is None:
            self._tail_cache = self._compute_cross_session_tail()
        return self._tail_cache

    def _compute_cross_session_tail(self) -> str:
        try:
            all_recent = self.summary_store.list_session_summaries(session_id=None, limit=10)
        except Exception as exc:
            if _is_database_error(exc) or isinstance(exc, OSError):
                path = getattr(self.summary_store, "path", None) or getattr(
                    self.summary_store, "db_path", None
                )
                where = f" at {path}" if path else ""
                if self.note_store_problem(
                    "session summaries",
                    f"The session summary store{where} cannot be read "
                    f"({type(exc).__name__}: {exc}). This session starts "
                    f"without earlier sessions' summaries.",
                ):
                    logger.warning(
                        "session summary store%s cannot be read (%s: %s); "
                        "the cross-session tail is left out",
                        where, type(exc).__name__, exc,
                    )
            else:
                logger.debug("reading session summaries failed", exc_info=True)
            return ""
        try:
            cross = [s for s in all_recent if s.session_id != self._session_id]
            if not cross:
                return ""
            # newest first from the store; take up to 3, reverse to chronological for display.
            # Redacted before the cut, so a cut cannot split a secret into a
            # fragment the patterns no longer match (design §4.9).
            # Tags stripped first: a tag character inside a secret would stop
            # its pattern from matching, and the renderer strips it after.
            from ..security.secret_scan import redact
            from ..security.unicode_tags import strip_unicode_tags

            texts = [redact(strip_unicode_tags(s.summary_text)) for s in cross[:3]]
            combined = "\n\n---\n\n".join(reversed(texts))
            if len(combined) > SESSION_TAIL_CHARS:
                combined = combined[-SESSION_TAIL_CHARS:]
                nl = combined.find("\n")
                if nl != -1:
                    combined = combined[nl + 1:]
            return combined.strip()
        except Exception:
            return ""


def _is_database_error(exc: BaseException) -> bool:
    """``sqlite3.DatabaseError`` or a subclass, without importing ``sqlite3``."""
    return any(
        cls.__module__ == "sqlite3" and cls.__name__ == "DatabaseError"
        for cls in type(exc).__mro__
    )
