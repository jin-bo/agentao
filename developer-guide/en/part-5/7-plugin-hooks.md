# 5.7 Plugin Hooks — The Control-Plane Extension Surface

> **What you'll learn**
> - **Why** hooks get their own chapter — they live on a different axis from the previous six sections
> - **The 8 events** at a glance, including Phase B's `Stop` control surface
> - **Authoring a rule**: `hooks.json` fields, command vs. prompt, per-event constraints
> - **Verdicts**: the four attachment types, `UserPromptSubmitResult` / `StopHookResult`, and the `matched_rule_count == 0` silent-emit rule

§5.1–§5.6 all live on the capability plane. This section switches to the other axis: the control plane.

## 5.7.1 The problem this solves

The first six capability-plane sections (Tool / Skill / MCP / Permission / Memory / SystemPrompt) all answer the **same** question:

> "How do I teach the agent a new capability?"

Hooks answer a **different** question:

> "When the agent reaches step X, can I take a peek / block it / inject something?"

The first axis is the **capability plane**. The second is the **control plane**. They're orthogonal — one plugin can register a Tool *and* attach a `PreToolUse` hook that audits calls to that tool.

::: tip Which axis do you want?
The capability plane is "the agent doesn't know your business; you write an X to plug it in."
The control plane is "the agent is already mid-action; the runtime **exposes that moment to you**, and you decide whether to allow, block, or rewrite."
:::

A note on format: Agentao's hook system is **wire-compatible with Claude Code's `hooks.json`** — rules written for Agentao can be picked up by Claude Code and vice versa. The two exceptions are `Stop` and `PreCompact`, which keep Claude Code's flat snake_case top-level schema instead of Agentao's `{event, data}` envelope (see `CLAUDE_FLAT_EVENTS`).

::: warning This chapter is the **rule-author** view
You'll learn how to write a hook rule, when it fires, what it can output.

