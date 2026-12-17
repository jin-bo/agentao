"""The one project trust decision every entry point asks (design §4, §5).

Trust is per project directory (as in Pi Project Trust): once the user
trusts a project, its executable resources load, including what later
updates add. The decision is taken once per session, after
:func:`resolve_project_root`, and handed to every loader; a loader that
reloads (``acp.json``) asks again.

Gated resources (:data:`GATED`) are what a repository can use to run a
program or change requests without the user: project MCP servers, ACP
servers, plugins and skills, and the project ``.env``. Their presence is
what makes a project ask; a bare ``.agentao`` does not.
"""

from __future__ import annotations

import copy
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Literal, Mapping, Optional, Tuple, Union

from .record import TrustRecord, project_key

logger = logging.getLogger(__name__)

TrustMode = Literal["record", "trusted", "untrusted"]
Source = Literal["record", "override", "none"]

#: Paths under the project root whose presence asks for a decision.
GATED: Tuple[str, ...] = (
    ".agentao/mcp.json",
    ".agentao/acp.json",
    ".agentao/plugins",
    ".agentao/skills",
    "skills",
    # Gated with the skills (design §6.7): it could disable the user's own.
    # Listed so a project holding only this file is asked about, not ignored
    # while ``/trust`` says nothing needs trust.
    ".agentao/skills_config.json",
    # The project root's ``.env`` (design §6.3): loaded only for a trusted
    # project (``agentao._env.load_env_files``). In the home directory it is
    # the user's own ``~/.env`` and is not listed.
    ".env",
)


#: Entries of a ``.agentao`` that Agentao writes on its own while it runs
#: (memory, sessions, replays, spilled outputs, drafts, logs, locks). A
#: ``.agentao`` holding only these is a session's state, not a project's
#: configuration: the first start from a subdirectory creates
#: ``<subdir>/.agentao/memory.db``, and that must not make the subdirectory
#: the project root at the next start. Anything else counts, so an unknown
#: entry ends the walk (and asks for its own decision) rather than reaching
#: up to a trusted parent.
RUNTIME_STATE: frozenset = frozenset({
    "memory.db", "memory.db-wal", "memory.db-shm", "memory.db-journal",
    "sessions", "replays", "tool-outputs", "hook-outputs", "plugin-data",
    "background_tasks.json", "goal.json", "plan.md", "plan-history",
    "crystallize", "agentao.log",
    # ``/mode`` and ``/replay on|off`` wrote it before T4b; it is never read now.
    "settings.json",
})


def _is_runtime_state(name: str) -> bool:
    return name in RUNTIME_STATE or name.endswith((".lock", ".tmp"))


def _project_agentao(directory: Path) -> bool:
    """Whether ``directory/.agentao`` holds project configuration, not only
    the runtime state Agentao writes there itself (:data:`RUNTIME_STATE`).

    Only an absent ``.agentao`` (or a file by that name) lets the walk go on.
    One that exists but cannot be listed (no permission, an I/O error) is
    unknown content, so it counts: the walk stops here, untrusted, rather
    than reaching a trusted parent."""
    try:
        names = os.listdir(directory / ".agentao")
    except (FileNotFoundError, NotADirectoryError):
        return False
    except OSError:
        return True
    return any(not _is_runtime_state(name) for name in names)


def _is_project_dir(directory: Path) -> bool:
    return _project_agentao(directory) or os.path.lexists(directory / ".git")


