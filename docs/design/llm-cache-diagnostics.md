---
status: shipped
shipped_in: "0.5.26"
---

# Cache diagnostics: what changed between two requests

Status: Shipped in 0.5.26 (revision 3, after two reviews). Target: 0.5.26. Borrowed in part from pi-mono `d71e7d693` ("compare served model IDs in cache miss detection").
Twin: [llm-cache-diagnostics.zh.md](llm-cache-diagnostics.zh.md).

## 1. Problem

When a long session spends more tokens than expected, a reader of the replay or of `agentao.log` needs three facts about each request:

- Did the tool definitions change?
- Which model did the provider actually serve?
- Were the cache read and write counts zero, or not reported at all?

Today none of the three can be read. This design records them. It does not judge whether two requests could have shared a cached prefix, and it does not explain why a cache read went down (§7).

**1. A tool definition change is invisible.** `runtime/llm_call.py:61–67` computes `tools_hash` over the sorted tool **names** only. An experiment renamed a parameter from `query` to `keywords` and left the tool name `mcp_demo_search`. Both requests had `tools_hash` `0ef83aab362fc718`. `agentao.log` has the same blind spot: `llm/_logging.py:353–361` compares names and logs `Tools (N available, unchanged)`. The provider caches the tool schemas as part of the prompt, so this is exactly the change that costs a cache write.

**2. The served model is not recorded, and some of it is never read.** `LLM_CALL_STARTED` carries the configured `agent.llm.model`. `_StreamAccumulator` starts `response_model` at the configured model (`llm/_stream_response.py:94`). An adapter overwrites it only when it reads a model from the response, and two adapters miss places where the provider states one:

| Wire | Missed | Code |
|---|---|---|
| Chat Completions | a model named only on the final usage-only chunk | `_openai_completions.py:350` skips a chunk without `choices` (`continue`) before it reads `chunk.model` at `:401` |
| Responses | a model named only on the terminal event | `_openai_responses.py:687` reads the model from `response.created` only |

A review reproduced both against the real `openai` SDK with a mocked HTTP response:

| Provider sent | Recorded today |
|---|---|
| Chat: `served` on the last chunk only | the configured model `m` |
| Responses: `served` on the terminal event only | the configured model `m` |
| Responses: `early` at the start, `served` at the end | `early` |

So a reader cannot tell "the provider served model X" from "the provider said nothing", and sometimes reads the wrong X.

**3. "Not reported" and "zero" look the same.** The information is lost inside the adapters, before `cache_token_counts()` (`llm/_usage.py:54–74`) ever sees it:

- The Anthropic `_Usage` reads `fields.get("cache_read_input_tokens", 0)` (`_anthropic_messages.py:474–480`).
- The Responses `_Usage` reads `positive_int(None)`, which is 0 (`_openai_responses.py:484–492`).

These four cases all end as `(0, 0)`:

- neither count reported
- only a read count of 0 reported
- only a write count of 0 reported
- both reported as 0

The read count and the write count are reported independently, so one flag cannot describe them. The agent-events guide documents "`0` when the provider did not state one", and that stays true. `agentao.log` has the same loss: it prints the counts, so an unreported count reads `0` (`_logging.py:418–420`, and `tests/test_llm_response_log.py:69` asserts it). It also prints the fallback model as if the provider had named it (`_logging.py:392`).

## 2. Decisions

