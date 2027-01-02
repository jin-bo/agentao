"""`/agent` slash command — list, status, dashboard, cancel, bg-launch agents."""

from __future__ import annotations

from typing import TYPE_CHECKING

from rich.console import Group
from rich.markdown import Markdown
from rich.table import Table
from rich.text import Text

from ...agents.bg_store import BackgroundCapacityError
from .._globals import console, inert, plain_text, split_subcommand
from ..bg_tasks import ACTIVE, count_states, in_display_order, task_state, task_time
from ..list_picker import one_line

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


#: Columns from which ``/agents`` also shows the agent's name, and the notes.
_AGENT_COLUMN_WIDTH = 80
_NOTES_COLUMN_WIDTH = 110


def _notes(t: dict) -> str:
    """Why it stopped, or what it used: turns, tool calls and tokens."""
    if t.get("incomplete_reason") or t.get("error"):
        return one_line(t.get("incomplete_reason") or t["error"])
    if not t.get("turns"):
        return ""
    tok = t.get("tokens", 0)
    tok_s = f"~{tok // 1000}k" if tok >= 1000 else str(tok)
    return f"{t['turns']}t {t.get('tool_calls', 0)}c {tok_s}"


def _dashboard(tasks: list, width: int) -> Group:
    """One row for each task. The id, state and task come first in any width."""
    active = any(t["status"] in ACTIVE for t in tasks)
    table = Table(box=None, show_header=False, padding=(0, 2, 0, 0), expand=True)
    table.add_column(style="cyan", no_wrap=True)
    table.add_column(no_wrap=True)
    table.add_column(no_wrap=True, justify="right")
    table.add_column(no_wrap=True, overflow="ellipsis", ratio=1)
    with_agent = width >= _AGENT_COLUMN_WIDTH
    with_notes = width >= _NOTES_COLUMN_WIDTH
    if with_agent:
        table.add_column(style="dim", no_wrap=True, overflow="ellipsis", max_width=24)
    if with_notes:
        table.add_column(style="dim", no_wrap=True, overflow="ellipsis", max_width=30)
    for t in in_display_order(tasks):
        state = task_state(t)
        row = [
            Text(one_line(t["id"])), Text(f"{state.mark} {state.label}", style=state.style),
            Text(task_time(t)), Text(one_line(t.get("task"))),
        ]
        if with_agent:
            row.append(Text(one_line(t["agent_name"])))
        if with_notes:
            row.append(Text(_notes(t)))
        table.add_row(*row)
    hint = ("Ctrl+C back · " if active else "") + "/agent status <id> · /agent cancel <id>"
    # The hint is above the rows: a short terminal cuts off the end.
    return Group(
        Text("Background agents · ", style="bold", no_wrap=True, overflow="ellipsis")
        .append_text(count_states(tasks)),
        Text(hint, style="dim", no_wrap=True, overflow="ellipsis"), Text(), table,
    )


def _show_agents_dashboard(cli: AgentaoCLI, *, show_all: bool = False) -> None:
    """Show the background agents, and refresh while any of them is active.

    This conversation's and any still running by default; ``show_all`` adds
    earlier conversations and earlier runs (``BackgroundTaskStore.list``).
    """
    import time as _time
    from rich.live import Live

    bg_store = cli.agent.bg_store
    if bg_store is None:
        console.print(
            "\n[warning]Background agents are disabled in this runtime "
            "(bg_store=None).[/warning]\n"
        )
        return

    def _tasks() -> list:
        return bg_store.list() if show_all else bg_store.list_current()

    tasks = _tasks()
    if not tasks:
        _print_no_agents(show_all)
        return
    console.print()
    if not any(t["status"] in ACTIVE for t in tasks):
        console.print(_dashboard(tasks, console.width))
        console.print()
        return
    try:
        # While it is live, Rich cuts the list at the height of the terminal;
        # the last frame stays whole.
        with Live(_dashboard(tasks, console.width), console=console, refresh_per_second=2) as live:
            while any(t["status"] in ACTIVE for t in tasks):
                _time.sleep(0.5)
                tasks = _tasks()
                live.update(_dashboard(tasks, console.width))
    except KeyboardInterrupt:
        pass
    console.print()


