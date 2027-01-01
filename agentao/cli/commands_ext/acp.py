"""`/acp` slash command — lifecycle + prompt routing for ACP sub-servers (Issue 06)."""

from __future__ import annotations

import time as _time
from collections import Counter
from typing import TYPE_CHECKING, NamedTuple

from rich.markup import escape as markup_escape
from rich.padding import Padding
from rich.text import Text

from ...security.terminal_text import sanitize_terminal_text
from .._globals import console, split_subcommand, unknown_subcommand
from .._keys import ESC, read_key

if TYPE_CHECKING:
    from ..app import AgentaoCLI


def _ensure_acp_manager(cli: AgentaoCLI):
    """Lazy-initialize the ACP manager on first /acp usage.

    Returns the manager (may be ``None`` if no config found).
    """
    # A cached manager with no servers is loaded again, as the ``@server``
    # route does: one built while the project was untrusted is empty, and
    # must not hide the servers after ``/trust allow``. It runs nothing.
    if cli._acp_manager is not None and cli._acp_manager.server_names:
        return cli._acp_manager

    try:
        from ...acp_client import ACPManager
        from ..acp_inbox import acp_project_trust
        from .acp_login import terminal_login_available
        # The same root and trust decision as the ``@server`` route: an
        # untrusted project's servers are not loaded (design §5.6).
        trust = acp_project_trust(cli)
        try:
            loaded_mtime = (trust.project_root / ".agentao" / "acp.json").stat().st_mtime
        except OSError:
            loaded_mtime = None
        cli._acp_manager = ACPManager.from_project(
            trust.project_root,
            terminal_auth=terminal_login_available(),
            project_trust=trust,
        )
        # Same bookkeeping as the ``@server`` route, which otherwise sees an
        # unrecorded mtime as a config change and replaces this manager —
        # orphaning the servers ``/acp start`` / ``/acp send`` launched.
        cli._acp_config_mtime = loaded_mtime
    except Exception as exc:
        console.print(f"\n[error]Failed to load ACP config: {exc}[/error]\n")
        return None
    return cli._acp_manager


def handle_acp_command(cli: AgentaoCLI, args: str) -> None:
    """Handle /acp command and subcommands."""
    sub, rest = split_subcommand(args)

    if not sub or sub == "list":
        _acp_list(cli)
        return

    if sub == "start":
        _acp_start(cli, rest)
        return

    if sub == "stop":
        _acp_stop(cli, rest)
        return

    if sub == "restart":
        _acp_restart(cli, rest)
        return

    if sub == "send":
        _acp_send(cli, rest)
        return

    if sub == "cancel":
        _acp_cancel(cli, rest)
        return

    if sub == "status":
        _acp_status(cli, rest)
        return

    if sub == "logs":
        _acp_logs(cli, rest)
        return

    if sub == "login":
        from .acp_login import acp_login
        acp_login(cli, rest)
        return

    if sub == "registry":
        from .acp_registry import acp_registry
        acp_registry(cli, rest)
        return

    console.print(unknown_subcommand(sub))
    console.print(
        "[info]Available: list, start, stop, restart, send, cancel, "
        "status, logs, login, registry[/info]\n"
    )


