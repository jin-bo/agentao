---
status: deferred
---

# Tool Search: Deferred-Loading Tool Discovery

**Status:** Design draft. Decision captured 2026-05-24. Implementation deferred
until a trigger condition (below) is met. **Updated 2026-08-03** with pi-mono as
a second reference implementation — it does *not* change the decision, and its
driver is provider-led rather than tool-list bloat, so it is not a second
instance of the trigger. **Measured 2026-10-03** (see *Measurement* below): the
cost is now known for a six-server setup; no trigger has been observed.
**Selection measured 2026-12-17** (M3 first look, *Selection accuracy* below): no
wrong first tool on two models at up to 90 tools; trigger 2 still not met, M4 deferred.
**Corrected 2026-10-05:** activation model (c) was described as unavailable on
"agentao's single chat-completions path". That stopped being true in 0.5.3,
which added the `anthropic-messages` and `openai-responses` wires; §4 and *A
third activation model* now say where (c) applies. A compaction question was
added to *Open questions*. Neither changes the decision.
**Audience:** agentao maintainers considering tool-list-budget pressure from
MCP / plugin growth.
**Companion:** `tool-search.zh.md`.

## Problem

`ToolRegistry.to_openai_format()` (`agentao/tools/base.py:244-263`) emits every
registered tool's `{name, description, parameters}` on every turn, sorted
alphabetically for cache stability. Every native `Tool`, every `AsyncToolBase`,
and every MCP-bridged tool (`agentao/mcp/tool.py:71-81`) flows through this one
list.

This works at the current scale (~15 native tools, light MCP). It does not at:

- Multiple MCP servers connected simultaneously (filesystem + github + slack +
  custom = easily 60+ tools).
- A plugin ecosystem where plugins routinely contribute 5–15 tools each.
- Long-running embeds where users dynamically attach connectors mid-session.

Costs that grow linearly with tool count:

1. **Initial-prompt tokens.** Every tool's name + description + JSON Schema is
   in the cached prefix, but still counts against the model's context window.
2. **Selection accuracy.** Large flat tool lists hurt model tool-selection
   accuracy; the practical breakpoint is widely cited around 50 tools.
3. **Schema injection cost.** MCP servers often emit verbose schemas — hundreds
   of tokens each — that the model rarely consults.

agentao currently has **no mechanism** to register a tool for dispatch without
exposing it to the model in the initial schema.

## Codex's design (reference)

Codex's solution has four moving parts (verified by grep in the codex tree on
2026-05-24):

1. **`ToolExposure` enum** (`codex-rs/tools/src/tool_executor.rs:8-27`):
   - `Direct` — listed upfront, model-visible.
   - `Deferred` — registered for dispatch, hidden from the initial list,
     discoverable via `tool_search`.
   - `DirectModelOnly` — listed upfront but excluded from the code-mode nested
     table (irrelevant to agentao; agentao has no code-mode).
   - `Hidden` — registered for dispatch, never shown.

2. **`tool_search` tool**
   (`codex-rs/core/src/tools/handlers/tool_search.rs`) — a `Direct` tool whose
   handler runs **BM25** (`bm25` Rust crate) over deferred tools' search text
   and returns matching `LoadableToolSpec`s for the next model call.

3. **Decision rules** (`codex-rs/core/src/mcp_tool_exposure.rs:17-48`):
   `should_defer = search_tool_enabled && (always_defer_flag || tool_count >= 100)`.
   Multi-agent v2's 5-tool family (`SpawnAgent`, `SendInput`, `ResumeAgent`,
   `WaitAgent`, `CloseAgent`) is hard-coded `Deferred` whenever search and
   namespace tools are both on. Native tools (shell, apply_patch, …) always
   `Direct`.

4. **No-op when empty.** `append_tool_search_executor`
   (`codex-rs/core/src/tools/spec_plan.rs:780`) does not register
   `tool_search` if no deferred tools exist — zero cost at low scale.

