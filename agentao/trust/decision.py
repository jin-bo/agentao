"""The one trust decision every entry point asks (design §4, §5).

:func:`decide` lists a project's gated entries without running anything,
reads each one **once**, fingerprints what it read, compares the
fingerprints with the user's :class:`~agentao.trust.record.TrustRecord`,
and returns a :class:`TrustDecision`.

**What is approved is what loads.** A decision keeps the content it
fingerprinted. An entry point either loads that snapshot
(:meth:`TrustDecision.approved`), or, when it must read the source again,
checks what it read with :meth:`TrustDecision.verify`, which re-fingerprints
it. A name check alone (:meth:`TrustDecision.allows`) is for listing, never
for loading: the file may have changed since the decision.

Anything the decision does not list is not allowed, so a surface the
collector misses fails closed.

Gated kinds: ``mcp`` (one entry per server in ``.agentao/mcp.json``),
``acp`` (per server in ``.agentao/acp.json``), ``plugin`` (per plugin
directory under ``.agentao/plugins``, ``local/<name>`` or ``<mp>/<name>``,
as a whole) and ``env`` (the project ``.env``).
"""

from __future__ import annotations

import copy
import logging
import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Literal, Mapping, Optional, Tuple

from .fingerprint import (
    FingerprintError,
    TrustKeyError,
    fingerprint_bytes,
    fingerprint_config,
    fingerprint_tree,
    load_or_create_key,
    read_file_snapshot,
)
from .record import TrustRecord, TrustRecordError, project_key

logger = logging.getLogger(__name__)

TrustMode = Literal["record", "trusted", "untrusted"]
#: ``override``: the mode, not the record, decided (``"trusted"`` / ``"untrusted"``).
Status = Literal["approved", "new", "changed", "unreadable", "override"]


@dataclass(frozen=True)
class PluginSource:
    """Where a plugin entry was found: its directory and the directories
    it was reached through (``plugins``, the group), all checked for links."""

    directory: Path
    ancestors: Tuple[Path, ...]


@dataclass(frozen=True)
class ProjectEntry:
    """One gated entry of a project, as read for this decision."""

    kind: str
    name: str
    summary: str
    fingerprint: Optional[str] = None
    error: Optional[str] = None
    #: What was fingerprinted: the raw server object (``mcp``/``acp``), the
    #: file's bytes (``env``), or a :class:`PluginSource`.
    content: Any = field(default=None, repr=False, compare=False)


@dataclass(frozen=True)
class EntryVerdict:
    entry: ProjectEntry
    status: Status
    allowed: bool


@dataclass(frozen=True)
class TrustDecision:
    project_root: Path
    key: Optional[str]
    mode: TrustMode
    refused: bool
    verdicts: Tuple[EntryVerdict, ...]
    #: Approved entries no longer in the project: ``(kind, name)``.
    removed: Tuple[Tuple[str, str], ...] = ()
    #: Why nothing could be checked against the record (a damaged record or
    #: key, an unresolvable path); a host shows it instead of a prompt.
    problem: Optional[str] = None
    #: The key the fingerprints were made with: the user's in ``"record"``
    #: mode, a fresh one held only in memory otherwise.
    _secret: Optional[bytes] = field(default=None, repr=False, compare=False)

    def _verdict(self, kind: str, name: str) -> Optional[EntryVerdict]:
        for verdict in self.verdicts:
            if verdict.entry.kind == kind and verdict.entry.name == name:
                return verdict
        return None

    def allows(self, kind: str, name: str) -> bool:
        """Whether the entry was allowed *as read for this decision*. For
        listing only: load with :meth:`approved` or check with :meth:`verify`."""
        verdict = self._verdict(kind, name)
        return verdict is not None and verdict.allowed

    def approved(self, kind: str) -> Dict[str, Any]:
        """The allowed entries of ``kind`` as they were fingerprinted (copies):
        server objects, ``.env`` bytes, or :class:`PluginSource`."""
        return {
            v.entry.name: copy.deepcopy(v.entry.content)
            for v in self.verdicts
            if v.allowed and v.entry.kind == kind
        }

    def verify(self, kind: str, name: str, content: Any) -> bool:
        """Whether ``content``, read again by a loader, is the allowed entry.

        ``content`` is a raw server object, the ``.env`` bytes, or the
        plugin's directory (re-walked, through the same ancestors).
        """
        verdict = self._verdict(kind, name)
        if verdict is None or not verdict.allowed or self._secret is None:
            return False
        expected = verdict.entry.fingerprint
        try:
            if kind == "plugin":
                source = verdict.entry.content
                if not isinstance(source, PluginSource) or not isinstance(content, (str, Path)):
                    return False
                if os.path.normcase(os.path.abspath(content)) != os.path.normcase(
                    os.path.abspath(source.directory)
                ):
                    return False
                actual = fingerprint_tree(
                    self._secret, "plugin", source.directory, ancestors=source.ancestors,
                )
            elif kind == "env":
                if not isinstance(content, bytes):
                    return False
                actual = fingerprint_bytes(self._secret, "env", content)
            else:
                actual = fingerprint_config(self._secret, kind, content)
        except FingerprintError:
            return False
        return actual == expected

    @property
    def withheld(self) -> Tuple[EntryVerdict, ...]:
        return tuple(v for v in self.verdicts if not v.allowed)

    @property
    def needs_prompt(self) -> bool:
        """Whether an interactive host should ask: something new or changed is
        withheld by the record, the record can be used, and the user has not
        refused the project."""
        return (
            self.mode == "record"
            and not self.refused
            and self.problem is None
            and any(v.status in ("new", "changed") for v in self.withheld)
        )


