# Cache diagnostics: what changed between two requests

Status: Draft, not yet implemented. Target: 0.5.26. Borrowed in part from pi-mono `d71e7d693` ("compare served model IDs in cache miss detection").
Twin: [llm-cache-diagnostics.zh.md](llm-cache-diagnostics.zh.md).

## 1. Problem

When a long session spends more tokens than expected, a reader of the replay or of `agentao.log` should be able to tell, for two adjacent requests, whether the cached prefix could have survived, and if not, which part of the request changed. Today three gaps prevent that.

**1. A tool definition change is invisible.** `runtime/llm_call.py:61–67` computes `tools_hash` over the sorted tool **names** only. An experiment renamed a parameter from `query` to `keywords` and left the tool name `mcp_demo_search`. Both requests had `tools_hash` `0ef83aab362fc718`. `agentao.log` has the same blind spot: `llm/_logging.py:353–361` compares names and logs `Tools (N available, unchanged)`. The provider caches the tool schemas as part of the prompt, so this is exactly the change that costs a cache write.

**2. The served model is not recorded.** `LLM_CALL_STARTED` carries the configured `agent.llm.model`. `_StreamAccumulator` starts `response_model` at the configured model (`llm/_stream_response.py:94`). An adapter overwrites it only when the response names a model:

- `_openai_completions.py:402`
- `_anthropic_messages.py:834`
- `_openai_responses.py:690`

A reader cannot tell "the provider served model X" from "the provider said nothing".

**3. "Not reported" and "zero" look the same.** The information is lost inside the adapters, before `cache_token_counts()` (`llm/_usage.py:54–74`) ever sees it:

- The Anthropic `_Usage` reads `fields.get("cache_read_input_tokens", 0)` (`_anthropic_messages.py:474–480`).
- The Responses `_Usage` reads `positive_int(None)`, which is 0 (`_openai_responses.py:484–492`).

These four cases all end as `(0, 0)`:

- neither count reported
- only a read count of 0 reported
- only a write count of 0 reported
- both reported as 0

The read count and the write count are reported independently, so one flag cannot describe them. The agent-events guide documents "`0` when the provider did not state one", and that stays true.

## 2. Decisions

| # | Decision | Why |
|---|---|---|
| D1 | A new leaf helper, `agentao/llm/_tool_digest.py::tool_schema_digest(tools) -> str`: the first 16 hex digits of SHA-256 over `json.dumps(tools, ensure_ascii=False, separators=(",", ":"))`. Keys are not sorted. | It covers names, descriptions, parameters and order: everything of the tool list that the request sends. Key order is kept because it is part of the bytes sent. Only the digest is stored, never the schema text. A leaf module, because `runtime/` and `llm/_logging.py` both use it. |
| D2 | The digest is taken over the canonical OpenAI-shaped list that the runner passes in, not over the translated wire body. | Translation is deterministic for a given wire, and `api_format` is recorded next to the digest (D3). Prompt-cache markers are placed copy-on-mark (`llm/_cache_control.py`) and never touch this list. |
| D3 | `LLM_CALL_STARTED` gains `tools_schema_hash` and `api_format`. `tools_hash` keeps its meaning (names only). | The fields are additive: replay payloads are lenient (`replay/schema.py`), and a reader of old replays keeps working. Without `api_format`, a `/provider` switch that keeps the model name looks like no change at all. |
| D4 | `agentao.log` uses the same digest. `LLMClient._last_tools_hash` holds the digest string. The line reads `unchanged` when the digest is equal, `changed: <names>` when the names differ, and `changed (definitions only)` when only the digest differs. | One algorithm for both readers. `CLAUDE.md` tells you to read `agentao.log` first when debugging, so the log must not say `unchanged` about a changed tool list. |
| D5 | `_StreamAccumulator` gains `response_model_reported = False`. The three adapter lines that set `response_model` also set it to `True`. On the non-streaming paths, it is `True` when the SDK response has a non-empty `model`. `LLM_CALL_COMPLETED` gains `response_model` (the reported value, else `None`) and `response_model_reported`. | `None` rather than the configured model, so the event never claims what the provider did not say. `response.model` on the response object keeps its current fallback for other consumers. Nothing on the request side changes, so the Chat Completions golden file stays true (`llm/CLAUDE.md`). |
| D6 | Two independent flags, `cache_read_tokens_reported` and `cache_creation_tokens_reported`, on `LLM_CALL_COMPLETED`. Each adapter records them **before** it normalizes: the Anthropic `_Usage` checks whether the key is present in `fields`, and the Responses `_Usage` checks whether `getattr(details, ...)` is not `None`. Each wrapper exposes them as attributes. A new `_usage.py::cache_token_reports(usage) -> (bool, bool)` reads those attributes when present. Otherwise it reads the raw SDK usage in the same order as `cache_token_counts`, and a field counts as reported when it is not `None`. | The flags must be recorded where the information still exists. The counts stay as they are (0 when not stated), so session totals, `TurnOutcome` and the guide's contract do not move. |
| D7 | A replay written before this change has none of the new fields. A missing field means "unknown", never "not reported" and never "miss". | Otherwise every old replay reads as a run of cache misses. |
| D8 | A cache read ratio is `cache_read_tokens / prompt_tokens`. The two are never added. | `prompt_tokens` already includes the cached parts on every wire. On Anthropic it is `input_tokens + cache_creation + cache_read` (`_anthropic_messages.py:462–467`). |
| D9 | Two adjacent calls in one session are **comparable** when: no compaction succeeded between them; `api_format` is equal; both `response_model_reported`, with equal values; and both `cache_read_tokens_reported`. For a comparable pair, the replay renderer marks which of `system_prompt_hash`, `tools_schema_hash` and `response_model` changed. If none changed, the read ratio still dropped, and the renderer says "no recorded change". A pair that is not comparable is labelled with the reason. | These are diagnostic hints, not causes. A provider can evict a prefix or let it expire with nothing in the request changing. The renderer says what changed and does not guess why. |
| D10 | Replay rendering (`cli/replay_render/_summary.py`). The `llm_call_completed` line shows `cached=0` when the read count was reported as 0, and nothing when it was not reported. It adds `model=<served>` only when the served model differs from the started one. The `llm_call_started` line adds `Δsystem` / `Δtools` / `Δwire` when the value differs from the previous started call in the session. | Today `cached=` is shown only when it is non-zero (`_summary.py:181`), so a reported zero, which is the most informative value, never appears. |

