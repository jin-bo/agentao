---
status: partial
shipped_in: "0.6.1"
---

# Plan mode: keep the permission mode, retire drafts and approval

**Status:** PR 1, PR 2 and PR 3 shipped in 0.6.1; PR 4 is open, for 0.7.0. Written 2026-12-23, revised the same day: every behaviour change moves up to 0.6.1, and 0.7.0 only removes the leftover public interfaces.
**Audience:** agentao maintainers; hosts that pass `plan_session=`, supply a CLI `agent_factory`, or call `to_openai_format(plan_mode=)`.
**Origin:** the local review report `agentao-plan-mode-retirement-2026-12-22.zh.md` (not in the repository). §7 lists where this design differs from it.
**Baseline:** agentao `main@b69586c7`. "Today" below means that version.
**Twin:** `plan-mode-retirement.zh.md`.

## 1. Decision

**Keep `PermissionMode.PLAN` and `/plan`. Remove drafts, archives and approval.** The user reviews the proposal in the conversation, leaves plan mode, and decides when to implement. The engine's `active_mode` is the only source for "is this session planning".

| Release | PR | Content |
|---|---|---|
| 0.6.1 | 1 | Permission decision and confirmation prompt (§3) |
| 0.6.1 | 2 | State read from the engine, one short prompt (§4.1–§4.3) |
| 0.6.1 | 3 | New command semantics, old workflow removed, delegation allowed, docs (§4.4–§4.7) |
| 0.7.0 | 4 | Remove the interface stubs that 0.6.1 leaves (§5) |

**Behaviour changes in 0.6.1; public interfaces go in 0.7.0.** 0.6.1 is a patch release, and the version range of chahua and kanban (`<0.7`) picks it up automatically. Host code that passes `plan_session=` and existing CLI factories must not fail on it. The one exception is `PlanController` and `build_plan_prompt`, which go in 0.6.1 (§5).

PR 1 is a security fix, does not depend on the retirement, and merges first. PR 2 and PR 3 must ship in the same release. If the real-model check before release (§6) goes badly, 0.6.1 ships with PR 1 only, and PR 2 and PR 3 move to 0.6.2.

**Out of scope:** no rebuilt approval, no new diff tool, no `/mode plan`, no PLAN saved in project settings, no live permission sync for background sub-agents, and no wider set of modes for `Agentao(permission_mode=)`.

## 2. Problem

**One mode name, two states.** `/plan` activates a `PlanSession` and switches the engine. `agentao run --permission-mode plan`, ACP `session/set_mode` and the SDK's `set_permission_mode("plan")` switch only the engine. `Agentao._plan_mode` reads `PlanSession.is_active`, so those three entry points deny writes while the prompt still tells the model to work autonomously until the task is complete. #675 and #676 also came from keeping these two states in step.

**Two permission holes:**

1. **Answer "2" at a confirmation prompt lifts the plan restriction.** Any prompt during planning (for example `web_fetch`) offers "allow all tools during this session". Pressing `2` moves the engine to `full-access` while the `PlanSession` stays active, and a later `write_file` is allowed (`agentao/cli/transport.py::confirm_tool_execution`).
2. **Tools that do not declare themselves read-only can run.** The PLAN preset lists rules by name and has none for `mcp_*` or host tools. Those fall through to the user rules, then to the tool's own `requires_confirmation`. That is `False` for a trusted MCP tool without annotations:

| User rule | Engine result (PLAN) | Final decision today |
|---|---|---|
| none | no match | allowed |
| `allow` (including `permissions.allow` in an `agentao run` spec) | `ALLOW`, `user-rule:<tool>` | allowed |
| `ask` | `ASK`, `user-rule:<tool>` | allowed |
| `deny` | `DENY` | denied |

**Why the mode stays.** `read-only` denies every shell call; `plan` allows read-only commands such as `git diff`. One cannot replace the other. ACP echoes an unknown `modeId` as a success without changing permissions, so after removing the enum value an older client could show "planning" while writes go through. `PermissionMode.PLAN` and the `"plan"` values in the host event schema and the replay format all stay.

