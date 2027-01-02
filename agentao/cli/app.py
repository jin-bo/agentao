"""AgentaoCLI — the interactive CLI class (slim core).

The class itself holds session state (``current_session_id``,
``current_mode``, ``_acp_manager`` etc.) and wires the agent, plan
controller, permission engine, and prompt session together.

Everything else — display, input loop, status bar, ACP routing, slash
commands, transport and session lifecycle — lives in sibling modules
and is delegated to here.  External callers (``entrypoints``, ``plan
controller``, ``commands``, tests) continue to call ``AgentaoCLI``
methods, which now forward to the extracted helpers.
"""

from __future__ import annotations

import functools
import os
import sys
import uuid as _uuid_mod
from pathlib import Path
from typing import TYPE_CHECKING, Callable, Optional, Sequence

from prompt_toolkit import PromptSession
from prompt_toolkit.formatted_text import ANSI
from prompt_toolkit.history import FileHistory
from prompt_toolkit.key_binding import KeyBindings
from prompt_toolkit.styles import Style

from .._env import load_env_files

from ..agent import Agentao
from ..paths import user_root
from .display import DisplayController
from ..embedding import build_from_environment
from ..embedding.factory import resolve_provider_name
from ..transport import AgentEvent
from ._globals import console
from .plain_stream import PlainStream
from ._utils import _SlashCompleter

if TYPE_CHECKING:
    from ..tools.base import RegistrableTool


AgentFactory = Callable[..., Agentao]
"""Signature: ``(transport, max_context_tokens, plan_session) -> Agentao``.

All three are passed as keyword arguments and are **CLI-owned**: the transport
*is* the ``AgentaoCLI`` instance. A factory must forward them to the runtime
rather than substituting its own. ``plan_session`` is always ``None`` since
0.6.1 and is no longer passed in 0.7.0, so take ``**kwargs`` and forward them.

``transport`` is enforced by
:func:`_check_agent_postconditions`. ``max_context_tokens`` is **not** — the
runtime folds it into a context manager rather than storing it verbatim, so
there is nothing cheap to compare against.

Distinct from ``agentao.acp.session_new.AgentFactory``, which has an
incompatible signature (``cwd``, ``client_capabilities``, ``transport``,
``permission_engine``, ``mcp_servers``, ``model``). Kept module-internal for
now so the two names cannot be confused at an import site; see
``docs/design/cli-host-agent-factory.md`` §11 Q1.
"""


# Attributes ``AgentaoCLI`` and its command handlers bind off the returned
# runtime. Checked up-front so a non-conforming factory fails with one pointed
# error instead of an unrelated AttributeError several steps — or several slash
# commands — later. Design: ``docs/design/cli-host-agent-factory.md`` §3.1.
#
# Bound during __init__:
_REQUIRED_AGENT_ATTRS = (
    "transport",
    "working_directory",
    "permission_engine",
    "tools",
    "tool_runner",
    # Driven by the input loop and slash commands (/clear, /new, /sessions,
    # /replay, /model). Listed here so a runtime missing them fails at startup
    # rather than mid-session, after on_session_end() has already fired.
    "messages",
    "memory_manager",
    "context_manager",
    "skill_manager",
    "clear_history",
    "get_current_model",
)

# CLI-owned kwargs a factory must not pre-bind — see _reject_prebound_kwargs.
_CLI_OWNED_KWARGS = frozenset({"transport", "max_context_tokens", "plan_session"})

_FACTORY_DOC = "docs/design/cli-host-agent-factory.md"


def _transport_chain(transport, *, limit: int = 16):
    """Yield ``transport`` and each transport it wraps, outermost first.

    Agentao's own decorator convention exposes the wrapped transport as
    ``inner`` (``agentao.replay.adapter.ReplayAdapter.inner``); ``_inner`` is
    accepted as the private spelling. ``limit`` bounds a pathological or cyclic
    chain rather than hanging startup.
    """
    seen = []
    current = transport
    for _ in range(limit):
        if current is None or any(current is s for s in seen):
            return
        seen.append(current)
        yield current
        current = getattr(current, "inner", None) or getattr(current, "_inner", None)