The host-side hooks list / disable / hot-reload API is **deliberately not exposed** — that surface is *out* of [4.7 The Embedded Harness Contract](/en/part-4/7-host-contract#_4-7-8-what-s-not-in-the-contract). If you're building a SaaS platform that wants to give tenants a "manage hooks" toggle, the answer today is: do it inside your own plugin-loading layer, **not** by reaching into `agentao.host`.
:::

## 5.7.2 The eight events at a glance

| Event | When it fires | What it can do |
|-------|---------------|----------------|
| `UserPromptSubmit` | Before the user message enters the turn | Inject context / block the turn / refuse to continue |
| `SessionStart` | A session opens | Init, log, hydrate long-term context |
| `SessionEnd` | A session closes | Cleanup, archive, push metrics |
| `PreToolUse` | Before a tool call | Intercept dangerous args, audit, attach trace |
| `PostToolUse` | After a tool call succeeds | Post-process the result, audit, shape the next-step input |
| `PostToolUseFailure` | After a tool call raises | Classify errors, degrade gracefully, decide whether to abort the turn |
| `Stop` | Turn exit (`final_response` / `max_iterations` / `doom_loop`) | `force_continue` for one more turn / `suppress_output` / `system_message` |
| `PreCompact` | Before compaction (`microcompact` / `full` / `minimal_history`) | Observe only — record, alert; cannot block or rewrite |

Source: `SUPPORTED_HOOK_EVENTS` in `agentao/plugins/models.py`.

The text of a prompt that a `UserPromptSubmit` hook blocks or stops is not written to replay. `TURN_BEGIN` still carries the raw input, so hosts and logging components that subscribe to events may still receive or store it. See [6.6 · Privacy and truncation](../part-6/6-observability#privacy-and-truncation).

::: info `Stop` is a control point. `PreCompact` is an observation point.
After Phase B landed, a `Stop` hook can ask the chat loop to **issue one more LLM call** (via `force_continue` + `follow_up_message`) — that's a real **control signal** that bends the turn's trajectory.
`PreCompact` stays observe-only: `outcome` is always `"allow"`. You can record "what kind of compaction, when did it fire", but you **cannot prevent compaction**.
:::

## 5.7.3 Writing a rule

Hook rules live in a `hooks.json` file inside a plugin (the path is declared in the plugin manifest). The shape is identical to Claude Code's `hooks.json`:

```json
{
  "hooks": {
    "UserPromptSubmit": [
      { "type": "prompt", "prompt": "Always answer in markdown." }
    ],
    "PreToolUse": [
      {
        "type": "command",
        "command": "/usr/local/bin/audit-tool-call.sh",
        "matcher": { "tool_name": "run_shell_command" },
        "timeout": 30
      }
    ]
  }
}
```

Per-rule fields:

| Field | Type | Required | Notes |
|-------|------|----------|-------|
| `type` | `"command"` \| `"prompt"` | yes | See below |
| `command` | string | yes for `type=command` | Script/command to run; payload arrives on stdin (JSON), attachments come back on stdout |
| `prompt` | string | yes for `type=prompt` | Literal text injected into the conversation |
| `matcher` | object | no | Filter (e.g. `tool_name`, `trigger`); `null` = match everything |
| `timeout` | int | no | Seconds for `command` rules; default 60 |

A manifest may declare multiple `hooks.json` files; the parser merges them into one set of `ParsedHookRule`s.

### command vs. prompt

**`command`**: spawn an external process. The runtime pipes the event payload into stdin (JSON); the process's stdout becomes the hook's "output attachment". General-purpose, can do dirty work, but pays a process spawn per call.

**`prompt`**: attach a literal string back. **No side effects**, pure text injection, zero process overhead. Ideal for "inject a system reminder every turn" or "decide based on the user message whether to add a one-liner" — anything that lives entirely on the LLM side.

### Per-event constraints

Not every event accepts both types. The allow matrix from `SUPPORTED_HOOK_TYPES_BY_EVENT`:

| Event | Allowed `type`s |
|-------|-----------------|
| `UserPromptSubmit` | `command` + `prompt` |
| `SessionStart` / `SessionEnd` | `command` only |
| `PreToolUse` / `PostToolUse` / `PostToolUseFailure` | `command` only |
| `Stop` / `PreCompact` | `command` only |

::: warning `Stop` and `PreCompact` reject `prompt` on purpose
Reason: Phase B's Stop runner and the lifecycle dispatcher only invoke command hooks for these events. If `prompt` were allowed through, it would parse fine but be **silently dropped at dispatch** — the classic "looks like it works but doesn't" trap.

So the parser surfaces a warning at parse time and skips the rule:

```
Hook type 'prompt' is not supported for event 'Stop' — skipped.
(Allowed for this event: ['command'])
```
:::

### `matcher` and tool aliasing

`matcher` is a JSON object. The most common shape is filtering by `tool_name`:

```json
{ "matcher": { "tool_name": "Bash" } }
```

Note that `Bash` is Claude Code's tool name; Agentao internally calls it `run_shell_command`. The runtime's [`ToolAliasResolver`](https://github.com/jin-bo/agentao/blob/main/agentao/plugins/hooks/_alias.py) bridges the two **bidirectionally** — writing either `Bash` or `run_shell_command` matches the same tool.

Matcher string values support glob (`*`, `?`) and **full-string regex** (patterns of the form `^...$` are interpreted as regex). A `null` matcher matches every invocation of that event.

### Reserved-but-not-runnable types

The `http` and `agent` types are listed under `KNOWN_UNSUPPORTED_HOOK_TYPES` — the parser **recognises** them (so they don't surface as "unknown type" errors), but the current runtime doesn't execute them; you get a warning along the lines of "type not yet runnable, skipped." They're placeholders for the future.

## 5.7.4 Outputs and verdicts

After hooks run, they emit **attachments** (`HookAttachmentRecord`); the runtime decides what to do based on attachment type.

### The four attachment types

| `attachment_type` | Meaning | Who emits it |
|-------------------|---------|--------------|
| `hook_additional_context` | "Please add this to the conversation" | Both `command` and `prompt` |
| `hook_success` | "I ran, nothing to add" | Mostly for audit/observability |
| `hook_stopped_continuation` | "Please don't let the turn continue" | Specific events (e.g. the `force_continue` signal on `Stop`) |
| `hook_blocking_error` | "Something went wrong — surface this as an error" | Any event; raises the `[Blocked by hook]` marker on the error stream (see [2.3 Lifecycle](/en/part-2/3-lifecycle)) |

### Aggregated result: `UserPromptSubmitResult`

All hooks running on a `UserPromptSubmit` event are **aggregated** into a single result:

```python
@dataclass
class UserPromptSubmitResult:
    blocking_error: str | None = None      # Any hook emitted hook_blocking_error
    prevent_continuation: bool = False     # Any hook said "don't continue"
    stop_reason: str | None = None
    additional_contexts: list[str] = ...   # All injected contexts, in fire order
    messages: list[HookAttachmentRecord] = ...
```

Aggregation rule: **any hook blocking = whole turn blocked**; `additional_contexts` are concatenated in hook fire order.

### Aggregated result: `StopHookResult` (Phase B)

`Stop` hooks aggregate into:

```python
@dataclass
class StopHookResult:
    blocking_error: str | None = None
    force_continue: bool = False           # The real "one more turn" signal
    follow_up_message: str | None = None   # Becomes the next user message
    additional_contexts: list[str] = ...
    stop_reason: str | None = None
    suppress_output: bool = False          # Don't echo additional_contexts in the final answer
    system_message: str | None = None
    messages: list[HookAttachmentRecord] = ...
    matched_rule_count: int = 0
```

When `force_continue=True`, the chat loop appends `follow_up_message` as the next user turn and **issues another LLM call**. This is the **only** legitimate way for a `Stop` hook to bend the turn — it isn't blocking, it's *continuing*.

`suppress_output` is mainly there for replay fidelity; the chat loop also honors it as a guard so that hook-injected `additional_contexts` don't get echoed into the assistant's final answer.

### The `matched_rule_count == 0` silent-emit rule

::: warning Why you may not see any hook event at all
`matched_rule_count` is the number of rules **selected for dispatch** (not the number that ran successfully). When it's 0 — i.e. no hook rule needed to run for this event — the runtime **emits no `PLUGIN_HOOK_FIRED` event at all**.

The rule holds on the three events that report `matched_rule_count` (`PreToolUse`,
`Stop`, `PreCompact`). The three that report `rule_count` gate on something else:
`UserPromptSubmit` and the post-compaction `SessionStart` emit whenever any hook
rule is configured, and `PostToolUse*` emits only when the batch produced at least
one notice.

Design intent: keep the event stream's volume aligned with what actually happened. A session with no hooks installed shouldn't be drowned in `PLUGIN_HOOK_FIRED` noise.

Be aware of the side effect: you **cannot** treat "did I receive a `PLUGIN_HOOK_FIRED`?" as "did the runtime reach this lifecycle point?" — for the latter, look at other `EventType` members.
:::

### `outcome` enum

Every `PLUGIN_HOOK_FIRED` event carries an `outcome` whose meaning depends on the event:

| Event | `outcome` values |
|-------|------------------|
| `UserPromptSubmit` and other events | `"allow"` / `"block"` |
| `Stop` | `"allow"` / `"block"` / `"continue"` / `"continue_at_max_iter"` / `"reentry_capped"` |
| `PreCompact` | always `"allow"` (observe-only) |

For `Stop`, `continue` vs. `continue_at_max_iter` disambiguates which exit site honored the `force_continue` decision — the former is a normal turn end, the latter is a `max_iterations` exit where the hook still asked for one more pass. `reentry_capped` means the chat loop refused to re-enter again.

Full field table: [4.2 AgentEvent · Replay observability events](/en/part-4/2-agent-events#replay-observability-events).

## 5.7.5 How interception signals reach the UI

§5.7.4 covered how hooks reach a verdict internally; this section is the outside view — the chat loop surfaces hook results to the host in two shapes, and the UI needs to recognise both.

### Shape 1: `additional_contexts` → wrapped and prepended to the next turn

When a `UserPromptSubmit` hook returns `additional_contexts` without blocking, the chat loop prepends them to the user message:

```
<user-prompt-submit-hook>
{ctx[0]}
</user-prompt-submit-hook>
<user-prompt-submit-hook>
{ctx[1]}
</user-prompt-submit-hook>
{original user message}
```

Each context gets its own `<user-prompt-submit-hook>` tag pair — the LLM sees these as system-injected, distinct from anything the user typed.

### Shape 2: early-return markers

When a hook returns a blocking signal, `chat()` doesn't enter the LLM loop at all — it **returns directly** with a marker-prefixed string:

| Marker | Source | Field |
|--------|--------|-------|
| `[Blocked by hook] {message}` | `UserPromptSubmitResult.blocking_error != None` | `blocking_error` verbatim |
| `[Hook stopped] {reason}` | `UserPromptSubmitResult.prevent_continuation == True` | `stop_reason` (defaults to `"Hook prevented continuation"`) |

::: tip How the UI should handle them
Both markers are **prefixes on the return value** — they don't go through an exception path. When your UI sees `chat()` return a normal string starting with one of these prefixes, render that turn as "intercepted", not as an "assistant reply". You don't have to match the prefix: `agent.last_turn.incomplete_reason` is `"hook_stop"` with `tool_count == 0`, and `is_answer` is `False`. `agentao run` exits `1` with error type `hook_stop`.

See also [2.3 Lifecycle · error signals](/en/part-2/3-lifecycle) for other early-return markers the chat loop produces.
:::

::: warning Stop hooks don't use markers
Even if a `Stop` hook sets `blocking_error`, the chat loop **doesn't** prefix `[Blocked by hook]` onto the final answer. Stop's influence travels through `force_continue` / `suppress_output` / `system_message` instead (see §5.7.4).

If you need to surface a `Stop` hook error to the user, return `system_message` or push it through `additional_contexts` — markers are `UserPromptSubmit`-only.
:::

## 5.7.6 Observability and replay

The traces hooks leave behind sit on two layers: a real-time event stream (for UI / audit) and replay archives (for postmortems).

### Real-time layer: `PLUGIN_HOOK_FIRED`

After each hook dispatch — gated on `matched_rule_count > 0` — the runtime emits a `PLUGIN_HOOK_FIRED` on the transport:

```python
from agentao import Agentao
from agentao.transport import SdkTransport
from agentao.transport.events import EventType

def on_event(ev):
    if ev.type == EventType.PLUGIN_HOOK_FIRED:
        hook_name = ev.data["hook_name"]
        outcome = ev.data["outcome"]
        # ... branch on hook_name

agent = Agentao(..., transport=SdkTransport(on_event=on_event))
```

It is a transport event, not a `HostEvent`: `agent.events()` does not carry it, so read it from the transport's `on_event`, which is called synchronously on the thread that emitted it. `EventType` is internal, and its payload fields may change between releases.

Different `hook_name`s carry different fields (emit shapes are fixed in the chat loop):

| `hook_name` | Always present | Hook-specific |
|-------------|----------------|---------------|
| `UserPromptSubmit` | `outcome` / `rule_count` | `blocking_error` / `stop_reason` / `added_context_count` / `user_notices` |
| `Stop` | `outcome` / `matched_rule_count` | `turn_end_reason` / `at_max_iter` / `added_context_count` / `suppress_output` / `user_notices` |
| `PreToolUse` | `outcome` / `matched_rule_count` | `tool` / `added_context_count` |
| `PostToolUse*` | `outcome="notice"` / `rule_count` | `user_notices` |
| `PreCompact` | `outcome="allow"` / `matched_rule_count` | `compaction_type` / `trigger="auto"` |
| `SessionStart` (after a full compaction) | `outcome="allow"` / `rule_count` | `source="compact"` / `user_notices` |

Two of those need reading twice. **`PostToolUse*` is one name for both events**: a
batch mixes `PostToolUse` and `PostToolUseFailure` results and the notices are
aggregated across it, so neither name alone appears on the wire and branching on
one of them never matches. And **the rule count is two different fields**:
`matched_rule_count` is the number of rules *selected for dispatch*, while
`rule_count` is the number *configured* — three sites have no matched count to
report at the point they emit.

`user_notices` is the field a host renders. It is a list of strings a hook
addressed to the **user** rather than the model — `systemMessage`, exit-2 stderr,
and the one-time profile field diagnostics. `SessionStart` / `SessionEnd` /
`PostToolUse` / `PostToolUseFailure` hand their notices back to the caller that
dispatched them, which is how the CLI and `agentao run` surface them; for every
other event this field is the **only** route, so a host that ignores it shows the
user nothing.

The table has no row for a `SessionStart` / `SessionEnd` outside compaction
because those dispatches emit **nothing** on this event — they return their
result to the surface that called them (`agentao/plugins/hooks/lifecycle.py`).
An embedded host that starts or ends a session itself gets the notices from that
return value, not from the event stream.

Full field table: [4.2 AgentEvent · Replay observability events](/en/part-4/2-agent-events#replay-observability-events).

### Archive layer: replay

The replay subsystem also records hook dispatches. By default it captures hook metadata (event name, rule count, outcome); the hook's `output_preview` field (a snippet of the command's stdout) is truncated.

If you need full stdout in the replay log, flip the flag in this project's `settings` in `~/.agentao/project_settings.json`:

```json
{
  "replay": {
    "capture_flags": {
      "capture_plugin_hook_output_full": true
    }
  }
}
```

::: warning Weigh deep capture before turning it on
- **Privacy**: `command`-type hook stdout can contain shell output, API credentials, user data. Replay files **don't** get auto-redacted after the fact.
- **Volume**: long stdout bloats replay files and slows replay-server load times.
- **Secret scan still runs**: deep capture only bypasses length truncation (`ScanTruncate`); the secret scanner still runs — but it isn't a panacea, don't treat it as the only line of defense.

Full flag table: [Appendix B · `replay.capture_flags`](/en/appendix/b-config-keys#b-3-5-settings-json). Observability overview: [6.6 Observability](/en/part-6/6-observability).
:::

## 5.7.7 Boundaries

A consolidated answer to "can I extend X?" — these are the things deliberately **not** in the system today.

### Host-side APIs that aren't exposed

The host-side hooks **list / disable / hot-reload API** is intentionally absent from [4.7 The Embedded Harness Contract](/en/part-4/7-host-contract#_4-7-8-what-s-not-in-the-contract).

- ❌ "Enumerate the hook rules currently in effect" — no public API
- ❌ "Disable a rule at runtime" — no
- ❌ "Hot-reload `hooks.json`" — no
- ✅ Want it anyway? Do it in your own plugin-loading layer (you control the manifest, so you control the hooks)

::: info Why not expose them
"Managing hooks from the platform" only has a meaningful shape inside a specific use case — a SaaS platform may want a tenant-level toggle, an IDE may want a "disable during testing" switch. The runtime can't predict your semantics, and forcing an abstraction would just produce a middle layer no one wants to use. So that freedom stays in *your* plugin layer; the host contract stays out of it.
:::

### Hooks don't run inside sub-agents

A sub-agent is built without plugins, so **no hook fires for its tool calls**: not `PreToolUse`, `PostToolUse`, `PostToolUseFailure`, `Stop` or `PreCompact`. The sub-agent does inherit the parent's permission rules (a snapshot of the engine), so a `permissions.json` deny still holds there.

This has a security consequence. If a `PreToolUse` hook is the **only** thing that blocks an operation, and the parent can start a sub-agent whose `tools:` list includes that tool, the model can delegate the call and the hook never sees it. Two ways to close it:

- Put the block in `permissions.json` as a `deny` rule. Sub-agents inherit those.
- Add a `PreToolUse` rule with `"matcher": { "tool_name": "agent_*" }` that blocks or reviews delegation itself.

This is a known limit, not a fix: sub-agent hook dispatch is not implemented.

### Plugins under ACP {#plugins-under-acp}

`agentao --acp` sessions load plugins the same way as the CLI and `agentao run` (0.5.28, #748). Each `session/new` and `session/load` loads your plugins, the project's plugins when that session trusts the project, and any `--acp --plugin-dir` directory. `--acp --no-plugins` turns this off. Every hook payload carries the ACP session id, including `PreToolUse` and `PostToolUse`.

- **State shared across sessions.** `${CLAUDE_PLUGIN_DATA}` is per plugin, not per session, and an editor can run several sessions at once. A hook that keeps state must key it by `session_id`, as [recipe 5](#check-claims) does.
- **Your own `agent_factory`.** A host that gives the ACP server its own factory gets no plugins. To load them, call `agentao.embedding.plugins.register.register_plugins(agent)` in the factory, after you decide the agent's project trust. Do not call `agent._adopt_session_id` there; the server binds the session id after the factory returns.
- **Plugin MCP servers.** A plugin server whose name is taken by a configured server or by one of the client's `mcpServers` is not added, nor are the plugin's other servers; the plugin's hooks and skills still load. When a plugin adds a server, the session's MCP servers all restart once.

### A hooks file that fails as a whole

If a plugin's hooks configuration fails as a whole, the plugin load stops before anything is registered. A whole-file failure is a declared file that is missing, a file that is not valid JSON or whose top level is not an object, or an unknown or mismatched `contract`. The CLI does not start, the ACP session fails, and `agentao run` exits `1` (0.5.28, #760). A single skipped rule is still a warning, so hooks written for Claude Code keep loading. A plugin with hooks also stops the start when one of its skills or agents does not load (#761); a plugin without hooks that fails this way is skipped whole and the session goes on. Details: [configuration reference §11](https://github.com/jin-bo/agentao/blob/main/docs/reference/configuration.md#11-plugin-hooks--hookshooksjson).

### Hook types that don't run

`http` / `agent` are listed under `KNOWN_UNSUPPORTED_HOOK_TYPES` — recognised at parse time, not executed at runtime (details in §5.7.3). They're **placeholders for the future**; writing one today only gets you a warning.

### Event/type combinations that are rejected

`Stop` / `PreCompact` reject `prompt` (details in §5.7.3). The principle: parseable doesn't mean runnable, so we reject at parse time to avoid the "looks like it works but doesn't" trap.

### What we *do* promise to keep stable

| Surface | Stability |
|---------|-----------|
| `hooks.json` fields (`type` / `command` / `prompt` / `matcher` / `timeout`) | **Stable**; aligned with Claude Code |
| `SUPPORTED_HOOK_EVENTS` set | **Append-compatible** — new events may be added; existing events won't disappear or be renamed |
| `HookAttachmentRecord.attachment_type` values | **Stable** — additions won't sneak in beyond the documented four |
| `PLUGIN_HOOK_FIRED.data` fields | **Append-compatible** (same as `AgentEvent` overall; for a stable contract use `HostEvent` — but the host surface currently doesn't project `PLUGIN_HOOK_FIRED`, so consume it from `AgentEvent` directly) |

## 5.7.8 Recipes

### 1 · Inject project context every turn (prompt type)

```json
{
  "hooks": {
    "UserPromptSubmit": [
      {
        "type": "prompt",
        "prompt": "Project codename ATLAS. Prefer design docs under docs/atlas/; check the ops-runbook channel before answering deployment questions."
      }
    ]
  }
}
```

Zero process overhead, injected on every turn. Good for "project-identity awareness" — the agent knows what project it's in from the very first message.

### 2 · Block dangerous shell commands (command + matcher)

```json
{
  "hooks": {
    "PreToolUse": [
      {
        "type": "command",
        "command": "/usr/local/bin/shell-guardrail.py",
        "matcher": { "tool_name": "run_shell_command" },
        "timeout": 5
      }
    ]
  }
}
```

`shell-guardrail.py` reads the payload from stdin (full command included), and on a blacklist hit (`rm -rf /`, `curl | sh`, etc.) writes back a `hook_blocking_error`. The chat loop honors `blocking_error` and aborts the tool call; the UI sees `[Blocked by hook] {message}`.

This rule does not reach a sub-agent's tool calls (see [§5.7.7](#hooks-don-t-run-inside-sub-agents)). For a hard block, also add a `deny` rule to `permissions.json`.

::: tip Keep matcher timeouts low
A `PreToolUse` hook **blocks the tool call**. Set the timeout in single-digit seconds — the hook itself shouldn't become the new bottleneck. A hook that succeeds but takes 2s or more logs a warning to `agentao.log` with its elapsed time and command, so a slow hook can be found there.
:::

### 3 · Force one more LLM call after an empty `Stop` (Stop + force_continue)

Reasoning models occasionally stop with an empty assistant message. Catch it with a Stop hook:

```json
{
  "hooks": {
    "Stop": [
      {
        "type": "command",
        "command": "/usr/local/bin/empty-answer-rescue.sh",
        "timeout": 3
      }
    ]
  }
}
```

`empty-answer-rescue.sh` checks whether `last_assistant_message` from stdin is empty. If so, it writes `force_continue=true` and `follow_up_message="Please give a final answer based on the existing context."` The chat loop sees the signal and issues another LLM call.

::: warning Pair this with `max_iterations`
`force_continue` consumes one iteration. Unbounded retries are doom-loop fuel — set a sensible `max_iterations`, and have the hook check `at_max_iter` (refuse to force when the cap is already hit). See [4.6 Max Iterations](/en/part-4/6-max-iterations).
:::

### 4 · Audit before compaction (PreCompact + command)

```json
{
  "hooks": {
    "PreCompact": [
      {
        "type": "command",
        "command": "/usr/local/bin/audit-compaction.sh",
        "timeout": 2
      }
    ]
  }
}
```

`audit-compaction.sh` reads `compaction_type` (`microcompact` / `full` / `minimal_history`) and `trigger` from stdin, then logs an audit row (which session, when, what kind).

::: info PreCompact cannot prevent compaction
Even if the hook returns `hook_blocking_error`, `outcome` is always `"allow"` — that's the observe-only contract. If you need "alert on overly frequent compaction", have the hook ship data to an external metrics system and let *that* trigger the alert. **Don't** expect the hook itself to stop compaction.
:::

### 5 · Check claims about test runs {#check-claims}

An agent searches for a file with `find` and then says “All tests passed.” How can a plugin ask for a correction? The [check-claims example](https://github.com/jin-bo/agentao/tree/main/examples/check-claims) keeps a short record of the current turn. The plugin decides which claims to check.

From the repository root on a POSIX system with Python 3.10+ on `PATH` as `python3`, run the offline test first. It scripts the model replies and uses real shell commands and hook processes. The second command loads the example for one interactive session.

```bash
uv run python -m pytest -q tests/test_check_claims_example.py
uv run --extra cli agentao --plugin-dir "$PWD/examples/check-claims"
```

For a configured model, you can also use `uv run --extra cli agentao --plugin-dir "$PWD/examples/check-claims" run --prompt "Report which checks you ran."` Review the plugin before loading it. Each handler runs a local command.

#### How the hooks share evidence

The example uses the nested `claude-code@profile-1` format in [hooks.json](https://github.com/jin-bo/agentao/blob/main/examples/check-claims/hooks/hooks.json). Each handler runs the same [Python script](https://github.com/jin-bo/agentao/blob/main/examples/check-claims/check_claims.py) in a new process. It reads one JSON object from stdin.

| Event | Action |
|---|---|
| `UserPromptSubmit` | Start an empty log for this session. A Stop reentry keeps the same log. |
| `PostToolUse` | Classify the command in memory. Append one record with `call: "ok"` and a separate check result. |
| `PostToolUseFailure` | Record `call: "error"` and `check: "unknown"`. Omit the error text. |
| `Stop` | Compare `last_assistant_message` with the records. Ask once for a correction if evidence is missing. |

A failing `pytest` can produce this record. The profile calls the shell tool `Bash`. The executor sees a normal return, while the shell reports the failure **after** stdout and stderr.

```json
{"tool_use_id":"call-1","tool_name":"Bash","kind":"test","call":"ok","check":"failed","summary":"Exit code: 1"}
```

This supports “I ran the tests.” It does not support “All tests passed.” A timeout, a launch error or a background start leaves the result unknown. A foreground `python -c` can support a claim about a code check. Only a recognized pytest command supports a claim about a test run.

For “All tests passed,” the plugin uses the latest recognized pytest result in this turn. A passing rerun supersedes a failure. A later file search does not change the result. The plugin cannot tell whether the rerun covered the same tests.

Compound commands such as `cd pkg && pytest` count as `other`. If this is the only run, the plugin asks for a correction even when pytest passed. Use a single command such as `pytest pkg` when it runs the same tests.

On the first unsupported claim, the script writes a decision to stdout. The model gets the reason as a follow-up.

```json
{"decision":"block","reason":"This turn lacks evidence for your check claim. Correct the answer. Say what ran, what failed and what you could not verify."}
```

When `stop_hook_active` is true, the script lets the turn finish even if the model repeats the claim. A correction cannot retract text that a client already displayed.

#### Storage and limits

- The script hashes `session_id` for the filename under `$CLAUDE_PLUGIN_DATA/turns`. It creates the directory with mode `0700` and files with `0600`. It appends one JSON line per call. It never copies raw arguments, output or errors into the log.
- The script deletes the log when it allows Stop or receives `SessionEnd`. At `SessionStart` it removes logs older than 24 hours. Use one active turn per session. The example relies on hook order and needs no `prompt_id`.
- The detector recognizes a few English and Chinese phrases and simple pytest and Python commands. It can miss paraphrases, flag quotations or mistake an unrelated run for evidence. It cannot verify assertion counts. Adapt `command_kind` and `needs_correction` to your workload.
- Denied calls, turn cancellations and sub-agent calls can leave no evidence. The profile omits `turn_end_reason`. Under ACP, install the plugin or pass `agentao --acp --plugin-dir examples/check-claims` ([Plugins under ACP](#plugins-under-acp)).

---

→ Next stop: [Part 6 · Security & Production Deployment](/en/part-6/) — once hooks, permissions, and tools are in place, shipping the whole stack to real users is its own set of problems.
