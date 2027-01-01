"""`/agent` slash command — list, status, dashboard, cancel, bg-launch agents."""

from __future__ import annotations

from typing import TYPE_CHECKING

from rich.markdown import Markdown
from rich.markup import escape as markup_escape
from rich.panel import Panel

from ...agents.bg_store import BackgroundCapacityError
from .._globals import console, split_subcommand

if TYPE_CHECKING:
    from ..app import AgentaoCLI


_BG_REQUIRED_SUBS = frozenset({"bg", "status", "dashboard", "cancel", "delete", "logs", "result"})



def _print_no_agents(show_all: bool) -> None:
    if show_all:
        console.print("\n[dim]No background agents recorded for this project.[/dim]\n")
    else:
        console.print(
            "\n[dim]No background agents in this conversation. "
            "Earlier ones: /agent status --all[/dim]\n"
        )


def _show_agents_dashboard(cli: AgentaoCLI, *, show_all: bool = False) -> None:
    """Render a live auto-refreshing table of background agents.

    This conversation's and any still running by default; ``show_all`` adds
    earlier conversations and earlier runs (``BackgroundTaskStore.list``).
    """
    import time as _time
    from rich.live import Live
    from rich.table import Table
    from rich import box as rich_box
    from rich.text import Text
    bg_store = cli.agent.bg_store
    if bg_store is None:
        console.print(
            "\n[warning]Background agents are disabled in this runtime "
            "(bg_store=None).[/warning]\n"
        )
        return

    def _counters(t: dict) -> str:
        """turns / tool calls / tokens — what any run that started has."""
        tok = t.get("tokens", 0)
        tok_s = f"~{tok // 1000}k" if tok >= 1000 else str(tok)
        return f"{t.get('turns', 0)}t {t.get('tool_calls', 0)}c {tok_s}"

    def _duration(t: dict) -> str:
        ms = t.get("duration_ms", 0)
        return f"{ms / 1000:.1f}s" if ms >= 1000 else f"{ms}ms"

    def _fmt_status(t: dict) -> Text:
        status = t["status"]
        if status == "pending":
            return Text("◌  queued", style="dim")
        if status == "running":
            started = t.get("started_at")
            elapsed = _time.time() - started if started else 0
            return Text(f"○  {elapsed:.0f}s", style="yellow")
        if status == "completed":
            return Text(f"✓  {_counters(t)}  {_duration(t)}", style="green")
        if status == "cancelled":
            # A cancelled *running* task carries the same counters and duration
            # a completed one does (#244); only one cancelled before it started
            # has none.
            if not t.get("turns"):
                return Text("⊘  cancelled", style="dim")
            return Text(
                f"⊘  cancelled  {_counters(t)}  {_duration(t)}", style="dim",
            )
        if t.get("incomplete_reason"):
            # Ran to a stop without answering — not a crash. Yellow, not red:
            # there is usually a partial result worth reading.
            return Text(f"◑  {t['incomplete_reason']}", style="yellow")
        return Text("✗  failed", style="red")

    def _tasks() -> list:
        return bg_store.list() if show_all else bg_store.list_current()

    def _make_panel() -> Panel:
        tasks = _tasks()

        n_run    = sum(1 for t in tasks if t["status"] == "running")
        n_ok     = sum(1 for t in tasks if t["status"] == "completed")
        # "failed" spans two very different outcomes since 0.4.15. Counting a
        # sub-agent that merely ran out of turns as an error trains the reader
        # to ignore the red number, which is the one that means something.
        n_incomp = sum(1 for t in tasks
                       if t["status"] == "failed" and t.get("incomplete_reason"))
        n_err    = sum(1 for t in tasks
                       if t["status"] == "failed" and not t.get("incomplete_reason"))
        n_cancel = sum(1 for t in tasks if t["status"] == "cancelled")

        tbl = Table(box=rich_box.SIMPLE, show_header=True, pad_edge=False,
                    header_style="bold dim")
        tbl.add_column("ID",     style="cyan",   width=9)
        tbl.add_column("Agent",  style="bold",   min_width=22, no_wrap=True)
        tbl.add_column("Status", min_width=22)
        tbl.add_column("Task",   style="dim",    ratio=1)

        for t in sorted(tasks, key=lambda x: x.get("created_at", 0), reverse=True):
            status_cell = _fmt_status(t)
            err_hint = ""
            if t["status"] == "failed" and t.get("incomplete_reason"):
                err_hint = "  [dim yellow]partial result available[/dim yellow]"
            elif t["status"] == "failed" and t.get("error"):
                err_hint = (
                    f"  [dim red]{markup_escape(str(t['error'])[:60])}[/dim red]"
                )
            elif t["status"] == "cancelled" and t.get("result"):
                # Same predicate ``check_background_agent`` uses, and the same
                # claim: there is a record to read. Not "partial result" — a
                # cancel that lands at a safe point makes the turn's whole text
                # agentao's own ``[Cancelled: …]`` marker, which is stripped as
                # a harness notice, so the stored result is often the header
                # and the counters with no sub-agent output at all.
                err_hint = "  [dim]result available[/dim]"
            # ``task`` is LLM- or user-authored, and a Table cell given a str is
            # parsed as Rich markup — an unescaped ``[/dim]`` or
            # ``[black on black]`` in it rewrites the row.
            task_cell = markup_escape(t.get("task", "")[:55] or "") + err_hint
            tbl.add_row(t["id"], t["agent_name"], status_cell, task_cell)

        summary = (
            f"[yellow]○ {n_run} running[/yellow]  "
            f"[green]✓ {n_ok} completed[/green]  "
            + (f"[yellow]◑ {n_incomp} unfinished[/yellow]  " if n_incomp else "")
            + f"{'[red]' if n_err else '[dim]'}✗ {n_err} failed{'[/red]' if n_err else '[/dim]'}  "
            f"[dim]⊘ {n_cancel} cancelled[/dim]"
        )
        footer = "[dim]Press Ctrl+C to exit[/dim]" if n_run else ""
        title = f"Background Agents  ·  {summary}"
        return Panel(tbl, title=title, subtitle=footer, border_style="cyan")

    tasks = _tasks()
    if not tasks:
        _print_no_agents(show_all)
        return

    active_statuses = {"pending", "running"}
    has_active = any(t["status"] in active_statuses for t in tasks)
    if not has_active:
        console.print()
        console.print(_make_panel())
        console.print()
        return

    try:
        with Live(_make_panel(), console=console, refresh_per_second=2,
                  vertical_overflow="visible") as live:
            while True:
                _time.sleep(0.5)
                live.update(_make_panel())
                if not any(t["status"] in active_statuses for t in _tasks()):
                    _time.sleep(0.3)
                    live.update(_make_panel())
                    break
    except KeyboardInterrupt:
        pass
    console.print()