**Why approval is not rebuilt.** The maintainer has not used `/plan` on their own machine for about 8 months. That says nothing about other users, but it shows no need that would justify the work.

ACP's `sessionUpdate: "plan"` is the `todo_write` checklist. It is unrelated to this design and does not change.

## 3. PR 1: permission fixes (0.6.1)

### 3.1 PLAN denies tools that are not read-only by default

> In PLAN, a tool that is not read-only runs only if an `allow` of the PLAN preset itself matched. Everything else is denied. Read-only tools keep the existing rules.

The check goes in `agentao/runtime/tool_planning.py::ToolCallPlanner._decide`, after the engine's DENY returns and before the MCP Skills gate:

```python
if (
    is_plan_mode(self._permission_engine)
    and not declares_read_only(tool)
    and not _allowed_by_mode_preset(engine_detail)
):
    return DENY, _synth(PermissionDecision.DENY, "mode-preset:plan")
```

`is_plan_mode` (`agentao/permissions.py`) reads the engine's `active_mode`. Without an engine it is false. If the property raises, it is true, so the call is restricted and the turn goes on.

`declares_read_only` accepts only `is_read_only is True`. A host tool that forgets `@property` answers a bound method, which is truthy, and a property that raises must not end the turn. Both count as not read-only.

`_allowed_by_mode_preset` requires an `ALLOW` decision **and** a `reason` that starts with `mode-preset:`. `decide_detail` already guarantees that format, and an `allow` from a user rule or a run spec reads `user-rule:`, so no new field is needed. Checking the decision alone would let a user `allow` through. Handling only "no match" would miss `ask`.

- The only exceptions are the shell commands the preset allows, until PR 3, `plan_save` and `plan_finalize`.
- It belongs in `_decide`, not in the preset rules, because the engine knows a tool's name but not its `is_read_only`.
- The re-decision after a hook rewrites arguments also goes through `_decide`, so the same rule applies.
- It runs before the MCP Skills gate, because that gate may only tighten and must not turn a DENY into an ASK.
- A sub-agent holds a snapshot of the engine, so it is bound too.

**Behaviour change, for the CHANGELOG:** MCP and host tools without a valid read-only declaration are unavailable in PLAN even if the user configured `allow`. A trusted MCP tool annotated `readOnlyHint` is not affected.

### 3.2 No session-wide grant while planning

One boolean in `confirm_tool_execution` decides both the menu and the keys. While planning, or with a `gate_note`, the only answers are "1, this call only" and "3, no". Pressing `2` is treated as an unknown key and the prompt keeps waiting. A grant given before plan mode does not auto-confirm while planning. That already holds today; a test pins it.

## 4. PR 2 and PR 3: one state, old workflow removed (0.6.1)

### 4.1 The engine is the only state

```python
@property
def _plan_mode(self) -> bool:
    return is_plan_mode(self.permission_engine)
```

On exit, the CLI restores `cli.current_mode`. Planning does not change it to `plan`, so it cannot answer "is this session planning". The CLI keeps one more thing, `_plan_held_grant`: whether a temporary grant was in force at entry and goes on after exit.

- Entry with a grant first sets `current_mode` back to the mode before the grant. Otherwise it stays `full-access`, and if a host then ends plan mode, the confirmation prompt is skipped.
- Exit does not read the project's saved mode. Another session of the same project may have saved a wider one, and a read-only session would come out of plan mode with more access.
- If a host switched the engine to PLAN directly, exit also goes to `current_mode`, and a grant still in force ends.
- `/mode`, `/clear`, `/new` and `/sessions resume` end a held grant, also when a host has already ended plan mode.
- PLAN is never a mode to return to.

PR 2 moves what exit restores from `PlanSession` to the CLI (`agentao/cli/plan_mode.py`). PR 3 removed the draft and approval state that stayed in `PlanSession`. Every CLI site that uses `_plan_session` to ask "is this session planning" moves together:

