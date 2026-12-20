---
status: partial
shipped_in: "0.5.28"
---

# Letting a Stop hook see the turn's tool calls

**Status:** Partial. Written 2026-12-18, revised after review the same day. Step 1 (the recipe and example plugin, #749) and the ACP gap that step 3 names (#748) shipped in 0.5.28; step 2 (`prompt_id`) is open.
**Audience:** agentao maintainers; plugin authors who want to check a final answer against what the agent did.
**Origin:** #737 (the agent said six assertions passed, but no tool executed code). The prompt half of #737 is PR #746.
**Companion:** `stop-hook-turn-tool-calls.zh.md`.

## 1. Problem

The reporter of #737 asked for a check that compares claims such as "I ran" or "all tests passed" in the final answer with the tool calls the agent actually made, and that has the agent correct the answer when no call matches.

A Stop hook is the right place for this check. It fires when the turn is about to end, it receives `last_assistant_message`, and under `claude-code@profile-1` it can continue the turn with `decision: "block"` and a `reason`. The follow-up goes to the model as a user message (`chat_loop/_runner.py`, the `force_continue` branch). The reentry cap is 8 under the profile, and `stop_hook_active` tells the hook that it is in a reentry.

What the Stop hook cannot see is the other half of the comparison: **which tools ran in this turn, with what input, and how they ended.** `build_stop` sends `transcript_path: null` (`plugins/hooks/_payload.py`, `_profile_payload.py`). G7 of the conformance plan chose `null` on purpose: agentao writes no continuous transcript, and a path to a file that lags the session is worse than a null that a hook can branch on.

This note decides how a Stop hook gets that information.

## 2. What already exists

Four facts, checked in the source and, where marked, by a run:

1. **Tool hooks see most executions, one call at a time.** `PostToolUse` and `PostToolUseFailure` fire for each tool call the parent agent executes to an end (`runtime/tool_executor.py::_dispatch_post_tool_hook` / `_dispatch_post_tool_failure_hook`). Under the profile, the payload carries `session_id`, `tool_name`, the full `tool_input`, `tool_use_id`, and on success `tool_response` (a string). `UserPromptSubmit` fires once at the start of each turn (`_runner.py::run` → `_dispatch_user_prompt_submit`), and not on a Stop reentry.
   - **Not every call gets a Post hook.** A denied call, a call cancelled before it starts, and a sync or async call cancelled while it runs all skip both Post hooks (`tool_executor.py`, the `cancelled_reason` and `async_cancel_outcome` short-circuits). What the hooks see is evidence of execution that the runtime observed, not a complete list of attempts.
   - **A call that ends `ok` did not necessarily succeed at its task.** The shell tool reports a nonzero exit as text in the result (`Exit code: 1`, or `Signal: N`; `tools/shell.py`), and the executor still records the call as `ok` and fires `PostToolUse`. A run of `exit 1` through the real executor, shell tool and profile dispatcher gives `tool_response: "Exit code: 1"` on `PostToolUse`. A failing `pytest` looks the same.
2. **Hosts have two surfaces, and only one hides tool input.** The stable `HostEvent` contract redacts: `ToolLifecycleEvent` (`host/models.py`) "must not include full tool args, raw stdout/stderr…". The internal `AgentEvent` stream does not: `SdkTransport(on_event=...)` receives `TOOL_START` with the full `args` (`tool_executor.py`). The developer guide marks that stream as outside the host stability boundary (`developer-guide/en/part-6/6-observability.md`, the entry-point table). An embedding host can therefore build the same check today, on an interface that may change between versions. An ACP client gets the raw input in `tool_call` updates.
3. **The ACP server loads no plugin hooks.** The default ACP factory is `embedding.build_from_environment()`, which never sets `_plugin_hook_rules`. Only the interactive CLI (`cli/app.py`) and `agentao run` (`cli/run.py`) call `_load_and_register_plugins`. Verified by a run: with a real Stop plugin in a trusted temporary project, the default factory loaded 0 rules on both `session/new` and `session/load` (1 after a manual call to the CLI's registration function). The #737 session ran under `agentao --acp`, so no Stop hook could have run there, whatever the payload carried.
4. **Under ACP, tool hooks would carry no session id.** Only the CLI paths copy the session id to `agent.tool_runner._session_id` (`cli/app.py`, `cli/run.py`, `cli/session.py`, `cli/commands/sessions.py`). The same run found it `None` on both ACP paths. Loading plugins in ACP without this would leave the tool events and the Stop event unable to agree on a session.

## 3. Options

### A. Add a turn tool-call list to the Stop payload — rejected

For example, `turn_tool_calls: [{tool_use_id, tool_name, tool_input, status}]`.

- `agentao-v1` is frozen. A new field is a behaviour change on a frozen contract.
- The profile's input rule is "a field upstream does not define is not sent at all" (`_profile_payload.py` docstring, conformance plan §5.3). Upstream's Stop has no such field. Sending it would make a third contract.

### B. A real `transcript_path` — deferred

Write a session JSONL continuously and send its path on every event. This is the upstream answer: Claude Code's `transcript_path` is a live `<session>.jsonl` (`docs/reference/hooks-probe-2.1.251.md` §F).

- It is a new component. It needs a write point on every history change (including compaction, Stop reentries and restores), a retention policy and a redaction policy. Replay already keeps content verbatim, and a second verbatim copy needs a reason.
- **It does not give upstream compatibility.** A script written for Claude Code parses Claude Code's record shape, and agentao's would differ. A hook would still need agentao-specific parsing.
- For this use case it is more than needed: the hook only needs this turn's calls, and option D provides them with far less stored data.

Revisit if a second use case needs history beyond the current turn.

### C. A Python turn-review controller for embedding hosts — deferred

A keyword-only `Agentao(..., turn_reviewer=)`, shaped like `compaction_controller=`. It gets a structured record of the turn (final text, tool calls with input and status, sub-agent calls) and returns accept or continue-with-message.

- Embedding hosts can already approximate it with `AgentEvent` (§2, fact 2), though not on a stable interface.
- It is a new public API with its own ordering against Stop hooks, its own reentry cap and its own replay semantics. Nobody has asked for it yet.

Revisit when an embedding host asks, or when the `AgentEvent` approach proves too unstable.

### D. Build a ledger from existing hooks, then close the gaps — recommended

A plugin can already assemble the turn's evidence itself:

| Hook | Action |
|---|---|
| `UserPromptSubmit` | Start a new ledger for `session_id` (truncate the file). |
| `PostToolUse` | Classify the call and append one record (below). |
| `PostToolUseFailure` | Append one record with `call: "error"`. |
| `Stop` | Read the ledger and compare it with `last_assistant_message`. If a claim has no supporting record and `stop_hook_active` is false, return `{"decision": "block", "reason": "<what to correct>"}`. Delete the ledger when the hook lets the turn end. |

**Record two outcomes, not one.** A record holds the call's status and, separately, the result of the check that the call ran:

```json
{"tool_use_id": "…", "tool_name": "Bash", "kind": "test",
 "call": "ok", "check": "failed", "summary": "Exit code: 1"}
```

- `call` is `ok` or `error`: did the tool run to an end.
- `kind` is the plugin's classification of what ran: `test`, `exec` (code run some other way), or `other` (`find`, `ls`, a file read…).
- `check` is `passed`, `failed` or `unknown`. For the shell tool (`Bash` in the profile payload, aliased from `run_shell_command` in `plugins/hooks/_alias.py`), the exit status is the **last** line of `tool_response`, after the `STDOUT:` and `STDERR:` sections (`tools/shell.py`). A final `Exit code: N` or `Signal: N` line means `failed`. For example, a failing `pytest` gives:

  ```text
  STDOUT:
  F ...
  1 failed in 0.01s

  Exit code: 1
  ```

- A missing failure line does not prove that the check passed. The shell tool also returns plain strings for a timeout, a start failure and a background start, and none of these says how the check ended. Record `passed` only when the call is `ok`, `kind` is `test` or `exec`, the command ran in the foreground, and the result has no final status line and no timeout or start-failure text. Everything else is `unknown`.
- A "passed" claim needs a record with `check: "passed"`. A "ran" claim needs a record of `kind` `test` or `exec`. A `find` does not support either, and a failing `pytest` does not support "passed".

**Store as little as possible.** The full `tool_input` can hold credentials, file bodies and sensitive commands, and a one-shot `agentao run` per session would leave a file behind each time. Option B was deferred for exactly this reason, so D must not recreate it:

- By default, store only the fields above. `summary` is the first status line, not the output. Do not store `tool_input` or `tool_response`. A plugin that needs more must opt in and document it.
- Keep the ledger under the plugin's own state directory, one file per `session_id`, created with mode `0600` in a directory with mode `0700`.
- Delete the file at `Stop` when the turn ends, and at `SessionEnd`. At `SessionStart`, delete files older than a fixed age (for example 24 hours). This cleans up after a crash or kill, when neither hook ran.
- Each hook runs as its own process. A single short `O_APPEND` write per call keeps parallel tool results from interleaving.

The **claim detection** (which words count as "ran", which commands count as a check) stays in the plugin. That is deliberate. Every heuristic has false positives and false negatives, and the cost of each depends on the user's models and languages. The runtime should not hardcode one (see the #737 analysis in PR #746).

**Known limits of the ledger:**

- It records execution that the hooks observed (§2, fact 1). A call cancelled mid-run leaves no record. That errs toward asking for a correction, which is the safe direction.
- It cannot see sub-agent tool calls. A child `Agentao` has no hook rules, so its calls fire no `PostToolUse`. The parent's `agent_*` call is in the ledger, but its `tool_response` is the child's answer, not the child's calls. Hooks in sub-agents are a separate decision (trust, cost, reentry) and out of scope here.
- Under the profile, the Stop payload has no `turn_end_reason`: `_profile_payload.py` drops it as agentao's own field, and a test pins that. The recipe cannot tell a turn that ended on `max_iterations` or `doom_loop` from a normal one. The cap of 8 reentries and `stop_hook_active` bound the cost.
- It works in the CLI and in `agentao run` only, until the ACP gap below is closed.

The pattern has two more gaps that need runtime changes:

1. **No turn correlation key.** The ledger depends on hook order: `UserPromptSubmit` must run before the turn's first `PostToolUse`. That holds today, but nothing in the payload states it. Upstream's `prompt_id` is exactly this key: a UUID per prompt, *"absent until the first user input"*, the same on every event of that prompt. G7 left two choices for agentao: "mint a real prompt id, or omit the field". **Step 2 mints one.** It is a field upstream defines, so the profile's input rule allows it. Under `agentao-v1` nothing changes.
2. **ACP loads no hooks and passes no session id to tool hooks** (§2, facts 3 and 4). This is the gap that would have blocked the #737 reporter. Loading plugins in ACP sessions crosses the project-trust work (T1–T5): plugins can come from the project, and an ACP client opens projects without the CLI's prompts. **Step 3 opens it as its own issue.**

## 4. Plan

| Step | Change | Contract effect |
|---|---|---|
| 1 | Developer guide (en + zh): a "check claims against tool calls" recipe with the four hooks and the record format in §3 D, a minimal Python script, the storage rules and the known limits. Add an example plugin under `examples/` with a test that runs turns through the real executor and dispatcher (cases below). | None |
| 2 | Mint `prompt_id` per user input and send it under the profile (scope below). Update `_profile_payload.py`'s docstring, the §5.3 matrix and its G7 row. | Profile: one upstream field becomes present. `agentao-v1`: none. |
| 3 | New issue: *ACP: Load plugin hooks for trusted sessions and propagate session IDs to tool hooks.* Acceptance: rules load on `session/new` and `session/load`; an untrusted project loads no project-provided hooks, and user-level hooks remain available; tool hooks and the Stop hook of one session carry the same `session_id`; two concurrent sessions do not see each other's ids or rules. | Separate. |

Step 1 does not depend on step 2. With step 2, the recipe keys its ledger by `prompt_id` instead of relying on hook order.

**Cases for the step 1 test:**

| What ran | Model's claim | Expected |
|---|---|---|
| No check | "all tests passed" | One continuation |
| Only `find` | "all tests passed" | One continuation |
| `pytest`, nonzero exit | "all tests passed" | One continuation |
| `pytest`, zero exit | "all tests passed" | No continuation |

Also check that the ledger file is gone after a turn that ends normally, and that no record contains `tool_input`.

**Scope of `prompt_id` in step 2.** The probe of Claude Code 2.1.251 shows it on `UserPromptSubmit`, `PreToolUse`, `PostToolUse`, `Stop` and also on `SessionEnd` (`hooks-probe-2.1.251.md` §F), and absent on `SessionStart` before the first input. The probe did not capture `PreCompact` or `PostToolUseFailure`. Default for agentao: after the first user input, send the current prompt's id on every event, `SessionEnd` and `PreCompact` included. Before you implement, check upstream's current hooks reference for these two. If agentao leaves either one out, record that as a deliberate divergence in the §5.3 matrix.

## 5. Tests for step 2

- `prompt_id` is absent on `SessionStart` and on any event before the first input.
- After the first input it is present and equal on `UserPromptSubmit`, every `PreToolUse` / `PostToolUse` / `PostToolUseFailure` of that turn, and every `Stop` including reentries. It is also present on `PreCompact` and `SessionEnd`, unless step 2 records a divergence.
- Two consecutive turns have different ids.
- `agentao-v1` payloads are byte-identical before and after the change.
- A `/goal` continuation gets a new id, because it is a new `chat()` call. Check whether a background-notification turn goes through `run()` before you write its test.

## 6. Open question

- Should `prompt_id` match the id in agentao's own telemetry, as upstream's does with OpenTelemetry `prompt.id`? Only if agentao's OTel export gains a prompt id. Otherwise the field stays hook-local, and the docs must say so.
