"""AgentManager — loads agent definitions and creates AgentToolWrapper instances.

**Trust.** A project definition (``.agentao/agents/*.md``) is repository
content, read like ``AGENTAO.md``: instructions, not policy. It cannot widen
what a sub-agent may do. ``tools`` only narrows the parent's registry, the
child's permission engine is a snapshot of the parent's, and its key, base URL
and wire are the parent's (a ``Provider/`` prefix on ``model`` is dropped).
Three things are still enforced here, because a checked-in file must not
change them behind the user's back:

- a project definition never takes a built-in agent's name, whether or not
  the built-ins are enabled (the file is ignored and a warning logged), so
  enabling them never changes what runs under that name; names are compared as the tool name
  they become, so ``codebase_investigator`` collides with
  ``codebase-investigator``;
- ``max_turns`` is capped at :data:`MAX_TURNS_LIMIT`;
- ``temperature`` must be a finite number in ``[0, 2]``.

An invalid ``max_turns`` or ``temperature`` falls back to the default (15
turns; the parent's temperature) with a warning, rather than dropping the
whole definition. Executing what a project supplies (MCP servers, plugin
hooks) is a separate question: ``docs/design/project-trust-gate.md``.
"""

import logging
import math
from pathlib import Path
from typing import AbstractSet, Any, Callable, Dict, Iterable, List, Optional, TYPE_CHECKING

from agentao.frontmatter import parse_frontmatter

from ..tools.base import RegistrableTool, Tool
from ..transport.events import AgentEvent
from .tools import AgentToolWrapper, CheckBackgroundAgentTool

logger = logging.getLogger(__name__)

#: The most turns a definition may ask for; the built-in agents use 100.
MAX_TURNS_LIMIT = 100
DEFAULT_MAX_TURNS = 15
#: The range every supported wire accepts.
TEMPERATURE_RANGE = (0.0, 2.0)


def _tool_key(name: Any) -> str:
    """The name as the ``agent_*`` tool it becomes (``AgentToolWrapper.name``)."""
    return str(name).replace("-", "_")


def _max_turns(raw: Any, source: str, warn: Callable[[str], None]) -> int:
    """``raw`` as a turn count in ``[1, MAX_TURNS_LIMIT]``."""
    if raw is None:
        return DEFAULT_MAX_TURNS
    value: Optional[int] = None
    if isinstance(raw, bool):
        value = None
    elif isinstance(raw, int):
        value = raw
    elif isinstance(raw, float) and math.isfinite(raw) and raw.is_integer():
        value = int(raw)
    elif isinstance(raw, str) and raw.strip().isdigit():
        value = int(raw.strip())
    if value is None or value < 1:
        warn(f"{source}: max_turns {raw!r} is not a positive integer; using {DEFAULT_MAX_TURNS}")
        return DEFAULT_MAX_TURNS
    if value > MAX_TURNS_LIMIT:
        warn(f"{source}: max_turns {value} is above the limit; using {MAX_TURNS_LIMIT}")
        return MAX_TURNS_LIMIT
    return value


def _temperature(raw: Any, source: str, warn: Callable[[str], None]) -> Optional[float]:
    """``raw`` as a finite temperature in range, or ``None`` (inherit the parent's)."""
    if raw is None:
        return None
    value: Optional[float] = None
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        value = float(raw)
    elif isinstance(raw, str):
        try:
            value = float(raw.strip())
        except ValueError:
            value = None
    low, high = TEMPERATURE_RANGE
    if value is None or not math.isfinite(value) or not low <= value <= high:
        warn(f"{source}: temperature {raw!r} is not a number in [{low:g}, {high:g}]; "
             "inheriting the parent's")
        return None
    return value


if TYPE_CHECKING:
    # Declared here, not at module scope: the plugin subsystem is an
    # optional dependency, so ``plugin_agent_errors`` keeps its real
    # import inside the function body. Without these the string
    # annotations on that method name types that nothing ever binds, so
    # no static checker can resolve them (ruff F821).
    from agentao.plugins.models import PluginAgentDefinition, PluginLoadError

    from .bg_store import BackgroundTaskStore


def _builtin_names(builtin_dir: Path) -> "frozenset[str]":
    """The tool keys of the built-in agents, read from their definitions
    (``name:`` or the file stem), whether or not built-ins are enabled."""
    names = set()
    for md_file in builtin_dir.glob("*.md"):
        try:
            frontmatter, _ = parse_frontmatter(md_file.read_text(encoding="utf-8"), source=str(md_file))
            names.add(_tool_key(str(frontmatter.get("name", md_file.stem))))
        except Exception:  # a built-in that cannot be read still reserves its stem
            names.add(_tool_key(md_file.stem))
    return frozenset(names)