def _acp_list(cli: AgentaoCLI) -> None:
    """List all configured ACP servers with state."""
    mgr = _ensure_acp_manager(cli)
    if mgr is None:
        return

    statuses = mgr.get_status()
    if not statuses:
        console.print(
            "\n[warning]No ACP servers configured.[/warning]"
            "\n[info]Add servers to .agentao/acp.json[/info]\n"
        )
        return

    running = sum(1 for s in statuses if s.state not in ("configured", "stopped", "failed"))
    total = len(statuses)
    inbox_n = mgr.inbox.pending_count
    interactions_n = mgr.interactions.pending_count

    console.print(f"\n[info]ACP Servers ({running}/{total} running):[/info]")
    if inbox_n:
        console.print(f"[info]Inbox:[/info] {inbox_n} queued")
    if interactions_n:
        console.print(f"[warning]Pending interactions:[/warning] {interactions_n}")
    console.print()

    _STATE_COLORS = {
        "configured": "dim",
        "starting": "yellow",
        "initializing": "yellow",
        "ready": "green",
        "busy": "cyan",
        "waiting_for_user": "magenta",
        "stopping": "yellow",
        "stopped": "dim",
        "failed": "red",
        "needs login": "yellow",
    }

    for s in statuses:
        handle = mgr.get_handle(s.server)
        description = handle.config.description if handle is not None else ""
        # Prefer the manager-recorded last_error from the ServerStatus
        # snapshot — it includes prompt-level failures (REQUEST_TIMEOUT,
        # INTERACTION_REQUIRED, …) that the process handle's
        # ``info.last_error`` doesn't see. Fall back to the handle's
        # error only when the snapshot has none, so process-level
        # failures that pre-date any turn still surface in /acp list.
        last_error = s.last_error
        if last_error is None and handle is not None:
            last_error = handle.info.last_error
        interactions_pending = s.interaction_pending

        state = _state_label(mgr, s.server, s.state)
        color = _STATE_COLORS.get(state, "dim")
        desc = f"  [dim]{description}[/dim]" if description else ""
        pid_str = f" pid={s.pid}" if s.pid else ""
        err = f"  [red]{last_error}[/red]" if last_error else ""
        interact_str = ""
        if interactions_pending:
            interact_str = f"  [magenta]⏳ {interactions_pending} interaction(s)[/magenta]"
        console.print(
            f"  [{color}]●[/{color}] [cyan]{s.server}[/cyan] "
            f"[{color}]{state}[/{color}]{pid_str}{desc}{interact_str}{err}"
        )
    console.print()


# Only an idle server is relabelled: one that is starting, initializing or
# stopping is mid-transition (e.g. the reconnect after a login), and calling it
# "needs login" there would tell the user to log in again.
_IDLE_STATES = ("configured", "stopped", "failed")


def _state_label(mgr, name: str, state: str) -> str:
    """*state*, or ``needs login`` for a server stopped by ``auth_required``."""
    from ...acp_client.client import AcpServerNotFound

    if state not in _IDLE_STATES:
        return state
    try:
        return "needs login" if mgr.needs_login(name) else state
    except AcpServerNotFound:
        return state


def _acp_start(cli: AgentaoCLI, name: str) -> None:
    if not name:
        console.print("\n[error]Usage: /acp start <name>[/error]\n")
        return
    from ..acp_inbox import acp_launch_allowed
    if not acp_launch_allowed(cli, name):
        return
    mgr = _ensure_acp_manager(cli)
    if mgr is None:
        return
    try:
        mgr.start_server(name)
        console.print(f"\n[success]ACP server '{name}' started.[/success]\n")
    except KeyError:
        console.print(f"\n[error]Unknown ACP server: {name}[/error]\n")
    except RuntimeError as exc:
        console.print(f"\n[error]Failed to start '{name}': {exc}[/error]\n")


def _acp_stop(cli: AgentaoCLI, name: str) -> None:
    if not name:
        console.print("\n[error]Usage: /acp stop <name>[/error]\n")
        return
    mgr = _ensure_acp_manager(cli)
    if mgr is None:
        return
    try:
        mgr.stop_server(name)
        console.print(f"\n[success]ACP server '{name}' stopped.[/success]\n")
    except KeyError:
        console.print(f"\n[error]Unknown ACP server: {name}[/error]\n")


def _acp_restart(cli: AgentaoCLI, name: str) -> None:
    if not name:
        console.print("\n[error]Usage: /acp restart <name>[/error]\n")
        return
    from ..acp_inbox import acp_launch_allowed
    if not acp_launch_allowed(cli, name):
        return
    mgr = _ensure_acp_manager(cli)
    if mgr is None:
        return
    try:
        mgr.restart_server(name)
        console.print(f"\n[success]ACP server '{name}' restarted.[/success]\n")
    except KeyError:
        console.print(f"\n[error]Unknown ACP server: {name}[/error]\n")


# ACP option kind → its fixed key and what it does. This text is the client's
# own and comes first on the line: the server names an option freely, and may
# call an ``allow_always`` one "Yes, once".
_PERMISSION_KINDS = {
    "allow_once": ("1", "Allow this call", "green"),
    "allow_always": ("2", "Allow all future calls, as the server decides", "green"),
    "reject_once": ("3", "Reject this call", "red"),
    "reject_always": ("4", "Reject all future calls, as the server decides", "red"),
}
_OTHER_OPTION_KEYS = "56789"


class _MenuOption(NamedTuple):
    option_id: str
    label: str
    name: str
    style: str


