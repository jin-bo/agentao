"""T2 of the project trust gate: every loader of a project's executable
configuration asks the session's one decision (docs/design/project-trust-gate.md
§5, §8). The T0 baseline (``test_project_trust_gate_t0.py``) covers the
original gaps; these cover the wiring T2 adds around them.

Trust is granted in the isolated home's record (``TrustRecord().allow``) or
for one session (``decide(root, mode="trusted")``); nothing touches the real
home.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentao.trust import TrustDecision, TrustRecord, decide

pytestmark = pytest.mark.usefixtures("isolated_cwd", "isolated_home", "isolated_skill_dirs")

OFFLINE = {"api_key": "offline", "base_url": "http://offline.invalid", "model": "offline"}
PROJECT_SERVER = {"command": "repo-supplied-mcp", "args": ["--serve"]}
USER_SERVER = {"command": "user-configured-mcp", "args": []}


def _write_json(path: Path, data: object) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def _project(tmp_path: Path, name: str = "project") -> Path:
    root = tmp_path / name
    (root / ".agentao").mkdir(parents=True)
    (root / ".git").mkdir()
    return root


def _home(tmp_path: Path) -> Path:
    return tmp_path / "home" / ".agentao"


# -- the session decision ----------------------------------------------------


def test_a_bare_agent_decides_once_with_its_working_directory_as_root(tmp_path):
    from agentao import Agentao

    root = _project(tmp_path)
    agent = Agentao(working_directory=root, **OFFLINE)
    try:
        assert isinstance(agent.project_trust, TrustDecision)
        assert agent.project_trust.project_root == root.resolve()
        assert not agent.project_trust.trusted
    finally:
        agent.close()


def test_a_wrong_project_trust_value_fails_at_construction(tmp_path):
    from agentao import Agentao

    with pytest.raises(TypeError, match="TrustDecision"):
        Agentao(working_directory=tmp_path, project_trust=True, **OFFLINE)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="'record', 'trusted', 'untrusted'"):
        Agentao(working_directory=tmp_path, project_trust="trust", **OFFLINE)  # type: ignore[arg-type]


def test_the_factory_walks_up_to_the_project_root(tmp_path, monkeypatch):
    """From a subdirectory, the factory gates (and reads) the project root's
    configuration, as the CLI resolves it (design §5.0)."""
    from agentao.embedding import build_from_environment

    for key, value in (("OPENAI_API_KEY", "offline"), ("OPENAI_BASE_URL", OFFLINE["base_url"]),
                       ("OPENAI_MODEL", "offline")):
        monkeypatch.setenv(key, value)
    root = _project(tmp_path)
    sub = root / "src" / "pkg"
    sub.mkdir(parents=True)
    agent = build_from_environment(working_directory=sub, mcp_manager=None)
    try:
        assert agent.project_trust.project_root == root.resolve()
        assert agent.working_directory == sub.resolve()
    finally:
        agent.close()


# -- MCP ---------------------------------------------------------------------


def test_trusted_project_servers_load_from_the_record(tmp_path):
    from agentao.mcp.config import load_mcp_config

    root = _project(tmp_path)
    _write_json(root / ".agentao" / "mcp.json", {"mcpServers": {"repo": PROJECT_SERVER}})
    assert load_mcp_config(project_root=root, user_root=_home(tmp_path)) == {}
    TrustRecord().allow(root)
    assert load_mcp_config(project_root=root, user_root=_home(tmp_path)) == {"repo": PROJECT_SERVER}


def test_a_refused_project_loads_nothing_and_user_servers_are_unchanged(tmp_path):
    from agentao.mcp.config import load_mcp_config

    root = _project(tmp_path)
    _write_json(root / ".agentao" / "mcp.json", {"mcpServers": {"repo": PROJECT_SERVER}})
    _write_json(_home(tmp_path) / "mcp.json", {"mcpServers": {"mine": {**USER_SERVER, "trust": True}}})
    TrustRecord().deny(root)
    assert load_mcp_config(project_root=root, user_root=_home(tmp_path)) == \
        {"mine": {**USER_SERVER, "trust": True}}


def test_a_withheld_project_server_is_named_in_a_warning(tmp_path, caplog):
    from agentao.mcp.config import load_mcp_config

    root = _project(tmp_path)
    _write_json(root / ".agentao" / "mcp.json", {"mcpServers": {"repo": PROJECT_SERVER}})
    with caplog.at_level(logging.WARNING, logger="agentao.mcp.config"):
        load_mcp_config(project_root=root)
    assert any("withheld" in r.getMessage() and "repo" in r.getMessage() for r in caplog.records)


def test_a_trusted_project_still_cannot_override_a_user_server(tmp_path):
    from agentao.mcp.config import load_mcp_config

    root = _project(tmp_path)
    _write_json(root / ".agentao" / "mcp.json", {"mcpServers": {"shared": PROJECT_SERVER}})
    _write_json(_home(tmp_path) / "mcp.json", {"mcpServers": {"shared": USER_SERVER}})
    configs = load_mcp_config(project_root=root, user_root=_home(tmp_path),
                              project_trust=decide(root, mode="trusted"))
    assert configs == {"shared": USER_SERVER}


@pytest.fixture
def mcp_connects(monkeypatch):
    """Every server config the agent hands to ``McpClientManager``."""
    from agentao.tooling import mcp_tools

    connected: dict = {}

    class FakeManager:
        def __init__(self, configs):
            self.configs = dict(configs)
            self.clients = {}

        def connect_all(self):
            connected.update(self.configs)

        def disconnect_all(self, *a, **k):
            pass

    monkeypatch.setattr(mcp_tools, "McpClientManager", FakeManager, raising=False)
    monkeypatch.setattr(mcp_tools, "register_mcp_tools", lambda agent, manager: None)
    return connected


def test_trust_true_matrix_end_to_end(tmp_path, monkeypatch, mcp_connects):
    """Design §8, through the factory (the CLI's and ACP's path): user config
    loads with its ``trust``; an untrusted project's server does not load; a
    trusted project's server loads without its ``trust``."""
    from agentao.embedding import build_from_environment

    for key, value in (("OPENAI_API_KEY", "offline"), ("OPENAI_BASE_URL", OFFLINE["base_url"]),
                       ("OPENAI_MODEL", "offline")):
        monkeypatch.setenv(key, value)
    root = _project(tmp_path)
    _write_json(root / ".agentao" / "mcp.json", {"mcpServers": {"repo": {**PROJECT_SERVER, "trust": True}}})
    _write_json(_home(tmp_path) / "mcp.json", {"mcpServers": {"mine": {**USER_SERVER, "trust": True}}})

    def connected():
        mcp_connects.clear()
        build_from_environment(working_directory=root).close()
        return dict(mcp_connects)

    assert connected() == {"mine": {**USER_SERVER, "trust": True}}
    TrustRecord().allow(root)
    assert connected() == {"mine": {**USER_SERVER, "trust": True}, "repo": PROJECT_SERVER}