A companion tool, `request_plugin_install`, handles "plugin not yet installed"
flows. That depends on Codex's plugin marketplace and is not relevant here.

## pi-mono's design (second reference)

Added 2026-08-03; verified in the pi-mono tree at `aa0ec808b`.

pi-mono solves the same problem with a **materially different decomposition**:
the harness owns only the *split and the serialization*. The search itself is
not in core at all.

1. **`splitDeferredTools`** (`packages/ai/src/utils/deferred-tools.ts` — the
   whole mechanism, 39 lines). Stateless; re-derives the split from the
   transcript on every request. Returns `{immediate, deferred}` — `immediate`
   goes in the request's tool prefix, `deferred` is injected inline at the
   transcript position where it was loaded. A tool stays deferred until the
   model actually **calls** it, then graduates to immediate.

2. **The contract is one optional field** — `ToolResultMessage.addedToolNames?:
   string[]` (`packages/ai/src/types.ts:428`). Its doc comment *is* the
   degradation rule: "Providers with native deferred tool loading use this as
   the load point; other providers ignore it and use `Context.tools` normally."

3. **Three provider serializations, each capability-gated:**

   | Provider | Gate | Wire form |
   |---|---|---|
   | OpenAI Responses | `supportsToolSearch` (`types.ts:589`) | synthesized `tool_search_call` + `tool_search_output`, `execution: "client"` (`api/openai-responses-shared.ts:305-331`) |
   | Anthropic Messages | `supportsToolReferences` (`types.ts:647`) | `tool_reference` blocks in tool results; default true for first-party Claude 4.5+, false for Haiku / older / third-party |
   | Kimi | `deferredToolsMode: "kimi"` (`types.ts:569`) | provider-specific serialization |

   Gate off → `splitDeferredTools` returns everything as `immediate`
   (`deferred-tools.ts:15`), i.e. exactly today's behavior. Note also the
   empty-prefix guard at `api/anthropic-messages.ts:956-958`: if *every* tool
   ended up deferred, they are promoted back to immediate rather than sending
   an empty tool list.

4. **No `tool_search` tool in core.** pi's built-ins are
   bash/edit/find/grep/ls/read/write (`packages/coding-agent/src/core/tools/`);
   `grep -rln tool_search` over that directory returns nothing. The tree's only
   `tool_search` registration is `examples/extensions/kimi-deferred-tools.ts`,
   a ~60-line **example extension** whose entire search is
   `params.query.toLowerCase().includes("calc")`. It runs on `getActiveTools()`
   / `setActiveTools()` (`core/extensions/types.ts:1331,1337`).

### What this changes for agentao

Two findings, pulling in opposite directions.

**For the lighter shape.** agentao already owns pi's userland half:
`add_tool` / `remove_tool` (`agentao/agent.py:895,934`, runtime-tool-injection,
landed) is the same primitive as `setActiveTools`, and `enabled_tools` is
already a prune pass over the emitted list. If search policy is host code, then
§"Schema (when implemented)" **§3** (a core `ToolSearchTool` + `rank-bm25`) and
**§5** (the MCP defer threshold) both leave the critical path — the harness
would need only the exposure axis (§1) and the `to_openai_format` filter (§2).

**Against.** pi's mechanism draws its value from *provider-native* deferred
loading, which is precisely what agentao has nowhere to put. pi pays for it
with a per-model capability table (three flags across two API families, plus a
Kimi-specific mode) and three separate serializations. agentao is
provider-neutral by design and drives one chat-completions function-calling
path; there is no `tool_search_output` item type to emit there. Without a
provider-native load point, a deferred tool has nowhere to ride except prose in
a tool result — which is already this draft's §4(a).

**So pi-mono does not lower agentao's implementation cost.** What it supplies
is a sharper §4 (below) and one caution about reading it as demand evidence:
pi's driver looks **provider-led** — OpenAI and Anthropic shipped native
deferred-tool features and pi added support — not tool-list bloat. It is
therefore *not* a second instance of this document's trigger conditions.

