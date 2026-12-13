"""Base tool classes."""

import logging
from abc import ABC, abstractmethod
from pathlib import Path
from typing import (
    TYPE_CHECKING,
    AbstractSet,
    Any,
    Callable,
    Dict,
    FrozenSet,
    List,
    Optional,
    Tuple,
    Union,
)

if TYPE_CHECKING:
    from ..capabilities import FileSystem, ShellExecutor

_logger = logging.getLogger(__name__)


class _BaseTool(ABC):
    """Internal: every non-execute concern shared by sync and async tools.

    Carries the per-instance slots, capability accessors, path-resolution
    helpers, the full metadata surface, and the OpenAI schema serializer.
    Not a public class — callers should subclass :class:`Tool` (sync) or
    :class:`AsyncToolBase` (async); :data:`RegistrableTool` is the public
    union type that registry / planner / executor signatures use.

    The split exists so ``AsyncToolBase`` inherits exactly ``Tool``'s
    surface without copy-paste drift; the only difference between the
    two leaf classes is the abstract ``execute`` vs ``async_execute``.
    """

    def __init__(self):
        self.output_callback: Optional[Callable[[str], None]] = None
        # Per-session working directory bound by Agentao at registration time.
        # ``None`` = legacy behavior: relative paths resolve against the
        # process cwd at call time. A ``Path`` binds the tool to a specific
        # session cwd so two ACP sessions with different cwd values do not
        # leak state through relative file paths.
        self.working_directory: Optional[Path] = None
        # Capability injection. ``None`` means "construct a local default
        # lazily at first use"; embedded hosts override at registration
        # time to redirect IO through Docker exec, virtual FS, audit
        # proxy, etc.
        self.filesystem: Optional["FileSystem"] = None
        self.shell: Optional["ShellExecutor"] = None

    def _get_fs(self) -> "FileSystem":
        """Lazy accessor — build a ``LocalFileSystem`` on first use."""
        if self.filesystem is None:
            from ..capabilities import LocalFileSystem
            self.filesystem = LocalFileSystem()
        return self.filesystem

    def _get_shell(self) -> "ShellExecutor":
        """Lazy accessor — build a ``LocalShellExecutor`` on first use."""
        if self.shell is None:
            from ..capabilities import LocalShellExecutor
            self.shell = LocalShellExecutor()
        return self.shell

    # ------------------------------------------------------------------
    # Path resolution helpers (Issue 05)
    # ------------------------------------------------------------------

    def _resolve_path(self, raw: str) -> Path:
        """Resolve a user-supplied path against this tool's working directory.

        - ``~`` is expanded.
        - Absolute paths pass through unchanged.
        - Relative paths are joined to ``self.working_directory`` if set;
          otherwise returned as a relative ``Path`` (legacy: ``open()`` and
          friends resolve them against the process cwd).

        Deliberately does NOT call ``.resolve()`` on the result — we preserve
        the path the caller supplied so error messages stay readable. If a
        caller needs the canonical absolute path, they can call ``.resolve()``
        themselves.
        """
        p = Path(raw).expanduser()
        if p.is_absolute():
            return p
        if self.working_directory is not None:
            return self.working_directory / p
        return p

    def _resolve_directory(self, raw: str) -> Path:
        """Like :meth:`_resolve_path` but always returns a resolved absolute path.

        Shell and search tools need the canonical path because they pass it
        to subprocesses via ``cwd=`` and use it for ``path.relative_to``
        computations. Uses ``.resolve()`` so symlinks are followed once.
        """
        p = Path(raw).expanduser()
        if not p.is_absolute() and self.working_directory is not None:
            p = self.working_directory / p
        return p.resolve()

    @property
    @abstractmethod
    def name(self) -> str:
        """Tool name."""
        pass

    @property
    @abstractmethod
    def description(self) -> str:
        """Tool description."""
        pass

    @property
    @abstractmethod
    def parameters(self) -> Dict[str, Any]:
        """Tool parameters schema (JSON Schema)."""
        pass

    @property
    def requires_confirmation(self) -> bool:
        """Whether this tool requires user confirmation before execution."""
        return False

    @property
    def is_read_only(self) -> bool:
        """Whether this tool is allowed in read-only mode.

        True for tools that never write files, run commands, or change state
        outside the current session: the readers (read_file, glob,
        search_file_content, etc.), and tools whose only effect is session
        state (activate_skill, todo_write). A tool that persists anything,
        such as save_memory's SQLite write, stays False. The one deliberate
        exception is update_goal, which the CLI's /goal loop injects: it
        writes the goal record (.agentao/goal.json), a status signal the
        host owns, never the user's files. Read-only mode denies every tool
        that returns False, before any permission rule is consulted.

        It also decides batching: the calls of one model response run in
        parallel only when every tool that runs answers ``True``; otherwise
        the batch runs one call at a time, in order
        (``runtime/tool_executor.py::_all_read_only``). A sub-agent call
        (``agent_*``) answers ``True`` but still makes the batch serial,
        except in read-only mode or for a background launch, because the
        sub-agent can write files.
        """
        return False

    @property
    def copies_to_subagents(self) -> bool:
        """Whether a host tool may be passed down to a sub-agent, as a copy.

        ``False`` by default, and only consulted for tools whose registered
        origin is ``host`` — a built-in is rebuilt from the sub-agent's own
        dependencies and an ``mcp_`` tool is the parent's instance, neither of
        which asks this question (SUB-03,
        ``docs/design/subagent-runtime-safety-plan.md``).

        Returning ``True`` is a promise the runtime cannot check, and it says
        three things:

        1. the tool suits a sub-task at all;
        2. it tolerates ``copy.copy`` — one shallow copy is made per spawn, so
           the sub-agent's call cannot rebind an attribute on the parent's
           instance;
        3. every dependency the copy still *shares* with the original — a
           closure, an HTTP client, a connection pool, a container handle —
           tolerates concurrent use from the parent and the sub-agent, which
           run on different threads.

        (3) is the one that bites, because a shallow copy separates only the
        instance's own attributes. A tool that needs a deeper split should
        implement ``__copy__``; that is covered by the same promise.

        The copy is made once at spawn rather than per call, so a tool may
        keep state across the calls of one sub-task.

        A tool that declares nothing is absent from the sub-agent, **and so is
        the name it occupied**: a host tool that replaced ``read_file`` does
        not leave the built-in ``read_file`` visible underneath it. The
        declaration does not bypass the definition's ``tools:`` allowlist.

        Override it as a ``@property`` or a plain class attribute holding a
        bool. A bare ``def copies_to_subagents(self)`` is read as **no**
        declaration and logged, because a bound method is truthy whatever it
        returns — that is the one way to get this wrong that would otherwise
        opt a tool in silently.
        """
        return False

    def to_openai_format(self) -> Dict[str, Any]:
        """Convert tool to OpenAI function format."""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