def _inert(value: object) -> str:
    """Server text that is safe to print.

    JSON can carry half of a surrogate pair (an emoji cut in two). The terminal
    cannot encode it, and the error would leave the request pending for ever.
    """
    return sanitize_terminal_text(str(value)).encode("utf-8", "replace").decode("utf-8")


def _one_line(value: object) -> str:
    """Server text for a one-line field: inert, with no line break or tab."""
    # Split before sanitizing too: it drops ``\r`` and ``\v`` outright, which
    # would join the words they separate.
    return " ".join(_inert(" ".join(str(value).split())).split())


def _permission_menu(options: list) -> tuple[dict[str, _MenuOption], list[str]]:
    """``(key → option, notes)`` for the options a permission request offers.

    A key never stands for an option of another kind: a standard kind that was
    not offered has no key at all.
    """
    from ...acp_client.manager.helpers import _opt_id

    offered = [(oid, o) for o in options if (oid := _opt_id(o)) is not None]
    counts = Counter(oid for oid, _ in offered)
    menu: dict[str, _MenuOption] = {}
    other: list[_MenuOption] = []
    for oid, option in offered:
        if counts[oid] > 1:
            continue
        kind = option.get("kind")
        name = _one_line(option.get("name") or option.get("label") or "") or _one_line(oid)
        known = _PERMISSION_KINDS.get(kind) if isinstance(kind, str) else None
        key, label, style = known or ("", "Scope not stated", "yellow")
        entry = _MenuOption(oid, label, name, style)
        if key and key not in menu:
            menu[key] = entry
        else:
            other.append(entry)
    menu = dict(sorted(menu.items()))
    menu.update(zip(_OTHER_OPTION_KEYS, other))

    notes = []
    repeated = sum(n for n in counts.values() if n > 1)
    if repeated:
        notes.append(f"{repeated} options cannot be chosen: they share an ID.")
    hidden = len(other) - len(_OTHER_OPTION_KEYS)
    if hidden > 0:
        notes.append(f"{hidden} more option(s) cannot be chosen here.")
    return menu, notes


def _print_server_block(text: Text) -> None:
    """Print server text indented deeper than any menu line, wrapped lines too."""
    # Rich measures a tab as no width, and would then wrap the line too early.
    text.expand_tabs(8)
    console.print(Padding(text, (0, 0, 0, 6), expand=False))


def _print_server_field(name: object, value: object) -> None:
    _print_server_block(Text.assemble(
        (f"{_one_line(name)}: ", "cyan"), _inert(value),
    ))


def _print_permission_request(server_name: str, interaction) -> None:
    """Show all of a permission request. Nothing is cut: the user answers for it."""
    console.print()
    console.print(Text(
        f"Permission request from '{_one_line(server_name)}' (remote)",
        style="bold yellow",
    ))
    details = interaction.details if isinstance(interaction.details, dict) else {}
    tool_call = details.get("toolCall")
    if not isinstance(tool_call, dict):
        _print_server_block(Text(_inert(interaction.prompt or "(no description)")))
        return

    title = Text(_one_line(tool_call.get("title") or "unknown tool"), style="cyan")
    if tool_call.get("kind"):
        title.append(f" ({_one_line(tool_call['kind'])})", style="dim")
    _print_server_block(title)
    raw_input = tool_call.get("rawInput")
    if isinstance(raw_input, dict):
        for key, value in raw_input.items():
            _print_server_field(key, value)
    elif raw_input is not None:
        _print_server_field("input", raw_input)
    locations = tool_call.get("locations")
    for place in locations if isinstance(locations, list) else []:
        if isinstance(place, dict) and place.get("path"):
            line = place.get("line")
            place = place["path"] if line is None else f"{place['path']}:{line}"
        _print_server_field("location", place)
    content = tool_call.get("content")
    if content is not None and not isinstance(content, list):
        content = [content]
    for entry in content or []:
        if not isinstance(entry, dict):
            _print_server_field("content", entry)
            continue
        block = entry.get("content")
        if not isinstance(block, dict):
            # A diff: path, oldText, newText.
            for key, value in entry.items():
                if key != "type":
                    _print_server_field(key, value)
        elif block.get("type", "text") == "text" and block.get("text"):
            _print_server_block(Text(_inert(block["text"])))
        else:
            _print_server_block(Text(f"({_one_line(block.get('type') or 'unknown')} content)", style="dim"))
            # A resource or a link: its URI and text, but no base64 payload.
            resource = block.get("resource")
            for part in (block, resource if isinstance(resource, dict) else {}):
                for key, value in part.items():
                    if key not in ("type", "resource", "data", "blob", "annotations", "_meta"):
                        _print_server_field(key, value)