### A third activation model

§4 below lists stateless (a) and stateful (b). pi-mono is neither:

- **(c) Transcript-carried.** The tool result declares `addedToolNames`; the
  *provider adapter* then injects real API-level tool definitions at that
  transcript position. The model receives genuine tool defs rather than prose
  describing them, and the request's tool prefix stays byte-identical — so
  prompt caching survives a mid-session load.

The draft's (a) says history "naturally carries the spec forward in the prior
`tool` message". (c) is the strict form of that claim: definitions rather than
description, with an explicit load point. It is the better design **wherever
the provider supports it**, and unavailable where it does not. Of agentao's
three wires, two have a provider-native load point — `anthropic-messages`
(`defer_loading` + `tool_reference`) and `openai-responses` (tool search with
`tool_search_output`); pydantic-ai drives both
(`pydantic_ai_slim/pydantic_ai/models/anthropic.py`, `models/openai.py`). The
default wire, `openai-completions`, has none.

## Decision

agentao **adopts the design but defers implementation** until a real trigger
appears. The trigger is binary:

> A specific embed reports measurable tool-list bloat — token-budget pressure,
> selection-accuracy regression backed by evals, or user-visible latency —
> caused by MCP / plugin tool count.

Until then this is spec-on-the-shelf. Premature implementation adds a
tool-exposure axis with no measurable user, complicating every future tool
change for a benefit no one has asked for.

This stance is consistent with the [codex reverse review](codex-reverse-review.md):
codex's design was driven by their connector marketplace and multi-agent v2.
agentao has neither today.

## Schema (when implemented)

### 1. Exposure axis on `Tool`

Add one property to `_BaseTool` so it propagates to both `Tool` and
`AsyncToolBase`:

```python
class ToolExposure(str, Enum):
    DIRECT = "direct"     # default, current behavior
    DEFERRED = "deferred" # registered for dispatch, hidden from initial schema
    HIDDEN = "hidden"     # registered for dispatch, never model-visible

class _BaseTool:
    @property
    def exposure(self) -> ToolExposure:
        return ToolExposure.DIRECT
```

Skip `DirectModelOnly` — no code-mode in agentao.

### 2. `ToolRegistry.to_openai_format()` filter

Add one clause to the existing comprehension
(`agentao/tools/base.py:259-263`):

```python
return [
    tool.to_openai_format()
    for tool in sorted(self.tools.values(), key=lambda t: t.name)
    if (plan_mode or tool.name not in self._PLAN_ONLY_TOOLS)
    and tool.exposure is ToolExposure.DIRECT
]
```

The alphabetical-sort prefix-cache invariant is preserved.

### 3. The `tool_search` tool itself

A first-class agentao `Tool` (not MCP, not plugin) that the registry
auto-injects iff at least one registered tool has `exposure == DEFERRED`:

```python
class ToolSearchTool(Tool):
    name = "tool_search"
    description = (
        "Search deferred tools by name/description. "
        "Returns matching tool specs; they become callable on the next turn."
    )
    parameters = {
        "type": "object",
        "properties": {
            "query": {"type": "string"},
            "limit": {"type": "integer", "default": 8},
        },
        "required": ["query"],
    }
```

**Backend.** Start with `rank-bm25` (PyPI, ~200 LOC pure Python) over
`{name} {description} {tags}`. Reasons: same algorithm as codex, no Rust
toolchain, swappable for tfidf or vector search later if quality is
insufficient. Rebuild the index per turn — at 100s of tools it is microseconds.

### 4. Activation model

Three candidates — (c) was added 2026-08-03 from pi-mono; see that section for
which of agentao's wires can carry it:

- **(a) Stateless.** `tool_search` returns matched specs in its tool result.
  The model issues the call by name on the next turn; dispatch already works
  because the tool was registered the whole time. History naturally carries
  the spec forward in the prior `tool` message.
