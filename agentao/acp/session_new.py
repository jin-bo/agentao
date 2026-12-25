"""ACP ``session/new`` handler (Issue 04).

Creates a new ACP session: parses ``cwd`` and ``mcpServers`` from the
request, generates a ``sessionId``, builds an :class:`~agentao.agent.Agentao`
runtime bound to an :class:`~agentao.acp.transport.ACPTransport`, and
registers the whole thing with the server's :class:`AcpSessionManager`.

Scope policy vs. related issues:

- **Issue 05** will do the actual per-session cwd refactor. Here we merely
  parse, validate, and store the cwd on :class:`AcpSessionState`; the
  runtime still inherits the process-global ``Path.cwd()``. Once Issue 05
  lands, the factory can route cwd into the Agentao constructor.
- **Issue 11** will convert the parsed ``mcpServers`` entries into actual
  Agentao MCP client configs and connect them. Here we only validate the
  shape — an obvious-invalid config must fail the request loudly rather
  than deferring errors to Issue 11.
- **Issue 07** already replaced the :class:`ACPTransport` stub with the
  real ``session/update`` adapter. Constructing it here is still cheap
  and safe because Agentao's ``__init__`` stores the transport reference;
  the event callbacks are exercised later during ``chat()``.

Agent construction is injected via an ``agent_factory`` parameter so tests
can substitute a lightweight fake, and so Issue 05 can swap in a
cwd-aware factory without touching handler logic.
"""

from __future__ import annotations

import logging
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, TYPE_CHECKING

from agentao.permissions import PermissionMode

from .mcp_translate import translate_acp_mcp_servers
from ._lifecycle import session_start_publisher
from ._plugins import bind_session_id, load_session_plugins
from .models import AcpSessionState
from .protocol import METHOD_SESSION_NEW, SERVER_NOT_INITIALIZED
from .server import JsonRpcHandlerError
from .session_manager import DuplicateSessionError
from .session_set_config_option import config_options_for_session
from .transport import ACPTransport

if TYPE_CHECKING:
    from agentao.agent import Agentao
    from agentao.embedding.llm_config import ResolvedLLMConfig
    from agentao.tools.base import RegistrableTool
    from .server import AcpServer

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# ACP session modes (SessionModeState) from the permission presets
# ---------------------------------------------------------------------------

# Human labels for the permission presets surfaced as ACP session modes.
# Keyed by the enum so the advertised list can't drift from PermissionMode.
_MODE_LABELS: Dict[PermissionMode, tuple] = {
    PermissionMode.READ_ONLY: ("Read-only", "No writes or shell."),
    PermissionMode.WORKSPACE_WRITE: ("Workspace write", "Writes + safe shell; asks for web."),
    PermissionMode.FULL_ACCESS: ("Full access", "All tools, no prompts."),
    PermissionMode.PLAN: ("Plan", "Plans only; does not execute."),
}

# The advertised mode catalog is static (only ``currentModeId`` is dynamic),
# so build it once at import rather than on every session/new.
_AVAILABLE_MODES: List[Dict[str, str]] = [
    {"id": mode.value, "name": label, "description": desc}
    for mode, (label, desc) in _MODE_LABELS.items()
]


def _session_modes(state: AcpSessionState) -> Optional[Dict[str, Any]]:
    """Build the ACP ``modes`` (``SessionModeState``) for the session/new
    response from the session's live permission engine.

    Returns ``None`` (field omitted) when the session has no engine — a
    standard client then simply sees no mode selector.
    """
    agent = state.agent
    engine = getattr(agent, "permission_engine", None) if agent is not None else None
    if engine is None:
        return None
    return {"currentModeId": engine.active_mode.value, "availableModes": _AVAILABLE_MODES}


# ---------------------------------------------------------------------------
# Agent factory (dependency-injected so tests can replace it)
# ---------------------------------------------------------------------------