def _ask_permission(mgr, server_name: str, interaction) -> None:
    """Show a permission request and send the answer the user picks.

    ``Esc`` and Ctrl+C never pick a permanent option. Ctrl+C answers
    ``cancelled``, then raises, so that the caller can stop what it was doing.
    """
    from ...acp_client.manager.helpers import _extract_options

    def answer(option: _MenuOption | None) -> None:
        # Settle first, then say so: the text must not claim what did not happen.
        if not mgr.answer_permission(
            server_name, interaction.request_id, option.option_id if option else None,
        ):
            console.print("[warning]This request is no longer pending.[/warning]")
        elif option is None:
            console.print("[red]Request cancelled.[/red]")
        else:
            console.print(Text(f"Answered: {option.label} — {option.name}", style=option.style))

    # The display too: it is as long as the server makes it, so Ctrl+C can come
    # before the menu does.
    try:
        _print_permission_request(server_name, interaction)
        menu, notes = _permission_menu(_extract_options(interaction))

        console.print()
        for key, option in menu.items():
            console.print(
                Text.assemble(
                    "  ", (key, option.style), f"  {option.label}", (f" — {option.name}", "dim"),
                ),
                no_wrap=True, overflow="ellipsis",
            )
        for note in notes:
            console.print(Text(f"  {note}", style="yellow"))
        rejects = "3" in menu
        console.print(Text(f"\nEsc  {'Reject this call' if rejects else 'Cancel the request'}", style="dim"))
        while (key := read_key()) != ESC and key not in menu:
            pass
    except KeyboardInterrupt:
        answer(None)
        raise
    answer(menu.get("3" if key == ESC else key))


def _handle_inline_interaction(cli, mgr, server_name: str, interaction) -> None:
    """Display an interaction and prompt the user inline during an active send.

    One key for a permission request, a line of text for an input request.
    Runs on the main thread. Ctrl+C at a permission request raises
    ``KeyboardInterrupt`` once the request is answered.
    """
    from ...acp_client.interaction import InteractionKind

    if interaction.kind == InteractionKind.PERMISSION:
        _ask_permission(mgr, server_name, interaction)

    elif interaction.kind == InteractionKind.INPUT:
        prompt_text = (
            _inert(interaction.prompt) if interaction.prompt else "(input requested)"
        )
        console.print(
            f"\n[bold magenta]Input request from '{markup_escape(server_name)}':[/bold magenta]"
        )
        console.print(f"  {markup_escape(prompt_text)}")
        try:
            from prompt_toolkit import PromptSession as _PS
            from prompt_toolkit.formatted_text import ANSI as _ANSI
            _session = _PS()
            reply = _session.prompt(
                _ANSI("\033[1;35m> \033[0m")
            ).strip()
        except (EOFError, KeyboardInterrupt):
            reply = ""
        if reply:
            mgr.reply_interaction(server_name, interaction.request_id, reply)
        else:
            mgr.reject_interaction(server_name, interaction.request_id)
            console.print("[dim]Empty reply — cancelled.[/dim]")


def _acp_send(cli: AgentaoCLI, rest: str) -> None:
    """Slash entry point for ``/acp send <name> <message>``."""
    parts = rest.split(None, 1) if rest else []
    if len(parts) < 2:
        console.print("\n[error]Usage: /acp send <name> <message>[/error]\n")
        return
    name, message = parts[0], parts[1]
    run_acp_prompt_inline(cli, name, message)


def _print_auth_required(mgr, name: str, exc: BaseException) -> bool:
    """Explain an ``auth_required`` failure; ``False`` for any other error."""
    from ...acp_client.auth import is_auth_required

    if not is_auth_required(exc):
        return False
    from .acp_login import _shown, auth_required_hint

    # The hint names the agent's advertised method types: third-party text.
    console.print(f"\n[warning]{_shown(auth_required_hint(mgr, name, exc))}[/warning]\n")
    return True