# -- collecting ------------------------------------------------------------


@dataclass(frozen=True)
class _Found:
    kind: str
    name: str
    summary: str
    content: Any = None
    error: Optional[str] = None


def _read_servers(path: Path, field_name: str) -> Dict[str, Any]:
    """The raw server objects of a JSON config, read once.

    An unreadable file yields nothing: its loader loads nothing either.
    """
    from agentao import json_parse
    from agentao.config_file import read_config_text

    try:
        text = read_config_text(path)
        if text is None:
            return {}
        data = json_parse.loads(text)
    except (OSError, ValueError):
        return {}
    servers = data.get(field_name) if isinstance(data, dict) else None
    return servers if isinstance(servers, dict) else {}


def _server_summary(cfg: Any) -> str:
    if not isinstance(cfg, dict):
        return "(invalid entry)"
    if isinstance(cfg.get("url"), str):
        return cfg["url"]
    command = cfg.get("command")
    args = cfg.get("args")
    parts = [command] if isinstance(command, str) else []
    if isinstance(args, list):
        parts += [a for a in args if isinstance(a, str)]
    return " ".join(parts) or "(no command)"


def _plugin_sources(plugins_dir: Path) -> List[Tuple[str, PluginSource]]:
    """``(entry name, source)`` per plugin, following the loader's layout:
    ``local/<name>/`` and ``<marketplace>/<name>/<version>/``. Links are
    listed too (``is_dir`` follows them), so the fingerprint can refuse them."""
    found: List[Tuple[str, PluginSource]] = []
    if not plugins_dir.is_dir():
        return found
    try:
        for group in sorted(plugins_dir.iterdir()):
            if not group.is_dir() or group.name.startswith("."):
                continue
            for plugin in sorted(group.iterdir()):
                if plugin.is_dir() and not plugin.name.startswith("."):
                    found.append((
                        f"{group.name}/{plugin.name}",
                        PluginSource(plugin, (plugins_dir, group)),
                    ))
    except OSError:
        pass
    return found


def _find(root: Path) -> List[_Found]:
    """Read every gated entry once. Nothing runs."""
    agentao_dir = root / ".agentao"
    found: List[_Found] = []
    for kind, file, field_name in (("mcp", "mcp.json", "mcpServers"), ("acp", "acp.json", "servers")):
        for name, cfg in _read_servers(agentao_dir / file, field_name).items():
            found.append(_Found(kind, name, _server_summary(cfg), copy.deepcopy(cfg)))
    for name, source in _plugin_sources(agentao_dir / "plugins"):
        found.append(_Found("plugin", name, str(source.directory), source))
    env = root / ".env"
    if os.path.lexists(env):
        try:
            found.append(_Found("env", ".env", str(env), read_file_snapshot(env)))
        except FingerprintError as exc:
            found.append(_Found("env", ".env", str(env), error=str(exc)))
    return found


_FINGERPRINT: Dict[str, Callable[[bytes, Any], str]] = {
    "mcp": lambda key, cfg: fingerprint_config(key, "mcp", cfg),
    "acp": lambda key, cfg: fingerprint_config(key, "acp", cfg),
    "env": lambda key, data: fingerprint_bytes(key, "env", data),
    "plugin": lambda key, source: fingerprint_tree(
        key, "plugin", source.directory, ancestors=source.ancestors,
    ),
}


def _collect(found: List[_Found], key: Optional[bytes]) -> List[ProjectEntry]:
    entries: List[ProjectEntry] = []
    for item in found:
        if item.error is not None or key is None:
            entries.append(ProjectEntry(item.kind, item.name, item.summary,
                                        error=item.error, content=item.content))
            continue
        try:
            fp = _FINGERPRINT[item.kind](key, item.content)
        except FingerprintError as exc:
            entries.append(ProjectEntry(item.kind, item.name, item.summary,
                                        error=str(exc), content=item.content))
            continue
        entries.append(ProjectEntry(item.kind, item.name, item.summary, fp, content=item.content))
    return entries


def collect_entries(root: Path, key: Optional[bytes]) -> List[ProjectEntry]:
    """The project's gated entries, read once. Reads files; runs nothing.

    With ``key=None`` the entries carry no fingerprint.
    """
    return _collect(_find(root), key)


# -- deciding --------------------------------------------------------------


