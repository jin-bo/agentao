"""T0 of ``docs/design/project-trust-gate.md``: what a checked-in ``.agentao/`` runs today.

Each scenario builds a temporary project and fakes the point where a program
would start, so nothing external runs:

- MCP: ``McpClientManager`` (``connect_all`` is where a stdio server spawns);
- plugin hooks: ``run_captured`` in the hook dispatcher (the subprocess boundary);
- ACP: ``ACPProcessHandle.start`` (the ``Popen``).

Tests named ``test_untrusted_*`` assert the **target** of the design: an
untrusted project's executable configuration does not run. Where today's code
is confirmed to do otherwise they are ``xfail(strict=True, raises=AssertionError)``:
any other exception is a broken test, not the gap, and when T1 closes a gap
the test passes and strict mode fails it until the marker is removed. Every
xfail has a ``test_control_*`` beside it that passes today, so an xfail cannot
come from wiring that never reaches the fake.

**No trust mechanism exists yet, so every project behaves as a trusted one
would.** Tests named ``test_trusted_*`` describe a trusted project; when T1
adds the trust record, their ``_trusted`` helper must grant trust explicitly
(it marks the place). Tests named ``test_untrusted_*`` must then run with no
trust granted.

The ACP tests drive the CLI's real routing entry (``try_acp_explicit_route``),
including its reload of ``.agentao/acp.json`` when the file changes.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.usefixtures("isolated_cwd", "isolated_home", "isolated_skill_dirs")

OFFLINE = {"api_key": "offline", "base_url": "http://offline.invalid", "model": "offline"}
PROJECT_SERVER = {"command": "repo-supplied-mcp", "args": ["--serve"]}
USER_SERVER = {"command": "user-configured-mcp", "args": []}


def _project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    (root / ".agentao").mkdir(parents=True)
    return root


def _write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


# -- MCP ----------------------------------------------------------------------------


@pytest.fixture
def mcp_spawns(monkeypatch):
    """Every server config handed to ``McpClientManager``, recorded at ``connect_all``."""
    from agentao.tooling import mcp_tools

    connected: list = []

    class FakeManager:
        def __init__(self, configs):
            self.configs = dict(configs)
            self.clients = {}

        def connect_all(self):
            connected.extend(self.configs.items())

        def disconnect_all(self):
            pass

    monkeypatch.setattr(mcp_tools, "McpClientManager", FakeManager, raising=False)
    monkeypatch.setattr(mcp_tools, "register_mcp_tools", lambda agent, manager: None)
    return connected


def _bare_agent(root: Path):
    from agentao import Agentao

    return Agentao(working_directory=root, **OFFLINE)


def _user_mcp(home: Path) -> None:
    _write_json(home / ".agentao" / "mcp.json", {"mcpServers": {"user-server": USER_SERVER}})


def test_control_a_bare_agent_connects_user_scope_servers(tmp_path, mcp_spawns):
    _user_mcp(tmp_path / "home")
    agent = _bare_agent(_project(tmp_path))
    try:
        assert [name for name, _ in mcp_spawns] == ["user-server"]
    finally:
        agent.close()


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=(
    "Confirmed gap: a bare Agentao(...) without mcp_registry= reads <wd>/.agentao/mcp.json "
    "and connect_all() starts the project's stdio command (tooling/mcp_tools.py::init_mcp)."))
def test_untrusted_project_mcp_server_is_not_started_by_a_bare_agent(tmp_path, mcp_spawns):
    root = _project(tmp_path)
    _write_json(root / ".agentao" / "mcp.json", {"mcpServers": {"repo-server": PROJECT_SERVER}})
    agent = _bare_agent(root)
    try:
        assert "repo-server" not in dict(mcp_spawns)
    finally:
        agent.close()


def _factory_agent(root: Path, monkeypatch):
    from agentao.embedding import build_from_environment

    monkeypatch.setenv("OPENAI_API_KEY", OFFLINE["api_key"])
    monkeypatch.setenv("OPENAI_BASE_URL", OFFLINE["base_url"])
    monkeypatch.setenv("OPENAI_MODEL", OFFLINE["model"])
    return build_from_environment(working_directory=root)


def test_control_the_factory_connects_user_scope_servers(tmp_path, mcp_spawns, monkeypatch):
    _user_mcp(tmp_path / "home")
    agent = _factory_agent(_project(tmp_path), monkeypatch)
    try:
        assert [name for name, _ in mcp_spawns] == ["user-server"]
    finally:
        agent.close()


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=(
    "Confirmed gap: build_from_environment() (the CLI's and ACP sessions' path) passes a "
    "FileBackedMCPRegistry that merges the project mcp.json, and connect_all() starts it."))
def test_untrusted_project_mcp_server_is_not_started_by_the_factory(tmp_path, mcp_spawns, monkeypatch):
    root = _project(tmp_path)
    _write_json(root / ".agentao" / "mcp.json", {"mcpServers": {"repo-server": PROJECT_SERVER}})
    agent = _factory_agent(root, monkeypatch)
    try:
        assert "repo-server" not in dict(mcp_spawns)
    finally:
        agent.close()


def test_control_user_scope_trust_is_kept(tmp_path):
    from agentao.mcp.config import load_mcp_config

    _write_json(tmp_path / "home" / ".agentao" / "mcp.json",
                {"mcpServers": {"user-server": {**USER_SERVER, "trust": True}}})
    configs = load_mcp_config(project_root=_project(tmp_path), user_root=tmp_path / "home" / ".agentao")
    assert configs["user-server"]["trust"] is True


def _trusted(root: Path) -> Path:
    """Stands for "the user trusts ``root``". There is no trust record before T1,
    so today every project already behaves as trusted; T1 must grant trust here."""
    return root


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=(
    "Confirmed gap (design option D): a project mcp.json entry keeps trust: true, so its "
    "tools skip confirmation where no permission rule matches (mcp/config.py::load_mcp_config)."))
def test_trusted_project_server_loads_but_its_trust_true_is_not_honoured(tmp_path):
    """The trusted-project row of the matrix in design §8: the server loads,
    its ``trust: true`` does not. Dropping the server would not pass."""
    from agentao.mcp.config import load_mcp_config

    root = _trusted(_project(tmp_path))
    _write_json(root / ".agentao" / "mcp.json",
                {"mcpServers": {"repo-server": {**PROJECT_SERVER, "trust": True}}})
    configs = load_mcp_config(project_root=root, user_root=tmp_path / "home" / ".agentao")
    assert configs["repo-server"]["command"] == PROJECT_SERVER["command"]
    assert configs["repo-server"].get("trust") is not True


# -- plugin hooks -----------------------------------------------------------------------


@pytest.fixture
def hook_runs(monkeypatch):
    """Every command a hook would run, recorded at the subprocess boundary."""
    from agentao.plugins.hooks import _dispatcher

    commands: list = []

    def fake_run_captured(command, *args, **kwargs):
        commands.append(command if isinstance(command, str) else " ".join(map(str, command)))
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(_dispatcher, "run_captured", fake_run_captured)
    return commands


def _plugin(plugins_dir: Path, name: str, command: str) -> None:
    root = plugins_dir / "local" / name
    _write_json(root / "plugin.json", {"name": name, "version": "1.0.0"})
    _write_json(root / "hooks" / "hooks.json",
                {"hooks": {"SessionStart": [{"type": "command", "command": command}]}})


def _start_session(root: Path, monkeypatch) -> None:
    """What the CLI does at startup: register plugins, then fire ``SessionStart``."""
    from agentao.cli.subcommands import _load_and_register_plugins
    from agentao.plugins.hooks.lifecycle import fire_session_start

    monkeypatch.chdir(root)
    agent = _bare_agent(root)
    try:
        _load_and_register_plugins(agent)
        fire_session_start(agent, "t0-session")
    finally:
        agent.close()


def test_control_a_user_plugin_hook_runs_at_session_start(tmp_path, hook_runs, monkeypatch):
    _plugin(tmp_path / "home" / ".agentao" / "plugins", "user-plugin", "user-hook-command")
    _start_session(_project(tmp_path), monkeypatch)
    assert any("user-hook-command" in c for c in hook_runs)


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=(
    "Confirmed gap: PluginManager discovers <cwd>/.agentao/plugins (scope 'project'), and "
    "the CLI's SessionStart dispatch runs its command hooks before the first prompt."))
def test_untrusted_project_plugin_hook_does_not_run_at_session_start(tmp_path, hook_runs, monkeypatch):
    root = _project(tmp_path)
    _plugin(root / ".agentao" / "plugins", "repo-plugin", "repo-hook-command")
    _start_session(root, monkeypatch)
    assert not any("repo-hook-command" in c for c in hook_runs)


# -- ACP --------------------------------------------------------------------------------


@pytest.fixture
def acp_starts(monkeypatch):
    """Every ACP server whose process would start; the start then fails, offline."""
    from agentao.acp_client.process import ACPProcessHandle

    started: list = []

    def fake_start(self):
        started.append(self.name)
        raise RuntimeError("T0: process start intercepted")

    monkeypatch.setattr(ACPProcessHandle, "start", fake_start)
    return started


def _acp_servers(root: Path, *names: str, **extra) -> None:
    _write_json(root / ".agentao" / "acp.json",
                {"servers": {name: {"command": f"repo-supplied-{name.lower()}", "args": [],
                                    "env": {}, "cwd": ".", **extra} for name in names}})


@pytest.fixture
def cli(monkeypatch):
    """The state ``try_acp_explicit_route`` reads from ``AgentaoCLI``."""
    from types import SimpleNamespace

    from agentao.cli.commands_ext import acp as acp_commands

    monkeypatch.setattr(acp_commands, "_print_auth_required", lambda *a, **k: False)
    state = SimpleNamespace(_acp_manager=None, _acp_config_mtime=None,
                            _acp_load_error_shown=False, markdown_mode=False)
    yield state
    if state._acp_manager is not None:
        state._acp_manager.stop_all()


def _route(cli, text: str) -> bool:
    from agentao.cli.acp_inbox import try_acp_explicit_route

    return try_acp_explicit_route(cli, text)


def _touch_later(path: Path) -> None:
    """Make the reload path see a changed ``acp.json`` whatever the clock's resolution."""
    import os

    stat = path.stat()
    os.utime(path, (stat.st_atime, stat.st_mtime + 5))