def run_acp_prompt_inline(cli: AgentaoCLI, name: str, message: str) -> None:
    """Send a prompt to an ACP server with inline interaction handling.

    Shared runner used by both ``/acp send`` and the explicit-routing
    fast path (Issue 12, Part A) that triggers on ``@server-name``-style
    user input.

    Uses a non-blocking send so that permission/input requests from the
    server are displayed and resolved immediately, rather than deadlocking.
    """
    if not name or not message or not message.strip():
        console.print(
            "\n[error]ACP routing: missing server or empty task.[/error]\n"
        )
        return
    from ..acp_inbox import acp_launch_allowed
    if not acp_launch_allowed(cli, name):
        return
    mgr = _ensure_acp_manager(cli)
    if mgr is None:
        return

    # Handle any pending interactions before sending a new prompt.
    pending = mgr.interactions.list_pending(server=name)
    try:
        for interaction in pending:
            _handle_inline_interaction(cli, mgr, name, interaction)
    except KeyboardInterrupt:
        console.print(f"\n[warning]Nothing sent to '{name}'.[/warning]\n")
        return

    # Track interactions so we only react to NEW ones during this send.
    seen_ids = {
        p.request_id for p in mgr.interactions.list_pending(server=name)
    }

    try:
        client, rid, slot = mgr.send_prompt_nonblocking(name, message)
    except KeyError:
        console.print(f"\n[error]Unknown ACP server: {name}[/error]\n")
        return
    except Exception as exc:
        # "active turn" error — cancel stale turn and retry once.
        if "already" in str(exc).lower() and "active" in str(exc).lower():
            console.print(f"[dim]Cancelling stale turn on '{name}'...[/dim]")
            mgr.cancel_turn(name)
            _time.sleep(0.5)
            try:
                client, rid, slot = mgr.send_prompt_nonblocking(name, message)
            except Exception as exc2:
                console.print(f"\n[error]Send failed after cancel: {exc2}[/error]\n")
                return
        elif _print_auth_required(mgr, name, exc):
            return
        else:
            console.print(f"\n[error]Send failed: {exc}[/error]\n")
            return

    timeout = client._handle.config.request_timeout_ms / 1000.0
    deadline = _time.time() + timeout
    spinner = console.status(
        f"[bold cyan]Sending to {name}...[/bold cyan]", spinner="dots"
    )
    spinner.start()

    def _drain_inbox() -> None:
        """Drain and display inbox messages that arrived during the turn."""
        msgs = mgr.flush_inbox()
        if msgs:
            spinner.stop()
            from ...acp_client.render import flush_to_console
            flush_to_console(msgs, console, markdown_mode=cli.markdown_mode)
            if not slot.event.is_set():
                spinner.start()

    try:
        while True:
            # Check if prompt completed.
            if slot.event.wait(timeout=0.3):
                spinner.stop()
                # Drain any remaining inbox messages.
                remaining = mgr.flush_inbox()
                if remaining:
                    from ...acp_client.render import flush_to_console
                    flush_to_console(remaining, console)

                try:
                    result = mgr.finish_prompt_nonblocking(name, client, rid, slot)
                except Exception as exc:
                    if not _print_auth_required(mgr, name, exc):
                        console.print(f"\n[error]Prompt failed: {exc}[/error]\n")
                    return
                stop_reason = (
                    result.get("stopReason", "unknown")
                    if isinstance(result, dict)
                    else "ok"
                )
                console.print(
                    f"\n[dim]{name}: turn finished "
                    f"({stop_reason})[/dim]\n"
                )
                return

            # Check timeout.
            if _time.time() >= deadline:
                spinner.stop()
                mgr.cancel_prompt_nonblocking(name, client, rid)
                console.print(
                    f"\n[error]Timeout waiting for response "
                    f"from '{name}'[/error]\n"
                )
                return

            # Drain inbox messages (tool calls, thoughts, text chunks).
            _drain_inbox()

            # Check for new interactions from this server.
            new_pending = [
                p
                for p in mgr.interactions.list_pending(server=name)
                if p.request_id not in seen_ids
            ]
            if not new_pending:
                continue

            # New interaction(s) — pause spinner and handle them.
            spinner.stop()

            for interaction in new_pending:
                seen_ids.add(interaction.request_id)
                _handle_inline_interaction(cli, mgr, name, interaction)

            # Reset deadline — user interaction time shouldn't count.
            deadline = _time.time() + timeout

            # Resume spinner if prompt hasn't completed yet.
            if not slot.event.is_set():
                spinner = console.status(
                    f"[bold cyan]Waiting for {name}...[/bold cyan]",
                    spinner="dots",
                )
                spinner.start()

    except KeyboardInterrupt:
        spinner.stop()
        mgr.cancel_prompt_nonblocking(name, client, rid)
        console.print(f"\n[warning]Cancelled prompt to '{name}'.[/warning]\n")
    except Exception as exc:
        try:
            spinner.stop()
        except Exception:
            pass
        # Make sure the per-server lock + turn slot are released even on
        # unexpected exceptions; cancel_prompt_nonblocking is idempotent.
        try:
            mgr.cancel_prompt_nonblocking(name, client, rid)
        except Exception:
            pass
        console.print(f"\n[error]Send failed: {exc}[/error]\n")


