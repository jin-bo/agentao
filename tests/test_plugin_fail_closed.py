"""A plugin with hooks whose skill or agent does not load fails closed (#761).

``register_plugins`` resolves and checks every plugin's skills and agents
before it registers anything. A failure in a plugin with at least one
supported hook rule raises ``PluginLoadFailClosedError`` with the agent
unchanged: the CLI does not start, ACP fails the session (in
``test_acp_plugins.py``) and ``agentao run`` exits 1. The same failure in a
plugin without hooks is recorded in ``report.failures`` and the plugin is
skipped whole.
"""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import pytest

from agentao.agents.manager import AgentManager
from agentao.embedding.plugins.register import (
    PluginFailClosedError,
    PluginHookConfigError,
    PluginLoadFailClosedError,
    register_plugins,
)
from agentao.plugins.models import PluginSkillEntry
from agentao.skills.manager import SkillManager

pytestmark = pytest.mark.usefixtures("isolated_cwd", "isolated_home", "isolated_skill_dirs")

GUARD = {
    "contract": "claude-code@profile-1",
    "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "true"}]}]},
}
# Only a rule agentao skips: the plugin installs no hook.
SKIPPED_ONLY = {
    "contract": "claude-code@profile-1",
    "hooks": {"Notification": [{"hooks": [{"type": "command", "command": "true"}]}]},
}


def _user_plugins() -> Path:
    return Path.home() / ".agentao" / "plugins" / "local"


