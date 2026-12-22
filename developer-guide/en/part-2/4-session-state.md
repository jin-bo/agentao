# 2.4 Session State & Persistence

> **What you'll learn**
> - The four state buckets every `Agentao` instance carries
> - Which parts must be persisted to survive a process restart
> - Three deployment patterns (long-pool / rebuild-per-request / hybrid) and how to pick

A running `Agentao` instance carries a lot more than the last assistant message. Knowing **exactly what lives on the instance and where** is the difference between "users keep their context when the pod restarts" and "every restart throws away the conversation."

This section is the reference for three questions:

1. What state does an `Agentao` instance hold?
2. Which parts must the host persist to survive a restart?
3. How do you restore that state cleanly?

## 2.4.1 The four state buckets

Every `Agentao` instance has four independent storage areas — they are **not** the same thing and must be treated separately when you persist.

| Bucket | Lives on | Survives `close()`? | Who owns durability |
|--------|----------|---------------------|----------------------|
| **Conversation messages** | `agent.messages` (in-memory list) | ❌ no | Host |
| **Long-term memory** | Markdown files under `~/.agentao/memory/` with the factory, under `memory_dir=` with your own root; off for a bare `Agentao(...)` | ✅ yes, when on | Agentao |
| **Session summaries** | `build_from_environment()`: the project's `~/.agentao/memory/projects/*.sessions.jsonl`. Bare `Agentao(...)`: in memory. An injected `memory_manager=`: its own store | ✅ with the factory; ❌ bare | Agentao |
| **Skill activation** | `agent.skill_manager.active_skills` (in-memory dict) | ❌ no | Host (re-activate on restore) |

Rule of thumb: **if it lives in a memory file, Agentao handles it; if it lives in a Python list or dict, your host must persist it.**

## 2.4.2 `agent.messages` — the turn-by-turn log

The core conversation state. List of OpenAI-style message dicts:

```python
agent.messages = [
    {"role": "user", "content": "hello"},
    {"role": "assistant", "content": "Hi! How can I help?"},
    {"role": "user", "content": "run git status"},
    {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": "call_abc123",
                "type": "function",
                "function": {
                    "name": "run_shell_command",
                    "arguments": '{"command":"git status"}',
                },
            }
        ],
    },
    {"role": "tool", "tool_call_id": "call_abc123", "content": "On branch main…"},
    {"role": "assistant", "content": "You're on main with a clean tree."},
]
```

### What is NOT in `agent.messages`

- The system prompt — rebuilt on every `chat()` call from `AGENTAO.md` + skill catalog + the memory block. Do not persist it.
- Tool schemas — rebuilt from the tool registry on every call.
- The user's working directory — set at construction, immutable after.

### Rules for persistence

1. **Keep pairs together**: an `assistant` message with `tool_calls` and the matching `{role: "tool", tool_call_id: ...}` result **must both be stored or both be dropped**. Persisting one without the other breaks the OpenAI tool-call schema and the next `chat()` will error.
2. **Serialize as JSON**: every entry is already a plain dict. `json.dumps(agent.messages)` is safe.
3. **Skip nothing**: don't filter out tool messages just because they're noisy. The LLM needs them to understand what it already did.

## 2.4.3 Persist + restore recipe

Minimal pattern — one column per session, store the whole message list as JSON:

```python
import json
from pathlib import Path
from agentao import Agentao
from agentao.embedding.sessions import restore_agent_skills

def save_session(agent: Agentao, session_id: str, db) -> None:
    """Call after every chat() turn."""
    db.upsert(
        session_id,
        {
            "messages": json.dumps(agent.messages),
            "active_skills": list(agent.skill_manager.get_active_skills().keys()),
            "working_directory": str(agent.working_directory),
            "model": agent.get_current_model(),
        },
    )

def load_session(session_id: str, db) -> Agentao:
    """Call on host startup or request arrival."""
    row = db.get(session_id)
    if row is None:
        raise KeyError(session_id)

    agent = Agentao(
        working_directory=Path(row["working_directory"]),
        model=row["model"],
    )

    # Replay messages — add_message does NOT trigger the LLM.
    for msg in json.loads(row["messages"]):
        agent.messages.append(msg)  # or: agent.add_message(msg["role"], msg["content"])

    # Re-activate skills through Agentao's helper, not a loop over
    # ``skill_manager.activate_skill``. The helper narrows a hand-edited list,
    # reads an "Error: ..." answer back as a refusal, and handles MCP skills:
    # it never re-activates one (its approval was for the old session),
    # withholds their content from the restored messages, and turns the
    # MCP Skills gates back on. A direct ``activate_skill`` call does none of
    # that, and activates an MCP skill without asking anyone.
    restored, skipped = restore_agent_skills(agent, row["active_skills"])

    return agent
```