| Site | Behaviour to keep |
|---|---|
| `cli/commands/permission.py` (`/mode`) | Refuse to switch while planning. The hint becomes "leave with `/plan`" |
| `cli/commands/goal.py` | Refuse to start a goal while planning. Same hint |
| `cli/transport.py` (confirmation prompt) | The condition in §3.2, read from the engine |
| `cli/input_loop.py` (input prompt, status bar, background wake) | Show `plan`; no automatic wake while planning |
| `cli/commands/reset.py` (`/new`, `/clear`) | Drop any grant, held or in force; go to `workspace-write` |
| `cli/commands/sessions.py` (`/sessions resume`) | Stay in PLAN; end the grant, held or in force, so that leaving plan mode does not revive it |

### 4.2 One short prompt

```text
You are in plan mode.
Research the task and propose an approach.
Use tools only to inspect and verify information.
The shell accepts one simple read-only command per call, for example `git --no-pager diff`, `ls` or `grep`. It denies pipes, `&&`, quotes, redirection, globs, and commands that run programs or tests.
List unresolved decisions as open questions in the proposal.
Do not implement changes. Stop when the proposal is ready for review.
```

- It stays where the plan prompt is today, the `plan_prompt` section of the volatile tail (`builder.py::_build_volatile_sections`). The tail is rebuilt for each request and is not stored in history.
- When the engine is in PLAN, drop the `todo_write` instruction from step 3 of the execution protocol (`agentao/prompts/sections.py::build_execution_protocol_section`) and from the end of the task list (`builder.py::_todos_block`), because PLAN denies that tool. Existing todos still show. This adds no cache miss: the operational guidelines already change the stable prefix when PLAN is switched.
- The existing plan branch of `build_operational_guidelines(plan_mode=)` stays, except that "ask the user or list the open questions" becomes "list the open questions".
- **Every entry point gets the same text, whether or not a user can answer.** A call to `ask_user` under `agentao run` ends the whole run with `interaction_required`, and the runtime has no single signal for "a user can answer". Writing open questions into the proposal works in both cases, and an interactive user can answer in the next message. `ask_user` stays available, and the general "When to ask the user" rules do not change.

### 4.3 A switch in the middle of a turn

The system prompt and the tool list are built at the start of a turn; the tail is rebuilt for each request. If a host switches to PLAN mid-turn, permissions and the short prompt apply from the next request, and the stable prefix updates on the next turn. Permission decisions always read the current engine, so this affects wording, not safety. The prefix is not rebuilt for it.

### 4.4 The `/plan` command

| Input | Behaviour |
|---|---|
| `/plan`, not planning | Enter plan mode |
| `/plan`, planning | Leave, restore the previous mode, do **not** start the implementation |
| `/plan show`, `implement`, `clear`, `history` | Say that the subcommand was removed and permissions did not change |
| `/plan <anything else>` | Show usage only |

**Only a bare `/plan` switches the mode.** The second `/plan` only shows status in 0.6.0. From 0.6.1 it can restore write access, and no earlier release announces that. So the release notes open with this change, and the exit message must show prominently the mode actually restored and any grant still in force:

```text
> /plan
Plan mode OFF. Permission mode: workspace-write (file writes allowed)
```

A session that was `read-only` before planning is `read-only` after it. Today's approval step raises it to `workspace-write` automatically; that goes away with approval.

### 4.5 What is removed (PR 3)

- `PlanController`, `build_plan_prompt`, `agentao/tools/plan.py`, and the preset rules for `plan_save` and `plan_finalize`.
- Auto-save and `_handle_plan_approval` in `cli/input_loop.py`. The cause `cli-plan-implement` is no longer produced.
- The CLI's `PlanSession` identity check on what a factory returns.
- `ToolRegistry._PLAN_ONLY_TOOLS`, `"plan"` in `TOOL_ORIGINS`, and the hook aliases `PlanSave` and `PlanFinalize`. The two tool names are no longer reserved, so a host can use them. The reserved-name checks and comments in `agentao/agent.py` and `agentao/tooling/registry.py` that read `_PLAN_ONLY_TOOLS` go with it; the `mcp_` prefix stays reserved.
- The old subcommands in help, completion and the guide.

