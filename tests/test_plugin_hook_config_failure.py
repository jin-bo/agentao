"""A plugin's hooks configuration that fails as a whole fails closed (#760).

Whole-file failures (a declared file missing, unreadable or invalid JSON, a
top level that is not an object, an unknown contract, a contract that
disagrees with the entries) raise ``PluginHookConfigError`` before anything is
registered. The CLI does not start, ACP fails the session and ``agentao run``
exits 1. A skipped *rule* (an event agentao lacks, an ``http`` handler) stays
a warning, so a hooks file written for Claude Code still loads.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import pytest

from agentao.embedding.plugins.register import PluginHookConfigError, register_plugins
from agentao.plugins.hooks import ClaudeHooksParser, resolve_all_hook_rules

pytestmark = pytest.mark.usefixtures("isolated_cwd", "isolated_home", "isolated_skill_dirs")

GOOD_HOOKS = {
    "contract": "claude-code@profile-1",
    "hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "true"}]}]},
}


def _user_plugins() -> Path:
    return Path.home() / ".agentao" / "plugins" / "local"


def _plugin(name: str, *, manifest_hooks: Any = None, files: Optional[Dict[str, str]] = None,
            skill: Optional[str] = None) -> Path:
    d = _user_plugins() / name
    d.mkdir(parents=True)
    manifest: Dict[str, Any] = {"name": name, "version": "0.1.0"}
    if manifest_hooks is not None:
        manifest["hooks"] = manifest_hooks
    (d / "plugin.json").write_text(json.dumps(manifest), encoding="utf-8")
    for rel, text in (files or {}).items():
        (d / rel).parent.mkdir(parents=True, exist_ok=True)
        (d / rel).write_text(text, encoding="utf-8")
    if skill:
        sd = d / "skills" / skill
        sd.mkdir(parents=True)
        (sd / "SKILL.md").write_text(f"---\nname: {skill}\ndescription: test\n---\nbody\n", encoding="utf-8")
    return d


class _Agent:
    """What ``register_plugins`` touches, recording each registration."""

    def __init__(self, root: Path):
        from agentao.trust import decide

        self.project_trust = decide(root, mode="trusted")
        self._mcp_registry = SimpleNamespace(list_servers=lambda: {})
        self.mcp_manager = None
        self._built_mcp_manager = None
        self._extra_mcp_servers: Dict[str, Any] = {}
        self.calls: List[str] = []
        self.skill_manager = SimpleNamespace(
            register_plugin_skills=lambda entries: self.calls.append("skills") or [])
        self.agent_manager = SimpleNamespace(
            register_plugin_agents=lambda defs: self.calls.append("agents") or [])
        self.tool_runner = SimpleNamespace()
        self.working_directory = root
        self._plugin_hook_rules: List[Any] = []

    def _reinit_mcp(self):
        self.calls.append("mcp")

    def _register_agent_tools(self):
        self.calls.append("agent_tools")


# ── the parser: whole-file failure vs a skipped rule ───────────────────────


@pytest.mark.parametrize("raw, fragment", [
    ([], "hooks must be a JSON object"),
    ({"contract": "no-such-contract", "hooks": {}}, "Unknown hook contract"),
    ({"contract": "agentao-v1", "hooks": GOOD_HOOKS["hooks"]}, "declares contract"),
    ({"hooks": {"PreToolUse": [
        {"matcher": "Bash", "hooks": [{"type": "command", "command": "true"}]},
        {"type": "command", "command": "true"},
    ]}}, "mixes the official nested shape"),
])
def test_whole_dict_failures_are_reported(raw, fragment):
    rules, warnings, fatal = ClaudeHooksParser().parse_dict_checked(raw, plugin_name="p")
    assert rules == [] and fatal is not None and fragment in fatal
    assert fatal in [w.message for w in warnings]  # still a warning, as before


def test_an_unreadable_file_is_a_whole_file_failure(tmp_path):
    path = tmp_path / "hooks.json"
    path.write_text("{not json", encoding="utf-8")
    rules, _warnings, fatal = ClaudeHooksParser().parse_file_checked(path, plugin_name="p")
    assert rules == [] and "Could not parse hooks file" in fatal


def test_a_non_utf8_file_is_a_whole_file_failure(tmp_path):
    path = tmp_path / "hooks.json"
    path.write_bytes(b"\xff\xfe\x00bad")
    rules, _warnings, fatal = ClaudeHooksParser().parse_file_checked(path, plugin_name="p")
    assert rules == [] and "Could not parse hooks file" in fatal


def test_skipped_rules_are_not_a_whole_file_failure():
    raw = {"contract": "claude-code@profile-1", "hooks": {
        **GOOD_HOOKS["hooks"],
        "Notification": [{"hooks": [{"type": "command", "command": "true"}]}],
        "Stop": [{"hooks": [{"type": "http", "url": "https://example.invalid"}]}],
    }}
    rules, warnings, fatal = ClaudeHooksParser().parse_dict_checked(raw, plugin_name="p")
    assert fatal is None
    assert [r.event for r in rules] == ["PreToolUse"]
    assert len(warnings) == 2


def test_parse_dict_and_resolve_all_keep_their_old_shape(tmp_path):
    rules, warnings = ClaudeHooksParser().parse_dict([], plugin_name="p")
    assert rules == [] and [w.message for w in warnings] == ["hooks must be a JSON object"]
    _plugin("broken", files={"hooks/hooks.json": "{not json"})
    from agentao.embedding.plugins.manager import PluginManager
    from agentao.trust import decide

    loaded = PluginManager(project_trust=decide(tmp_path, mode="trusted")).load_plugins()
    all_rules, all_warnings = resolve_all_hook_rules(loaded)
    assert all_rules == [] and any("Could not parse" in w.message for w in all_warnings)


# ── register_plugins: raise before anything registers ──────────────────────


@pytest.mark.parametrize("case", [
    dict(manifest_hooks="./hooks/missing.json"),
    dict(files={"hooks/hooks.json": "{not json"}),
    dict(files={"hooks/hooks.json": "[]"}),
    dict(files={"hooks/hooks.json": json.dumps({"contract": "no-such-contract", "hooks": {}})}),
    dict(manifest_hooks={"contract": "no-such-contract", "hooks": {}}),  # inline
], ids=["declared-missing", "invalid-json", "not-an-object", "unknown-contract", "inline"])
def test_a_whole_file_failure_raises_with_the_agent_unchanged(tmp_path, case):
    d = _plugin("guard", skill="guard-skill", **case)
    agent = _Agent(tmp_path)

    with pytest.raises(PluginHookConfigError) as exc:
        register_plugins(agent)

    assert exc.value.failures[0][:2] == ("guard", str(d))
    assert "plugin 'guard'" in str(exc.value)
    assert agent.calls == [] and agent._plugin_hook_rules == []


def test_one_broken_file_among_two_fails_the_load(tmp_path):
    good = json.dumps(GOOD_HOOKS)
    _plugin("two-files", manifest_hooks=["./hooks/good.json", "./hooks/bad.json"],
            files={"hooks/good.json": good, "hooks/bad.json": "{not json"})

    with pytest.raises(PluginHookConfigError) as exc:
        register_plugins(_Agent(tmp_path))
    assert len(exc.value.failures) == 1 and "bad.json" in exc.value.failures[0][2]


def test_a_broken_guard_plugin_fails_the_load_beside_a_healthy_one(tmp_path):
    _plugin("healthy", files={"hooks/hooks.json": json.dumps(GOOD_HOOKS)}, skill="healthy-skill")
    _plugin("guard-only", files={"hooks/hooks.json": "{not json"})
    agent = _Agent(tmp_path)

    with pytest.raises(PluginHookConfigError) as exc:
        register_plugins(agent)
    assert [name for name, _r, _f in exc.value.failures] == ["guard-only"]
    assert agent.calls == []  # not even the healthy plugin's skill


def test_skipped_rules_load_the_plugin_and_its_valid_rule(tmp_path):
    hooks = {"contract": "claude-code@profile-1", "hooks": {
        **GOOD_HOOKS["hooks"],
        "Notification": [{"hooks": [{"type": "command", "command": "true"}]}],
    }}
    _plugin("compat", files={"hooks/hooks.json": json.dumps(hooks)})
    agent = _Agent(tmp_path)

    report = register_plugins(agent)

    assert [r.event for r in report.hook_rules] == ["PreToolUse"]
    assert any("Notification" in str(w) for w in report.hook_warnings)


def test_a_plugin_without_hooks_is_unchanged(tmp_path):
    _plugin("plain", skill="plain-skill")
    agent = _Agent(tmp_path)

    report = register_plugins(agent)

    assert report.plugins == [("plain", str(_user_plugins() / "plain"), True)]
    assert agent.calls == ["skills"] and report.hook_rules == []


# ── the three entry points ─────────────────────────────────────────────────


def _broken_guard() -> None:
    _plugin("guard", files={"hooks/hooks.json": "{not json"}, skill="guard-skill")


def test_the_cli_loader_raises(tmp_path):
    from agentao.cli import subcommands

    _broken_guard()
    with pytest.raises(PluginHookConfigError):
        subcommands._load_and_register_plugins(_Agent(tmp_path))


def test_the_cli_reports_it_as_a_fatal_error_and_exits_1(monkeypatch, capsys):
    """``entrypoints.main`` prints the message and exits 1 for an error from
    ``AgentaoCLI()``, where ``_load_and_register_plugins`` runs."""
    import agentao.cli.app as app
    from agentao.cli.entrypoints import main

    def _cli(*a, **kw):
        raise PluginHookConfigError([("guard", "/p/guard", "Could not parse hooks file x")])
    monkeypatch.setattr(app, "AgentaoCLI", _cli)

    with pytest.raises(SystemExit) as exc:
        main()
    assert exc.value.code == 1
    assert "plugin 'guard'" in capsys.readouterr().out


@pytest.mark.skipif(sys.platform == "win32", reason="ACP helper plugins run python3")
def test_acp_fails_the_session(tmp_path, monkeypatch):
    from agentao.agent import Agentao
    from tests.test_acp_plugins import _new, _project, _server

    from agentao.tooling import mcp_tools
    monkeypatch.setattr(mcp_tools, "register_mcp_tools", lambda agent, manager: None)
    closed: List[Any] = []
    real_close = Agentao.close
    monkeypatch.setattr(Agentao, "close", lambda self: (closed.append(self), real_close(self))[1])
    root = _project(tmp_path, trusted=True)
    _broken_guard()
    server = _server()

    with pytest.raises(PluginHookConfigError):
        _new(server, root)
    assert not server.sessions._sessions and len(closed) == 1


def test_agentao_run_exits_1(tmp_path, monkeypatch, capsys):
    from agentao.agent import Agentao
    from agentao.cli import run
    from tests.test_acp_plugins import LLM_ENV
    from tests.test_run_subcommand import _build_args, _no_stdin

    _no_stdin(monkeypatch)
    for name, value in LLM_ENV.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(Agentao, "chat", lambda self, *a, **kw: pytest.fail("a turn ran"))
    _broken_guard()

    rc = run._execute_with_args(_build_args(prompt="hi", output_format="json"))

    assert rc == run.EXIT_RUNTIME_ERROR
    error = json.loads(capsys.readouterr().out)["error"]
    assert error["type"] == "runtime_error"
    assert error["message"].startswith("plugin load failed: plugin hooks configuration could not be loaded")
