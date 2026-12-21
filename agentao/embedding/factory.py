"""``build_from_environment()`` — the CLI-style auto-discovery factory.

Pulls in everything ``Agentao.__init__`` used to read implicitly:

- ``~/.env`` into ``os.environ`` (:func:`agentao._env.load_user_env`), and
  the project root's ``.env`` (trusted project only) into this session's
  own environment mapping (:func:`agentao._env.session_env`), never into
  ``os.environ``: the LLM settings and MCP ``${VAR}`` references read it
- ``LLM_PROVIDER`` and provider-prefixed env vars
- ``working_directory or Path.cwd()`` resolved to absolute
- ``~/.agentao/permissions.json`` (project-scope file is intentionally
  not loaded — see :class:`agentao.permissions.PermissionEngine`)
- ``<wd>/.agentao/mcp.json`` + ``~/.agentao/mcp.json`` (user wins on
  name collision; project entries may only declare new server names)
- memory roots (``<wd>/.agentao`` + ``~/.agentao``)

Then constructs subsystems explicitly and forwards them to
:class:`Agentao`. This factory is the single entry point that
touches the surrounding environment, so embedded hosts can construct
:class:`Agentao` directly with explicit injections instead.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import json
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, Mapping, Optional

from .._env import load_user_env, session_env

if TYPE_CHECKING:
    from ..agent import Agentao

logger = logging.getLogger(__name__)


def _load_settings(wd: Path) -> Dict[str, Any]:
    # This project's settings, saved on the user's side
    # (``~/.agentao/project_settings.json``). The project's own
    # ``.agentao/settings.json`` is never read (design §5.3).
    from ..project_settings import load_project_settings

    data, problem = load_project_settings(wd)
    if problem is not None:
        logger.warning("Ignoring project settings: %s", problem)
    return data


def _builtin_agents_enabled(settings: Dict[str, Any]) -> bool:
    agents = settings.get("agents")
    if isinstance(agents, dict) and isinstance(agents.get("enable_builtin"), bool):
        return agents["enable_builtin"]
    if isinstance(settings.get("enable_builtin_agents"), bool):
        return settings["enable_builtin_agents"]
    return False


def resolve_provider_name(env: Optional[Mapping[str, str]] = None) -> str:
    """The configured LLM provider id, normalized.

    Reads ``LLM_PROVIDER`` (default ``OPENAI``) and applies the canonical
    ``.strip().upper()`` casing used to build the ``{PROVIDER}_API_KEY`` /
    ``{PROVIDER}_BASE_URL`` / ``{PROVIDER}_MODEL`` lookups. Peers and tests
    that need the provider id should call this rather than re-implementing
    the default literal + casing; :func:`discover_llm_kwargs` builds the
    value extraction on top of it.

    ``env`` is the mapping to read instead of ``os.environ`` — how the ACP
    server resolves a session's configuration without writing it into the
    process environment (:mod:`agentao.embedding.llm_config`).
    """
    source = os.environ if env is None else env
    return source.get("LLM_PROVIDER", "OPENAI").strip().upper()


def discover_llm_kwargs(env: Optional[Mapping[str, str]] = None) -> Dict[str, Any]:
    """Resolve the LLM kwargs from environment variables.

    Reads ``LLM_PROVIDER`` (default ``OPENAI``) and the provider-prefixed
    ``{PROVIDER}_API_KEY`` / ``{PROVIDER}_BASE_URL`` /
    ``{PROVIDER}_MODEL`` / ``{PROVIDER}_API_FORMAT``, plus the provider-agnostic
    ``LLM_TEMPERATURE``,
    ``LLM_MAX_TOKENS``, ``LLM_EXTRA_BODY``, ``LLM_PROMPT_CACHE`` and
    ``LLM_PROMPT_CACHE_TTL``. Missing values are omitted from the returned dict
    so the caller can ``setdefault`` / merge without colliding with explicit
    ``None`` overrides.

    ``{PROVIDER}_API_FORMAT`` names the wire protocol spoken to that
    provider block's endpoint (``openai-completions``, the default,
    ``anthropic-messages`` or ``openai-responses``). It rides the provider prefix because it is a
    property of the endpoint, not a request preference, and it is never
    inferred: ``LLM_PROVIDER=ANTHROPIC`` pointing at an OpenAI-compatible
    gateway is a working configuration, and the name must not change its
    wire. An unknown value raises from :class:`agentao.llm.LLMClient`.

    ``LLM_PROMPT_CACHE`` opts the endpoint into explicit prompt-cache
    breakpoints (``anthropic``, or ``off`` / empty for the default). It is
    **not** inferred from the base URL or the model name: agentao can verify
    that the SDK forwards the key but not that a given gateway honours it, so
    the operator names it for the endpoint they verified. An unknown value
    raises from :class:`agentao.llm.LLMClient` rather than being warned and
    skipped — unlike ``LLM_EXTRA_BODY``, a typo here would silently disable the
    very thing it was set to enable, which is indistinguishable from caching
    that does not work.

    ``LLM_EXTRA_BODY`` is a JSON **object** (forwarded as the SDK's
    ``extra_body`` request option). Unlike ``LLM_TEMPERATURE`` /
    ``LLM_MAX_TOKENS`` — which call ``float()`` / ``int()`` and **raise** on
    malformed values — a malformed *or* valid-but-non-object
    ``LLM_EXTRA_BODY`` is intentionally tolerated: it is warned and skipped
    so the env-warning policy governs the env path rather than a confusing
    downstream ``TypeError`` at construction. An empty / whitespace-only
    value is treated as unset (skipped **silently**, no warning) — a common
    "disable this var" idiom should not log on every startup.

    Test code that wants to mirror the factory's contract (e.g. the
    suite's autouse credential-stub fixture) should call this rather
    than re-implementing the prefix scheme.

    ``env`` is the mapping to read instead of ``os.environ``; see
    :func:`resolve_provider_name`.
    """
    source = os.environ if env is None else env
    provider = resolve_provider_name(source)
    out: Dict[str, Any] = {}
    if (v := source.get(f"{provider}_API_KEY")) is not None:
        out["api_key"] = v
    if (v := source.get(f"{provider}_BASE_URL")) is not None:
        out["base_url"] = v
    if (v := source.get(f"{provider}_MODEL")) is not None:
        out["model"] = v
    if (v := source.get(f"{provider}_API_FORMAT")) is not None and v.strip():
        out["api_format"] = v.strip()
    if (v := source.get("LLM_TEMPERATURE")) is not None:
        out["temperature"] = float(v)
    if (v := source.get("LLM_MAX_TOKENS")) is not None:
        out["max_tokens"] = int(v)
    if (v := source.get("LLM_PROMPT_CACHE")) is not None and v.strip():
        out["prompt_cache"] = v.strip()
    if (v := source.get("LLM_PROMPT_CACHE_TTL")) is not None and v.strip():
        out["prompt_cache_ttl"] = v.strip()
    if (v := source.get("LLM_EXTRA_BODY")) is not None and v.strip():
        try:
            parsed = json.loads(v)
        except (ValueError, TypeError):
            logger.warning(
                "LLM_EXTRA_BODY is not valid JSON; ignoring it."
            )
        else:
            if isinstance(parsed, dict):
                out["extra_body"] = parsed
            else:
                logger.warning(
                    "LLM_EXTRA_BODY must be a JSON object (got %s); ignoring it.",
                    type(parsed).__name__,
                )
    return out


def _default_summary_store(
    memory_root: Optional[Path], project_root: Optional[Path], filesystem: Any,
) -> Any:
    """The session-summary store of a manager this factory builds (design
    ``file-based-memory.md`` §4.1 / §4.7). First match wins:

    - no memory root, or a project root without a project key: in memory;
    - ``filesystem`` is ``None`` (tools build a ``LocalFileSystem`` lazily) or
      exactly a ``LocalFileSystem``: the project's local JSONL file;
    - any other ``FileSystem``: in memory. The check is exact, so a subclass a
      host wrote to restrict paths does not get a new local write path.

    A host that passes ``memory_manager=`` never reaches this: its manager
    owns its summaries.

    Keyed by the project root, not ``working_directory``, on purpose: every
    working directory under one root shares the file and its clear. A host
    running tenants under one root isolates them by injecting a manager per
    tenant (design §7 decision 3; multi-tenant guide). Pinned by
    ``tests/test_session_summaries_jsonl.py``.
    """
    from ..capabilities.filesystem import LocalFileSystem
    from ..memory.summaries import (
        InMemorySummaryStore,
        JsonlSummaryStore,
        project_sessions_path,
    )

    if memory_root is None or project_root is None:
        return InMemorySummaryStore()
    if filesystem is not None and type(filesystem) is not LocalFileSystem:
        return InMemorySummaryStore()
    path = project_sessions_path(memory_root, project_root)
    if path is None:
        return InMemorySummaryStore()
    return JsonlSummaryStore(path)


def build_from_environment(
    working_directory: Optional[Path] = None,
    *,
    resolved_llm: Optional[Mapping[str, Any]] = None,
    environment: Optional[Mapping[str, str]] = None,
    **overrides: Any,
) -> "Agentao":
    """Build an :class:`Agentao` instance from the surrounding environment.

    Args:
        working_directory: Project root used for ``.agentao/`` lookups.
            When ``None``, falls back to ``Path.cwd()``. The result is
            always resolved to an absolute path before forwarding to
            ``Agentao(working_directory=...)`` so the runtime is frozen
            (no later cwd-implicit reads).
        **overrides: Any keyword accepted by ``Agentao.__init__`` —
            takes priority over the values discovered from disk / env.
            ``llm_client``, ``permission_engine``, ``memory_manager``,
            ``skill_manager``, ``project_instructions``, ``mcp_manager``,
            ``filesystem``, ``shell``, ``transport``, ``logger``,
            ``temperature``, ``max_context_tokens``, ``plan_session``
            are all valid here. ``permission_mode`` (not ``"plan"``) is
            applied to the engine this factory loads from the permission
            files, keeping the user's rules, rather than replacing it with
            a rule-less one; the agent starts in it silently, as with
            ``Agentao``. With an explicit ``permission_engine`` it is
            refused, as by ``Agentao`` itself. ``bg_store``,
            ``sandbox_policy`` and ``replay_config`` default to the
            interactive CLI's wiring (``replay_config`` from the ``replay`` block of
            this project's settings in ``~/.agentao/project_settings.json``;
            a project's own ``.agentao/settings.json`` is not read); an
            explicit ``None`` disables each.
        resolved_llm: LLM kwargs the caller already resolved (the
            :func:`discover_llm_kwargs` shape). When given, the factory
            neither loads a ``.env`` into ``os.environ`` nor reads LLM
            settings from the process environment — the ACP server's path,
            where one process serves sessions from several projects and a
            write to the shared environment would carry one project's
            credentials into the next (see
            :mod:`agentao.embedding.llm_config`). ``overrides`` still win.
        environment: The session's environment, already loaded by the
            caller: the CLI and ``agentao run`` pass the process environment
            their own ``load_env_files`` produced. When given, no ``.env``
            is read again: the LLM settings and MCP ``${VAR}`` references
            read this mapping (copied), so one construction resolves the
            project's ``.env`` once. ``None`` (default): the factory resolves
            the session's own (``~/.env`` into ``os.environ``, a trusted
            project's ``.env`` layered into a mapping of the session's,
            :func:`agentao._env.session_env`).

    Returns:
        A fully-constructed :class:`Agentao` instance bound to
        ``working_directory``.
    """
    # Local imports keep the embedding package light — pulling
    # ``Agentao`` (and through it the LLM stack) at module import time
    # would defeat the point of having a thin entry surface.
    from ..agent import Agentao
    from ..agents.bg_store import BackgroundTaskStore
    from ..mcp import FileBackedMCPRegistry
    from ..memory import MemoryManager, SQLiteMemoryStore
    from ..paths import user_root
    from ..permissions import PermissionEngine, _parse_construction_permission_mode
    from ..replay import load_replay_config
    from ..sandbox import SandboxPolicy
    from .permission_loader import load_permission_config

    wd = (working_directory or Path.cwd()).expanduser().resolve()

    # One project trust decision for the session, before anything of the
    # project is read; the root is found as the CLI finds it, by walking up
    # from ``wd`` (design project-trust-gate.md §5.0). The agent and every
    # loader below share it.
    # ``"record"`` by default: the user's saved decision; ``"trusted"`` /
    # ``"untrusted"`` decide for this session at the resolved root.
    from ..trust import resolve_project_root, session_decision

    project_trust = session_decision(
        overrides.get("project_trust"), resolve_project_root(wd),
        default="record", caller="build_from_environment()",
    )
    overrides["project_trust"] = project_trust

    permission_engine = overrides.pop("permission_engine", None)
    # ``Agentao(permission_mode=)`` builds a rule-less engine and refuses an
    # explicit one — but this factory always passes one, so forwarding the
    # key would raise for a caller who supplied only the mode. Apply it to
    # the file-loaded engine instead: dropping the user's permission rules
    # for a preset would be the fail-open reading. Parsed here so a bad
    # mode fails before the project settings are read, the ``.env`` is loaded
    # into ``os.environ``, or the stores are opened. With an explicit engine
    # the pair is refused here too, for the same reason: ``Agentao`` would
    # refuse it only after the memory stores and the background store were
    # opened.
    initial_mode = None
    requested_mode = overrides.pop("permission_mode", None)
    if requested_mode is not None:
        if permission_engine is not None:
            raise ValueError(
                "build_from_environment(): pass either permission_engine= or "
                "permission_mode=, not both. Set the mode on your engine, or "
                "call set_permission_mode() after construction."
            )
        initial_mode = _parse_construction_permission_mode(requested_mode)

    settings = _load_settings(wd)

    # The session's environment: the project root's ``.env`` for a trusted
    # project, then ``~/.env``; never an upward search. Only ``~/.env``, the
    # same in every project, goes into ``os.environ``. The project's file is
    # layered into a mapping of this session's, so agents built in one
    # process for different projects never see each other's variables
    # (design §6.3). A host's ``llm_config`` is a session already resolved
    # (ACP): no ``.env`` is read for it.
    env: Optional[Dict[str, str]] = None
    if environment is not None:
        env = dict(environment)  # the caller's load already resolved the files
    elif resolved_llm is None:
        load_user_env()
        env = session_env(project_trust)

    # Skip env-driven LLM discovery when the caller supplies a pre-built
    # ``llm_client``: those env values are unused on that path, and a
    # malformed ``LLM_TEMPERATURE`` / ``LLM_MAX_TOKENS`` would otherwise
    # raise here even though the values are about to be discarded.
    if "llm_client" in overrides:
        discovered_llm: Dict[str, Any] = {}
    elif resolved_llm is not None:
        discovered_llm = dict(resolved_llm)
    else:
        discovered_llm = discover_llm_kwargs(env)

    ur = user_root()
    # One record through this root, so the shell block travels with the rules instead of
    # having no route at all.
    permission_config = load_permission_config(project_root=wd, user_root=ur)
    # The shell block's consumer, and it sits **outside** the engine branch on purpose. It
    # used to be nested inside it, so a caller supplying its own ``permission_engine`` — which
    # is every ACP session, ``session/new`` and ``session/load`` alike — got the block parsed,
    # validated and then dropped: ``shell.dialect`` was honoured through this factory and
    # silently absent on the other two entry paths. Supplying an engine is taking over the
    # *rules*; it says nothing about which interpreter the user configured.
    if permission_config.shell is not None and overrides.get("shell") is None:
        from ..capabilities import LocalShellExecutor

        overrides["shell"] = LocalShellExecutor(shell_block=permission_config.shell)
    if permission_engine is None:
        permission_engine = PermissionEngine(
            project_root=wd,
            user_root=ur,
            rules=permission_config.rules,
            loaded_sources=permission_config.sources,
        )

    # Wire CLI defaults for the opt-in subsystems. Caller can disable
    # any of them by passing an explicit ``None`` — the ``in overrides``
    # check sees the key, skips the default, and forwards ``None``.
    if "bg_store" not in overrides:
        overrides["bg_store"] = BackgroundTaskStore(persistence_dir=wd)
    if "sandbox_policy" not in overrides:
        overrides["sandbox_policy"] = SandboxPolicy(project_root=wd)
    # Replay: the ``replay`` block of the project settings is read only when the
    # key is absent. An explicit value, ``None`` included, goes to
    # ``Agentao(replay_config=)`` as given, so ``None`` disables replay like
    # the subsystems above. ``Agentao`` builds the manager either way; this
    # factory never does. Best-effort: a missing/malformed replay config
    # must not abort session startup.
    if "replay_config" not in overrides:
        try:
            overrides["replay_config"] = load_replay_config(wd)
        except Exception:
            overrides["replay_config"] = None
    if "enable_builtin_agents" not in overrides:
        overrides["enable_builtin_agents"] = _builtin_agents_enabled(settings)
    # Issue #17: default MCP registry reads the same on-disk files the
    # pre-Protocol path consulted. Embedded hosts that want
    # programmatic registration pass ``mcp_registry=``. To load no
    # servers, pass an empty ``InMemoryMCPRegistry()``: ``None`` is not an
    # opt-out, because ``init_mcp`` then falls back to reading the same
    # ``mcp.json`` files (``tooling/mcp_tools.py``).
    if "mcp_registry" not in overrides and "mcp_manager" not in overrides:
        overrides["mcp_registry"] = FileBackedMCPRegistry(
            project_root=project_trust.project_root,
            user_root=user_root(),
            project_trust=project_trust,
            env=env,
        )

    memory_manager = overrides.pop("memory_manager", None)
    # Built here, so released here if ``Agentao(...)`` raises: to the
    # constructor it is an injected manager, which it leaves to its owner.
    # Built last, after the subsystem defaults above, so nothing between
    # opening the stores and the ``try`` below can raise and strand them.
    built_memory_manager: Optional[MemoryManager] = None
    if memory_manager is None:
        # Project store always succeeds — degrades to ``:memory:`` on disk
        # error (matches the pre-#16 behavior in restricted environments
        # like ACP subprocess launches). User store is optional and opened
        # strictly. If it cannot be opened, the manager has no user store:
        # user memories are not read, and ``MemoryManager.upsert`` saves a
        # user-scope write to the project store and logs that (#260).
        project_store = SQLiteMemoryStore.open_or_memory(
            wd / ".agentao" / "memory.db"
        )
        user_store: Optional[SQLiteMemoryStore] = None
        user_problem: Optional[str] = None
        user = user_root()
        if user is not None:
            try:
                user_store = SQLiteMemoryStore.open(user / "memory.db")
            except (OSError, sqlite3.Error) as exc:
                user_problem = (
                    f"The user memory store at {user / 'memory.db'} could not be "
                    f"opened ({type(exc).__name__}: {exc}). User memories are not "
                    f"read this session, and user-scope saves go to the project store."
                )
                logger.warning(
                    "User memory store at %s unavailable (%s: %s); "
                    "user memories are not read this session, and "
                    "user-scope writes go to the project store.",
                    user / "memory.db",
                    type(exc).__name__,
                    exc,
                )
        memory_manager = MemoryManager(
            project_store=project_store,
            user_store=user_store,
            summary_store=_default_summary_store(
                user / "memory" if user is not None else None,
                project_trust.project_root,
                overrides.get("filesystem"),
            ),
        )
        if user_problem is not None:
            memory_manager.note_store_problem("user", user_problem)
        built_memory_manager = memory_manager

    # When the caller supplied an ``llm_client``, do not surface the
    # factory-discovered raw provider kwargs — the constructor would
    # reject the combination as a programmer error.
    kwargs: Dict[str, Any] = dict(
        working_directory=wd,
        permission_engine=permission_engine,
        memory_manager=memory_manager,
    )
    if "llm_client" not in overrides:
        kwargs.update(discovered_llm)
    kwargs.update(overrides)

    try:
        agent = Agentao(**kwargs)
        if initial_mode is not None:
            # Same silent start as ``Agentao(permission_mode=)``; the engine is
            # the file-loaded one, so the user's rules stay.
            from ..runtime.permission_mode import _set_initial_permission_mode

            try:
                _set_initial_permission_mode(agent, initial_mode)
            except BaseException:
                # Releases what the agent built; the memory manager is not
                # the agent's yet, and is closed below. Not ``close()``: a
                # Ctrl-C inside its MCP disconnect skips the log close, and
                # no caller ever gets this agent to call ``close()`` again.
                agent._release_failed_construction()
                raise
        # Built for this agent alone, and the caller never sees it: the
        # agent's ``close()`` releases it from here on.
        if built_memory_manager is not None:
            agent._adopt_memory_manager(built_memory_manager)
    except BaseException:
        if built_memory_manager is not None:
            try:
                built_memory_manager.close()
            except Exception:
                logger.warning(
                    "memory close after a failed construction", exc_info=True
                )
        raise
    return agent