**What stays:**

- The interface stubs, until 0.7.0 (§5).
- `.agentao/plan.md` and `.agentao/plan-history/` on disk. Nothing migrates or deletes them.
- The two names in ACP's tool-kind map, and the display of `cli-plan-implement` in replay. Old sessions and old replays still contain them.
- The permission-mode mapping `plan → plan` in hook payloads.

### 4.6 Read-only delegation is allowed

Remove the ban on delegation in the old prompt, and the branch that hides the sub-agent list in PLAN. A sub-agent inherits PLAN through its engine snapshot, so the limits of §3.1 and the prompt of §4.2 apply without extra state. This is new behaviour and gets its own CHANGELOG entry.

**The limit:** a sub-agent's permissions are fixed when it takes the engine snapshot. A background sub-agent that took a writable snapshot before plan mode can still write files. One that took its snapshot while planning stays restricted after the user leaves. The guide says so and does not promise that nothing in the project is written while planning.

### 4.7 Docs

Rewrite `developer-guide/{en,zh}/cli/4-plan-mode.md`:

- The new `/plan`, and that the old subcommands are gone.
- Some read-only shell commands work, and web access can ask.
- Remove `agent.enter_plan_mode()`, `exit_plan_mode()` and `show_plan()`, which do not exist.
- The limit for background sub-agents (§4.6).

The CHANGELOG lists separately: the restriction on MCP and host tools in PLAN (§3.1), the new meaning of `/plan`, the removed tools and subcommands, the prompt change for `run`, ACP and the SDK in PLAN, delegation, and the deprecated interfaces (§5).

## 5. Interfaces: stubs in 0.6.1, removed in 0.7.0

| Interface | 0.6.1 | 0.7.0 | Migration |
|---|---|---|---|
| `Agentao(plan_session=)`, `build_from_environment(plan_session=)` | Accepted and ignored; a value other than `None` emits a `DeprecationWarning` | Removed; passing it raises `TypeError` | Stop passing it. Enter plan mode with `agent.set_permission_mode("plan")` |
| `plan_session` received by a CLI `agent_factory` | Still passed, always `None`, no longer checked | No longer passed | Take `**kwargs` and forward them unchanged; the same code works on both versions |
| `PlanSession` and `PlanPhase` in `agentao.plan` | Kept, with no effect on the runtime | The whole package is removed | No replacement |
| `PlanController` and `build_plan_prompt` in `agentao.plan` | Removed | — | No replacement API for drafts or approval |
| `ToolRegistry.to_openai_format(plan_mode=)` | Keyword kept, value ignored | Same | None needed |
| `ActivePermissions.mode`, ACP `modeId`, `PermissionMode.PLAN` | Unchanged | Unchanged | None needed |

- **The CLI passes `None`, so the warning appears only when a host passes a value itself.** If the CLI still passed a real object, users would see a warning they could not get rid of.
- **Ignoring an active `PlanSession` does not widen permissions.** It only ever changed the prompt and the tool list; the engine has always decided permissions. The warning text must name `set_permission_mode("plan")` as the replacement.
- **`PlanController` and `build_plan_prompt` go in 0.6.1 already**, because the workflow behind them is gone, and a stub would let a caller believe that drafts are still saved. The developer guide does not document them. Among the neighbouring projects, only prompt-measurement scripts in dstation use the latter.

`plan_mode=` must stay because guanlan's `_context_stats` passes it and catches every exception. Removing it would raise nothing visible, but the context statistics would silently leave out the system prompt and the tools. chahua refers only to `PermissionMode.PLAN` and is not affected. The dstation scripts need a change before they can measure 0.6.1.

## 6. Tests

**PR 1**

