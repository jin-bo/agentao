"""Project settings, kept on the user's side: ``~/.agentao/project_settings.json``.

Design: ``docs/design/project-trust-gate.md`` §5.3 (T4b). The permission mode
and every other setting a project ``.agentao/settings.json`` used to hold
(``mode``, ``agents.enable_builtin`` and ``enable_builtin_agents``,
``replay.*``, ``goal.*``, ``background_agents.auto_wake``) belong to the user.
No field of the project's own file is read, trusted project or not: a
checked-in ``{"mode": "full-access"}`` must not start the CLI in full access.

One entry per working directory, keyed by :func:`agentao.trust.project_key`
(the real path, case-folded where the filesystem ignores case)::

    {"version": 1, "projects": {"<key>": {"path": "<absolute path>", "settings": {...},
                                         "migrated": true}}}

``settings`` holds the same fields, in the same shapes, that the project file
held. ``/mode``, ``/replay on|off`` and :func:`save_replay_enabled
<agentao.replay.save_replay_enabled>` write here.

Reads are lenient, as they were for the project file: a missing file is no
settings, and an unreadable or malformed one is reported as a problem and
read as no settings. Writes follow ``trust/record.py``: take a ``filelock``,
re-read, change only this project, swap a ``0600`` temp file in with
``os.replace`` (never an in-place write); a file that cannot be read is never
overwritten.

**Migration** (:func:`migrate_legacy_settings`, the interactive CLI only):
the first start in a directory that has no entry here and a project
``settings.json`` with fields copies only a ``"mode": "read-only"`` (an
existing restriction is never loosened by the upgrade), never
``full-access`` or any other field, and returns a note naming each field it
ignored and how to save it here. It sets the entry's ``"migrated": true``, so
the note is shown once. The marker is separate from the entry existing: a
host may create the entry first (``save_replay_enabled``), and that must not
drop a project's ``read-only`` on the way. Only a valid mode saved in the
entry wins over the kept ``read-only``.
"""

from __future__ import annotations

import json
import os
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple, Union

USER_FILE = "project_settings.json"
LEGACY_FILE = "settings.json"
_VERSION = 1
_LOCK_TIMEOUT_S = 10.0
#: How many unknown field names a migration note lists before "and N more":
#: the legacy file is the repository's, and may hold any number of keys.
_MAX_LISTED = 10

PathLike = Union[str, Path]


class ProjectSettingsError(Exception):
    """The user's project settings could not be written; nothing changed."""


def user_settings_path() -> Path:
    """``~/.agentao/project_settings.json``. Tests redirect it (``conftest.py``)."""
    from .paths import user_root

    return user_root() / USER_FILE


def legacy_settings_path(working_directory: PathLike) -> Path:
    """The project file the settings used to live in; never read for settings."""
    return Path(working_directory) / ".agentao" / LEGACY_FILE


def settings_key(working_directory: PathLike) -> Optional[str]:
    """The entry key of a working directory, or ``None`` when it cannot be resolved."""
    from .trust.record import project_key

    return project_key(Path(working_directory))


def read_json_object(path: Path) -> Tuple[Dict[str, Any], Optional[str]]:
    """``(data, problem)``: the parsed object, or ``({}, why it is unusable)``.

    A missing file is ``({}, None)``. Not ``path.read_text``: a FIFO there
    would block forever (:mod:`agentao.config_file`).
    """
    from . import json_parse
    from .config_file import read_config_text

    try:
        text = read_config_text(path)
        if text is None:
            return {}, None
        data = json_parse.loads(text)
    except UnicodeDecodeError as exc:
        return {}, (
            f"not valid UTF-8 ({exc.reason} at byte {exc.start}). Re-save it "
            "as UTF-8 — PowerShell 5.1 writes UTF-16LE from `>` and `Out-File`."
        )
    except (OSError, json.JSONDecodeError) as exc:
        return {}, f"{type(exc).__name__}: {exc}"
    if not isinstance(data, dict):
        return {}, f"top-level value must be a JSON object, got {type(data).__name__}"
    return data, None


def _read_store(path: Path) -> Tuple[Dict[str, Any], Optional[str]]:
    """``(data, problem)`` for the whole user file; missing is an empty store."""
    data, problem = read_json_object(path)
    if problem is not None:
        return {}, problem
    if not data:
        return {"version": _VERSION, "projects": {}}, None
    if data.get("version") != _VERSION:
        return {}, f"unknown version {data.get('version')!r}"
    projects = data.get("projects")
    if not isinstance(projects, dict):
        return {}, '"projects" must be an object'
    for entry in projects.values():
        if not isinstance(entry, dict) or not isinstance(entry.get("settings"), dict):
            return {}, 'a project entry is not {"path": ..., "settings": {...}}'
    return data, None