| # | Decision | Why |
|---|---|---|
| D1 | A new leaf helper, `agentao/llm/_tool_digest.py::tool_schema_digest(tools) -> Optional[str]`: the first 16 hex digits of SHA-256 over `json.dumps(tools or [], ensure_ascii=False, separators=(",", ":"))`. Keys are not sorted. A list that cannot be serialized (a cycle, a non-string key, nesting past the recursion limit) gives `None`: the event then carries `None`, and the log lists the names as `digest unavailable` and keeps its last digest. The request goes on. | It covers the complete tool definitions the runner supplies, and their order: names, descriptions and parameters. Key order is kept because it is part of the bytes sent. Only the digest is stored, never the schema text. A leaf module, because `runtime/` and `llm/_logging.py` both use it. |
| D2 | The digest is taken over the original OpenAI-shaped list that the runner passes in, on both consumers. The Chat Completions `log_view()` changes so that its `tools` is that original argument, as the other two adapters already log it. Only the log view changes: the request body keeps its `cache_control` markers. Nothing strips markers recursively. | Today `log_view()` returns the request kwargs, whose `tools` already carry `cache_control` (`_openai_completions.py:251–255`, `:278–285`). A review measured one request: the runner's list digests to `127a65fc63ff7981`, the logged list to `f71a35c21c71d1da`. One function is not enough; the input must be the same list. A recursive strip would also remove a tool parameter that is itself named `cache_control`. Translation for a wire is deterministic, and `api_format` is recorded next to the digest (D3). |
| D3 | `LLM_CALL_STARTED` gains `tools_schema_hash` and `api_format`. `tools_hash` keeps its meaning (names only). | The fields are additive: replay payloads are lenient (`replay/schema.py`), and a reader of old replays keeps working. Without `api_format`, a `/provider` switch that keeps the model name looks like no change at all. |
| D4 | `agentao.log` compares the D1 digest, per channel: `_ChannelLog` (`_logging.py:130`) gains `tools_digest`, which starts as the digest of an empty list. Every request compares, **an empty or absent tool list included**. The tools line has two states: `Tools (N available, changed, <digest>): <names>`, or `Tools (N available, unchanged)`. An empty list that has not changed logs no line, as today. `LLMClient._last_tools_hash` goes away. | One algorithm and one input for both readers. `CLAUDE.md` tells you to read `agentao.log` first when debugging, so the log must not say `unchanged` about a changed tool list. Today an empty list is skipped and not stored, so `A → [] → A` logs the last `A` as unchanged. Per channel, so a side call (fresh `_ChannelLog` per call) never moves the main channel's state. No "names vs definitions" distinction: the names and the digest are printed, and a reader can compare them. |
| D5 | Every place the provider states a model is read, and the last valid one (a non-empty string) wins: Chat Completions reads `chunk.model` **before** it skips a chunk without `choices`; Responses reads `event.response.model` on every event that carries the whole response: `response.created`, `response.queued`, `response.in_progress`, `response.completed` and `response.incomplete`; Anthropic keeps `message_start`; the non-streaming paths read the SDK response's `model`. `_StreamAccumulator` gains an internal `response_model_reported`, set with each read, and `_StreamAccumulator.build()` passes it to `_StreamResponse`, as it already passes `finish_reason_reported` (`_stream_response.py:151–158`). `LLM_CALL_COMPLETED` gains `response_model`: the reported value, else `None`. The `agentao.log` model line reads `Model: <m> (fallback)` when no model was reported, with `<m>` the configured model; that holds on the non-streaming paths too, when the SDK response has no model. The event still carries `None`. | `None` rather than the configured model, so the event never claims what the provider did not say, and `None` alone tells the two cases apart: the event needs no separate flag. The log still prints the fallback value, so it needs the internal flag to label it. `response.model` on the response object keeps its fallback for other consumers. Nothing on the request side changes, so the Chat Completions golden file stays true (`llm/CLAUDE.md`). |
| D6 | Two independent flags, `cache_read_tokens_reported` and `cache_creation_tokens_reported`, on `LLM_CALL_COMPLETED`. A count is reported when the value **as the SDK parsed it** is a valid count: an `int`, not a `bool`, and not negative. The SDK coerces before the adapter sees anything (openai 2.24.0 turns `true` into `1` and `"42"` into `42`), so the test applies to the parsed value; the raw HTTP body is not read. Each adapter records the flags **before** it normalizes: the Anthropic `_Usage` checks the value in `fields`, the Responses `_Usage` checks `getattr(details, ...)`. Each wrapper exposes them as attributes. A new `_usage.py::cache_token_reports(usage) -> (bool, bool)` reads those attributes when present, else reads the raw SDK usage in the same order as `cache_token_counts`, with the same validity test. `agentao.log` uses the same flags: an unreported count reads `Cache Creation Tokens: not reported`. | The flags must be recorded where the information still exists. The same test then guards a usage object that did not come through an SDK model. It matches what `cache_token_counts` already refuses (`tests/test_cache_usage_totals.py:143`: `True`, `-3`, a string), except that a valid 0 counts as reported. The counts stay as they are (0 when not stated), so session totals, `TurnOutcome` and the guide's contract do not move. Two flags, because the old count fields cannot be changed to `None` without breaking readers. |
| D7 | A replay written before this change has none of the new fields. A missing field means "unknown", never "not reported" and never "miss". | Otherwise every old replay reads as a run of cache misses. |
| D8 | Documentation only: a cache read ratio is `cache_read_tokens / prompt_tokens`, and the two are never added. Nothing computes or judges the ratio. | `prompt_tokens` already includes the cached parts on every wire. On Anthropic it is `input_tokens + cache_creation + cache_read` (`_anthropic_messages.py:462–467`). A falling ratio is not a signal by itself: `800/1000 → 800/2000` reads the same 800 tokens. |
| D9 | Replay rendering shows what was observed and nothing more (`cli/replay_render/`). The `llm_call_completed` line (`_summary.py`) shows `model=<served>` when `response_model` is not `None`. It shows `cached=N` and `cache-write=N` when the matching flag says reported, 0 included. When a flag is absent (an old replay, D7), it keeps today's rule: shown only when non-zero. The raw view (`_views.py::_render_replay_raw`) remembers the previous `llm_call_started` in the file, per caller: the top-level agent's calls are compared across turns, and each sub-agent's by its own `turn_id`, never with the parent's or a sibling's (siblings share a `parent_turn_id`). It appends `Δsystem`, `Δtools` or `Δwire` to a started line when `system_prompt_hash`, `tools_schema_hash` or `api_format` differs from it. A mark needs the field on both events. The grouped view does not change. | Today `cached=` is shown only when non-zero (`_summary.py:181`), so a reported zero, the most informative value, never appears. `_summarize_replay_event` renders one event, so the adjacent difference belongs to the view that walks the file. The renderer states facts. It does not decide whether two calls were comparable or why a read fell (§7). |

