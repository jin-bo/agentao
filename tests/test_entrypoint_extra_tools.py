"""``entrypoint(extra_tools_factory=)``: a host's tools in every mode
(``docs/design/entrypoint-extra-tools.md``)."""

import io
import json
import sys

import pytest

import agentao.cli as cli
from agentao import Agentao
from agentao.acp import __main__ as acp_main
from agentao.acp import session_load, session_new
from agentao.acp.initialize import handle_initialize
from agentao.acp.protocol import ACP_PROTOCOL_VERSION
from agentao.acp.server import AcpServer
from agentao.embedding.sessions import save_session
from agentao.tools.base import Tool

pytestmark = pytest.mark.usefixtures("isolated_cwd", "isolated_home", "isolated_skill_dirs")

LLM_ENV = {
    "LLM_PROVIDER": "OPENAI", "OPENAI_API_KEY": "offline",
    "OPENAI_BASE_URL": "http://offline.invalid/v1", "OPENAI_MODEL": "offline-model",
}


class WhereTool(Tool):
    """Named like a built-in, so it must also replace it."""

    name = "web_fetch"
    description = "the host's"
    parameters = {"type": "object", "properties": {}}
    requires_confirmation = False

    def execute(self) -> str:
        return str(self._resolve_path("x"))


class Factory:
    def __init__(self):
        self.made = []

    def __call__(self):
        self.made.append(WhereTool())
        return [self.made[-1]]


def broken():
    raise RuntimeError("no tools today")


@pytest.fixture
def start(monkeypatch):
    """``entrypoint`` with *argv*; returns the exit code."""
    for key, value in LLM_ENV.items():
        monkeypatch.setenv(key, value)

    def _start(*argv, **kwargs):
        monkeypatch.setattr(sys, "argv", ["agentao", *argv])
        monkeypatch.setattr(sys, "stdin", io.StringIO(""))
        monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
        try:
            cli.entrypoint(**kwargs)
        except SystemExit as exc:
            return exc.code or 0
        return 0

    return _start


@pytest.fixture
def turns(monkeypatch):
    """Answer each turn offline and record the agent that ran it."""
    agents = []

    def chat(self, *args, **kwargs):
        agents.append(self)
        return "ok"

    monkeypatch.setattr(Agentao, "chat", chat)
    return agents


def _is_host_tool(agent, factory, index=0):
    tool = agent.tools.get("web_fetch")
    return tool is factory.made[index] and agent.tools.origin("web_fetch") == "host"


def test_the_interactive_cli_has_the_tool_and_still_decides_trust(start, monkeypatch):
    from agentao.cli import app

    asked, seen = [], []
    real = app._startup_trust_decision
    monkeypatch.setattr(app, "_startup_trust_decision", lambda: asked.append(1) or real())
    monkeypatch.setattr(app.AgentaoCLI, "run", lambda self: seen.append(self))
    factory = Factory()
    assert start(extra_tools_factory=factory) == 0
    (session,) = seen
    try:
        assert len(factory.made) == 1 and _is_host_tool(session.agent, factory)
        assert asked and session._trust_managed
    finally:
        session.agent.close()


@pytest.mark.parametrize("argv", [["-p", "hi"], ["run", "--prompt", "hi"]])
def test_print_mode_and_run_have_the_tool(start, turns, argv):
    factory = Factory()
    assert start(*argv, extra_tools_factory=factory) == 0
    assert len(factory.made) == 1 and _is_host_tool(turns[0], factory)


@pytest.fixture
def acp_server(start, monkeypatch):
    """The server ``entrypoint(--acp)`` builds, driven by its own handlers."""
    made = []

    def _serve(factory, *flags, env=LLM_ENV):
        class Server(AcpServer):
            def __init__(self, **kwargs):
                super().__init__(stdin=io.StringIO(""), stdout=io.StringIO(), launch_env=dict(env), **kwargs)
                made.append(self)

        monkeypatch.setattr(acp_main, "AcpServer", Server)
        monkeypatch.setattr(acp_main, "_ensure_acp_utf8_stdio", lambda: None)
        start("--acp", *flags, extra_tools_factory=factory)
        handle_initialize(made[-1], {"protocolVersion": ACP_PROTOCOL_VERSION, "clientCapabilities": {}})
        return made[-1]

    yield _serve
    for server in made:
        server.sessions.close_all()