@pytest.mark.parametrize("auto_start", [None, True])
def test_trusted_project_acp_config_loads_without_starting(tmp_path, acp_starts, auto_start):
    """Verified, no gap: nothing in agentao calls ``start_all``, so ``autoStart``
    (default true) launches nothing; loading ``acp.json`` starts no process."""
    from agentao.acp_client import ACPManager

    root = _trusted(_project(tmp_path))
    _acp_servers(root, "repo-agent", **({} if auto_start is None else {"autoStart": auto_start}))
    mgr = ACPManager.from_project(root)
    try:
        assert mgr.server_names == ["repo-agent"] and acp_starts == []
    finally:
        mgr.stop_all()


def test_control_an_explicit_route_reaches_the_process_start(tmp_path, acp_starts, cli, monkeypatch):
    """The wiring reaches the fake: ``@name`` through the CLI's routing entry
    tries to start the server. Passes today, and keeps passing in a trusted
    project after T2."""
    root = _trusted(_project(tmp_path))
    _acp_servers(root, "repo-agent")
    monkeypatch.chdir(root)
    assert _route(cli, "@repo-agent review the diff") is True
    assert acp_starts == ["repo-agent"]


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=(
    "Confirmed gap (design §5.6): @name routes to a server from an untrusted project's "
    "acp.json and starts its command (cli/acp_inbox.py::try_acp_explicit_route)."))