def find_project_root(
    working_directory: Path, *, markers: Optional[Tuple[str, ...]] = None,
) -> Optional[Path]:
    """The nearest directory at or above ``working_directory`` that is a
    project, or ``None``. The one upward walk every caller shares.

    By default a project is a directory with a ``.git`` or a ``.agentao``
    holding project configuration (:func:`_project_agentao`). ``markers``
    names other files to look for instead (``agentao skill install`` uses
    ``pyproject.toml`` / ``package.json``). Whatever the markers, the walk
    stops below the user's home, so neither a directory above home nor the
    user's own ``~/.agentao`` is taken as a project's, and (on POSIX) below
    an ancestor another user owns, so a marker planted in a shared
    directory such as ``/tmp`` is never found. The working directory itself
    is always checked. Windows keeps the home boundary only (design §5.0).
    """
    start = Path(os.path.realpath(working_directory))
    home = _home()
    for directory in (start, *start.parents):
        if _same_dir(directory, home):
            break
        if directory != start and not _owned_by_user(directory):
            break
        if markers is None:
            if _is_project_dir(directory):
                return directory
        elif any(os.path.lexists(directory / marker) for marker in markers):
            return directory
    return None


def resolve_project_root(working_directory: Path, *, explicit: bool = False) -> Path:
    """The project root, resolved once per session and shared by every loader.

    - ``explicit``: the host named the root (``working_directory=``,
      ``--trust-project PATH``); it is used as is.
    - Otherwise :func:`find_project_root`: the nearest directory with a
      ``.agentao`` holding project configuration or a ``.git`` (a
      ``.agentao`` below the repository's root, else the repository's root),
      within the home and ownership boundaries. A ``.agentao`` with only
      runtime state (:data:`RUNTIME_STATE`) is not a root, so the state one
      session writes does not move the next session's root.
    - Nothing found: ``working_directory`` (so a project with only a root
      ``skills/`` or a ``.env`` is still found).
    """
    start = Path(os.path.realpath(working_directory))
    if explicit:
        return start
    return find_project_root(start) or start


def _owned_by_user(directory: Path) -> bool:
    """Whether the current user owns ``directory`` (POSIX). Always true where
    ownership is not a uid (Windows): ACLs are out of scope (design §5.0)."""
    getuid = getattr(os, "getuid", None)
    if getuid is None:
        return True
    try:
        return os.stat(directory).st_uid == getuid()
    except OSError:
        return False


def _home() -> Optional[Path]:
    from agentao.paths import user_home

    try:
        return Path(os.path.realpath(user_home()))
    except OSError:
        return None


def _same_dir(a: Path, b: Optional[Path]) -> bool:
    """Whether ``a`` and ``b`` are one directory, also when the path was
    typed in another case on a case-insensitive filesystem."""
    if b is None:
        return False
    if a == b:
        return True
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def is_user_home(path: Path) -> bool:
    """Whether ``path`` is the user's home directory: real paths compared,
    so a link resolves, and a path typed in another case on a
    case-insensitive filesystem still matches. There ``.agentao`` and
    ``.env`` are the user's own, never a project's."""
    try:
        return _same_dir(Path(os.path.realpath(path)), _home())
    except OSError:
        return False


def gated_resources(root: Path) -> Tuple[str, ...]:
    """The gated paths that exist under ``root`` (links count: they are not
    followed). In the user's home, ``.agentao`` is the user's own
    configuration, not a project's, and is not listed; nor is ``.env``,
    which there is the user's own ``~/.env``."""
    in_home = is_user_home(root)
    return tuple(
        rel for rel in GATED
        if not (in_home and (rel.startswith(".agentao/") or rel == ".env"))
        and os.path.lexists(root / rel)
    )


@dataclass(frozen=True)
class TrustDecision:
    project_root: Path
    #: Whether the project's gated resources may load in this session.
    trusted: bool
    #: ``record``: the user's saved decision (or its absence) decided;
    #: ``override``: the caller decided (``--trust-project``, a session-only
    #: grant, ``project_trust=``); ``none``: nothing to gate.
    source: Source
    #: The saved decision: ``True``, ``False`` or ``None`` (undecided).
    saved: Optional[bool]
    resources: Tuple[str, ...]
    #: Why the record could not be used (damaged, unresolvable path); shown
    #: instead of a prompt.
    problem: Optional[str] = None

    @property
    def needs_prompt(self) -> bool:
        """Whether an interactive host should ask: gated resources, no saved
        decision, and a record that can be written."""
        return (
            self.source == "record"
            and self.saved is None
            and self.problem is None
            and bool(self.resources)
        )