def _reject_prebound_kwargs(factory) -> None:
    """Reject a ``functools.partial`` that pre-binds a CLI-owned kwarg.

    ``partial(f, transport=host)`` does **not** win over the CLI's call-time
    ``transport=self`` — Python resolves ``partial(f, k=v)(k=w)`` to ``w``. So
    the host's value is silently discarded, the runtime is correctly bound to
    the CLI, and every post-condition below passes. Nothing downstream can
    detect it, which is why it has to be caught here, before the call.

    Only ``functools.partial`` is inspected because that is the shape the API
    documents and recommends. A hand-written wrapper that hard-codes one of
    these is caught later by the post-conditions (for ``transport``) or not at
    all (``max_context_tokens``; ``plan_session`` has no effect).
    """
    keywords = getattr(factory, "keywords", None)
    if not isinstance(factory, functools.partial) or not keywords:
        return
    clash = sorted(_CLI_OWNED_KWARGS & set(keywords))
    if clash:
        raise TypeError(
            f"agent_factory pre-binds CLI-owned keyword(s): {', '.join(clash)}. "
            "functools.partial keywords are overridden by the CLI's call-time "
            "values, so these would be silently discarded rather than applied. "
            f"Remove them from the partial (see {_FACTORY_DOC} §3.2)"
        )


def _read_auto_wake(settings: dict) -> bool:
    """``background_agents.auto_wake`` from the project settings; ``True`` when unset.

    Only a JSON boolean is honoured. Anything else — ``"false"``, ``0`` — is
    reported and read as the default rather than guessed at.
    """
    section = settings.get("background_agents")
    if section is None:
        return True
    value = section.get("auto_wake", True) if isinstance(section, dict) else None
    if isinstance(value, bool):
        return value
    console.print(
        "[warning]Ignoring the project setting background_agents.auto_wake: expected "
        "true or false; background wake stays on.[/warning]"
    )
    return True


def _startup_trust_decision():
    """The session's trust decision for the project at the current directory.

    Asks once when the project is undecided and has gated resources, and only
    at a terminal: without one the record decides (nothing loads for an
    undecided project) and the start banner says what is withheld.
    """
    from rich.markup import escape

    from ..trust import decide, resolve_project_root
    from .trust_ui import prompt_for_trust, worth_asking

    decision = decide(resolve_project_root(Path.cwd()))
    if not (sys.stdin.isatty() and sys.stdout.isatty() and worth_asking(decision)):
        return decision
    try:
        return prompt_for_trust(
            decision,
            ask=lambda text: console.input(escape(text)),
            write=lambda text: console.print(escape(text)),
        )
    except Exception as exc:  # a record that cannot be written: say so, load nothing
        console.print(f"[warning]Project trust not saved: {escape(str(exc))}[/warning]")
        return decision


