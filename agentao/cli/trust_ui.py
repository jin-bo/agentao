"""What the CLI shows and asks about project trust (design §5.1, T3).

One module for the three surfaces that describe a project's trust: the
first-run prompt, ``/trust`` and ``agentao trust``. Reading a project here
only parses its files to name and count what it provides: nothing is
expanded, started or registered, and a command line is shown through the
secret scanner, with environment values never shown.
"""

from __future__ import annotations

import argparse
import os
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from ..trust import TrustDecision, TrustRecord, decide, redecide, resolve_project_root

Writer = Callable[[str], None]


@dataclass
class ProjectResources:
    """The names (and, for servers, command lines) a project provides."""

    mcp: List[Tuple[str, str]] = field(default_factory=list)
    plugins: List[str] = field(default_factory=list)
    acp: List[Tuple[str, str]] = field(default_factory=list)
    skills: List[str] = field(default_factory=list)
    skills_config: bool = False

    def counts(self) -> List[Tuple[str, int]]:
        """What trust gates today, by kind (``.env`` is not gated until T4)."""
        rows = [
            ("MCP servers", len(self.mcp)),
            ("Plugins", len(self.plugins)),
            ("ACP servers", len(self.acp)),
            ("Skills", len(self.skills)),
            ("Skill settings", 1 if self.skills_config else 0),
        ]
        return [(label, n) for label, n in rows if n]

    def names(self) -> Dict[str, List[str]]:
        """The gated names by kind, for ``agentao run``'s report."""
        rows = {
            "mcp_servers": [n for n, _c in self.mcp],
            "plugins": list(self.plugins),
            "acp_servers": [n for n, _c in self.acp],
            "skills": list(self.skills),
            "skill_settings": [".agentao/skills_config.json"] if self.skills_config else [],
        }
        return {k: v for k, v in rows.items() if v}


def _json_object(path: Path) -> Dict[str, Any]:
    # ``read_config_text``, not ``read_text``: a FIFO at the path must not
    # block the start before the prompt.
    from ..config_file import read_config_text

    try:
        text = read_config_text(path)
        data = json.loads(text) if text is not None else None
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _display(text: Any) -> str:
    """Project-controlled text for the terminal: no control or bidi
    characters, so a name in a cloned repository cannot rewrite the prompt."""
    from ..security.terminal_text import sanitize_terminal_text

    return " ".join(sanitize_terminal_text(str(text)).split())


def _command_line(cfg: Any) -> str:
    """A server's command line, through the secret scanner. Environment values
    are never shown, only their names."""
    from ..security.secret_scan import redact

    if not isinstance(cfg, dict):
        return "(invalid entry)"
    from ..security.arg_mask import mask_args, redact_url

    if isinstance(cfg.get("url"), str):
        line = redact_url(cfg["url"])
    else:
        # The same masking as ``/mcp verbose``: the value after ``--token``,
        # ``--password``, ``--api-key``…, every ``KEY=VALUE``, ``Bearer x``,
        # and any ``scheme://`` arg; then the secret scanner below.
        args = cfg.get("args")
        args = [str(a) for a in args] if isinstance(args, list) else []
        command = cfg.get("command")
        line = " ".join(([str(command)] if command is not None else []) + mask_args(args))
    env = cfg.get("env")
    if isinstance(env, dict) and env:
        line += "  (env: " + ", ".join(sorted(str(k) for k in env)) + ")"
    return redact(line)


def _servers(path: Path, key: str) -> List[Tuple[str, str]]:
    servers = _json_object(path).get(key)
    if not isinstance(servers, dict):
        return []
    return [(str(name), _command_line(cfg)) for name, cfg in sorted(servers.items())]


def _skill_names(*dirs: Path) -> List[str]:
    names: List[str] = []
    for d in dirs:
        try:
            names.extend(sorted(p.parent.name for p in d.glob("*/SKILL.md")))
        except OSError:
            continue
    return names


