"""Smoke tests for the Floo MCP wiring: fully offline.

Agentao connects MCP servers eagerly at construction, so the agent
tests patch ``McpClientManager`` (the same seam the repo's own tests
use) with a fake that captures the configs it was handed. That proves
the registry is consulted and the Floo config reaches the manager,
without any network call or Floo key.

Contracts covered:
1. The config is Streamable HTTP (``type: "http"``) at Floo's URL.
2. ``FLOO_KEY`` / ``api_key=`` becomes a Bearer ``Authorization`` header.
3. No key means no header, leaving Agentao's OAuth flow in charge.
4. ``make_agent`` hands exactly that config to the MCP manager.
"""

from __future__ import annotations

from typing import Any, Dict

import pytest

from src.floo_mcp import (
    FLOO_MCP_URL,
    FlooMCPRegistry,
    floo_server_config,
    make_agent,
)


class _FakeManager:
    """Stand-in for ``McpClientManager``: captures configs, no network."""

    captured: Dict[str, Any] = {}

    def __init__(self, configs: Dict[str, Any]) -> None:
        _FakeManager.captured = configs
        self.clients: Dict[str, Any] = {}

    def connect_all(self) -> None:
        pass

    def disconnect_all(self) -> None:
        pass

    def get_all_tools(self):
        return []

    def get_client(self, name):
        return None


@pytest.fixture
def fake_manager(monkeypatch):
    _FakeManager.captured = {}
    monkeypatch.setattr(
        "agentao.tooling.mcp_tools.McpClientManager", _FakeManager
    )
    return _FakeManager


def test_config_is_streamable_http_at_floo(monkeypatch):
    monkeypatch.delenv("FLOO_KEY", raising=False)
    config = floo_server_config()
    assert config == {"type": "http", "url": "https://api.getfloo.com/mcp"}
    assert FLOO_MCP_URL == config["url"]


def test_api_key_sent_as_bearer(monkeypatch):
    monkeypatch.delenv("FLOO_KEY", raising=False)
    config = floo_server_config(api_key="test-key")
    assert config["headers"] == {"Authorization": "Bearer test-key"}


def test_floo_key_read_from_env(monkeypatch):
    monkeypatch.setenv("FLOO_KEY", "env-key")
    config = floo_server_config()
    assert config["headers"] == {"Authorization": "Bearer env-key"}


def test_no_key_leaves_oauth_in_charge(monkeypatch):
    monkeypatch.delenv("FLOO_KEY", raising=False)
    assert "headers" not in floo_server_config()


def test_registry_returns_fresh_copies(monkeypatch):
    monkeypatch.delenv("FLOO_KEY", raising=False)
    registry = FlooMCPRegistry(api_key="test-key")
    first = registry.list_servers()
    first["floo"]["url"] = "https://example.invalid"
    assert registry.list_servers()["floo"]["url"] == FLOO_MCP_URL
    assert registry.calls == 2


def test_make_agent_registers_floo_with_manager(tmp_path, fake_manager, monkeypatch):
    monkeypatch.setenv("FLOO_KEY", "env-key")
    agent = make_agent(tmp_path)
    try:
        assert fake_manager.captured == {
            "floo": {
                "type": "http",
                "url": "https://api.getfloo.com/mcp",
                "headers": {"Authorization": "Bearer env-key"},
            }
        }
        assert agent.mcp_manager is not None
    finally:
        agent.close()
