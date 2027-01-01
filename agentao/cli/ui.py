"""CLI display helpers: welcome banner, /help text, /skills, /status.

Split out from ``app.py`` to keep the class slim. All functions take
the ``AgentaoCLI`` instance as their first argument.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from rich.markdown import Markdown

from ._globals import console, plain_text
from .help_text import CLI_HELP_TEXT, HELP_SUMMARY, command_help

if TYPE_CHECKING:
    from .app import AgentaoCLI


def print_welcome(cli: "AgentaoCLI") -> None:
    from .. import __version__

    current_model = cli.agent.get_current_model()

    logo = [
        "   ___                      _                ",
        "  / _ \\ ___ _ ___  ___  ___| |_  ___  ___  ",
        " /  _  // _` / -_)| _ \\/ _ \\  _|/ _` / _ \\ ",
        "/_/ |_| \\__, \\___||_// \\___/\\__|\\__,_\\___/ ",
    ]

    console.print()
    for line in logo:
        console.print(f"[bold cyan]{line}[/bold cyan]")
    # The version rides the tagline: the logo's last row has the room, and a
    # bug report that quotes the banner then says which build it came from.
    console.print(
        "[bold cyan]        |___/        [/bold cyan]"
        "[bold yellow](The Way of Agents)[/bold yellow]"
        f"  [dim]v{__version__}[/dim]"
    )
    console.print()
    console.print(f"  [dim]Model:[/dim] [green]{current_model}[/green]  [dim]|[/dim]  [dim]Type[/dim] [cyan]/help[/cyan] [dim]for commands[/dim]")
    console.print()
    _print_trust_banner(cli)
    _print_mcp_needs_login(cli)


def _print_trust_banner(cli: "AgentaoCLI") -> None:
    """One line while the project's resources are withheld (design §5.1)."""
    from rich.markup import escape

    from ..trust import TrustDecision
    from .trust_ui import withheld_banner

    decision = getattr(cli.agent, "project_trust", None)
    if not isinstance(decision, TrustDecision):
        return
    line = withheld_banner(decision)
    if decision.problem and decision.resources:
        line = f"Project trust cannot be checked ({decision.problem}). Run /trust to review."
    if line:
        console.print(f"  [warning]{escape(line)}[/warning]")
        console.print()


def _print_mcp_needs_login(cli: "AgentaoCLI") -> None:
    """One line per MCP server waiting for an OAuth login (mcp-oauth.md §8.1).

    No browser opens at startup: the user runs ``/mcp login`` when they want to.
    """
    manager = getattr(cli.agent, "mcp_manager", None)
    if manager is None:
        return
    try:
        statuses = manager.get_server_status()
    except Exception:
        return
    from rich.markup import escape

    from .mcp_auth import needs_login_lines

    lines = needs_login_lines(statuses)
    for line in lines:
        console.print(f"  [warning]{escape(line)}[/warning]")
    if lines:
        console.print()


def print_help(cli: "AgentaoCLI", args: str = "") -> None:
    """``/help``, ``/help <command>`` or ``/help all``."""
    topic = args.strip()
    if not topic:
        console.print(HELP_SUMMARY)
    elif topic.lower() == "all":
        console.print(Markdown(CLI_HELP_TEXT))
    else:
        text = command_help(topic)
        if text:
            console.print(Markdown(text))
        else:
            console.print(plain_text(
                f"\nNo command '{topic}'. /help lists the commands.\n", "warning"))


def _safe(text: Any) -> str:
    """Text from outside agentao, made safe for one Rich ``console.print``.

    Terminal controls and bidi overrides first, then Rich markup —
    ``rich.markup.escape`` alone handles only the latter. Skill names can be
    server-written (``mcp:<server>:<uri>``) and tasks model-written, and an
    unbalanced ``[/cyan]`` in either raises ``MarkupError`` out of the whole
    listing.
    """
    from rich.markup import escape

    from ..security.terminal_text import sanitize_terminal_text

    return escape(sanitize_terminal_text(str(text)))


def _list_mcp_skills(sm: Any, remote: list) -> None:
    """``/skills``' MCP group: per server, with what cannot be loaded and why.

    Everything here is server-written, so every string is escaped before it
    reaches Rich markup (docs/design/mcp-skills.md §5.4, §5.6).
    """
    escape = _safe

    mcp = getattr(sm, "mcp_skills", None)
    if mcp is None:
        return
    console.print(f"\n[info]MCP Skills ({len(remote)}):[/info]\n")
    for label in mcp.servers:
        listing = mcp.listing(label)
        console.print(f"  [cyan]{escape(label)}[/cyan]")
        for skill_name in sorted(n for n in remote if (sm.get_skill_info(n) or {}).get("mcp_server") == label):
            info = sm.get_skill_info(skill_name) or {}
            console.print(f"    • [cyan]{escape(skill_name)}[/cyan] - {escape(str(info.get('title', '')))}")
            desc = str(info.get("description", ""))[:100]
            if desc:
                console.print(f"      {escape(desc)}...")
        for uri, reason in (listing.unavailable if listing else []):
            console.print(f"    • [dim]{escape(uri)}[/dim] — unavailable: {escape(reason)}")