AgentFactory = Callable[..., "Agentao"]
"""Signature: ``(cwd, client_capabilities, transport, permission_engine,
mcp_servers, model) -> Agentao``.

All parameters are keyword-only at call sites to reduce the risk that a
future signature change silently rebinds positional arguments. The
``mcp_servers`` argument was added by Issue 11; ``model`` lets a caller
pin a specific model (session/new and session/load both leave it ``None``
— the loader deliberately does not restore a session's persisted model;
see ``default_agent_factory``). Factories that ignore extra kwargs (the
test ``FakeAgent`` factory pattern) keep working unchanged because they
accept ``**kwargs``.
"""


def default_agent_factory(
    *,
    cwd: Path,
    client_capabilities: Dict[str, Any],
    transport: ACPTransport,
    permission_engine: Any,
    mcp_servers: Optional[Dict[str, Dict[str, Any]]] = None,
    model: Optional[str] = None,
    llm_config: Optional["ResolvedLLMConfig"] = None,
    project_trust: Any = None,
    extra_tools_factory: Optional[Callable[[], Sequence["RegistrableTool"]]] = None,
) -> "Agentao":
    """Default factory — constructs a real :class:`Agentao` runtime bound
    to the session's working directory (Issue 05) and any session-scoped
    MCP servers (Issue 11).

    Imports :class:`Agentao` lazily so merely importing
    ``agentao.acp.session_new`` does not pull the whole LLM stack. This
    matters because ACP-only consumers (e.g. the initialize smoke test)
    should not require ``OPENAI_API_KEY`` to be set.

    ``working_directory=cwd`` freezes the runtime to the session's cwd so
    the project memory file, AGENTAO.md lookup, MCP config lookup, system
    prompt rendering, and file/shell/search tools all resolve against it.
    Two concurrent ACP sessions created from different directories
    therefore see independent state.

    ``client_capabilities`` is accepted so future factories can route e.g.
    ``fs.readTextFile: true`` to choose between local file tools and
    ACP-proxied file tools.

    ``mcp_servers`` (Issue 11) is the *already-translated* Agentao
    internal MCP config dict (see
    :func:`agentao.acp.mcp_translate.translate_acp_mcp_servers`). It
    overrides any file-loaded servers of the same name. ``None`` means
    "no extras" — the runtime falls back to file-only behavior.

    ``model`` lets a caller pin the runtime to a specific model. ``None``
    or empty string means "use the runtime default". Both ``session/new``
    and ``session/load`` pass ``None`` — the loader deliberately does not
    restore a session's persisted model (only its name is on disk, never
    its provider), so a reloaded session keeps the process-default model.

    ``llm_config`` is the session's resolved LLM configuration (see
    :func:`default_factory_llm_config`). Given it, the runtime is built from
    it alone — no ``.env`` is loaded into the shared process environment and
    no LLM setting is read from it. ``None`` keeps the legacy environment
    discovery, for a caller that invokes this factory directly.

    ``extra_tools_factory`` is the host's, from ``agentao.cli.entrypoint``.
    Called here, once per session, so no two sessions share a tool instance.
    """
    # Local import avoids pulling openai/tools/llm into the ACP package
    # at import time — handler modules stay lightweight for testing.
    from agentao.embedding import build_from_environment

    overrides: Dict[str, Any] = {
        "permission_engine": permission_engine,
        "transport": transport,
        "extra_mcp_servers": mcp_servers,
    }
    if model:  # empty string / None → use default discovered by factory
        overrides["model"] = model
    if project_trust is not None:
        overrides["project_trust"] = project_trust
    if extra_tools_factory is not None:
        try:
            overrides["extra_tools"] = list(extra_tools_factory())
        except (TypeError, SystemExit) as exc:
            # The dispatcher answers a bare ``TypeError`` with "Invalid params"
            # and logs nothing, which blames the client for the host's bug. A
            # ``SystemExit`` ends in the worker's future: no reply at all.
            raise RuntimeError(f"extra_tools_factory failed: {exc}") from exc

    resolved_llm = llm_config.llm_kwargs() if llm_config is not None else None
    return build_from_environment(
        working_directory=cwd, resolved_llm=resolved_llm, **overrides
    )