def decide(
    project_root: Path,
    *,
    mode: TrustMode = "record",
    record: Optional[TrustRecord] = None,
) -> TrustDecision:
    """Decide whether the project's gated resources may load.

    - ``"record"``: trusted only when the user's record says so. Undecided
      and refused projects load nothing; :attr:`TrustDecision.needs_prompt`
      tells an interactive host to ask.
    - ``"trusted"`` / ``"untrusted"``: the caller decides for this session;
      the record is neither read nor written.

    Never raises for a damaged record: nothing loads, and ``problem`` says why.
    """
    if mode not in ("record", "trusted", "untrusted"):
        raise ValueError(f"unknown trust mode {mode!r}")
    root = Path(project_root)
    resources = gated_resources(root)
    key = project_key(root)  # an unresolvable path is never trusted, by any mode
    unresolved = "the project path cannot be resolved" if key is None else None
    if mode != "record":
        return TrustDecision(root, mode == "trusted" and key is not None, "override", None, resources, unresolved)

    record = record if record is not None else TrustRecord()
    if key is None:
        saved, problem = None, unresolved
    else:
        saved, problem = record.read(key)
    if problem is not None and resources:
        logger.warning("Project trust cannot be checked for %s: %s", root, problem)
    source: Source = "record" if resources else "none"
    return TrustDecision(root, saved is True and problem is None, source, saved, resources, problem)


#: What ``project_trust=`` takes besides a :class:`TrustDecision` (design §5.5).
ProjectTrust = Union[TrustDecision, TrustMode]


def session_decision(
    value: Any, project_root: Path, *, default: TrustMode, caller: str,
) -> "TrustDecision":
    """The session's decision from a host's ``project_trust=`` value.

    A :class:`TrustDecision` is used as is; a mode string (``"record"``,
    ``"trusted"``, ``"untrusted"``) is decided for ``project_root``; ``None``
    takes ``default``. Anything else raises ``TypeError``, an unknown string
    ``ValueError``: a typo must never fail open or quietly closed.
    """
    if isinstance(value, TrustDecision):
        return value
    if value is None:
        value = default
    if not isinstance(value, str):
        raise TypeError(
            f"{caller}: project_trust= must be an agentao.trust.TrustDecision or one of "
            f"'record', 'trusted', 'untrusted'; got {type(value).__name__}"
        )
    if value not in ("record", "trusted", "untrusted"):
        raise ValueError(
            f"{caller}: project_trust={value!r} is not one of 'record', 'trusted', 'untrusted'"
        )
    return decide(project_root, mode=value)  # type: ignore[arg-type]


def redecide(decision: TrustDecision, *, record: Optional[TrustRecord] = None) -> TrustDecision:
    """The decision for a loader that reloads mid-session (design §4).

    A caller's own decision (``override``: a session-only grant or refusal)
    stands for the whole session. One taken from the record is taken again,
    so a revocation stops what is loaded next, and a resource added since
    the start is gated like one present then.
    """
    if decision.source == "override":
        return decision
    return decide(decision.project_root, record=record)


def gate_project_mcp(project_servers: Mapping[str, Any], decision: TrustDecision) -> Dict[str, Any]:
    """The raw project MCP servers that may load, each without ``trust``.

    Nothing for an untrusted project. A project's ``trust: true`` is never
    honoured, trusted or not (design §2.6): trusting a project and running its
    tools without confirmation are separate grants. User-scope servers do not
    pass through here and keep their ``trust``.
    """
    if not decision.trusted:
        return {}
    allowed: Dict[str, Any] = {}
    for name, cfg in project_servers.items():
        cfg = copy.deepcopy(cfg)
        if isinstance(cfg, dict):
            cfg.pop("trust", None)
        allowed[name] = cfg
    return allowed