def handle_agent_command(cli: AgentaoCLI, args: str) -> None:
    """Handle /agent command."""
    import time as _time
    bg_store = cli.agent.bg_store

    sub, rest = split_subcommand(args)

    if bg_store is None and sub in _BG_REQUIRED_SUBS:
        console.print(
            f"\n[warning]/agent {sub} requires the background-agent "
            "store (bg_store=None in this runtime).[/warning]\n"
        )
        return

    if not sub or sub == "list":
        if not cli.agent.agent_manager:
            console.print("\n[warning]No agent manager available.[/warning]\n")
            return
        agents = cli.agent.agent_manager.list_agents()
        if not agents:
            console.print("\n[warning]No agents defined.[/warning]\n")
            return
        console.print(f"\n[info]Available Agents ({len(agents)}):[/info]\n")
        for name, desc in agents.items():
            console.print(f"  [cyan]{name}[/cyan]  [dim]{desc}[/dim]")
        console.print(
            "\n[dim]Usage: /agent <name> <task>  |  /agent bg <name> <task>"
            "  |  /agent dashboard[/dim]\n"
        )
        return

    if sub in ("dashboard", "dash"):
        _show_agents_dashboard(cli, show_all=rest.strip() == "--all")
        return

    if sub == "status":
        agent_id = rest
        show_all = agent_id.strip() == "--all"
        if not agent_id or show_all:
            tasks = bg_store.list() if show_all else bg_store.list_current()
            if not tasks:
                _print_no_agents(show_all)
                return
            console.print(f"\n[info]Background Agents ({len(tasks)}):[/info]\n")
            for t in tasks:
                status = t["status"]
                color = (
                    "dim" if status in ("pending", "cancelled")
                    else "yellow" if status == "running"
                    else "green" if status == "completed"
                    else "red"
                )
                started = t.get("started_at")
                finished = t.get("finished_at")
                if finished and started:
                    elapsed = f"{finished - started:.1f}s"
                elif started:
                    elapsed = f"{_time.time() - started:.0f}s"
                elif status == "cancelled" and finished:
                    elapsed = "cancelled before start"
                else:
                    elapsed = "queued"
                console.print(
                    f"  [{color}]{status:<10}[/{color}]  [cyan]{t['id']}[/cyan]"
                    f"  [bold]{t['agent_name']}[/bold]  ({elapsed})"
                    f"  [dim]{markup_escape(t['task'][:60])}[/dim]"
                )
            console.print()
        else:
            rec = bg_store.get(agent_id)
            if rec is None:
                console.print(f"\n[error]No background agent with ID: {agent_id}[/error]\n")
                return
            status = rec["status"]
            color = (
                "dim" if status in ("pending", "cancelled")
                else "yellow" if status == "running"
                else "green" if status == "completed"
                else "red"
            )
            console.print(f"\n[info]Agent:[/info] [bold]{rec['agent_name']}[/bold]  ID: [cyan]{agent_id}[/cyan]")
            console.print(f"[info]Status:[/info] [{color}]{status}[/{color}]")
            console.print(f"[info]Task:[/info]   {markup_escape(rec['task'])}")
            if rec.get("finished_at") and rec.get("started_at"):
                elapsed = rec["finished_at"] - rec["started_at"]
                console.print(f"[info]Time:[/info]   {elapsed:.1f}s")
            elif status == "cancelled" and rec.get("finished_at") and rec.get("started_at") is None:
                console.print("[info]Time:[/info]   cancelled before start")
            elif rec.get("started_at") is None:
                console.print("[info]Time:[/info]   not started yet")
            if status == "completed" and rec.get("result"):
                console.print("\n[info]Result:[/info]")
                console.print(Markdown(rec["result"]))
            elif status == "failed" and rec.get("incomplete_reason"):
                # Stopped short, but it ran and produced work. Show the
                # reason *and* the output: an agent that spent 40 minutes
                # before exhausting its budget still did 40 minutes of work,
                # and this is the only surface that can hand it back.
                console.print(
                    f"\n[warning]Did not finish:[/warning] "
                    f"{rec.get('error') or rec['incomplete_reason']}"
                )
                if rec.get("result"):
                    console.print("\n[info]Partial result:[/info]")
                    console.print(Markdown(rec["result"]))
            elif status == "failed" and rec.get("error"):
                console.print(
                    f"\n[error]Error:[/error] {markup_escape(str(rec['error']))}"
                )
            elif status == "cancelled":
                # The same regression as the ``failed`` + ``incomplete_reason``
                # branch above, one status over: since #244 a run cancelled
                # *while running* keeps its result and its counters, and this
                # is the only surface that can hand them back. A task cancelled
                # before it started has no result and reads as it always did.
                console.print("\n[dim]Agent was cancelled.[/dim]")
                if rec.get("result"):
                    console.print("\n[info]Result so far:[/info]")
                    console.print(Markdown(rec["result"]))
            console.print()
        return

    if sub == "cancel":
        agent_id = rest.strip()
        if not agent_id:
            console.print("\n[error]Usage: /agent cancel <agent-id>[/error]\n")
            return
        msg = bg_store.cancel(agent_id)
        console.print(f"\n{msg}\n")
        return

    if sub == "delete":
        agent_id = rest.strip()
        if not agent_id:
            console.print("\n[error]Usage: /agent delete <agent-id>[/error]\n")
            return
        msg = bg_store.delete(agent_id)
        console.print(f"\n{msg}\n")
        return

    if sub == "bg":
        bg_parts = rest.split(None, 1)
        if len(bg_parts) < 2:
            console.print("\n[error]Usage: /agent bg <agent-name> <task>[/error]\n")
            return
        agent_name, task = bg_parts[0], bg_parts[1]
        tool_name = f"agent_{agent_name.replace('-', '_')}"
        try:
            tool = cli.agent.tools.get(tool_name)
        except KeyError:
            console.print(f"\n[error]Unknown agent: {agent_name}[/error]\n")
            return
        try:
            msg = tool.execute(task=task, run_in_background=True)
        except BackgroundCapacityError as exc:
            # The exception's own text is written for the model; this one
            # names what the user can do from here.
            console.print(
                f"\n[warning]Not started: {exc.limit} background agents are "
                f"already running. Wait for one to finish, or stop one with "
                f"/agent cancel <agent-id>.[/warning]\n"
            )
            return
        console.print(f"\n[cyan]{msg}[/cyan]\n")
        return

    # /agent <name> <task>  (foreground)
    agent_name = sub
    if not rest:
        console.print(f"\n[error]Usage: /agent {agent_name} <task description>[/error]\n")
        return

    tool_name = f"agent_{agent_name.replace('-', '_')}"
    try:
        tool = cli.agent.tools.get(tool_name)
    except KeyError:
        console.print(f"\n[error]Unknown agent: {agent_name}[/error]")
        available = ", ".join(cli.agent.agent_manager.list_agents().keys()) if cli.agent.agent_manager else ""
        console.print(f"[info]Available: {available}[/info]\n")
        return

    from ..status_line import start_turn_status

    start_turn_status(cli)
    try:
        result = tool.execute(task=rest)
    finally:
        cli.current_status.stop()
        cli.current_status = None

    console.print(Markdown(result))
