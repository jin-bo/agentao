# Appendix E · Migrating from LangChain / AutoGen / CrewAI

If you've already built agents with another framework, the mental model of Agentao will feel familiar in most places and different in a few load-bearing ones. This appendix is the concordance.

## E.1 One-page mental-model map

| Concept | LangChain | AutoGen | CrewAI | Agentao |
|---------|-----------|---------|--------|---------|
| Agent unit | `AgentExecutor` (+ chain / graph) | `ConversableAgent` | `Agent` role | `Agentao` instance |
| Tool | `BaseTool` | function with docstring | `tool` decorator | `Tool` ABC |
| Multi-agent | LangGraph | `GroupChat` | `Crew` | spawn another `Agentao` or use ACP reverse call |
| Memory | `ConversationBufferMemory` / vector stores | `memory` on agent | `memory` on agent | Markdown memory files (project + user) and session summaries |
| Streaming | callbacks / LCEL `astream` | `register_hook` | event hooks | `agent.astream()` for text; `Transport` + `AgentEvent` for everything else |
| Tool approval | HITL via `interrupt` | `a_human_input_mode` | `human_input=True` | `Transport.confirm_tool` |
| External model context | MCP adapter | function calling | n/a | first-class MCP (stdio + Streamable HTTP + SSE) |
| Host-proc isolation | n/a (in-proc) | n/a (in-proc) | n/a (in-proc) | **ACP** (subprocess) |

## E.2 From LangChain

### What's the same

- **Tools** — the boilerplate is almost identical. LangChain's `BaseTool.name/description/args_schema/_run` maps 1-to-1 to Agentao's `Tool.name/description/parameters/execute`.
- **Streaming via callbacks** — LangChain's callback handlers and Agentao's `Transport.emit(AgentEvent)` serve the same purpose.
- **Prompt composition** — system-prompt blocks in LangChain become Agentao's `AGENTAO.md` + skills.

### What's different

- **No LCEL / graph** — Agentao is a single execution loop, not a composable pipeline. If you were building a DAG of chains, collapse it into one system prompt + tools. Branching logic belongs in the LLM, not the framework.
- **No retrievers-as-tools glue** — write a thin custom tool that wraps your existing retriever's `.get_relevant_documents()` call.
- **Memory is not a vector store**: Agentao memory is two short Markdown files shown in the prompt. If you relied on vector recall, keep your vector DB; expose it as an MCP server or custom tool and let the LLM call it.
- **Agents run forever by default** — LangChain has `max_iterations`; Agentao has it too (`max_iterations=` on `chat()`) but defaults to 100. Turn it down for cost control.

### Migration recipe

1. Port tools first. `_run(self, **kw)` → `execute(self, **kw)`; `args_schema` Pydantic → `parameters` JSON Schema (or generate it with `pydantic.TypeAdapter`).
2. Move prompt text to `AGENTAO.md` + skill files. Any per-request dynamic context stays in the user message.
3. Replace `AgentExecutor(..., memory=ConversationBufferMemory())` with `Agentao(...)`; history lives in `agent.messages` automatically.
4. Wire streaming: LCEL `astream` → `agent.astream()` for the answer text (deltas for display, the final `TurnOutcome` is the answer — see [4.4](/en/part-4/4-streaming-ui)); other callback handlers → a `SdkTransport(on_event=…)`.
5. For RAG, expose your vector store as an MCP server or a `Tool` subclass.

## E.3 From AutoGen

### What's the same

- **Conversational loop** — AutoGen's "agent talks, tool is called, result returns" matches Agentao's inner loop.
- **Async-friendly** — both run inside an event loop. In Agentao, use `await agent.arun()` or `agent.astream()`.

### What's different

- **No `GroupChat`** — AutoGen's strength is multi-agent orchestration. Agentao supports sub-agents (one `Agentao` spawning another, or ACP reverse-calling a different server), but there's no built-in "group chat manager". For multi-role conversations, model them as skills + one agent, or wire your own coordinator.
- **One internal message format** — Agentao keeps history and tool calls as OpenAI-style messages on every provider. On the wire it speaks `openai-completions` (the default), `anthropic-messages` or `openai-responses`, chosen by `api_format`, so a provider needs one of those three, not the OpenAI format specifically ([2.2](/en/part-2/2-constructor-reference)).
- **Human-in-the-loop** — AutoGen's `human_input_mode` parameter ≈ `Transport.confirm_tool` + `Transport.ask_user`.
- **No `UserProxyAgent`** — the user sits outside the loop, communicating through `chat()` calls. Host code is the "user proxy".

### Migration recipe

1. Identify the single "most autonomous" AutoGen agent — that's your `Agentao`.
2. Collapse other `ConversableAgent`s into either tools (if stateless) or skills (if they shape behavior).
3. `GroupChat` managers become your host-side code (FastAPI endpoint, scheduler loop) that decides when to call `agent.chat()`.
4. Port `register_function` calls to `Tool` subclasses.