def handle_agent_command(cli: AgentaoCLI, args: str) -> None:
    """Handle /agent command."""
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
            console.print(Text.assemble(
                "  ", (one_line(name), "cyan"), "  ", (one_line(desc), "dim")))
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
            for t in in_display_order(tasks):
                state = task_state(t)
                console.print(Text.assemble(
                    (f"  {state.mark} {state.label:<10}", state.style),
                    (f"  {one_line(t['id'])}", "cyan"),
                    (f"  {one_line(t['agent_name'])}", "bold"),
                    f"  ({task_time(t) or 'not started'})" if t["status"] != "pending" else "",
                    (f"  {one_line(t['task'])}", "dim"),
                ))
            console.print()
        else:
            rec = bg_store.get(agent_id)
            if rec is None:
                console.print(plain_text(f"\nNo background agent with ID: {agent_id}\n", "error"))
                return
            status = rec["status"]
            state = task_state(rec)
            console.print(Text.assemble(
                ("\nAgent: ", "info"), (one_line(rec["agent_name"]), "bold"),
                "  ID: ", (one_line(agent_id), "cyan"),
            ))
            console.print(Text.assemble(("Status: ", "info"), (state.label, state.style)))
            console.print(Text.assemble(("Task:   ", "info"), one_line(rec["task"])))
            if rec.get("finished_at") and rec.get("started_at"):
                elapsed = rec["finished_at"] - rec["started_at"]
                console.print(f"[info]Time:[/info]   {elapsed:.1f}s")
            elif status == "cancelled" and rec.get("finished_at") and rec.get("started_at") is None:
                console.print("[info]Time:[/info]   cancelled before start")
            elif rec.get("started_at") is None:
                console.print("[info]Time:[/info]   not started yet")
            if status == "completed" and rec.get("result"):
                console.print("\n[info]Result:[/info]")
                console.print(Markdown(inert(rec["result"])))
            elif status == "failed" and rec.get("incomplete_reason"):
                # Stopped short, but it ran and produced work. Show the
                # reason *and* the output: an agent that spent 40 minutes
                # before exhausting its budget still did 40 minutes of work,
                # and this is the only surface that can hand it back.
                console.print(Text.assemble(
                    ("\nDid not finish: ", "warning"),
                    inert(rec.get("error") or rec["incomplete_reason"]),
                ))
                if rec.get("result"):
                    console.print("\n[info]Run record:[/info]")
                    console.print(Markdown(inert(rec["result"])))
            elif status == "failed" and rec.get("error"):
                console.print(Text.assemble(("\nError: ", "error"), inert(rec["error"])))
            elif status == "cancelled":
                # The same regression as the ``failed`` + ``incomplete_reason``
                # branch above, one status over: since #244 a run cancelled
                # *while running* keeps its result and its counters, and this
                # is the only surface that can hand them back. A task cancelled
                # before it started has no result and reads as it always did.
                console.print("\n[dim]Agent was cancelled.[/dim]")
                if rec.get("result"):
                    console.print("\n[info]Result so far:[/info]")
                    console.print(Markdown(inert(rec["result"])))
            console.print()
        return

    if sub == "cancel":
        agent_id = rest.strip()
        if not agent_id:
            console.print("\n[error]Usage: /agent cancel <agent-id>[/error]\n")
            return
        msg = bg_store.cancel(agent_id)
        console.print(plain_text(f"\n{msg}\n"))
        return

    if sub == "delete":
        agent_id = rest.strip()
        if not agent_id:
            console.print("\n[error]Usage: /agent delete <agent-id>[/error]\n")
            return
        msg = bg_store.delete(agent_id)
        console.print(plain_text(f"\n{msg}\n"))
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
            console.print(plain_text(f"\nUnknown agent: {agent_name}\n", "error"))
            return
        try:
            # ``bg_tasks.watch_launches`` prints the receipt; the text that
            # comes back is written for the model.
            tool.execute(task=task, run_in_background=True)
        except BackgroundCapacityError as exc:
            # The exception's own text is written for the model; this one
            # names what the user can do from here.
            console.print(
                f"\n[warning]Not started: {exc.limit} background agents are "
                f"already running. Wait for one to finish, or stop one with "
                f"/agent cancel <agent-id>.[/warning]\n"
            )
        return

    # /agent <name> <task>  (foreground)
    agent_name = sub
    if not rest:
        console.print(plain_text(f"\nUsage: /agent {agent_name} <task description>\n", "error"))
        return

    tool_name = f"agent_{agent_name.replace('-', '_')}"
    try:
        tool = cli.agent.tools.get(tool_name)
    except KeyError:
        console.print(plain_text(f"\nUnknown agent: {agent_name}", "error"))
        available = ", ".join(cli.agent.agent_manager.list_agents().keys()) if cli.agent.agent_manager else ""
        console.print(plain_text(f"Available: {available}\n", "info"))
        return

    from ..status_line import start_turn_status

    start_turn_status(cli)
    try:
        result = tool.execute(task=rest)
    finally:
        cli.current_status.stop()
        cli.current_status = None

    console.print(Markdown(inert(result)))