## 3. Not in this design: the token anchor

When the tool definitions change, the Tier-1 token anchor still counts the old ones (`context_manager.py:554–588`). The fix is `invalidate_token_anchor()` (`context_manager.py:523`), triggered by a change in the D1 digest. It belongs to the MCP background-connection design, which is the first consumer of that signal.

Two existing paths have the same issue, bounded to one request each:

- `"refresh_tools": true`: the runner refreshes at `_runner.py:558`, after the estimate at `:526`.
- `/goal` injecting `update_goal`.

They should be checked when that design lands. The digest is computed in `run_llm_call`, after the estimate, so that design must also compute it earlier, at the point where the request's tool list is built.

## 4. Cost

`json.dumps` plus SHA-256 over the tool list on every LLM call. The 92-tool configuration in `tool-search.md` is roughly 70 KB of JSON (`scripts/measure_tool_tokens.py` builds it). Measure this during implementation. If the cost exceeds about 1 ms per call, memoize on the list object: the runner builds that list only at `_runner.py:471` and `:559`.

## 5. Tests

- **Digest:**
  - changes when a parameter name, a description or the order changes; stays equal for an equal list.
  - `tools_hash` is unchanged for a parameter rename. This pins D3.
- **`agentao.log`:** the three states of the tools line (unchanged, changed names, definitions only).
- **Each wire, against the real SDK with only the socket replaced** (`tests/support/anthropic_wire.py`, `tests/support/openai_responses_wire.py`, and the Chat Completions stream fixtures):
  - `response_model_reported` is true when the response names a model and false when it does not.
  - Each of the four cache cases in §1 produces the right pair of flags, while the counts stay `(0, 0)`.
- **`LLM_CALL_COMPLETED`:** carries the new fields. `response_model` is `None` when not reported.
- **Replay renderer:**
  - an old replay, with no new fields, shows no `Δ` marks and no "not comparable" noise.
  - a comparable pair with a `tools_schema_hash` change shows `Δtools`.
  - a compaction between two calls makes the pair not comparable.
- The Chat Completions golden file (`tests/test_llm_api_extraction_noop.py`) still passes **without being regenerated**.

## 6. Docs to update (both language twins)

- `developer-guide/{en,zh}/part-4/2-agent-events.md`: the new `LLM_CALL_STARTED` / `LLM_CALL_COMPLETED` fields.
- `developer-guide/{en,zh}/part-6/6-observability.md`: the replay line and the comparability rule.
- `CHANGELOG.md` `[Unreleased]`.

## 7. Not built

- Attributing a cause to a miss (TTL, eviction).
- Any change to cost accounting or to the session totals.
- A live per-turn cache warning in the CLI.
