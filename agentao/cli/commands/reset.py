"""``/clear`` and ``/new`` — end the current session and start a fresh one.

The two differ in exactly one respect: ``/clear`` also deletes the project's
session summaries, ``/new`` keeps them. Neither touches the long-term memory
files; only ``/memory clear`` does (design ``file-based-memory.md`` §4.6). They
were previously two inline blocks in ``run_loop`` whose reset sequences were
byte-identical apart from that pair of calls — so any future change to
what "reset" means had to be made twice, correctly, to keep them in step.
One implementation, one flag.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from ...permissions import PermissionMode
from .._globals import console, logger
from .._utils import refuse_arguments

if TYPE_CHECKING:
    from ..app import AgentaoCLI


@dataclass(frozen=True)
class _ResetOutcome:
    # Whether the session summaries were confirmed deleted (``/clear`` only).
    summaries_cleared: bool
    # Background agents still pending or running, now detached from the
    # conversation: they finish, but report only through ``/agents``.
    detached_agents: int


def _clear_summaries(cli: AgentaoCLI) -> bool:
    """Delete the project's session summaries. True only when confirmed.

    Never raises: ``/clear`` calls this mid-reset, and a raise there would
    abandon the reset after the history is gone but before the permission mode
    is restored. The answer is compared with ``True``: a custom runtime's
    manager may answer with something else.
    """
    try:
        return cli.agent.memory_manager.clear_all_session_summaries() is True
    except Exception:
        logger.warning("clearing session summaries failed", exc_info=True)
        return False


def _reset_session(cli: AgentaoCLI, *, clear_summaries: bool) -> _ResetOutcome:
    """Close the current session and open a new one.

    Order matters: ``on_session_end`` must run against the *old* session id
    (it saves the transcript), and ``on_session_start`` must run after the
    permission mode is reset so the new session records the mode it
    actually starts in.
    """
    # Both `/clear` and `/new` reach this one path, and upstream's vocabulary
    # has no value of its own for `/new` — `clear` is the nearest true one for
    # each, on both events. Stated here rather than left to the reader: the
    # default (`other` / `startup`) would report a *named* cause as an unnamed
    # one. See ``docs/design/session-lifecycle-source-vs-codex.md`` §6.1.
    cli.on_session_end(reason="clear")
    # The hook one-shot diagnostic registry is keyed by session id, and the old
    # id is about to go out of scope for good. Dropping its bucket here is what
    # keeps ``_diagnostics``'s stated lifetime honest — without it the entries
    # accumulate for the life of the process under a key nothing can reach.
    try:
        from ...plugins.hooks._diagnostics import clear_session
        clear_session(cli.current_session_id)
    except Exception:  # pragma: no cover - never block a reset
        pass
    cli.current_session_id = None
    if cli._plan_session.is_active:
        cli._plan_controller.exit_plan_mode()

    cli.agent.clear_history()
    # Counted at the cutoff itself: every task in flight *now* finishes
    # silently, including one that settles while SessionStart hooks run below.
    # ``getattr`` because ``bg_store`` is not in the agent-factory contract
    # (``app.py::_REQUIRED_AGENT_ATTRS``) — a runtime without it must not fail
    # here, after the session has already been reset.
    bg_store = getattr(cli.agent, "bg_store", None)
    detached_agents = 0 if bg_store is None else bg_store.count_in_flight()
    summaries_cleared = clear_summaries and _clear_summaries(cli)

    cli._staged_images = []
    cli.last_response = None
    cli._cached_ctx_pct = 0.0
    # Its own cause, so ``/permission`` says "session reset" rather than
    # ``/mode`` (#668). Recorded even when the mode was already workspace-write.
    cli._apply_mode(PermissionMode.WORKSPACE_WRITE, cause="cli-reset")
    cli.on_session_start(source="clear")
    return _ResetOutcome(
        summaries_cleared=summaries_cleared,
        detached_agents=detached_agents,
    )


def _print_detached(count: int) -> None:
    """Report the background agents that outlived the reset."""
    if not count:
        return
    console.print(
        f"[warning]{count} background agent(s) still running from the previous "
        f"session. They will not report into this one — check /agents --all once they finish.[/warning]"
    )


def handle_clear_command(cli: AgentaoCLI, args: str = "") -> None:
    """Handle /clear — reset the session and delete the session summaries."""
    # ``/clear all`` is a documented alias (``help_text.py``).
    if refuse_arguments(args, "/clear takes no arguments; nothing was cleared. To reset "
                              "the session and keep its summaries, use /new.", allowed=("all",)):
        return
    from .trust import confirm_session_switch
    if not confirm_session_switch(cli):
        return
    outcome = _reset_session(cli, clear_summaries=True)
    if not outcome.summaries_cleared:
        console.print(
            "\n[error]Session reset, but the session summaries could not be "
            "cleared. They may still reach the next prompt. See agentao.log.[/error]"
        )
    else:
        console.print(
            "\n[success]Session and session summaries cleared. Long-term memory "
            "is kept; /memory clear clears it.[/success]"
        )
    _print_detached(outcome.detached_agents)
    console.print("[info]Permission mode reset to workspace-write.[/info]\n")


def handle_new_command(cli: AgentaoCLI, args: str = "") -> None:
    """Handle /new — reset the session, keep all memory."""
    if refuse_arguments(args, "/new takes no arguments; the session was not reset."):
        return
    from .trust import confirm_session_switch
    if not confirm_session_switch(cli):
        return
    outcome = _reset_session(cli, clear_summaries=False)
    console.print(
        "\n[success]New session started. Long-term memory and earlier "
        "session summaries preserved.[/success]"
    )
    _print_detached(outcome.detached_agents)
    console.print("[info]Permission mode reset to workspace-write.[/info]\n")
