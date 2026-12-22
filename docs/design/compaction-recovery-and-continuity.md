---
status: proposal
---

# Context recovery and continuity across compactions (0.6.0)

2026-12-22 · Stages 1 to 3 implemented, not yet released · [中文](compaction-recovery-and-continuity.zh.md)

**Recover from context overflow while keeping as much recently read material as possible.** Full compaction preserves the five latest tool results. Only a confirmed token overflow that cannot be resolved by the usual steps justifies clipping those results. Keep only usable summary text and confine truncated summaries to the current session. Successive compactions carry forward both ends of the previous summary and recent file paths.

This proposal draws on the local report `agentao-compaction-0.6.0-2026-12-22.zh.md` from 2026-12-22. The report compared Agentao `34100cb0` with pi-mono `267cac78c`. Source references reflect the code with all three stages implemented. The figures come from baseline simulations and review reproductions. File rereads with live models remain unmeasured.

## 1. Scope and delivery order

Keep the division of work in the [compaction orchestration plan](compaction-orchestration-plan.md). The [chat loop](../../agentao/runtime/chat_loop/_runner.py#L1720-L1818) chooses recovery steps. The [coordinator](../../agentao/compaction/coordinator.py#L195-L256) handles gates, host decisions, history replacement and events. [ContextManager](../../agentao/context_manager.py#L1390-L1406) estimates tokens, summarizes and assembles history. Each stage can be reviewed and reverted independently.

| Stage | Change | Acceptance criteria |
|---|---|---|
| 1 | Fix estimates for long Chinese text, clipping of prior summaries and overflow recovery | No sudden drop at 100,000 characters. Keep both ends of summaries. Never resend unchanged input |
| 2 | Validate built-in summaries, limit cross-session persistence and fix premature skips for images | Reject analysis fragments and tool calls, exclude truncated summaries from project JSONL and waive the 10% check when removing an old image |
| 3 | Carry forward the existing file hint | Retain the last ten distinct paths that have left the verbatim window |

Keep the [55% and 80% thresholds, message-count tail](../../agentao/context_manager.py#L342-L358) and host API. Keep the session message format. Add no storage, public settings, background tasks or second summary call.

## 2. Stage 1 · Estimation, prior summaries and overflow recovery

### 2.1 Estimate long text by character class

Before stage 1 the [heuristic](../../agentao/context_manager.py#L136-L158) counted every four characters as one token beyond 100,000 characters. With default weights, 100,000 Chinese characters cost an estimated 130,000 tokens. Adding one character cuts the estimate to 25,000, enough to miss full compaction in a 128K window.

Only when `text.isascii()` is true can the heuristic return `len(text) // 4` directly. Keep the per-model weights for other strings and the existing precedence of tiktoken. Test monotonicity for ASCII, Chinese and mixed strings at 99,999, 100,000 and 100,001 characters.

### 2.2 Preserve the request at the start and next steps at the end

The [renderer](../../agentao/context_manager.py#L2791-L2825) previously cut the text at 8,000 characters. A simulated English summary of about 2,037 tokens lost its final `Next Step` despite an allowance of 6,400 tokens.

- Remove the character cap. For effective window `W`, keep the [transcript budget](../../agentao/context_manager.py#L2906-L2911) at `B = max(2_000, int(0.10 * W))`. The prior summary, tags and omission notice together get at most `B // 2`. Charge the actual cost against the budget available to new material.
- Keep the entire summary when it fits. Otherwise reuse [head and tail clipping](../../agentao/context_manager.py#L798-L849), allocating half the available characters to each end. Use the [current request's](../../agentao/context_manager.py#L1678-L1683) bounded proportional cuts and recounts. Test dense, mixed-language ends. Keep the 20% / 80% split for tool logs and current requests.
- The total budget stays at 12,800 tokens in a 128K window, so a longer prior summary leaves less room for new messages. With 80 tool results of 3,000 characters each, growing the prior summary from about 2,000 to 6,310 tokens cut the new results in the transcript from 40 (10,648 tokens) to 24 (6,399 tokens), and no further after that. A 40K window allows just 2,000 tokens for the prior summary and can hide this cost.

### 2.3 Preserve recent results during full compaction

Before stage 1, a first batch of five parallel reads returning 32,000 ASCII characters each cost about 40,135 history tokens. In a 32K window, full compaction skipped with `nothing_to_shed`, [microcompaction](../../agentao/context_manager.py#L887-L901) protected all five, and [minimal history](../../agentao/context_manager.py#L1927-L1967) had to keep the calls and results together. In a separate 128K review case, 60 reads of 8,000 characters each left only about 15,790 tokens after full compaction, including five intact results. Clipping those five would discard useful detail.

**Use the following steps only for confirmed token overflow.** Route each step through the coordinator. Sync skill state before each retry. A host veto returns the current provider error immediately. Turn cancellation keeps its usual semantics. A different error on retry ends recovery.

| Outcome | Next step |
|---|---|
| Full compaction succeeded | Preserve the last five results and retry once. On another overflow take the last step |
| Full compaction failed or skipped | Try standalone fallback microcompaction once. Retry only after clipping. Take the last step if nothing changed or the retry overflowed |
| Last step, fallback microcompaction unused, and it would shed more tokens than minimal history | Run fallback microcompaction, retry once and stop |
| Last step, any other case | Apply minimal history if it is valid and smaller, retry once and stop |
| No step remains | Return the most recent overflow error |

Allow **at most two retries** after entering this recovery path. If full and fallback microcompaction both leave history unchanged, go straight to the minimal history check. A [bare 413 or a 400 stating only a request-body byte limit](../../agentao/runtime/chat_loop/_runner.py#L1992-L2056) still allows one full compaction and one retry on success. Keep the existing image fallback.

**The last step has one retry, so choose it by where the size is.** A batch of tool results at the end of history cannot be split. Minimal history keeps the whole batch and drops the new summary instead. With five trailing results of 20,000 characters, the implementation test showed the request shrinking only from 119,148 to 118,774 bytes, and the retry overflowed again. After a successful full compaction the boundary and summary can always be dropped, so minimal history almost never reports `no_valid_minimal_cut` and that result cannot decide when to clip. Compare the estimated savings of the two steps, because one large result in the window does not show where the size is: a long argument of an earlier call goes only with minimal history. When minimal history saves at least as much, keep the [existing order](../../agentao/context_manager.py#L1969-L2035). Minimal history can still drop the summary there. Images count as zero tokens by default, so the comparison cannot see what removing them saves. When the host has not set `image_token_estimator` and minimal history would remove an image, use minimal history.

Both [full commit](../../agentao/context_manager.py#L1771-L1779) and [standalone microcompaction](../../agentao/compaction/coordinator.py#L398-L420) can use `overflow=True`. Keep the event reason `api_overflow` for both and distinguish the two uses when selecting targets. Full commit may still clip older unread results. Only standalone fallback microcompaction lifts both recent and unread protections. Explicitly skip constructing the recent set because `tool_indices[-0:]` selects every entry.

Use one target selection rule for the [gate](../../agentao/compaction/coordinator.py#L339-L359), host preview and actual clipping. Process all eligible text results over 3,000 characters in one pass, even if the error omits the window size. Preserve active MCP skill pointers and call/result pairs. Keep the [saved-copy rules](../../agentao/runtime/tool_result_formatter.py#L136-L165). Reuse existing paths, keep MCP skill bodies off disk and omit the pointer if saving fails.

## 3. Stage 2 · Summary text, persistence and old images

### 3.1 Extract the body first

Borrow the [body checks from pi-mono durable](https://github.com/badlogic/pi-mono/blob/267cac78c/packages/durable/src/harness/compaction.ts#L376-L384). Keep [built-in generation parameters](../../agentao/context_manager.py#L2570-L2625) unchanged. The host body allowance `B // 2` applies only to host text. Passing it as a generation limit would leave 1,600 tokens in a 32K window, which reasoning alone could consume.

Process the [built-in summary body](../../agentao/context_manager.py#L2634-L2660) in this order.

1. Remove closed `<analysis>…</analysis>` blocks and trim surrounding whitespace. This keeps tag references in analysis from starting the body.
2. The body starts at the first `<summary>` that opens a line. If there is none and the response does not start with an unfinished `<analysis>` but ends with `</summary>`, it starts at the first `<summary>`. Take the text up to the last `</summary>`, or through the end if the closing tag is missing. Extract this body even if an earlier analysis block is unfinished. Any other mention of the tag does not start the body.
3. Without a body start, discard unfinished analysis only if the remaining text starts with `<analysis>`. Preserve text following an inline quotation of that tag in plain prose. Finally trim whitespace and check for an empty body.

| Built-in response | Handling |
|---|---|
| Tool calls or empty extracted body | Reject. An unfinished `<analysis>` alone counts as empty |
| `<analysis>use <summary> tags</analysis><summary>REAL</summary>` | Take only `REAL` |
| `<summary>quote </summary> here</summary>` | Keep `quote </summary> here` |
| `Discuss <analysis> next` or `Discuss <summary> next` | Keep the entire sentence |
| Generation reached its length limit | Reject on normal paths. Only `api_overflow` may keep a usable body, marked incomplete and confined to this session |
| Body quotes `SUMMARY_END_MARKER` | Accept the quotation. On the [next compaction](../../agentao/context_manager.py#L2686-L2698) keep the prefix check and use `rsplit(marker, 1)` to remove the final framing marker and note |

Retain [host API validation](../reference/host-api.md#L413-L417), including the ban on the end marker. Scope truncation to the current built-in call so a previous result cannot mark a host summary incomplete.

**Keep a single commit.** Reject a [built-in response](../../agentao/context_manager.py#L2588-L2625) with nonempty `tool_calls` even when it includes text. Route invalid bodies through the [existing failure path](../../agentao/context_manager.py#L2290-L2321). Leave history and the project summary store unchanged. Keep current host validation and fallback rules.

After body validation and the cancellation check, assemble history once in [`commit_compaction`](../../agentao/context_manager.py#L1685-L1789), then call `save_session_summary` under existing MCP origin restrictions. Skip persistence when this built-in call hit its length limit and overflow recovery kept the partial body. A complete host summary on the next call remains eligible under the usual rules. Tool result copies stay independent.

### 3.2 Waive the expected savings check when removing old images

[Images cost zero estimated tokens by default](../../agentao/context_manager.py#L634-L659). In a review reproduction, a 4 MB image, a few short exchanges and five reads of 20,000 characters each led both manual and threshold compaction to skip before generation, leaving a 4,102,384-byte request. Overflow recovery reduced the same request to 103,842 bytes.

In [`prepare_compaction`](../../agentao/context_manager.py#L1536-L1577), inspect only the original prefix `to_summarize`. When it contains a non-text content block, waive the [10% check for `too_little_to_shed`](../../agentao/context_manager.py#L1353-L1388) on manual and automatic threshold paths. Text-only lists, images confined to the retained tail and images of the request in progress leave the check in force. The kept copy of that request is text only, so waiving the check would cost the turn its image. The `api_overflow` path already skips it. Keep trigger thresholds, legal split points, `nothing_to_shed`, host decisions and cancellation semantics unchanged.

**Keep before and after token counts in 0.6.0 and defer rejecting summaries on net savings.** The [current commit order](../../agentao/context_manager.py#L1725-L1780) saves the summary, clips the tail and only then measures `post_tokens`. Even a built-in-only guard would need to coordinate writes, saved copies and failure handling. A higher estimate alone will not send a host summary to the built-in fallback. This release adds no candidate commit step, error code, breaker rule or CLI message.

**Known risk.** The 10% check estimates removable history before accounting for the new summary and framing. A 16K simulation used ten alternating user and assistant messages, the first four at 1,600 ASCII characters each and the last six at 8,000 each. Automatic threshold compaction removed 1,600 tokens and a simulated summarizer returned 2,000. History grew from 13,600 to 14,073 tokens and the call succeeded. This example shows growth is possible on the automatic path. Its frequency remains unknown. After release, use [existing statistics](../../agentao/context_manager.py#L1779-L1788) to check for recurring `post_tokens >= pre_tokens` followed by another compaction on text-only tasks before deciding on a guard.

## 4. Stage 3 · Carry forward file hints in last-access order

Borrow [coding-agent's inheritance of file records](https://github.com/badlogic/pi-mono/blob/267cac78c/packages/coding-agent/src/core/compaction/compaction.ts#L60-L87) and reuse the [existing system hint](../../agentao/context_manager.py#L1760-L1770). Track only `read_file`. Leave write classification and file content caching out of scope.

1. In the messages being summarized, find the prior system hint starting with `[Files accessed before this summary`. Read `  - <path>` lines only from that hint. Ignore lookalike lists in user messages and summary bodies.
2. Merge [newly summarized reads](../../agentao/context_manager.py#L2340-L2389) in call order. Skip empty paths and paths containing CR or LF. Move repeated paths to the end and keep the last ten. Count calls still in the verbatim tail only when they enter a later summary.
3. Keep the current format. Commit, cancel or clear paths with history. A path records an attempted read. It cannot establish success or freshness. Recheck the relevant range before precise edits when needed.

The [host decision context](../../agentao/context_manager.py#L2225-L2236) also receives inherited paths in `recently_read_files`. The field type and count limit stay unchanged.

If two successive compactions move A, B and then C, D out of the verbatim window, the second hint should list A through D even when the generated summaries name no files. After A through J followed by A and K, evict B and keep C through J, A, K.

## 5. Acceptance tests and post-release evaluation

Keep the stage 1 working tree implementation. Use two remaining PRs, one for stage 2 followed by one for stage 3. The cases below can use simulated responses.

| Test entry points | Required coverage |
|---|---|
| [Estimation](../../tests/test_context_manager.py#L491-L506), [prior summaries](../../tests/test_summarization_quality.py#L155-L186) | Both sides of 100K, intact text over 8,000 characters when it fits, both ends when it does not, cumulative omissions and framing cost |
| [Parallel reads](../../tests/test_compaction_parallel_run.py#L220-L238), [large requests](../../tests/test_request_too_large_413.py#L208-L225) | Full commit clips 11 of 16 large results, fallback can clip all. Cover batches of one to five, unknown limits, host veto, failed saves, pairing, MCP pointers and send counts |
| [Expected savings before generation](../../tests/test_compaction_parallel_run.py#L1116-L1137) | Run the old image and five large results from §3.2 through manual and threshold compaction. Expect one built-in call, removal of the image and five intact results. Move the image to the tail or omit it. With projected savings still below 10%, expect `too_little_to_shed` and zero calls |
| [413 with an image](../../tests/test_request_too_large_413.py#L239-L252), [real compaction](../../tests/test_request_too_large_413.py#L340-L351) | Put an old large image in the summarized prefix. Simulate a 413 followed by acceptance of the smaller request. Use the real coordinator and assert one full compaction, one retry and zero breaker failures even as estimated tokens rise. Check that a 413 alone does not strip images from the retained tail |
| [Truncation](../../tests/test_compaction_truncated_summary.py#L80-L110), [host fallback](../../tests/test_compaction_control_plane.py#L364-L399) | Cover the quoted tags in §3.1, a body after unfinished analysis and an analysis fragment alone. Check session-only partial bodies, text after quoted markers on the next compaction, and no summary writes on cancellation or failure |
| [Persistence](../../tests/test_context_manager.py#L252-L268), [host summaries](../../tests/test_compaction_control_plane.py#L336-L354) | A response with tool calls fails even if it has text. Accept a truncated overflow body, then a complete host summary. Only the latter is saved once when eligible |
| [File hints](../../tests/test_compaction_control_plane.py#L466-L484) | Verify both orders in §4, host-visible paths, forged lists, path newlines, cancellation and clear. Check constraints and pending work across five compactions |

**Documentation.** Update [Unreleased in CHANGELOG.md](../../CHANGELOG.md#L8-L10) with each PR. Stage 2 also updates the [expected savings rule in CLAUDE.md](../../CLAUDE.md#L216). Keep the stage 1 overflow documentation and the existing host rejection conditions.

**Budget raised before the 0.6.0 release.** A live test on a 40K window read a guide and 32 reports. The model read files again and again, and some results had the wrong format, because the summary input had lost the guide. A simulation with that data at 1,000 characters / 10% kept 13 of 32 reports, none whole, and dropped the guide.

- The transcript budget is now half of the window, at most 32,000 tokens and never less than a tenth of the window. On `api_overflow` it stays a tenth, because the provider's window can be smaller than the configured one.
- A tool result keeps 2,000 characters. The notice says that the cut is only in the summarizer's copy.
- The kept request and the host summary keep their old limits (`_summary_body_allowance`).

Live result, 30 runs of that task on one model (`deepseek-v4-1-flash-261214`), before and after: mean score 0.826 → 0.971 (difference +0.145, 95% interval +0.028 to +0.288), turns stopped by the doom-loop guard 3 → 0, compactions per run 6.7 → 3.7, input tokens 23.4M → 12.4M. The second figure includes 1.5M for the summarizer; the first does not include it. The two rounds did not run at the same time. Other tasks, models and windows are not measured.

**Evaluate prompts and budgets after release.** In a 40K window with 20 simulated reads, the earlier 1,000 characters / 10% covered 14 results but missed all markers at character 1,500. At 2,000 characters / 15%, 11 results and 11 markers survived. At 2,000 / 20%, 15 results and 15 markers survived. More detail per result can reduce file coverage.

Hold model and tasks fixed. Test file conclusions in the prompt, analysis blocks, transcript budget and tail size separately. Compare task score, total tokens, compaction count and repeated reads of unchanged ranges at 40K and 256K. Count necessary verification separately. If the transcript budget changes again, preserve the current request and host body allowances and update the [budget contract test](../../tests/test_compaction_control_plane.py#L484) and [orchestration plan](compaction-orchestration-plan.md#L785-L789) together. Defer background compaction, event storage and file content caching.