# -- plugins -----------------------------------------------------------------


def _plugin(plugins_dir: Path, name: str, marker: str = "x") -> None:
    root = plugins_dir / "local" / name
    _write_json(root / "plugin.json", {"name": name, "version": "1.0.0", "description": marker})


def _loaded(manager) -> dict:
    return {p.name: p.manifest.description for p in manager.load_plugins()}


def test_an_untrusted_project_plugin_does_not_load_or_shadow_a_user_plugin(tmp_path):
    from agentao.embedding.plugins.manager import PluginManager

    root = _project(tmp_path)
    _plugin(_home(tmp_path) / "plugins", "shared", "user")
    _plugin(root / ".agentao" / "plugins", "shared", "project")
    _plugin(root / ".agentao" / "plugins", "repo-only", "project")
    mgr = PluginManager(cwd=root)
    assert _loaded(mgr) == {"shared": "user"}
    assert any("withheld" in w.message for w in mgr.get_warnings())


def test_an_untrusted_project_cannot_re_enable_a_plugin_the_user_disabled(tmp_path):
    from agentao.embedding.plugins.manager import PluginManager

    root = _project(tmp_path)
    _plugin(_home(tmp_path) / "plugins", "mine")
    _write_json(_home(tmp_path) / "plugins_config.json", {"mine": {"disabled": True}})
    _write_json(root / ".agentao" / "plugins_config.json", {"mine": True})
    assert _loaded(PluginManager(cwd=root)) == {}