def _plugin(name: str, *, hooks: Optional[dict] = None, skill: Optional[str] = None,
            commands: Any = None, agents: Optional[Dict[str, str]] = None) -> Path:
    d = _user_plugins() / name
    d.mkdir(parents=True)
    manifest: Dict[str, Any] = {"name": name, "version": "0.1.0"}
    if commands is not None:
        manifest["commands"] = commands
    (d / "plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
    if hooks is not None:
        (d / "hooks").mkdir()
        (d / "hooks" / "hooks.json").write_text(json.dumps(hooks), encoding="utf-8")
    if skill:
        sd = d / "skills" / skill
        sd.mkdir(parents=True)
        (sd / "SKILL.md").write_text(f"---\nname: {skill}\ndescription: test\n---\nbody\n", encoding="utf-8")
    for fname, agent_name in (agents or {}).items():
        (d / "agents").mkdir(exist_ok=True)
        (d / "agents" / fname).write_text(
            f"---\nname: {agent_name}\ndescription: test\n---\nbody\n", encoding="utf-8")
    return d


# A command mapping entry with neither ``source`` nor ``content`` is a
# resolution error; a string or list ``commands`` path that is missing is
# only a warning.
BROKEN_COMMAND = {"commands": {"go": {"description": "no source, no content"}}}


class _Agent:
    """What ``register_plugins`` touches. The checks are the real managers'
    (on empty registries) unless ``checks=False``, a host's own manager."""

    def __init__(self, root: Path, *, checks: bool = True,
                 skill_errors: Optional[List[str]] = None,
                 agent_errors: Optional[List[str]] = None,
                 agent_raises: bool = False):
        from agentao.trust import decide

        self.project_trust = decide(root, mode="trusted")
        self._mcp_registry = SimpleNamespace(list_servers=lambda: {})
        self.mcp_manager = None
        self._built_mcp_manager = None
        self._extra_mcp_servers: Dict[str, Any] = {}
        self.registered: List[tuple] = []

        def reg_skills(entries):
            if skill_errors is not None:
                return list(skill_errors)
            self.registered.append(("skills", entries[0].plugin_name))
            return []

        def reg_agents(defs):
            if agent_raises:
                raise RuntimeError("boom")
            if agent_errors is not None:
                return list(agent_errors)
            self.registered.append(("agents", defs[0].plugin_name))
            return []

        skills = SimpleNamespace(available_skills={}, register_plugin_skills=reg_skills)
        agents = SimpleNamespace(definitions={}, register_plugin_agents=reg_agents)
        if checks:
            skills.plugin_skill_errors = lambda e, t=(): SkillManager.plugin_skill_errors(skills, e, t)
            agents.plugin_agent_errors = lambda d, t=(): AgentManager.plugin_agent_errors(agents, d, t)
        self.skill_manager = skills
        self.agent_manager = agents
        self.tool_runner = SimpleNamespace()
        self.working_directory = root
        self._plugin_hook_rules: List[Any] = []

    def _reinit_mcp(self):
        pass

    def _register_agent_tools(self):
        self.registered.append(("agent_tools", None))


# ── a plugin with hooks: fail closed before anything registers ─────────────


@pytest.mark.parametrize("name, kwargs, fragment", [
    ("guard", dict(commands=BROKEN_COMMAND["commands"]), "neither 'source' nor 'content'"),
    ("guard", dict(commands={"go": {"source": "./missing.md"}}), "neither 'source' nor 'content'"),
    ("guard", dict(skill="go", commands={"go": {"content": "x"}}), "Duplicate runtime name"),
    ("guard", dict(agents={"a.md": "dup", "b.md": "dup"}), "Duplicate agent runtime name"),
    ("mcp", dict(skill="s"), "reserved for skills served by MCP servers"),
], ids=["command-without-body", "command-source-missing", "skill-command-clash",
        "agent-clash", "mcp-prefix"])
def test_a_failure_in_a_plugin_with_hooks_raises_with_the_agent_unchanged(
        tmp_path, name, kwargs, fragment):
    _plugin("healthy", hooks=GUARD, skill="ok")
    d = _plugin(name, hooks=GUARD, **kwargs)
    agent = _Agent(tmp_path)

    with pytest.raises(PluginLoadFailClosedError) as exc:
        register_plugins(agent)

    assert isinstance(exc.value, PluginFailClosedError)
    assert not isinstance(exc.value, PluginHookConfigError)
    assert exc.value.failures[0][:2] == (name, str(d))
    assert fragment in exc.value.failures[0][2]
    assert str(exc.value).startswith("a plugin with hooks could not be loaded: plugin ")
    assert agent.registered == []  # not even the healthy plugin
    assert agent._plugin_hook_rules == []


def test_a_rule_agentao_skips_is_not_a_hook(tmp_path):
    """A plugin whose hooks file holds only skipped rules installs no hook, so
    its broken command is recorded, not fatal."""
    _plugin("compat", hooks=SKIPPED_ONLY, commands=BROKEN_COMMAND["commands"])

    report = register_plugins(_Agent(tmp_path))

    assert [name for name, _ in report.failures] == ["compat"]


@pytest.mark.parametrize("agent_kwargs, fragment", [
    (dict(checks=False, skill_errors=["name taken"]), "skill registration failed: name taken"),
    (dict(checks=False, agent_errors=["name taken"]), "agent registration failed: name taken"),
    (dict(checks=False, agent_raises=True), "agent registration error: boom"),
], ids=["skill-errors", "agent-errors", "agent-raises"])
def test_a_registration_failure_after_the_check_still_fails_closed(
        tmp_path, agent_kwargs, fragment):
    """A host's own manager has no check; its registration failure in a
    plugin with hooks still raises."""
    _plugin("guard", hooks=GUARD, skill="s", agents={"a.md": "a"})

    with pytest.raises(PluginLoadFailClosedError) as exc:
        register_plugins(_Agent(tmp_path, **agent_kwargs))
    assert exc.value.failures == [("guard", str(_user_plugins() / "guard"), fragment)]


# ── a plugin without hooks: recorded, skipped whole ────────────────────────


def test_a_plugin_without_hooks_is_skipped_whole(tmp_path):
    """Its skill is not registered although only its agents failed, and the
    other plugins load."""
    d = _plugin("plain", skill="s", agents={"a.md": "dup", "b.md": "dup"})
    _plugin("guard", hooks=GUARD, skill="g")
    agent = _Agent(tmp_path)

    report = register_plugins(agent)

    assert report.failures == [
        ("plain", "agent resolution error: [plain] Duplicate agent runtime name 'plain:dup'")]
    assert ("plain", str(d), False) in report.plugins
    assert agent.registered == [("skills", "guard")]
    assert [r.event for r in report.hook_rules] == ["PreToolUse"]


def test_a_plugin_without_hooks_reports_skill_and_agent_failures(tmp_path):
    _plugin("plain", commands=BROKEN_COMMAND["commands"], agents={"a.md": "x", "b.md": "x"})

    report = register_plugins(_Agent(tmp_path))

    reasons = [reason for _name, reason in report.failures]
    assert reasons[0].startswith("skill resolution error:")
    assert reasons[1].startswith("agent resolution error:")


def test_a_healthy_load_registers_skills_then_agents(tmp_path):
    _plugin("guard", hooks=GUARD, skill="s", agents={"a.md": "a"})
    agent = _Agent(tmp_path)

    report = register_plugins(agent)

    assert report.failures == []
    assert agent.registered == [("skills", "guard"), ("agents", "guard"), ("agent_tools", None)]


# ── the managers' checks ───────────────────────────────────────────────────


def _entry(name: str) -> PluginSkillEntry:
    return PluginSkillEntry(runtime_name=name, plugin_name=name.split(":")[0],
                            source_kind="plugin-skill", source_path=None, content="x")


def test_plugin_skill_errors_counts_taken_names_and_registers_nothing():
    skills = SimpleNamespace(available_skills={"p:a": {}})
    check = SkillManager.plugin_skill_errors

    assert len(check(skills, [_entry("p:a")])) == 1
    assert len(check(skills, [_entry("q:b")], {"q:b"})) == 1
    assert check(skills, [_entry("q:b")]) == []
    assert "reserved" in check(skills, [_entry("mcp:x")])[0].message
    assert skills.available_skills == {"p:a": {}}


# ── the entry points ───────────────────────────────────────────────────────


def test_the_cli_loader_raises(tmp_path):
    from agentao.cli import subcommands

    _plugin("guard", hooks=GUARD, commands=BROKEN_COMMAND["commands"])
    with pytest.raises(PluginLoadFailClosedError):
        subcommands._load_and_register_plugins(_Agent(tmp_path))


def test_agentao_run_exits_1(tmp_path, monkeypatch, capsys):
    from agentao.agent import Agentao
    from agentao.cli import run
    from tests.test_acp_plugins import LLM_ENV
    from tests.test_run_subcommand import _build_args, _no_stdin

    _no_stdin(monkeypatch)
    for name, value in LLM_ENV.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(Agentao, "chat", lambda self, *a, **kw: pytest.fail("a turn ran"))
    _plugin("guard", hooks=GUARD, commands=BROKEN_COMMAND["commands"])

    rc = run._execute_with_args(_build_args(prompt="hi", output_format="json"))

    assert rc == run.EXIT_RUNTIME_ERROR
    error = json.loads(capsys.readouterr().out)["error"]
    assert error["type"] == "runtime_error"
    assert error["message"].startswith("plugin load failed: a plugin with hooks could not be loaded")