def decide(
    project_root: Path,
    *,
    mode: TrustMode = "record",
    record: Optional[TrustRecord] = None,
) -> TrustDecision:
    """Decide which of the project's gated entries may load.

    - ``"record"``: an entry loads when the record approves it with the same
      fingerprint; new, changed and unreadable entries are withheld.
    - ``"trusted"``: every current entry that can be fingerprinted loads
      (``--trust-project``, ``project_trust="trusted"``); the record is
      neither read nor written, and no key is created.
    - ``"untrusted"``: nothing loads.

    An entry that cannot be fingerprinted (a link, a non-regular file, too
    large) never loads, in any mode: what loads must be what was checked.
    Never raises for a broken record or key: the decision then allows
    nothing and says why in ``problem``, and asks no question.
    """
    if mode not in ("record", "trusted", "untrusted"):
        raise ValueError(f"unknown trust mode {mode!r}")
    root = Path(project_root)
    key = project_key(root)
    found = _find(root)

    if mode != "record":
        secret = secrets.token_bytes(32)
        entries = _collect(found, secret)
        verdicts = tuple(
            EntryVerdict(e, "override" if e.fingerprint else "unreadable",
                         mode == "trusted" and e.fingerprint is not None)
            for e in entries
        )
        return TrustDecision(root, key, mode, False, verdicts, _secret=secret)

    record = record if record is not None else TrustRecord()
    if key is None:
        project, problem = None, "the project path cannot be resolved"
    else:
        project, problem = record.read_project(key)
    approvals: Mapping[Tuple[str, str], Any] = project.approvals if project else {}
    refused = bool(project and project.refused)

    if not found:
        # Nothing to load and no key to create; still report what went away.
        return TrustDecision(root, key, mode, refused, (),
                             tuple(sorted(approvals)), problem=problem)

    secret: Optional[bytes] = None
    if problem is None:
        try:
            secret = load_or_create_key(record.user_dir)
        except TrustKeyError as exc:
            problem = str(exc)
    if problem is not None:
        logger.warning("Project trust cannot be checked for %s: %s", root, problem)
        entries = _collect(found, None)
        verdicts = tuple(EntryVerdict(e, "unreadable", False) for e in entries)
        return TrustDecision(root, key, mode, refused, verdicts, problem=problem)

    entries = _collect(found, secret)
    verdicts_list: List[EntryVerdict] = []
    for entry in entries:
        approval = approvals.get((entry.kind, entry.name))
        if entry.fingerprint is None:
            status: Status = "unreadable"
        elif approval is None:
            status = "new"
        elif approval.fingerprint == entry.fingerprint:
            status = "approved"
        else:
            status = "changed"
        verdicts_list.append(EntryVerdict(entry, status, status == "approved"))
    current = {(e.kind, e.name) for e in entries}
    removed = tuple(sorted(k for k in approvals if k not in current))
    return TrustDecision(root, key, mode, refused, tuple(verdicts_list), removed,
                         _secret=secret)


def approve(
    decision: TrustDecision,
    *,
    entries: Optional[List[Tuple[str, str]]] = None,
    record: Optional[TrustRecord] = None,
) -> None:
    """Approve the decision's entries as they were read (all of them, or the
    ``(kind, name)`` pairs in ``entries``). Entries that could not be
    fingerprinted are not approved. Raises :class:`TrustRecordError`, also
    for a decision that did not come from the record."""
    if decision.mode != "record":
        raise TrustRecordError("only a decision made from the record can be approved")
    if decision.problem is not None:
        raise TrustRecordError(decision.problem)
    if decision.key is None:
        raise TrustRecordError("the project path cannot be resolved")
    wanted = None if entries is None else set(entries)
    approvals: List[Tuple[str, str, str]] = []
    for v in decision.verdicts:
        fp = v.entry.fingerprint
        if fp is not None and (wanted is None or (v.entry.kind, v.entry.name) in wanted):
            approvals.append((v.entry.kind, v.entry.name, fp))
    record = record if record is not None else TrustRecord()
    record.approve(decision.key, str(decision.project_root), approvals)


# -- applying --------------------------------------------------------------


def gate_project_mcp(
    project_servers: Mapping[str, Any], decision: TrustDecision,
) -> Dict[str, Any]:
    """The raw project MCP servers that may load, each without ``trust``.

    A server loads only when :meth:`TrustDecision.verify` matches it, so a
    server changed after the decision is dropped. Prefer
    ``decision.approved("mcp")``, which needs no second read.

    A project's ``trust: true`` is never honoured, trusted project or not
    (design §2.6): trusting a project and approving its tools without
    confirmation are separate grants. User-scope servers do not pass through
    here and keep their ``trust``.
    """
    allowed: Dict[str, Any] = {}
    for name, cfg in project_servers.items():
        if not decision.verify("mcp", name, cfg):
            continue
        cfg = copy.deepcopy(cfg)
        if isinstance(cfg, dict):
            cfg.pop("trust", None)
        allowed[name] = cfg
    return allowed