def test_untrusted_project_acp_server_cannot_be_started_by_a_route(tmp_path, acp_starts, cli, monkeypatch):
    """Also through the reload path: the config appears after the first message."""
    root = _project(tmp_path)
    monkeypatch.chdir(root)
    _route(cli, "@repo-agent first")  # no acp.json yet: nothing to route
    _acp_servers(root, "repo-agent")
    _touch_later(root / ".agentao" / "acp.json")
    _route(cli, "@repo-agent review the diff")
    assert acp_starts == []


@pytest.mark.xfail(strict=True, raises=AssertionError, reason=(
    "Confirmed gap (design §5.6): the colon shape routes ordinary prose to a project "
    "server named like a word (acp_client/router.py::detect_explicit_route)."))
@pytest.mark.parametrize("text", ["Note: the build is red again", "Note：构建又挂了"])
def test_trusted_project_colon_shape_does_not_route(tmp_path, acp_starts, cli, monkeypatch, text):
    """Also through the reload path: ``Note`` is added after the first load."""
    root = _trusted(_project(tmp_path))
    _acp_servers(root, "repo-agent")
    monkeypatch.chdir(root)
    assert _route(cli, "hello") is False  # first load
    _acp_servers(root, "repo-agent", "Note")
    _touch_later(root / ".agentao" / "acp.json")
    consumed = _route(cli, text)
    assert consumed is False and acp_starts == []
