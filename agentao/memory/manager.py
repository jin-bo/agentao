"""MemoryManager: persistent-memory orchestration for Agentao.

Routes reads/writes across one project-scope and one optional
user-scope :class:`MemoryStore`, validates through ``MemoryGuard``,
and maintains a ``write_version`` counter for dirty-flag detection by
callers. The manager itself is storage-agnostic: it never imports
:mod:`sqlite3` and never knows about ``Path`` / disk I/O.
"""

from __future__ import annotations

import json
import logging
import threading
import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Literal, Optional, Tuple, TypeVar

from .guards import MemoryGuard, SensitiveMemoryError
from .models import (
    MAX_AUTO_ENTRIES_PER_SCOPE,
    SESSION_TAIL_CHARS,
    MemoryRecord,
    MemoryReviewItem,
    MemoryWipeResult,
    MemoryWipeTarget,
    SaveMemoryRequest,
    SessionSummaryRecord,
)

if TYPE_CHECKING:
    from ..capabilities.memory import MemoryStore, SessionSummaryStore

logger = logging.getLogger(__name__)

_T = TypeVar("_T")

# How much of a replaced entry's value a save_memory result quotes (#738);
# the same cut the <memory-stable> block makes.
_PREVIOUS_VALUE_MAX_CHARS = 240


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%dT%H:%M:%S")