class Tool(_BaseTool):
    """Sync base class for all tools.

    Subclasses implement :meth:`execute`; every other concern (metadata
    properties, capability accessors, path helpers, OpenAI schema
    serialization) is inherited from :class:`_BaseTool` and is identical
    to what was on this class historically — extracting the shared base
    is purely a structural change so :class:`AsyncToolBase` can mirror
    the same surface without drift.
    """

    @abstractmethod
    def execute(self, **kwargs) -> str:
        """Execute the tool with given parameters.

        Args:
            **kwargs: Tool parameters

        Returns:
            Tool execution result as string
        """
        pass


class AsyncToolBase(_BaseTool):
    """Async sibling of :class:`Tool`.

    Identical surface to :class:`Tool`, but execution is asynchronous via
    :meth:`async_execute`. Drops directly into the existing
    :class:`ToolRegistry` — no adapter needed; the executor's dispatcher
    detects the type and bridges through ``run_coroutine_threadsafe`` onto
    the host event loop captured at :meth:`Agentao.arun` entry.

    Subclasses that hold loop-affine state (``aiohttp.ClientSession``,
    async DB pools, ``anyio`` task groups) should be invoked via
    :meth:`Agentao.arun` so the host loop is captured. The sync
    :meth:`Agentao.chat` fallback supports only loop-independent async
    tools (those that create and tear down all loop-bound resources
    inside a single ``async_execute`` call).
    """

    @abstractmethod
    async def async_execute(self, **kwargs) -> str:
        """Asynchronously execute the tool.

        Args:
            **kwargs: Tool parameters

        Returns:
            Tool execution result as string.
        """
        pass


# Public union: any tool the registry / planner / executor accepts.
RegistrableTool = Union[Tool, AsyncToolBase]