def _check_agent_postconditions(agent, cli: "AgentaoCLI") -> None:
    """Validate the runtime returned by an ``agent_factory``.

    The CLI cannot operate on an arbitrary object: it binds ``working_directory``
    and ``permission_engine`` off the agent, registers the plan tools into
    ``agent.tools``, and drives ``agent.tool_runner``. A factory that omits any
    of those produces an error far from its cause — most sharply a bare
    ``AttributeError: 'NoneType' object has no attribute 'set_mode'`` when
    ``permission_engine`` is left at its ``None`` default.

    **Transport (§3.2).** The CLI must be *reachable* from the runtime's
    transport — either directly, or through a chain of wrappers exposing
    ``inner``. Reachability rather than identity because wrapping is agentao's
    own convention: ``ReplayManager.start()`` sets
    ``agent.transport = ReplayAdapter(agent.transport, recorder)``, so a factory
    that enables recording before returning is legitimate and an ``is``
    comparison would reject it. What is rejected is a transport with no path
    back to the CLI at all — that runtime's streaming output, permission
    prompts, and events never reach the terminal, and the CLI simply appears to
    hang.

    ``tool_runner._transport`` is checked separately: ``ToolRunner`` captures
    the transport at construction (``runtime/tool_runner.py``) and routes
    permission prompts through its own copy, so a runtime whose two transport
    fields disagree hangs at the first confirmation even though
    ``agent.transport`` looks correct.

    **Limits worth knowing.** These are ``hasattr``/``is`` probes, not proof of
    a working runtime. A ``Mock`` or a ``__getattr__`` proxy satisfies every
    attribute probe vacuously; ``_session_id`` assignability is not checked at
    all, because a proxy that stores the write on itself accepts it silently
    (the design doc records the resulting symptom: events carry the runtime's
    construction-time UUID instead of the CLI session id). Making these
    airtight would require ``isinstance(agent, Agentao)``, which would also
    forbid the host wrappers this seam exists to serve — see
    ``docs/design/cli-host-agent-factory.md`` §11 Q6.

    Raises:
        TypeError: with a message naming the specific violated post-condition.
    """
    where = f"see {_FACTORY_DOC} §3.1"

    if agent is None:
        raise TypeError(
            f"agent_factory returned None; it must return an Agentao runtime ({where})"
        )

    missing = [name for name in _REQUIRED_AGENT_ATTRS if not hasattr(agent, name)]
    if missing:
        raise TypeError(
            f"agent_factory returned {type(agent).__name__}, which is missing "
            f"required attribute(s): {', '.join(missing)}. The interactive CLI "
            f"needs a real Agentao runtime ({where})"
        )

    for label, transport in (
        ("transport", agent.transport),
        ("tool_runner._transport", getattr(agent.tool_runner, "_transport", None)),
    ):
        if not any(node is cli for node in _transport_chain(transport)):
            raise TypeError(
                f"agent_factory returned a runtime whose {label} does not reach "
                "the CLI. transport= is CLI-owned: forward it unchanged, or wrap "
                "it in an adapter exposing the wrapped transport as `inner`. "
                "Otherwise streaming output, permission prompts, and events never "
                f"reach the terminal and the CLI appears to hang (see {_FACTORY_DOC} §3.2)"
            )

    if agent.permission_engine is None:
        raise TypeError(
            "agent_factory returned a runtime with permission_engine=None. The "
            "CLI drives permission modes through it; build_from_environment() "
            "supplies one automatically, so pass permission_engine= explicitly "
            f"if constructing Agentao() directly ({where})"
        )


def _read_project_settings(project_root) -> tuple:
    """``(settings, problem)``: this project's settings, saved on the user's side.

    Read from ``~/.agentao/project_settings.json``; the project's own
    ``.agentao/settings.json`` is never read (design §5.3). ``problem`` is
    ``None`` when the file was usable, else why it was ignored (the warning
    is printed here). ``/permission`` names it as the reason the default
    mode applies (#668).
    """
    from ..project_settings import load_project_settings

    # Runs from AgentaoCLI.__init__, before the factory, so it must not
    # raise: ``load_project_settings`` hands back ``{}`` for an unusable file.
    data, problem = load_project_settings(project_root)
    if problem is not None:
        # ``escape`` because the interpolated path and exception text are
        # arbitrary: ``PermissionError`` stringifies as ``[Errno 13] ...``
        # and an unbalanced ``[/...]`` makes Rich raise ``MarkupError``.
        from rich.markup import escape as _esc

        console.print(f"[warning]Ignoring project settings: {_esc(problem)}[/warning]")
    return data, problem