class AgentManager:
    """Discovers and manages agent definitions from Markdown files with YAML frontmatter."""

    def __init__(
        self,
        *,
        project_root: Optional[Path] = None,
        include_builtin_agents: bool = False,
    ):
        self.definitions: Dict[str, Dict[str, Any]] = {}
        #: What loading refused or corrected, in order; also logged.
        self.load_warnings: List[str] = []
        self.project_root = (project_root or Path.cwd()).expanduser().resolve()
        self.include_builtin_agents = include_builtin_agents
        self._load_definitions()

    def _warn(self, message: str) -> None:
        self.load_warnings.append(message)
        logger.warning("%s", message)

    def _load_definitions(self):
        # 1. Built-in definitions: agentao/agents/definitions/*.md
        builtin_dir = Path(__file__).parent / "definitions"
        if self.include_builtin_agents:
            self._scan_directory(builtin_dir)

        # 2. User-defined: .agentao/agents/*.md (project-level). Never under a
        # built-in's name, whether or not built-ins are enabled: the user
        # would run the repository's prompt, tools and model under a name
        # they trust, and enabling built-ins later would change which one runs.
        user_dir = self.project_root / ".agentao" / "agents"
        self._scan_directory(user_dir, reserved=_builtin_names(builtin_dir))

    def _scan_directory(self, directory: Path, reserved: AbstractSet[str] = frozenset()):
        if not directory.exists():
            return

        for md_file in sorted(directory.glob("*.md")):
            try:
                content = md_file.read_text(encoding="utf-8")
                frontmatter, body = parse_frontmatter(content, source=str(md_file))

                name = frontmatter.get("name", md_file.stem)
                if _tool_key(name) in reserved:
                    kept = (
                        "the built-in is kept and this definition is ignored"
                        if self.include_builtin_agents
                        else "built-in names are reserved even with the built-ins off, "
                             "so this definition is ignored"
                    )
                    self._warn(
                        f"{md_file}: agent {name!r} has the name of a built-in agent; "
                        f"{kept}. Rename it."
                    )
                    continue
                description = frontmatter.get("description", "")
                tools_list = frontmatter.get("tools")  # None means all tools
                max_turns = _max_turns(frontmatter.get("max_turns"), str(md_file), self._warn)
                # model: optional "Provider/model-name" or bare "model-name"; None = inherit parent
                model = frontmatter.get("model") or None
                # temperature: optional float; None = inherit parent
                temperature = _temperature(frontmatter.get("temperature"), str(md_file), self._warn)

                # Parse tools as list if it's a string
                if isinstance(tools_list, str):
                    tools_list = [t.strip() for t in tools_list.split(",")]

                self.definitions[name] = {
                    "name": name,
                    "description": description,
                    "tools": tools_list,
                    "max_turns": max_turns,
                    "system_instructions": body.strip() or None,
                    "model": model,
                    "temperature": temperature,
                }
            except Exception as exc:
                self._warn(f"{md_file}: agent definition not loaded ({type(exc).__name__})")
                continue

    # ------------------------------------------------------------------
    # Plugin agent registration
    # ------------------------------------------------------------------

    def plugin_agent_errors(
        self,
        agent_defs: "list[PluginAgentDefinition]",
        taken: "Iterable[str]" = (),
    ) -> "list[PluginLoadError]":
        """The errors :meth:`register_plugin_agents` would return for
        *agent_defs*, without registering anything.

        *taken* holds names that are not registered yet but will be (earlier
        plugins of the same load), so a loader can check every plugin before
        it registers any (#761).
        """
        from agentao.plugins.agents import validate_no_external_collisions

        plugin_name = agent_defs[0].plugin_name if agent_defs else ""
        return validate_no_external_collisions(
            plugin_name, agent_defs, set(self.definitions.keys()) | set(taken)
        )

    def register_plugin_agents(
        self,
        agent_defs: "list[PluginAgentDefinition]",
    ) -> "list[PluginLoadError]":
        """Register plugin-provided agent definitions.

        Returns a list of collision errors.  If the list is non-empty the
        caller should treat the plugin as failed, and nothing was registered.

        Imports are deferred to avoid a hard dependency when the plugin
        subsystem is not installed.
        """
        errors = self.plugin_agent_errors(agent_defs)
        if errors:
            return errors

        for defn in agent_defs:
            frontmatter, body = parse_frontmatter(
                defn.raw_markdown, source=str(defn.source_path)
            )

            tools_list = frontmatter.get("tools")
            if isinstance(tools_list, str):
                tools_list = [t.strip() for t in tools_list.split(",")]

            source = str(defn.source_path)
            self.definitions[defn.runtime_name] = {
                "name": defn.runtime_name,
                "description": defn.description or frontmatter.get("description", ""),
                "tools": tools_list,
                "max_turns": _max_turns(frontmatter.get("max_turns"), source, self._warn),
                "system_instructions": body.strip() or None,
                "model": frontmatter.get("model") or None,
                "temperature": _temperature(frontmatter.get("temperature"), source, self._warn),
                # Plugin metadata
                "plugin_name": defn.plugin_name,
                "source_path": str(defn.source_path),
            }

        return []

    def list_agents(self) -> Dict[str, str]:
        """Return {name: description} for all loaded agents."""
        return {name: defn["description"] for name, defn in self.definitions.items()}

    def create_agent_tools(
        self,
        all_tools: Dict[str, RegistrableTool],
        llm_config_getter: Callable[[], Dict[str, Any]],
        bg_store: Optional["BackgroundTaskStore"] = None,
        event_sink: Optional[Callable[[AgentEvent], None]] = None,
        confirm_tool: Optional[Callable[[str, str, Dict[str, Any]], bool]] = None,
        ask_user: Optional[Callable[..., str]] = None,
        max_context_tokens: Optional[int] = None,
        parent_messages_getter: Optional[Callable] = None,
        cancellation_token_getter: Optional[Callable] = None,
        readonly_mode_getter: Optional[Callable[[], bool]] = None,
        sandbox_policy: Optional[Any] = None,
        subagent_emitter: Optional[Any] = None,
        subagent_relay: Optional[Any] = None,
        filesystem: Optional[Any] = None,
        shell: Optional[Any] = None,
        permission_engine_getter: Optional[Callable] = None,
        tool_origin_getter: Optional[Callable[[str], str]] = None,
        skill_manager_getter: Optional[Callable[[], Any]] = None,
        usage_sink: Optional[Callable[..., None]] = None,
        bg_owner: Any = None,
    ) -> List[RegistrableTool]:
        """Create an :class:`AgentToolWrapper` per agent definition.

        When ``bg_store`` is ``None`` the background-agent surface is
        disabled: each wrapper drops ``run_in_background`` from its
        parameter schema and the trailing
        :class:`CheckBackgroundAgentTool` is not appended.

        ``tool_origin_getter`` maps a name in ``all_tools`` to its registry
        origin (``ToolRegistry.origin``). Without it every parent tool reads
        as a host tool, so a sub-agent gets only ``complete_task`` plus
        whatever declares ``copies_to_subagents`` — not the built-ins and MCP
        tools it should have.

        ``skill_manager_getter`` returns the parent's live ``SkillManager``;
        each sub-agent is built with a ``child_view()`` of it. Without it a
        sub-agent has no skills, which is coherent but silently drops the
        parent's catalogue (#254).

        ``usage_sink(prompt_tokens, completion_tokens, *, cache_read_tokens,
        cache_creation_tokens, reasoning_tokens)`` receives each finished sub-agent's token usage. Without it a sub-agent's requests
        are counted nowhere: it has its own LLM client.

        ``event_sink`` receives a foreground sub-agent's lifecycle and tool
        events; ``confirm_tool`` and ``ask_user`` answer for it. Pass
        functions that read the parent's transport on every call, not its
        bound methods: replay replaces that transport after registration.
        """
        _readonly_getter = readonly_mode_getter or (lambda: False)
        wrappers = [
            AgentToolWrapper(
                definition=defn,
                all_tools=all_tools,
                llm_config_getter=llm_config_getter,
                working_directory=self.project_root,
                bg_store=bg_store,
                event_sink=event_sink,
                confirm_tool=confirm_tool,
                ask_user=ask_user,
                max_context_tokens=max_context_tokens,
                parent_messages_getter=parent_messages_getter,
                cancellation_token_getter=cancellation_token_getter,
                readonly_mode_getter=_readonly_getter,
                sandbox_policy=sandbox_policy,
                subagent_emitter=subagent_emitter,
                subagent_relay=subagent_relay,
                filesystem=filesystem,
                shell=shell,
                permission_engine_getter=permission_engine_getter,
                tool_origin_getter=tool_origin_getter,
                skill_manager_getter=skill_manager_getter,
                usage_sink=usage_sink,
                bg_owner=bg_owner,
            )
            for defn in self.definitions.values()
        ]
        if bg_store is None:
            return wrappers
        return wrappers + [CheckBackgroundAgentTool(bg_store=bg_store)]