SHELL_TOOL_NAME = "run_shell_command"  # TOOL-01: one shell tool, and the floor gates on this name


def _declares_shell_spec(tool: object) -> bool:
    """Whether ``tool`` answers TOOL-01's question, without asking it.

    Deliberately never evaluates it. ``hasattr`` on the instance would call the property,
    which runs host code during registration — a provider that walks a ladder can be slow,
    and one that raises would read here as "does not declare" rather than as a failure to
    resolve. Both spellings a tool can use are checked without touching the value: defined
    on the class (a property or class attribute), or assigned in ``__init__``.
    """
    return hasattr(type(tool), "shell_spec") or "shell_spec" in vars(tool)


# Where a registered tool came from (SUB-02, ``docs/design/subagent-runtime-safety-plan.md``).
# Sub-agents decide by it: a built-in is rebuilt from the sub-agent's own dependencies, an MCP
# tool is the parent's instance, and everything else is left out. ``host`` is the default and
# the fail-closed reading, so a tool registered by a bare ``agent.tools.register(tool)`` is a
# host tool.
TOOL_ORIGINS: frozenset = frozenset({"builtin", "host", "mcp", "agent", "plan"})


class ToolRegistry:
    """Registry for managing tools."""

    # Class-level annotation so ``typing.get_type_hints(ToolRegistry)``
    # exposes ``tools: Dict[str, RegistrableTool]`` for the type-boundary
    # acceptance check. The value is still assigned per-instance below.
    tools: Dict[str, RegistrableTool]

    def __init__(self):
        self.tools = {}
        # name -> (the instance registered, its origin). The instance is kept so that a write
        # to ``self.tools`` that bypasses ``register`` reads as ``host`` rather than inheriting
        # the origin of whatever was registered under that name before.
        self._origins: Dict[str, Tuple[RegistrableTool, str]] = {}

    def register(
        self, tool: RegistrableTool, *, replace: bool = False, origin: str = "host",
    ) -> None:
        """Register a tool.

        When ``replace`` is ``False`` (default) and a tool with the same
        name is already registered, logs a warning so accidental MCP /
        built-in name collisions stay visible in agentao.log. When
        ``replace`` is ``True`` the overwrite is intentional (a host
        ``extra_tools`` entry deliberately replacing a built-in / agent
        tool) and is performed silently. Either way the last write wins.

        ``origin`` records where the tool came from, one of
        :data:`TOOL_ORIGINS`. A host leaves it at ``host``; the other values
        are what agentao's own registration sites pass. A replacement
        overwrites the name's origin, so a host tool that replaced a
        built-in reads as ``host`` even when it is an instance of the
        built-in's own class.
        """
        if origin not in TOOL_ORIGINS:
            raise ValueError(
                f"Unknown tool origin {origin!r}; expected one of {sorted(TOOL_ORIGINS)}."
            )
        if tool.name == SHELL_TOOL_NAME and not _declares_shell_spec(tool):
            raise ValueError(
                f"TOOL-01: {type(tool).__name__} registered as '{SHELL_TOOL_NAME}' does not "
                "expose `shell_spec`. The command floor gates on this tool's name — that name "
                "is its only hook — so a replacement that cannot name its dialect leaves the "
                "floor scanning one shell's syntax with another's patterns and reporting a "
                "clean result. Implement `agentao.capabilities.shell_spec.ShellSpecProvider`."
            )
        if tool.name in self.tools and not replace:
            _logger.warning(
                "Tool '%s' is already registered; overwriting with %s",
                tool.name,
                type(tool).__name__,
            )
        self.tools[tool.name] = tool
        self._origins[tool.name] = (tool, origin)

    def unregister(self, name: str) -> bool:
        """Remove ``name`` from the registry.

        Returns whether a tool was actually present (``False`` for an
        unknown name — non-raising, mirroring ``dict.pop`` semantics). A
        pure dict operation with no side effects; capability unbinding is
        not needed because the removed instance is simply dropped.
        """
        self._origins.pop(name, None)
        return self.tools.pop(name, None) is not None

    def origin(self, name: str) -> str:
        """Where the tool registered under ``name`` came from.

        One of :data:`TOOL_ORIGINS`. A tool placed in :attr:`tools` without
        going through :meth:`register` reads as ``host``.

        Raises:
            KeyError: when no tool is registered under ``name``, as :meth:`get`.
        """
        tool = self.get(name)
        recorded = self._origins.get(name)
        if recorded is None or recorded[0] is not tool:
            return "host"
        return recorded[1]

    def get(self, name: str) -> RegistrableTool:
        """Get a tool by name.

        Raises:
            KeyError: with a descriptive message listing available tools.
        """
        if name not in self.tools:
            raise KeyError(self.not_found_message(name))
        return self.tools[name]

    def not_found_message(self, name: str, hidden: AbstractSet[str] = frozenset()) -> str:
        """The "not found" text for ``name``, listing the tools not in ``hidden``.

        The planner passes the tools excluded on the current endpoint as
        ``hidden``, so the list names only what the model can call there
        (docs/design/mcp-tool-schema-compat.md D7).
        """
        available = ", ".join(sorted(n for n in self.tools if n not in hidden)) or "<none>"
        return f"Tool '{name}' not found. Available tools: {available}"

    def excluded_names(self, key: Any) -> FrozenSet[str]:
        """MCP tools a verified rule says the endpoint ``key`` refuses (design D6).

        ``key`` is ``(api_format, canonical base_url, model)`` or ``None``;
        ``None`` excludes nothing. Only tools registered with origin ``mcp``
        that are ``McpTool`` instances are asked (``isinstance``, never an
        attribute probe: a host tool's ``declarable`` means nothing here),
        and only an answer that ``is False`` excludes one. A tool whose
        answer raises stays offered, with a warning.
        """
        if key is None:
            return frozenset()
        candidates = [
            (name, tool) for name, tool in self.tools.items()
            if self._origins.get(name, (None, None))[0] is tool
            and self._origins[name][1] == "mcp"
        ]
        if not candidates:
            return frozenset()
        # Deferred: only reached with MCP tools registered, so the SDK is loaded.
        from ..mcp.tool import McpTool

        excluded = set()
        for name, tool in candidates:
            if not isinstance(tool, McpTool):
                continue
            try:
                answer = tool.declarable(key)
            except Exception:
                _logger.warning(
                    "Could not decide whether tool '%s' is offered on this "
                    "endpoint; offering it", name, exc_info=True,
                )
                continue
            if answer is False:
                excluded.add(name)
        return frozenset(excluded)

    def list_tools(self) -> List[RegistrableTool]:
        """List all registered tools."""
        return list(self.tools.values())

    # Tools that are only exposed to the model when plan mode is active.
    # Centralised here so the chat loop, token accounting, and tests stay in sync.
    _PLAN_ONLY_TOOLS = frozenset({"plan_save", "plan_finalize"})

    def to_openai_format(
        self,
        *,
        plan_mode: bool = False,
        key: Any = None,
        excluded: Optional[AbstractSet[str]] = None,
    ) -> List[Dict[str, Any]]:
        """Convert all tools to OpenAI function-calling format.

        Args:
            plan_mode: When ``False`` (default), plan-only tools (``plan_save``,
                ``plan_finalize``) are omitted from the schema. The chat loop
                passes the current plan-session state so the model only sees
                these tools while plan mode is active.
            key: The request's ``(api_format, canonical base_url, model)``.
                MCP tools a verified rule says that endpoint refuses are left
                out (:meth:`excluded_names`). ``None`` (default) leaves out
                nothing, so a host calling this directly sees no change; every
                call site in agentao passes the key it computed
                (docs/design/mcp-tool-schema-compat.md D6).
            excluded: The names already decided for this request. When given,
                they are used as they are and ``key`` is not asked again: the
                chat loop builds the request from the same answer that history
                normalization and the planner use (§9 R4), so a second
                decision cannot disagree with the first.

        Tools are emitted in alphabetical order by name so the LLM-facing
        schema stays stable across sessions even when registration order
        shifts (MCP discovery timing, plugin load order, mid-session skill
        activation). An unstable tool prefix would invalidate the prompt
        cache on every turn that re-orders.
        """
        if excluded is None:
            excluded = self.excluded_names(key)
        return [
            tool.to_openai_format()
            for tool in sorted(self.tools.values(), key=lambda t: t.name)
            if (plan_mode or tool.name not in self._PLAN_ONLY_TOOLS)
            and tool.name not in excluded
        ]
