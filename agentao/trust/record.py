"""The trust record: ``~/.agentao/trusted_projects.json``, owned by the user.

One record per project, keyed by :func:`project_key`. A project record holds
one approval per ``(kind, entry name)`` with the entry's fingerprint, and an
optional refusal ("never ask for this project"). Nothing under the project
can write here (design §4).

Reads fail closed: a missing file is "no approvals"; an unreadable or
malformed one is reported by :meth:`TrustRecord.read_project` as a problem,
so a host shows how to fix it instead of offering an approval it could not
save. Reads never wait on a pipe (``config_file``). Writes are strict, with the discipline of
``skills/registry.py``: take a ``filelock``, re-read the file, apply only
this call's change, swap the file in with ``os.replace``; refuse to
overwrite a file that cannot be read, since that would drop approvals the
user made.
"""

from __future__ import annotations

import json
import os
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, Mapping, Optional, Tuple


RECORD_FILE = "trusted_projects.json"
KINDS = ("mcp", "acp", "plugin", "env")
_VERSION = 1
_LOCK_TIMEOUT_S = 10.0


class TrustRecordError(Exception):
    """The record cannot be written; nothing was changed."""


@dataclass(frozen=True)
class Approval:
    kind: str
    name: str
    fingerprint: str
    approved_at: str = ""


@dataclass(frozen=True)
class ProjectRecord:
    key: str
    path: str
    refused: bool = False
    approvals: Mapping[Tuple[str, str], Approval] = field(default_factory=dict)


def _case_insensitive(path: Path) -> bool:
    """Whether the filesystem holding ``path`` ignores case (macOS, Windows)."""
    for candidate in (path, *path.parents):
        name = candidate.name
        if name and name.swapcase() != name:
            other = candidate.with_name(name.swapcase())
            try:
                return os.path.samefile(candidate, other)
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
    text = os.path.normcase(str(real))
    if _case_insensitive(real):
        text = text.casefold()
    return text


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _parse_project(key: str, raw: Any) -> Optional[ProjectRecord]:
    if not isinstance(raw, dict):
        return None
    approvals: Dict[Tuple[str, str], Approval] = {}
    entries = raw.get("entries")
    if isinstance(entries, dict):
        for kind, by_name in entries.items():
            if kind not in KINDS or not isinstance(by_name, dict):
                continue
            for name, item in by_name.items():
                if not isinstance(item, dict):
                    continue
                fp = item.get("fingerprint")
                if not isinstance(fp, str) or not fp:
                    continue
                at = item.get("approved_at")
                approvals[(kind, name)] = Approval(kind, name, fp, at if isinstance(at, str) else "")
    path = raw.get("path")
    return ProjectRecord(
        key=key,
        path=path if isinstance(path, str) else key,
        refused=raw.get("refused") is True,
        approvals=approvals,
    )


class TrustRecord:
    """Read and change the user's trust record."""

    def __init__(self, user_dir: Optional[Path] = None) -> None:
        if user_dir is None:
            from agentao.paths import user_root

            user_dir = user_root()
        self.user_dir = Path(user_dir)
        self.path = self.user_dir / RECORD_FILE
        self._lock_path = self.user_dir / (RECORD_FILE + ".lock")

    # -- reading ---------------------------------------------------------

    def _read_raw(self) -> Tuple[Dict[str, Any], Optional[str]]:
        """``(data, problem)``; a missing file is ``({}, None)``."""
        from agentao.config_file import read_config_text

        try:
            text = read_config_text(self.path)
        except (OSError, UnicodeDecodeError) as exc:
            return {}, f"{type(exc).__name__}"
        if text is None:
            return {"version": _VERSION, "projects": {}}, None
        try:
            data = json.loads(text)
        except ValueError as exc:
            return {}, f"{type(exc).__name__}"
        if not isinstance(data, dict) or not isinstance(data.get("projects"), dict):
            return {}, "not a trust record"
        if data.get("version") != _VERSION:
            return {}, f"unknown version {data.get('version')!r}"
        return data, None

    def read_project(self, key: str) -> Tuple[Optional[ProjectRecord], Optional[str]]:
        """``(record, problem)``: the project's record (``None`` when it has
        none), or ``(None, why the record file cannot be used)``."""
        data, problem = self._read_raw()
        if problem is not None:
            return None, f"the trust record {self.path} cannot be used ({problem}); fix or remove it"
        return _parse_project(key, data["projects"].get(key)), None

    def project(self, key: Optional[str]) -> Optional[ProjectRecord]:
        """The project's record, or ``None`` (also when the file cannot be used)."""
        if key is None:
            return None
        return self.read_project(key)[0]

    # -- writing ---------------------------------------------------------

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

    def _update(self, key: str, change) -> None:
        if not key:
            raise TrustRecordError("the project has no record key")
        with self._locked():
            data, problem = self._read_raw()
            if problem is not None:
                raise TrustRecordError(
                    f"refusing to overwrite {self.path} ({problem}); fix or remove it first"
                )
            projects = data.setdefault("projects", {})
            current = projects.get(key)
            result = change(dict(current) if isinstance(current, dict) else None)
            if result is None:
                projects.pop(key, None)
            else:
                projects[key] = result
            data["version"] = _VERSION
            self._write(data)

    def approve(self, key: str, path: str, approvals: Iterable[Tuple[str, str, str]]) -> None:
        """Record ``(kind, name, fingerprint)`` approvals for the project,
        replacing earlier approvals of the same entries and clearing a refusal.
        Other entries' approvals are kept."""
        items = list(approvals)
        for kind, name, fp in items:
            if kind not in KINDS or not name or not fp:
                raise TrustRecordError(f"invalid approval {kind!r}/{name!r}")
        at = _now()

        def change(project: Optional[Dict[str, Any]]) -> Dict[str, Any]:
            project = project or {}
            entries = project.get("entries")
            entries = dict(entries) if isinstance(entries, dict) else {}
            for kind, name, fp in items:
                by_name = entries.get(kind)
                by_name = dict(by_name) if isinstance(by_name, dict) else {}
                by_name[name] = {"fingerprint": fp, "approved_at": at}
                entries[kind] = by_name
            project.update(path=path, refused=False, entries=entries)
            return project

        self._update(key, change)

    def forget(self, key: str, kind: str, name: str) -> None:
        """Drop one entry's approval (``/mcp remove``)."""

        def change(project: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
            if project is None:
                return None
            entries = project.get("entries")
            if isinstance(entries, dict) and isinstance(entries.get(kind), dict):
                entries = dict(entries)
                by_name = dict(entries[kind])
                by_name.pop(name, None)
                entries[kind] = by_name
                project["entries"] = entries
            return project

        self._update(key, change)

    def refuse(self, key: str, path: str) -> None:
        """"Never ask for this project": drop its approvals and remember the refusal."""
        self._update(key, lambda _project: {"path": path, "refused": True, "entries": {}})

    def revoke(self, key: str) -> None:
        """Forget the project entirely: no approvals, no refusal; it asks again."""
        self._update(key, lambda _project: None)
