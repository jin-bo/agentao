"""``/mcp reconnect <server>``: manually reconnect one MCP server (#667).

The scenario the command exists for: a server failed to connect at REPL
startup, so its tools were never registered, and it has since recovered.
With ``"refresh_tools": true`` its tools load in the same session (tool
filters still applied); without it, the restart notice is shown, as after
``/mcp login``. Other servers' connections are not rebuilt.
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentao.mcp.client import McpClientManager, ServerStatus
from agentao.tools.base import ToolRegistry

from tests.support.changing_tools_mcp_server import changing_tools_server, methods, tool
from tests.support.tools import make_dummy_agent

pytestmark = pytest.mark.usefixtures("isolated_home", "isolated_skill_dirs")


def _gated_server(directory: Path, tools, resources=False, **config):
    """A changing-tools server that refuses to start while ``marks/down`` exists."""
    entry, marks = changing_tools_server(directory, tools, resources=resources, **config)
    server_script = entry["args"][0]
    wrapper = directory / "gated_server.py"
    wrapper.write_text(
        "import sys\n"
        "from pathlib import Path\n"
        f"if (Path({str(marks)!r}) / 'down').exists():\n"
        "    sys.exit(1)\n"
        f"sys.argv = [{server_script!r}] + sys.argv[1:]\n"
        f"exec(compile(Path({server_script!r}).read_text(), {server_script!r}, 'exec'))\n"
    )
    entry["args"] = [str(wrapper)] + entry["args"][1:]
    (marks / "down").touch()
    return entry, marks


def _run(cli, args: str) -> str:
    from agentao.cli._globals import console
    from agentao.cli.commands.mcp import handle_mcp_command

    with console.capture() as captured:
        handle_mcp_command(cli, args)
    return captured.get()


def _cli(agent):
    return SimpleNamespace(agent=agent)


def _mcp_names(agent, server: str):
    return sorted(n for n in agent.tools.tools if n.startswith(f"mcp_{server}_"))


def test_reconnect_after_startup_failure_loads_tools_with_refresh_tools(tmp_path):
    config_a, marks_a = _gated_server(
        tmp_path / "a", [tool("alpha"), tool("beta")],
        resources=True, refresh_tools=True,
    )
    config_b, marks_b = changing_tools_server(
        tmp_path / "b", [tool("gamma")], refresh_tools=True
    )
    agent = make_dummy_agent(
        tmp_path,
        extra_mcp_servers={"a": config_a, "b": config_b},
        disable_tools=["read_mcp_resource"],
    )
    try:
        # A failed at startup: no tools registered. B is fine.
        assert agent.mcp_manager.get_client("a").status is not ServerStatus.CONNECTED
        assert _mcp_names(agent, "a") == []
        assert _mcp_names(agent, "b") == ["mcp_b_change", "mcp_b_gamma"]
        b_methods_before = methods(marks_b)

        (marks_a / "down").unlink()  # A has recovered
        out = _run(_cli(agent), "reconnect a")

        assert "connected" in out
        assert "Restart agentao" not in out
        # A's tools are usable now; the disable_tools filter still applies
        # to the resource tools its late arrival registers.
        assert _mcp_names(agent, "a") == ["mcp_a_alpha", "mcp_a_beta", "mcp_a_change"]
        assert "list_mcp_resources" in agent.tools.tools
        assert "read_mcp_resource" not in agent.tools.tools
        assert agent.tools.origin("mcp_a_alpha") == "mcp"
        # B's connection was not rebuilt.
        assert methods(marks_b) == b_methods_before
        assert agent.mcp_manager.get_client("b").status is ServerStatus.CONNECTED
    finally:
        agent.close()


def test_reconnect_refreshes_registered_tools_with_refresh_tools(tmp_path):
    import json

    config, marks = changing_tools_server(
        tmp_path / "a", [tool("alpha")], refresh_tools=True
    )
    agent = make_dummy_agent(tmp_path, extra_mcp_servers={"a": config})
    try:
        assert _mcp_names(agent, "a") == ["mcp_a_alpha", "mcp_a_change"]
        # Server restarted with a different tool set.
        (marks / "tools.json").write_text(
            json.dumps([tool("change"), tool("delta")])
        )
        out = _run(_cli(agent), "reconnect a")
        assert "connected" in out
        assert "Restart agentao" not in out
        # Registry holds the new set right away, not at next request.
        assert _mcp_names(agent, "a") == ["mcp_a_change", "mcp_a_delta"]
    finally:
        agent.close()


def test_reconnect_without_refresh_tools_asks_for_a_restart(tmp_path):
    config_a, marks_a = _gated_server(tmp_path / "a", [tool("alpha")])
    agent = make_dummy_agent(tmp_path, extra_mcp_servers={"a": config_a})
    try:
        assert _mcp_names(agent, "a") == []
        (marks_a / "down").unlink()
        out = _run(_cli(agent), "reconnect a")
        assert "connected" in out
        assert "Restart agentao to load the tools of 'a'." in out
        assert _mcp_names(agent, "a") == []
    finally:
        agent.close()


def test_reconnect_of_a_still_failing_server_reports_the_error(tmp_path):
    config_a, _marks_a = _gated_server(tmp_path / "a", [tool("alpha")], refresh_tools=True)
    agent = make_dummy_agent(tmp_path, extra_mcp_servers={"a": config_a})
    try:
        out = _run(_cli(agent), "reconnect a")  # still down
        assert "failed" in out
        assert agent.mcp_manager.get_client("a").status is ServerStatus.ERROR
        assert _mcp_names(agent, "a") == []
    finally:
        agent.close()


def test_manager_reconnect_unknown_server_is_an_error(tmp_path):
    manager = McpClientManager({"a": {"command": sys.executable, "args": ["-c", "pass"]}})
    try:
        with pytest.raises(RuntimeError, match="not found"):
            manager.reconnect("nope")
    finally:
        manager.disconnect_all()


@pytest.mark.parametrize(
    ("config_overrides", "expected_stale"),
    [
        ({"refresh_tools": True}, True),
        ({}, False),
    ],
)
def test_manager_reconnect_connects_a_configured_server_never_connected(
    tmp_path, config_overrides, expected_stale
):
    config, _marks = changing_tools_server(
        tmp_path / "a", [tool("alpha")], **config_overrides
    )
    manager = McpClientManager({"a": config})
    try:
        assert manager.get_client("a") is None
        assert manager.reconnect("a") is ServerStatus.CONNECTED
        assert [t.name for t in manager.get_client("a").tools] == ["change", "alpha"]
        # Only servers that opted into refresh are marked stale.
        assert manager.get_client("a").tools_stale is expected_stale
    finally:
        manager.disconnect_all()


class _StubClient:
    def __init__(self, status, error_message=None):
        self.status = status
        self.error_message = error_message
        self.tools = []
        self.refresh_tools_requested = False


class _StubManager:
    def __init__(self, client):
        self.server_configs = {"svr": {}}
        self._client = client

    def get_client(self, name):
        return self._client if name == "svr" else None

    def reconnect(self, name):
        if name != "svr":
            raise RuntimeError(f"MCP server '{name}' not found")
        return self._client.status


def _stub_cli(client):
    return SimpleNamespace(agent=SimpleNamespace(
        mcp_manager=_StubManager(client), tools=ToolRegistry(),
    ))


def test_reconnect_unknown_name_and_usage():
    cli = _stub_cli(_StubClient(ServerStatus.CONNECTED))
    assert "not found" in _run(cli, "reconnect nope")
    assert "Usage: /mcp reconnect <name>" in _run(cli, "reconnect")
    assert "Usage: /mcp reconnect <name>" in _run(cli, "reconnect a b")


def test_reconnect_needing_auth_points_at_login():
    cli = _stub_cli(_StubClient(ServerStatus.NEEDS_AUTH, "login required"))
    out = _run(cli, "reconnect svr")
    assert "/mcp login svr" in out


def test_reconnect_failure_diagnostic_is_redacted():
    secret = "abcdefghijklmnopqrstuvwx"
    cli = _stub_cli(_StubClient(
        ServerStatus.ERROR, f"boom Authorization: Bearer {secret}"
    ))
    out = _run(cli, "reconnect svr")
    assert "failed" in out
    assert secret not in out