- **(b) Stateful.** `tool_search` marks tools as "promoted" on the session;
  `to_openai_format` includes promoted tools on subsequent turns until session
  end.

- **(c) Transcript-carried** (pi-mono). The tool result declares which names
  became loadable; the provider adapter injects real tool definitions at that
  transcript position, keeping the tool prefix byte-stable. Requires a
  provider-native load point (`tool_search_output` / `tool_reference`). The
  `anthropic-messages` and `openai-responses` wires have one; the default
  `openai-completions` wire does not.

**Recommendation: (a) Stateless.** Simpler. No session-state divergence. No
replay / compaction interaction to design. Matches codex's behavior — codex
re-injects via search results, not via persistent state. (c) is strictly better
where a provider supports it. agentao has had those paths since 0.5.3, so if
the trigger fires the choice is per wire: (c) on `anthropic-messages` and
`openai-responses`, (a) on `openai-completions`. The adapter boundary already
fits this: history stays OpenAI-shaped and each adapter translates an outbound
copy, so the load point is an adapter concern.

### 5. Default decision rule for MCP

Mirror codex's pattern with an agentao-appropriate threshold:

```python
DEFAULT_MCP_DEFER_THRESHOLD = 50  # codex uses 100; start lower
```

Native tools default `Direct`. Plugin tools default `Direct`. MCP tools
auto-defer when their total count crosses the threshold, **or** when the host
explicitly configures deferral. Hosts can override per-tool via the registry.

### 6. Host opt-in surface

Add to the embedded harness contract:

```python
agent = Agentao(
    ...,
    tool_exposure_policy=ToolExposurePolicy(
        auto_defer_mcp_threshold=50,
        always_defer_plugins=False,
    ),
)
```

Default policy: no deferral until threshold hit. Existing embeds see no
behavior change.

## What this document is NOT

- **Not code mode.** Code mode is a separate codex design (one freeform `exec`
  tool + embedded V8). agentao's chat-completions function-calling path does
  not support freeform tools without significant rework, and V8 embedding is
  not on the roadmap.
- **Not a plugin marketplace.** Codex's `request_plugin_install` flow assumes
  installable plugins from a marketplace. agentao's plugin model is local-file.
- **Not a vector search system.** BM25 is sufficient at the scale where this
  matters (tens to low hundreds of tools).
- **Not an excuse to skip the tool-budget conversation.** If a host is hitting
  tool-list bloat, the first response is usually "fewer MCP servers" or "split
  the embed into focused agents", not "add `tool_search`".

## Measurement (2026-10-03)

Run with `scripts/measure_tool_tokens.py`. It makes no model request. It counts
the tool list `ToolRegistry.to_openai_format()` returns, in `tiktoken`
`o200k_base`, with MCP tools in their `mcp_<server>_<tool>` wrappers. Other
providers tokenize differently, so these are relative sizes.

| Setup | Tools | Tool-definition tokens | Plus system prompt |
| --- | ---: | ---: | ---: |
| Built-ins only | 13 | 2,864 | 6,606 |
| Built-ins + 6 public MCP servers | 92 | 17,838 | 21,579 |

The six servers, at pinned versions: `playwright` (25 tools, 4,925 tokens),
`github` (26, 4,915; the archived npm server, so a floor for GitHub's current
one), `filesystem` (14, 2,166), `memory` (9, 1,277), `sequential-thinking`
(1, 954) and `fetch` (1, 305). Their 76 tools cost 14,543 tokens, a median of
170 per tool; the 3 resource tools add 432. The largest built-in is
`run_shell_command` at 547.

What this means against the 200,000-token default window:

- Built-ins alone, with the system prompt, are 3.3% of the window per request.
  The six-server setup is 10.8%. Its tool definitions alone are 16% of the
  110,000 tokens a request can reach before microcompaction starts (55%).
- The definitions sit in the cached prefix and are sorted by name, so on an
  endpoint that caches, repeat requests read them from the cache.