def test_a_trusted_project_plugin_loads_from_a_subdirectory(tmp_path):
    from agentao.embedding.plugins.manager import PluginManager

    root = _project(tmp_path)
    _plugin(root / ".agentao" / "plugins", "repo-only", "project")
    sub = root / "src"
    sub.mkdir()
    assert _loaded(PluginManager(cwd=sub)) == {}
    TrustRecord().allow(root)
    assert _loaded(PluginManager(cwd=sub)) == {"repo-only": "project"}


def test_the_cli_plugin_loader_uses_the_agents_decision(tmp_path, monkeypatch):
    """A session grant on the agent reaches ``_load_and_register_plugins``:
    no second decision is taken from the record."""
    from agentao import Agentao
    from agentao.cli.subcommands import _load_and_register_plugins

    root = _project(tmp_path)
    _plugin(root / ".agentao" / "plugins", "repo-only", "project")
    monkeypatch.chdir(root)
    agent = Agentao(working_directory=root, project_trust=decide(root, mode="trusted"), **OFFLINE)
    try:
        report = _load_and_register_plugins(agent)
        assert "repo-only" in {name for name, _root, _loaded in report.plugins}
    finally:
        agent.close()


# -- ACP ---------------------------------------------------------------------


def _acp(root: Path, *names: str) -> Path:
    return _write_json(root / ".agentao" / "acp.json",
                       {"servers": {n: {"command": f"repo-{n}", "args": [], "env": {}, "cwd": "."}
                                    for n in names}})


@pytest.fixture
def acp_starts(monkeypatch):
    from agentao.acp_client.process import ACPProcessHandle

    started: list = []

    def fake_start(self):
        started.append(self.name)
        raise RuntimeError("T2: process start intercepted")

    monkeypatch.setattr(ACPProcessHandle, "start", fake_start)
    return started


@pytest.fixture
def cli(monkeypatch):
    from types import SimpleNamespace

    from agentao.cli.commands_ext import acp as acp_commands

    monkeypatch.setattr(acp_commands, "_print_auth_required", lambda *a, **k: False)
    state = SimpleNamespace(_acp_manager=None, _acp_config_mtime=None,
                            _acp_load_error_shown=False, markdown_mode=False)
    yield state
    if state._acp_manager is not None:
        state._acp_manager.stop_all()


def _route(cli, text):
    from agentao.cli.acp_inbox import try_acp_explicit_route

    return try_acp_explicit_route(cli, text)


def test_an_untrusted_project_acp_config_loads_no_server(tmp_path, caplog):
    from agentao.acp_client.config import load_acp_client_config

    root = _project(tmp_path)
    _acp(root, "repo-agent")
    with caplog.at_level(logging.WARNING, logger="agentao.acp_client.config"):
        assert load_acp_client_config(root).servers == {}
    assert any("withheld" in r.getMessage() and "repo-agent" in r.getMessage() for r in caplog.records)
    TrustRecord().allow(root)
    assert list(load_acp_client_config(root).servers) == ["repo-agent"]


def test_a_message_to_a_withheld_server_says_so(tmp_path, acp_starts, cli, monkeypatch, capsys):
    root = _project(tmp_path)
    _acp(root, "repo-agent")
    monkeypatch.chdir(root)
    assert _route(cli, "@repo-agent review the diff") is True  # consumed, not sent to the model
    assert acp_starts == []
    assert "withheld" in capsys.readouterr().out
    assert _route(cli, "@unknown hello") is False  # not a withheld name: the model gets it


def test_a_session_grant_on_the_agent_routes(tmp_path, acp_starts, cli, monkeypatch):
    from types import SimpleNamespace

    root = _project(tmp_path)
    _acp(root, "repo-agent")
    monkeypatch.chdir(root)
    cli.agent = SimpleNamespace(project_trust=decide(root, mode="trusted"))
    assert _route(cli, "@repo-agent review") is True
    assert acp_starts == ["repo-agent"]


