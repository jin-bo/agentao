"""CLI subcommand handlers for `agentao skill ...` and `agentao plugin ...`."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from ._globals import console, logger, _plugin_inline_dirs

if TYPE_CHECKING:
    from .session_diagnostics import PluginLoadReport


# ------------------------------------------------------------------
# Skill subcommand handlers
# ------------------------------------------------------------------

def _skill_list(args) -> None:
    """List skills.

    By default lists all discoverable skills (managed + unmanaged).
    With ``--installed`` shows only managed registry entries.
    """
    from rich.table import Table as RichTable

    from ..skills.registry import SkillRegistry, registry_path_for_scope

    installed_only = getattr(args, "installed", False)

    # Always collect managed records from both registries.
    managed_records = []
    managed_names: set[str] = set()
    for scope in ("global", "project"):
        reg_path = registry_path_for_scope(scope)
        if reg_path.exists():
            reg = SkillRegistry(reg_path)
            for rec in reg.list_all():
                managed_records.append(rec)
                managed_names.add(rec.name)

    if installed_only:
        if getattr(args, "json_output", False):
            import dataclasses as _dc
            print(json.dumps([_dc.asdict(r) for r in managed_records], indent=2))
            return

        if not managed_records:
            console.print("[dim]No managed skills installed.[/dim]")
            return

        table = RichTable(title="Managed Skills")
        table.add_column("Name", style="cyan")
        table.add_column("Version")
        table.add_column("Source")
        table.add_column("Scope", style="green")
        table.add_column("Status")

        for rec in managed_records:
            repo_skill = Path.cwd() / "skills" / rec.name
            status = "shadowed" if repo_skill.exists() else "ok"
            table.add_row(
                rec.name,
                rec.version or "-",
                f"{rec.source_type}:{rec.source_ref}",
                rec.install_scope,
                status,
            )
        console.print(table)
        return

    # Default: show all discoverable skills (managed + unmanaged).
    from ..skills.manager import SkillManager
    from ..trust import decide, resolve_project_root
    # The project's skills are listed only for a trusted project, as they load.
    trust = decide(resolve_project_root(Path.cwd()))
    sm = SkillManager(working_directory=trust.project_root, project_trust=trust)
    all_skills = sm.available_skills

    if getattr(args, "json_output", False):
        entries = []
        for name, info in sorted(all_skills.items()):
            entries.append({
                "name": name,
                "description": info.get("description", ""),
                "managed": name in managed_names,
            })
        print(json.dumps(entries, indent=2))
        return

    if not all_skills:
        console.print("[dim]No skills found.[/dim]")
        return

    table = RichTable(title="Skills")
    table.add_column("Name", style="cyan")
    table.add_column("Description")
    table.add_column("Managed", style="green")

    for name, info in sorted(all_skills.items()):
        managed_tag = "yes" if name in managed_names else "-"
        table.add_row(name, info.get("description", "")[:60], managed_tag)
    console.print(table)


def _skill_remove(args, scope: str) -> None:
    """Remove a managed skill installation."""
    import shutil

    from ..skills.registry import (
        SkillRegistry,
        SkillRegistryWriteError,
        registry_path_for_scope,
    )

    reg_path = registry_path_for_scope(scope)
    registry = SkillRegistry(reg_path)
    record = registry.get(args.name)

    if record is None:
        other_scope = "global" if scope == "project" else "project"
        other_path = registry_path_for_scope(other_scope)
        if other_path.exists():
            other_reg = SkillRegistry(other_path)
            if other_reg.get(args.name):
                console.print(
                    f"[yellow]Skill '{args.name}' not found in {scope} scope, "
                    f"but exists in {other_scope} scope. "
                    f"Use --scope {other_scope} to remove it.[/yellow]"
                )
                sys.exit(1)
        console.print(f"[red]Skill '{args.name}' not found in any registry.[/red]")
        sys.exit(1)

    # Registry first: if the save is refused nothing has changed, while a
    # directory deleted ahead of a failed save would leave a record
    # pointing at nothing.
    registry.remove(args.name)
    try:
        registry.save()
    except SkillRegistryWriteError as exc:
        console.print(f"[red]Error: {exc}. Nothing was removed.[/red]")
        sys.exit(1)

    install_dir = Path(record.install_dir)
    # Only delete inside this scope's skills directory: the project
    # registry can arrive with a cloned repository, and any absolute
    # install_dir in it would otherwise be handed to rmtree.
    skills_root = reg_path.parent / "skills"
    try:
        inside = install_dir.resolve().is_relative_to(skills_root.resolve()) and (
            install_dir.resolve() != skills_root.resolve()
        )
    except OSError:
        inside = False
    if install_dir.exists() and not inside:
        console.print(
            f"[yellow]Removed '{args.name}' from the {scope} registry, but did "
            f"not delete {install_dir}: it is outside {skills_root}.[/yellow]"
        )
        return
    if install_dir.exists():
        try:
            shutil.rmtree(install_dir)
        except OSError as exc:
            console.print(
                f"[red]Removed '{args.name}' from the {scope} registry, but "
                f"could not delete {install_dir}: {exc}. Delete it by hand.[/red]"
            )
            sys.exit(1)
    console.print(f"[green]Removed skill '{args.name}' from {scope} scope.[/green]")


def _skill_install(args, scope: str) -> None:
    """Install a skill from a remote source."""
    from ..skills.installer import SkillInstallError, SkillInstaller
    from ..skills.registry import SkillRegistry, registry_path_for_scope
    from ..skills.sources import GitHubSkillSource

    registry = SkillRegistry(registry_path_for_scope(scope))
    source = GitHubSkillSource()
    installer = SkillInstaller(registry=registry, source=source, scope=scope)

    try:
        record = installer.install(args.ref, force=args.force)
        console.print(
            f"[green]Installed skill '{record.name}' "
            f"({record.source_ref}) into {scope} scope.[/green]"
        )
    except SkillInstallError as exc:
        console.print(f"[red]Error: {exc}[/red]")
        sys.exit(1)


def _skill_update(args, scope: str, *, explicit_scope: str | None = None) -> None:
    """Update one or all managed skills."""
    from ..skills.installer import SkillInstallError, SkillInstaller
    from ..skills.registry import SkillRegistry, registry_path_for_scope
    from ..skills.sources import GitHubSkillSource

    if args.update_all:
        scopes_to_update = [explicit_scope] if explicit_scope else ["global", "project"]
        updated, up_to_date, failed = [], [], []
        for update_scope in scopes_to_update:
            reg_path = registry_path_for_scope(update_scope)
            if not reg_path.exists():
                continue
            registry = SkillRegistry(reg_path)
            source = GitHubSkillSource()
            installer = SkillInstaller(registry=registry, source=source, scope=update_scope)
            for rec in registry.list_all():
                if rec.source_type == "manual":
                    continue
                try:
                    result = installer.update(rec.name)
                    if result:
                        updated.append(rec.name)
                    else:
                        up_to_date.append(rec.name)
                except SkillInstallError as exc:
                    failed.append((rec.name, str(exc)))
        if not updated and not up_to_date and not failed:
            console.print("[dim]No managed skills to update.[/dim]")
            return
        if updated:
            console.print(f"[green]Updated: {', '.join(updated)}[/green]")
        if up_to_date:
            console.print(f"[dim]Up-to-date: {', '.join(up_to_date)}[/dim]")
        if failed:
            for name, err in failed:
                console.print(f"[red]Failed {name}: {err}[/red]")
        return

    if not args.name:
        console.print("[red]Specify a skill name or use --all.[/red]")
        sys.exit(2)

    registry = SkillRegistry(registry_path_for_scope(scope))
    record = registry.get(args.name)

    if not record:
        other_scope = "global" if scope == "project" else "project"
        other_path = registry_path_for_scope(other_scope)
        if other_path.exists():
            other_reg = SkillRegistry(other_path)
            if other_reg.get(args.name):
                scope = other_scope
                registry = other_reg
                record = other_reg.get(args.name)
    if not record:
        console.print(f"[red]Skill '{args.name}' not found in any registry.[/red]")
        sys.exit(1)

    source = GitHubSkillSource()
    installer = SkillInstaller(registry=registry, source=source, scope=scope)

    try:
        result = installer.update(args.name)
        if result:
            console.print(
                f"[green]Updated '{args.name}' to revision "
                f"{result.revision[:12]}.[/green]"
            )
        else:
            console.print(f"Skill '{args.name}' is already up-to-date.")
    except SkillInstallError as exc:
        console.print(f"[red]Error updating '{args.name}': {exc}[/red]")
        sys.exit(1)


# ------------------------------------------------------------------
# Plugin subcommand handlers
# ------------------------------------------------------------------

def handle_plugin_subcommand(args) -> None:
    """Dispatch plugin subcommands (``agentao plugin list``)."""
    action = getattr(args, "plugin_action", None)

    if action == "list":
        _plugin_list_cli(args)
    else:
        sys.stderr.write("Usage: agentao plugin {list}\n")
        sys.exit(2)


def _plugin_list_cli(args) -> None:
    """``agentao plugin list`` — show loaded plugins with diagnostics."""
    from ..embedding.plugins.diagnostics import collect_full_plugin_diagnostics

    _top = getattr(args, "plugin_dirs", []) or []
    _sub = getattr(args, "sub_plugin_dirs", None) or []
    inline_dirs = [Path(d) for d in _top + _sub]
    loaded, failed_plugins, diag = collect_full_plugin_diagnostics(
        inline_dirs=inline_dirs,
    )

    if getattr(args, "json_output", False):
        import json as _json
        data = {
            "plugins": [
                {
                    "name": p.name,
                    "version": p.version,
                    "source": p.source,
                    "marketplace": p.marketplace,
                    "qualified_name": p.qualified_name,
                    "root_path": str(p.root_path),
                    "status": "ok" if p.name not in failed_plugins else "failed",
                }
                for p in loaded
            ],
            "warnings": [str(w) for w in diag.warnings],
            "errors": [str(e) for e in diag.errors],
        }
        print(_json.dumps(data, indent=2))
        return

    console.print(diag.format_report())


def _load_and_register_plugins(agent) -> PluginLoadReport:
    """Load plugins and register their skills, agents, and MCP servers on *agent*.

    Returns what it did, for ``/plugins hooks`` (#668): the failures below are
    otherwise only logged, and running discovery again later can disagree
    with what this session loaded.
    """
    from .session_diagnostics import PluginLoadReport
    from ..embedding.plugins.diagnostics import build_diagnostics
    from ..embedding.plugins.manager import PluginManager
    from ..embedding.plugins.mcp import merge_plugin_mcp_servers
    from ..embedding.plugins.resolvers.agents import resolve_plugin_agents
    from ..embedding.plugins.resolvers.skills import resolve_plugin_entries

    mgr = PluginManager(inline_dirs=_plugin_inline_dirs or None, project_trust=agent.project_trust)
    loaded = mgr.load_plugins()
    report = PluginLoadReport(
        discovery_warnings=list(mgr.get_warnings()),
        discovery_errors=list(mgr.get_errors()),
    )
    if not loaded:
        return report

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

    from ..mcp.config import load_mcp_config
    from ..paths import user_root
    trust = agent.project_trust
    base_mcp = load_mcp_config(
        project_root=trust.project_root,
        user_root=user_root(),
        project_trust=trust,
    )
    merge_result = merge_plugin_mcp_servers(base_mcp, active_plugins)
    for err in merge_result.errors:
        logger.warning("Plugin MCP merge error: %s", err)

    plugin_servers = {k: v for k, v in merge_result.servers.items() if k not in base_mcp}
    if plugin_servers:
        agent._extra_mcp_servers.update(plugin_servers)
        agent._reinit_mcp()

    from ..plugins.hooks import (
        ClaudeHookPayloadAdapter,
        PluginHookDispatcher,
        resolve_all_hook_rules,
    )
    hook_rules, hook_warnings = resolve_all_hook_rules(active_plugins)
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


def handle_plugins_command(cli, args: str) -> None:
    """``/plugins [list]`` discovers plugins on disk; ``/plugins hooks`` shows
    the hooks this session loaded at startup (#668)."""
    from rich.markup import escape

    from ._globals import split_subcommand, unknown_subcommand
    from .session_diagnostics import hooks_report_lines

    sub, _rest = split_subcommand(args, default="list", lower=True)
    if sub == "list":
        _handle_plugins_interactive(getattr(getattr(cli, "agent", None), "project_trust", None))
    elif sub == "hooks":
        report = getattr(cli, "_plugin_load_report", None)
        console.print("\n" + escape("\n".join(hooks_report_lines(report))) + "\n")
    else:
        console.print(unknown_subcommand(escape(sub)))
        console.print("[dim]Usage: /plugins [list|hooks][/dim]\n")


def _handle_plugins_interactive(project_trust=None) -> None:
    """Handle the interactive ``/plugins`` command.

    ``project_trust`` is the session's decision, so the list shows what the
    session loaded; ``None`` (no session) reads the record.
    """
    from ..embedding.plugins.diagnostics import build_diagnostics
    from ..embedding.plugins.manager import PluginManager

    mgr = PluginManager(inline_dirs=_plugin_inline_dirs or None, project_trust=project_trust)
    loaded = mgr.load_plugins()
    diag = build_diagnostics(loaded, mgr.get_warnings(), mgr.get_errors())
    console.print(diag.format_report())


def handle_skill_subcommand(args) -> None:
    """Dispatch skill subcommands."""
    from ..skills.registry import resolve_default_scope

    explicit_scope = getattr(args, "scope", None)
    scope = explicit_scope or resolve_default_scope()
    action = args.skill_action

    if action == "list":
        _skill_list(args)
    elif action == "remove":
        _skill_remove(args, scope)
    elif action == "install":
        _skill_install(args, scope)
    elif action == "update":
        _skill_update(args, scope, explicit_scope=explicit_scope)
    else:
        sys.stderr.write("Usage: agentao skill {install|remove|list|update}\n")
        sys.exit(2)