def _migrate_project_settings(project_root) -> dict:
    """The one-time move from the project's ``settings.json`` (design §5.3).

    Prints the migration's notes, and returns the settings it migrated but
    could not save, which apply for this session only (a ``read-only`` is
    never loosened because the user file could not be written).
    """
    from rich.markup import escape as _esc

    from ..project_settings import migrate_legacy_settings

    try:
        migration = migrate_legacy_settings(project_root)
    except Exception as exc:  # a start never fails on the migration
        console.print(f"[warning]Project settings not migrated: {_esc(str(exc))}[/warning]")
        return {}
    for line in migration.notes:
        console.print(f"[warning]{_esc(line)}[/warning]")
    if migration.error is not None:
        console.print(
            f"[warning]Not saved: {_esc(migration.error)}. What was kept applies "
            "to this session only.[/warning]"
        )
    return dict(migration.unsaved)


def _session_settings(cli) -> tuple:
    """``(settings, problem)`` for the CLI's project, as this session sees them.

    Settings the start's migration kept but could not save apply under
    whatever is saved (``_migrate_project_settings``).
    """
    data, problem = _read_project_settings(cli._project_root)
    unsaved = getattr(cli, "_unsaved_settings", None)
    if unsaved:
        from ..project_settings import saved_mode

        merged = {**unsaved, **data}
        # A saved mode wins only when the CLI would start in it: a ``null``
        # or ``"plan"`` there must not undo a kept ``read-only``.
        if "mode" in unsaved and saved_mode(data) is None:
            merged["mode"] = unsaved["mode"]
        data = merged
    return data, problem