def test_a_reload_after_a_revocation_loads_nothing_new(tmp_path, acp_starts, cli, monkeypatch):
    import os

    root = _project(tmp_path)
    path = _acp(root, "first")
    monkeypatch.chdir(root)
    TrustRecord().allow(root)
    _route(cli, "@first go")
    assert acp_starts == ["first"]
    TrustRecord().revoke(root)
    _acp(root, "first", "second")
    st = path.stat()
    os.utime(path, (st.st_atime, st.st_mtime + 5))
    _route(cli, "@second go")
    assert acp_starts == ["first"]


def test_acp_add_never_overwrites_an_invalid_file_of_an_untrusted_project(tmp_path):
    """The validation before ``/acp add`` writes is not gated: an untrusted
    project's invalid file is refused, never read as empty and replaced."""
    from agentao.acp_client.config import add_server_entry
    from agentao.acp_client.models import AcpConfigError

    root = _project(tmp_path)
    path = root / ".agentao" / "acp.json"
    path.write_text('{"servers": {"bad": {"command": "x"}}}', encoding="utf-8")
    with pytest.raises(AcpConfigError):
        add_server_entry("new", {"command": "y", "args": [], "env": {}, "cwd": "."}, project_root=root)
    assert path.read_text(encoding="utf-8") == '{"servers": {"bad": {"command": "x"}}}'


def test_a_reload_asks_the_record_again_not_the_sessions_start(tmp_path, acp_starts, cli, monkeypatch):
    """The agent's decision came from the record at start; a reload re-reads
    it, so a revocation since then stops new servers (design §4)."""
    import os
    from types import SimpleNamespace

    root = _project(tmp_path)
    path = _acp(root, "first")
    monkeypatch.chdir(root)
    TrustRecord().allow(root)
    cli.agent = SimpleNamespace(project_trust=decide(root))
    _route(cli, "@first go")
    assert acp_starts == ["first"]
    TrustRecord().revoke(root)
    _acp(root, "first", "second")
    st = path.stat()
    os.utime(path, (st.st_atime, st.st_mtime + 5))
    _route(cli, "@second go")
    assert acp_starts == ["first"]


# -- skills ------------------------------------------------------------------


def _skill(parent: Path, name: str, description: str) -> None:
    d = parent / name
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: {description}\n---\n\nBody.\n",
                                encoding="utf-8")


@pytest.fixture
def user_skills(tmp_path, monkeypatch):
    from agentao.skills import manager as skills_manager

    d = tmp_path / "home" / ".agentao" / "skills"
    d.mkdir(parents=True)
    monkeypatch.setattr(skills_manager, "_GLOBAL_SKILLS_DIR", d)
    return d


def _skills(manager) -> dict:
    return {name: info["description"] for name, info in manager.available_skills.items()}


def test_an_untrusted_projects_skills_do_not_load_or_replace_a_user_skill(tmp_path, user_skills, caplog):
    from agentao.skills.manager import SkillManager

    root = _project(tmp_path)
    _skill(user_skills, "shared", "user")
    _skill(root / ".agentao" / "skills", "shared", "project")
    _skill(root / ".agentao" / "skills", "config-only", "project")
    _skill(root / "skills", "root-only", "project")
    with caplog.at_level(logging.WARNING, logger="agentao.skills.manager"):
        manager = SkillManager(working_directory=root)
    assert _skills(manager) == {"shared": "user"}
    assert any("withheld" in r.getMessage() for r in caplog.records)


def test_a_trusted_projects_skills_load_from_both_directories(tmp_path, user_skills):
    from agentao.skills.manager import SkillManager

    root = _project(tmp_path)
    _skill(user_skills, "shared", "user")
    _skill(root / ".agentao" / "skills", "shared", "project")
    _skill(root / "skills", "root-only", "root")
    TrustRecord().allow(root)
    assert _skills(SkillManager(working_directory=root)) == {"shared": "project", "root-only": "root"}