## 3. Not in this design: the token anchor

When the tool definitions change, the Tier-1 token anchor still counts the old ones (`context_manager.py:554–588`). The fix is `invalidate_token_anchor()` (`context_manager.py:523`), triggered by a change in the D1 digest. It belongs to the MCP background-connection design, which is the first consumer of that signal.

Two existing paths have the same issue, bounded to one request each:

- `"refresh_tools": true`: the runner refreshes at `_runner.py:558`, after the estimate at `:526`.
- `/goal` injecting `update_goal`.

They should be checked when that design lands. The digest is computed in `run_llm_call`, after the estimate, so that design must also compute it earlier, at the point where the request's tool list is built.

## 4. Cost

`json.dumps` plus SHA-256 over the tool list on every LLM call, twice (the event and the log). A review measured about 0.85 ms per digest for 92 synthetic tools, 71 KB of JSON. That is small next to an LLM call, so the digest is computed directly. No cache on the list object: it would have to handle in-place edits and nested changes. Revisit only if real measurements call for it.

## 5. Tests

- **Digest:**
  - changes when a parameter name, a description or the order changes; stays equal for an equal list; `None` and `[]` give the same digest.
  - `tools_hash` is unchanged for a parameter rename. This pins D3.
  - On Chat Completions with prompt caching on, the digest of the logged tools equals the event's `tools_schema_hash` for the same request, and the sent body still carries `cache_control`. This pins D2.
- **`agentao.log` tools line:** the two states; a parameter rename logs `changed`; `A → [] → A` logs `changed` at each step; a side call between two main calls does not change the main channel's state.
- **`agentao.log` response block:** `Model: <m> (fallback)` when no model was reported; `not reported` for an unstated count. `tests/test_llm_response_log.py:69` changes from `0` to `not reported`, because that fixture states no write count.
- **Each wire, against the real SDK with only the socket replaced** (`tests/support/anthropic_wire.py`, `tests/support/openai_responses_wire.py`, and the Chat Completions stream fixtures):
  - the model is read when the response names it, and `response_model` is `None` when it does not.
  - the three regressions of §1: Chat `served` on the last chunk only; Responses `served` on the terminal event only; Responses `early` then `served` reads `served`. The last one pins the precedence.
  - an absent count, an explicit 0 and a valid positive count each produce the right flag, and the four cache cases in §1 produce the right pair of flags while the counts stay `(0, 0)`.
  - The Responses fixtures validate each event strictly (`tests/support/openai_responses_wire.py:177`), so a missing `model` or `cached_tokens` is built the way the existing fixtures do it: validate the event, then delete the field.
  - `tests/test_openai_responses_adapter.py:326–333` sends `gpt-test-2026` on `response.created` and `gpt-test` on `response.completed`, and asserts the first. Under D5 the last wins, so that fixture changes to one model name on both events.
- **`cache_token_reports()` unit tests:** `True`, a string and a negative number read as not reported. The real SDK coerces such values before an adapter sees them, so these inputs are tested here, not on a wire.
- **`LLM_CALL_COMPLETED`:** carries the new fields. `response_model` is `None` when not reported.
- **Replay renderer:**
  - an old replay, which has `system_prompt_hash` but none of the new fields: a system prompt change still shows `Δsystem`, since that field is already recorded (`runtime/llm_call.py:102`); no `Δtools`, no `Δwire` and no `cached=0`. No version check is needed.
  - a reported read of 0 shows `cached=0`; an unreported one shows nothing.
  - in the raw view, a `tools_schema_hash` change between two started events shows `Δtools`; equal values show no mark.
- The Chat Completions golden file (`tests/test_llm_api_extraction_noop.py`) still passes **without being regenerated**.

## 6. Docs to update (both language twins)

- `developer-guide/{en,zh}/part-4/2-agent-events.md`: the new `LLM_CALL_STARTED` / `LLM_CALL_COMPLETED` fields.
- `developer-guide/{en,zh}/part-6/6-observability.md`: the replay lines, the `Δ` marks, and the new `agentao.log` wording.
- `CHANGELOG.md` `[Unreleased]`.

## 7. Not built

- Deciding whether two calls were comparable (same endpoint, same served model, no compaction between them). Equal `api_format` and model name can still hide a provider switch (`runtime/model.py:185–195` records `base_url_changed` for that), and the rule would need state across turns, compactions and failed calls.
- Judging a falling cache read ratio, or labelling a miss "no recorded change" (D8).
- Attributing a cause to a miss (TTL, eviction).
- `Δ` marks in the grouped replay view.
- Any change to cost accounting or to the session totals.
- A live per-turn cache warning in the CLI.
