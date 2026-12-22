"""Session-summary stores: an in-memory one and a local project JSONL file.

The runtime keeps one compaction summary per successful compaction
(``ContextManager.commit_compaction``) so a later session of the same project
can read recent ones back as its cross-session tail. Design:
``docs/design/file-based-memory.md`` §4.7.

:class:`JsonlSummaryStore` is runtime-internal local I/O, like
:class:`~agentao.memory.storage.SQLiteMemoryStore`: it is not a model-facing
file and does not go through ``FileSystem``. Which store a session gets is the
embedding factory's choice (``embedding/factory.py``); this module only
implements them.

Both satisfy :class:`agentao.capabilities.memory.SessionSummaryStore`, as does
any ``MemoryStore`` whose ``session_id`` parameters default to ``None``.

Kept import-light (``tests/test_memory_decoupling.py``): standard library only
at import time.
"""

from __future__ import annotations

import errno
import hashlib
import json
import logging
import os
import re
import threading
from collections import deque
from pathlib import Path
from typing import Any, Deque, List, Optional

from .models import SessionSummaryRecord

logger = logging.getLogger(__name__)

# The suffix of a project's summary file under ``<memory root>/projects/``.
SESSIONS_SUFFIX = ".sessions.jsonl"

_O_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
_O_BINARY = getattr(os, "O_BINARY", 0)


def project_stem(project_root: Path) -> Optional[str]:
    """``<name>-<hash12>``: the project part of both project memory files.

    ``name`` is the root's base name reduced to ``[a-z0-9-]``; ``hash12`` is the
    first 12 hex digits of SHA-256 over the trust record's project key, so a
    session started in a subdirectory shares the root's files and two projects
    with one base name do not. ``None`` when the root has no project key.
    """
    from ..trust.record import project_key

    key = project_key(project_root)
    if key is None:
        return None
    name = re.sub(r"[^a-z0-9-]+", "-", Path(key).name.lower()).strip("-") or "project"
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()[:12]
    return f"{name}-{digest}"


def project_sessions_path(memory_root: Path, project_root: Path) -> Optional[Path]:
    """The project's summary file under ``memory_root``, or ``None`` with no key."""
    stem = project_stem(project_root)
    if stem is None:
        return None
    return Path(memory_root) / "projects" / f"{stem}{SESSIONS_SUFFIX}"


def _select(
    records: Any, session_id: Optional[str], limit: int,
) -> List[SessionSummaryRecord]:
    """The last ``limit`` of ``records`` (oldest first) matching ``session_id``, newest first."""
    if limit <= 0:
        return []
    kept: Deque[SessionSummaryRecord] = deque(maxlen=limit)
    for record in records:
        if session_id and record.session_id != session_id:
            continue
        kept.append(record)
    return list(reversed(kept))


def _make_private_dirs(directory: Path) -> None:
    """Create ``directory`` and any missing parent with mode ``0700``.

    ``Path.mkdir(parents=True, mode=...)`` gives the mode to the last
    directory only; the parents get the umask's default. Existing
    directories keep their mode.
    """
    missing = []
    probe = directory
    while not probe.exists() and probe != probe.parent:
        missing.append(probe)
        probe = probe.parent
    for d in reversed(missing):
        try:
            d.mkdir(mode=0o700)
        except FileExistsError:
            pass


class InMemorySummaryStore:
    """Summaries for the life of this object: kept across sessions of one agent, gone on close."""

    def __init__(self) -> None:
        self._records: List[SessionSummaryRecord] = []
        self._lock = threading.Lock()

    def save_session_summary(self, record: SessionSummaryRecord) -> None:
        with self._lock:
            self._records.append(record)

    def list_session_summaries(
        self, session_id: Optional[str] = None, limit: int = 20,
    ) -> List[SessionSummaryRecord]:
        with self._lock:
            records = list(self._records)
        return _select(records, session_id, limit)

    def clear_session_summaries(self) -> int:
        with self._lock:
            count = len(self._records)
            self._records.clear()
        return count


