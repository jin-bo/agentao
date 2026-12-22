"""Import 0.5.x long-term memories from SQLite into the Markdown memory files.

Design: ``docs/design/file-based-memory.md`` §4.8. A local tool the user (or a
host) runs on purpose: ``agentao memory import`` and ``/memory import``. No
agent and no start-up path calls it. It reads and writes the local disk
directly, never through an agent's ``FileSystem``.

Only the ``memories`` table is imported. Session summaries and pending review
items stay in the database, which is opened read-only.
"""

from __future__ import annotations

import os
import sqlite3
import stat
import tempfile
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path, PurePath
from typing import List, Optional, Tuple, Union

from .files import MEMORY_FILE_MAX_BYTES, MemoryFiles
from .summaries import _make_private_dirs

#: Seconds to wait for a database another process has locked.
_BUSY_TIMEOUT_S = 5.0


@dataclass(frozen=True)
class ImportResult:
    """What :func:`import_legacy` did for one database, scope and target.

    ``status`` is ``"imported"``, ``"skipped"`` (the target exists),
    ``"empty"`` (nothing to import) or ``"failed"`` (``error`` says why, and
    the target was not created). ``rows`` counts the live memories found.
    ``pending_review`` counts review items, which are never imported.
    ``truncated``: the imported file is longer than the prompt shows, so its
    end, the newest memories, does not reach the model yet.
    ``leftover``: a temporary copy of the memories that could not be deleted,
    whatever the status; the user must delete it.
    """

    source: Path
    scope: str
    target: Optional[Path]
    status: str
    rows: int = 0
    pending_review: int = 0
    error: str = ""
    truncated: bool = False
    leftover: Optional[Path] = None


def import_legacy(
    db_path: Union[str, Path], scope: str, target: Union[str, Path],
) -> ImportResult:
    """Write the live ``scope`` rows of ``db_path`` to a new file ``target``.

    ``scope`` is ``"user"`` or ``"project"``. An existing target is never
    changed. A failure is returned, not raised.
    """
    if scope not in ("user", "project"):
        raise ValueError(f"scope must be 'user' or 'project', got {scope!r}")
    source, target = Path(db_path), Path(target)
    try:
        rows, pending = _read_rows(source, scope)
        if not rows:
            return ImportResult(source, scope, target, "empty", 0, pending)
        text = "".join(_bullet(content, key) for content, key in rows)
        data = text.encode("utf-8", errors="replace")
        status, error, leftover = _create(target, data)
    except (OSError, sqlite3.Error) as exc:
        return ImportResult(
            source, scope, target, "failed", error=f"{type(exc).__name__}: {exc}",
        )
    return ImportResult(
        source, scope, target, status, len(rows), pending, error,
        truncated=status == "imported" and len(data) > MEMORY_FILE_MAX_BYTES,
        leftover=leftover,
    )


def import_legacy_stores(
    files: MemoryFiles, working_directory: Path, *, project: bool,
) -> List[ImportResult]:
    """What both commands run: the user's store into ``user.md`` and, with
    ``project``, the working directory's store into the project file."""
    from ..paths import user_root

    results = [import_legacy(user_root() / "memory.db", "user", files.user_path)]
    if project:
        source = Path(working_directory) / ".agentao" / "memory.db"
        if files.project_path is None:
            results.append(ImportResult(
                source, "project", None, "failed",
                error="this directory has no project memory file",
            ))
        else:
            results.append(import_legacy(source, "project", files.project_path))
    return results


def _read_only_uri(path: PurePath) -> str:
    uri = path.as_uri()
    if not uri.startswith("file:///"):
        # A Windows share gives ``file://server/share/...``. SQLite refuses a
        # server name there; with an empty one it opens ``//server/share/...``.
        uri = "file:////" + uri[len("file://"):]
    return uri + "?mode=ro"


def _read_rows(source: Path, scope: str) -> Tuple[List[Tuple[str, str]], int]:
    """``([(content, key), ...] oldest first, pending review items)``.

    ``mode=ro`` creates no database and changes none. For a WAL database,
    which 0.5.x wrote, SQLite may leave empty ``-wal`` / ``-shm`` files.
    """
    try:
        mode = os.stat(source).st_mode
    except (FileNotFoundError, NotADirectoryError):
        return [], 0
    if not stat.S_ISREG(mode):
        raise OSError(f"not a regular file: {source}")
    uri = _read_only_uri(source.absolute())
    with closing(sqlite3.connect(uri, uri=True, timeout=_BUSY_TIMEOUT_S)) as conn:
        # One damaged character must not lose every memory.
        conn.text_factory = lambda raw: raw.decode("utf-8", errors="replace")
        # ``sqlite_master``: the ``sqlite_schema`` name needs SQLite 3.33.
        tables = {
            name for (name,) in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        rows: List[Tuple[str, str]] = []
        if "memories" in tables:
            rows = conn.execute(
                "SELECT CAST(content AS TEXT), CAST(key_normalized AS TEXT) "
                "FROM memories WHERE scope = ? AND deleted_at IS NULL "
                "ORDER BY created_at, rowid",
                (scope,),
            ).fetchall()
        pending = 0
        if "memory_review_queue" in tables:
            (pending,) = conn.execute(
                "SELECT COUNT(*) FROM memory_review_queue "
                "WHERE scope = ? AND status = 'pending'",
                (scope,),
            ).fetchone()
    return rows, pending


def _bullet(content: Optional[str], key: Optional[str]) -> str:
    """One memory as one bullet; further lines are indented under it."""
    from ..security.secret_scan import redact
    from ..security.unicode_tags import strip_unicode_tags

    # Tags stripped first: one inside a secret would hide it from ``redact``.
    text = redact(strip_unicode_tags(content or "")).strip()
    name = redact(strip_unicode_tags(key or "")).strip()
    lines = (f"{text} ({name})" if name else text).splitlines() or [""]
    return "- " + "\n".join(
        [lines[0], *(f"  {line}" if line.strip() else "" for line in lines[1:])]
    ) + "\n"


def _create(target: Path, data: bytes) -> Tuple[str, str, Optional[Path]]:
    """Write ``data`` to a new file. Returns ``(status, error, leftover)``.

    Written beside the target, then published under its name in one step that
    refuses an existing one. So the target is never partial, and a failure has
    nothing to remove there: a session may have written the file meanwhile.

    ``status`` says what happened to the target alone. A temporary file that
    cannot be removed afterwards is ``leftover``, not a failed import.
    """
    if os.path.lexists(target):
        return "skipped", "", None
    _make_private_dirs(target.parent)
    fd, name = tempfile.mkstemp(prefix=".import-", dir=target.parent)  # mode 0600
    tmp = Path(name)
    status, error, leftover = "imported", "", None
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        # ``rename`` replaces an existing file on POSIX and refuses on Windows.
        publish = os.rename if os.name == "nt" else os.link
        publish(tmp, target)
    except FileExistsError:
        status = "skipped"
    except OSError as exc:
        status, error = "failed", f"{type(exc).__name__}: {exc}"
    finally:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass  # renamed
        except OSError:
            leftover = tmp
    return status, error, leftover


__all__ = ["ImportResult", "import_legacy", "import_legacy_stores"]