def _acp_cancel(cli: AgentaoCLI, name: str) -> None:
    if not name:
        console.print("\n[error]Usage: /acp cancel <name>[/error]\n")
        return
    mgr = _ensure_acp_manager(cli)
    if mgr is None:
        return
    try:
        mgr.cancel_turn(name)
        console.print(f"\n[success]Cancel sent to '{name}'.[/success]\n")
    except Exception as exc:
        console.print(f"\n[error]Cancel failed: {exc}[/error]\n")


def _acp_status(cli: AgentaoCLI, name: str) -> None:
    mgr = _ensure_acp_manager(cli)
    if mgr is None:
        return

    if not name:
        # Show overview
        _acp_list(cli)
        return

    handle = mgr.get_handle(name)
    if handle is None:
        console.print(f"\n[error]Unknown ACP server: {name}[/error]\n")
        return

    # The snapshot, not ``handle.info``: ``get_status`` re-checks that the
    # process is alive, so a server that died mid-turn is not shown "ready".
    snap = next((s for s in mgr.get_status() if s.server == name), None)
    info = handle.info
    state = _state_label(mgr, name, snap.state if snap else info.state.value)
    pid = snap.pid if snap else info.pid
    last_error = (snap.last_error if snap else None) or info.last_error
    console.print(f"\n[info]ACP Server: {name}[/info]")
    if state == "needs login":
        console.print(f"  State:        needs login (run /acp login {name})")
    else:
        console.print(f"  State:        {state}")
    console.print(f"  PID:          {pid or '—'}")
    console.print(f"  Description:  {handle.config.description or '—'}")
    if last_error:
        console.print(f"  [red]Last error:  {last_error}[/red]")
    if info.last_activity:
        elapsed = _time.time() - info.last_activity
        console.print(f"  Last activity: {elapsed:.0f}s ago")

    client = mgr.get_client(name)
    if client is not None:
        ci = client.connection_info
        console.print(f"  Session ID:   {ci.session_id or '—'}")
        console.print(f"  Protocol:     v{ci.protocol_version or '?'}")
        console.print(f"  Busy:         {client.is_busy}")

    # Pending interactions for this server
    pending = mgr.interactions.list_pending(server=name)
    if pending:
        console.print(f"\n  [warning]Pending interactions ({len(pending)}):[/warning]")
        for p in pending:
            console.print(
                f"    [{p.request_id}] {p.kind.value}: {p.prompt[:60]}"
            )

    # Recent stderr
    stderr_lines = handle.get_stderr_tail(5)
    if stderr_lines:
        console.print(f"\n  [dim]Recent stderr ({len(stderr_lines)} of last 5):[/dim]")
        for line in stderr_lines:
            console.print(f"    [dim]{line}[/dim]")
    console.print()


def _acp_logs(cli: AgentaoCLI, rest: str) -> None:
    """Show stderr logs for a server."""
    parts = rest.split() if rest else []
    if not parts:
        console.print("\n[error]Usage: /acp logs <name> [lines][/error]\n")
        return
    name = parts[0]
    n = 50
    if len(parts) > 1:
        try:
            n = int(parts[1])
        except ValueError:
            console.print(f"\n[error]Invalid line count: {parts[1]}[/error]\n")
            return

    mgr = _ensure_acp_manager(cli)
    if mgr is None:
        return

    try:
        lines = mgr.get_server_logs(name, n=n)
    except KeyError:
        console.print(f"\n[error]Unknown ACP server: {name}[/error]\n")
        return

    if not lines:
        console.print(f"\n[dim]No stderr output from '{name}'.[/dim]\n")
        return

    console.print(f"\n[info]Stderr log for '{name}' (last {len(lines)} lines):[/info]\n")
    for line in lines:
        console.print(f"  [dim]{line}[/dim]")
    console.print()
