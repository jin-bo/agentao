"""Transport protocol callback implementations for AgentaoCLI."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from rich.markup import escape as markup_escape

from ..security.terminal_text import sanitize_terminal_text
from ..transport import AgentEvent, EventType
from ..transport import confirmation as _confirmation
from ._globals import console, plain_text
from ._keys import ESC, read_key
from .plain_stream import PlainStream
from .plan_mode import in_plan_mode
from .status_line import TurnStatus, fmt_elapsed, show_turn_status

if TYPE_CHECKING:
    from .app import AgentaoCLI


def _display(text: object) -> str:
    """Render model-authored text as inert display text for a Rich console.

    Every string in this module that the *model* wrote — tool-call arguments,
    ``ask_user`` questions, reasoning — is echoed to the operator's terminal,
    and two independent vectors let such a string make what the operator sees
    differ from what it actually is:

    - **Terminal control bytes.** A raw ``ESC`` survives JSON transport
      (``\\u001b``) and Rich passes it through verbatim, so ``\\x1b[1A\\x1b[2K``
      erases the line the prompt just printed and reprints whatever the model
      chose. Handled by :func:`sanitize_terminal_text` (also bidi overrides and
      smuggled tag characters).
    - **Rich markup.** ``[black on black]`` needs no control byte at all — Rich
      turns it into ``\\x1b[30;40m`` and the text renders invisible on a dark
      terminal. Handled by :func:`rich.markup.escape`, which is why sanitizing
      alone is not enough at a Rich boundary.

    This matters most at the tool-confirmation prompt, where the operator is
    deciding whether to run the very string being displayed: in
    ``workspace-write`` (the default posture) every shell command outside the
    read-only allowlist falls through to a catch-all ``ask`` rule
    (``permissions.py:413``), so that prompt is where a human arbitrates. The
    transform does **not** loosen any gate — the ``deny`` rules and the
    hardline scanner match the real argument string, unchanged.
    """
    return markup_escape(sanitize_terminal_text(str(text)))


def print_hook_notice(notice: object) -> None:
    """Render one hook user-notice as inert display text.

    A notice is a hook's **stderr** or its ``systemMessage`` — an arbitrary
    user command's output — so it needs the same pairing :func:`_display` does,
    and for the same two reasons. It lives here rather than beside its first
    caller because there are now two: the lifecycle dispatches in
    ``cli/session.py`` return their notices, and every other event carries them
    on ``PLUGIN_HOOK_FIRED``.

    Interpolating a notice raw had two failure modes, neither needing a control
    byte: ``[black on black]`` renders it invisible, and an unmatched closing
    tag such as ``[/oops]`` raises ``rich.markup.MarkupError`` out of the
    dispatch — which at ``SessionStart`` escapes ``run_loop``'s first statement
    into ``entrypoints.main``'s fatal handler (the CLI refuses to start), and at
    ``/exit`` is swallowed by the loop's generic handler so the command silently
    stops exiting.
    """
    console.print(f"[yellow]\u26a0 {_display(notice)}[/yellow]")


def on_hook_notices(notices: object) -> None:
    """Print the user-bound half of a ``PLUGIN_HOOK_FIRED`` payload.

    The four lifecycle dispatches hand their notices back to the caller, which
    prints them; every other hook event is dispatched somewhere with no user
    surface — inside a tool worker, inside the chat loop, inside the compaction
    coordinator — and reaches one only through this event. Without a reader
    here those notices are computed and dropped, which is the defect the
    payload field was added to close — see §5.2.1 of
    ``docs/design/hooks-claude-contract-conformance-plan.md``, "a sink is not
    a route".

    Printing is safe from a worker thread: ``console`` is the one the spinner's
    ``Status`` also drives, so Rich renders the line above the live region.
    """
    if not isinstance(notices, list):
        return
    for notice in notices:
        if isinstance(notice, str) and notice:
            print_hook_notice(notice)


def on_llm_retry(data: object) -> None:
    """Say why the spinner has been sitting there: ``Reconnecting… 1/4``.

    Printed as a line rather than written into the spinner, so it needs no
    reset when the retry succeeds and stays in scrollback as a record of a
    flaky connection. Safe from any thread, like ``print_hook_notice``.
    """
    if not isinstance(data, dict):
        return
    retry, max_retries = data.get("retry"), data.get("max_retries")
    if not isinstance(retry, int) or not isinstance(max_retries, int):
        return
    detail = []
    reason = data.get("reason")
    if isinstance(reason, str) and reason:
        detail.append(_display(reason))
    delay = data.get("delay_s")
    if isinstance(delay, (int, float)) and not isinstance(delay, bool):
        detail.append(f"retrying in {delay:.1f}s")
    suffix = f" [dim]({'; '.join(detail)})[/dim]" if detail else ""
    console.print(f"[yellow]\u27f3 Reconnecting… {retry}/{max_retries}[/yellow]{suffix}")


def on_compaction_started(cli: AgentaoCLI, data: object) -> None:
    """Turn the turn's ``Thinking…`` into ``Compacting context (Ns)`` (#491).

    Only an automatic compaction: manual ``/compact`` runs outside a turn and
    shows its own spinner. The start is remembered with the spinner it
    changed, so a settle can only answer the start of its own turn — a turn
    cancelled mid-compaction sends no settle, and the next turn has a new
    spinner.
    """
    from time import monotonic

    from .commands.compact import _CompactingStatus

    status = cli.current_status
    if not isinstance(data, dict) or data.get("trigger") != "auto" or status is None:
        return
    started = monotonic()
    cli._compaction_pending = (status, started)
    status.update(_CompactingStatus(started))
    status.start()


def on_compaction_settled(cli: AgentaoCLI, data: object) -> None:
    """Report how the compaction went and give the spinner back to the turn."""
    from time import monotonic

    from .commands.compact import _FAILURE_HINTS

    pending = getattr(cli, "_compaction_pending", None)
    cli._compaction_pending = None
    if pending is None or not isinstance(data, dict):
        return
    status, started = pending
    if status is not cli.current_status:
        return
    took = fmt_elapsed(monotonic() - started)
    # Spinner first: printing first lets the live display redraw the old
    # "Compacting" text once more under the result line.
    show_turn_status(cli, status)
    if data.get("status") == "success":
        pre, post = data.get("pre_msgs"), data.get("post_msgs")
        counts = (
            f" · {pre} → {post} messages"
            if isinstance(pre, int) and isinstance(post, int) else ""
        )
        console.print(f"[dim]Context compacted{counts} · {took}[/dim]")
    else:
        # Same wording ``/compact`` uses: the raw detail is an internal code
        # (``summary_empty``, ``host_summary_rejected:…+summary_empty``).
        detail = data.get("detail")
        hint = _FAILURE_HINTS.get(detail) if isinstance(detail, str) else None
        why = f" — {hint}" if hint else (" (see agentao.log)" if detail else "")
        console.print(f"[warning]Compaction made no change{why} · {took}[/warning]")
        # The third automatic failure pauses automatic compaction; without
        # this line nothing tells the user. Checked as ``is True`` — a
        # duck-typed seam answers any attribute.
        cm = getattr(getattr(cli, "agent", None), "context_manager", None)
        if getattr(cm, "compaction_circuit_open", None) is True:
            console.print(
                "[dim]Automatic compaction is paused after repeated failures "
                "until a compaction succeeds (/compact) or /clear.[/dim]"
            )


def emit_event(cli: AgentaoCLI, event: AgentEvent) -> None:
    """Dispatch a runtime event to the appropriate handler."""
    try:
        t = event.type
        if t == EventType.LLM_RETRY:
            _end_stream_call(cli)
        elif t != EventType.LLM_TEXT and not (
            # Blank reasoning prints nothing, so it must not break the line.
            t == EventType.THINKING and not event.data.get("text", "").strip()
        ):
            close_stream(cli)
        if t == EventType.LLM_CALL_COMPLETED:
            _end_stream_call(cli)
        if t != EventType.THINKING:
            # Streamed text drops the spinner itself (``on_llm_text``), so a
            # restart here would only flash it for one frame.
            end_thinking(
                cli,
                restart_status=not (
                    t == EventType.LLM_TEXT and cli.markdown_mode is not True
                ),
            )
        if t in (EventType.TOOL_START, EventType.TOOL_CONFIRMATION):
            show_pending_text(cli)
        if t == EventType.TURN_START:
            # A new LLM call: the last one's text was its final answer,
            # which the turn renders itself, or was shown before its tools.
            cli._pending_text = []
            show_turn_status(cli)
        elif t == EventType.THINKING:
            on_llm_thinking(cli, event.data.get("text", ""))
        elif t == EventType.LLM_TEXT:
            on_llm_text(cli, event.data.get("chunk", ""))
        elif t == EventType.PLUGIN_HOOK_FIRED:
            on_hook_notices(event.data.get("user_notices"))
        elif t == EventType.PERMISSION_MODE_CHANGED:
            # Every switch goes through ``apply_permission_mode``, which emits
            # this with its ``cause``; ``/permission`` names it (#668).
            from .session_diagnostics import mode_source_for_cause
            cli._mode_source = mode_source_for_cause(event.data.get("cause", "unknown"))
        elif t == EventType.LLM_RETRY:
            on_llm_retry(event.data)
            show_turn_status(cli)  # what the failed try wrote does not count
        elif t == EventType.COMPACTION_STARTED:
            on_compaction_started(cli, event.data)
        elif t == EventType.COMPACTION_SETTLED:
            on_compaction_settled(cli, event.data)
        elif t == EventType.BACKGROUND_NOTIFICATION_INJECTED:
            from .bg_tasks import finished_line, print_line
            line = finished_line(cli)
            if line is not None:  # else the idle wake named them
                print_line(line)
        else:
            if t == EventType.TOOL_START:
                show_turn_status(cli)
            cli.display.on_event(event)
            # A sub-agent's list is not this session's. Its completion has the
            # bare tool name, so only ``child_task_id`` tells the two apart.
            if (
                t == EventType.TOOL_COMPLETE
                and event.data.get("child_task_id") is None
                and event.data.get("tool") == "todo_write"
                and event.data.get("status") == "ok"
            ):
                from .commands.planning import print_todos
                print_todos(cli.agent.todo_tool.get_todos(), brief=True)
    except Exception:
        pass  # never let a UI error crash the runtime


def _print_proposed_replace(tool_name: str, tool_args: dict) -> tuple[str, ...]:
    """Show a ``replace`` call as a diff. Return the arguments the diff covers.

    A sub-agent's call arrives as ``[name] replace``.
    """
    from .display import _render_proposed_replace

    old, new = tool_args.get("old_text"), tool_args.get("new_text")
    if tool_name.split(" ")[-1] != "replace" or not (isinstance(old, str) and isinstance(new, str)):
        return ()
    # A proposal: the tool also matches text that differs in whitespace or in
    # Unicode form, so the result can differ from these lines.
    where = "all matches" if tool_args.get("replace_all") else "first match"
    console.print(f"  • Proposed replacement ({where}):")
    if not _render_proposed_replace(console, old, new):
        return ()
    return ("old_text", "new_text")


def _print_confirmation_menu(offer_session_grant: bool) -> None:
    console.print("\n[bold]Choose an option:[/bold]")
    if offer_session_grant:
        console.print(" [green]1[/green]. Yes")
        console.print(" [green]2[/green]. Yes, allow all tools during this session")
        console.print(" [red]3[/red]. No")
        console.print("\n[dim]Press 1, 2, or 3 (single key, no Enter needed) · Esc to cancel[/dim]", end=" ")
    else:
        console.print(" [green]1[/green]. Yes, this call only")
        console.print(" [red]3[/red]. No")
        console.print("\n[dim]Press 1 or 3 (single key, no Enter needed) · Esc to cancel[/dim]", end=" ")


def _confirm_session_grant(cli: AgentaoCLI) -> str:
    """Say what "2" grants and how it ends; return the next key."""
    from ..permissions import PermissionMode

    # ``/mode`` alone only shows the mode, so name the one to go back to.
    before = getattr(cli, "_pre_grant_mode", None) or cli.current_mode
    if before not in (PermissionMode.READ_ONLY, PermissionMode.WORKSPACE_WRITE):
        before = PermissionMode.WORKSPACE_WRITE
    console.print("\n\n[bold yellow]Give full access for this session?[/bold yellow]")
    console.print("Tools that normally ask will run without asking. Mandatory checks still apply.")
    console.print(f"End it with /mode {before.value}.")
    console.print(
        "\n [green]y[/green]  Allow this call and grant it    "
        "[red]Esc[/red]  Reject this call    [dim]other keys  Back[/dim]", end=" ",
    )
    return read_key()


def confirm_tool_execution(cli: AgentaoCLI, tool_name: str, tool_description: str, tool_args: dict) -> bool:
    """Prompt user to confirm tool execution with menu options."""
    from ..permissions import PermissionMode

    # The MCP Skills gate tightens full-access and "allow all" to ASK
    # (docs/design/mcp-skills.md §5.5, §6.2); auto-approving here would undo
    # it, so a gated call is always put to the user, with the gate's note.
    # The runner says which calls are gated (``transport/confirmation.py``).
    gate_note = _confirmation.gate_note()
    # The engine's mode, not ``cli.current_mode``: a host may have moved the
    # engine to a narrower one since ``/mode full-access``.
    planning = in_plan_mode(cli)
    if not planning and gate_note is None and (
        cli.allow_all_tools
        or cli.permission_engine.active_mode is PermissionMode.FULL_ACCESS
    ):
        return True

    # One condition for the menu and the key, so "2" cannot work unlisted. A
    # gated confirmation answers this call only: no standing grant may come
    # out of it (``transport/confirmation.py``). Nor may one come out of plan
    # mode: the grant moves the engine to full-access, which ends the plan
    # restriction.
    offer_session_grant = gate_note is None and not planning

    end_thinking(cli, restart_status=False)
    if cli.current_status:
        cli.current_status.stop()

    try:
        console.print(f"\n[yellow]⚠️  Tool Confirmation Required[/yellow]")
        console.print(f"[info]Tool:[/info] [cyan]{_display(tool_name)}[/cyan]")
        if gate_note is not None:
            console.print(f"[info]Why:[/info] {_display(gate_note)}")
        console.print("[info]Arguments:[/info]")

        # Model-authored, and this is the prompt the operator answers — see
        # ``_display``. Arguments are printed in full rather than shortened:
        # a truncated rendering would reintroduce the same defect from the
        # other side (bytes executed that were never displayed).
        shown_as_diff = _print_proposed_replace(tool_name, tool_args)
        for key, value in tool_args.items():
            if key not in shown_as_diff:
                console.print(f"  • {_display(key)}: {_display(value)}")

        _print_confirmation_menu(offer_session_grant)

        while True:
            try:
                key = read_key()

                if key == "1":
                    console.print("\n[green]✓ Executing tool[/green]")
                    return True
                elif key == "2" and offer_session_grant:
                    answer = _confirm_session_grant(cli)
                    if answer == ESC:
                        console.print("\n[red]✗ Cancelled[/red]")
                        return False
                    if answer not in ("y", "Y"):
                        # Not a rejection: the model would be told of a
                        # decision that the user did not make.
                        console.print()
                        _print_confirmation_menu(offer_session_grant)
                        continue
                    from ..permissions import PermissionMode
                    from ..runtime.permission_mode import apply_permission_mode
                    if getattr(cli, "_pre_grant_mode", None) is None:
                        # What ``/sessions resume`` restores when it ends the
                        # grant (``commands/sessions.py::_drop_session_grant``).
                        # Once per grant: a second "2" would record the
                        # grant's own full-access.
                        cli._pre_grant_mode = cli.current_mode
                    cli.allow_all_tools = True
                    cli.current_mode = PermissionMode.FULL_ACCESS
                    # Deliberately not ``_apply_mode``: that resets
                    # ``allow_all_tools`` and persists the mode, and this
                    # grant is for the session only. Still goes through the
                    # helper, so an escalation to full-access is recorded.
                    apply_permission_mode(
                        cli.agent, PermissionMode.FULL_ACCESS,
                        cause="cli-allow-all",
                    )
                    cli.readonly_mode = False
                    console.print("\n[green]✓ Executing tool (full-access mode enabled for this session)[/green]")
                    return True
                elif key in ("3", ESC):
                    console.print("\n[red]✗ Cancelled[/red]")
                    return False
                else:
                    continue

            except KeyboardInterrupt:
                console.print("\n[red]✗ Cancelled[/red]")
                return False
            except Exception as e:
                console.print(plain_text(f"\n✗ Cancelled (error: {e})", "red"))
                return False

    finally:
        if cli.current_status:
            cli.current_status.start()


def on_llm_thinking(cli: AgentaoCLI, reasoning: str) -> None:
    """Display reasoning as it streams, one header per stretch.

    ``THINKING`` arrives in pieces (``runtime/llm_call.py``), so a stretch of
    uninterrupted reasoning gets one "Thinking" rule and its pieces are
    written inline. Whitespace-only pieces are printed: they are the line
    breaks between paragraphs. :func:`end_thinking` closes the stretch.
    """
    if not reasoning:
        return
    if getattr(cli, "_thinking_open", False) is not True:
        # Leading whitespace opens nothing: a model with thinking off may
        # send ``"\n\n"`` as its whole reasoning on every call.
        reasoning = reasoning.lstrip()
        if not reasoning:
            return
        if cli.current_status:
            cli.current_status.stop()
        console.rule("[dim]Thinking[/dim]", style="dim blue")
        console.print("  ", end="", soft_wrap=True)
        cli._thinking_open = True
    text = _display(reasoning).replace("\n", "\n  ")
    # ``soft_wrap``: Rich cannot know the column a piece starts at, so it must
    # not hard-wrap one; the terminal wraps the running line.
    console.print(f"[dim italic]{text}[/dim italic]", end="", soft_wrap=True)


def end_thinking(cli: AgentaoCLI, *, restart_status: bool = True) -> None:
    """Close an open stretch of reasoning: end its line, restart the spinner.

    Called for every event that is not ``THINKING`` (``emit_event``: answer
    text, a tool, a hook notice, a compaction, a retry notice, an error, …),
    before a confirmation prompt, and when the turn ends, whether it
    finished, failed or was cancelled. A no-op when none is open.
    ``restart_status=False`` is for a caller that stops the spinner next.
    """
    if getattr(cli, "_thinking_open", False) is not True:
        return
    cli._thinking_open = False
    console.print()
    console.print()
    if restart_status and cli.current_status:
        cli.current_status.start()


def on_max_iterations(cli: AgentaoCLI, max_iterations: int, pending_tools: list) -> dict:
    """Called when tool call loop reaches max iterations."""
    if cli.current_status:
        cli.current_status.stop()
    try:
        console.print(f"\n[bold yellow]⚠️  Reached the limit of {max_iterations} tool-call iterations[/bold yellow]")

        if pending_tools:
            console.print("[dim]Pending tool calls:[/dim]")
            for tc in pending_tools:
                try:
                    args = json.loads(tc["args"]) if isinstance(tc["args"], str) else tc["args"]
                    args_str = ", ".join(f"{k}={repr(v)}" for k, v in list(args.items())[:3])
                except Exception:
                    args_str = str(tc["args"])[:80]
                console.print(
                    f"  • [cyan]{_display(tc['name'])}[/cyan]({_display(args_str)})"
                )
        else:
            console.print("[dim]No pending tool calls.[/dim]")

        console.print("\n[bold]Choose an option:[/bold]")
        console.print(f" [green]1[/green]. Continue for up to {max_iterations} more iterations")
        console.print(" [red]2[/red]. Stop")
        console.print(" [yellow]3[/yellow]. Give a new instruction and continue")
        console.print("\n[dim]Press 1, 2, or 3 (single key, no Enter needed) · Esc to stop[/dim]", end=" ")

        while True:
            try:
                key = read_key()
                if key == "1":
                    console.print("\n[green]✓ Continuing[/green]")
                    return {"action": "continue"}
                elif key in ("2", ESC):
                    console.print("\n[red]✗ Stopped[/red]")
                    return {"action": "stop"}
                elif key == "3":
                    console.print()
                    new_msg = console.input("[bold yellow]▶ New instruction: [/bold yellow]").strip()
                    if not new_msg:
                        new_msg = "Continue"
                    return {"action": "new_instruction", "message": new_msg}
                else:
                    continue
            except KeyboardInterrupt:
                console.print("\n[red]✗ Stopped[/red]")
                return {"action": "stop"}
    finally:
        if cli.current_status:
            cli.current_status.start()


def show_pending_text(cli: AgentaoCLI) -> None:
    """Render, in markdown mode, the text a call wrote before its tool calls.

    Markdown mode does not stream text: the turn renders its final answer
    at the end. Text that comes before a tool call is not the answer, so it
    is rendered here, when the first tool of that call starts.
    """
    text = "".join(getattr(cli, "_pending_text", None) or []).strip()
    cli._pending_text = []
    if not text:
        return
    from rich.markdown import Markdown

    # No ``markup_escape``: ``Markdown`` does not parse Rich markup.
    console.print(Markdown(sanitize_terminal_text(text)))
    console.print()


def on_llm_text(cli: AgentaoCLI, chunk: str) -> None:
    """Handle LLM text chunk (streaming mode)."""
    if cli.markdown_mode:
        # Batch-rendered: streaming raw markup is unreadable. Kept in case
        # a tool call follows (``show_pending_text``).
        cli._pending_text.append(chunk)
        line = getattr(cli, "_turn_status", None)
        if isinstance(line, TurnStatus) and chunk.strip():
            line.writing = True
        return
    # Stopped, not dropped: ``close_stream`` starts it again for a tool.
    if cli.current_status and not cli._plain_stream.line_open:
        cli.current_status.stop()
    cli._plain_stream.write(chunk)


def _plain_stream(cli: AgentaoCLI) -> PlainStream | None:
    stream = getattr(cli, "_plain_stream", None)
    return stream if isinstance(stream, PlainStream) else None


def close_stream(cli: AgentaoCLI, *, restart_status: bool = True) -> None:
    """End the line of streamed text, so that what comes next has its own."""
    stream = _plain_stream(cli)
    if stream is not None and stream.close_line() and restart_status and cli.current_status:
        cli.current_status.start()


def _end_stream_call(cli: AgentaoCLI) -> None:
    stream = _plain_stream(cli)
    if stream is not None:
        stream.end_call()


def _resolve_option_selection(
    response: str, options: list[str], multiple: bool
) -> str | None:
    """Map a numeric (or comma-separated numeric) response to option text.

    Returns the resolved answer (option labels joined by ``", "``), or
    ``None`` when the response is not a clean selection so the caller can
    fall back to treating it as a custom free-form answer.
    """
    tokens = [t.strip() for t in response.split(",") if t.strip()]
    if not tokens:
        return None
    if not multiple and len(tokens) > 1:
        return None
    selected: list[str] = []
    for tok in tokens:
        if not tok.isdigit():
            return None
        idx = int(tok)
        if not 1 <= idx <= len(options):
            return None
        selected.append(options[idx - 1])
    return ", ".join(selected)


def ask_user(
    cli: AgentaoCLI,
    question: str,
    *,
    header: str | None = None,
    options: list[str] | None = None,
    multiple: bool = False,
    allow_custom: bool = True,
) -> str:
    """Pause spinner, display question (with optional choices), read response."""
    if cli.current_status:
        cli.current_status.stop()
    try:
        title = header.strip() if header and header.strip() else "Agent Question"
        console.print(f"\n[bold yellow]🤔 {_display(title)}[/bold yellow]")
        console.print(f"[yellow]{_display(question)}[/yellow]")
        if options:
            for i, opt in enumerate(options, 1):
                console.print(f"  [green]{i}[/green]. {_display(opt)}")
            if multiple:
                hint = "comma-separated numbers to select multiple"
            else:
                hint = "a number to select"
            if allow_custom:
                hint += ", or type a custom answer"
            console.print(f"[dim]Enter {hint}.[/dim]")
        # When options are listed and custom answers are disallowed, the
        # response must resolve to one of them — re-prompt otherwise.
        # EOF / Ctrl-C still break out via the surrounding except.
        restricted = bool(options) and not allow_custom
        while True:
            response = console.input("[bold yellow]▶ [/bold yellow]").strip()
            if not response:
                if restricted:
                    console.print("[dim]Please choose from the listed options.[/dim]")
                    continue
                return "(no response)"
            if options:
                resolved = _resolve_option_selection(response, options, multiple)
                if resolved is not None:
                    return resolved
                if restricted:
                    console.print("[dim]Please choose from the listed options by number.[/dim]")
                    continue
            return response
    except (EOFError, KeyboardInterrupt):
        return "(user interrupted)"
    finally:
        if cli.current_status:
            cli.current_status.start()