def load_project_settings(
    working_directory: PathLike,
) -> Tuple[Dict[str, Any], Optional[str]]:
    """``(settings, problem)``: this directory's saved settings.

    ``settings`` is ``{}`` when nothing is saved, and when the file cannot be
    used, in which case ``problem`` names the file and why.
    """
    path = user_settings_path()
    data, problem = _read_store(path)
    if problem is not None:
        return {}, f"{path} could not be read: {problem}"
    key = settings_key(working_directory)
    entry = data["projects"].get(key) if key is not None else None
    return (dict(entry["settings"]) if entry is not None else {}), None


@contextmanager
def _locked(path: Path) -> Iterator[None]:
    from filelock import FileLock, Timeout

    lock_path = path.with_name(path.name + ".lock")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        lock = FileLock(str(lock_path), timeout=_LOCK_TIMEOUT_S)
        lock.acquire()
    except Timeout as exc:
        raise ProjectSettingsError(
            f"timed out waiting for {lock_path}; another agentao process is "
            "saving settings, try again"
        ) from exc
    except OSError as exc:
        raise ProjectSettingsError(
            f"cannot lock {lock_path}: {type(exc).__name__}: {exc}"
        ) from exc
    try:
        yield
    finally:
        lock.release()


def _update(
    working_directory: PathLike,
    change: Callable[[Dict[str, Any], str], None],
) -> None:
    """Re-read under the lock, let ``change(projects, key)`` edit, write back."""
    key = settings_key(working_directory)
    if key is None:
        raise ProjectSettingsError(f"the directory {working_directory} cannot be resolved")
    path = user_settings_path()
    with _locked(path):
        data, problem = _read_store(path)
        if problem is not None:
            raise ProjectSettingsError(
                f"{path} was not changed because it could not be read: {problem}. "
                "Fix the file or move it aside, then try again."
            )
        change(data["projects"], key)
        data["version"] = _VERSION
        try:
            text = json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True,
                              allow_nan=False)
        except ValueError as exc:
            raise ProjectSettingsError(
                f"{path} was not changed: it holds a number JSON cannot "
                f"represent ({exc}). Replace it with a finite value."
            ) from exc
        try:
            payload = (text + "\n").encode("utf-8")
        except UnicodeEncodeError:
            # A lone surrogate (a non-UTF-8 directory name on POSIX, or a
            # ``"\ud800"`` in the file) cannot be written raw: escape it.
            payload = (json.dumps(data, indent=2, sort_keys=True, allow_nan=False)
                       + "\n").encode("utf-8")
        _write_strict(path, payload)


def _write_strict(path: Path, payload: bytes) -> None:
    """Swap ``payload`` in atomically, or change nothing.

    Not ``write_bytes_atomic``: that writes in place when no temp file can be
    created, and a failure there truncates the file, which holds every
    project's settings. As in ``trust/record.py``: a temp file in the same
    directory, flushed, ``0600``, then ``os.replace``; no temp file, no write.
    """
    import tempfile

    from .capabilities.filesystem import _replace_with_retry

    try:
        fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    except OSError as exc:
        raise ProjectSettingsError(
            f"{path} was not changed: cannot create a temporary file beside it "
            f"({type(exc).__name__}: {exc})"
        ) from exc
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(payload)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        _replace_with_retry(Path(tmp), path)
    except BaseException as exc:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        if not isinstance(exc, OSError):
            raise
        raise ProjectSettingsError(
            f"cannot write {path}: {type(exc).__name__}: {exc}"
        ) from exc


def update_project_settings(
    working_directory: PathLike,
    change: Callable[[Dict[str, Any]], None],
) -> Dict[str, Any]:
    """Apply ``change`` to this directory's settings and save them.

    Returns the settings as saved. Raises :class:`ProjectSettingsError`,
    leaving the file unchanged, when it cannot be read, locked or written.
    """
    saved: Dict[str, Any] = {}

    def apply(projects: Dict[str, Any], key: str) -> None:
        entry = dict(projects.get(key) or {"settings": {}})
        settings = dict(entry["settings"])
        change(settings)
        # Other fields of the entry (the migration marker) are kept.
        entry.update(path=os.path.abspath(working_directory), settings=settings)
        projects[key] = entry
        saved.update(settings)

    _update(working_directory, apply)
    return saved


# ── Migration ────────────────────────────────────────────────────────────

#: Fields the project file held that have no command to save them: the note
#: says to add them to the user file instead.
_EDIT_ONLY_FIELDS = ("agents", "enable_builtin_agents", "goal", "background_agents")


@dataclass
class Migration:
    """What :func:`migrate_legacy_settings` did.

    ``notes`` are plain text, one line each, for the user. ``unsaved`` holds
    the settings migrated but not written (``error`` says why): the caller
    applies them for the session, so a ``read-only`` is not loosened because
    the user file could not be written.
    """

    notes: List[str] = field(default_factory=list)
    unsaved: Dict[str, Any] = field(default_factory=dict)
    error: Optional[str] = None


def _migrated(entry: Optional[Dict[str, Any]]) -> bool:
    return entry is not None and entry.get("migrated") is True


def _field_name(name: str) -> str:
    # ``json.dumps`` escapes control and non-ASCII characters: the name is
    # the repository's, printed on the user's terminal.
    return json.dumps(name)


