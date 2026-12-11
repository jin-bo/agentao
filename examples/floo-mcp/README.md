# Floo MCP: build and run production web apps from Agentao

Wires an embedded Agentao to [Floo](https://getfloo.com), which builds
and runs production web apps for your agent: hosting, Postgres, auth,
scheduled jobs and storage, managed through its remote MCP server
(Streamable HTTP at `https://api.getfloo.com/mcp`). The server is
registered through the programmatic `MCPRegistry` slot
(`src/floo_mcp.py`), so no `.agentao/mcp.json` is read or written and
the host keeps control of the credential. Floo's tools register as
`mcp_floo_*` at construction.

## Run the smoke tests (offline, no API key)

```bash
cd examples/floo-mcp
uv sync --extra dev
PYTHONPATH=. uv run pytest tests/ -v
```

Agentao connects MCP servers eagerly at construction, so the tests
patch `McpClientManager` with a fake that captures the configs it was
handed: they assert the Floo URL, transport and auth header without
any network call.

## Use it for real

Set `FLOO_KEY` to your Floo API key (sent as
`Authorization: Bearer <key>`), or leave it unset and Agentao's OAuth
flow for remote MCP servers applies instead.

```python
from src.floo_mcp import make_agent

# FLOO_KEY read from the environment; pass a real LLM client to drive
# turns (the default fake client only proves the wiring).
agent = make_agent(".", llm_client=my_llm_client)
```

Prefer a config file? The same server in `.agentao/mcp.json` (the
file loader expands `${FLOO_KEY}` in headers):

```json
{ "mcpServers": { "floo": {
  "type": "http", "url": "https://api.getfloo.com/mcp",
  "headers": { "Authorization": "Bearer ${FLOO_KEY}" } } } }
```

See the [Floo MCP docs](https://getfloo.com/docs/guides/mcp).