### Why append directly to `agent.messages`?

`add_message(role, content)` is the public helper — but it only handles plain text messages. For entries containing `tool_calls` or a `tool_call_id`, writing to `agent.messages` directly preserves the full structure. Both paths are supported.

## 2.4.4 Memory restores itself

You do **not** need to persist memory. With `memory_dir=` (or the factory's default), Agentao reads it back from the files at the next start.

```python
agent = Agentao(
    working_directory=Path("/app/users/alice"),
    memory_dir=Path("/app/users/alice/memory"),
)
# user.md, the project file and earlier sessions' summaries are in the prompt.
```

Keep both paths stable across restarts for the same tenant: the project file is named after the project root. For tenants, see [multi-tenant isolation](/en/part-6/4-multi-tenant-fs).

## 2.4.5 Session summaries — don't manage them

When the context window fills, Agentao's compaction pipeline writes a `[Conversation Summary]` block into `agent.messages` and stores the same summary in the session summary store (see [5.5 Memory](/en/part-5/5-memory#session-summaries)). This is transparent:

- Compacted messages stay in `agent.messages`, so your persisted JSON still round-trips cleanly
- On restart, you don't need to rehydrate the summaries separately — the summary block is already inside `messages`

**Don't read or write the summary file from host code.** It's internal plumbing for the compaction pipeline, not an integration API.

## 2.4.6 Restoring into an ACP server

If you chose the ACP path, use `session/load` instead — the SDK recipe above does not apply. The host sends previously captured `{role, content}` pairs over the wire:

```json
{
  "jsonrpc": "2.0",
  "id": 5,
  "method": "session/load",
  "params": {
    "sessionId": "sess-restored",
    "cwd": "/app/users/alice",
    "history": [
      {"role": "user",      "content": [{"type": "text", "text": "previous question"}]},
      {"role": "assistant", "content": [{"type": "text", "text": "previous answer"}]}
    ]
  }
}
```

Field format is **different from the SDK list** — ACP wraps content in an array of typed chunks. See [Appendix C · session/load](/en/appendix/c-acp-messages#c-7-session-load) for the full schema.

## 2.4.7 Common mistakes

| Mistake | Symptom | Fix |
|---------|---------|-----|
| Dropping tool-call pairs on save | Next `chat()` raises `tool_call_id not found` | Persist the whole list; don't filter |
| Persisting the system prompt | Stale dates, missing new skills | Only persist `agent.messages` — system prompt rebuilds |
| Re-constructing with a **different** `working_directory` | The project's memory file and session summaries appear empty on restore: both are keyed by the project root | Pin `working_directory` per tenant; store it alongside messages |
| Forgetting to re-activate skills | Restored agent forgets "which persona" | Save `active_skills` list; re-activate on load |
| Using `clear_history()` then replaying | `clear_history()` **also** deactivates skills — easy to miss | Either keep the agent and do a full rebuild, or re-activate skills after clearing |

## 2.4.8 When to hold agents in memory vs. rebuild from DB

| Pattern | When | Pros | Cons |
|---------|------|------|------|
| **Live pool** (agent held in memory between turns) | Chat UIs, IDE integrations | Zero rebuild latency; MCP / skill state preloaded | RAM cost scales with active sessions; hard crash loses unpersisted turns |
| **Rebuild-per-request** (load from DB each time) | Serverless, request-sparse workloads | Stateless pods; easy scaling | Extra ~50–200 ms per turn to replay + re-open MCP |
| **Hybrid** (hot pool + fallback to DB) | SaaS chatbots | Hot sessions are fast; cold sessions self-heal | More code |

Production deployments typically run the hybrid pattern: the hot pool is [6.7 Pattern B · Session pool + TTL eviction](/en/part-6/7-resource-concurrency#pattern-b-·-session-pool-ttl-eviction), and a session it has evicted comes back through [2.4.3](#_2-4-3-persist-restore-recipe).

## TL;DR

- State lives in **4 buckets**: `messages`, memory files and summaries, MCP subprocesses, `working_directory` contents.
- To persist across restart: serialize `agent.messages` into your own DB; memory + working_directory survive on disk.
- To restore: rebuild the agent, replay history with `add_message(role, content)` for each row, then call `chat()` normally.
- Three deployment shapes: **long-running pool** (low latency, sticky sessions), **rebuild-per-request** (stateless, ~50–200 ms cost per turn), **hybrid** (hot pool + DB fallback — typical for SaaS).

---

Next: [2.5 Runtime LLM switching →](./5-runtime-llm-switch)