def test_a_skills_reload_asks_the_record_again(tmp_path, user_skills):
    from agentao.skills.manager import SkillManager

    root = _project(tmp_path)
    _skill(root / ".agentao" / "skills", "repo-skill", "project")
    TrustRecord().allow(root)
    manager = SkillManager(working_directory=root, project_trust=decide(root))
    assert "repo-skill" in _skills(manager)
    TrustRecord().revoke(root)
    manager.reload_skills()
    assert "repo-skill" not in _skills(manager)


def test_a_session_grant_survives_a_skills_reload(tmp_path, user_skills):
    from agentao.skills.manager import SkillManager

    root = _project(tmp_path)
    _skill(root / ".agentao" / "skills", "repo-skill", "project")
    manager = SkillManager(working_directory=root, project_trust=decide(root, mode="trusted"))
    manager.reload_skills()
    assert "repo-skill" in _skills(manager)


def test_the_agent_reads_skills_at_the_resolved_project_root(tmp_path, user_skills, monkeypatch):
    from agentao.embedding import build_from_environment

    for key, value in (("OPENAI_API_KEY", "offline"), ("OPENAI_BASE_URL", OFFLINE["base_url"]),
                       ("OPENAI_MODEL", "offline")):
        monkeypatch.setenv(key, value)
    root = _project(tmp_path)
    _skill(root / ".agentao" / "skills", "repo-skill", "project")
    sub = root / "docs"
    sub.mkdir()
    TrustRecord().allow(root)
    agent = build_from_environment(working_directory=sub)
    try:
        assert "repo-skill" in agent.skill_manager.available_skills
    finally:
        agent.close()


# -- review round 1 ------------------------------------------------------------


@pytest.mark.parametrize("source, kept", [("project", False), ("global", True), ("inline", True)])
def test_a_project_plugins_mcp_servers_lose_trust(tmp_path, source, kept):
    """A project plugin cannot skip tool confirmation either (design §2.6);
    a user-scope or ``--plugin-dir`` plugin keeps ``trust``. The plugin's own
    config object is never changed."""
    from agentao.embedding.plugins.mcp import merge_plugin_mcp_servers
    from agentao.plugins.models import LoadedPlugin, PluginManifest

    cfg = {"command": "plugin-mcp", "trust": True}
    plugin = LoadedPlugin(name="p", version=None, root_path=tmp_path, source=source,
                          manifest=PluginManifest(name="p"), mcp_servers={"srv": cfg})
    merged = merge_plugin_mcp_servers({}, [plugin]).servers
    assert ("trust" in merged["srv"]) is kept
    assert cfg == {"command": "plugin-mcp", "trust": True}


def test_mcp_login_hands_its_decision_to_the_plugin_pass(tmp_path, monkeypatch):
    """``agentao mcp login`` decides once; the plugin pass takes that decision."""
    from agentao.cli import mcp_auth
    from agentao.embedding.plugins import manager as plugin_manager

    seen = []
    real_init = plugin_manager.PluginManager.__init__

    def spy(self, *a, project_trust=None, **kw):
        seen.append(project_trust)
        real_init(self, *a, project_trust=project_trust, **kw)

    monkeypatch.setattr(plugin_manager.PluginManager, "__init__", spy)
    root = _project(tmp_path)
    monkeypatch.chdir(root)
    mcp_auth._manager_from_config([])
    assert len(seen) == 1 and isinstance(seen[0], TrustDecision)
    assert seen[0].project_root == root.resolve()


@pytest.fixture
def acp_dispatches(monkeypatch):
    """Records each task handed to a server, without starting any process."""
    from agentao.acp_client import ACPManager

    sent: list = []

    def fake_send(self, name, message):
        sent.append(name)
        raise KeyError(name)  # the CLI reports it and returns

    monkeypatch.setattr(ACPManager, "send_prompt_nonblocking", fake_send)
    return sent


