"""Load plugins onto a built agent: skills, agents, MCP servers and hook rules.

:func:`register_plugins` is the one loader for every surface: the interactive
CLI and ``agentao run`` (through ``cli/subcommands.py::_load_and_register_plugins``),
the ACP default factory, and hosts that build their own agent
(``docs/design/acp-plugins.md``).

A plugin is one unit. A skill or agent failure makes the plugin inactive, so
none of its hooks load. A hooks source that fails as a whole (a declared file
missing, a file that is not JSON, an unknown contract) raises
:class:`PluginHookConfigError` before anything is registered (#760): going on
would run the plugin without hooks its author shipped, a guard among them. An MCP merge error (a server name already taken) drops
all of that plugin's servers and is recorded in
:attr:`PluginLoadReport.mcp_errors`; the plugin's other parts still load, as
they always have.

Project trust is the agent's own decision (``agent.project_trust``):
``PluginManager`` withholds a project's plugins when it is not trusted.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Tuple

logger = logging.getLogger(__name__)

__all__ = ["PluginHookConfigError", "PluginLoadReport", "register_plugins"]


class PluginHookConfigError(RuntimeError):
    """A plugin's hooks configuration failed to load as a whole (#760).

    Raised by :func:`register_plugins` before it registers anything, so the
    agent is unchanged. Every surface fails closed on it: the CLI does not
    start, ACP fails the session, ``agentao run`` exits ``1``. ``failures``
    holds ``(plugin_name, plugin_root, reason)`` for each failed source.
    """

    def __init__(self, failures: List[Tuple[str, str, str]]) -> None:
        self.failures = list(failures)
        lines = [f"plugin '{name}' ({root}): {reason}" for name, root, reason in self.failures]
        super().__init__(
            "plugin hooks configuration could not be loaded: " + "; ".join(lines)
        )


@dataclass
class PluginLoadReport:
    """What :func:`register_plugins` did.

    ``plugins`` holds ``(name, root, loaded)`` for every discovered plugin.
    ``failures`` holds ``(plugin_name, reason)`` for each skill or agent
    resolution or registration failure: a plugin with one is not active, so
    none of its hooks load. ``discovery_warnings`` and ``discovery_errors``
    come from the plugin manager. ``hook_rules`` are the rules the runtime
    dispatches, and ``hook_warnings`` the parse warnings for skipped entries.
    ``mcp_errors`` holds a ``PluginLoadError`` for each plugin whose MCP
    servers were not added: a name already taken, or a host-injected
    ``mcp_manager=``.
    """

    plugins: List[Tuple[str, str, bool]] = field(default_factory=list)
    failures: List[Tuple[str, str]] = field(default_factory=list)
    discovery_warnings: List[Any] = field(default_factory=list)
    discovery_errors: List[Any] = field(default_factory=list)
    hook_rules: List[Any] = field(default_factory=list)
    hook_warnings: List[Any] = field(default_factory=list)
    mcp_errors: List[Any] = field(default_factory=list)


def _mcp_collision_base(agent: Any) -> Dict[str, Any]:
    """The servers the agent connects to: its registry's (else the MCP config
    files), then the host's session servers (``_extra_mcp_servers``), as
    ``tooling/mcp_tools.py::init_mcp`` merges them. A plugin server may not
    take any of these names."""
    registry = getattr(agent, "_mcp_registry", None)
    if registry is not None:
        base = dict(registry.list_servers())
    else:
        from ...mcp.config import load_mcp_config
        from ...paths import user_root

        trust = agent.project_trust
        base = load_mcp_config(
            project_root=trust.project_root,
            user_root=user_root(),
            project_trust=trust,
        )
    base.update(getattr(agent, "_extra_mcp_servers", None) or {})
    return base


def _register_mcp(agent: Any, active_plugins: List[Any], report: PluginLoadReport) -> None:
    from ...plugins.models import PluginLoadError
    from .mcp import merge_plugin_mcp_servers, resolve_plugin_mcp_servers

    # An injected manager is the host's: ``_reinit_mcp`` would put a manager
    # it built in its place, so plugin servers cannot join it.
    injected = (
        getattr(agent, "mcp_manager", None) is not None
        and getattr(agent, "_built_mcp_manager", None) is None
    )
    if injected:
        for plugin in active_plugins:
            servers, _warnings = resolve_plugin_mcp_servers(plugin)
            if servers:
                err = PluginLoadError(
                    plugin_name=plugin.name,
                    message=(
                        f"MCP servers {sorted(servers)} from plugin '{plugin.name}' "
                        "not added: the host injected its own mcp_manager"
                    ),
                )
                logger.warning("Plugin MCP merge error: %s", err)
                report.mcp_errors.append(err)
        return

    base = _mcp_collision_base(agent)
    merge_result = merge_plugin_mcp_servers(base, active_plugins)
    for err in merge_result.errors:
        logger.warning("Plugin MCP merge error: %s", err)
        report.mcp_errors.append(err)

    plugin_servers = {k: v for k, v in merge_result.servers.items() if k not in base}
    if plugin_servers:
        agent._extra_mcp_servers.update(plugin_servers)
        agent._reinit_mcp()


def register_plugins(agent: Any, *, inline_dirs: Iterable[Path] = ()) -> PluginLoadReport:
    """Load plugins and register their skills, agents, MCP servers and hook
    rules on *agent*. Returns what it did.

    ``inline_dirs`` are plugin directories the user named (``--plugin-dir``):
    the user's own choice, so project trust does not gate them. Call it once,
    after the agent is built and its session id is bound, and before the
    first turn and any restore of saved skills.
    """
    from .diagnostics import build_diagnostics
    from .manager import PluginManager
    from .resolvers.agents import resolve_plugin_agents
    from .resolvers.skills import resolve_plugin_entries

    dirs = [Path(d) for d in inline_dirs]
    mgr = PluginManager(inline_dirs=dirs or None, project_trust=agent.project_trust)
    loaded = mgr.load_plugins()
    report = PluginLoadReport(
        discovery_warnings=list(mgr.get_warnings()),
        discovery_errors=list(mgr.get_errors()),
    )
    if not loaded:
        return report

    # Hooks first, once per plugin, before anything registers: a hooks source
    # that fails as a whole ends the load with the agent unchanged (#760).
    from ...plugins.hooks import resolve_plugin_hook_rules

    parsed_hooks: Dict[str, Tuple[List[Any], List[Any]]] = {}
    hook_failures: List[Tuple[str, str, str]] = []
    for plugin in loaded:
        rules, warns, failures = resolve_plugin_hook_rules(plugin)
        parsed_hooks[plugin.name] = (rules, warns)
        hook_failures.extend((plugin.name, str(plugin.root_path), f) for f in failures)
    if hook_failures:
        raise PluginHookConfigError(hook_failures)

    failed_plugins: set = set()
    for plugin in loaded:
        entries, warnings, errors = resolve_plugin_entries(plugin)
        if not errors and entries:
            try:
                reg_errors = agent.skill_manager.register_plugin_skills(entries)
                for err in reg_errors:
                    logger.warning("Plugin skill registration failed: %s", err)
                    report.failures.append((plugin.name, f"skill registration failed: {err}"))
                if reg_errors:
                    failed_plugins.add(plugin.name)
            except Exception as exc:
                logger.warning("Plugin skill registration error for '%s': %s", plugin.name, exc)
                report.failures.append((plugin.name, f"skill registration error: {exc}"))
                failed_plugins.add(plugin.name)
        if errors:
            failed_plugins.add(plugin.name)
        for err in errors:
            logger.warning("Plugin skill resolution error: %s", err)
            report.failures.append((plugin.name, f"skill resolution error: {err}"))

    _agents_added = False
    for plugin in loaded:
        if plugin.name in failed_plugins:
            continue
        defs, warnings, errors = resolve_plugin_agents(plugin)
        if not errors and defs:
            try:
                reg_errors = agent.agent_manager.register_plugin_agents(defs)
                for err in reg_errors:
                    logger.warning("Plugin agent registration failed: %s", err)
                    report.failures.append((plugin.name, f"agent registration failed: {err}"))
                if reg_errors:
                    failed_plugins.add(plugin.name)
                else:
                    _agents_added = True
            except Exception as exc:
                logger.warning("Plugin agent registration error for '%s': %s", plugin.name, exc)
                report.failures.append((plugin.name, f"agent registration error: {exc}"))
                failed_plugins.add(plugin.name)
        if errors:
            failed_plugins.add(plugin.name)
        for err in errors:
            logger.warning("Plugin agent resolution error: %s", err)
            report.failures.append((plugin.name, f"agent resolution error: {err}"))

    if _agents_added:
        agent._register_agent_tools()

    active_plugins = [p for p in loaded if p.name not in failed_plugins]

    _register_mcp(agent, active_plugins, report)

    hook_rules: List[Any] = []
    hook_warnings: List[Any] = []
    for plugin in active_plugins:
        rules, warns = parsed_hooks[plugin.name]
        hook_rules.extend(rules)
        hook_warnings.extend(warns)
    for w in hook_warnings:
        logger.warning("Plugin hook warning: %s", w.message)
    agent._plugin_hook_rules = hook_rules
    agent._loaded_plugins = list(active_plugins)
    agent.tool_runner._plugin_hook_rules = hook_rules
    agent.tool_runner._working_directory = agent.working_directory

    report.plugins = [
        (p.name, str(p.root_path), p.name not in failed_plugins) for p in loaded
    ]
    report.hook_rules = list(hook_rules)
    report.hook_warnings = list(hook_warnings)

    diag = build_diagnostics(loaded, mgr.get_warnings(), mgr.get_errors())
    if diag.plugin_count:
        logger.info("Plugins: %s", diag.summary())
    return report