## E.4 From CrewAI

### What's the same

- **Role / goal / backstory framing** — CrewAI's per-agent `role` + `goal` + `backstory` → Agentao's `AGENTAO.md` + activated skills.
- **Tools as discrete units** — CrewAI `@tool` ≈ Agentao `Tool` subclass.

### What's different

- **No `Crew` orchestrator** — CrewAI's explicit `tasks` / `process` pipeline is the opposite of Agentao's style. In Agentao, the LLM decides what to do next based on tools + skills + user message. Multi-step workflows live in the prompt or in a host-side loop, not in framework config.
- **Hierarchical vs flat** — CrewAI `Process.hierarchical` / `sequential` become either one super-agent + skills or host-side orchestration.
- **No manager agent abstraction** — if you had one, reshape it into host code that calls `agent.chat()` multiple times with different prompts.

### Migration recipe

1. Pick the most useful CrewAI agent — port it first with its tools.
2. For `Process.sequential`: write a host-side function that calls `agent.chat("step 1 …")`, inspects output, then `agent.chat("step 2 …")`.
3. For `Process.hierarchical`: the manager becomes host code; worker agents become either additional `Agentao` instances (isolated) or skills (if they just change tone/approach).
4. Port tools.
5. Replace `memory=True` with `memory_dir=` (see [5.5](/en/part-5/5-memory)).

## E.5 Decision matrix — when to move

You might **not** want to migrate if:

- You rely heavily on LangGraph DAGs (stay on LC) or AutoGen group chats (stay on AG)
- Your RAG pipeline is deep and you don't want to wrap it as MCP
- You need Python in-proc only, cross-language isn't a goal, and you already have ops maturity on the other framework

You probably **want** to migrate if:

- You need embeddable (Python SDK + ACP for non-Python hosts)
- You need rigorous sandbox + permissions (see [Part 6](/en/part-6/))
- You need first-class MCP and a small, reviewable core
- You want deterministic lifecycle (`chat()` → `close()`) rather than long-lived chains

## E.6 Patterns that translate cleanly

| Pattern | LC / AG / CrewAI | Agentao |
|---------|------------------|---------|
| "Tool that calls our API" | BaseTool | `Tool` subclass |
| "Inject company policy into prompt" | system message | `AGENTAO.md` |
| "Task-specific behavior profile" | system prompt branch | Skill (activate on demand) |
| "Human must approve writes" | HITL callback | `Transport.confirm_tool` |
| "Per-user conversation memory" | `ConversationBufferMemory` keyed by user | Per-user `messages` for the conversation; per-user `memory_dir=` for long-term memory |
| "RAG over docs" | retriever tool | MCP filesystem / custom retriever tool |
| "Cancel a running turn" | LCEL abort / AG cancel | `CancellationToken` |

## E.7 Headless runtime — `nonInteractivePolicy` shape change (Week 3)

The pre-Week-3 bare-string form of `nonInteractivePolicy` is no longer accepted. `AcpClientConfig.from_dict` / `load_acp_client_config` raise `AcpConfigError` **at config-load time** — the failure cannot slip through to `send_prompt`.

Before:

```json
{
  "servers": {
    "my-server": {
      "command": "…",
      "args": [],
      "env": {},
      "cwd": ".",
      "nonInteractivePolicy": "reject_all"
    }
  }
}
```

After:

```json
{
  "servers": {
    "my-server": {
      "command": "…",
      "args": [],
      "env": {},
      "cwd": ".",
      "nonInteractivePolicy": { "mode": "reject_all" }
    }
  }
}
```

Notes:

- Drop `nonInteractivePolicy` entirely to accept the default `{"mode": "reject_all"}`.
- For a single-call override, don't touch the config — use the `interaction_policy=` kwarg on `ACPManager.send_prompt` / `ACPManager.prompt_once`. See [3.4 Reverse ACP calls](/en/part-3/4-reverse-acp-call).
- There is no silent upgrade. If you need to roll old configs through automation, parse each one with `AcpClientConfig.from_dict` in a dry-run, catch `AcpConfigError`, and rewrite the flagged servers explicitly.

## E.8 Common pitfalls when migrating

1. **Over-abstracting** — you don't need a DAG. Trust the LLM + tools.
2. **Under-trusting tool descriptions** — Agentao has no chain-of-thought scaffold; the tool description and AGENTAO.md *are* the behavior plan. Make them rich.
3. **Sharing memory across tenants** — the factory's default `user.md` is one file for the whole account, for single-user setups only. Give each tenant its own `memory_dir=` or `memory_manager=` (see [6.4](/en/part-6/4-multi-tenant-fs)).
4. **Leaving confirmations off** — other frameworks often default to "ask everything". Agentao lets you allow-list; use it, but only after you've audited the tool's blast radius.