class JsonlSummaryStore:
    """One project's summaries, one JSON object per line, appended in order.

    - **Write.** Each save is one ``O_APPEND`` write of the record and a newline,
      UTF-8, ``ensure_ascii=False``. The first save creates the file, and any
      missing parent directory with mode ``0700``.
    - **Read.** Forward, in binary, line by line. A line that does not decode,
      parse or build a record is skipped with a warning that does not quote it.
      A missing file is empty. Any other error opening or reading the file is
      raised to the caller.
    - **Symlinks.** A summary file that is itself a symlink is neither read nor
      appended to (``O_NOFOLLOW``; an ``islink`` check where the platform has
      none), since its content reaches the prompt. Clearing unlinks the link,
      never its target.
    - **Clear** deletes the file; a missing file is success. It is not
      transactional with a concurrent append, which can leave its one record.

    No index, lock, rotation, cap or torn-line repair.
    """

    def __init__(self, path: Path) -> None:
        self.path = Path(path)

    def _refuse_link(self) -> None:
        # Only where ``O_NOFOLLOW`` is missing (Windows); elsewhere the open refuses.
        if not _O_NOFOLLOW and os.path.islink(self.path):
            raise OSError(errno.ELOOP, "session summary file is a symlink", str(self.path))

    def save_session_summary(self, record: SessionSummaryRecord) -> None:
        line = json.dumps(
            {
                "id": record.id,
                "session_id": record.session_id,
                "summary_text": record.summary_text,
                "tokens_before": record.tokens_before,
                "messages_summarized": record.messages_summarized,
                "created_at": record.created_at,
            },
            ensure_ascii=False,
        ) + "\n"
        data = line.encode("utf-8")
        _make_private_dirs(self.path.parent)
        self._refuse_link()
        fd = os.open(
            self.path,
            os.O_WRONLY | os.O_APPEND | os.O_CREAT | _O_NOFOLLOW | _O_BINARY,
            0o600,
        )
        try:
            view = memoryview(data)
            while view:
                written = os.write(fd, view)
                view = view[written:]
        finally:
            os.close(fd)

    def list_session_summaries(
        self, session_id: Optional[str] = None, limit: int = 20,
    ) -> List[SessionSummaryRecord]:
        self._refuse_link()
        try:
            fd = os.open(self.path, os.O_RDONLY | _O_NOFOLLOW | _O_BINARY)
        except FileNotFoundError:
            return []
        with os.fdopen(fd, "rb") as fh:
            return _select(self._records(fh), session_id, limit)

    def _records(self, fh: Any):
        skipped = 0
        for raw in fh:
            if not raw.strip():
                continue
            try:
                obj = json.loads(raw.decode("utf-8"))
                record = SessionSummaryRecord(**obj)
                if not isinstance(record.summary_text, str) or not isinstance(record.session_id, str):
                    raise TypeError("summary fields have the wrong type")
            except (ValueError, TypeError):
                skipped += 1
                continue
            yield record
        if skipped:
            logger.warning(
                "skipped %d unreadable line(s) in session summary file %s",
                skipped, self.path,
            )

    def clear_session_summaries(self) -> int:
        """Delete the file. Returns 0: the clear removes it without counting records."""
        try:
            os.unlink(self.path)
        except FileNotFoundError:
            pass
        return 0


__all__ = [
    "SESSIONS_SUFFIX",
    "InMemorySummaryStore",
    "JsonlSummaryStore",
    "project_sessions_path",
    "project_stem",
    "is_default_filesystem",
    "default_summary_store",
]


def is_default_filesystem(filesystem: Any) -> bool:
    """``None`` (tools build a ``LocalFileSystem`` lazily) or exactly a ``LocalFileSystem``.

    The one test for "may agentao use the local disk for memory by default".
    Exact on purpose: a subclass a host wrote to restrict paths, or to separate
    tenants, does not count (design ``file-based-memory.md`` §4.1).
    """
    from ..capabilities.filesystem import LocalFileSystem

    return filesystem is None or type(filesystem) is LocalFileSystem


def default_summary_store(
    memory_root: Optional[Path], project_root: Optional[Path], filesystem: Any,
) -> Any:
    """The session-summary store of a manager agentao builds itself (design
    ``file-based-memory.md`` §4.1 / §4.7). First match wins:

    - no memory root, or a project root without a project key: in memory;
    - the default filesystem (:func:`is_default_filesystem`): the project's
      local JSONL file;
    - any other ``FileSystem``: in memory.

    A host that passes ``memory_manager=`` never reaches this: its manager
    owns its summaries.

    Keyed by the project root, not ``working_directory``, on purpose: every
    working directory under one root shares the file and its clear. A host
    running tenants under one root isolates them by injecting a manager per
    tenant (design §7 decision 3; multi-tenant guide). Pinned by
    ``tests/test_session_summaries_jsonl.py``.
    """
    if memory_root is None or project_root is None:
        return InMemorySummaryStore()
    if not is_default_filesystem(filesystem):
        return InMemorySummaryStore()
    path = project_sessions_path(memory_root, project_root)
    if path is None:
        return InMemorySummaryStore()
    return JsonlSummaryStore(path)