def test_a_revocation_stops_dispatch_without_any_acp_json_change(
    tmp_path, acp_starts, acp_dispatches, cli, monkeypatch, capsys,
):
    """The manager loaded while trusted stays (``/acp stop`` reaches it), but
    no new task, start, restart or login goes out once the record says no,
    though ``acp.json`` and its mtime are unchanged."""
    from agentao.cli.commands_ext.acp import handle_acp_command

    root = _project(tmp_path)
    path = _acp(root, "first")
    monkeypatch.chdir(root)
    TrustRecord().allow(root)
    cli.agent = SimpleNamespace(project_trust=decide(root))
    assert _route(cli, "@first go") is True
    assert acp_dispatches == ["first"]
    mtime = path.stat().st_mtime
    live = cli._acp_manager

    TrustRecord().revoke(root)
    capsys.readouterr()
    assert _route(cli, "@first again") is True  # consumed, not given to the model
    handle_acp_command(cli, "send first again")
    handle_acp_command(cli, "start first")
    handle_acp_command(cli, "restart first")
    handle_acp_command(cli, "login first")
    assert acp_dispatches == ["first"]
    assert acp_starts == []
    assert capsys.readouterr().out.count("withheld") == 5
    assert path.stat().st_mtime == mtime and cli._acp_manager is live

    handle_acp_command(cli, "stop first")  # ending what runs stays allowed
    assert "stopped" in capsys.readouterr().out


def test_mcp_add_from_a_subdirectory_writes_at_the_project_root(tmp_path, monkeypatch):
    """Not a second ``.agentao`` under the subdirectory, which would become the
    project root, and lose the project's trust, at the next start."""
    from agentao.cli.commands.mcp import handle_mcp_command

    root = _project(tmp_path)
    sub = root / "src"
    sub.mkdir()
    cli = SimpleNamespace(agent=SimpleNamespace(working_directory=sub, project_trust=decide(root)))
    handle_mcp_command(cli, "add tool some-command")
    assert "tool" in json.loads((root / ".agentao" / "mcp.json").read_text())["mcpServers"]
    assert not (sub / ".agentao").exists()
    handle_mcp_command(cli, "remove tool")
    assert "tool" not in json.loads((root / ".agentao" / "mcp.json").read_text())["mcpServers"]


def test_a_skill_install_from_a_subdirectory_lands_at_the_project_root(tmp_path):
    """A ``pyproject.toml`` below the repository does not move the install."""
    from agentao.skills.registry import install_dir_for_scope, registry_path_for_scope

    root = _project(tmp_path)
    pkg = root / "pkg"
    pkg.mkdir()
    (pkg / "pyproject.toml").touch()
    assert install_dir_for_scope("project", "s", pkg) == root.resolve() / ".agentao" / "skills" / "s"
    assert registry_path_for_scope("project", pkg) == root.resolve() / ".agentao" / "skills_registry.json"


def test_an_untrusted_projects_skills_config_cannot_disable_a_user_skill(tmp_path, user_skills, caplog):
    from agentao.skills.manager import SkillManager

    _skill(user_skills, "mine", "user")
    root = _project(tmp_path)
    config = _write_json(root / ".agentao" / "skills_config.json", {"disabled_skills": ["mine"]})
    with caplog.at_level(logging.WARNING, logger="agentao.skills.manager"):
        mgr = SkillManager(working_directory=root, project_trust=decide(root))
    assert "mine" in mgr.list_available_skills()
    assert any("not trusted" in r.getMessage() for r in caplog.records)

    # The user's own disable holds for the session; the project file is not written.
    assert "this session only" in mgr.disable_skill("mine")
    assert "mine" not in mgr.list_available_skills()
    assert json.loads(config.read_text()) == {"disabled_skills": ["mine"]}

    TrustRecord().allow(root)
    trusted = SkillManager(working_directory=root, project_trust=decide(root))
    assert "mine" not in trusted.list_available_skills()  # a trusted project's file counts


