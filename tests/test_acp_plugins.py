"""Plugins in ACP sessions (#748, ``docs/design/acp-plugins.md``).

The default factory's sessions load plugins after the session id is bound and
before skills are restored and ``SessionStart`` fires; every hook sees the ACP
session id; a host-injected factory loads none; ``--no-plugins`` and
``--plugin-dir`` set what loads; MCP name clashes keep the client's server.
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

import pytest

from agentao.acp import session_load, session_new
from agentao.acp.initialize import handle_initialize
from agentao.acp.models import ResumeDirective
from agentao.acp.protocol import ACP_PROTOCOL_VERSION
from agentao.acp.server import AcpServer
from agentao.embedding.plugins.register import PluginLoadReport, register_plugins
from agentao.embedding.sessions import save_session
from agentao.trust import TrustRecord, project_key

from .support.acp_agents import FakeAgent, make_factory

pytestmark = [
    pytest.mark.usefixtures("isolated_cwd", "isolated_home", "isolated_skill_dirs"),
    pytest.mark.skipif(sys.platform == "win32", reason="hook commands are POSIX shell-free python3 calls"),
]

LLM_ENV = {
    "LLM_PROVIDER": "OPENAI",
    "OPENAI_API_KEY": "offline",
    "OPENAI_BASE_URL": "http://offline.invalid/v1",
    "OPENAI_MODEL": "offline-model",
}

# A hook command that appends its payload to ``$CLAUDE_PLUGIN_ROOT/../<log>``.
_RECORDER = """\
import json, os, sys
payload = json.load(sys.stdin)
log = os.path.join(os.path.dirname(os.environ["CLAUDE_PLUGIN_ROOT"]), sys.argv[1])
with open(log, "a", encoding="utf-8") as f:
    f.write(json.dumps({"event": payload.get("hook_event_name"),
                        "session_id": payload.get("session_id")}) + "\\n")