class MemoryManager:
    """Manages all Agentao memory layers via injected stores.

    Takes pre-built :class:`MemoryStore` instances rather than disk
    paths; the embedding factory (or any host) constructs the stores
    and passes them in. CLI / ACP wiring lives in
    ``agentao.embedding.build_from_environment``; tests construct
    stores via :meth:`SQLiteMemoryStore.open_or_memory` /
    :meth:`SQLiteMemoryStore.open`.

    Args:
        project_store: project-scope persistent store (always present).
        user_store: optional cross-project user-scope store. ``None``
            downgrades user-scope writes to project scope (matches the
            pre-#16 behavior when ``global_root`` was ``None``), and says so
            in the log rather than silently — see :meth:`upsert`.
        guard: optional :class:`MemoryGuard`; defaults to a fresh one.
        summary_store: where session summaries go (keyword-only). ``None``
            keeps them in ``project_store``, so a host's own store keeps
            owning them. The embedding factory passes a project JSONL or an
            in-memory store (``agentao.memory.summaries``; design
            ``file-based-memory.md`` §4.7).
    """

    def __init__(
        self,
        project_store: "MemoryStore",
        user_store: Optional["MemoryStore"] = None,
        guard: Optional[MemoryGuard] = None,
        *,
        summary_store: Optional["SessionSummaryStore"] = None,
    ) -> None:
        self.project_store = project_store
        self.user_store = user_store
        self.guard = guard or MemoryGuard()
        self.summary_store: "SessionSummaryStore" = (
            summary_store if summary_store is not None else project_store
        )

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

        # Monotonic counter incremented on every mutating operation.
        # One manager is now written from more than one thread — a sub-agent's
        # ``save_memory`` writes through its *parent's* manager, and a
        # background sub-agent does it from its own thread (#260) — and
        # ``+= 1`` on an attribute is a read-modify-write the interpreter may
        # split between the load and the store. A lost increment leaves
        # ``MemoryRetriever`` recalling a stale index, so the bump takes a lock.
        self._write_version: int = 0
        self._write_version_lock = threading.Lock()
        # Held across save_from_tool's prior-entry lookup and its upsert, so
        # two threads saving one key (a parent and a background sub-agent)
        # cannot both read "no entry" and both report a new one (#738).
        # Re-entrant: a host ``upsert`` override may call back into the
        # manager. It does not order writers in other processes.
        self._save_lock = threading.RLock()
        # Stores whose ``change_version()`` failure has been warned about once.
        self._change_version_warned: set = set()
        # One notice per store that could not be read (or was never opened),
        # in report order; ``_store_problems_taken`` counts the ones a host
        # has already shown. See :meth:`take_store_problems`.
        self._store_problems: Dict[str, str] = {}
        self._store_problems_taken = 0
        # Every guarded read that failed, notice or not. A cache built from a
        # failed read (the recall index) compares this before and after, so
        # it does not keep an empty answer once the store reads again.
        self._read_failures = 0
        self._store_problems_lock = threading.Lock()
        fallback = getattr(project_store, "fallback_reason", None)
        if isinstance(fallback, str) and fallback:
            self.note_store_problem("project", fallback)

    # =========================================================================
    # Store health
    # =========================================================================

    def note_store_problem(self, label: str, message: str) -> bool:
        """Record that the ``label`` store (``"project"`` / ``"user"``) is unusable.

        The first message per store is kept; later ones are dropped, so a store
        that fails every turn produces one notice. The embedding factory calls
        this for a user store it could not open. Returns ``True`` when this
        call recorded the store's first notice.
        """
        with self._store_problems_lock:
            if label in self._store_problems:
                return False
            self._store_problems[label] = message
            return True

    def take_store_problems(self) -> List[str]:
        """Notices about unusable stores that no caller has taken yet.

        A host shows these to the user: a store that cannot be read means the
        session runs without those memories, and the log alone is easy to miss.
        Each notice is returned once.
        """
        with self._store_problems_lock:
            problems = list(self._store_problems.values())
            new = problems[self._store_problems_taken:]
            self._store_problems_taken = len(problems)
        return new

    def _read_store(self, label: str, store: Any, read: Callable[[Any], _T], default: _T) -> _T:
        """Run ``read(store)``; on a database error return ``default`` and note it.

        A ``memory.db`` with a valid header and corrupt pages opens fine and
        then fails every query. Reads on the turn path (the stable block, the
        recall index) went through here unguarded, so every ``chat()`` raised
        before the model was called. The session now runs without that store's
        memories instead. The manager does not import ``sqlite3`` (see the
        module docstring), so the class is matched by its module.
        """
        try:
            return read(store)
        except Exception as exc:
            if not _is_database_error(exc):
                raise
            with self._store_problems_lock:
                self._read_failures += 1
            path = getattr(store, "db_path", None)
            where = f" at {path}" if isinstance(path, str) else ""
            # ``OperationalError`` ("database is locked", an I/O error) says
            # nothing about the file's contents: advising a user to move a
            # healthy store aside that another session is writing would lose
            # its memories. Only the other database errors point at corruption.
            if _is_sqlite_error(exc, "OperationalError"):
                advice = (
                    "The file may be locked by another process or unavailable; "
                    "do not move it aside unless the error persists."
                )
            else:
                advice = "The file may be corrupt: move it aside to start a fresh one."
            first = self.note_store_problem(
                label,
                f"The {label} memory store{where} cannot be read "
                f"({type(exc).__name__}: {exc}). This session runs without "
                f"its memories. {advice}",
            )
            if first:
                logger.warning(
                    "%s memory store%s cannot be read (%s: %s); continuing without it",
                    label, where, type(exc).__name__, exc,
                )
            else:
                logger.debug("%s memory store read failed", label, exc_info=True)
            return default

    @property
    def read_failures(self) -> int:
        """How many guarded store reads have failed. Moves on every failure."""
        return self._read_failures

    @property
    def write_version(self) -> int:
        """Increments on every save/delete/clear -- use for dirty-flag detection."""
        return self._write_version

    def _bump_write_version(self) -> None:
        with self._write_version_lock:
            self._write_version += 1

    def store_change_version(self) -> tuple:
        """Each present store's ``change_version()``, or ``None`` where it has none.

        Unlike :attr:`write_version`, this also moves on writes made by another
        manager or process on the same store. Use it for caches of store
        contents (the recall index). Do **not** use it for the system-prompt
        dirty flag: the ``<memory-stable>`` prefix must stay byte-identical
        until this session writes, or the prompt cache breaks every turn.

        ``change_version`` is optional on :class:`MemoryStore`. A store without
        it, or one whose answer is not an ``int``, or one that raises, gives
        ``None`` — the cache then falls back to :attr:`write_version` alone.
        An absent user store contributes no entry, so ``None`` always means
        "this store cannot report its changes".

        A probe that raises logs one warning per store, then debug lines: a
        store that keeps failing has silently lost cross-writer recall.
        """
        versions = []
        for label, store in (("project", self.project_store), ("user", self.user_store)):
            if store is None:
                continue
            version = None
            probe = getattr(store, "change_version", None)
            if callable(probe):
                try:
                    answer = probe()
                except Exception:
                    if label in self._change_version_warned:
                        logger.debug("memory store change_version failed", exc_info=True)
                    else:
                        self._change_version_warned.add(label)
                        logger.warning(
                            "%s memory store change_version() failed; recall will "
                            "not see memories written by other sessions until this "
                            "session writes one",
                            label,
                            exc_info=True,
                        )
                else:
                    if isinstance(answer, int) and not isinstance(answer, bool):
                        version = answer
            versions.append(version)
        return tuple(versions)

    def close(self) -> None:
        """Release both stores' resources. Safe to call more than once.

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
    # High-level upsert (used by save_from_tool and future guard pipeline)
    # =========================================================================

    def upsert(self, request: SaveMemoryRequest) -> MemoryRecord:
        """Validate, classify, and persist a memory entry.

        Raises:
            ValueError: if key or content fails validation
            SensitiveMemoryError: if content contains secrets
        """
        normalized = self.guard.normalize_key(request.key)
        title = self.guard.validate_title(request.key)
        content = self.guard.validate_content(request.value)
        self.guard.detect_sensitive(content)

        scope = self.guard.classify_scope(normalized, request.tags, request.scope)
        # Downgrade user scope to project when no user store is configured.
        # The behaviour stays — bare construction is project-scope-only by
        # design, and a library embedder needs the write to land somewhere —
        # but it is no longer silent: nothing in the logs distinguished "saved
        # as project because you asked" from "saved as project because this
        # manager has no user store" (#260).
        #
        # An explicit ``scope="user"`` is a request that was not honoured, so
        # it warns. An inferred one is the classifier's reading of a key or a
        # tag (``user_`` prefix, ``preference`` / ``profile`` tag), which on a
        # project-only manager is the ordinary case rather than a fault and
        # would warn on a large share of writes — that one goes to
        # ``agentao.log`` at debug instead. Neither records ``key`` or
        # ``value``: the requested and the actual scope are the whole point,
        # and the content is what the memory guard exists to keep out of logs.
        if scope == "user" and self.user_store is None:
            scope = "project"
            if request.scope == "user":
                logger.warning(
                    "save_memory asked for user scope and was saved to project "
                    "scope: this MemoryManager has no user store configured",
                )
            else:
                logger.debug(
                    "memory classified as user scope, saved to project scope: "
                    "no user store configured",
                )
        type_ = self.guard.classify_type(normalized, request.tags, request.type)
        keywords = self.guard.extract_keywords(title, request.tags, content)

        now = _now()
        store = self._store_for_scope(scope)
        existing = store.get_memory_by_scope_key(scope, normalized)

        record = MemoryRecord(
            id=existing.id if existing else uuid.uuid4().hex[:8],
            scope=scope,
            type=type_,
            key_normalized=normalized,
            title=title,
            content=content,
            tags=request.tags,
            keywords=keywords,
            source=request.source,
            confidence="explicit_user" if request.source == "explicit" else "auto_summary",
            sensitivity="normal",
            created_at=existing.created_at if existing else now,
            updated_at=now,
            deleted_at=None,
        )

        saved = store.upsert_memory(record)
        self._bump_write_version()

        # Enforce auto-entry limit
        if request.source == "auto":
            self._enforce_auto_limit(scope)

        return saved

    # =========================================================================
    # Tool interface
    # =========================================================================

    def save_from_tool(
        self,
        key: str,
        value: str,
        tags: List[str],
        scope: Optional[str] = None,
        type: Optional[str] = None,
    ) -> str:
        """Route a save_memory LLM tool call through the store.

        The result names the scope the entry was saved in and where that
        store keeps it, so the model can report the location instead of
        guessing it (#751). It also says when the scope was inferred rather
        than passed, and when a ``user`` scope was downgraded to ``project``.

        It also says whether the save created the entry or replaced one, and
        gives a replaced entry's previous value (#738). A save refreshes the
        ``<memory-stable>`` block within the same turn, so without this the
        model read its own new entry there as an older one and told the user
        the preference had already existed.
        """
        try:
            with self._save_lock:
                prior = self._lookup_prior_entry(key, tags or [], scope)
                saved = self.upsert(
                    SaveMemoryRequest(
                        key=key,
                        value=value,
                        tags=tags or [],
                        scope=scope,
                        type=type,
                    )
                )
            inferred = scope not in ("user", "project")
            # Recomputed here rather than returned by ``upsert``, so a host
            # subclass that overrides ``upsert`` still sees every tool save.
            # The classifier is pure, so this is the scope ``upsert`` chose
            # before its own downgrade.
            wanted = self.guard.classify_scope(
                self.guard.normalize_key(key), tags or [], scope,
            )
            # Only the missing user store is reported: a host ``upsert`` that
            # moved the entry for its own reasons did not downgrade it.
            downgraded = (
                wanted == "user" and saved.scope == "project" and self.user_store is None
            )
            scope_text = saved.scope + (
                ", inferred from the key and tags" if inferred and not downgraded else ""
            )
            location = self._store_location(self._store_for_scope(saved.scope))
            result = (
                f"Saved memory: {saved.key_normalized} "
                f"(scope: {scope_text}; store: {location})."
            )
            if downgraded:
                asked = "was requested" if scope == "user" else "was inferred from the key and tags"
                result += (
                    f" User scope {asked}, but this agent has no user memory "
                    "store, so the entry was saved in project scope."
                )
            result += self._prior_entry_note(prior, saved)
            return result
        except SensitiveMemoryError as e:
            return str(e)
        except Exception as e:
            return f"Error saving memory: {e}"

    def _lookup_prior_entry(
        self, key: str, tags: List[str], scope: Optional[str],
    ) -> Optional[Tuple[str, str, Optional[MemoryRecord]]]:
        """The live entry a save of ``key`` would replace, read before the save.

        Returns ``(scope, key_normalized, record_or_None)``, or ``None`` when
        the lookup cannot be made; the result then says nothing about
        whether an entry existed. The scope is predicted the way ``upsert``
        picks it, downgrade included; ``_prior_entry_note`` drops the answer
        when the saved record landed elsewhere (a host ``upsert`` override).
        """
        try:
            normalized = self.guard.normalize_key(key)
            predicted = self.guard.classify_scope(normalized, tags, scope)
            if predicted == "user" and self.user_store is None:
                predicted = "project"
            store = self._store_for_scope(predicted)
            record = store.get_memory_by_scope_key(predicted, normalized)
        except Exception:
            logger.debug("save_memory prior-entry lookup failed", exc_info=True)
            return None
        if record is not None and not isinstance(record, MemoryRecord):
            return None
        return predicted, normalized, record

    @staticmethod
    def _prior_entry_note(
        prior: Optional[Tuple[str, str, Optional[MemoryRecord]]],
        saved: MemoryRecord,
    ) -> str:
        """Say whether ``saved`` is a new entry or replaced ``prior`` (#738)."""
        if prior is None:
            return ""
        scope, normalized, record = prior
        if saved.scope != scope or saved.key_normalized != normalized:
            return ""
        if record is None:
            return (
                " This created a new entry: no entry with this key existed in "
                "this scope before. From now on your saved memories list it; "
                "that listing is this save, not an earlier one."
            )
        if record.content == saved.content:
            return (
                " An entry with this key already held this exact value, so "
                "the value did not change."
            )
        previous = record.content
        if len(previous) > _PREVIOUS_VALUE_MAX_CHARS:
            previous = previous[:_PREVIOUS_VALUE_MAX_CHARS] + "…"
        return (
            " This replaced an existing entry with this key. Its previous "
            f"value was: {json.dumps(previous, ensure_ascii=False)}"
        )

    @staticmethod
    def _store_location(store: Any) -> str:
        """Where ``store`` keeps its entries, in words for the model.

        A SQLite store names its file; ``:memory:`` (including a store that
        fell back to it because its file could not be opened) is said to be
        unpersisted. A store that exposes no path is named by its class. The
        manager reads the string the store holds and never builds a path.
        """
        path = getattr(store, "db_path", None)
        if not isinstance(path, str) or not path:
            return type(store).__name__
        if path == ":memory:":
            return "in memory only, not persisted; it is lost when the session ends"
        return path

    # =========================================================================
    # Read operations
    # =========================================================================

    def get_entry(self, entry_id: str) -> Optional[MemoryRecord]:
        """Return entry by id from either store."""
        rec = self.project_store.get_memory_by_id(entry_id)
        if rec:
            return rec
        if self.user_store:
            return self.user_store.get_memory_by_id(entry_id)
        return None

    def get_all_entries(
        self, scope: Optional[Literal["user", "project"]] = None
    ) -> List[MemoryRecord]:
        """Return all entries, optionally filtered by scope. Pinned first, then by created_at."""
        if scope == "user":
            if not self.user_store:
                return []
            return self._read_store(
                "user", self.user_store, lambda s: s.list_memories(scope="user"), [],
            )
        if scope == "project":
            return self._read_store(
                "project", self.project_store, lambda s: s.list_memories(scope="project"), [],
            )

        result = self._read_store("project", self.project_store, lambda s: s.list_memories(), [])
        if self.user_store:
            result += self._read_store("user", self.user_store, lambda s: s.list_memories(), [])
        result.sort(key=lambda e: e.created_at)
        return result

    def search(self, query: str, scope: Optional[str] = None) -> List[MemoryRecord]:
        """Case-insensitive search over title, content, and tags."""
        if scope == "user" and self.user_store:
            return self.user_store.search_memories(query, scope="user")
        if scope == "project":
            return self.project_store.search_memories(query, scope="project")

        results = self.project_store.search_memories(query)
        if self.user_store:
            results += self.user_store.search_memories(query)
        return results

    def filter_by_tag(self, tag: str, scope: Optional[str] = None) -> List[MemoryRecord]:
        """Return entries that have the given tag (case-insensitive)."""
        if scope == "user" and self.user_store:
            return self.user_store.filter_by_tag(tag, scope="user")
        if scope == "project":
            return self.project_store.filter_by_tag(tag, scope="project")

        results = self.project_store.filter_by_tag(tag)
        if self.user_store:
            results += self.user_store.filter_by_tag(tag)
        return results

    # =========================================================================
    # Delete operations
    # =========================================================================

    def delete(self, entry_id: str) -> bool:
        """Soft-delete an entry by id. Returns True if found and deleted."""
        if self.project_store.soft_delete_memory(entry_id):
            self._bump_write_version()
            return True
        if self.user_store and self.user_store.soft_delete_memory(entry_id):
            self._bump_write_version()
            return True
        return False

    def delete_by_title(self, title: str) -> int:
        """Delete all entries whose title matches (case-insensitive). Returns count."""
        count = 0
        for e in self.get_all_entries():
            if e.title.lower() == title.lower():
                if self.delete(e.id):
                    count += 1
        return count

    def clear(self, scope: Optional[str] = None) -> int:
        """Soft-delete all entries in given scope (None = both). Returns count deleted."""
        count = 0
        try:
            if scope is None or scope == "project":
                count += self.project_store.clear_memories(scope="project")
            if (scope is None or scope == "user") and self.user_store:
                count += self.user_store.clear_memories(scope="user")
        finally:
            # Bumped even when the user store raises after the project store
            # committed: ``MemoryRetriever`` rebuilds its index only on a
            # version change, so skipping the bump would keep recalling the
            # project rows that are already gone.
            if count:
                self._bump_write_version()
        return count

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

        This method does NOT crystallize. Crystallization runs beside it in
        ``ContextManager.commit_compaction()`` against the raw user messages
        that are about to be summarized away — the LLM-generated summary text
        contains assistant narration and is not safe to regex against. Both
        writes live in commit rather than before summarization, so a
        compaction that is cancelled or whose summarization fails leaves the
        store untouched.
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

    def clear_all_session_summaries(self) -> int:
        """Delete every session summary across **all** sessions. **Raises** on failure.

        Use this for ``/clear`` and ``/memory clear`` — a hard reset that must
        also strip the cross-session tail; otherwise summaries from prior
        sessions would silently resurface in the next prompt via
        ``get_cross_session_tail()``.

        An exception from the store is the caller's to report as a failure; a
        later empty read-back (:meth:`session_summaries_remain`) must not turn
        it into a success. Returns the store's count when it gives one, else
        0 (the JSONL store deletes its file without counting). The tail cache
        and the last saved record are reset either way.
        """
        try:
            count = self.summary_store.clear_session_summaries()
        finally:
            self._reset_summary_state()
        if isinstance(count, int) and not isinstance(count, bool):
            return count
        return 0

    def session_summaries_remain(self) -> bool:
        """Whether any session summary, from any session, is still stored.

        The check behind a hard reset's success message: a surviving record is
        not inert, it resurfaces in the next prompt through
        :meth:`get_cross_session_tail`. A store that cannot be read answers
        ``True`` — it cannot confirm the summaries are gone.
        """
        try:
            return bool(self.summary_store.list_session_summaries(session_id=None, limit=1))
        except Exception:
            return True

    # =========================================================================
    # Hard reset
    # =========================================================================

    def wipe_all(self) -> MemoryWipeResult:
        """Clear every memory and every session summary. **Never raises.**

        The hard reset behind ``/clear`` and ``/memory clear``, on the manager
        so an embedded host performs the same operation and reads the same
        documented result (#235). A storage failure comes back *in the
        result*, never as an exception and never as a zero: read
        :attr:`~agentao.memory.models.MemoryWipeResult.ok`, because neither
        count can carry that on its own —
        :meth:`clear_all_session_summaries` answers 0 both for "nothing to
        delete" and for "the delete failed", which is why the summaries are
        confirmed by reading the store back rather than by the count.

        Runs the second half even when the first fails: ``/clear`` calls this
        mid-reset, and a raise there would abandon the reset after the history
        is gone but before the permission mode is restored.

        **Clears** persistent memories in both scopes (via :meth:`clear`) and
        session summaries from every session (via
        :meth:`clear_all_session_summaries`).

        **The memories half is a soft delete and is therefore not erasure.**
        Every row keeps its ``content`` and stays in the database file with
        ``deleted_at`` set; no read path returns it again, but ``ok`` being
        true does not mean the text is gone. A host building a "forget me"
        guarantee on this needs its own hard delete or file-level disposal.
        The summaries half is a real ``DELETE``.

        **Does not clear the review queue** (``memory_review_queue``): the
        crystallizer's pending candidates carry excerpts of the messages they
        were extracted from and stay visible to ``/memory review`` after a
        wipe. :meth:`reject_review_item` is the only remedy, one item at a
        time.

        The answer is true as of the read. A background sub-agent's
        ``save_memory`` writes through this manager (#260), and a second
        process can write to the same project store, so a memory saved after
        the wipe is not a failure of it.
        """
        not_cleared: list[MemoryWipeTarget] = []

        memories = 0
        try:
            memories = self.clear()
        except Exception:
            # ``clear`` deliberately does not swallow — it is the one part of
            # this whose failure the caller could already see — so this is
            # where that exception becomes a reportable outcome. A user store
            # that raises after the project store committed still counts as
            # not cleared: part of the memories are still there.
            logger.warning("clearing memories failed", exc_info=True)
            not_cleared.append("memories")

        summaries = 0
        try:
            summaries = self.clear_all_session_summaries()
            remain = self.session_summaries_remain()
        except Exception:
            # A clear that raised failed, whatever a read-back says afterwards:
            # a JSONL whose unlink failed can hold only unreadable lines and
            # still read back empty.
            logger.warning("clearing session summaries failed", exc_info=True)
            remain = True
        if remain:
            not_cleared.append("session summaries")

        return MemoryWipeResult(
            memories_cleared=memories,
            summaries_cleared=summaries,
            not_cleared=tuple(not_cleared),
        )

    # =========================================================================
    # Private helpers
    # =========================================================================

    def get_stable_entries(self, recent_project_limit: int = 3) -> List[MemoryRecord]:
        """Return the subset of entries that belong in the stable prompt block.

        Selection policy (evaluated in priority order, deduped):

        1. User-scope entries — always included (cross-project preferences/profile).
        2. Project-scope *structural* types — always included:
           decision, constraint, workflow, profile, preference.
        3. Project-scope *incidental* types (project_fact, note) — only the
           ``recent_project_limit`` most-recently-updated entries; the rest
           surface via dynamic recall when relevant.

        Final order: created_at ascending.
        """
        _STRUCTURAL = frozenset({"decision", "constraint", "workflow", "profile", "preference"})

        seen: set[str] = set()
        stable: list[MemoryRecord] = []
        incidental: list[MemoryRecord] = []

        for r in self.get_all_entries():  # created_at asc
            if r.id in seen:
                continue
            if r.scope == "user" or r.type in _STRUCTURAL:
                seen.add(r.id)
                stable.append(r)
            else:
                incidental.append(r)

        # Take the most-recently-updated incidental project entries
        incidental.sort(key=lambda r: r.updated_at, reverse=True)
        for r in incidental[:recent_project_limit]:
            if r.id not in seen:
                seen.add(r.id)
                stable.append(r)

        stable.sort(key=lambda r: r.created_at)
        return stable

    # =========================================================================
    # Crystallization (review queue facade)
    # =========================================================================

    def crystallize_user_messages(self, messages: list) -> List[MemoryReviewItem]:
        """Run the rule-based crystallizer over **raw user messages** and
        submit any proposals to the review queue.

        Used by:

        - ``ContextManager.commit_compaction()`` — passes the about-to-be-
          summarized window so we crystallize before the messages are gone.
          It runs only once a summary exists, so a failed summarization no
          longer writes.
        - ``/memory crystallize`` (CLI) — passes ``self.agent.messages`` so
          the user can manually re-run extraction over the live conversation
          buffer.

        Crystallization never touches LLM-narrated summary text; only
        ``role == "user"`` messages are scanned.
        """
        from .crystallizer import MemoryCrystallizer
        crystallizer = MemoryCrystallizer()
        proposals = crystallizer.extract_from_user_messages(messages, self._session_id)
        if not proposals:
            return []
        return crystallizer.submit_to_review(proposals, self)

    def list_review_items(self, status: str = "pending") -> List[MemoryReviewItem]:
        return self.project_store.list_review_items(status=status)

    def approve_review_item(self, item_id: str) -> Optional[MemoryRecord]:
        """Promote a pending review item into live memories. Returns None if
        the item does not exist or is no longer pending."""
        from .crystallizer import MemoryCrystallizer
        item = self.project_store.get_review_item(item_id)
        if not item or item.status != "pending":
            return None
        crystallizer = MemoryCrystallizer()
        return crystallizer.promote(item, self)

    def reject_review_item(self, item_id: str) -> bool:
        """Mark a review item as rejected. Returns True if a row was updated."""
        item = self.project_store.get_review_item(item_id)
        if not item or item.status != "pending":
            return False
        return self.project_store.update_review_status(item_id, "rejected")

    def _store_for_scope(self, scope: str) -> "MemoryStore":
        if scope == "user" and self.user_store is not None:
            return self.user_store
        return self.project_store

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

    def _enforce_auto_limit(self, scope: str) -> None:
        store = self._store_for_scope(scope)
        records = store.list_memories(scope=scope)
        auto = [r for r in records if r.source == "auto"]
        if len(auto) > MAX_AUTO_ENTRIES_PER_SCOPE:
            auto.sort(key=lambda r: r.updated_at)
            to_remove = auto[: len(auto) - MAX_AUTO_ENTRIES_PER_SCOPE]
            for r in to_remove:
                store.soft_delete_memory(r.id)


def _is_sqlite_error(exc: BaseException, name: str) -> bool:
    """``sqlite3.<name>`` or a subclass, without importing ``sqlite3``."""
    return any(
        cls.__module__ == "sqlite3" and cls.__name__ == name
        for cls in type(exc).__mro__
    )


def _is_database_error(exc: BaseException) -> bool:
    """``sqlite3.DatabaseError`` or a subclass, without importing ``sqlite3``."""
    return _is_sqlite_error(exc, "DatabaseError")
