"""``/new`` and ``/clear`` — end the current session and start a fresh one.

Two names for one command. It resets the conversation and touches no stored
memory: not the long-term files, not the session summaries. Only ``/memory
clear`` deletes those (design ``file-based-memory.md`` §4.6).
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from ...permissions import PermissionMode
from .._globals import console
from .._utils import refuse_arguments
from ..plan_mode import in_plan_mode, leave_plan_mode

if TYPE_CHECKING:
    from ..app import AgentaoCLI


def _reset_session(cli: AgentaoCLI) -> int:
    """Close the current session and open a new one.

    Returns the number of background agents still pending or running, now
    detached from the conversation: they finish, but report only through
    ``/agents``.

    Order matters: ``on_session_end`` must run against the *old* session id
    (it saves the transcript), and ``on_session_start`` must run after the
    permission mode is reset so the new session records the mode it
    actually starts in.
    """
    # Upstream's vocabulary has no value of its own for `/new` — `clear` is the
    # nearest true one, on both events. Stated here rather than left to the
    # reader: the default (`other` / `startup`) would report a *named* cause as
    # an unnamed one. See ``docs/design/session-lifecycle-source-vs-codex.md`` §6.1.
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
    if in_plan_mode(cli):
        leave_plan_mode(cli)
    cli._plan_session.reset()

    cli.agent.clear_history()
    # Counted at the cutoff itself: every task in flight *now* finishes
    # silently, including one that settles while SessionStart hooks run below.
    # ``getattr`` because ``bg_store`` is not in the agent-factory contract
    # (``app.py::_REQUIRED_AGENT_ATTRS``) — a runtime without it must not fail
    # here, after the session has already been reset.
    bg_store = getattr(cli.agent, "bg_store", None)
    detached_agents = 0 if bg_store is None else bg_store.count_in_flight()

    cli._staged_images = []
    cli.last_response = None
    cli._cached_ctx_pct = 0.0
    # Its own cause, so ``/permission`` says "session reset" rather than
    # ``/mode`` (#668). Recorded even when the mode was already workspace-write.
    cli._apply_mode(PermissionMode.WORKSPACE_WRITE, cause="cli-reset")
    cli.on_session_start(source="clear")
    return detached_agents


def _print_detached(count: int) -> None:
    """Report the background agents that outlived the reset."""
    if not count:
        return
    console.print(
        f"[warning]{count} background agent(s) still running from the previous "
        f"session. They will not report into this one — check /agents --all once they finish.[/warning]"
    )


def handle_reset_command(cli: AgentaoCLI, args: str = "") -> None:
    """Handle /new and /clear — reset the session, keep all memory."""
    # ``/clear all`` is a documented alias (``help_text.py``).
    if refuse_arguments(args, "/new and /clear take no arguments; the session "
                              "was not reset.", allowed=("all",)):
        return
    from .trust import confirm_session_switch
    if not confirm_session_switch(cli):
        return
    detached_agents = _reset_session(cli)
    console.print(
        "\n[success]New session started. Long-term memory and session summaries "
        "are kept; /memory clear clears them.[/success]"
    )
    _print_detached(detached_agents)
    console.print("[info]Permission mode reset to workspace-write.[/info]\n")
