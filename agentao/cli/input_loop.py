"""Input prompt, status bar, and main slash-command dispatch loop.

Split out from ``app.py`` to keep the CLI class slim. All functions
take the ``AgentaoCLI`` instance as their first argument.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Dict, Optional

import readchar
from prompt_toolkit.formatted_text import ANSI
from rich.markdown import Markdown
from rich.markup import escape as markup_escape

from ..capabilities.process import build_child_env, kill_process_tree
from ._globals import console, split_subcommand
from .plan_mode import in_plan_mode, leave_plan_mode
from .session import checkpoint_session
from .transport import end_thinking

if TYPE_CHECKING:
    from .app import AgentaoCLI

# Every slash command reduces to this shape: the CLI instance plus the raw
# argument remainder after ``/<name>``.
CommandHandler = Callable[["AgentaoCLI", str], None]


# ── Input / Status bar ──────────────────────────────────────────────


#: Returned by :func:`get_user_input` instead of a line of text when the prompt
#: was closed because a background sub-agent's notice is waiting. An object,
#: not a string, so no typed input can ever equal it.
_BG_WAKE = object()

#: The user message of the turn a background wake starts. The notices
#: themselves arrive the usual way — drained into that turn's first request.
_BG_WAKE_MESSAGE = "[Background agent finished — review the update and continue]"

#: Wakes in a row, with no input from the user between them, before the CLI
#: stops waking and waits for a person. A wake turn can launch another
#: background agent whose completion wakes the prompt again; without a bound
#: an unattended session keeps spending turns for as long as the model keeps
#: delegating. Any line the user submits — even a blank one — resets it.
_MAX_CONSECUTIVE_BG_WAKES = 3

_BG_WAKE_INTERRUPTED_NOTE = (
    "[dim]Background wake paused (interrupted); further updates will be read "
    "with your next message.[/dim]"
)


def _pause_bg_wake_after_interrupt(cli: "AgentaoCLI") -> None:
    """Stop further wakes until the user submits a line, and say so."""
    cli._bg_consecutive_wakes = _MAX_CONSECUTIVE_BG_WAKES
    console.print(_BG_WAKE_INTERRUPTED_NOTE)


def _bg_wake_sequence(cli: "AgentaoCLI") -> Optional[int]:
    """The store's push sequence if an idle prompt should wake now, else ``None``.

    Checks everything but the input buffer, which only the prompt's own
    thread may read reliably. A ``/goal`` loop needs no check: it drives its
    turns from inside a command handler, so no prompt is open while it runs.

    Waking needs a *new* notice — a sequence above the last one a wake was
    taken for — not merely a nonempty queue: a wake turn that ends before it
    drains (a ``UserPromptSubmit`` hook refusing it) would otherwise leave the
    same notice to wake the prompt again every second.

    And it stops after ``_MAX_CONSECUTIVE_BG_WAKES`` wakes with nobody at the
    keyboard in between; the queued notices then reach the model with the
    user's next message, as they did before the wake existed. An interrupted
    wake turn stops it at once (``run_loop`` sets the streak to the cap).
    """
    if getattr(cli, "_bg_auto_wake", False) is not True:
        return None
    if cli._bg_consecutive_wakes >= _MAX_CONSECUTIVE_BG_WAKES:
        return None
    if in_plan_mode(cli) or cli._staged_images:
        return None
    snapshot = getattr(getattr(cli.agent, "bg_store", None), "_notification_snapshot", None)
    if snapshot is None:
        return None
    try:
        answer = snapshot()
    except Exception:
        return None
    # Check the answer, not the attribute: a store that merely *has* the
    # method must also return the documented shape before it can wake anyone.
    if not (isinstance(answer, tuple) and len(answer) == 2):
        return None
    pending, sequence = answer
    if pending is not True or type(sequence) is not int:
        return None
    if sequence <= cli._bg_last_wake_sequence:
        return None
    return sequence


def _try_bg_wake(cli: "AgentaoCLI", app) -> None:
    """Close the prompt for a background wake. Runs on the prompt's loop thread.

    Everything is checked again here, immediately before ``app.exit``, because
    the ticker's check ran on another thread: if the user began typing in
    between, the prompt stays open and the notice waits for their turn.
    """
    sequence = _bg_wake_sequence(cli)
    if sequence is None or app.current_buffer.text:
        return
    try:
        app.exit(result=_BG_WAKE)
    except Exception:
        # Already exiting — the user submitted in the same instant.
        return
    cli._bg_last_wake_sequence = sequence


def get_user_input(cli: "AgentaoCLI") -> str:
    import threading
    from prompt_toolkit.application.current import get_app_or_none
    from ..permissions import PermissionMode

    if in_plan_mode(cli):
        prompt = ANSI("\n\033[1;35m[plan]\033[0m \033[1;36m❯\033[0m ")
    elif cli.current_mode == PermissionMode.READ_ONLY:
        prompt = ANSI("\n\033[1;31m[read-only]\033[0m \033[1;36m❯\033[0m ")
    else:
        prompt = ANSI("\n\033[1;36m❯\033[0m ")

    stop = threading.Event()
    app_ref: list = []

    def _pre_run() -> None:
        _app = get_app_or_none()
        if _app:
            app_ref.append(_app)

    def _ticker() -> None:
        while not stop.wait(1.0):
            if app_ref:
                app = app_ref[0]
                app.invalidate()
                # ``Application.exit`` is not thread-safe: hand the wake to
                # the prompt's own loop, which rechecks before exiting.
                loop = app.loop
                if loop is not None and _bg_wake_sequence(cli) is not None:
                    try:
                        loop.call_soon_threadsafe(_try_bg_wake, cli, app)
                    except RuntimeError:
                        pass  # the prompt returned and its loop closed

    ticker = threading.Thread(target=_ticker, daemon=True)
    ticker.start()
    try:
        return cli._prompt_session.prompt(prompt, pre_run=_pre_run)
    finally:
        stop.set()


def get_status_toolbar(cli: "AgentaoCLI") -> ANSI:
    from ..permissions import PermissionMode

    RST = "\x1b[0m"
    DIM = "\x1b[2m"

    try:
        model_name = cli.agent.get_current_model().split("/")[-1]
        provider = (getattr(cli, "current_provider", "") or "").lower()
        model = f"{provider}/{model_name}" if provider else model_name
    except Exception:
        model = "—"

    # Thinking depth (``reasoning_effort``, set via /thinking) trails the model
    # as a dim " (<level>)" suffix — only when set, so the bar stays clean at the
    # provider default, matching how agents_part/acp_part omit when empty.
    try:
        effort = (getattr(cli.agent.llm, "extra_body", None) or {}).get("reasoning_effort")
    except Exception:
        effort = None
    think_part = f"{DIM} ({effort}){RST}" if effort else ""

    if in_plan_mode(cli):
        mode_col, mode_text = "\x1b[95m", "plan"
    elif cli.current_mode == PermissionMode.READ_ONLY:
        mode_col, mode_text = "\x1b[91m", "read-only"
    elif cli.current_mode == PermissionMode.FULL_ACCESS:
        mode_col, mode_text = "\x1b[92m", "full-access"
    else:
        mode_col, mode_text = "\x1b[96m", "workspace-write"

    pct = cli._cached_ctx_pct
    if pct >= 80:
        ctx_col = "\x1b[91m"
    elif pct >= 50:
        ctx_col = "\x1b[93m"
    else:
        ctx_col = "\x1b[37m"

    try:
        # This conversation's tasks and any still running — not the history
        # ``list()`` returns (earlier conversations, records reloaded from
        # disk at startup), which ``/agent status`` shows instead.
        list_current = getattr(cli.agent.bg_store, "list_current", None)
        tasks = list_current() if list_current is not None else []
        if not isinstance(tasks, list):
            tasks = []
        if tasks:
            import time as _time
            tokens = []
            for t in tasks:
                name = t.get("agent_name", "agent").replace("_", "-")
                st = t.get("status", "running")
                if st == "pending":
                    tokens.append(f"\x1b[2m⏳ {name} queued\x1b[0m")
                elif st == "running":
                    started = t.get("started_at")
                    elapsed = int(_time.time() - started) if started else 0
                    tokens.append(f"\x1b[93m⚙ {name} {elapsed}s\x1b[0m")
                elif st == "completed":
                    tokens.append(f"\x1b[32m✓ {name}\x1b[0m")
                elif st == "cancelled":
                    tokens.append(f"\x1b[2m⊘ {name}\x1b[0m")
                else:
                    tokens.append(f"\x1b[91m✗ {name}\x1b[0m")
            agents_part = f"  {DIM}│{RST}  " + f"  {DIM}·{RST}  ".join(tokens)
        else:
            agents_part = ""
    except Exception:
        agents_part = ""

    acp_part = ""
    try:
        if cli._acp_manager is not None:
            n_interact = cli._acp_manager.interactions.pending_count
            if n_interact:
                acp_part = (
                    f"  {DIM}│{RST}  "
                    f"\x1b[93m⏳ {n_interact} ACP interaction(s)\x1b[0m"
                )
    except Exception:
        pass

    rule = "\x1b[34m" + "─" * 300 + RST
    sep = f"  {DIM}│{RST}  "
    cwd = Path.cwd().name or str(Path.cwd())
    status = (
        f" {DIM}{model}{RST}{think_part}"
        f"{sep}{mode_col}{mode_text}{RST}"
        f"{sep}{ctx_col}ctx {pct:.0f}%{RST}"
        f"{sep}{DIM}{cwd}{RST}"
        f"{agents_part}"
        f"{acp_part}"
    )
    return ANSI(f"{rule}\n{status}")


# ── Main loop ───────────────────────────────────────────────────────


# Adapters for the handful of handlers that predate the uniform
# ``(cli, args)`` shape. Kept as named functions rather than lambdas so
# tracebacks name the command.

def _handle_help_command(cli: "AgentaoCLI", args: str) -> None:
    cli.print_help()


def _handle_status_command(cli: "AgentaoCLI", args: str) -> None:
    cli.show_status()


def _handle_copy_command(cli: "AgentaoCLI", args: str) -> None:
    _copy_last_response(cli)


def _handle_markdown_command(cli: "AgentaoCLI", args: str) -> None:
    cli.markdown_mode = not cli.markdown_mode
    state = "ON" if cli.markdown_mode else "OFF"
    console.print(f"\n[cyan]Markdown rendering: {state}[/cyan]\n")


def _handle_memory_command(cli: "AgentaoCLI", args: str) -> None:
    from .commands_ext import show_memories

    # Equivalent to the pre-table ``args.split(maxsplit=1)``: ``args``
    # already arrives stripped from run_loop, and ``split(None, 1)`` never
    # leaves whitespace on either end of the remainder — so the default
    # ``strip_rest=True`` is byte-identical here, not a behavior change.
    sub, rest = split_subcommand(args)
    show_memories(cli, sub, rest)


def _build_command_table() -> Dict[str, "CommandHandler"]:
    """Map slash-command name → handler.

    Built on first use rather than at module import for two reasons:
    ``commands.goal`` imports ``run_goal_continuation`` back out of this
    module (a real cycle), and ``commands_ext`` pulls the heavier optional
    dependencies that ``agentao --help`` must not pay for.

    ``exit`` / ``quit`` are deliberately absent — they terminate the loop,
    which is control flow the table cannot express.
    """
    from .commands import (
        handle_compact_command, handle_context_command,
        handle_diff_command, handle_export_command,
        handle_goal_command, handle_image_command, handle_mcp_command,
        handle_mode_command, handle_model_command,
        handle_permission_command, handle_plan_command, handle_provider_command,
        handle_reset_command, handle_sandbox_command, handle_sessions_command, handle_skills_command,
        handle_temperature_command, handle_thinking_command, handle_todos_command,
        handle_tools_command,
    )
    from .commands_ext import (
        _show_agents_dashboard, handle_acp_command, handle_agent_command,
        handle_crystallize_command,
    )
    from .replay_commands import handle_replay_command
    from .commands.trust import handle_trust_command
    from .subcommands import handle_plugins_command

    return {
        "acp": handle_acp_command,
        "agent": handle_agent_command,
        "agents": lambda cli, args: _show_agents_dashboard(cli, show_all=args.strip() == "--all"),
        "clear": handle_reset_command,
        "compact": handle_compact_command,
        "context": handle_context_command,
        "copy": _handle_copy_command,
        "crystallize": handle_crystallize_command,
        "diff": handle_diff_command,
        "export": handle_export_command,
        "goal": handle_goal_command,
        "help": _handle_help_command,
        "image": handle_image_command,
        "markdown": _handle_markdown_command,
        "mcp": handle_mcp_command,
        "memory": _handle_memory_command,
        "mode": handle_mode_command,
        "model": handle_model_command,
        "new": handle_reset_command,
        "permission": handle_permission_command,
        "plan": handle_plan_command,
        "plugin": handle_plugins_command,
        "plugins": handle_plugins_command,
        "provider": handle_provider_command,
        "replay": handle_replay_command,
        "sandbox": handle_sandbox_command,
        "sessions": handle_sessions_command,
        "skills": handle_skills_command,
        "status": _handle_status_command,
        "temperature": handle_temperature_command,
        "thinking": handle_thinking_command,
        "todos": handle_todos_command,
        "tools": handle_tools_command,
        "trust": handle_trust_command,
    }


_EXIT_COMMANDS = frozenset({"exit", "quit"})


def _end_session(cli: "AgentaoCLI") -> None:
    """End the session the way ``/exit`` does: save it and say goodbye."""
    cli._save_session_on_exit()
    console.print("\n[success]Goodbye![/success]\n")


def run_loop(cli: "AgentaoCLI") -> None:
    """Main input loop — slash-command dispatch + agent turn handling."""
    commands = _build_command_table()

    # A *successful* startup ``--resume`` leaves a one-shot marker; this single
    # dispatch is the session start it belongs to. Consuming it here (rather
    # than dispatching inside ``resume_session``) is what keeps the launch path
    # at one ``SessionStart`` instead of ``resume`` followed by ``startup``.
    _start_source = getattr(cli, "_pending_session_start_source", None) or "startup"
    cli._pending_session_start_source = None
    cli.on_session_start(source=_start_source)
    while True:
        try:
            cli._flush_acp_inbox()
            _report_memory_problems(cli)
            _report_tool_exclusions(cli)
            # Handled here, not by the loop's ``except Exception``: that
            # handler goes back to reading input, and a read that cannot
            # succeed fails again at once, thousands of times a second.
            try:
                user_input = cli._get_user_input()
            except EOFError:
                # Ctrl-D on an empty line, or the end of piped input.
                _end_session(cli)
                break
            except OSError as e:
                # stdin cannot be read at all, e.g. ``agentao </dev/null`` on
                # macOS, where kqueue refuses /dev/null (EINVAL). The session
                # still ends the way ``/exit`` ends it — SessionEnd hooks run
                # and the history is saved — before the non-zero exit.
                console.print(f"\n[error]Cannot read input: {markup_escape(str(e))}[/error]\n")
                cli._save_session_on_exit()
                raise SystemExit(1)

            # Before the blank-input skip: the wake carries no text of its own.
            if user_input is _BG_WAKE:
                # Counted before the turn, so a turn that raises still counts.
                cli._bg_consecutive_wakes += 1
                # A Ctrl+C on a wake turn says "stop acting on your own": no
                # more wakes until the user submits a line. ``chat()`` returns
                # the interrupt as text; one that escapes it is caught by the
                # loop's ``KeyboardInterrupt`` handler below.
                try:
                    console.print("[dim]⟳ background agent finished — continuing[/dim]")
                    response = _run_agent_turn(cli, _BG_WAKE_MESSAGE)
                except KeyboardInterrupt:
                    _pause_bg_wake_after_interrupt(cli)
                    raise
                if _was_interrupted(response):
                    _pause_bg_wake_after_interrupt(cli)
                elif cli._bg_consecutive_wakes >= _MAX_CONSECUTIVE_BG_WAKES:
                    console.print(
                        f"[dim]Background wake paused after "
                        f"{_MAX_CONSECUTIVE_BG_WAKES} in a row; further updates "
                        "will be read with your next message.[/dim]"
                    )
                continue
            # Someone is at the keyboard: the wake budget starts over.
            cli._bg_consecutive_wakes = 0

            # Allow an empty message when images are staged ("here's an
            # image" with no text); otherwise skip blank lines.
            if not user_input.strip() and not cli._staged_images:
                continue

            input_text = user_input.strip()

            if input_text.startswith('/'):
                parts = input_text[1:].split(maxsplit=1)
                command = parts[0].lower()
                args = parts[1] if len(parts) > 1 else ""

                if command in _EXIT_COMMANDS:
                    _end_session(cli)
                    break

                handler = commands.get(command)
                if handler is None:
                    console.print(f"\n[error]Unknown command: /{command}[/error]")
                    console.print("Type [cyan]/help[/cyan] for available commands.\n")
                    continue

                handler(cli, args)
                continue

            # Issue 12 Part A: explicit ACP server routing takes
            # priority over the normal agent path.
            if cli._try_acp_explicit_route(input_text):
                cli._flush_acp_inbox()
                continue

            # Attach any images staged via /image to this turn only. Strip
            # the display-only ``_label`` so chat() sees the documented
            # {data, mimeType} shape. They are cleared only after a
            # successful turn (below), so a failed chat() leaves them
            # staged for retry rather than silently dropping them.
            images = None
            if cli._staged_images:
                images = [
                    {
                        "data": img["data"],
                        "mimeType": img["mimeType"],
                        "_source": img.get("_source") or img.get("_label", "image"),
                    }
                    for img in cli._staged_images
                ]

            # Process with agent
            console.rule("[bold green]Assistant[/bold green]", style="green")
            cli.current_status = console.status("[bold yellow]Thinking…", spinner="dots")
            cli.current_status.start()
            try:
                response = cli.agent.chat(user_input, images=images)
                # Turn succeeded — consume the staged images.
                cli._staged_images = []
                cli.last_response = response
                try:
                    stats = cli.agent.context_manager.get_usage_stats(cli.agent.messages)
                    cli._cached_ctx_pct = stats.get("usage_percent", 0.0)
                except Exception:
                    pass
            except Exception:
                cli._streaming_started = False
                raise
            finally:
                end_thinking(cli, restart_status=False)
                if cli.current_status:
                    cli.current_status.stop()
                cli.current_status = None
                # A failed or interrupted turn still has the prompt in history.
                checkpoint_session(cli)

            if cli._streaming_started:
                import sys
                sys.stdout.write("\n")
                sys.stdout.flush()
                cli._streaming_started = False
            else:
                console.print()
                _print_final_response(cli, response)

            cli._flush_acp_inbox()

            # The draft of a ``/plan`` session. Not once a host has moved the
            # engine out of PLAN: the session is then no longer planning.
            planning = in_plan_mode(cli)
            if planning and cli._plan_session.is_active:
                from ..plan.session import PlanPhase as _PlanPhase
                if cli._plan_session.phase != _PlanPhase.APPROVAL_PENDING:
                    if cli._plan_session.draft_id is None or (
                        response and cli._plan_session.draft != response.strip()
                    ):
                        auto_saved = cli._plan_controller.auto_save_response(response)
                        if auto_saved:
                            console.print(
                                f"[dim]Plan auto-saved → {cli._plan_session.current_plan_path}[/dim]"
                            )

            if cli._plan_session.consume_approval_request() and planning:
                _handle_plan_approval(cli)

        except KeyboardInterrupt:
            end_thinking(cli, restart_status=False)
            if cli.current_status:
                cli.current_status.stop()
                cli.current_status = None
            checkpoint_session(cli)
            console.print("\n\n[warning]Interrupted. Type '/exit' to quit.[/warning]")
            continue

        except Exception as e:
            import traceback
            error_msg = str(e)
            cause = e.__cause__
            if cause:
                error_msg += f"\n  Caused by: {type(cause).__name__}: {cause}"
            console.print(f"\n[error]Error: {error_msg}[/error]")
            console.print("[dim]See agentao.log for full traceback.[/dim]\n")
            cli.agent.llm.logger.error(f"Unhandled error in chat loop:\n{traceback.format_exc()}")
            continue


# Clipboard utilities tried in order by ``/copy``. First one that exists
# *and* exits 0 wins; a missing binary falls through to the next.
_CLIPBOARD_COMMANDS: tuple[tuple[str, ...], ...] = (
    ("pbcopy",),                            # macOS
    ("xclip", "-selection", "clipboard"),   # X11
    ("xsel", "--clipboard", "--input"),     # X11 fallback
)

# A clipboard helper should answer instantly. The bound exists because an
# unbounded wait can wedge the whole CLI: pbcopy inherits the terminal and
# has been observed to block indefinitely when the pasteboard server is
# unresponsive.
_CLIPBOARD_TIMEOUT = 5.0


def _run_clipboard_command(
    cmd: "tuple[str, ...]", payload: str, timeout: float
) -> "tuple[int, str]":
    """Feed ``payload`` to ``cmd``; return ``(returncode, stderr_text)``.

    **Deliberately not** ``capabilities.process.run_captured``, even though
    the harness rule points there. ``run_captured`` pipes stdout/stderr and
    ``communicate()`` then waits for *every descendant* to close the write
    ends. ``xclip`` forks a background process that must outlive its parent
    to own the X selection, so it never closes them: the call would block
    for the whole timeout and then have the selection owner destroyed by
    the tree kill — leaving the clipboard holding stale content. The two
    properties the rule actually exists for are kept: the child leads its
    own process group, and a timeout reaps the whole tree via the shared
    :func:`kill_process_tree`.

    stderr goes to a temporary *file* rather than a pipe. A file has no
    EOF-blocking semantics, so we can wait on the direct child alone while
    a lingering grandchild holding the fd costs nothing — diagnostics are
    preserved without reintroducing the hang.

    Raises ``FileNotFoundError`` / ``OSError`` on spawn failure and
    ``subprocess.TimeoutExpired`` on timeout, like ``subprocess.run``.
    """
    popen_kwargs: dict = {
        "stdin": subprocess.PIPE,
        "stdout": subprocess.DEVNULL,
        "env": build_child_env(),
    }
    if sys.platform == "win32":
        popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        popen_kwargs["start_new_session"] = True

    with tempfile.TemporaryFile() as errfile:
        proc = subprocess.Popen(list(cmd), stderr=errfile, **popen_kwargs)

        # The write runs on a daemon thread so an oversized payload cannot
        # deadlock against a child that stops reading: a full pipe buffer
        # would block us *before* ever reaching wait(), and the timeout
        # would never fire. On timeout the tree dies, the write fails with
        # BrokenPipeError, and the thread goes with the interpreter.
        def _feed() -> None:
            try:
                assert proc.stdin is not None
                # Always UTF-8, byte-exact — never the process locale.
                proc.stdin.write(payload.encode("utf-8"))
            except OSError:
                pass
            finally:
                try:
                    if proc.stdin is not None:
                        proc.stdin.close()
                except OSError:
                    pass

        writer = threading.Thread(target=_feed, daemon=True)
        writer.start()
        try:
            returncode = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            kill_process_tree(proc)
            raise
        finally:
            writer.join(timeout=1.0)

        errfile.seek(0)
        stderr_text = errfile.read().decode("utf-8", errors="replace")

    return returncode, stderr_text


def _copy_last_response(cli: "AgentaoCLI") -> None:
    if cli.last_response is None:
        console.print("\n[warning]No response to copy yet.[/warning]\n")
        return

    last_error: Optional[str] = None
    for cmd in _CLIPBOARD_COMMANDS:
        try:
            returncode, stderr_text = _run_clipboard_command(
                cmd, cli.last_response, _CLIPBOARD_TIMEOUT
            )
        except FileNotFoundError:
            continue  # utility not installed — try the next one
        except subprocess.TimeoutExpired:
            last_error = f"{cmd[0]} timed out after {_CLIPBOARD_TIMEOUT:g}s"
            continue
        except OSError as e:
            last_error = f"{cmd[0]}: {e}"
            continue

        if returncode == 0:
            console.print("\n[cyan]Copied to clipboard.[/cyan]\n")
            return
        last_error = stderr_text.strip() or f"{cmd[0]} exited {returncode}"

    if last_error is None:
        console.print(
            "\n[error]No clipboard utility found (pbcopy/xclip/xsel).[/error]\n"
        )
    else:
        # ``last_error`` carries raw child stderr. Rich parses any
        # ``[token]`` as markup, so an unescaped bracketed path in it
        # (``xclip: [/dev/null] not writable``) raises MarkupError out of
        # this function and the real diagnostic is lost behind a parse
        # error. Escape it, as every other untrusted interpolation does.
        console.print(
            f"\n[error]Copy failed: {markup_escape(last_error)}[/error]\n"
        )


def _handle_plan_approval(cli: "AgentaoCLI") -> None:
    _plan_draft = cli._plan_controller.show_draft()
    if _plan_draft:
        console.print(f"\n[dim]{cli._plan_session.current_plan_path}[/dim]\n")
        console.print(Markdown(_plan_draft) if cli.markdown_mode else _plan_draft)
        console.print()
    console.print("[bold magenta]Execute this plan?[/bold magenta] [dim][y/N][/dim] ", end="")
    try:
        _key = readchar.readkey()
        console.print()
        if _key in ("y", "Y"):
            leave_plan_mode(cli)
            cli._plan_session.reset()
            from ..permissions import PermissionMode as _PM
            if cli.current_mode == _PM.READ_ONLY:
                from ..runtime.permission_mode import apply_permission_mode
                cli.current_mode = _PM.WORKSPACE_WRITE
                # Not ``_apply_mode``: ``allow_all_tools`` was just restored
                # from before plan mode and must survive. The helper still
                # moves both switches and records the transition.
                apply_permission_mode(
                    cli.agent, _PM.WORKSPACE_WRITE, cause="cli-plan-implement",
                )
                cli.readonly_mode = False
                if cli.allow_all_tools:
                    # The grant goes on over the mode just switched to, so a
                    # later ``/sessions resume`` restores it, not read-only.
                    cli._pre_grant_mode = _PM.WORKSPACE_WRITE
            console.rule("[bold green]Assistant[/bold green]", style="green")
            cli.current_status = console.status("[bold yellow]Thinking...", spinner="dots")
            cli.current_status.start()
            try:
                _exec_response = cli.agent.chat("Now implement the plan. Follow the steps you outlined above.")
                cli.last_response = _exec_response
            finally:
                end_thinking(cli, restart_status=False)
                if cli.current_status:
                    cli.current_status.stop()
                cli.current_status = None
                checkpoint_session(cli)
            console.print()
            _print_final_response(cli, _exec_response)
            _pf = cli._plan_session.current_plan_path
            if _pf.exists():
                cli._plan_controller._archive_plan()
                _pf.unlink()
                console.print(f"[dim]Plan executed and archived.[/dim]\n")
        else:
            cli._plan_controller.reject_approval()
            console.print("[dim]Plan not approved. Continue refining or /plan implement when ready.[/dim]\n")
    except (KeyboardInterrupt, EOFError):
        cli._plan_controller.reject_approval()
        console.print()


# ── /goal continuation loop ─────────────────────────────────────────────


def _continuation_prompt(goal) -> str:
    """Per-turn nudge driving the agent toward the objective."""
    return (
        "Continue working toward this goal:\n\n"
        f"<goal>\n{goal.objective}\n</goal>\n\n"
        "Keep making concrete progress. When the objective is fully achieved, call "
        "the update_goal tool with status='complete'. If you are genuinely blocked "
        "and cannot proceed without the user (missing credentials, an ambiguous "
        "decision that is the user's to make), call update_goal with "
        "status='blocked' and explain what you need. Otherwise keep going — do not "
        "stop merely to ask whether to continue."
    )


def _wrap_up_prompt(goal) -> str:
    """Final turn when a budget cap trips (codex budget_limit.md, token text removed)."""
    return (
        "You have reached this goal's time/turn budget. Do not start new "
        "substantive work. Summarize the progress made toward this goal, list the "
        "remaining work or blockers, and give the user a clear next step.\n\n"
        f"<goal>\n{goal.objective}\n</goal>"
    )


# Sentinel returned by ``Agentao.chat()`` when a turn is interrupted with Ctrl-C.
# ``agentao/runtime/turn.py`` absorbs ``KeyboardInterrupt`` and **returns** this
# string instead of propagating it, so the goal loop must detect a pause by the
# return value, not by catching an exception around ``chat()``.
_INTERRUPT_SENTINEL = "[Interrupted by user]"


def _was_interrupted(response) -> bool:
    return isinstance(response, str) and response.strip() == _INTERRUPT_SENTINEL


def _print_final_response(cli: "AgentaoCLI", response) -> None:
    """Print a turn's returned text the way the display mode wants it.

    Markdown mode renders only this text (the stream is not shown live), so
    for a Ctrl+C it first renders what the model had said before the
    interrupt — ``runtime/turn.py`` keeps that text in history, and without
    this the user would never see it. Plain mode already streamed it.
    """
    if not cli.markdown_mode:
        console.print(response)
        return
    if _was_interrupted(response):
        from ..runtime.turn import interrupted_partial

        messages = getattr(cli.agent, "messages", None)
        last = messages[-1] if isinstance(messages, list) and messages else None
        partial = interrupted_partial(last.get("content")) if isinstance(last, dict) else None
        if partial:
            console.print(Markdown(partial))
    console.print(Markdown(response))


def _staged_images_payload(cli: "AgentaoCLI"):
    """Build the ``/image``-staged payload for the first goal turn — WITHOUT
    clearing it.

    Mirrors ``run_loop``'s consume-on-success contract: staged images are
    cleared only *after* a turn returns, so an interrupted/failed first goal
    turn leaves them staged for ``/goal resume`` to resend (rather than losing
    a multimodal goal's image context). The caller clears ``cli._staged_images``
    once the first turn has returned successfully. Returning the payload here
    also stops the images from silently leaking onto the next *normal* turn
    after the goal ends.
    """
    staged = getattr(cli, "_staged_images", None)
    if not staged:
        return None
    return [
        {
            "data": img["data"],
            "mimeType": img["mimeType"],
            "_source": img.get("_source") or img.get("_label", "image"),
        }
        for img in staged
    ]


def _run_agent_turn(cli: "AgentaoCLI", message: str, images=None) -> str:
    """Drive one agent turn with the same rendering as the main loop.

    Mirrors ``run_loop``'s spinner / streaming / markdown handling — including
    the ``_streaming_started`` reset on error and the post-turn ACP-inbox flush,
    both of which the first extraction had dropped.
    """
    console.rule("[bold green]Assistant[/bold green]", style="green")
    cli.current_status = console.status("[bold yellow]Thinking…", spinner="dots")
    cli.current_status.start()
    try:
        response = cli.agent.chat(message, images=images)
        cli.last_response = response
        try:
            stats = cli.agent.context_manager.get_usage_stats(cli.agent.messages)
            cli._cached_ctx_pct = stats.get("usage_percent", 0.0)
        except Exception:
            pass
    except Exception:
        cli._streaming_started = False
        raise
    finally:
        end_thinking(cli, restart_status=False)
        if cli.current_status:
            cli.current_status.stop()
        cli.current_status = None
        checkpoint_session(cli)

    if cli._streaming_started:
        import sys
        sys.stdout.write("\n")
        sys.stdout.flush()
        cli._streaming_started = False
    else:
        console.print()
        _print_final_response(cli, response)

    cli._flush_acp_inbox()
    _report_memory_problems(cli)
    _report_tool_exclusions(cli)
    return response


def _report_memory_problems(cli: "AgentaoCLI") -> None:
    """Print each new notice about a memory store the session cannot use.

    Before the prompt (so a startup fallback shows before the first turn) and
    after every goal turn. A ``MagicMock`` agent answers every attribute, so
    only a real list of strings is printed.
    """
    agent = getattr(cli, "agent", None)
    take = getattr(getattr(agent, "memory_manager", None), "take_store_problems", None)
    if not callable(take):
        return
    try:
        problems = take()
    except Exception:
        return
    if not isinstance(problems, list):
        return
    from rich.markup import escape

    for problem in problems:
        if isinstance(problem, str):
            console.print(f"\n[warning]{escape(problem)}[/warning]\n")


def _report_tool_exclusions(cli: "AgentaoCLI") -> None:
    """Say when MCP tools stop or start being offered on this endpoint (D8).

    Before each prompt, so a startup exclusion shows before the first turn,
    and a ``/model`` switch or a refresh during a turn shows right after it.
    Only a change is printed, never the same set again. A tool counts as
    available again only while it is still registered: one a refresh removed
    is announced as neither (``exclusion_change``). The tools are named in
    ``/mcp verbose`` and ``agentao.log``. ``isinstance`` on the answer: a
    ``MagicMock`` agent answers every attribute.
    """
    from ..runtime.tool_availability import ToolAvailability, exclusion_change

    agent = getattr(cli, "agent", None)
    probe = getattr(agent, "_tool_availability", None)
    if not callable(probe):
        return
    try:
        avail = probe()
        registered = set(agent.tools.tools)
    except Exception:
        return
    if not isinstance(avail, ToolAvailability):
        return
    if avail.host_tools:
        # The host supplies its own tool definitions: the runtime cannot say
        # what is offered, so it announces nothing, and the last set shown
        # stays the one to compare with when the takeover ends.
        return
    shown = getattr(cli, "_shown_excluded", None)
    if not isinstance(shown, frozenset):
        shown = frozenset()
    left, back = exclusion_change(shown, avail.excluded, registered)
    cli._shown_excluded = avail.excluded
    if left:
        n = len(left)
        console.print(
            f"\n[warning]MCP: {n} tool{'s' if n != 1 else ''} unavailable on this "
            "endpoint. Run /mcp verbose for details.[/warning]\n"
        )
    if back:
        n = len(back)
        console.print(
            f"\n[cyan]MCP: {n} tool{'s are' if n != 1 else ' is'} available again.[/cyan]\n"
        )


#: Consecutive automatic continuations that produced nothing before the loop
#: stops the goal. The budget caps (``--turns`` / ``--for``) bound how much a
#: goal may *do*; this bounds how long it may do *nothing*, which is the
#: orthogonal runaway a turn cap cannot see — and which `--unbounded` (or the
#: documented ``default_max_turns: 0``) leaves with no bound at all.
_MAX_EMPTY_CONTINUATIONS = 3

#: The classifications that mean "this turn produced nothing to act on".
#: Deliberately **not** the whole answerless family: a ``max_iterations`` /
#: ``doom_loop`` / ``length_truncated`` turn did work and hit a ceiling, so
#: counting it here would turn a busy goal into a blocked one. ``hook_stop`` is
#: in, but the ``tool_count`` reset covers it: a ``PostToolUse`` stop ran its
#: tools and is progress, while a ``UserPromptSubmit`` block ran nothing — a
#: hook refusing every continuation prompt would otherwise reset the streak
#: and keep an ``--unbounded`` goal re-sending it forever (codex #52640's
#: class). ``llm_error`` is in: three consecutive ones
#: are already twelve-plus failed attempts behind the retry layer, which is a
#: provider problem the user has to see rather than one to spend a budget on.
#:
#: Values are the runtime's ``INCOMPLETE_*`` constants
#: (agentao/runtime/chat_loop/_runner.py), kept as **literals** for the reason
#: ``cli/run.py::_INCOMPLETE_OUTCOMES`` gives: the CLI does not import runtime
#: internals at module scope. A parity test binds this set to the runtime's, so
#: the duplication cannot drift.
_NO_PROGRESS_REASONS = frozenset({
    "no_output", "reasoning_only", "hook_stop", "llm_error",
})

#: What to check, per reason, in the line that reports a no-progress stop.
_NO_PROGRESS_HINT = "Check the model or provider"
_NO_PROGRESS_HINTS = {"hook_stop": "Check your UserPromptSubmit hooks"}

#: The one member of that set for which tool calls are **not** a reset. See
#: :func:`_no_progress_reason`.
_LLM_ERROR_REASON = "llm_error"


def _no_progress_reason(cli: "AgentaoCLI") -> Optional[str]:
    """The last turn's classification when the turn produced nothing, else None.

    **Do not replace this with an emptiness check on the returned text.** An
    empty final answer never reaches the caller as an empty string: the chat
    loop substitutes a placeholder to keep history valid
    (``runtime/chat_loop/_runner.py``), so ``not response.strip()`` is
    permanently false and the streak would never advance.

    Reads a **string from a closed set**, never a truthy value, and requires
    ``tool_count`` to be a real ``int``: a ``MagicMock`` agent answers every
    attribute, and a host (or test double) that never populates ``last_turn``
    has to degrade to "made progress" rather than to a blocked goal.

    A turn that called tools counts as progress even when it ended without an
    answer — it acted on the world, which is the same reset condition the
    budget caps already respect. **That excuse does not extend to
    ``llm_error``**: ``tool_count`` accumulates across a turn's iterations
    (``runtime/turn.py`` resets it per *turn*, not per iteration), so one
    successful tool call before the provider started failing would reset the
    streak on every later turn too, and the goal would spin on a dead provider
    forever — the exact runaway ``llm_error`` is in the set to bound.
    """
    outcome = getattr(cli.agent, "last_turn", None)
    reason = getattr(outcome, "incomplete_reason", None)
    if not (isinstance(reason, str) and reason in _NO_PROGRESS_REASONS):
        return None
    if reason == _LLM_ERROR_REASON:
        return reason
    tool_count = getattr(outcome, "tool_count", 0)
    if isinstance(tool_count, int) and tool_count > 0:
        return None
    return reason


def run_goal_continuation(cli: "AgentaoCLI", goal, *, _run_turn=None) -> None:
    """Host-owned outer continuation loop for an active ``/goal``.

    Generalizes the one-shot post-plan-mode ``chat()`` (see
    ``_handle_plan_approval``) into a sustained ``while goal.is_active`` loop:
    drive the agent toward ``goal.objective``, injecting the ``update_goal``
    tool so the agent can mark the goal complete/blocked, and stop on a
    complete/blocked status or a tripped time/turn budget (one final wrap-up
    turn). Deliberately NOT built on the plugin ``Stop`` / ``force_continue``
    path (hard-capped at 3 under `agentao-v1`, 8 for a `claude-code@profile-1` rule; injects a visible user message) — the host owns the
    stop condition. See ``docs/design/codex-goal-mechanism-review.md`` §F.

    ``_run_turn`` is an injection seam for tests; production passes ``None`` and
    the real agent turn (with rendering) is used.
    """
    import time as _time

    from ..tools.goal import UpdateGoalTool
    from .goal_state import GoalStatus, budget_summary, save_goal

    project_root = Path(cli.agent.working_directory or Path.cwd())
    _warned = {"persist": False}

    def persist() -> None:
        if not save_goal(goal, project_root) and not _warned["persist"]:
            _warned["persist"] = True
            console.print(
                "\n[warning]Could not persist goal state to .agentao/goal.json "
                "(read-only dir or full disk); progress will not survive a "
                "restart.[/warning]\n"
            )

    if _run_turn is not None:
        run_turn = _run_turn
    else:
        # The first turn carries any /image-staged images; they are cleared only
        # AFTER it returns successfully (mirroring run_loop) so an interrupted /
        # failed first turn leaves them staged for /goal resume. Later turns
        # carry no images.
        _pending_images = _staged_images_payload(cli)
        _first_done = {"v": False}

        def run_turn(msg):
            if _first_done["v"]:
                return _run_agent_turn(cli, msg, images=None)
            response = _run_agent_turn(cli, msg, images=_pending_images)
            # Consume the staged images only on a *genuinely* successful first
            # turn — not if it raised (handled above by propagation) and not if
            # it was interrupted (chat() returns the sentinel rather than
            # raising). An interrupted/failed first turn keeps them staged so
            # /goal resume can resend the image context.
            if not _was_interrupted(response):
                if getattr(cli, "_staged_images", None):
                    cli._staged_images = []
                _first_done["v"] = True
            return response

    # Snapshot a pre-existing tool of the same name so a host that ships its own
    # ``update_goal`` is restored — not permanently clobbered by replace+remove.
    registry = getattr(cli.agent, "tools", None)
    prior_tool = registry.tools.get("update_goal") if registry is not None else None

    cli.agent.add_tool(UpdateGoalTool(goal, persist), replace=True)
    interrupted = False
    empty_streak = 0
    no_progress_reason = None
    try:
        while goal.is_active:
            # Budget pre-check: a tripped cap ends with exactly one wrap-up turn.
            if goal.budget_tripped():
                goal.mark_limit_reached()
                persist()
                console.print(
                    f"\n[warning]Goal budget reached ({budget_summary(goal)}); "
                    "wrapping up.[/warning]\n"
                )
                started = _time.monotonic()
                run_turn(_wrap_up_prompt(goal))
                goal.time_used_seconds += _time.monotonic() - started
                persist()
                break

            message = goal.objective if goal.turns_used == 0 else _continuation_prompt(goal)
            started = _time.monotonic()
            response = run_turn(message)
            goal.turns_used += 1
            goal.time_used_seconds += _time.monotonic() - started
            persist()

            # chat() absorbs Ctrl-C and returns the interrupt sentinel rather
            # than raising, so a pause is detected by the return value.
            if _was_interrupted(response):
                if goal.is_active:
                    goal.pause()
                persist()
                interrupted = True
                break

            # The agent may have called update_goal this turn (sets goal.status).
            if goal.status in (GoalStatus.COMPLETE, GoalStatus.BLOCKED):
                break

            # No-progress guard. Checked *after* the status break so a turn that
            # both produced nothing and called update_goal is settled by the
            # agent's own verdict, not by this one.
            reason = _no_progress_reason(cli)
            if reason is None:
                empty_streak = 0
                continue
            empty_streak += 1
            if empty_streak >= _MAX_EMPTY_CONTINUATIONS:
                goal.mark_blocked()
                persist()
                # Carried to the outcome report rather than printed here: the
                # generic `blocked` line would otherwise follow it and say "it
                # needs your input", misattributing a host-set block to the
                # agent — which is the one thing this guard exists to tell
                # apart from a model that answered nothing.
                no_progress_reason = reason
                break
    except KeyboardInterrupt:
        # Belt-and-suspenders: a Ctrl-C that escapes chat() (between turns, in
        # rendering, or a test stub) pauses rather than stranding the goal.
        if goal.is_active:
            goal.pause()
        persist()
        interrupted = True
    except Exception:
        # Don't strand an ACTIVE goal on a turn error — pause so /goal resume
        # can pick it back up after the user addresses the failure.
        if goal.is_active:
            goal.pause()
            persist()
        raise
    finally:
        if prior_tool is not None:
            cli.agent.add_tool(prior_tool, replace=True)
        else:
            cli.agent.remove_tool("update_goal")

    if interrupted:
        console.print(
            "\n[warning]Goal paused. Resume with /goal resume.[/warning]\n"
        )
    else:
        _report_goal_outcome(goal, no_progress_reason=no_progress_reason)


def _report_goal_outcome(goal, *, no_progress_reason: Optional[str] = None) -> None:
    from .goal_state import GoalStatus, budget_summary

    if goal.status == GoalStatus.COMPLETE:
        console.print(
            f"\n[success]✓ Goal complete.[/success] [dim]({budget_summary(goal)})[/dim]\n"
        )
    elif goal.status == GoalStatus.BLOCKED:
        if no_progress_reason is not None:
            # The *host loop* blocked this goal, not the agent. "It needs your
            # input" would name the wrong actor and send the user looking for a
            # question that was never asked — the model answered nothing, or
            # the provider is down. One message, naming the actual cause.
            console.print(
                f"\n[warning]⊘ Goal stopped after {_MAX_EMPTY_CONTINUATIONS} "
                f"consecutive turns with no progress ({no_progress_reason}). "
                f"{_NO_PROGRESS_HINTS.get(no_progress_reason, _NO_PROGRESS_HINT)}, "
                "then /goal resume.[/warning]\n"
            )
        else:
            console.print(
                "\n[warning]⊘ Goal blocked — it needs your input. Address it, then "
                "/goal resume.[/warning]\n"
            )
    elif goal.status == GoalStatus.LIMIT_REACHED:
        console.print(
            f"\n[warning]■ Goal budget reached ({budget_summary(goal)}). Re-budget "
            "with /goal budget --turns <n> / --for <d>, or /goal clear.[/warning]\n"
        )
