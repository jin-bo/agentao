# 7. Context & Status

`/context` shows token usage and lets you raise or lower the limit. `/status` is a one-screen snapshot of session state. Together they're your dashboard.

`/status` was already covered in [1. Getting Started](./1-getting-started#status-—-what-state-am-i-in); this page focuses on `/context` and the broader question of "why is my session getting expensive."

## `/context` — token-budget dashboard

```text
> /context

Context Window Status:
  Estimated tokens: 47,231 (last request, as the API counted it)
  Max tokens:       256,000
  Usage:            18.4%
  Messages:         54
  Instructions:     AGENTAO.md (~1,204 tokens; AGENTS.md also present, not read; read at session start)
  Project trust:    trusted (project resources loaded)
  Compact failures: 0/3
  Last compact:     2026-04-30 14:08:12  82,419 → 31,204 tokens | 21 summarized, 18 kept
  Re-injected files: src/auth.py, tests/test_auth.py
```

| Field | Meaning |
|-------|---------|
| Estimated tokens | One of two quantities, and the line says which. `(last request, as the API counted it)` — the exact size of the last request sent, one step behind: the reply and any tool results appended since are not in it. `(local estimate)` — a local estimate of the history as it stands, shown before the first response and right after a compaction. The compaction thresholds use neither alone: they take the API count for what was already sent and estimate only what was appended since |
| Max tokens | Configured upper bound (default 256,000) |
| Effective | Shown only when the provider has said something about the window: `min(configured, observed, reported)`, with each input named — `provider asserted N` (learned from an overflow error) and `Models API reports N` (the model's `max_input_tokens`; today only the `anthropic-messages` wire asks). Yellow when it is below Max tokens — that is why compaction fires earlier than the configured number suggests |
| Usage | `Estimated / Effective` (`Effective` is `Max` when the line is absent). Color: green (<55%), yellow (<80%), red (>=80%) |
| Messages | Number of messages in `agent.messages` |
| Instructions | Where the project instructions in the system prompt came from. Agentao reads the first of `AGENTAO.md`, `AGENTS.md` in the working directory, once, at session start; the line names that file, its size, and any other instruction file present but not read. `set by the host` — a host passed `project_instructions=` (for `agentao run`, the spec's instructions). `could not be read` — the file exists but reading it failed; the reason is in `agentao.log`, and Agentao does not fall back to the next file. `none` — no instruction file. An edit to the file takes effect in a new session, not in this one |
| Project trust | Whether this session loaded the project's MCP servers, plugins, ACP servers and skills ([project trust](/en/cli/10-config-reference#project-trust)): the session's decision (`trusted for this session only`, or the saved decision it follows), then what is out of line with it: MCP servers and plugins that need a restart, skills that need `/skills reload`, or what is withheld with a pointer to `/trust`. `nothing in the project needs trust` when nothing is gated |
| Compact failures | How many times the auto-compactor has failed in this session, out of the circuit-breaker limit. Hits the limit → auto-compact disables for safety. |
| Last compact | When auto-compaction last ran; pre/post token counts; how many messages were summarized vs kept |
| Re-injected files | The last 5 of the files listed by path after the compaction, latest read last. The list holds the paths, not the contents |

::: tip Why the color thresholds are below 100%
The bar isn't "you crashed at 100%". Auto-compaction triggers well before the model's hard limit because part of the budget is reserved for the next response and tool outputs. By the time you're at 80%+ red, compaction is imminent.
:::

The bottom bar shows the same percentage as `ctx 18%`. It turns yellow at 55% and red at 80%. It is updated when a turn ends, when a session starts or is resumed, and after `/compact`, `/context limit`, `/model` and `/provider`. `ctx —` means that the usage could not be estimated.

## `/context limit <n>` — change the budget

```text
> /context limit 100000
Context limit set to 100,000 tokens

> /context limit 500000
Context limit set to 500,000 tokens
```

What it does:

- Sets `context_manager.max_tokens` for **this session**
- Affects when auto-compaction triggers (compaction fires before approaching this number)
- Is a **ceiling**, not the last word: the budget actually used is the smaller of this, a limit the provider stated in a context-overflow error, and — on the `anthropic-messages` wire — the `max_input_tokens` its Models API reports for the model. Both can only narrow it; a model advertising 1M does not raise a 256K setting
- Resets on restart — to make it persistent, set the `AGENTAO_CONTEXT_TOKENS` environment variable (see [10. Configuration Reference](./10-config-reference))

Minimum: 1,000. Below that the CLI refuses.

When to lower:
- You want compaction to kick in earlier (cheaper turns at the cost of more summarization)
- You're using a smaller model with a smaller real context window than 256K

When to raise:
- You're on a 1M-context model and want fewer compactions
- You're running long, file-heavy plan sessions where the model genuinely needs more state

## What auto-compaction actually does

When `/context` usage approaches the configured limit, the context manager:

1. Picks an older block of messages from the conversation
2. Asks the LLM to summarize them into a `[Conversation Summary]` block
3. Replaces those messages with the summary in `agent.messages`
4. Keeps the most recent N messages and the in-progress tool loop intact
5. Lists the paths of the last 10 files read with `read_file` in the summarized messages, so the agent can read them again (the `Re-injected files` line). Paths from the previous compaction's list carry over. File contents are not put back
6. Appends the summary to this project's session summary file (see [6. Memory](./6-memory))

The summary lives both in the live message history (so the next turn sees it) and in the summary file (so later sessions in this project can see it).

**The request of the turn in progress survives.** If the cut lands inside a turn, the request that started the turn goes back after the summary, word for word, with a note that tells the model to continue the work. This also applies to the last overflow step, which keeps no summary. A request larger than 10% of the context window keeps its start and its end, and states how much is missing. Images are not kept. A `/compact` after the model has answered keeps no copy. The next compaction after a later request drops the copy. You do not need a prefix for this: `[PIN]` no longer has a special meaning.

**Results the model has not read stay whole.** A large batch of parallel tool calls can fill the kept window. The cut then moves back to the assistant message that asked for them, so older history is still summarized. No compaction clips those results, even if the request stays over the limit. The cheaper pass at 55-80% of the window clips them only after the model has read them, and it saves no copy. If the provider refuses the request, compaction clips them to 3,000 characters, except the newest 5, and each clipped result names a full copy in `.agentao/tool-outputs/` that the model can read. MCP skill content is clipped with no copy. A request that fans out at its very first step has nothing to summarize, so it gets only the clip.

While step 2 runs (it can take a minute), the turn's `Thinking…` spinner reads `Compacting context (12s)`; when it finishes you see `Context compacted · 54 → 19 messages · 14s` (or `Compaction made no change — <reason> · 14s`) and the spinner goes back to `Thinking…`. If repeated failures have paused automatic compaction, a line says so.

The "circuit breaker" is a safety: if compaction itself fails (LLM timeout, parse error) more than `CIRCUIT_BREAKER_LIMIT` times in a row, auto-compaction disables for the rest of the session — better to refuse a turn than spiral.

## `/compact` — compact on demand

`/compact` runs the *same* full-compaction path as the auto-compactor, but right now instead of waiting for the usage bar to climb.

It takes no arguments. Since 0.5.17, `/compact <text>` prints a notice and does not compact; before, the text was silently dropped. Focus instructions for the summary are not supported yet.

```text
> /compact
⠋ Compacting context (12s)
Compacted history: 54 → 19 messages, ~47,231 → ~12,880 tokens (6.4% of window) · 14s.
```

While it runs, a `Compacting context (12s)` spinner shows how long the summarization call has taken so far; the result line ends with the total time.

What happens:

- Calls `context_manager.compress_messages(..., is_auto=False)` — summarize an older block into a `[Conversation Summary]`, keep recent messages + the in-progress tool loop, re-inject recently-read files.
- Fires the same `CONTEXT_COMPRESSED` and session-summary observability events as auto-compaction, and dispatches matching `PreCompact` plugin hooks (with `trigger="manual"`), so replay and hooks see manual `/compact` the same way they see the threshold-driven path.
- Refreshes the context-usage % shown in the bottom bar.

When to use it:

- **Before a big task** — you know history is bloated and you'd rather pay the summarization cost now than have it land mid-turn.
- **Right after `/sessions` resume** — squash a long restored history before the first new turn.
- **Bills creeping up** — `/context` shows 50%+ but you're not near the auto-compaction trigger yet.

Edge cases:

- Fewer than 5 messages → `Not enough conversation history to compact yet.` (nothing to summarize).
- If compaction can't make progress — circuit breaker open, no safe split point, older messages that are only the request and earlier summaries, or the summarization LLM call failed — you get `Compaction made no change …` and history is left untouched (check `agentao.log`).
- Same lossiness as auto-compaction: anything not in the summary or in re-injected files is gone from the agent's perspective.

## `/status` quick-reference (full content in chapter 1)

```text
> /status
```

| Line | Action it suggests |
|------|--------------------|
| Conversation summary shows huge message count | Consider `/clear` to rotate |
| Permission Mode is `full-access` | Consider stepping back to `workspace-write` |
| Loaded sources lists unexpected paths | Audit `~/.agentao/permissions.json` and the built-in preset |
| Markdown rendering OFF and you wanted it ON | `/markdown` toggles |
| Task List shows pending items | Agent has open todos — ask it to continue |
| ACP servers `0/N running` | Servers crashed or never started — `/acp status` to investigate |

## Combining the two: triage flow

When something feels off, run both:

```text
> /status      # see what's loaded and how
> /context     # see how much you're spending
```

| Symptom | First check |
|---------|-------------|
| Each turn is slow | `/context` — usage % and last compact time |
| Bills spiking | `/context` for tokens, `/status` for active skills (each adds prompt size) |
| Agent forgot something obvious | `/memory` (chapter 6): is it in the file, and before the 4 KB cut? |
| Tool calls keep failing | `/status` permission mode + `/mcp` / `/acp` (chapter 8) |

## Pitfalls

- **`Estimated tokens` is approximate** — the manager uses a heuristic per character, not the model's tokenizer. Real OpenAI/Anthropic counts can be 5–15% off. Use it as a trend, not a precise gauge.
- **Compaction is lossy** — anything not in the summary or in re-injected files is gone from the agent's perspective. If the agent suddenly "forgets" something specific, check `Last compact` — it may have been summarized.
- **Lowering `limit` mid-session can trigger immediate compaction** — if you set a limit below current usage, the next turn will compact aggressively. Sometimes desirable, sometimes surprising.
- **Re-injected files reflect recency, not importance** — if a critical file hasn't been touched in a while, it may not survive compaction. To force preservation, ask the agent to read it again.

## Where to go next

| Want to… | Read |
|----------|------|
| See how much memory goes into context | [6. Memory](./6-memory) → `/memory` |
| Tune compaction thresholds in config | [10. Configuration Reference](./10-config-reference) |
| Understand the embedded compaction API | [Part 4 · Event Layer](/en/part-4/) |

---

::: info Where this fits
The context manager is `agent.context_manager`. Embedding hosts can call [`agent.get_context_usage()`](/en/appendix/a-api-reference#agentao-get-context-usage-0-6-2) to power a host-side "context bar" UI, or `agent.compact()` to force a compaction. The auto-compaction trigger is the same in both paths.
:::

::: tip Authoritative help
Command syntax: `/help`. `/context` body: [`agentao/cli/commands/context.py`](https://github.com/jin-bo/agentao/blob/main/agentao/cli/commands/context.py). `/compact` body: [`agentao/cli/commands/compact.py`](https://github.com/jin-bo/agentao/blob/main/agentao/cli/commands/compact.py). Compaction logic: [`agentao/context_manager.py`](https://github.com/jin-bo/agentao/blob/main/agentao/context_manager.py).
:::