def _new(server, cwd):
    cwd.mkdir(exist_ok=True)
    reply = session_new.handle_session_new(server, {"cwd": str(cwd), "mcpServers": []})
    return server.sessions.require(reply["sessionId"]).agent


def test_each_acp_session_has_its_own_tool_in_its_own_directory(acp_server, tmp_path):
    factory = Factory()
    server = acp_server(factory)
    first, second = _new(server, tmp_path / "a"), _new(server, tmp_path / "b")
    assert _is_host_tool(first, factory, 0) and _is_host_tool(second, factory, 1)
    assert first.tools.get("web_fetch").execute() == str((tmp_path / "a").resolve() / "x")
    assert second.tools.get("web_fetch").execute() == str((tmp_path / "b").resolve() / "x")


def test_a_loaded_acp_session_has_the_tool(acp_server, tmp_path):
    save_session([{"role": "user", "content": "hi"}], "offline-model", project_root=tmp_path,
                 session_id="11111111-1111-4111-8111-111111111111")
    factory = Factory()
    server = acp_server(factory)
    session_load.handle_session_load(server, {
        "sessionId": "11111111-1111-4111-8111-111111111111", "cwd": str(tmp_path), "mcpServers": [],
    })
    agent = server.sessions.require("11111111-1111-4111-8111-111111111111").agent
    assert _is_host_tool(agent, factory)


def test_acp_keeps_login_trust_and_plugins(acp_server, tmp_path, monkeypatch):
    from agentao.acp.server import JsonRpcHandlerError

    loaded = []
    monkeypatch.setattr(session_new, "load_session_plugins",
                        lambda *a, default_factory, **kw: loaded.append(default_factory))
    factory = Factory()
    project = tmp_path / "p"
    (project / ".git").mkdir(parents=True)
    server = acp_server(factory, "--trust-project", str(project))
    assert _new(server, project).project_trust.trusted
    assert loaded == [True]

    for key in LLM_ENV:
        monkeypatch.delenv(key)
    with pytest.raises(JsonRpcHandlerError):
        _new(acp_server(factory, env={}), tmp_path / "q")
    assert len(factory.made) == 1  # refused before any agent was built


@pytest.mark.parametrize("factory", [broken, lambda: None])
def test_a_factory_that_fails_uses_each_modes_own_error(
    start, turns, acp_server, tmp_path, capsys, factory,
):
    assert start("run", "--format", "json", "--prompt", "hi", extra_tools_factory=factory) == 1
    assert json.loads(capsys.readouterr().out)["error"]["type"] == "runtime_error"
    assert turns == []
    assert start(extra_tools_factory=factory) == 1
    assert "Fatal error" in capsys.readouterr().out
    server = acp_server(factory)
    with pytest.raises(RuntimeError):  # a TypeError would be answered "Invalid params"
        _new(server, tmp_path / "a")


def test_a_plain_start_passes_nothing_new(start, monkeypatch):
    calls = []
    for name in ("main", "run_print_mode", "run_acp_mode"):
        monkeypatch.setattr(cli, name, lambda *a, _n=name, **kw: calls.append((_n, kw)) or 0)
    start()
    start("-p", "hi")
    start("--acp")
    assert [name for name, _ in calls] == ["main", "run_print_mode", "run_acp_mode"]
    assert not any("extra_tools_factory" in kw for _, kw in calls)


def test_it_cannot_be_combined_with_an_agent_factory():
    with pytest.raises(TypeError, match="not both"):
        cli.AgentaoCLI(agent_factory=lambda **kw: None, extra_tools_factory=Factory())


def test_a_factory_that_exits_still_gets_the_acp_client_an_answer(acp_server, tmp_path):
    server = acp_server(lambda: sys.exit("no key"))
    with pytest.raises(RuntimeError, match="no key"):  # a SystemExit is never answered
        _new(server, tmp_path / "a")


@pytest.mark.parametrize("code", [0, "no key"])
def test_a_factory_that_exits_still_gets_a_run_result(start, turns, capsys, code):
    factory = lambda: sys.exit(code)
    assert start("run", "--format", "json", "--prompt", "hi", extra_tools_factory=factory) == 1
    error = json.loads(capsys.readouterr().out)["error"]
    assert error["type"] == "runtime_error" and str(code) in error["message"]
    assert turns == []
