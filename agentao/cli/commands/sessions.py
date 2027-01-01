"""``/sessions`` and ``resume_session`` — saved-session management.

``handle_sessions_command`` dispatches list/resume/rename/clone/delete; ``resume_session``
is also exported separately because ``cli.entrypoints`` calls it directly
when the user passes ``--resume`` on launch (no slash-command parse).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Optional

from rich.text import Text

from ...security.terminal_text import sanitize_terminal_text
from .._globals import console, inert, plain_text, split_subcommand, unknown_subcommand
from .._keys import read_key
from ..list_picker import one_line
from ..plan_mode import in_plan_mode
from ._session_match import NoUniqueSession, match_session, session_key, shown_ids

if TYPE_CHECKING:
    from ..app import AgentaoCLI

# Same cap as a derived title (``embedding/sessions.py::_TITLE_MAX_CHARS``).
_NAME_MAX_CHARS = 60


def _shown(prefix: str, title: str, style: str) -> Text:
    """``prefix`` + a session title, as ``Text``, not markup.

    The title comes from a user message or a name the user typed, so it may
    hold ``[...]`` or end in backslashes, which ``rich.markup.escape`` does
    not round-trip.
    """
    return Text.assemble(prefix, sanitize_terminal_text(title), style=style)


def _rename_session(cli: AgentaoCLI, raw: str) -> None:
    """``/sessions rename <name>`` — name the current session (#663)."""
    from ..session import checkpoint_session, set_session_name

    # Split first: the sanitizer drops ``\r``, ``\v`` and ``\f`` outright,
    # which would join the words they separated.
    name = " ".join(sanitize_terminal_text(" ".join(raw.split())).split())
    if not name:
        console.print("\n[error]Usage: /sessions rename <name>[/error]\n")
        return
    cut = len(name) > _NAME_MAX_CHARS
    name = name[:_NAME_MAX_CHARS].rstrip()
    set_session_name(cli, name)
    console.print()
    if not cli.agent.messages:
        # An empty session is never written; the name goes with the first save.
        console.print(_shown("Session named: ", name, "success"))
        console.print("[dim]It is saved with the first message.[/dim]")
    elif checkpoint_session(cli):
        console.print(_shown("Session renamed: ", name, "success"))
    else:
        console.print(_shown("Session renamed for now: ", name, "warning"))
        console.print(
            "[warning]Saving it failed (see agentao.log); "
            "the next save retries.[/warning]"
        )
    if cut:
        console.print(f"[dim](cut to {_NAME_MAX_CHARS} characters)[/dim]")
    console.print()


def _clone_session(cli: AgentaoCLI, prefix: str) -> None:
    """``/sessions clone [id]`` — save a resumable copy, stay in this session (#666)."""
    from pathlib import Path

    from ...embedding.sessions import (
        SessionLimitReached,
        clone_agent_session,
        clone_saved_session,
        list_sessions,
    )
    from ..session import session_name

    root = cli.agent.working_directory

    def refuse(text: str) -> None:
        console.print()
        console.print(Text(sanitize_terminal_text(text), style="warning"))
        console.print()

    try:
        if not prefix:
            if not cli.agent.messages:
                return refuse("Nothing to copy yet: the conversation is empty.")
            path, sid = clone_agent_session(
                cli.agent, project_root=root, source_name=session_name(cli),
            )
            source = "this session"
        else:
            try:
                info = match_session(list_sessions(project_root=root), prefix)
            except NoUniqueSession as exc:
                return refuse(str(exc))
            source_sid = session_key(info)
            try:
                path, sid = clone_saved_session(Path(info["path"]), project_root=root)
            except ValueError as exc:
                return refuse(f"Not copied: session {source_sid[:8]}: {exc}.")
            source = f"session {inert(source_sid[:8])}"
    except SessionLimitReached as exc:
        return refuse(
            f"Not copied: {exc}, and a copy would push the oldest one out. "
            "Delete one with /sessions delete <id> first."
        )
    except OSError as exc:
        return refuse(f"Not copied: {exc}")

    console.print()
    console.print(Text(f"Copied {source} to new session {sid[:8]} ({path.name}).", style="success"))
    console.print(f"[dim]You are still in the current session. Resume the copy with /sessions resume {sid[:8]}.[/dim]")
    console.print("[dim]Both share this project's working directory and memory.[/dim]")
    console.print()


def session_choices(cli: AgentaoCLI) -> list[tuple[str, str]]:
    """``(id, title)`` of each saved session, for completion.

    Completion runs on every key, and the files can be large, so they are read
    again only when one of them changed.
    """
    from ...embedding.sessions import _all_session_files, list_sessions

    root = cli.agent.working_directory
    key = [(f.name, f.stat().st_mtime_ns) for f in _all_session_files(root)]
    cached = getattr(cli, "_session_choices", None)
    if cached is not None and cached[0] == key:
        return cached[1]
    newest: dict[str, dict] = {}
    for s in list_sessions(project_root=root):
        newest.setdefault(session_key(s), s)
    choices = [
        (shown, one_line(s.get("title")))
        for shown, s in zip(shown_ids(newest.values()), newest.values())
    ]
    cli._session_choices = (key, choices)
    return choices


def handle_sessions_command(cli: AgentaoCLI, args: str) -> None:
    """Handle /sessions command."""
    from ...embedding.sessions import (
        AmbiguousSessionId,
        _all_session_files,
        delete_all_sessions,
        delete_session,
        format_session_time_local,
        list_sessions,
    )

    project_root = cli.agent.working_directory

    if not args.strip():
        from .skills import _interactive_terminal

        sessions = list_sessions(project_root=project_root) if _interactive_terminal() else []
        if sessions:
            from pathlib import Path

            from ..session import _checkpoint_file
            from ..session_picker import pick_session

            chosen = pick_session(sessions, cli.current_session_id)
            if chosen is None:
                return
            live = _checkpoint_file(cli)
            if live is not None and Path(chosen["path"]) == Path(live):
                # The list opens on this row. Loading it again would only lose
                # what the file does not hold: grants, active skills, agents.
                console.print("\n[info]You are already in this session.[/info]\n")
                return
            resume_session(cli, chosen=chosen)
            return

    sub, sub_arg = split_subcommand(args, default="list")

    if sub in ("", "list"):
        sessions = list_sessions(project_root=project_root)
        if not sessions:
            console.print("\n[warning]No saved sessions found.[/warning]\n")
            return
        console.print(f"\n[info]Saved Sessions ({len(sessions)}):[/info]\n")
        by_key = {session_key(s): s for s in sessions}
        # Long enough to tell the sessions apart: resume refuses a shared prefix.
        shown = dict(zip(by_key, shown_ids(by_key.values())))
        for s in sessions:
            # Every value is from a session file, which is untrusted text.
            console.print(Text("  • ").append_text(plain_text(shown[session_key(s)], "cyan")))
            if s.get("title"):
                console.print(_shown("    ", s["title"], "bold"))
            console.print(Text("    Model: ").append_text(plain_text(s["model"], "dim")).append(
                f"  Messages: {s['message_count']}"))
            if s.get("created_at"):
                created = format_session_time_local(s["created_at"])
                updated = format_session_time_local(s.get("updated_at"))
                console.print(plain_text(f"    Created: {created}  Updated: {updated}"))
            else:
                console.print(plain_text(f"    Saved: {format_session_time_local(s['timestamp'])}"))
            if isinstance(s["active_skills"], list) and s["active_skills"]:
                console.print(plain_text(f"    Skills: {', '.join(map(str, s['active_skills']))}"))
            console.print()
        console.print("[info]Usage:[/info] /sessions resume <id>  or  /sessions rename <name>  or  /sessions clone [id]  or  /sessions delete <id>  or  /sessions delete all\n")

    elif sub == "resume":
        resume_session(cli, sub_arg or None)

    elif sub == "rename":
        _rename_session(cli, sub_arg)

    elif sub == "clone":
        _clone_session(cli, sub_arg.strip())

    elif sub == "delete":
        if sub_arg == "all":
            # Not ``list_sessions``: it skips unreadable files, which are deleted too.
            files = _all_session_files(project_root)
            if not files:
                console.print("\n[warning]No saved sessions to delete.[/warning]\n")
                return
            console.print(f"\n[warning]Delete all {len(files)} saved session file(s)? Press 1 to confirm, any other key to cancel.[/warning]")
            key = read_key()
            if key == "1":
                count = delete_all_sessions(project_root=project_root)
                console.print(f"\n[success]Deleted {count} session file(s).[/success]\n")
            else:
                console.print("\n[info]Cancelled.[/info]\n")
            return
        if not sub_arg:
            console.print("\n[error]Usage: /sessions delete <session-id>  or  /sessions delete all[/error]\n")
            return
        try:
            deleted = delete_session(sub_arg, project_root=project_root)
        except (AmbiguousSessionId, OSError) as exc:
            # The ids come from the session files, which are untrusted text.
            what = "Not deleted" if isinstance(exc, AmbiguousSessionId) else "Not fully deleted"
            console.print()
            console.print(Text(sanitize_terminal_text(f"{what}: {exc}"), style="error"))
            console.print()
            return
        if deleted:
            console.print(f"\n[success]Session '{sub_arg}' deleted.[/success]\n")
        else:
            console.print(f"\n[warning]Session '{sub_arg}' not found.[/warning]\n")

    else:
        console.print(unknown_subcommand(sub))
        console.print("[info]Available: /sessions list | /sessions resume <id> | /sessions rename <name> | /sessions clone [id] | /sessions delete <id> | /sessions delete all[/info]\n")


def _mode_before_grant(cli: AgentaoCLI):
    """The mode in force when "2" was pressed; the saved mode if it was not recorded."""
    from ...permissions import PermissionMode, _saved_permission_mode

    mode = getattr(cli, "_pre_grant_mode", None)
    if isinstance(mode, PermissionMode) and mode not in (
        PermissionMode.FULL_ACCESS, PermissionMode.PLAN,
    ):
        return mode
    saved_mode, _ = _saved_permission_mode(cli._load_settings())
    return saved_mode


def _drop_session_grant(cli: AgentaoCLI):
    """End the "2 = allow all this session" grant; return the mode now in force, else None.

    The grant belongs to the conversation it was given in, and a resumed one
    is another conversation. The mode restored is the one in force when "2"
    was pressed (``cli/transport.py`` records it), else the saved mode: the
    grant is never saved to the project settings, which are not touched here.

    Inside ``/plan`` the grant can be in two places, and both are dropped:
    held for plan exit (``_plan_held_grant``), and live (``allow_all_tools``).
    The prompt gives no grant during plan, so a live one there is unexpected;
    it is still dropped, and the engine goes back to the PLAN preset.
    """
    from ...permissions import PermissionMode
    from ...runtime.permission_mode import apply_permission_mode

    # Only a real ``True`` is a grant: a duck-typed CLI answers any attribute.
    held = getattr(cli, "_plan_held_grant", None) is True
    live = getattr(cli, "allow_all_tools", None) is True
    if not (held or live):
        return None
    cli._plan_held_grant = False
    if live:
        before = _mode_before_grant(cli)
        cli.allow_all_tools = False
        cli.current_mode = before
        # Not ``_apply_mode``: that would save the mode. Inside
        # ``/plan`` the engine goes back to the PLAN preset.
        engine_mode = PermissionMode.PLAN if in_plan_mode(cli) else before
        apply_permission_mode(cli.agent, engine_mode, cause="cli-resume")
        cli.readonly_mode = engine_mode == PermissionMode.READ_ONLY
    cli._pre_grant_mode = None
    # A held grant already left ``current_mode`` at the mode under it.
    return cli.current_mode


def resume_session(
    cli: AgentaoCLI,
    session_id: Optional[str] = None,
    *,
    at_launch: bool = False,
    chosen: Optional[dict] = None,
) -> None:
    """Load a previously saved session into the current agent.

    ``at_launch`` distinguishes the two callers, which owe **different**
    lifecycle events (``docs/design/session-lifecycle-source-vs-codex.md`` §6.2):

    - ``agentao --resume`` (``at_launch=True``): no session has begun, so there
      is no ``SessionEnd`` to fire, and ``run_loop`` is about to dispatch the
      one ``SessionStart``. This path only leaves the one-shot marker that tells
      it to report ``resume`` instead of ``startup`` — and leaves it **only on
      success**, so a failed startup resume still reports ``startup`` for the
      real new session that begins anyway.
    - interactive ``/sessions resume`` (the default): the current session ends
      and a different one starts, so both events fire, in that order, carrying
      the **old** and **new** session ids respectively.

    ``chosen`` is the ``list_sessions`` entry picked from a list. That exact
    file is read: its name can also be the id of a newer session, when ACP
    resumed a file without an id and saved it under its name.

    Every early return below is a failed load, and dispatches nothing.
    """
    import uuid as _uuid_mod

    from pathlib import Path

    from ...embedding.sessions import (
        _read_session_file,
        list_sessions,
        load_session,
        restore_agent_skills,
    )
    from ...runtime.model import purge_thinking_artifacts

    project_root = cli.agent.working_directory
    sessions = [chosen] if chosen else list_sessions(project_root=project_root)
    if not sessions:
        console.print("\n[error]No saved sessions found.[/error]\n")
        return

    if chosen:
        match = chosen
    elif session_id:
        try:
            match = match_session(sessions, session_id)
        except NoUniqueSession as exc:
            console.print(plain_text(f"\n{exc}\n", "error"))
            return
    else:
        match = sessions[0]  # newest

    try:
        if chosen:
            _sid, messages, model, active_skills = _read_session_file(Path(chosen["path"]))
        else:
            messages, model, active_skills = load_session(match["id"], project_root=project_root)
    except (OSError, ValueError) as e:
        # ``OSError`` (``FileNotFoundError`` is one) and ``ValueError`` — the
        # same pair ``acp/session_load.py::resume_session_on_new`` catches, and
        # for the same reason. ``ValueError`` covers ``json.JSONDecodeError``
        # (a truncated or hand-edited file) *and* the not-an-object shape
        # ``load_session_record`` now normalizes into one; ``OSError`` covers
        # the unreadable file ``FileNotFoundError`` alone missed. It has to be
        # caught *here* rather than left to the caller, because the launch path
        # has no caller that survives it:
        # ``entrypoints.main`` wraps this in the fatal-error handler and exits 1,
        # which would turn one corrupt file into "``--resume`` cannot start the
        # CLI at all". The documented contract is that a failed startup resume
        # starts a normal session and reports ``startup``
        # (``docs/reference/configuration.md`` §11).
        console.print(plain_text(f"\nCould not resume session: {e}\n", "error"))
        return

    # A session-only project trust grant does not pass to another session
    # (design §4): ask before anything of the current session is replaced.
    if not at_launch:
        from .trust import confirm_session_switch
        if not confirm_session_switch(cli):
            return

    # The load succeeded, so the outgoing session is really ending. Fired here,
    # before any state is replaced, so the event still describes the session
    # being left. ``at_launch`` has no outgoing session, so it fires nothing.
    #
    # **Hooks only, symmetrically with the incoming side below.** The full
    # ``on_session_end`` would also persist the outgoing conversation, which
    # this command has never done and which is not free: ``save_session`` never
    # reuses a file for an existing session id, so every resume would write a
    # new one and ``_rotate_sessions`` would evict the oldest. Saving on resume
    # may well be the better product behaviour, but it is a separate decision
    # from reporting the event, and bundling it here would smuggle an eviction
    # site in behind a conformance fix.
    if not at_launch:
        from ..session import _dispatch_session_end_hooks
        _dispatch_session_end_hooks(cli, reason="resume")
        # Same reason ``_reset_session`` does it: the hook one-shot diagnostic
        # registry is keyed by session id, and the outgoing id is about to go
        # out of scope for good. Without this, every ``/sessions resume``
        # strands a bucket under a key nothing can reach for the life of the
        # process — the leak the reset path exists to avoid, on a boundary that
        # only became one when this command started reporting it.
        try:
            from ...plugins.hooks._diagnostics import clear_session
            clear_session(cli.current_session_id)
        except Exception:  # pragma: no cover - never block a resume
            pass

    cli.agent.messages = messages
    loaded_count = len(messages)
    # History was replaced wholesale; the Tier-1 token anchor describes the
    # prior conversation's prefix and must not survive into the resumed one.
    cli.agent.context_manager.invalidate_token_anchor()
    # Same cutoff ``clear_history()`` applies for ``/clear`` and ``/new``: a
    # background agent launched in the conversation being left must not
    # report into the one being resumed. The chat loop drains the queue into
    # whatever history exists at the next turn, and resume replaces that
    # history without going through ``clear_history()``.
    detached_agents = 0
    bg_store = getattr(cli.agent, "bg_store", None)
    if bg_store is not None:
        bg_store.start_new_conversation()
        detached_agents = bg_store.count_in_flight()
    # Same reasoning applies to the saved conversation's thinking artifacts.
    # Because the persisted model is deliberately not restored (see below),
    # a resumed session is a model switch in everything but name — the
    # reasoning_content and thought_signatures on disk were minted by
    # whatever model that session ran, and are replayed to whatever model
    # this process is bound to.
    purge_thinking_artifacts(cli.agent.messages)
    # Intentionally do NOT restore the persisted model. A session stores only
    # the model *name*, not its provider (api_key / base_url never touch disk).
    # Re-binding the name onto whatever provider the current process happens to
    # use yields an inconsistent (provider, model) pair — e.g. a model saved
    # under provider A that does not exist on the now-current provider B, which
    # only fails on the next LLM call. Keep the current process's already-
    # consistent (provider, model) and surface the saved name for reference.
    # One restore for every loading path (``/sessions resume`` and both ACP
    # entry points) — ``restore_agent_skills`` narrows the untrusted on-disk
    # field and reads the outcome back, because ``activate_skill`` *answers*
    # with an ``Error: ...`` string rather than raising for a skill disabled
    # since the save (#266), and discarding that would leave the "Active
    # skills" line below naming a skill that is not active. It returns the
    # split this command prints, so ``not_restored`` is not re-derived.
    restored_skills, not_restored = restore_agent_skills(
        cli.agent,
        active_skills,
        session_id=session_key(match),
        context="/sessions resume",
    )

    # A file without a usable id (absent, or not a string) gets a new one.
    saved_id = match.get("session_id")
    cli.current_session_id = (
        saved_id if isinstance(saved_id, str) and saved_id else str(_uuid_mod.uuid4())
    )
    cli.agent._session_id = cli.current_session_id
    cli.agent.tool_runner._session_id = cli.current_session_id
    from ..session import set_session_name
    set_session_name(cli, match.get("name"))
    # The loaded history is already on disk, in ``match["path"]``: the next
    # save replaces that file rather than adding a second one for this
    # session. The outgoing session's checkpoint is not this session's to
    # replace, and ``save_session`` refuses a file of another session id.
    from ..session import reset_session_checkpoint
    reset_session_checkpoint(cli, Path(match["path"]) if match.get("path") else None)

    # Restart replay so subsequent turns are recorded under the resumed session.
    try:
        cli.agent.end_replay()
        cli.agent.reload_replay_config()
        cli.agent.start_replay(cli.current_session_id)
    except Exception:
        pass

    # After the replay restart, so the resumed session's replay records the
    # mode change. Only here, past the load: a failed resume keeps the grant.
    dropped_grant_mode = _drop_session_grant(cli)

    if at_launch:
        # ``run_loop`` dispatches; see the docstring.
        cli._pending_session_start_source = "resume"
    else:
        # The incoming session begins here, but ``on_session_start`` is not
        # reused: it would re-derive the session id this function has already
        # resolved out of the loaded file. Its remaining steps are therefore
        # owed explicitly — the ids and the replay restart above, the memory
        # archive here, the hook dispatch last. **The archive is not optional
        # bookkeeping**: it advances ``MemoryManager._session_id``, and without
        # it the abandoned conversation's session summaries stay bound to the
        # resumed one and keep being injected into its prompts. It adopts the
        # resumed id, so the resumed conversation's *own* summaries — already
        # in the loaded history — are not read back as an earlier session's.
        try:
            cli.agent.memory_manager.archive_session(cli.current_session_id)
        except Exception:
            pass
        from ..session import _dispatch_session_start_hooks
        _dispatch_session_start_hooks(cli, source="resume")

    sid_display = cli.current_session_id[:8]
    console.print()
    console.print(_shown(
        f"↩ Resuming session {inert(sid_display)}" + (": " if match.get("title") else ""),
        match.get("title") or "", "success",
    ))
    # ``loaded_count`` is snapshotted above the hook dispatch, not measured
    # here: ``cli.agent.messages`` is this very list object (assigned, not
    # copied), so a ``SessionStart`` hook's ``additionalContext`` lands in it
    # and would otherwise be reported as a loaded message.
    console.print(f"[dim]{loaded_count} messages loaded.[/dim]")
    current_model = cli.agent.get_current_model()
    console.print(f"[dim]Model: {current_model}[/dim]")
    if model and model != current_model:
        console.print(plain_text(
            f"(session was saved on {model}; keeping current model)", "dim"))
    if restored_skills:
        console.print(plain_text(f"Active skills: {', '.join(restored_skills)}", "dim"))
    if not_restored:
        console.print(plain_text(
            f"Not restored: {', '.join(not_restored)} "
            f"(disabled, or no longer discoverable). "
            f"Re-enable with /skills enable <name>.", "warning",
        ))
    if detached_agents:
        console.print(
            f"[warning]{detached_agents} background agent(s) still running from the "
            f"previous session. They will not report into this one — check /agents --all once they finish.[/warning]"
        )
    if dropped_grant_mode is not None:
        # Inside ``/plan`` the mode is still ``plan``; the saved mode applies on exit.
        label = "Permission mode after /plan" if in_plan_mode(cli) else "Permission mode"
        console.print(
            f"[info]The full-access grant from the previous session ended. "
            f"{label}: {dropped_grant_mode.value}.[/info]"
        )
    console.print()