def default_factory_llm_config(
    server: "AcpServer", cwd: Path, agent_factory: AgentFactory,
    project_trust: Optional[Any] = None,
) -> Optional["ResolvedLLMConfig"]:
    """Resolve a session's LLM configuration when the default factory builds it.

    Re-reads the project ``.env`` and the user's login file on every call, so
    a login completed while this server is running is seen by the next
    ``session/new`` on the same connection — a client such as Brokk retries
    there instead of reconnecting. Raises ``auth_required`` when nothing is
    configured (:func:`agentao.acp.llm_auth.resolve_session_llm`).

    The project ``.env`` is a layer only when ``project_trust`` (the session's
    decision, :func:`session_project_trust`) trusts the project; ``None``
    takes it here.

    Returns ``None`` for a host-injected ``agent_factory``: that host owns its
    credentials, and this server neither checks nor replaces them.
    """
    if agent_factory is not default_agent_factory:
        return None
    from .llm_auth import resolve_session_llm

    if project_trust is None:
        project_trust = session_project_trust(server, cwd, agent_factory)
    return resolve_session_llm(server, cwd, project_trust=project_trust)


def session_project_trust(
    server: "AcpServer", cwd: Path, agent_factory: AgentFactory,
) -> Optional[Any]:
    """The session's trust decision when the default factory builds it (§5.4).

    The project root is resolved from the session's ``cwd``; it is trusted
    for this session only when the operator named exactly that root with
    ``--trust-project PATH``, else the user's record decides. Nothing the
    client sends can change it. ``None`` for a host-injected factory, which
    decides for itself.
    """
    if agent_factory is not default_agent_factory:
        return None
    from ..trust import decide, project_key, resolve_project_root

    root = resolve_project_root(cwd)
    granted = getattr(server, "trusted_root_keys", frozenset())
    key = project_key(root)
    if key is not None and key in granted:
        return decide(root, mode="trusted")
    return decide(root)


def bind_llm_config(state: AcpSessionState, llm_config: Optional["ResolvedLLMConfig"]) -> None:
    """Record the session's LLM configuration so a model switch uses it."""
    if llm_config is not None:
        state.llm_config = llm_config
        state.provider_id = llm_config.provider_id


# ---------------------------------------------------------------------------
# Parameter parsing
# ---------------------------------------------------------------------------

def _parse_cwd(raw: Any) -> Path:
    """Validate and normalize the ``cwd`` field from ``session/new`` params.

    ACP spec §session/new: ``cwd`` must be an absolute file system path.
    We additionally require that the path exists and is a directory, so
    clients get a clear error at session-creation time rather than at
    first tool execution.

    Raises :class:`TypeError` so the dispatcher maps to ``-32602``.
    """
    if not isinstance(raw, str):
        raise TypeError("session/new.cwd must be a string")
    if not raw:
        raise TypeError("session/new.cwd must not be empty")
    path = Path(raw)
    if not path.is_absolute():
        raise TypeError(f"session/new.cwd must be an absolute path, got {raw!r}")
    if not path.exists():
        raise TypeError(f"session/new.cwd does not exist: {raw!r}")
    if not path.is_dir():
        raise TypeError(f"session/new.cwd is not a directory: {raw!r}")
    return path