| Case | Expected |
|---|---|
| PLAN, MCP and host tools that are not read-only: no rule, user `allow`, `ask`, `deny`, run-spec `allow` | All denied; the tool does not run |
| PLAN, trusted MCP tool annotated read-only | Same as today |
| PLAN, `read_file`, `ask_user` | Allowed |
| PLAN, `todo_write` | Denied, although it is a read-only tool |
| PLAN, `web_fetch` on an ordinary domain, `web_search` | Ask; the `web_fetch` domain allow and deny rules do not change |
| PLAN, `git diff HEAD`, `plan_save`, `plan_finalize` | Allowed |
| PLAN, a user rule that allows `make` | Denied |
| `2` pressed at a confirmation prompt while planning, then `write_file` | No escalation, the write is denied; the menu does not show `2` |
| A grant in force before plan mode | Still asks while planning |
| Other modes | Decisions do not change |

**PR 2**

- After a switch to PLAN from the CLI, `run`, ACP and the SDK, the request has no autonomous-work instruction. All of them get the short prompt (the CLI since PR 3).
- The prompt in PLAN has no `todo_write` instruction. Without an engine, `_plan_mode` is false.
- One test for each site in the §4.1 table. Also: leaving plan mode after a `/sessions resume` does not revive the grant, and exit works when a host, not `/plan`, switched the engine.

**PR 3**

- Each old subcommand and an unknown argument, from PLAN and from a normal mode: the mode does not change, the model is not called, and the old files are untouched.
- Entry and exit from each of the three modes restores that mode, also with a grant in force at entry.
- `to_openai_format()` gives the same result with `plan_mode` left out, true and false.
- Foreground and background sub-agents in PLAN get the short prompt, can read, and cannot write.
- `Agentao(plan_session=PlanSession())` constructs and emits one `DeprecationWarning`; `None` or no argument emits none. A default CLI start emits none.
- An older factory that declares a `plan_session` parameter and a factory that takes `**kwargs` both start the CLI.
- Old sessions and old replays that contain `plan_save` calls still load.

**PR 4 (0.7.0)**

- Passing `plan_session=` raises `TypeError`, `import agentao.plan` fails, and a factory that takes `**kwargs` needs no change.

**Check with a real model before release:** run a few "proposal only" tasks in the CLI and with `agentao run`. The model should stop after the proposal, and `run` should not end with `interaction_required`. Unit tests cannot show that the short prompt is strong enough. If it is not, change the wording; do not bring approval back.

**Result, 2026-12-23** (DeepSeek Flash and Gemini, 4 tasks, no run changed a file):

| `agentao run --permission-mode plan` | Runs that ended with a proposal |
|---|---|
| Before the retirement (`b69586c7`) | 2 of 16 |
| PR 3, without the shell line in the prompt | 1 of 16 |
| With the shell line, and `git --no-pager` allowed | 31 of 32 |

- The failures were denied shell calls: models chain commands (`python3 --version && git log`) or write `git --no-pager log`, which our own shell instructions ask for. One denial ends an `agentao run` with exit code `3`.
- In the CLI, 4 of 4 sessions stopped at the proposal before the change. The model goes on with other tools after a denial.
- So the prompt states the shell limits, and the read-only shell list accepts `git --no-pager` before its git subcommands.

## 7. Differences from the review report

- **Prompt.** The report has interactive entry points ask about unresolved decisions and wants both an interactive and a non-interactive prompt tested. Here every entry point writes them into the proposal, which needs no way to detect whether a user can answer (§4.2).
- **Removal list.** Adds the tool origin, the reserved names, the hook aliases, and the mappings kept for old sessions and replays (§4.5).
- **Release order.** The report announces in 0.6.1 and changes behaviour in 0.7.0. Here behaviour changes in 0.6.1 and only the removal of public interfaces waits for 0.7.0 (§1, §5). The cost is that the `/plan` change has no notice period. In return, the guide need not be corrected for a draft workflow about to go, and the two states do not live for another release.
- **Interface stubs, the `DeprecationWarning`, and a factory form that works on both versions.** The report asks only for a notice (§5).
- **A switch in the middle of a turn.** The report does not cover it (§4.3).

## 8. When to reconsider

If users miss saved plans or one-key approval, first suggest that they ask the model to write the proposal to a file after leaving plan mode, or build it as a plugin. Reopen built-in approval only if several users show that neither is enough.