def _plugin_names(plugins_dir: Path) -> List[str]:
    if not plugins_dir.is_dir():
        return []
    from ..embedding.plugins.manager import PluginManager

    # Manifests are parsed, nothing is loaded: the scan of one directory.
    mgr = PluginManager(cwd=plugins_dir.parent.parent,
                        project_trust=decide(plugins_dir.parent.parent, mode="untrusted"))
    try:
        return sorted({c.name for c in mgr._scan_dir(plugins_dir, "project")})
    except Exception:
        return []


def project_resources(root: Path) -> ProjectResources:
    """What the project at ``root`` provides, for the prompt and ``/trust``.

    Only what :func:`gated_resources` lists is read, so the two agree: in the
    user's home ``.agentao`` is the user's own configuration and counts for
    nothing here.
    """
    from ..trust import gated_resources

    present = set(gated_resources(root))
    dot = root / ".agentao"

    def has(rel: str) -> bool:
        return rel in present

    return ProjectResources(
        mcp=_servers(dot / "mcp.json", "mcpServers") if has(".agentao/mcp.json") else [],
        plugins=_plugin_names(dot / "plugins") if has(".agentao/plugins") else [],
        acp=_servers(dot / "acp.json", "servers") if has(".agentao/acp.json") else [],
        skills=_skill_names(*[root / rel for rel in (".agentao/skills", "skills") if has(rel)]),
        skills_config=has(".agentao/skills_config.json"),
    )


def count_lines(res: ProjectResources) -> List[str]:
    return [f"  {label:<14} {n}" for label, n in res.counts()]


def detail_lines(res: ProjectResources) -> List[str]:
    """Names and (redacted) command lines; ``.env`` values are never shown."""
    lines: List[str] = []
    for title, servers in (("MCP servers", res.mcp), ("ACP servers", res.acp)):
        if servers:
            lines.append(f"  {title}:")
            lines += [f"    {_display(name)}: {_display(cmd)}" for name, cmd in servers]
    for title, names in (("Plugins", res.plugins), ("Skills", res.skills)):
        if names:
            lines.append(f"  {title}: " + ", ".join(_display(n) for n in names))
    if res.skills_config:
        lines.append("  Skill settings: .agentao/skills_config.json (can disable your own skills)")
    return lines


def _state(decision: TrustDecision) -> str:
    if decision.problem:
        return f"cannot be checked: {decision.problem}"
    if decision.source == "override":
        return "trusted for this session only" if decision.trusted else "not trusted for this session"
    if decision.saved is True:
        return "trusted"
    if decision.saved is False:
        return "not trusted (you chose never to ask)"
    return "not decided"


def status_lines(decision: TrustDecision) -> List[str]:
    """``/trust`` and ``agentao trust status``: the state and what is withheld."""
    lines = [f"Project: {decision.project_root}", f"Trust:   {_state(decision)}"]
    if not decision.resources:
        lines.append("It provides nothing that needs trust.")
        return lines
    res = project_resources(decision.project_root)
    if decision.trusted:
        lines.append("Loaded from the project:")
    else:
        lines.append("Withheld (not loaded):")
    lines += count_lines(res) or ["  (nothing it provides could be read)"]
    return lines


def withheld_banner(decision: TrustDecision) -> Optional[str]:
    """One line for the start banner and ``/context`` while anything is withheld."""
    if decision.trusted or not decision.resources:
        return None
    what = ", ".join(f"{n} {label}" for label, n in project_resources(decision.project_root).counts())
    if not what:
        return None
    return f"Project not trusted: {what} withheld. Run /trust to review."


# -- the first-run prompt -----------------------------------------------------


def worth_asking(decision: TrustDecision) -> bool:
    """Whether the start should ask: undecided, and the project provides
    something trust gates (a ``.env`` alone is not, until T4)."""
    return decision.needs_prompt and bool(project_resources(decision.project_root).counts())

PROMPT_CHOICES = (
    ("1", "Trust this project"),
    ("2", "Trust for this session only"),
    ("3", "Not now"),
    ("4", "Never ask for this project"),
)


