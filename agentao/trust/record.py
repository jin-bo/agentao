"""The trust record: ``~/.agentao/trusted_projects.json``, owned by the user.

One decision per project, keyed by :func:`project_key`:

    {"version": 1, "projects": {"<key>": {"trusted": true, "path": "<absolute path as given>"}}}

No entry means undecided (ask when possible); ``trusted: false`` means the
user refused (do not load, do not ask again). Trust is per directory and
covers the project's future updates; it is never inherited from a parent
directory. Nothing under the project can write here (design §4).

Reads fail closed: a missing file is "undecided"; an unreadable or
malformed one is reported by :meth:`TrustRecord.read` as a problem, so a
host shows how to fix it instead of offering a decision it could not save.
Writes follow ``skills/registry.py``: take a ``filelock``, re-read, change
only this project, swap the file in with ``os.replace``; a file that cannot
be read is never overwritten.
"""

from __future__ import annotations

import json
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, Optional, Tuple

RECORD_FILE = "trusted_projects.json"
_VERSION = 1
_LOCK_TIMEOUT_S = 10.0


class TrustRecordError(Exception):
    """The record cannot be written; nothing was changed."""


def _case_insensitive(path: Path) -> bool:
    """Whether the filesystem holding ``path`` ignores case (macOS, Windows)."""
    for candidate in (path, *path.parents):
        name = candidate.name
        if name and name.swapcase() != name:
            try:
                return os.path.samefile(candidate, candidate.with_name(name.swapcase()))
            except OSError:
                return False
    return False


def project_key(root: Path) -> Optional[str]:
    """The record key of a project root: its real path, case-folded where the
    filesystem ignores case. ``None`` (never trusted) when it cannot be resolved."""
    try:
        real = Path(os.path.realpath(root, strict=True))
    except (OSError, ValueError):
        return None
    if not real.is_dir():
        return None
    return _normalize(real)


def _normalize(real: Path) -> str:
    """The one spelling rule for keys: ``normcase``, then case-folded where the
    filesystem ignores case. ``normcase`` alone folds nothing on macOS, so the
    filesystem is asked, at the nearest part of ``real`` that still exists
    (a deleted project is matched like a live one)."""
    probe = real
    while not probe.exists() and probe != probe.parent:
        probe = probe.parent
    text = os.path.normcase(str(real))
    return text.casefold() if _case_insensitive(probe) else text


def _stale_key(path: str) -> Optional[str]:
    """The key of a path that may no longer exist, for :meth:`TrustRecord.revoke`."""
    try:
        return _normalize(Path(os.path.realpath(path)))
    except (OSError, ValueError):
        return None


class TrustRecord:
    """Read and change the user's trust record."""

    def __init__(self, user_dir: Optional[Path] = None) -> None:
        if user_dir is None:
            from agentao.paths import user_root

            user_dir = user_root()
        self.user_dir = Path(user_dir)
        self.path = self.user_dir / RECORD_FILE
        self._lock_path = self.user_dir / (RECORD_FILE + ".lock")

    def _read_raw(self) -> Tuple[Dict[str, Any], Optional[str]]:
        """``(data, problem)``; a missing file is an empty record."""
        from agentao.config_file import read_config_text

        try:
            text = read_config_text(self.path)  # never waits on a pipe
        except (OSError, UnicodeDecodeError) as exc:
            return {}, type(exc).__name__
        if text is None:
            return {"version": _VERSION, "projects": {}}, None
        try:
            data = json.loads(text)
        except ValueError as exc:
            return {}, type(exc).__name__
        if not isinstance(data, dict) or not isinstance(data.get("projects"), dict):
            return {}, "not a trust record"
        if data.get("version") != _VERSION:
            return {}, f"unknown version {data.get('version')!r}"
        for entry in data["projects"].values():
            if not isinstance(entry, dict) or not isinstance(entry.get("trusted"), bool):
                return {}, "a project entry is not {\"trusted\": true|false}"
        return data, None

    def read(self, key: str) -> Tuple[Optional[bool], Optional[str]]:
        """``(decision, problem)``: ``True`` / ``False`` / ``None`` (undecided),
        or ``(None, why the record cannot be used)``."""
        data, problem = self._read_raw()
        if problem is not None:
            return None, f"the trust record {self.path} cannot be used ({problem}); fix or remove it"
        entry = data["projects"].get(key)
        return (entry["trusted"] if entry is not None else None), None

    @contextmanager
    def _locked(self) -> Iterator[None]:
        from filelock import FileLock, Timeout

        try:
            self.user_dir.mkdir(parents=True, exist_ok=True)
            lock = FileLock(str(self._lock_path), timeout=_LOCK_TIMEOUT_S)
            lock.acquire()
        except Timeout as exc:
            raise TrustRecordError(
                f"timed out waiting for {self._lock_path}; another agentao process "
                "is updating the trust record, try again"
            ) from exc
        except OSError as exc:
            raise TrustRecordError(f"cannot lock {self._lock_path}: {type(exc).__name__}: {exc}") from exc
        try:
            yield
        finally:
            lock.release()

    def _write(self, data: Dict[str, Any]) -> None:
        from agentao.capabilities.filesystem import _replace_with_retry

        try:
            fd, tmp = tempfile.mkstemp(dir=str(self.user_dir), suffix=".tmp")
        except OSError as exc:
            raise TrustRecordError(f"cannot write {self.path}: {type(exc).__name__}: {exc}") from exc
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False, sort_keys=True)
                f.write("\n")
            os.chmod(tmp, 0o600)
            _replace_with_retry(Path(tmp), self.path)
        except BaseException as exc:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            if not isinstance(exc, (OSError, ValueError)):
                raise
            raise TrustRecordError(f"cannot write {self.path}: {type(exc).__name__}: {exc}") from exc

    def _update(self, key: Optional[str], change: Callable[[Dict[str, Any]], None]) -> None:
        if key is None:
            raise TrustRecordError("the project path cannot be resolved")
        with self._locked():
            data, problem = self._read_raw()
            if problem is not None:
                raise TrustRecordError(
                    f"refusing to overwrite {self.path} ({problem}); fix or remove it first"
                )
            change(data["projects"])
            data["version"] = _VERSION
            self._write(data)

    def allow(self, root: Path) -> None:
        """Trust the project, and its future updates."""
        key = project_key(root)
        self._update(key, lambda p: p.__setitem__(key, {"trusted": True, "path": os.path.abspath(root)}))

    def deny(self, root: Path) -> None:
        """Refuse the project: nothing loads and it is not asked again."""
        key = project_key(root)
        self._update(key, lambda p: p.__setitem__(key, {"trusted": False, "path": os.path.abspath(root)}))

    def revoke(self, root: Path) -> None:
        """Forget the decision: the next session finds the project undecided.

        Also for a project directory that no longer exists (deleted or
        moved): its entry is found by the path it was saved with."""
        key = project_key(root)
        if key is not None:
            self._update(key, lambda p: p.pop(key, None))
            return
        fallback = _stale_key(str(root))

        def change(projects: Dict[str, Any]) -> None:
            stale = [k for k, v in projects.items() if fallback in (k, _stale_key(v.get("path", "")))]
            for k in stale:
                projects.pop(k, None)

        self._update(fallback, change)