def _parse_mcp_servers(raw: Any) -> List[Dict[str, Any]]:
    """Validate the ``mcpServers`` array from ``session/new`` params.

    Returns the list verbatim after shape checks; the actual conversion to
    Agentao's internal MCP config format and the connection attempt both
    happen in Issue 11. That split keeps Issue 04's parsing logic thin and
    gives Issue 11 a clear single point to extend.

    Per ACP spec each entry is one of:

    - **Stdio (default)**: ``{name, command, args, env?}`` where ``env`` is
      a list of ``{name, value}`` dicts.
    - **SSE**: ``{type: "sse", name, url, headers}`` where ``headers`` is
      a list of ``{name, value}`` dicts.
    - **Streamable HTTP**: ``{type: "http", name, url, headers}`` — same URL
      shape as SSE. The agent advertises ``mcpCapabilities.http: true`` in
      ``initialize`` because :class:`agentao.mcp.client.McpClient` now
      dispatches ``http`` through ``streamable_http_client``.

    Any other ``type`` is rejected at parse time as ``INVALID_PARAMS`` so a
    misconfiguration surfaces immediately rather than at session-prompt time.

    Raises :class:`TypeError` for shape violations.
    """
    if not isinstance(raw, list):
        raise TypeError("session/new.mcpServers must be a JSON array")

    parsed: List[Dict[str, Any]] = []
    for i, entry in enumerate(raw):
        if not isinstance(entry, dict):
            raise TypeError(f"session/new.mcpServers[{i}] must be a JSON object")

        name = entry.get("name")
        if not isinstance(name, str) or not name:
            raise TypeError(f"session/new.mcpServers[{i}].name must be a non-empty string")

        transport_type = entry.get("type", "stdio")
        if transport_type not in ("stdio", "sse", "http"):
            raise TypeError(
                f"session/new.mcpServers[{i}].type must be one of "
                f"'stdio', 'sse', 'http', got {transport_type!r}"
            )

        if transport_type == "stdio":
            command = entry.get("command")
            if not isinstance(command, str) or not command:
                raise TypeError(
                    f"session/new.mcpServers[{i}].command must be a non-empty string"
                )
            args = entry.get("args", [])
            if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
                raise TypeError(
                    f"session/new.mcpServers[{i}].args must be an array of strings"
                )
            env = entry.get("env")
            if env is not None:
                _validate_name_value_list(env, f"session/new.mcpServers[{i}].env")
        else:  # http or sse
            url = entry.get("url")
            if not isinstance(url, str) or not url:
                raise TypeError(
                    f"session/new.mcpServers[{i}].url must be a non-empty string"
                )
            headers = entry.get("headers")
            if headers is not None:
                _validate_name_value_list(
                    headers, f"session/new.mcpServers[{i}].headers"
                )

        parsed.append(entry)
    return parsed


def _validate_name_value_list(raw: Any, field_name: str) -> None:
    """Validate an ACP ``[{name, value}, ...]`` list (env vars, HTTP headers).

    Both ``env`` and ``headers`` use the same shape in the ACP spec:
    a JSON array of objects, each with a ``name`` string and a ``value``
    string.
    """
    if not isinstance(raw, list):
        raise TypeError(f"{field_name} must be a JSON array")
    for j, item in enumerate(raw):
        if not isinstance(item, dict):
            raise TypeError(f"{field_name}[{j}] must be a JSON object")
        if not isinstance(item.get("name"), str):
            raise TypeError(f"{field_name}[{j}].name must be a string")
        if not isinstance(item.get("value"), str):
            raise TypeError(f"{field_name}[{j}].value must be a string")


# ---------------------------------------------------------------------------
# Session ID generation
# ---------------------------------------------------------------------------

def _generate_session_id() -> str:
    """Produce an opaque session id.

    ACP does not mandate a format. ``sess_`` + 32-hex-char uuid4 gives us
    practical uniqueness (2^122 space) and a recognizable prefix that is
    convenient for humans reading logs.
    """
    return f"sess_{uuid.uuid4().hex}"


# ---------------------------------------------------------------------------
# Handler
# ---------------------------------------------------------------------------