- Compaction already counts them: after the first response its threshold is
  anchored on the provider's `prompt_tokens`, which includes the tool list.
  Only a session's first request uses a local estimate that leaves them out.
- The most `tool_search` could save here is about the MCP share, 14.5k tokens
  per request, less the search tool's own definition and whatever it loads.

Against the triggers below: (1) is not met. The six-server setup has more than
30 MCP tools and a measurable cost, but it is a constructed one; no real embed
has reported it (issue search, 2026-10-03), and the maintainer's projects on the
machine where this was measured configure no MCP servers. (2) was not measured then; M3 (2026-12-17,
below) observed no selection error. (3) is not met; agentao has no plugin tool registration. The decision
stays as it is. These numbers are what a report under (1) can be compared to.

### Selection accuracy, M3 first look (2026-12-17)

Trigger 2, measured with [tool-selection-eval](tool-selection-eval.md) stage M3:
5 runs per cell × 3 tiers × 2 languages (en, zh) = 30 runs per model, one task
(sum one customer's invoices), contract `description`, wire
`openai-completions`, the provider's default temperature. agentao
`main@7dee56ae`, dataset hash `4664448f…5983c`. Each model is its own
experiment; the two are never pooled. Two numbers in one cell are en / zh.

| Model (endpoint host) | Tier | Tools | Valid runs | First call wrong | Correct answer | Median calls | Median prompt tokens |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| `qwen4-max` (`dashscope.aliyuncs.com`) | S | 20 | 10 | 0 | 10 | 5 | 35,068 / 35,193 |
| | M | 50 | 10 | 0 | 10 | 4 / 5 | 34,465 / 44,517 |
| | L | 90 | 10 | 0 | 10 | 4 | 44,522 / 44,560 |
| `deepseek-v4-1-flash-261214` (`maas.tensormaster.com`) | S | 20 | 10 | 0 | 9 | 5 | 33,941 / 33,870 |
| | M | 50 | 10 | 0 | 9 | 5 | 42,103 / 41,898 |
| | L | 90 | 10 | 0 | 9 | 6 / 5 | 65,689 / 52,626 |

- **No first call went to a wrong tool** on either model, at 20, 50 or 90
  tools: all 60 runs called `billing_list_invoices` first, and no tool name
  needed repair. The `response_model` recorded for each of the 60 runs is the
  requested model.
- **The three wrong answers fit a unit error.** DeepSeek reported the total
  as `8589520` for `85895.20`, once each in S en, M en and L zh, each after
  reading all three pages. The cause is not established: each of those runs
  wrote a Python command that divides by 100, but the eval's shell is a
  stand-in that runs nothing. The `parameters` variant does not change how
  the amount's unit is described, so it cannot test this.
- **Use:** Qwen 136 model calls, 1.21M prompt tokens (1.11M read from cache);
  DeepSeek 162 calls, 1.42M prompt tokens (1.35M from cache).

**This is an observation, not a decision.** Five runs per cell is far below
the 30 the decision rule needs (L minus S is +0%, 95% interval ±43% per
language). Trigger 2 stays **not met**. M3 observed no selection error, but
the sample cannot rule out a fall in accuracy as the tool count grows. With no
clear product need for a larger experiment, M4 and M5 are deferred
(maintainer, 2026-12-17), and `tool_search` stays deferred. A later paid run
would first be a control on the position of the `billing` tools, then a pool
closer to real MCP tool sizes (90 synthetic tools are 7.7k tokens, the 92 real
ones above 17.8k), with `qwen4-max` as the primary model and DeepSeek as the
independent second. The JSON lines stay local
(`workspace/evals/tool-selection/`).

## Trigger conditions for implementation

Implementation begins when **one** of these is observed:

1. A real agentao embed reports >30 MCP tools simultaneously connected with
   measurable token-budget pressure.
2. Selection-accuracy regression observed empirically (eval-suite evidence of
   wrong-tool selection rate rising with tool count).
3. agentao adds first-class plugin tool registration where plugins routinely
   contribute 5+ tools each.

Until then this document records the design so implementation ships in days
rather than weeks when triggered.

## Open questions

- **Threshold default.** Codex uses 100. agentao's user base trends toward
  smaller embeds; 50 may still be too high. Set when the first real signal
  arrives.
- **Per-server granularity.** Should hosts defer "this MCP server" while
  keeping "that MCP server" direct? Probably yes; needs registry-side UX.
- **Tool result shape.** Return full schemas (large but one round-trip) or
  name + brief description (model must follow up to learn the schema)? Codex
  returns full `LoadableToolSpec`. Default to full; revisit if it costs more
  than it saves.
- **Index lifecycle.** Rebuild per turn (cheap, simple) vs cached +
  invalidated on registry change (faster, more code). Start with per-turn.
- **Discovered tools after compaction.** Under (a) the specs live in a `tool`
  message, which compaction summarises away; under (c) the load point is a
  transcript position, which compaction removes. Either way the model can lose
  a tool it found earlier. pydantic-ai derives the discovered set from history
  and resets it at each compaction boundary
  (`pydantic_ai_slim/pydantic_ai/toolsets/_tool_search.py`), so the model
  searches again. Decide whether agentao does the same or carries the set
  across the summary.
- **Interaction with a future `Hidden` axis.** Is `Hidden` an exposure value
  or an orthogonal flag? Lean orthogonal: `exposure=DIRECT, hidden=True` is
  semantically distinct from `exposure=DEFERRED`. Decide alongside the Hidden
  proposal (Worth-Considering item from the codex reverse review).

## References

- **Codex implementation (verified 2026-05-24):**
  - `codex-rs/tools/src/tool_executor.rs:8-27` — `ToolExposure` enum.
  - `codex-rs/core/src/tools/handlers/tool_search.rs` — handler with BM25.
  - `codex-rs/core/src/tools/handlers/tool_search_spec.rs` — tool schema +
    model-facing description.
  - `codex-rs/core/src/mcp_tool_exposure.rs:17-48` — MCP defer decision.
  - `codex-rs/core/src/tools/spec_plan.rs:762-781` — `append_tool_search_executor`.
  - `codex-rs/core/templates/search_tool/tool_description.md` — model-facing
    prompt copy.
- **pi-mono implementation (verified 2026-08-03 at `aa0ec808b`):**
  - `packages/ai/src/utils/deferred-tools.ts` — `splitDeferredTools`, the whole
    mechanism in 39 lines.
  - `packages/ai/src/types.ts:428` — `ToolResultMessage.addedToolNames`, the
    entire contract, with the graceful-degradation rule in its doc comment.
  - `packages/ai/src/types.ts:589,647,569` — the three capability gates
    (`supportsToolSearch`, `supportsToolReferences`, `deferredToolsMode`).
  - `packages/ai/src/api/openai-responses-shared.ts:305-331` — OpenAI
    `tool_search_call` / `tool_search_output` synthesis.
  - `packages/ai/src/api/anthropic-messages.ts:949-960` — Anthropic path plus
    the empty-immediate-list guard.
  - `packages/coding-agent/examples/extensions/kimi-deferred-tools.ts` — the
    only `tool_search` in the tree, as a ~60-line example extension.
  - `packages/coding-agent/src/core/extensions/types.ts:1331,1337` —
    `getActiveTools` / `setActiveTools`, the userland activation surface.
- **Agentao surfaces touched:**
  - `agentao/tools/base.py:198-263` — `ToolRegistry.to_openai_format`.
  - `agentao/mcp/tool.py:71-81` — `McpTool` schema bridging.
  - `agentao/agent.py:895,934` — `add_tool` / `remove_tool`, agentao's existing
    equivalent of pi's `setActiveTools`.
- **Related agentao designs:** [codex-reverse-review.md](codex-reverse-review.md).
- **BM25 implementation:** `rank-bm25` (PyPI, MIT, pure Python).
