"""``/todos`` and ``/plan`` slash commands.

They share no state with the runtime config commands and stay together
because users think of them together.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from rich.text import Text

from ...permissions import PermissionMode
from .._globals import console, plain_text
from ..plan_mode import enter_plan_mode, in_plan_mode, leave_plan_mode

if TYPE_CHECKING:
    from ..app import AgentaoCLI


def handle_todos_command(cli: AgentaoCLI, args: str = "") -> None:
    """Display the current task list."""
    todos = cli.agent.todo_tool.get_todos()
    if not todos:
        console.print(
            "\n[info]No tasks.[/info] [dim]The LLM will create tasks automatically "
            "when handling complex multi-step requests.[/dim]\n"
        )
        return

    print_todos(todos)


#: ``todo_write`` shows a list up to this long whole.
_BRIEF_TODOS = 10


def print_todos(todos: list, *, brief: bool = False) -> None:
    """Print the task list; ``brief`` shows only the work in progress of a long one."""
    if not todos:
        return
    done = sum(1 for t in todos if t["status"] == "completed")
    console.print(f"\n[info]Task List ({done}/{len(todos)} completed):[/info]\n")
    shown = todos
    if brief and len(todos) > _BRIEF_TODOS:
        shown = [t for t in todos if t["status"] == "in_progress"][:_BRIEF_TODOS]
    _icons = {"pending": "○", "in_progress": "◉", "completed": "✓"}
    _colors = {"pending": "white", "in_progress": "yellow", "completed": "green"}
    for todo in shown:
        status = todo["status"]
        icon = _icons.get(status, "○")
        color = _colors.get(status, "white")
        console.print(Text.assemble(
            "  ", (icon, color), " ", plain_text(todo["content"]), " ", (str(status), "dim"),
        ))
    if shown is not todos:
        console.print("  [dim]/todos shows the whole list[/dim]")
    console.print()


# What each mode allows, for the line that says which one ``/plan`` restored.
_MODE_SUMMARIES = {
    PermissionMode.READ_ONLY: "file writes and shell commands denied",
    PermissionMode.WORKSPACE_WRITE: "file writes allowed",
    PermissionMode.FULL_ACCESS: "every tool runs without asking",
}

# Removed with the plan drafts in 0.6.1. Named so that an old habit gets an
# explanation instead of a usage line.
_REMOVED_SUBCOMMANDS = frozenset({"show", "implement", "clear", "history"})


def handle_plan_command(cli: AgentaoCLI, args: str) -> None:
    """``/plan``: turn plan mode on or off. Any argument changes nothing."""
    args = args.strip()

    if args:
        if args in _REMOVED_SUBCOMMANDS:
            console.print(
                f"\n[warning]/plan {args} was removed in 0.6.1. "
                "The permission mode did not change.[/warning]"
            )
            if args in ("show", "history"):
                console.print(
                    "[dim]Plans that an older version saved are still in "
                    ".agentao/plan.md and .agentao/plan-history/.[/dim]"
                )
        else:
            console.print(
                "\n[warning]Usage: /plan (it takes no argument). "
                "The permission mode did not change.[/warning]"
            )
        console.print(
            "[dim]Plan mode is ON. /plan leaves it.[/dim]\n" if in_plan_mode(cli)
            else "[dim]Plan mode is OFF. /plan turns it on.[/dim]\n"
        )
        return

    if not in_plan_mode(cli):
        enter_plan_mode(cli)
        console.print(
            "\n[bold magenta]Plan mode ON[/bold magenta]  "
            "[dim](the LLM researches and proposes; file writes are denied)[/dim]"
        )
        console.print(
            "[dim]Ask what to plan. /plan again leaves plan mode and restores "
            f"{cli.current_mode.value}.[/dim]\n"
        )
        return

    restored = leave_plan_mode(cli)
    console.print(
        f"\n[bold green]Plan mode OFF.[/bold green] Permission mode: "
        f"[bold]{restored.value}[/bold] ({_MODE_SUMMARIES[restored]})"
    )
    if cli.allow_all_tools:
        console.print(
            '[warning]Your "allow all tools during this session" answer is in '
            "force again: a call that would ask runs without asking. /mode "
            f"{restored.value} ends it.[/warning]"
        )
    console.print()