def list_skills(cli: "AgentaoCLI") -> None:
    sm = cli.agent.skill_manager
    available = sm.list_available_skills()
    # ``or set()`` as well as the default: a host-injected manager may carry
    # the attribute set to ``None``, and ``&`` on ``None`` is a TypeError
    # (``cli/commands/skills.py`` guards the same way).
    disabled_set = getattr(sm, "disabled_skills", None) or set()
    known = set(sm.available_skills.keys())
    disabled = sorted(disabled_set & known)
    # Since #270 a reload no longer prunes ``disabled_skills`` against what
    # the scan found, so the two can diverge for as long as a skill stays
    # undiscoverable. Intersecting alone would hide such a name from every
    # CLI surface, and ``/skills enable <name>`` — the documented way to
    # clear one — needs the name to be typed.
    stale = sorted(disabled_set - known)

    remote = [
        n for n in available
        if (sm.get_skill_info(n) or {}).get("source_kind") == "mcp"
    ]
    available = [n for n in available if n not in remote]
    console.print(f"\n[info]Available Skills ({len(available)}):[/info]\n")
    for skill_name in sorted(available):
        skill_info = sm.get_skill_info(skill_name)
        title = skill_info.get('title', skill_name) if skill_info else skill_name
        desc = skill_info.get('description', 'No description')[:100] if skill_info else 'No description'
        console.print(f"  • [cyan]{_safe(skill_name)}[/cyan] - {_safe(title)}")
        if desc:
            console.print(f"    {_safe(desc)}...")

    _list_mcp_skills(sm, remote)

    if disabled:
        console.print(f"\n[info]Disabled Skills ({len(disabled)}):[/info]\n")
        for skill_name in disabled:
            skill_info = sm.get_skill_info(skill_name)
            title = skill_info.get('title', skill_name) if skill_info else skill_name
            console.print(f"  • [dim]{_safe(skill_name)}[/dim] - {_safe(title)}")

    if stale:
        console.print(
            f"\n[info]Disabled, not found by the last scan ({len(stale)}):[/info]\n"
        )
        for skill_name in stale:
            console.print(f"  • [dim]{_safe(skill_name)}[/dim]")
        console.print(
            "  [dim]Kept so the skill comes back disabled if it reappears; "
            "clear one with /skills enable <name>.[/dim]"
        )

    console.print("\n[info]Active Skills:[/info]")
    active = sm.get_active_skills()
    if active:
        for skill, info in active.items():
            console.print(f"  • [success]{_safe(skill)}[/success]: {_safe(info['task'])}")
    else:
        console.print("  None")
    console.print()


def show_status(cli: "AgentaoCLI") -> None:
    summary = cli.agent.get_conversation_summary()
    console.print(f"\n[info]Status:[/info]\n{summary}")

    # Permission mode label is derived from the public
    # ``active_permissions()`` snapshot so the CLI reads the same
    # contract a host application would, instead of reaching into
    # private ``PermissionEngine`` state.
    snapshot = cli.agent.active_permissions()
    _mode_labels = {
        "read-only":       ("[red]read-only[/red]",       "write & shell tools are blocked"),
        "workspace-write": ("[green]workspace-write[/green]", "file writes & safe shell allowed, web asks"),
        "full-access":     ("[yellow]full-access[/yellow]",   "all tools allowed without prompting"),
        "plan":            ("[cyan]plan[/cyan]",              "research-only mode"),
    }
    _label, _desc = _mode_labels.get(snapshot.mode, (snapshot.mode, ""))
    console.print(f"[info]Permission Mode:[/info] {_label}  [dim]({_desc})[/dim]")
    if snapshot.loaded_sources:
        console.print(
            "[info]Loaded sources:[/info] "
            + ", ".join(f"[dim]{s}[/dim]" for s in snapshot.loaded_sources)
        )

    md_state = "[green]ON[/green]" if cli.markdown_mode else "[yellow]OFF[/yellow]"
    console.print(f"[info]Markdown Rendering:[/info] {md_state}")

    todos = cli.agent.todo_tool.get_todos()
    if todos:
        done = sum(1 for t in todos if t["status"] == "completed")
        console.print(f"[info]Task List:[/info] {done}/{len(todos)} completed (use /todos for details)")

    if cli._acp_manager is not None:
        statuses = cli._acp_manager.get_status()
        if statuses:
            running = sum(
                1 for s in statuses
                if s.state not in ("configured", "stopped", "failed")
            )
            inbox_n = cli._acp_manager.inbox.pending_count
            interact_n = cli._acp_manager.interactions.pending_count
            console.print(
                f"[info]ACP servers:[/info] {running}/{len(statuses)} running"
            )
            if inbox_n:
                console.print(f"[info]ACP inbox:[/info] {inbox_n} queued")
            if interact_n:
                console.print(
                    f"[warning]ACP interactions:[/warning] {interact_n} pending"
                )
    console.print()
