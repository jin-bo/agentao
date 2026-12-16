"""``/trust``: whether the project is trusted, what is withheld, and changing it."""

from __future__ import annotations

from typing import TYPE_CHECKING

from rich.markup import escape

from .._globals import console, split_subcommand

if TYPE_CHECKING:
    from ..app import AgentaoCLI


def session_load(cli: "AgentaoCLI", session):
    """What this agent actually took from the project, for ``/trust``,
    ``/context`` and ``/mcp verbose``: read from the MCP manager and the
    plugin load report the start kept, not from the decision."""
    from pathlib import Path

    from ..trust_ui import SessionLoad, _servers

    from ...trust import TrustDecision

    root = session.project_root
    mcp: tuple = ()
    ignored: tuple = ()
    manager = getattr(cli.agent, "mcp_manager", None)
    clients = getattr(manager, "clients", None)
    # The names the MCP merge took from the project's mcp.json (after the
    # trust gate; a user, ACP or plugin server of the same name wins), as
    # ``init_mcp`` set them. Unknown origin counts as not the project's.
    origin = getattr(manager, "project_servers", None)
    if isinstance(clients, dict) and isinstance(origin, frozenset):
        mcp = tuple(sorted(n for n in origin if n in clients))
        configs = getattr(manager, "server_configs", None)
        if isinstance(configs, dict):
            disk = [n for n, _c in _servers(root / ".agentao" / "mcp.json", "mcpServers")]
            ignored = tuple(n for n in disk if n in configs and n not in origin)
    plugins: tuple = ()
    report = getattr(cli, "_plugin_load_report", None)
    project_plugins = Path(root, ".agentao", "plugins")
    for row in getattr(report, "plugins", None) or []:
        try:
            name, where, ok = row
            inside = Path(where).resolve().is_relative_to(project_plugins.resolve())
        except (TypeError, ValueError, OSError):
            continue
        if ok and inside:
            plugins += (str(name),)
    # The skills' last scan took the project's skills: trusted, and the
    # project had skills (or their settings) when that decision was taken.
    sm_trust = getattr(getattr(cli.agent, "skill_manager", None), "project_trust", None)
    if sm_trust is None:
        sm_trust = session
    skill_paths = {".agentao/skills", "skills", ".agentao/skills_config.json"}
    skills = bool(sm_trust.trusted) and bool(skill_paths & set(sm_trust.resources))
    return SessionLoad(mcp=mcp, plugins=plugins, skills=skills, mcp_ignored=ignored)


def adopt_session_trust(cli: "AgentaoCLI", decision) -> None:
    """Make ``decision`` the next session's: on the agent (ACP asks it at each
    use) and in the skills, rescanned when their trust changes. MCP servers
    and plugins load only when agentao starts, so they are left as they are."""
    cli.agent.project_trust = decision
    adopt = getattr(getattr(cli.agent, "skill_manager", None), "adopt_project_trust", None)
    if callable(adopt):
        adopt(decision)


def confirm_session_switch(cli: "AgentaoCLI") -> bool:
    """Whether ``/new``, ``/clear`` or ``/sessions resume`` may switch, and
    the decision the next session takes (design §4).

    Only for a session the CLI's own factory built (``cli._trust_managed``);
    a host factory decides for itself. The next session follows the saved
    decision. If this session holds project resources the saved decision no
    longer allows (a session-only grant, trust revoked since), the user is
    asked first and may stay; if it lacks resources the record now allows,
    the switch says which need a restart.
    """
    from ...trust import TrustDecision, TrustRecordError, decide
    from ..trust_ui import project_resources, prompt_for_next_session

    if getattr(cli, "_trust_managed", False) is not True:
        return True
    session = getattr(cli.agent, "project_trust", None)
    if not isinstance(session, TrustDecision):
        return True
    load = session_load(cli, session)  # for the restart note only
    saved = decide(session.project_root)
    # Conservative, and never from what the disk shows now (a plugin moved
    # away keeps its skills, agents and hooks until exit): the session may
    # hold project resources if the start or the current decision trusted the
    # project while it had gated resources (each decision's ``resources`` is
    # from when it was taken). MCP servers and plugins load by the start's.
    start = getattr(cli, "_project_trust_at_start", None)
    holds = (isinstance(start, TrustDecision) and start.trusted and bool(start.resources)) or (
        session.trusted and bool(session.resources))
    nxt = saved
    if holds and not saved.trusted:
        try:
            nxt = prompt_for_next_session(
                session,
                ask=lambda text: console.input(escape(text)),
                write=lambda text: console.print(escape(text)),
            )
        except TrustRecordError as exc:
            console.print(f"[warning]Project trust not saved, still in this session: {escape(str(exc))}[/warning]\n")
            return False
        if nxt is None:
            return False
    adopt_session_trust(cli, nxt)
    res = project_resources(session.project_root)
    waiting = [kind for kind, disk, held in (
        ("MCP servers", [n for n, _c in res.mcp], load.mcp), ("Plugins", res.plugins, load.plugins),
    ) if any(n not in held and n not in load.mcp_ignored for n in disk)]
    if nxt.trusted and waiting:
        console.print(f"[info]The project is trusted: restart agentao to load its {escape(' and '.join(waiting))}.[/info]")
    return True


def handle_trust_command(cli: "AgentaoCLI", args: str) -> None:
    from ...trust import TrustDecision
    from ..trust_ui import trust_command_lines

    sub, _rest = split_subcommand(args, default="status", lower=True)
    if sub not in ("status", "allow", "revoke"):
        console.print("\n[error]Usage: /trust [status|allow|revoke][/error]\n")
        return
    decision = getattr(cli.agent, "project_trust", None)
    if not isinstance(decision, TrustDecision):
        console.print("\n[warning]This session has no project trust decision.[/warning]\n")
        return
    lines = trust_command_lines(decision, sub, load=session_load(cli, decision))
    console.print("\n" + escape("\n".join(lines)) + "\n")
