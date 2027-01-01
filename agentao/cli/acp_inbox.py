"""ACP explicit routing + inbox/interaction flushing for the CLI.

Split out from ``app.py`` to keep the CLI class slim. All functions take
the ``AgentaoCLI`` instance as their first argument and mutate its
``_acp_manager`` / ``_acp_load_error_shown`` / ``_acp_config_mtime``
state in place.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from ._globals import console

if TYPE_CHECKING:
    from ..trust import TrustDecision
    from .app import AgentaoCLI


# The routing shapes: ``@…`` or a Chinese ``让/请 …`` verb. These are very
# unlikely to be ordinary prose, so when the ACP manager can't load we still
# consume the turn to avoid silently re-routing the user's delegation intent
# to the main agent.
#
# The colon shapes (``name: task``, ``name：task``) never route: they are
# common in prose (``Note: …``), so a server named like a word would take
# ordinary messages, and every ACP server is a project's (``acp.json`` has no
# user-side file), which a repository names (docs/design/project-trust-gate.md
# §5.6).
# ``\S`` keeps the filter agnostic to non-ASCII / punctuated names
# like ``@设计师`` or ``qa.bot:`` — the router does strict matching
# against the configured name set.
# The ``让/请`` arms require at least one whitespace separator so
# ordinary Chinese prose (``请问这个报错怎么修复``, ``让我看看日志``)
# is not misclassified as ACP delegation.
_ACP_ROUTE_SHAPE_HIGH_CONF_RE = re.compile(
    r"^\s*(?:@\S|让\s+\S|请\s+\S)"
)


def acp_project_trust(cli: "AgentaoCLI") -> "TrustDecision":
    """The trust decision for a (re)load of the project's ``acp.json``.

    Asked again on every reload (design §4): the session's own grant or
    refusal (``--trust-project``, "this session only") stands; otherwise the
    user's record is read again, so a revocation stops new loads and an
    ``acp.json`` added mid-session is gated like one present at start.
    """
    from ..trust import TrustDecision, decide, redecide, resolve_project_root

    session = getattr(getattr(cli, "agent", None), "project_trust", None)
    if isinstance(session, TrustDecision):
        return redecide(session)
    return decide(resolve_project_root(Path.cwd()))


def try_acp_explicit_route(cli: "AgentaoCLI", user_input: str) -> bool:
    """Dispatch explicit ``@server`` / ``让 server`` / ``请 server`` prefixes to ACP.

    Returns ``True`` if the input was consumed by ACP routing (caller
    must skip the normal agent.chat path).  Returns ``False`` to fall
    through to the normal agent path.

    Failure handling:
      - If the input does not match a route shape (the colon shapes
        never do), returns ``False`` without touching the ACP manager.
      - If the ACP manager fails to load (e.g. malformed
        ``.agentao/acp.json``), the error is surfaced and the turn is
        **consumed**, so the user's delegation intent never silently falls
        through to the main agent.
      - The load is retried on every call, so fixing the config
        mid-session recovers routing without a CLI restart. Each load asks
        the project trust decision again (:func:`acp_project_trust`); an
        untrusted project's servers are withheld, and a message addressed
        to one says so instead of reaching the main agent.
    """
    if not user_input:
        return False
    if not _ACP_ROUTE_SHAPE_HIGH_CONF_RE.match(user_input):
        return False

    # (Re)load when:
    #   - no manager yet, or
    #   - cached manager has zero servers (so creating the config
    #     mid-session is picked up), or
    #   - the on-disk ``.agentao/acp.json`` mtime changed since the
    #     last successful load (so adding / renaming servers
    #     mid-session is picked up as well).
    # The trust decision is asked first and on its own: a revocation does not
    # change ``acp.json``, so it must not wait for a reload to take effect. A
    # manager loaded while the project was trusted keeps the servers it runs
    # (``/acp stop`` still reaches them), but nothing is dispatched to them.
    trust = acp_project_trust(cli)
    if not trust.trusted:
        return _report_withheld(trust, user_input, cli)
    cfg_path = trust.project_root / ".agentao" / "acp.json"
    try:
        disk_mtime: Optional[float] = cfg_path.stat().st_mtime
    except OSError:
        disk_mtime = None
    mtime_changed = (
        disk_mtime is not None
        and disk_mtime != cli._acp_config_mtime
    )
    needs_load = (
        cli._acp_manager is None
        or not cli._acp_manager.server_names
        or mtime_changed
    )
    if needs_load:
        try:
            from ..acp_client import ACPManager
            from .commands_ext.acp_login import terminal_login_available
            cli._acp_manager = ACPManager.from_project(
                trust.project_root,
                terminal_auth=terminal_login_available(),
                project_trust=trust,
            )
            cli._acp_config_mtime = disk_mtime
            cli._acp_load_error_shown = False
        except Exception as exc:
            if not cli._acp_load_error_shown:
                cli._acp_load_error_shown = True
                console.print(
                    f"\n[error]ACP routing: failed to load "
                    f".agentao/acp.json: {exc}[/error]"
                )
                console.print(
                    "[dim]Fix the config and continue, or remove the "
                    "routing prefix to send this as a normal "
                    "message.[/dim]\n"
                )
            return True

    from ..acp_client.router import detect_explicit_route

    mgr = cli._acp_manager
    names = mgr.server_names if mgr is not None else []
    route = detect_explicit_route(user_input, names) if names else None
    if route is None or route.syntax == "colon":
        return False

    if not route.task:
        console.print(
            f"\n[warning]ACP route detected → {route.server}, but no task "
            f"text was provided.[/warning]"
        )
        console.print(
            "[dim]Add a task after the server name, e.g. "
            f"'@{route.server} review the latest diff'.[/dim]\n"
        )
        return True

    console.print(
        f"\n[bold cyan]ACP Delegation → {route.server}[/bold cyan] "
        f"[dim]({route.syntax})[/dim]"
    )
    from .commands_ext import run_acp_prompt_inline
    run_acp_prompt_inline(cli, route.server, route.task)
    return True


def report_withheld_server(trust: "TrustDecision", server: str) -> None:
    """Say that *server* is withheld because the project is not trusted."""
    from rich.markup import escape

    console.print(
        f"\n[warning]ACP server '{escape(server)}' is withheld: the project "
        f"{escape(str(trust.project_root))} is not trusted, so its acp.json servers "
        "are not started or sent tasks.[/warning]"
    )
    console.print("[dim]Trust the project to use its ACP servers.[/dim]\n")


def acp_launch_allowed(cli: "AgentaoCLI", server: str) -> bool:
    """Whether a new start, restart, login or task for *server* may go ahead.

    Asked at the moment of the action, never from a cached manager: a
    revocation leaves ``acp.json`` unchanged. Stopping, cancelling and
    reading status stay allowed, so servers started before the revocation
    can still be ended.
    """
    trust = acp_project_trust(cli)
    if trust.trusted:
        return True
    report_withheld_server(trust, server)
    return False


def _report_withheld(trust: "TrustDecision", user_input: str, cli: "AgentaoCLI") -> bool:
    """Consume a message addressed to a withheld project server, saying why.

    The names are those in ``acp.json`` plus any a manager loaded earlier in
    the session still holds, so a server started before a revocation is
    refused too rather than handed to the main agent.
    """
    from ..acp_client.config import project_server_names
    from ..acp_client.router import detect_explicit_route

    withheld = set(project_server_names(trust.project_root))
    mgr = getattr(cli, "_acp_manager", None)
    if mgr is not None:
        withheld.update(mgr.server_names)
    route = detect_explicit_route(user_input, sorted(withheld)) if withheld else None
    if route is None or route.syntax == "colon":
        return False
    report_withheld_server(trust, route.server)
    return True


def flush_acp_inbox(cli: "AgentaoCLI") -> bool:
    """Drain and render ACP inbox messages at a safe idle point.

    Called before the input prompt, after slash command dispatch, and
    after the agent response is printed.  No-op when no ACP manager
    is configured.

    After rendering queued messages, checks for pending interactions
    (permission / input requests from ACP servers) and prints an
    actionable summary so the user knows how to respond.

    Returns ``True`` when the user pressed Ctrl+C at a permission request. At
    an idle prompt there is nothing to stop, but a ``/goal`` run must pause.
    """
    interrupted = False
    if cli._acp_manager is None:
        return interrupted
    messages = cli._acp_manager.flush_inbox()
    if messages:
        from ..acp_client.render import flush_to_console
        flush_to_console(messages, console, markdown_mode=cli.markdown_mode)

    pending = cli._acp_manager.interactions.list_pending()
    if pending:
        from .commands_ext import _handle_inline_interaction
        for interaction in pending:
            try:
                _handle_inline_interaction(
                    cli, cli._acp_manager, interaction.server, interaction
                )
            except KeyboardInterrupt:
                # Answered ``cancelled``. Go on to the next request, and let
                # the caller decide what else to stop.
                interrupted = True
    return interrupted