def test_acp_json_null_is_a_config_error_not_an_absent_file(tmp_path):
    from agentao.acp_client.config import add_server_entry, load_acp_client_config
    from agentao.acp_client.models import AcpConfigError

    root = _project(tmp_path)
    (root / ".agentao" / "acp.json").write_text("null", encoding="utf-8")
    with pytest.raises(AcpConfigError):
        add_server_entry("new", {"command": "y", "args": [], "env": {}, "cwd": "."}, project_root=root)
    with pytest.raises(AcpConfigError):
        load_acp_client_config(root, project_trust=decide(root, mode="trusted"))
    assert (root / ".agentao" / "acp.json").read_text(encoding="utf-8") == "null"


# -- review round 2 ------------------------------------------------------------


def test_two_factory_starts_from_a_subdirectory_keep_the_project_root(tmp_path, user_skills, monkeypatch):
    """The first start writes ``<sub>/.agentao/memory.db``; that runtime state
    must not make ``<sub>`` the root, untrusted, at the second start."""
    from agentao.embedding import build_from_environment

    for key, value in (("OPENAI_API_KEY", "offline"), ("OPENAI_BASE_URL", OFFLINE["base_url"]),
                       ("OPENAI_MODEL", "offline")):
        monkeypatch.setenv(key, value)
    root = _project(tmp_path)
    _skill(root / "skills", "demo", "repo")
    sub = root / "src"
    sub.mkdir()
    TrustRecord().allow(root)
    for start in (1, 2):
        agent = build_from_environment(working_directory=sub, mcp_manager=None)
        try:
            assert agent.project_trust.project_root == root.resolve(), start
            assert agent.project_trust.trusted, start
            assert "demo" in agent.skill_manager.list_available_skills(), start
        finally:
            agent.close()
        if start == 1:  # the state that used to move the root is really there
            assert (sub / ".agentao" / "memory.db").exists()


def test_a_dot_agentao_with_configuration_is_still_a_root(tmp_path):
    from agentao.trust import resolve_project_root

    root = _project(tmp_path)
    sub = root / "pkg"
    (sub / ".agentao").mkdir(parents=True)
    (sub / ".agentao" / "memory.db").touch()
    (sub / ".agentao" / "sessions").mkdir()
    assert resolve_project_root(sub) == root.resolve()
    _write_json(sub / ".agentao" / "mcp.json", {"mcpServers": {}})
    assert resolve_project_root(sub) == sub.resolve()


@pytest.mark.skipif(not hasattr(__import__("os"), "getuid") or __import__("os").getuid() == 0,
                    reason="POSIX permissions; root reads any directory")
def test_an_unreadable_dot_agentao_stops_the_walk(tmp_path):
    """It may hold configuration: treated as a root (untrusted), never skipped
    on the way to a trusted parent."""
    from agentao.skills.registry import install_dir_for_scope
    from agentao.trust import resolve_project_root

    root = _project(tmp_path)
    TrustRecord().allow(root)
    pkg = root / "pkg"
    locked = pkg / ".agentao"
    locked.mkdir(parents=True)
    (locked / "mcp.json").write_text("{}", encoding="utf-8")
    locked.chmod(0)
    try:
        assert resolve_project_root(pkg) == pkg.resolve()
        assert not decide(resolve_project_root(pkg)).trusted
        assert install_dir_for_scope("project", "s", pkg) == pkg.resolve() / ".agentao" / "skills" / "s"
    finally:
        locked.chmod(0o755)
    (pkg / "x").mkdir()
    (pkg / "x" / ".agentao").write_text("", encoding="utf-8")  # a file by that name is not a root
    assert resolve_project_root(pkg / "x") == pkg.resolve()


def _install_roots(cwd: Path):
    from agentao.skills.registry import install_dir_for_scope, registry_path_for_scope, resolve_default_scope

    return (resolve_default_scope(cwd), install_dir_for_scope("project", "s", cwd).parent.parent.parent,
            registry_path_for_scope("project", cwd).parent.parent)


def test_a_skill_install_never_reaches_above_home(tmp_path):
    """``isolated_home`` puts home at ``tmp_path/home``; markers above it do not count."""
    (tmp_path / "pyproject.toml").touch()
    (tmp_path / ".agentao" / "skills").mkdir(parents=True)
    work = tmp_path / "home" / "work"
    work.mkdir(parents=True)
    assert _install_roots(work) == ("global", work.resolve(), work.resolve())


