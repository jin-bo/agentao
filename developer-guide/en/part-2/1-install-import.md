# 2.1 Install & Import

> **What you'll learn**
> - Which install line matches your usage (extras matrix)
> - The two imports you'll always need
> - How lazy loading keeps `import agentao` cheap even with heavy deps

## Install

Pick the install line that matches your usage. Starting in 0.4.0,
`pip install agentao` ships an embedding-only core — CLI / web fetch /
Chinese tokenization are opt-in extras.

```bash
# Embedding host (`from agentao import Agentao`) — minimum closure
pip install 'agentao>=0.6.0'

# Need the web_fetch tool — adds beautifulsoup4 (web_search needs only a search key)
pip install 'agentao[web]>=0.6.0'

# CLI users only — adds rich/prompt-toolkit/readchar/pygments
pip install 'agentao[cli]>=0.6.0'

# Upgrading from 0.3.x and want zero behaviour change
pip install 'agentao[full]>=0.6.0'
```

Extras matrix is documented in [1.5 Requirements](/en/part-1/5-requirements).
0.3.x → 0.4.0 migration guide:
[`docs/migration/0.3.x-to-0.4.0.md`](https://github.com/jin-bo/agentao/blob/main/docs/migration/0.3.x-to-0.4.0.md).

## The two imports you always need

```python
from agentao import Agentao                  # main agent class
from agentao.transport import SdkTransport    # callback bridge; preferred for embedding
```

Those two lines are essentially the price of admission. Everything else is opt-in:

```python
from agentao.transport import (
    Transport,         # Protocol base (implement for a custom transport)
    AgentEvent,        # event object
    EventType,         # event enum
    NullTransport,     # silent transport (tests)
)

from agentao.permissions import PermissionEngine, PermissionMode
from agentao.host import CancellationToken, Tool, AsyncToolBase  # Tool / AsyncToolBase: custom tools (sync / async)
from agentao.cancellation import AgentCancelledError  # not exported from agentao.host
```

## Lazy loading

`agentao/__init__.py` uses **PEP 562 `__getattr__`** to defer heavy imports — `from agentao import Agentao` does not pull the OpenAI SDK, BeautifulSoup, filelock, rich, prompt_toolkit, readchar, click, pygments, starlette, or uvicorn.

What stays lazy now (load on first runtime use):

| Library | First triggered by |
|---|---|
| `openai` | `LLMClient(...)` construction (default LLM client only — hosts that inject `llm_client=` never load it) |
| `bs4` | `WebFetchTool.execute()` — note: post-0.4.0 the tool is skipped at registration if `bs4` is absent (the `[web]` extra is opt-in), so the model never sees a tool whose execute would fail. `WebSearchTool` needs only `httpx` (core) since 0.5.21, and registers when a search key resolves |
| `filelock` | `SkillRegistry.save()` (CLI / `agentao plugin install`) |
| `mcp` SDK (`McpClientManager`, `McpTool`) | first MCP server attach (`init_mcp` or hosts that pass `mcp_manager=`) |
| `rich`, `prompt_toolkit`, `readchar`, `click`, `pygments` | only loaded by `agentao/cli/*` — never on the embed path |

For embedders:

- `import agentao` is **cheap** — none of the above touch your import-time graph.
- Accessing `agentao.Agentao` triggers the agent module, which still avoids the deferred libs above.
- Hosts that pass their own `llm_client=` / `mcp_registry=` / file-system / shell never pay for the OpenAI SDK or the MCP SDK at all.
- `from agentao.memory import ...` stays standalone — no LLM stack loaded.
- The invariant is enforced by `tests/test_no_cli_deps_in_core.py` (AST walk; fails if a top-level import of a deferred module slips outside `agentao/cli/`) and `tests/test_import_cost.py` (`python -X importtime` subprocess; fails if any of the deferred names appear in the trace of `import agentao`).

You can treat Agentao as a "conditional dependency": import cost only when you actually use it.

```python
# Top of your FastAPI module
import agentao  # lightweight, no side effects

def get_agent():
    from agentao import Agentao  # agent module loads, but openai/bs4 do not
    return Agentao(...)
```

## Version check

```python
import agentao
print(agentao.__version__)   # "0.5.0"
```

In production, verify at startup:

```python
import agentao
from packaging.version import Version

MIN = Version("0.5.0")
if Version(agentao.__version__) < MIN:
    raise RuntimeError(f"Need agentao >= {MIN}, got {agentao.__version__}")
```

## Minimal embedding skeleton

```python
"""Bare-minimum embedding boilerplate."""
from pathlib import Path
from agentao import Agentao
from agentao.embedding import build_from_environment
from agentao.transport import SdkTransport

def make_agent(workdir: Path, on_token=None) -> Agentao:
    transport = SdkTransport(
        on_event=lambda ev: on_token(ev.data.get("chunk", ""))
                             if on_event_is_text(ev) else None,
    )
    # Credentials come from the env / .env. To pass them yourself, call
    # Agentao(api_key=..., base_url=..., model=..., working_directory=workdir, transport=transport).
    return build_from_environment(working_directory=workdir, transport=transport)

def on_event_is_text(ev) -> bool:
    return ev.type.name == "LLM_TEXT"
```

Parameter meanings are covered next.

## TL;DR

- `pip install 'agentao>=0.6.0'` is the embedding-only minimum — add `[web]` / `[cli]` / `[full]` etc. as needed.
- Two imports you'll always need: `from agentao import Agentao` + `from agentao.transport import SdkTransport`.
- `import agentao` is cheap — heavy libs (`openai`, `bs4`, `mcp`, `rich` …) are deferred to first runtime use.
- Pin in production: `agentao>=0.6.0,<0.7`.

::: info Version note
- **0.6.0** — Long-term memory is in Markdown files, not SQLite. The `save_memory` tool and `MemoryManager`'s long-term methods are gone, a bare `Agentao(...)` persists no memory without `memory_dir=`, and the `[i18n]` extra is empty. See [Hosts written for 0.5.x](/en/part-5/5-memory#hosts-written-for-0-5-x) and the [0.5.x → 0.6.x migration guide](https://github.com/jin-bo/agentao/blob/main/docs/migration/0.5.x-to-0.6.x.md).
- **0.5.0** — A removal release: `agentao.harness`, `agentao.session` and the eight callback kwargs on `Agentao(...)` are gone; `project_root` is required on `agentao.embedding.sessions`; everything after `max_tokens` is keyword-only. `anthropic>=1.6.0` joins `openai` as a core dependency (lazily imported; only the opt-in `api_format="anthropic-messages"` loads it). See the [0.4.x → 0.5.0 migration guide](https://github.com/jin-bo/agentao/blob/main/docs/migration/0.4.x-to-0.5.0.md).
- **0.4.0** — `pip install agentao` now ships embedding-only core; `[web]`, `[cli]`, `[i18n]`, etc. are opt-in extras. `[full]` reproduces the 0.3.x dependency closure. See [migration guide](https://github.com/jin-bo/agentao/blob/main/docs/migration/0.3.x-to-0.4.0.md).
- **0.3.4** — Lazy-import deferral expanded to cover the full opt-in surface (OpenAI SDK, BeautifulSoup, jieba, filelock, rich, prompt_toolkit, readchar, click, pygments, starlette, uvicorn). Invariant enforced by `tests/test_no_cli_deps_in_core.py` and `tests/test_import_cost.py`.
:::

→ [2.2 Constructor Reference](./2-constructor-reference)
