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
from typing import Any, Dict, Literal, Mapping, Optional, Tuple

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
    ".env",
)


def resolve_project_root(working_directory: Path, *, explicit: bool = False) -> Path:
    """The project root, resolved once per session and shared by every loader.

    - ``explicit``: the host named the root (``working_directory=``,
      ``--trust-project PATH``); it is used as is.
    - Otherwise walk up from ``working_directory`` to the nearest directory
      with a ``.agentao`` or a ``.git``: a ``.agentao`` below the repository's
      root, else the repository's root. One walk, one boundary: it stops
      below the user's home, so neither a directory above home nor the
      user's own ``~/.agentao`` is taken as a project's.
    - Nothing found: ``working_directory`` (so a project with only a root
      ``skills/`` or a ``.env`` is still found).
    """
    start = Path(os.path.realpath(working_directory))
    if explicit:
        return start
    home = _home()
    for directory in (start, *start.parents):
        if _same_dir(directory, home):
            break
        if (directory / ".agentao").is_dir() or os.path.lexists(directory / ".git"):
            return directory
    return start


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


def gated_resources(root: Path) -> Tuple[str, ...]:
    """The gated paths that exist under ``root`` (links count: they are not
    followed). In the user's home, ``.agentao`` is the user's own
    configuration, not a project's, and is not listed."""
    home = _home()
    in_home = _same_dir(Path(os.path.realpath(root)), home)
    return tuple(
        rel for rel in GATED
        if not (in_home and rel.startswith(".agentao/")) and os.path.lexists(root / rel)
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
