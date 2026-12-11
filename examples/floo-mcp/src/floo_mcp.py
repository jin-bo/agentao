"""Wire an embedded Agentao to the remote Floo MCP server.

Floo builds and runs production web apps for your agent: hosting,
Postgres, auth, scheduled jobs and storage, managed through MCP. This
example registers Floo's remote MCP server (Streamable HTTP at
``https://api.getfloo.com/mcp``) through the programmatic
``MCPRegistry`` slot, so no ``.agentao/mcp.json`` file is read or
written and the host keeps control of the credential.

Auth, in order:

1. ``FLOO_KEY`` in the environment (or ``api_key=``) is sent as
   ``Authorization: Bearer <key>``. The header is built here, in host
   code, because env-var expansion (``${VAR}`` in ``headers``) only
   runs on the file-loaded config path, not for registry-supplied
   configs.
2. With no key, no ``Authorization`` header is set, so Agentao's OAuth
   flow for remote MCP servers applies instead.

See https://getfloo.com/docs/guides/mcp for the Floo MCP docs.
"""

from __future__ import annotations

import os
from typing import Any, Dict, Optional
from unittest.mock import MagicMock

from agentao import Agentao

FLOO_MCP_URL = "https://api.getfloo.com/mcp"


def floo_server_config(api_key: Optional[str] = None) -> Dict[str, Any]:
    """Return the Agentao MCP server config for Floo.

    ``type: "http"`` selects Streamable HTTP explicitly (a bare ``url``
    already defaults to it). ``api_key`` falls back to ``FLOO_KEY``;
    when neither is set the config carries no ``Authorization`` header
    and Agentao falls back to OAuth.
    """
    key = api_key if api_key is not None else os.environ.get("FLOO_KEY")
    config: Dict[str, Any] = {"type": "http", "url": FLOO_MCP_URL}
    if key:
        config["headers"] = {"Authorization": f"Bearer {key}"}
    return config


class FlooMCPRegistry:
    """:class:`agentao.host.protocols.MCPRegistry` serving only Floo.

    ``list_servers()`` returns a fresh copy each call so Agentao (or a
    test) mutating the dict cannot leak back into the registry.
    """

    def __init__(self, *, api_key: Optional[str] = None) -> None:
        self._api_key = api_key
        self.calls = 0

    def list_servers(self) -> Dict[str, Dict[str, Any]]:
        self.calls += 1
        return {"floo": floo_server_config(self._api_key)}


def _fake_llm_client() -> MagicMock:
    """Mimic the ``LLMClient`` shape Agentao reads at construction.

    Lets the demo + smoke tests build a real ``Agentao`` with no LLM
    API key. Replace with a real client (or pass ``api_key=`` /
    ``base_url=`` / ``model=`` to ``Agentao``) to drive actual turns.
    """
    fake = MagicMock(name="FakeLLMClient")
    fake.logger = MagicMock(name="FakeLLMLogger")
    fake.model = "fake-model"
    fake.api_key = "fake-key"
    fake.base_url = "http://localhost:1"
    fake.temperature = 0.0
    fake.max_tokens = 256
    fake.total_prompt_tokens = 0
    fake.total_completion_tokens = 0
    return fake


def make_agent(
    working_directory,
    *,
    api_key: Optional[str] = None,
    llm_client: Optional[Any] = None,
) -> Agentao:
    """Construct an ``Agentao`` with the Floo MCP server registered.

    Construction connects to Floo and registers its tools (named
    ``mcp_floo_*``) for the model; a failed connection is logged and
    downgraded by Agentao, it does not abort construction. Pass a real
    ``llm_client`` to drive turns; the default fake client only proves
    the wiring.
    """
    return Agentao(
        working_directory=working_directory,
        llm_client=llm_client or _fake_llm_client(),
        mcp_registry=FlooMCPRegistry(api_key=api_key),
    )


__all__ = [
    "FLOO_MCP_URL",
    "FlooMCPRegistry",
    "floo_server_config",
    "make_agent",
]