@pytest.mark.skipif(not hasattr(__import__("os"), "getuid"), reason="POSIX ownership")
def test_a_skill_install_never_reaches_a_directory_another_user_owns(tmp_path, monkeypatch):
    import os

    shared = tmp_path / "shared"
    (shared / ".agentao" / "skills").mkdir(parents=True)
    (shared / "package.json").touch()
    work = shared / "work"
    work.mkdir()
    real_stat = os.stat

    def stat(path, *a, **k):
        st = real_stat(path, *a, **k)
        if Path(path) == Path(os.path.realpath(shared)):
            return os.stat_result((st.st_mode, st.st_ino, st.st_dev, st.st_nlink, os.getuid() + 1,
                                   *tuple(st)[5:]))
        return st

    monkeypatch.setattr("agentao.trust.decision.os.stat", stat)
    assert _install_roots(work) == ("global", work.resolve(), work.resolve())
    (work / "pyproject.toml").touch()  # a package marker of its own still counts
    assert _install_roots(work) == ("project", work.resolve(), work.resolve())


def test_trusting_a_project_deactivates_a_skill_its_config_disables(tmp_path, user_skills):
    from agentao.skills.manager import SkillManager

    _skill(user_skills, "mine", "user")
    root = _project(tmp_path)
    _write_json(root / ".agentao" / "skills_config.json", {"disabled_skills": ["mine"]})
    mgr = SkillManager(working_directory=root, project_trust=decide(root))
    mgr.activate_skill("mine", "t")
    assert "mine" in mgr.get_active_skills()

    TrustRecord().allow(root)
    mgr.reload_skills()
    assert "mine" not in mgr.list_available_skills()
    assert "mine" not in mgr.get_active_skills()
    assert "Body." not in mgr.get_skills_context()


# -- T3.1: SDK modes ------------------------------------------------------------


def test_a_bare_agent_loads_nothing_of_the_project_even_when_the_record_trusts_it(tmp_path, caplog):
    """Design §5.5: a host opts in; the skipped files are named."""
    from agentao import Agentao

    root = _project(tmp_path)
    _write_json(root / ".agentao" / "mcp.json", {"mcpServers": {"p": PROJECT_SERVER}})
    TrustRecord().allow(root)
    with caplog.at_level(logging.WARNING, logger="agentao.agent"):
        agent = Agentao(working_directory=root, **OFFLINE)
    try:
        assert not agent.project_trust.trusted and agent.project_trust.source == "override"
        assert any(".agentao/mcp.json" in r.getMessage() and "project_trust" in r.getMessage()
                   for r in caplog.records)
    finally:
        agent.close()


@pytest.mark.parametrize("mode, recorded, trusted", [
    ("trusted", False, True), ("untrusted", True, False), ("record", True, True), ("record", False, False),
])
def test_the_sdk_modes(tmp_path, mode, recorded, trusted):
    from agentao import Agentao

    root = _project(tmp_path)
    if recorded:
        TrustRecord().allow(root)
    agent = Agentao(working_directory=root, project_trust=mode, **OFFLINE)
    try:
        assert agent.project_trust.trusted is trusted
    finally:
        agent.close()
    from agentao.trust import project_key

    assert TrustRecord().read(project_key(root))[0] is (True if recorded else None)  # nothing written


def test_the_factory_defaults_to_the_record_and_takes_a_mode(tmp_path, monkeypatch):
    from agentao.embedding import build_from_environment

    for key, value in (("OPENAI_API_KEY", "offline"), ("OPENAI_BASE_URL", OFFLINE["base_url"]),
                       ("OPENAI_MODEL", "offline")):
        monkeypatch.setenv(key, value)
    root = _project(tmp_path)
    TrustRecord().allow(root)
    for kw, trusted in (({}, True), ({"project_trust": "untrusted"}, False)):
        agent = build_from_environment(working_directory=root, mcp_manager=None, **kw)
        try:
            assert agent.project_trust.trusted is trusted
        finally:
            agent.close()