def saved_mode(settings: Dict[str, Any]) -> Optional[str]:
    """``settings["mode"]`` when it is a mode the CLI starts in, else ``None``.

    The CLI's own reading (``permissions._saved_permission_mode``): a
    missing, ``null``, ``"plan"`` or unknown value is no saved mode.
    """
    from .permissions import _saved_permission_mode

    if "mode" not in settings:
        return None
    mode, fallback = _saved_permission_mode(settings)
    return None if fallback is not None else mode.value


def migrate_legacy_settings(working_directory: PathLike) -> Migration:
    """Move what may move from the project ``settings.json``, once per directory.

    Copies only ``"mode": "read-only"``, and only when the entry has no valid
    saved mode of its own (a ``null``, ``"plan"`` or unknown value does not
    count, or the restriction would be lost). Every other field
    (``full-access`` included) is ignored and named in a note. Does nothing
    when the directory's entry is marked migrated, or the project file is
    missing, empty or unusable (it was never applied then either). The notes
    describe what was finally saved, or kept for the session only. The
    project file is left as it is.
    """
    key = settings_key(working_directory)
    if key is None:
        return Migration()
    store, store_problem = _read_store(user_settings_path())
    if store_problem is None and _migrated(store["projects"].get(key)):
        return Migration()
    legacy_path = legacy_settings_path(working_directory)
    legacy, problem = read_json_object(legacy_path)
    if problem is not None or not legacy:
        return Migration()

    from .permissions import PermissionMode

    read_only = PermissionMode.READ_ONLY.value
    user_path = user_settings_path()
    field_notes: List[str] = []
    unknown: List[str] = []
    for name in legacy:
        if name == "mode":
            continue
        if name == "replay":
            field_notes.append(
                "  replay: ignored. Run /replay on to record this project's "
                f'sessions, or add a "replay" block to its entry in {user_path}.'
            )
        elif name in _EDIT_ONLY_FIELDS:
            field_notes.append(
                f"  {name}: ignored. Add it to this project's entry in {user_path} "
                "to keep it."
            )
        else:
            unknown.append(name)
    if unknown:
        listed = ", ".join(_field_name(n) for n in unknown[:_MAX_LISTED])
        more = len(unknown) - _MAX_LISTED
        if more > 0:
            listed += f" and {more} more"
        field_notes.append(f"  {listed}: not a setting; ignored.")

    entry = store["projects"].get(key) if store_problem is None else None
    state: Dict[str, Any] = {
        "user_mode": saved_mode(entry["settings"]) if entry is not None else None,
        "raced": False,
    }

    def add_entry(projects: Dict[str, Any], entry_key: str) -> None:
        # Another process may have migrated, or saved, since the read above.
        current = projects.get(entry_key)
        if _migrated(current):
            state["raced"] = True
            return
        settings = dict(current["settings"]) if current is not None else {}
        state["user_mode"] = saved_mode(settings)
        if legacy.get("mode") == read_only and state["user_mode"] is None:
            settings["mode"] = read_only
        projects[entry_key] = {
            "path": os.path.abspath(working_directory),
            "settings": settings,
            "migrated": True,
        }

    error: Optional[str] = None
    if store_problem is not None:
        error = f"{user_path} could not be read: {store_problem}"
    else:
        try:
            _update(working_directory, add_entry)
        except ProjectSettingsError as exc:
            error = str(exc)
    if state["raced"]:
        return Migration()

    user_mode = state["user_mode"]
    kept = legacy.get("mode") == read_only and user_mode is None
    notes = [
        f"{legacy_path} is no longer read: settings are yours, saved per "
        f"project in {user_path}."
    ]
    notes.extend(_mode_notes(legacy, user_mode, kept, saved=error is None))
    notes.extend(field_notes)
    unsaved = {"mode": read_only} if kept and error is not None else {}
    return Migration(notes, unsaved, error)


def _mode_notes(
    legacy: Dict[str, Any], user_mode: Optional[str], kept: bool, *, saved: bool,
) -> List[str]:
    """What happened to the project file's ``mode``, as it finally stands.

    An unknown value is never shown: it is the repository's text.
    """
    from .permissions import PermissionMode

    if "mode" not in legacy:
        return []
    value = legacy["mode"]
    if kept:
        return ['  mode "read-only": kept, and saved on your side.' if saved
                else '  mode "read-only": kept for this session only; it could not be saved.']
    if value in (PermissionMode.READ_ONLY.value, PermissionMode.FULL_ACCESS.value) and user_mode:
        return [f'  mode "{value}": not copied; your saved mode "{user_mode}" applies.']
    if value == PermissionMode.FULL_ACCESS.value:
        return ['  mode "full-access": not copied; this session starts in '
                "workspace-write. Run /mode full-access to save it for this project."]
    if value == PermissionMode.WORKSPACE_WRITE.value:
        return []
    return ["  mode: ignored (not a valid mode)."]