def handle_session_new(
    server: "AcpServer",
    params: Any,
    *,
    agent_factory: AgentFactory = default_agent_factory,
) -> Dict[str, Any]:
    """Handle ``session/new``.

    Flow:
      1. Guard: ``initialize`` must have been called first.
      2. Parse and validate ``cwd`` and ``mcpServers`` from params.
      3. Generate a unique session id.
      4. Build the :class:`ACPTransport`, :class:`PermissionEngine`, and
         :class:`Agentao` runtime via the injected factory.
      5. Assemble the :class:`AcpSessionState` and register it with the
         manager. On any failure after the runtime is built, call
         ``agent.close()`` so MCP subprocesses do not leak.
      6. Return ``{"sessionId": <id>}``.
    """
    if not server.state.initialized:
        raise JsonRpcHandlerError(
            code=SERVER_NOT_INITIALIZED,
            message="session/new called before initialize handshake",
        )

    if not isinstance(params, dict):
        raise TypeError("session/new params must be a JSON object")

    cwd = _parse_cwd(params.get("cwd"))
    mcp_servers = _parse_mcp_servers(params.get("mcpServers"))

    # Before the resume directive is consumed: an ``auth_required`` here must
    # leave it pending, so the retry after a login still resumes.
    # One trust decision for the session, before its project ``.env`` is read
    # for the LLM settings (design §5.4, §6.3).
    project_trust = session_project_trust(server, cwd, agent_factory)
    llm_config = default_factory_llm_config(server, cwd, agent_factory, project_trust)

    # Startup-resume seam: if the server was launched with ``--resume`` and
    # the one-shot directive is still pending, the *first* session/new
    # resumes the persisted session (hydrate + replay) instead of starting
    # blank. ``consume()`` is atomic so concurrent session/new calls don't
    # both claim it. A missing/empty store yields ``None`` from
    # ``resume_session_on_new`` and we fall through to a fresh session.
    directive = server.resume_directive
    if directive is not None and directive.consume():
        from .session_load import resume_session_on_new

        resumed = resume_session_on_new(
            server,
            cwd=cwd,
            mcp_servers=mcp_servers,
            directive=directive,
            agent_factory=agent_factory,
            llm_config=llm_config,
            project_trust=project_trust,
        )
        if resumed is not None:
            return resumed
        # Nothing to resume — continue building a fresh session below.

    session_id = _generate_session_id()

    # Snapshot the connection-level client capabilities onto the session so
    # a later re-initialize cannot retroactively change semantics of an
    # already-running session. ``dict()`` shallow-copies is sufficient —
    # the values are JSON scalars or one-level-deep dicts.
    client_capabilities_snapshot = dict(server.state.client_capabilities)

    transport = ACPTransport(server=server, session_id=session_id)

    # Passing ``project_root=cwd`` (Issue 05) isolates the engine from
    # the process cwd so two sessions running in different directories
    # see independent rules.
    from agentao.embedding.permission_loader import load_permission_config
    from agentao.paths import user_root
    from agentao.permissions import PermissionEngine
    ur = user_root()
    # The same record through this root as through the embedding factory. Three
    # roots reading three different shapes is how a policy key ends up honoured on one
    # entry path and silently absent on the other two.
    permission_config = load_permission_config(project_root=cwd, user_root=ur)
    rules, loaded_sources = permission_config.rules, permission_config.sources
    permission_engine = PermissionEngine(
        project_root=cwd,
        user_root=ur,
        rules=rules,
        loaded_sources=loaded_sources,
    )

    # Translate ACP-shape MCP server entries to Agentao internal config
    # (Issue 11). The translator is total — it logs and drops malformed
    # entries rather than raising, so a single bad server can't crash
    # session/new.
    mcp_servers_internal = translate_acp_mcp_servers(mcp_servers)

    factory_kwargs: Dict[str, Any] = {}
    if llm_config is not None:
        factory_kwargs["llm_config"] = llm_config
    if project_trust is not None:
        factory_kwargs["project_trust"] = project_trust
    if agent_factory is default_agent_factory and server.extra_tools_factory is not None:
        factory_kwargs["extra_tools_factory"] = server.extra_tools_factory

    agent = None
    try:
        agent = agent_factory(
            cwd=cwd,
            client_capabilities=client_capabilities_snapshot,
            transport=transport,
            permission_engine=permission_engine,
            mcp_servers=mcp_servers_internal,
            **factory_kwargs,
        )

        # Bind the persisted ACP session id onto the agent so harness
        # event payloads and every hook payload carry ``sessionId`` (instead
        # of the agent's construction-time UUID4 fallback) and
        # ``agent.events(session_id=<ACP id>)`` actually delivers events for
        # this session. Set before any tool can run so no event is emitted
        # under the placeholder id (#748, ``_plugins.bind_session_id``).
        bind_session_id(agent, session_id, context="session/new")
        # ACP built this engine from the permission files, so it may carry
        # the memory allow rules when the agent kept it (design
        # ``file-based-memory.md`` §4.2). A custom factory's own engine is
        # left alone.
        if getattr(agent, "permission_engine", None) is permission_engine:
            allow_memory_writes = getattr(agent, "_allow_memory_writes", None)
            if callable(allow_memory_writes):
                allow_memory_writes()
        # Summaries this session writes must carry the ACP id, or a later
        # ``session/load`` of it cannot recognise them as its own. See
        # ``MemoryManager.archive_session``.
        try:
            agent.memory_manager.archive_session(session_id)
        except Exception:
            logger.exception(
                "acp: session/new could not bind memory session id %s",
                session_id,
            )

        # Begin a replay instance for this ACP session when recording is
        # enabled in the settings for ``<cwd>`` (``~/.agentao/project_settings.json``). Creating the
        # recorder at session birth (rather than first prompt) means the
        # on-disk file matches the logical session lifecycle.
        try:
            start_replay = getattr(agent, "start_replay", None)
            if callable(start_replay):
                start_replay(session_id)
        except Exception:
            logger.exception("acp: session/new replay start failed")

        # Plugins, after the id is bound and before ``SessionStart``, so the
        # hooks see the session's id and ``SessionStart`` finds their rules
        # (#748; default factory only).
        plugin_report = load_session_plugins(
            server, agent,
            default_factory=agent_factory is default_agent_factory,
            context="session/new",
        )

        state = AcpSessionState(
            session_id=session_id,
            agent=agent,
            cwd=cwd,
            client_capabilities=client_capabilities_snapshot,
            cancel_token=None,  # populated per-turn by Issue 06
            plugin_load_report=plugin_report,
        )
        bind_llm_config(state, llm_config)

        try:
            # `startup`: this is the fresh-session path. The startup `--resume`
            # seam above returns before reaching here when it has something to
            # restore, so a resume that falls back to a new session correctly
            # reports `startup` rather than `resume`.
            server.sessions.create(
                state,
                before_publish=session_start_publisher(
                    server, agent, session_id, source="startup",
                ),
            )
        except DuplicateSessionError:
            # Essentially impossible with 122-bit uuids, but if it ever
            # fires we must surface it as INTERNAL_ERROR and clean up.
            raise JsonRpcHandlerError(
                code=-32603,
                message=f"session id collision: {session_id}",
            )
    except Exception:
        # Clean up any partially-built runtime. ``agent.close()`` is
        # idempotent and wraps its own failures.
        if agent is not None:
            try:
                agent.close()
            except Exception:
                logger.exception("acp: error closing partially-built agent during session/new failure")
        raise

    if mcp_servers_internal:
        logger.info(
            "acp: session %s registered with %d ACP-provided MCP server(s)",
            session_id,
            len(mcp_servers_internal),
        )

    # Advertise the model config option so clients can switch model/provider
    # via the standard ``session/set_config_option`` path. Default catalog is
    # the single current ``provider/model``; richer catalogs are host-injected.
    response: Dict[str, Any] = {
        "sessionId": session_id,
        "configOptions": config_options_for_session(server, state),
    }
    # Advertise the permission presets as ACP session modes so a client can
    # render a mode selector and drive ``session/set_mode``.
    modes = _session_modes(state)
    if modes is not None:
        response["modes"] = modes
    return response


# ---------------------------------------------------------------------------
# Registration helper
# ---------------------------------------------------------------------------

def register(
    server: "AcpServer",
    *,
    agent_factory: AgentFactory = default_agent_factory,
) -> None:
    """Register the ``session/new`` handler on an :class:`AcpServer`.

    ``agent_factory`` is exposed as a keyword argument so tests can inject
    a lightweight fake without monkey-patching module globals.
    """
    server.register(
        METHOD_SESSION_NEW,
        lambda params: handle_session_new(server, params, agent_factory=agent_factory),
    )
