"""`/memory` slash command — show, import and clear the project's memory."""

from __future__ import annotations

from typing import TYPE_CHECKING

from rich.markup import escape as markup_escape
from rich.prompt import Confirm

from ...memory.models import MemoryWipeResult
from ...security.terminal_text import sanitize_terminal_text
from .._globals import console, logger, unknown_subcommand
from .._utils import refuse_arguments

if TYPE_CHECKING:
    from ..app import AgentaoCLI


def _safe(text: str) -> str:
    """File and summary text is model-written: no control bytes, no markup."""
    return markup_escape(sanitize_terminal_text(text))


def show_memories(cli: AgentaoCLI, subcommand: str = "", arg: str = "") -> None:
    """Handle ``/memory [clear|import|session]``."""
    if subcommand == "":
        _show_files(cli)
    elif subcommand == "session":
        _show_session(cli)
    elif subcommand == "clear":
        if not refuse_arguments(arg, "/memory clear takes no arguments; nothing was cleared."):
            _clear(cli)
    elif subcommand == "import":
        if not refuse_arguments(
            arg, "/memory import takes only `project`; nothing was imported.", allowed=("project",),
        ):
            _import(cli, project=bool(arg.strip()))
    else:
        console.print(unknown_subcommand(subcommand))
        console.print("[info]Available subcommands: clear, import, session[/info]\n")


def _show_files(cli: AgentaoCLI) -> None:
    files = getattr(cli.agent, "memory_files", None)
    if files is None:
        console.print("\n[warning]Long-term memory is off for this agent.[/warning]\n")
        return
    shown = {f.path: f for f in files.read()}
    console.print("\n[info]Memory files[/info]")
    for path, state in files.describe():
        console.print(f"\n[cyan]{_safe(str(path))}[/cyan] [dim]({_safe(state)})[/dim]")
        entry = shown.get(path)
        if entry is None or entry.symlink:
            continue
        if entry.text.strip():
            console.print(_safe(entry.text.rstrip()))
        if entry.truncated:
            console.print(
                "[warning]Only the start of this file is shown here and to the "
                "model. Shorten it, or ask the agent to consolidate it.[/warning]"
            )
    console.print(
        "\n[dim]Edit the files directly, or ask the agent to. Use /memory import for "
        "0.5.x long-term facts. Old session summaries stay in SQLite.[/dim]\n"
    )


def _import(cli: AgentaoCLI, *, project: bool) -> None:
    from ...memory.migration import import_legacy_stores
    from ..memory_import import result_lines

    files = getattr(cli.agent, "memory_files", None)
    if files is None:
        console.print("\n[warning]Long-term memory is off for this agent; nothing was imported.[/warning]\n")
        return
    if not files.local:
        # The import writes to the local disk, not where this agent reads.
        console.print(
            "\n[warning]This agent keeps its memory files in the host's own "
            "filesystem; nothing was imported.[/warning]\n"
        )
        return
    results = import_legacy_stores(files, cli.agent.working_directory, project=project)
    console.print()
    for line in result_lines(results):
        console.print(markup_escape(line))
    console.print()


def _show_session(cli: AgentaoCLI) -> None:
    summaries = cli.agent.memory_manager.get_recent_session_summaries(limit=10)
    if not summaries:
        console.print("\n[warning]No active session summary.[/warning]\n")
        return
    combined = "\n\n---\n\n".join(s.summary_text for s in reversed(summaries))
    console.print(
        f"\n[info]Session Memory ({len(combined)} chars, {len(summaries)} summaries):[/info]\n"
    )
    console.print(_safe(combined[-2000:]))


def _clear(cli: AgentaoCLI) -> None:
    files = getattr(cli.agent, "memory_files", None)
    console.print("\n[warning]This will permanently clear:[/warning]")
    for path in files.paths() if files is not None else ():
        console.print(f"  • {_safe(str(path))}")
    console.print("  • the session summaries of every session in this project")
    if not Confirm.ask("[warning]Clear them? This cannot be undone.[/warning]", default=False):
        console.print("\n[info]Cancelled.[/info]\n")
        return
    result = None
    try:
        result = cli.agent.clear_memory()
    except Exception:
        logger.warning("agent.clear_memory failed", exc_info=True)
    # Checked by type, not by attribute: a custom runtime may lack the method
    # or answer with something else, and that must not print as a success.
    if not isinstance(result, MemoryWipeResult):
        console.print(
            "\n[error]This agent could not confirm that its memory was cleared. "
            "See agentao.log.[/error]\n"
        )
        return
    try:
        from agentao.transport import AgentEvent, EventType

        cli.agent.transport.emit(AgentEvent(EventType.MEMORY_CLEARED, {
            "files_cleared": list(result.files_cleared),
            "session_summaries_cleared": result.session_summaries_cleared,
            "not_cleared": list(result.not_cleared),
            "cause": "cli",
        }))
    except Exception:
        pass
    done = [_safe(p) for p in result.files_cleared]
    if result.session_summaries_cleared:
        done.append("session summaries")
    if done:
        console.print(f"\n[success]Cleared: {', '.join(done)}.[/success]")
    if not result.ok:
        console.print(
            f"\n[error]Could not confirm as cleared: "
            f"{', '.join(_safe(p) for p in result.not_cleared)}. "
            f"See agentao.log.[/error]"
        )
    console.print()