"""

_servers: List[AcpServer] = []


@pytest.fixture(autouse=True)
def _close_sessions():
    yield
    while _servers:
        _servers.pop().sessions.close_all()


@pytest.fixture
def no_mcp(monkeypatch):
    """Record the server configs each MCP manager would connect; spawn none."""
    from agentao.tooling import mcp_tools

    built: List[Dict[str, Any]] = []

    class FakeManager:
        def __init__(self, configs):
            self.configs = dict(configs)
            self.clients = {}
            built.append(self.configs)

        def connect_all(self):
            pass

        def disconnect_all(self):
            pass

    monkeypatch.setattr(mcp_tools, "McpClientManager", FakeManager, raising=False)
    monkeypatch.setattr(mcp_tools, "register_mcp_tools", lambda agent, manager: None)
    return built


def _server(**kwargs: Any) -> AcpServer:
    server = AcpServer(stdin=io.StringIO(""), stdout=io.StringIO(), launch_env=dict(LLM_ENV), **kwargs)
    handle_initialize(server, {"protocolVersion": ACP_PROTOCOL_VERSION, "clientCapabilities": {}})
    _servers.append(server)
    return server


def _plugin(
    root: Path, name: str, *, events=("SessionStart",), skill: Optional[str] = None,
    mcp: Optional[Dict[str, Any]] = None,
) -> Path:
    """Write a plugin at ``root/name`` whose hooks append to ``root/<name>.log``."""
    d = root / name
    (d / "hooks").mkdir(parents=True)
    (d / "plugin.json").write_text(json.dumps({"name": name, "version": "0.1.0"}), encoding="utf-8")
    (d / "record.py").write_text(_RECORDER, encoding="utf-8")
    cmd = {"type": "command", "command": sys.executable,
           "args": ["-I", "${CLAUDE_PLUGIN_ROOT}/record.py", f"{name}.log"]}
    hooks = {ev: [{"hooks": [cmd]}] for ev in events}
    (d / "hooks" / "hooks.json").write_text(
        json.dumps({"contract": "claude-code@profile-1", "hooks": hooks}), encoding="utf-8")
    if skill:
        sd = d / "skills" / skill
        sd.mkdir(parents=True)
        (sd / "SKILL.md").write_text(
            f"---\nname: {skill}\ndescription: A plugin skill for tests.\n---\n\nBody of {skill}.\n",
            encoding="utf-8")
    if mcp:
        (d / ".mcp.json").write_text(json.dumps({"mcpServers": mcp}), encoding="utf-8")
    return d


def _log(root: Path, name: str) -> List[Dict[str, Any]]:
    path = root / f"{name}.log"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def _user_plugins() -> Path:
    return Path.home() / ".agentao" / "plugins" / "local"


def _project_plugins(root: Path) -> Path:
    return root / ".agentao" / "plugins" / "local"


def _project(tmp_path: Path, name: str = "repo", *, trusted: bool) -> Path:
    root = tmp_path / name
    _project_plugins(root).mkdir(parents=True)
    if trusted:
        TrustRecord().allow(root)
    return root


def _new(server: AcpServer, cwd: Path, mcp_servers: Optional[list] = None) -> str:
    resp = session_new.handle_session_new(server, {"cwd": str(cwd), "mcpServers": mcp_servers or []})
    return resp["sessionId"]


def _state(server: AcpServer, sid: str):
    return server.sessions.get(sid)


# ── 1–3: what loads, by trust ──────────────────────────────────────────────


def test_a_trusted_session_loads_user_and_project_plugins_and_runs_session_start(tmp_path, no_mcp):
    root = _project(tmp_path, trusted=True)
    _plugin(_user_plugins(), "user-hooks")
    _plugin(_project_plugins(root), "project-hooks")
    server = _server()

    sid = _new(server, root)

    state = _state(server, sid)
    loaded = {name for name, _root, ok in state.plugin_load_report.plugins if ok}
    assert loaded == {"user-hooks", "project-hooks"}
    assert _log(_user_plugins(), "user-hooks") == [{"event": "SessionStart", "session_id": sid}]
    assert _log(_project_plugins(root), "project-hooks") == [
        {"event": "SessionStart", "session_id": sid}]


def test_session_load_loads_plugins_and_runs_session_start(tmp_path, no_mcp):
    root = _project(tmp_path, trusted=True)
    _plugin(_user_plugins(), "user-hooks")
    save_session(messages=[{"role": "user", "content": "old"}], model="m", active_skills=[],
                 session_id="s-old", project_root=root)
    server = _server()

    session_load.handle_session_load(server, {"sessionId": "s-old", "cwd": str(root), "mcpServers": []})

    assert _state(server, "s-old").plugin_load_report.hook_rules
    assert _log(_user_plugins(), "user-hooks") == [{"event": "SessionStart", "session_id": "s-old"}]


def test_an_untrusted_project_withholds_its_plugins_and_keeps_user_plugins(tmp_path, no_mcp, caplog):
    root = _project(tmp_path, trusted=False)
    _plugin(_user_plugins(), "user-hooks")
    _plugin(_project_plugins(root), "project-hooks")
    server = _server()

    with caplog.at_level("INFO", logger="agentao.acp._plugins"):
        sid = _new(server, root)

    names = {name for name, _r, _ok in _state(server, sid).plugin_load_report.plugins}
    assert names == {"user-hooks"}
    assert _log(_project_plugins(root), "project-hooks") == []
    assert "project plugins withheld" in caplog.text


def test_trust_project_trusts_that_roots_plugins_for_this_process_only(tmp_path, no_mcp):
    root = _project(tmp_path, trusted=False)
    _plugin(_project_plugins(root), "project-hooks")
    server = _server(trusted_roots=[root])

    sid = _new(server, root)

    assert {n for n, _r, ok in _state(server, sid).plugin_load_report.plugins if ok} == {"project-hooks"}
    assert TrustRecord().read(project_key(root))[0] is None  # nothing saved


# ── 4–5: one session id for every hook ─────────────────────────────────────


def _tool_turn(agent: Any) -> None:
    """One turn: the model lists the directory, then answers."""
    call = SimpleNamespace(id="call_1", type="function",
                           function=SimpleNamespace(name="list_directory", arguments='{"directory_path": "."}'))
    replies = iter([
        SimpleNamespace(choices=[SimpleNamespace(
            message=SimpleNamespace(content="", tool_calls=[call], reasoning_content=None),
            finish_reason="tool_calls")], usage=None, model="offline-model"),
        SimpleNamespace(choices=[SimpleNamespace(
            message=SimpleNamespace(content="Listed.", tool_calls=None, reasoning_content=None),
            finish_reason="stop")], usage=None, model="offline-model"),
    ])
    agent._llm_call = lambda messages, tools, token: next(replies)
    agent.chat("list the directory")


def test_tool_hooks_and_stop_carry_the_acp_session_id(tmp_path, no_mcp):
    root = _project(tmp_path, trusted=True)
    _plugin(_user_plugins(), "all-hooks", events=("PreToolUse", "PostToolUse", "PostToolUseFailure", "Stop"))
    server = _server()
    sid = _new(server, root)
    agent = _state(server, sid).agent

    assert agent._session_id == sid and agent.tool_runner._session_id == sid
    _tool_turn(agent)

    log = _log(_user_plugins(), "all-hooks")
    assert [e["event"] for e in log] == ["PreToolUse", "PostToolUse", "Stop"]
    assert {e["session_id"] for e in log} == {sid}


def test_two_sessions_in_different_projects_see_their_own_plugins_and_ids(tmp_path, no_mcp):
    a = _project(tmp_path, "a", trusted=True)
    b = _project(tmp_path, "b", trusted=True)
    _plugin(_project_plugins(a), "a-hooks")
    _plugin(_project_plugins(b), "b-hooks")
    server = _server()

    sid_a, sid_b = _new(server, a), _new(server, b)

    def names(sid):
        return {n for n, _r, ok in _state(server, sid).plugin_load_report.plugins if ok}
    assert names(sid_a) == {"a-hooks"} and names(sid_b) == {"b-hooks"}
    assert _log(_project_plugins(a), "a-hooks") == [{"event": "SessionStart", "session_id": sid_a}]
    assert _log(_project_plugins(b), "b-hooks") == [{"event": "SessionStart", "session_id": sid_b}]
    assert _state(server, sid_b).agent.tool_runner._session_id == sid_b


# ── 6–7: who decides ───────────────────────────────────────────────────────


def test_a_host_factory_gets_no_plugins(tmp_path):
    root = _project(tmp_path, trusted=True)
    _plugin(_user_plugins(), "user-hooks")
    server = _server()
    resp = session_new.handle_session_new(
        server, {"cwd": str(root), "mcpServers": []}, agent_factory=make_factory(FakeAgent()))

    assert _state(server, resp["sessionId"]).plugin_load_report is None
    assert _log(_user_plugins(), "user-hooks") == []


def test_a_host_factory_can_call_register_plugins_itself(tmp_path, no_mcp):
    from agentao.embedding import build_from_environment
    from agentao.trust import decide

    root = _project(tmp_path, trusted=True)
    _plugin(_user_plugins(), "user-hooks", events=("PreToolUse",))
    reports: List[PluginLoadReport] = []

    def factory(*, cwd, transport, permission_engine, mcp_servers=None, **_ignored):
        agent = build_from_environment(
            working_directory=cwd, transport=transport, permission_engine=permission_engine,
            extra_mcp_servers=mcp_servers, project_trust=decide(cwd, mode="trusted"),
            api_key="offline", base_url="http://offline.invalid/v1", model="offline-model",
        )
        reports.append(register_plugins(agent))
        return agent

    server = _server()
    resp = session_new.handle_session_new(server, {"cwd": str(root), "mcpServers": []}, agent_factory=factory)

    agent = _state(server, resp["sessionId"]).agent
    assert [r.event for r in reports[0].hook_rules] == ["PreToolUse"]
    assert agent.tool_runner._session_id == resp["sessionId"]  # bound after the factory


def test_no_plugins_loads_nothing(tmp_path, no_mcp):
    root = _project(tmp_path, trusted=True)
    _plugin(_user_plugins(), "user-hooks")
    server = _server(load_plugins=False)

    sid = _new(server, root)

    state = _state(server, sid)
    assert state.plugin_load_report is None and not state.agent._plugin_hook_rules
    assert _log(_user_plugins(), "user-hooks") == []


# ── 8, 15: MCP ─────────────────────────────────────────────────────────────


def test_a_plugin_server_named_like_a_client_server_keeps_the_clients(tmp_path, no_mcp):
    root = _project(tmp_path, trusted=True)
    _plugin(_user_plugins(), "mcp-plugin", mcp={
        "shared": {"command": "plugin-shared"}, "own": {"command": "plugin-own"}})
    server = _server()

    sid = _new(server, root, mcp_servers=[
        {"name": "shared", "command": "client-shared", "args": [], "env": []}])

    report = _state(server, sid).plugin_load_report
    assert len(report.mcp_errors) == 1 and "shared" in str(report.mcp_errors[0])
    final = no_mcp[-1]
    assert final["shared"]["command"] == "client-shared"
    assert "own" not in final  # the whole plugin's servers are rejected


def test_a_plugin_server_with_a_free_name_joins_the_session(tmp_path, no_mcp):
    root = _project(tmp_path, trusted=True)
    _plugin(_user_plugins(), "mcp-plugin", mcp={"own": {"command": "plugin-own"}})
    server = _server()

    sid = _new(server, root, mcp_servers=[
        {"name": "client", "command": "client-cmd", "args": [], "env": []}])

    assert _state(server, sid).plugin_load_report.mcp_errors == []
    assert set(no_mcp[-1]) == {"client", "own"}


class _StubAgent:
    """Just what ``register_plugins`` touches."""

    def __init__(self, root: Path, *, registry=None, mcp_manager=None, built=None, extra=None):
        from agentao.trust import decide

        self.project_trust = decide(root, mode="trusted")
        self._mcp_registry = registry
        self.mcp_manager = mcp_manager
        self._built_mcp_manager = built
        self._extra_mcp_servers = dict(extra or {})
        self.reinits = 0
        self.skill_manager = SimpleNamespace(register_plugin_skills=lambda entries: [])
        self.agent_manager = SimpleNamespace(register_plugin_agents=lambda defs: [])
        self.tool_runner = SimpleNamespace()
        self.working_directory = root

    def _reinit_mcp(self):
        self.reinits += 1

    def _register_agent_tools(self):
        pass


def test_an_injected_mcp_manager_takes_no_plugin_servers(tmp_path):
    _plugin(_user_plugins(), "mcp-plugin", mcp={"own": {"command": "plugin-own"}})
    host_manager = object()
    agent = _StubAgent(tmp_path, mcp_manager=host_manager)

    report = register_plugins(agent)

    assert agent.mcp_manager is host_manager and agent.reinits == 0
    assert "own" not in agent._extra_mcp_servers
    assert len(report.mcp_errors) == 1 and "mcp_manager" in str(report.mcp_errors[0])


def test_the_collision_base_is_the_registrys_servers(tmp_path):
    _plugin(_user_plugins(), "mcp-plugin", mcp={"from-registry": {"command": "plugin"}})
    registry = SimpleNamespace(list_servers=lambda: {"from-registry": {"command": "host"}})
    agent = _StubAgent(tmp_path, registry=registry)

    report = register_plugins(agent)

    assert agent.reinits == 0 and agent._extra_mcp_servers == {}
    assert len(report.mcp_errors) == 1


# ── 9, 12–13: failures, restore, id binding ────────────────────────────────


@pytest.mark.parametrize("path", ["session/new", "session/load"])
def test_an_exception_escaping_the_loader_fails_the_session(tmp_path, no_mcp, monkeypatch, path):
    """Fail closed: a half-loaded agent would run plugin skills without their hooks."""
    from agentao.agent import Agentao

    root = _project(tmp_path, trusted=True)
    _plugin(_user_plugins(), "user-hooks", skill="guarded-skill")
    save_session(messages=[{"role": "user", "content": "old"}], model="m", active_skills=[],
                 session_id="s-fail", project_root=root)
    closed: List[Any] = []
    real_close = Agentao.close
    monkeypatch.setattr(Agentao, "close", lambda self: (closed.append(self), real_close(self))[1])

    def reinit_breaks(self):
        raise RuntimeError("MCP rebuild broke")
    monkeypatch.setattr(Agentao, "_reinit_mcp", reinit_breaks)
    _plugin(_user_plugins(), "mcp-plugin", mcp={"own": {"command": "plugin-own"}})
    server = _server()

    with pytest.raises(RuntimeError, match="MCP rebuild broke"):
        if path == "session/new":
            _new(server, root)
        else:
            session_load.handle_session_load(
                server, {"sessionId": "s-fail", "cwd": str(root), "mcpServers": []})

    assert not server.sessions._sessions
    assert len(closed) == 1
    assert _log(_user_plugins(), "user-hooks") == []  # no SessionStart ran


def test_a_skill_failure_without_hooks_is_in_the_report(tmp_path, no_mcp, monkeypatch):
    from agentao.skills.manager import SkillManager

    root = _project(tmp_path, trusted=True)
    d = _plugin(_user_plugins(), "bad-skill", events=(), skill="ok-skill")
    monkeypatch.setattr(SkillManager, "register_plugin_skills", lambda self, entries: ["name taken"])
    server = _server()

    sid = _new(server, root)

    report = _state(server, sid).plugin_load_report
    assert report.failures == [("bad-skill", "skill registration failed: name taken")]
    assert ("bad-skill", str(d), False) in report.plugins
    assert not report.hook_rules


def test_a_skill_failure_with_hooks_fails_the_session(tmp_path, no_mcp, monkeypatch):
    """A plugin with hooks whose skill does not register fails closed (#761)."""
    from agentao.embedding.plugins.register import PluginLoadFailClosedError
    from agentao.skills.manager import SkillManager

    root = _project(tmp_path, trusted=True)
    _plugin(_user_plugins(), "bad-skill", skill="ok-skill")
    monkeypatch.setattr(SkillManager, "register_plugin_skills", lambda self, entries: ["name taken"])
    server = _server()

    with pytest.raises(PluginLoadFailClosedError, match="name taken"):
        _new(server, root)
    assert not server.sessions._sessions
    assert _log(_user_plugins(), "bad-skill") == []  # no SessionStart ran


def _plugin_skill_name(server: AcpServer, sid: str) -> str:
    names = [n for n in _state(server, sid).agent.skill_manager.available_skills if "plugin-skill" in n]
    assert len(names) == 1, names
    return names[0]


@pytest.mark.parametrize("path", ["session/load", "startup-resume"])
def test_a_saved_active_plugin_skill_is_active_again(tmp_path, no_mcp, path):
    root = _project(tmp_path, trusted=True)
    _plugin(_user_plugins(), "skill-plugin", skill="plugin-skill")
    probe = _server()
    skill = _plugin_skill_name(probe, _new(probe, root))
    save_session(messages=[{"role": "user", "content": "old"}], model="m", active_skills=[skill],
                 session_id="s-skill", project_root=root)

    if path == "session/load":
        server = _server()
        session_load.handle_session_load(server, {"sessionId": "s-skill", "cwd": str(root), "mcpServers": []})
        sid = "s-skill"
    else:
        server = _server(resume_directive=ResumeDirective(session_id="s-skill"))
        sid = _new(server, root)

    assert skill in _state(server, sid).agent.skill_manager.active_skills


def test_a_duck_typed_agent_gets_the_id_set(tmp_path):
    agent = FakeAgent()
    assert not hasattr(agent, "_adopt_session_id")
    server = _server()
    resp = session_new.handle_session_new(
        server, {"cwd": str(tmp_path), "mcpServers": []}, agent_factory=make_factory(agent))

    assert agent._session_id == resp["sessionId"]


def test_an_agent_whose_id_is_already_adopted_fails_the_session(tmp_path):
    from agentao.acp.server import JsonRpcHandlerError

    class Adopting(FakeAgent):
        def _adopt_session_id(self, session_id):
            raise RuntimeError("session id already adopted")

    server = _server()
    with pytest.raises((RuntimeError, JsonRpcHandlerError)):
        session_new.handle_session_new(
            server, {"cwd": str(tmp_path), "mcpServers": []}, agent_factory=make_factory(Adopting()))
    assert not server.sessions._sessions  # nothing registered


# ── 14: --plugin-dir and the #749 example ──────────────────────────────────


def test_plugin_dir_loads_that_plugin_in_every_session_without_trust(tmp_path, no_mcp):
    inline = _plugin(tmp_path / "inline", "inline-hooks")
    a = _project(tmp_path, "a", trusted=False)
    b = _project(tmp_path, "b", trusted=False)
    server = _server(plugin_dirs=[inline])

    sid_a, sid_b = _new(server, a), _new(server, b)

    assert _log(tmp_path / "inline", "inline-hooks") == [
        {"event": "SessionStart", "session_id": sid_a},
        {"event": "SessionStart", "session_id": sid_b},
    ]


def test_the_check_claims_example_registers_its_hooks_under_acp(tmp_path, no_mcp):
    example = Path(__file__).resolve().parents[1] / "examples" / "check-claims"
    root = _project(tmp_path, trusted=False)
    server = _server(plugin_dirs=[example])

    sid = _new(server, root)

    events = {r.event for r in _state(server, sid).plugin_load_report.hook_rules}
    assert {"UserPromptSubmit", "PostToolUse", "PostToolUseFailure", "Stop"} <= events


# ── 14: the CLI flags ──────────────────────────────────────────────────────


def _entry(monkeypatch, argv: List[str]) -> Dict[str, Any]:
    import agentao.cli as cli
    from agentao.cli.entrypoints import entrypoint

    seen: Dict[str, Any] = {}
    monkeypatch.setattr(cli, "run_acp_mode", lambda **kw: seen.update(kw))
    monkeypatch.setattr("sys.argv", ["agentao", *argv])
    entrypoint()
    return seen


def test_acp_forwards_no_plugins_and_plugin_dir(tmp_path, monkeypatch):
    assert _entry(monkeypatch, ["--acp"]) == {"resume": None}
    assert _entry(monkeypatch, ["--acp", "--no-plugins"]) == {"resume": None, "load_plugins": False}
    assert _entry(monkeypatch, ["--acp", "--plugin-dir", str(tmp_path)]) == {
        "resume": None, "plugin_dirs": [str(tmp_path.resolve())]}


@pytest.mark.parametrize("argv", [
    ["--no-plugins"],
    ["--acp", "--no-plugins", "--plugin-dir", "."],
    ["--acp", "--plugin-dir", "/no/such/dir"],
])
def test_bad_plugin_flags_exit_2(monkeypatch, capsys, argv):
    with pytest.raises(SystemExit) as exc:
        _entry(monkeypatch, argv)
    assert exc.value.code == 2


def test_the_light_path_forwards_the_flags_to_the_server(tmp_path, monkeypatch):
    from agentao.acp import __main__ as acp_main_module

    seen: Dict[str, Any] = {}

    class Capturing:
        def __init__(self, **kw):
            seen.update(kw)

        def register(self, *a, **kw):
            pass

        def run(self):
            pass

    monkeypatch.setattr(acp_main_module, "AcpServer", Capturing)
    monkeypatch.setattr(acp_main_module, "_ensure_acp_utf8_stdio", lambda: None)
    for name in ("initialize", "session_new", "session_prompt", "session_cancel", "session_load",
                 "session_set_model", "session_set_config_option", "agentao_set_model",
                 "session_set_mode", "session_list_models"):
        monkeypatch.setattr(getattr(acp_main_module, name), "register", lambda server: None)

    from agentao.cli import run_acp_mode
    run_acp_mode(load_plugins=False)
    assert seen["load_plugins"] is False and seen["plugin_dirs"] == ()
    run_acp_mode(plugin_dirs=[str(tmp_path)])
    assert seen["load_plugins"] is True and seen["plugin_dirs"] == (str(tmp_path),)