## E.9 Migrating from 0.2.x to 0.3.0

`working_directory=` is now a required keyword argument. The `DeprecationWarning` emitted by 0.2.16 when the argument was omitted has been replaced by a `TypeError` raised at construction time — there is no longer a `Path.cwd()` lazy fallback.

The full upgrade path from 0.2.15 through 0.3.3, including the `MemoryManager` store change and the 0.3.1 host contract, is in [`docs/migration/0.2.15-to-0.3.3.md`](https://github.com/jin-bo/agentao/blob/main/docs/migration/0.2.15-to-0.3.3.md).

### Recipe 1 — Pass an explicit `Path` (simplest)

```python
from pathlib import Path
from agentao import Agentao

agent = Agentao(working_directory=Path("/srv/agent-workdir"), ...)
```

This is the right fix for the vast majority of call sites. Resolve the path before passing it so the frozen value is always absolute.

### Recipe 2 — Use `build_from_environment()` for CLI-style auto-discovery

```python
from pathlib import Path
from agentao.embedding import build_from_environment

agent = build_from_environment(working_directory=Path("/srv/agent-workdir"))
```

`build_from_environment` reads `.env`, discovers `.agentao/` config files, and wires the full CLI-equivalent defaults (memory files under `~/.agentao/memory/`, MCP file config, sandbox, replay). Pass `working_directory=` explicitly; if omitted, the factory falls back to `Path.cwd()` — acceptable for CLI entry points, not for embedded hosts.

### Recipe 3 — Tests that exercised the legacy lazy-cwd default

In 0.2.x, tests that intentionally called `Agentao()` without `working_directory=` suppressed the warning with:

```python
import warnings

with warnings.catch_warnings():
    warnings.simplefilter("ignore", DeprecationWarning)
    agent = Agentao(...)   # legacy lazy-cwd
```

In 0.3.0, the same call raises `TypeError`. Update those tests to either:

- Pass `working_directory=tmp_path` (the standard fix — this is what `tests/test_per_session_cwd.py::_make_agent` does in the current test suite).
- Assert the hard break with `pytest.raises(TypeError)` if the test is specifically verifying that the no-args form is rejected.

### Local check

```bash
pytest -W error::DeprecationWarning tests/
```

This turns every `DeprecationWarning` into a test failure, surfacing any remaining call sites that still emit the 0.2.x warning before they silently break in 0.3.0.

## E.10 ACP client — internal names move to submodules

The embedding contract of `agentao.acp_client` is the set in [3.4 Supported imports](/en/part-3/4-reverse-acp-call#supported-imports). The package root still re-exports the names below for older code, but they are implementation details. Import them from their submodule:

| Before | After |
|--------|-------|
| `from agentao.acp_client import ACPClient` | `from agentao.acp_client.client import ACPClient` |
| `from agentao.acp_client import ACPProcessHandle` | `from agentao.acp_client.process import ACPProcessHandle` |
| `from agentao.acp_client import AcpConnectionInfo` | `from agentao.acp_client.client import AcpConnectionInfo` |
| `from agentao.acp_client import Inbox, InboxMessage, MessageKind` | `from agentao.acp_client.inbox import ...` |
| `from agentao.acp_client import InteractionKind, InteractionRegistry, PendingInteraction` | `from agentao.acp_client.interaction import ...` |
| `from agentao.acp_client import AcpExplicitRoute, detect_explicit_route` | `from agentao.acp_client.router import ...` |

The submodule paths are supported for Agentao's own CLI code. They are not part of the embedding contract, so treat them as best-effort.

## E.11 ACP client — `get_status()` returns `ServerStatus`

`ACPManager.get_status()` used to return `list[dict]` with the keys `name`, `state`, `pid`, `last_error`, `last_activity`, `description`, `inbox_pending`, `interactions_pending` and `stderr_lines`. It now returns `list[ServerStatus]`, a frozen dataclass (field meanings in [3.4 Status fields](/en/part-3/4-reverse-acp-call#status-fields)). There is no dict alias and no side channel.

| Old access | New access |
|------------|------------|
| `s["name"]` | `s.server` |
| `s["state"]` | `s.state` |
| `s["pid"]` | `s.pid` |
| `s["last_error"]` | `s.last_error` |
| `s["last_activity"]` | `mgr.get_handle(s.server).info.last_activity` |
| `s["description"]` | `mgr.get_handle(s.server).config.description` |
| `s["inbox_pending"]` | `s.inbox_pending` (this server's messages) or `mgr.inbox.pending_count` (all servers) |
| `s["interactions_pending"]` | `s.interaction_pending` (singular) |
| `s["stderr_lines"]` | `len(mgr.get_server_logs(s.server, n=200))` |

---

End of appendix.