def prompt_for_trust(
    decision: TrustDecision,
    *,
    ask: Callable[[str], str],
    write: Writer,
    record: Optional[TrustRecord] = None,
) -> TrustDecision:
    """Ask once, before anything gated loads; return the session's decision.

    Only for :attr:`TrustDecision.needs_prompt` and a project that provides
    something gated (:func:`worth_asking`). "Trust" and "Never" are
    saved; "this session only" and "Not now" write nothing. End of input or
    an interrupt is "Not now".
    """
    root = decision.project_root
    res = project_resources(root)
    write("")
    write("Trust this project?")
    write("")
    write(f"  {root}")
    write("")
    write("It provides:")
    write("")
    for line in count_lines(res):
        write(line)
    write("")
    write("These can run programs or change model requests.")
    write("Trusting the project also covers its later updates.")
    write("")
    for key, label in PROMPT_CHOICES:
        write(f"  {key}) {label}")
    write("  d) Show what it provides")
    while True:
        try:
            answer = ask("Choose [1-4, d] (Enter: 3): ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            answer = "3"
        if not answer:  # Enter is "Not now", the choice that saves nothing
            answer = "3"
        if answer == "d":
            write("")
            for line in detail_lines(res):
                write(line)
            write("")
            continue
        if answer in ("1", "2", "3", "4"):
            break
        write("Please answer 1, 2, 3, 4 or d.")
    record = record if record is not None else TrustRecord()
    if answer == "1":
        record.allow(root)
        return decide(root, record=record)
    if answer == "2":
        return decide(root, mode="trusted")
    if answer == "4":
        record.deny(root)
        return decide(root, record=record)
    return decision


SWITCH_CHOICES = (
    ("1", "Trust this project"),
    ("2", "Trust it for the new session only"),
    ("3", "Stay in this session"),
)


def prompt_for_next_session(
    decision: TrustDecision,
    *,
    ask: Callable[[str], str],
    write: Writer,
    record: Optional[TrustRecord] = None,
) -> Optional[TrustDecision]:
    """Whether a session switch (``/new``, ``/clear``, ``/sessions resume``)
    may go on while this session holds project resources the saved decision
    no longer allows (a session-only grant, or trust revoked since).

    The next session runs on the same agent and keeps what was loaded, so it
    needs its own consent (design §4): "Trust" saves it, "new session only"
    grants it for that session, and anything else (also Enter, Ctrl-D,
    Ctrl-C) keeps the user in this session. Returns the decision the next
    session takes, or ``None`` to stay.
    """
    root = decision.project_root
    record = record if record is not None else TrustRecord()
    saved = decide(root, record=record)
    if saved.trusted:
        return saved
    write("")
    write(f"This session has loaded resources of {root}, which is {_state(saved)}.")
    write("The next session would keep its MCP servers, plugins, ACP servers and skills.")
    write("")
    for key, label in SWITCH_CHOICES:
        write(f"  {key}) {label}")
    try:
        answer = ask("Choose [1-3] (Enter: 3): ").strip().lower()
    except (EOFError, KeyboardInterrupt):
        answer = "3"
    if answer == "1":
        record.allow(root)
        return decide(root, record=record)
    if answer == "2":
        return decide(root, mode="trusted")
    write("Still in this session. To start one without the project's resources, restart agentao.")
    return None


# -- agentao trust --------------------------------------------------------------


def add_trust_subparser(subparsers: Any) -> None:
    p = subparsers.add_parser(
        "trust", help="Show, grant or revoke trust for a project's MCP servers, plugins, ACP servers and skills.",
    )
    p.add_argument("trust_action", nargs="?", default="status",
                   choices=["status", "allow", "revoke"], help="default: status")
    p.add_argument("path", nargs="?", default=None,
                   help="a directory in the project (default: the current directory)")


def handle_trust_subcommand(args: argparse.Namespace, *, write: Optional[Writer] = None) -> int:
    """``agentao trust [status|allow|revoke] [PATH]``. The root is resolved
    from PATH as the CLI resolves it at start, so trusting from a
    subdirectory trusts the project the next session will open."""
    from ..trust import TrustRecordError

    if write is None:
        def write(text: str) -> None:
            sys.stdout.write(text + "\n")
    start = Path(args.path) if args.path else Path.cwd()
    record = TrustRecord()
    if not start.is_dir():
        if args.trust_action != "revoke":
            write(f"agentao trust: not a directory: {start}")
            return 2
        # A deleted or moved project is revoked by the path it was saved
        # with (``TrustRecord.revoke``); there is no root left to resolve.
        gone = Path(os.path.abspath(start))
        try:
            record.revoke(gone)
        except TrustRecordError as exc:
            write(f"agentao trust: {exc}")
            return 1
        write(f"Revoked trust for {gone} (the directory no longer exists).")
        return 0
    root = resolve_project_root(start)
    try:
        if args.trust_action == "allow":
            record.allow(root)
            write(f"Trusted {root}. Its MCP servers, plugins, ACP servers and skills load from the next session.")
        elif args.trust_action == "revoke":
            record.revoke(root)
            write(f"Revoked trust for {root}. Sessions already running keep what they loaded.")
    except TrustRecordError as exc:
        write(f"agentao trust: {exc}")
        return 1
    decision = decide(root, record=record)
    for line in status_lines(decision):
        write(line)
    # A record that cannot be read is a failure a script must see.
    return 1 if decision.problem else 0


# -- /trust -----------------------------------------------------------------------


def _session_state(session: TrustDecision, live: TrustDecision) -> str:
    if session.source == "override":
        return _state(session)
    return f"{_state(live)} (follows the saved decision)"


@dataclass(frozen=True)
class SessionLoad:
    """What this agent actually took from the project, for display: the
    project ``mcp.json`` servers it connected and the project plugins it
    loaded (both at start, and only then), and whether its last skill scan
    took the project's skills. Built by ``commands/trust.py::session_load``;
    the session switch adds a conservative rule on top of it."""

    mcp: Tuple[str, ...] = ()
    plugins: Tuple[str, ...] = ()
    skills: bool = False
    #: Project ``mcp.json`` names that run from another source instead (a
    #: user, ACP or plugin server of the same name): never the project's.
    mcp_ignored: Tuple[str, ...] = ()


def _row(kind: str, on_disk: List[str], loaded: Tuple[str, ...], live: bool,
         ignored: Tuple[str, ...] = ()) -> str:
    have = [n for n in on_disk if n in loaded]
    other = [n for n in on_disk if n not in loaded and n in ignored]
    missing = [n for n in on_disk if n not in loaded and n not in ignored]
    gone = [n for n in loaded if n not in on_disk]
    loaded_how = "loaded" if live else "loaded; running until agentao exits"
    missing_how = "restart agentao to load" if live else "withheld"
    other_how = "ignored: a user or session server has the same name"
    gone_how = "loaded earlier, no longer in the project, running until agentao exits"
    kinds = [(have, loaded_how), (missing, missing_how), (other, other_how), (gone, gone_how)]
    present = [(names, how) for names, how in kinds if names]
    if len(present) == 1 and not gone:  # the whole row is one state
        return present[0][1]
    return "; ".join(f"{len(names)} {how}" for names, how in present)


def session_lines(session: TrustDecision, *, load: SessionLoad) -> List[str]:
    """``/trust``: this session's decision, the saved one, and per kind what
    the session actually has. MCP servers and plugins load once, when agentao
    starts; skills at each ``/skills reload`` (a session switch reloads them);
    ACP servers at each use. So they can differ, and each row says how to
    bring it in line.
    """
    root = session.project_root
    saved = decide(root)
    live = redecide(session)  # what ACP and the next skill reload go by
    lines = [f"Project: {root}", f"Saved:   {_state(saved)}", f"Session: {_session_state(session, live)}"]
    res = project_resources(root)
    rows = res.counts()
    shown = False
    for label, n in rows:
        if label == "MCP servers":
            how = _row(label, [name for name, _c in res.mcp], load.mcp, live.trusted, load.mcp_ignored)
        elif label == "Plugins":
            how = _row(label, list(res.plugins), load.plugins, live.trusted)
        elif label == "ACP servers":
            how = "allowed" if live.trusted else "withheld (no new task)"
        elif load.skills:
            how = "loaded" if live.trusted else "loaded; /skills reload drops them"
        else:
            how = "/skills reload loads them" if live.trusted else "withheld"
        lines.append(f"  {label:<14} {n:<3} {how}")
        shown = True
    gone_mcp = [x for x in load.mcp if x not in {name for name, _c in res.mcp}]
    gone_plugins = [x for x in load.plugins if x not in res.plugins]
    if not any(label == "MCP servers" for label, _n in rows) and gone_mcp:
        lines.append(f"  {'MCP servers':<14} {len(gone_mcp):<3} loaded earlier, no longer in the project, "
                     "running until agentao exits")
        shown = True
    if not any(label == "Plugins" for label, _n in rows) and gone_plugins:
        lines.append(f"  {'Plugins':<14} {len(gone_plugins):<3} loaded earlier, no longer in the project, "
                     "running until agentao exits")
        shown = True
    if not shown:
        lines.append("It provides nothing that needs trust now.")
        if load.skills:
            lines.append("What this session loaded from it earlier stays until agentao exits.")
    return lines


def waiting_for_restart(res: "ProjectResources", load: SessionLoad) -> List[str]:
    """The kinds ("MCP servers", "Plugins") with a project entry on disk that
    this agent did not load, which a restart would load. A project MCP entry
    that another source's server shadows (``load.mcp_ignored``) never loads,
    so it is skipped; that list names MCP servers only, never plugins."""
    kinds = (
        ("MCP servers", [n for n, _c in res.mcp], load.mcp, load.mcp_ignored),
        ("Plugins", list(res.plugins), load.plugins, ()),
    )
    return [kind for kind, disk, held, ignored in kinds
            if any(n not in held and n not in ignored for n in disk)]


def session_summary(session: TrustDecision, *, load: SessionLoad) -> str:
    """One line for ``/context``: the session's state and anything out of line."""
    live = redecide(session)
    res = project_resources(session.project_root)
    disk = {"MCP servers": [n for n, _c in res.mcp], "Plugins": list(res.plugins)}
    held = {"MCP servers": load.mcp, "Plugins": load.plugins}
    notes = []
    restart = waiting_for_restart(res, load)
    running = [k for k in disk if held[k]]
    gone = [k for k in disk if any(n not in disk[k] for n in held[k])]
    kinds = {label for label, _n in res.counts()}
    if live.trusted and restart:
        notes.append(f"restart agentao to load {', '.join(restart)}")
    if not live.trusted and running:
        notes.append(f"{', '.join(running)} loaded at start keep running")
    elif gone:
        notes.append(f"{', '.join(gone)} loaded earlier, no longer in the project, keep running")
    if "Skills" in kinds and live.trusted != load.skills:
        notes.append("/skills reload to " + ("load" if live.trusted else "drop") + " skills")
    if not kinds and not (load.mcp or load.plugins):
        if load.skills:
            return "nothing in the project needs trust now; skills loaded earlier stay until agentao exits"
        return "nothing in the project needs trust"
    if not live.trusted and not (load.mcp or load.plugins or load.skills) and kinds:
        notes.append("project resources withheld; run /trust to review")
    return _session_state(session, live) + (f" — {'; '.join(notes)}" if notes else "")


def trust_command_lines(
    session: TrustDecision, action: str, *, load: Optional[SessionLoad] = None,
) -> List[str]:
    """``/trust [status|allow|revoke]``. The record changes now; what this
    session loaded does not (design §4): see :func:`session_lines`.
    """
    from ..trust import TrustRecordError

    root = session.project_root
    record = TrustRecord()
    lines: List[str] = []
    try:
        if action == "allow":
            record.allow(root)
            lines.append(f"Trusted {root}.")
        elif action == "revoke":
            record.revoke(root)
            lines.append(f"Revoked trust for {root}.")
            if session.trusted and session.source == "override":
                lines.append("This session's own grant stands until it ends.")
    except TrustRecordError as exc:
        return [f"Trust not changed: {exc}"]
    if load is None:  # no session to ask: assume it loaded what its decision allowed
        res = project_resources(root)
        load = (SessionLoad(tuple(n for n, _c in res.mcp), tuple(res.plugins), True)
                if session.trusted else SessionLoad())
    lines += session_lines(session, load=load)
    return lines