class AgentaoCLI:
    """CLI interface for Agentao."""

    def __init__(
        self,
        *,
        agent_factory: Optional[AgentFactory] = None,
        extra_tools_factory: Optional[Callable[[], Sequence["RegistrableTool"]]] = None,
    ):
        """Initialize CLI.

        Args:
            agent_factory: Optional host-supplied runtime builder, called as
                ``factory(transport=self, max_context_tokens=..., plan_session=...)``.
                Lets a host embed the stock interactive CLI while supplying
                ``extra_tools`` / ``filesystem`` / ``shell`` / any other
                ``Agentao`` constructor contract, normally via
                ``functools.partial(build_from_environment, ...)``. ``None``
                (default) takes the exact existing ``build_from_environment``
                path. The returned runtime is validated by
                :func:`_check_agent_postconditions`.

                Caveat — ``llm_client=``: an injected client is used by the
                main runtime but **not** inherited by sub-agents.
                ``AgentToolWrapper`` re-resolves the LLM from the raw
                ``api_key``/``base_url``/``model`` scalars and builds a stock
                client, so ``/agent <name> <task>`` bypasses a host's proxy /
                auth / instrumentation, and a duck-typed client without an
                ``api_key`` attribute raises there. Pre-existing behavior, not
                introduced by this seam; do not advertise ``llm_client=``
                through the CLI as fully supported until that is fixed.

                The three kwargs above must not be pre-bound into a
                ``functools.partial`` — see :func:`_reject_prebound_kwargs`.
            extra_tools_factory: Optional tools for the agent this CLI builds
                itself (:func:`agentao.cli.entrypoint`). Unlike
                ``agent_factory``, it changes nothing else.
        """
        if agent_factory is not None and extra_tools_factory is not None:
            raise TypeError(
                "pass either agent_factory= or extra_tools_factory=, not both: "
                "an agent_factory passes extra_tools= to the agent it builds"
            )
        # The project trust decision comes first: it decides whether the
        # project's ``.env`` loads (design §6.3), and everything below reads
        # the environment. A host factory decides for itself and is asked
        # nothing here; the CLI's own environment then follows the record.
        if agent_factory is None:
            startup_trust = _startup_trust_decision()
            env_trust = startup_trust
        else:
            from ..trust import decide, resolve_project_root

            startup_trust = None
            env_trust = decide(resolve_project_root(Path.cwd()))
        #: Whether this process loaded the project's ``.env`` (at start only).
        self._project_env_loaded = load_env_files(env_trust) is not None

        # Provisional project root for ``.agentao/`` lookups, mirroring the
        # factory's ``(working_directory or Path.cwd()).expanduser().resolve()``.
        # Re-bound below to ``self.agent.working_directory`` — the authoritative
        # frozen root — once the agent is built. The two used to be guaranteed
        # equal because the CLI passed no ``working_directory``; ``agent_factory``
        # invalidated that, so anything read from disk before the factory runs
        # must be re-read afterwards if the root moved (see ``_saved`` below).
        self._project_root: Path = Path.cwd().expanduser().resolve()

        self.current_session_id: Optional[str] = str(_uuid_mod.uuid4())
        self.current_status = None
        # (spinner, started) while an automatic compaction is running; see
        # ``transport.on_compaction_started``.
        self._compaction_pending = None
        self._streaming_output = False
        self.markdown_mode = True
        self.last_response: str | None = None
        # Images staged via /image, attached to (and consumed by) the next
        # chat turn. Each entry is {"data": <base64>, "mimeType": ...}.
        self._staged_images: list = []
        # One-shot ``SessionStart`` source, set by a *successful* startup
        # ``--resume`` and consumed by ``run_loop``'s single dispatch. The
        # resume path deliberately does not dispatch its own: the launch path
        # runs ``resume_session()`` and then ``run_loop()`` unconditionally, so
        # a dispatch there would emit ``resume`` and then ``startup`` for one
        # session. Set only on success, which is why a *failed* startup resume
        # still reports ``startup`` — a real new session did begin. See
        # ``docs/design/session-lifecycle-source-vs-codex.md`` §6.2.
        self._pending_session_start_source: Optional[str] = None
        # ``/plan`` was entered with a live grant, which goes on after it
        # (``cli/plan_mode.py``).
        self._plan_held_grant: bool = False
        provider = resolve_provider_name()
        self.current_provider = provider

        context_limit = int(os.getenv("AGENTAO_CONTEXT_TOKENS", "256000"))

        self.allow_all_tools = False
        # The mode in force when "2" granted full access for the session.
        self._pre_grant_mode = None
        self.readonly_mode = False
        self._cached_ctx_pct: Optional[float] = 0.0
        #: The list that ``/model`` fetched last, for completion.
        self._known_models: list = []
        self._plain_stream = PlainStream()
        # A stretch of streamed reasoning is open (``cli/transport.py``).
        self._thinking_open: bool = False
        # Markdown mode: this LLM call's text, rendered if a tool call follows.
        self._pending_text: list[str] = []

        from ..permissions import PermissionMode, _saved_permission_mode

        # Provisional: the authoritative read happens after the factory returns,
        # once ``_project_root`` is known. Set now so ``current_mode`` exists for
        # anything the factory triggers through ``transport=self``. One read per
        # root, reused below, so a malformed file is reported once, not twice.
        _settings, _settings_problem = self._load_settings_checked()
        self.current_mode, _ = _saved_permission_mode(_settings)

        # Resolved here rather than in the signature default so the default
        # stays explicit and a replaceable callable is not captured in a
        # default argument. Patching ``agentao.cli.app.build_from_environment``
        # is not a supported seam — pass ``agent_factory=`` instead.
        factory = build_from_environment if agent_factory is None else agent_factory
        _reject_prebound_kwargs(factory)
        factory_kwargs: dict = {}
        if agent_factory is None:
            # The project trust decision, before the factory loads anything
            # gated (design §5.1). A host factory decides for itself: it may
            # build at another root, and may not take ``project_trust=``.
            factory_kwargs["project_trust"] = startup_trust
            # What ``load_env_files`` loaded above: the factory resolves no
            # ``.env`` again, so a ``${VAR}`` cannot resolve twice, differently.
            factory_kwargs["environment"] = dict(os.environ)
        if extra_tools_factory is not None:
            factory_kwargs["extra_tools"] = list(extra_tools_factory())
        # A session switch syncs and, when needed, asks again about project
        # trust (``commands/trust.py::confirm_session_switch``), only for a
        # session the CLI's own factory built. What the start loaded (MCP
        # servers, plugins) is fixed until agentao exits.
        granted = factory_kwargs.get("project_trust")
        self._trust_managed = granted is not None
        # The decision the start took: what MCP servers and plugins loaded by.
        self._project_trust_at_start = granted
        self.agent = factory(
            transport=self,
            max_context_tokens=context_limit,
            # Ignored by the runtime; still passed until 0.7.0, because a
            # factory may declare it as a required parameter.
            plan_session=None,
            **factory_kwargs,
        )
        # Runs on the default path too: the checks are cheap probes, and keeping
        # them unconditional makes the default path a live regression test for
        # the contract host factories are held to.
        _check_agent_postconditions(self.agent, self)
        # Re-bind to the agent's frozen working_directory — the authoritative
        # resolved root for ``.agentao/`` reads/writes.
        _provisional_root = self._project_root
        self._project_root = self.agent.working_directory
        # The one-time move from the project's ``settings.json``, for the
        # root just settled. What it kept but could not save applies to the
        # session (``_load_settings_checked``).
        self._unsaved_settings = _migrate_project_settings(self._project_root)
        if self._project_root != _provisional_root or _settings_problem is None:
            # Re-read before anything applies the mode: a factory may have
            # supplied its own ``working_directory=`` (the read above was for
            # the wrong directory), and the migration may just have saved a
            # kept ``read-only`` for this one. Otherwise the saved posture is
            # ignored at startup and then overwritten on the next ``/mode``.
            # ``_load_settings_checked`` also applies what it could not save.
            _settings, _settings_problem = self._load_settings_checked()
            self.current_mode, _ = _saved_permission_mode(_settings)
        elif self._unsaved_settings:
            # The file could not be read (already reported above): apply what
            # the migration kept without reading, and reporting, it again.
            _settings = {**self._unsaved_settings, **_settings}
            self.current_mode, _ = _saved_permission_mode(_settings)
        # Where the starting mode came from, and later where each switch came
        # from (``transport.py::emit_event``), for ``/permission`` (#668).
        from ..project_settings import user_settings_path
        from .session_diagnostics import startup_mode_source
        self._mode_source = startup_mode_source(
            _settings, _settings_problem, user_settings_path(),
        )
        if "mode" in self._unsaved_settings:
            # The migration kept the project's ``read-only`` but could not
            # save it: that, not the default, is where the mode came from.
            from ..project_settings import legacy_settings_path
            from .session_diagnostics import ModeSource

            self._mode_source = ModeSource(
                "migration", detail=str(legacy_settings_path(self._project_root)),
            )
        # Inputs the permission loader ignored at startup. Recorded now so
        # ``/permission`` reports this session's state, not today's disk.
        from ..embedding.permission_loader import (
            IGNORED_PROJECT_RULE_FILE_REASON,
            ignored_project_rule_file,
        )
        from ..paths import user_root as _user_root
        _ignored = ignored_project_rule_file(self._project_root, _user_root())
        self._ignored_permission_inputs: list = (
            [(str(_ignored), IGNORED_PROJECT_RULE_FILE_REASON)] if _ignored else []
        )
        # Hold a reference so the CLI can switch modes / inspect rules
        # without going through the agent.
        self.permission_engine = self.agent.permission_engine
        # Idle wake for background sub-agents (``cli/input_loop.py``), read
        # from the settings of the root just settled. The sequence persists
        # across prompts so one notice wakes the prompt at most once.
        self._bg_auto_wake: bool = _read_auto_wake(_settings)
        self._bg_last_wake_sequence: int = 0
        # Wakes since the user last submitted a line (``_MAX_CONSECUTIVE_BG_WAKES``).
        self._bg_consecutive_wakes: int = 0

        self.agent._session_id = self.current_session_id
        self.agent.tool_runner._session_id = self.current_session_id

        from .subcommands import _load_and_register_plugins
        # Kept for ``/plugins hooks`` (#668): what this session loaded.
        self._plugin_load_report = _load_and_register_plugins(self.agent)

        _kb = KeyBindings()

        @_kb.add('enter')
        def _pt_submit(event):
            event.current_buffer.validate_and_handle()

        @_kb.add('escape', 'enter')
        def _pt_newline(event):
            event.current_buffer.insert_text('\n')

        _history_file = str(user_root() / "history")
        os.makedirs(os.path.dirname(_history_file), exist_ok=True)
        self._prompt_session = PromptSession(
            history=FileHistory(_history_file),
            key_bindings=_kb,
            multiline=True,
            prompt_continuation='',
            completer=_SlashCompleter(self._completion_values()),
            bottom_toolbar=self._get_status_toolbar,
            style=Style.from_dict({"bottom-toolbar": "noreverse bg:default"}),
        )

        self.display = DisplayController(console, lambda: self.current_status)

        from .bg_tasks import watch_launches
        watch_launches(self)

        # ACP client manager — lazy-initialized on first use or /acp command.
        self._acp_manager = None
        self._acp_load_error_shown = False
        self._acp_config_mtime: Optional[float] = None

        self.permission_engine.set_mode(self.current_mode)
        self.readonly_mode = (self.current_mode == PermissionMode.READ_ONLY)
        self._apply_readonly_mode()

    # ── Settings management ─────────────────────────────────────────────

    def _apply_readonly_mode(self) -> None:
        self.agent.tool_runner.set_readonly_mode(self.readonly_mode)

    def _load_settings(self) -> dict:
        return _session_settings(self)[0]

    def _load_settings_checked(self) -> tuple:
        """``(settings, problem)``: ``problem`` says why the file was ignored."""
        return _session_settings(self)

    def _save_settings(self) -> None:
        """Save the mode for this project, on the user's side (design §5.3)."""
        from ..permissions import PermissionMode
        from ..project_settings import ProjectSettingsError, update_project_settings

        if self.current_mode is PermissionMode.PLAN:
            return
        mode = self.current_mode.value
        try:
            # Refuses, leaving the file alone, when it cannot be read: writing
            # over it would delete every other setting in it (#495). The mode
            # still applies for this session.
            update_project_settings(
                self._project_root, lambda settings: settings.__setitem__("mode", mode),
            )
        except ProjectSettingsError as exc:
            from rich.markup import escape as _esc

            console.print(
                f"[warning]Mode not saved: {_esc(str(exc))} It still applies for "
                "this session.[/warning]"
            )
            return
        # Saved now: it supersedes what the migration could not save.
        unsaved = getattr(self, "_unsaved_settings", None)
        if unsaved:
            unsaved.pop("mode", None)

    def _apply_mode(self, mode, *, cause: str = "cli") -> None:
        from ..permissions import PermissionMode
        from ..runtime.permission_mode import apply_permission_mode
        from .session_diagnostics import mode_source_for_cause

        self.current_mode = mode
        # Owns the engine's preset, the runner's read-only flag, and the
        # ``READONLY_MODE_CHANGED`` / ``PERMISSION_MODE_CHANGED`` replay
        # events — shared with ACP ``session/set_mode`` and ``agentao run``.
        apply_permission_mode(self.agent, mode, cause=cause)
        # Also when the preset did not move and no event fires: the mode
        # still came from this switch, so ``/permission`` names it.
        self._mode_source = mode_source_for_cause(cause)
        # The CLI's own mirror of the flag, read by the status toolbar.
        self.readonly_mode = (mode == PermissionMode.READ_ONLY)
        self.allow_all_tools = False
        self._pre_grant_mode = None
        # Else leaving plan mode later brings back a grant this switch ended.
        self._plan_held_grant = False
        self._save_settings()

    def _mode_before_grant(self):
        """The mode in force when "2" was pressed; the saved mode if not recorded.

        Shared by ``/sessions resume`` and leaving plan mode, the two ways a
        temporary full-access grant ends, so both restore the same mode (#676).
        """
        from .commands.sessions import _mode_before_grant

        return _mode_before_grant(self)

    # ── ACP inbox flush (delegated) ─────────────────────────────────────

    def _try_acp_explicit_route(self, user_input: str) -> bool:
        from .acp_inbox import try_acp_explicit_route
        return try_acp_explicit_route(self, user_input)

    def _flush_acp_inbox(self) -> bool:
        from .acp_inbox import flush_acp_inbox
        return flush_acp_inbox(self)

    # ── Transport protocol delegation ───────────────────────────────────

    def emit(self, event: AgentEvent) -> None:
        from .transport import emit_event
        emit_event(self, event)

    def confirm_tool(self, tool_name: str, description: str, args: dict) -> bool:
        from .transport import confirm_tool_execution
        return confirm_tool_execution(self, tool_name, description, args)

    def confirm_tool_execution(self, tool_name: str, tool_description: str, tool_args: dict) -> bool:
        from .transport import confirm_tool_execution
        return confirm_tool_execution(self, tool_name, tool_description, tool_args)

    def on_llm_thinking(self, reasoning: str) -> None:
        from .transport import on_llm_thinking
        on_llm_thinking(self, reasoning)

    def on_max_iterations(self, max_iterations: int, pending_tools: list) -> dict:
        from .transport import on_max_iterations
        return on_max_iterations(self, max_iterations, pending_tools)

    def on_llm_text(self, chunk: str) -> None:
        from .transport import on_llm_text
        on_llm_text(self, chunk)

    def ask_user(
        self,
        question: str,
        *,
        header=None,
        options=None,
        multiple: bool = False,
        allow_custom: bool = True,
    ) -> str:
        from .transport import ask_user
        return ask_user(
            self,
            question,
            header=header,
            options=options,
            multiple=multiple,
            allow_custom=allow_custom,
        )

    # ── Session lifecycle delegation ────────────────────────────────────

    def on_session_start(self, *, source: str = "startup") -> None:
        from .session import on_session_start
        on_session_start(self, source=source)

    def on_session_end(self, *, reason: str = "other") -> None:
        from .session import on_session_end
        on_session_end(self, reason=reason)

    def _save_session_on_exit(self):
        self.on_session_end(reason="prompt_input_exit")

    # ── Display (delegated) ─────────────────────────────────────────────

    def print_welcome(self):
        from .ui import print_welcome
        print_welcome(self)

    def print_help(self, args: str = ""):
        from .ui import print_help
        print_help(self, args)

    def _completion_values(self) -> dict:
        """What can follow a command, from data this process already has."""
        from .commands.sessions import session_choices
        from .list_picker import one_line

        def skills() -> list:
            manager = self.agent.skill_manager
            return [
                (name, one_line((manager.get_skill_info(name) or {}).get("description")))
                for name in sorted(manager.list_available_skills())
                if name not in manager.active_skills
            ]

        return {
            "/sessions resume": lambda: session_choices(self),
            "/skills activate": skills,
            # Only what ``/model`` fetched: a key press never asks the network.
            "/model": lambda: [(name, "") for name in self._known_models],
        }

    def list_skills(self):
        from .ui import list_skills
        list_skills(self)

    def show_status(self):
        from .ui import show_status
        show_status(self)

    # ── Input / status bar (delegated) ──────────────────────────────────

    def _get_user_input(self) -> str:
        from .input_loop import get_user_input
        return get_user_input(self)

    def _get_status_toolbar(self) -> ANSI:
        from .input_loop import get_status_toolbar
        return get_status_toolbar(self)

    # ── Main loop ───────────────────────────────────────────────────────

    def run(self):
        self.print_welcome()
        try:
            self._run_loop()
        finally:
            # Any way out of the loop that did not pass ``/exit`` — a
            # KeyboardInterrupt or error escaping it — still keeps the history.
            # A no-op after ``/exit``, which has already saved it.
            from .session import checkpoint_session
            checkpoint_session(self)
            # Stop ACP server subprocesses before closing the agent.
            if self._acp_manager is not None:
                try:
                    self._acp_manager.stop_all()
                except Exception:
                    pass
            self.agent.close()

    def _run_loop(self):
        from .input_loop import run_loop
        run_loop(self)
