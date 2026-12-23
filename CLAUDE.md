# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

This file keeps the **rules and invariants that are easy to break**. The reasons for them are in the linked design docs, in module docstrings, and in the cited PRs and issues. Read those before you change a rule.

## Package Management

**Always use `uv` for package management.** Do not use pip:

```bash
uv sync                    # Install dependencies
uv add package-name        # Add a new dependency
uv run python script.py    # Run Python scripts
uv run --extra cli agentao # Run the CLI (the CLI needs the `cli` extra)
```

- Core dependencies are in `[project.dependencies]`. UI, fetch and tokenization dependencies are opt-in extras. Both wire SDKs (`openai`, `anthropic`) are core, imported lazily.
- A bare `pip install agentao` installs the library only. `pip install 'agentao[cli]'` is the smallest interactive CLI.
- The `[pdf]` / `[excel]` / `[image]` / `[crypto]` / `[google]` extras were removed (`docs/design/optimization-opportunities-review.md` T1.1).

## Running

```bash
./run.sh                              # Quick start (interactive)
uv run --extra cli agentao            # Interactive CLI
uv run --extra cli python -m agentao  # Same, via module entrypoint
uv run --extra cli agentao run --prompt "..."  # Non-interactive automation (M0)
uv run agentao --acp --stdio          # ACP server (Issue 12); --acp / --login need no `cli` extra
```

`agentao run` is the canonical non-interactive surface. Its exit codes are `0` ok, `1` runtime, `2` invalid usage, `3` permission/interaction, `4` max iterations, `130` interrupted (SIGINT), `143` terminated (SIGTERM). See `agentao/cli/run.py` and `docs/reference/configuration.md`. `agentao -p "..."` is a thin shim over `agentao run`.

## Testing

```bash
uv run python -m pytest tests/       # Default suite
uv run python -m pytest tests/ -n logical  # Parallel (pytest-xdist): CI on Windows, and on Linux for PRs (pushes to main stay serial)
uv run python -m pytest -m slow      # Clean-install smoke tests (needs `uv build` first)
uv run ruff check .                  # Lint gate — required CI check
(cd developer-guide && npm ci && npm run docs:build) && python3 scripts/check_guide_anchors.py developer-guide  # Guide pages + anchors — CI job
```

- The default run excludes `slow` (`addopts = "--tb=short -m 'not slow'"`). CI runs it in the **build** job (Python 3.12, after `uv build`). It is a required check too.
- **`ruff check .` is a required check. A green pytest run is not enough before you push.**
  - Defect rules only: `E9`, `F401`, `F402`, `F405`, `F811`, `F821`. Rules and scope are in `pyproject.toml`, so the command matches CI.
  - `F401` does not apply under `agentao/`, because embedders use those re-exports.
  - Suppress a finding with a reason (`# noqa: F401 — pytest fixture injection`). Never use a bare `noqa`.
  - Why the gate selects `F405`: `docs/design/lint-gate.md`.

## Configuration

```bash
cp .env.example .env       # Edit with OPENAI_API_KEY, OPENAI_BASE_URL, OPENAI_MODEL
```

[docs/reference/configuration.md](docs/reference/configuration.md) gives the paths, schema, defaults and precedence of every config file: `.env`, the user's project settings (`~/.agentao/project_settings.json`; a project `.agentao/settings.json` is never read), `permissions.json`, `mcp.json`, `acp.json`, `skills_config.json`, `AGENTAO.md` and the memory DBs.

## Architecture

Agentao is an **embedded agent harness**. One runtime drives the interactive CLI, `agentao run` and the ACP server. Hosts can also embed `Agentao(...)` directly. The boundary between the host-facing contract and the internal runtime is load-bearing. See `docs/design/embedded-host-contract.md` and `docs/reference/host-api.md`.

> **Do you embed Agentao into a *different* project?** Read `docs/guides/embed-for-agents.md`. This `CLAUDE.md` and `AGENTAO.md` are for work inside the Agentao repo.

### Subpackage map

| Path | Purpose |
|---|---|
| `agentao/agent.py` | `Agentao`: sync `chat()`, async `arun()`. The constructor wires the LLM, tools, skills, plugins, permissions and replay. |
| `agentao/runtime/` | Per-turn machinery: `ChatLoopRunner`, `ToolRunner` (plan / execute / format / sanitize), `run_llm_call`, model and provider switches. |
| `agentao/llm/` | `LLMClient` (retry and logging shell) over a wire adapter. See *LLM wire protocols*. |
| `agentao/compaction/` | `types.py` (the contract, **stdlib-only imports**) and `coordinator.py` (`CompactionCoordinator`). `__init__.py` must never re-export `coordinator`. See Common gotchas. |
| `agentao/host/` | **Public host contract**: `HostEvent`, `ToolLifecycleEvent`, `SubagentLifecycleEvent`, `PermissionDecisionEvent`, `EventStream`, `ActivePermissions`, `TextDelta` / `TurnOutcome`. The last two are items of `Agentao.astream()` and never go into replay. `TurnOutcome` is in the stdlib-only `agentao/outcome.py`, because any import under `agentao.runtime` loads the chat loop. |
| `agentao/embedding/` | Host-side construction: `build_from_environment()`, `permission_loader`, `sessions`, `plugins/` (manifest loader, validators, MCP merge, resolvers). |
| `agentao/plugins/` | The plugin **runtime** only (models, hooks, validators). The loader is in `embedding/plugins/`. The hook subsystem is in `plugins/hooks/`. |
| `agentao/permissions.py` + `permissions_hardline/` | `PermissionEngine` and the command floor. `_scanner.py::hardline_check()` runs `generic_floor()` on **every** dialect, then the PowerShell table (`_windows.py`, `_powershell.py`). The pattern table compiles on first use (`_patterns.py::_hardline_patterns_compiled`, #505). |
| `agentao/cli/` | Interactive CLI package: `app.py` (`AgentaoCLI`), `entrypoints.py`, `run.py`, `commands/`, `subcommands.py`, `diagnostics_cli.py`. |
| Supporting | `prompts/` (`SystemPromptBuilder`), `agents/` (sub-agents), `plan/`, `capabilities/` (with `process.py::run_captured`), `tooling/registry.py::register_builtin_tools`, `security/`, `context_manager.py`. Sessions: `embedding/sessions.py`. |

`security/` holds `secret_scan.py`, `path_policy.py`, `unicode_tags.py` and `url_policy.py`. `url_policy.py` has paired sync and async surfaces, but only **one** copy of the policy.

### Tool system

All tools inherit from `Tool` (sync) or `AsyncToolBase` (async) in `agentao/tools/base.py`. One `ToolRegistry` registers both kinds. `AsyncToolBase` dispatches on `runtime_loop` with a `CancellationToken`.

- **`web_fetch` is the only built-in `AsyncToolBase`**, because it drives the async Playwright API. `WebSearchTool` stays sync. `WebFetchTool.execute()` is a sync wrapper that blocks a running loop by construction (a test pins it).
- **Registration is in `tooling/registry.py::register_builtin_tools()`**, not in `agent.py`. `tools/goal.py` is not registered by default. The CLI injects it while a `/goal` is active.
- **The registry records the origin at registration** (`ToolRegistry.register(origin=)`, default `host`, read with `.origin(name)`). Never infer the origin from the class (#256).
- **A new in-repo registration site must pass its origin.** Else the runtime treats its tools as host tools.

**Sub-agents execute from one registry.** At spawn, the child gets the parent's live registry, narrowed to the `tools:` list of its definition (`agents/tools/_wrapper.py::_narrow_tools`, `_inherit.py`, #238). The runtime swaps the contents **in place**, because the runner and the planner hold the registry object.

- **Built-ins** are the child's own instances, bound to the parent's `filesystem` and `shell`.
- **The child's `MemoryManager` is its own, in memory** (`_child_memory_manager`, #234), and it gets no `memory_dir=`. A sub-agent reads no memory, writes no memory file outside the workspace, and leaves no summary in the parent's store. Its briefing is `parent_context`; it reports facts worth keeping to the parent.
- **`mcp_*`** tools are the parent's instances, on the parent's connections. The child connects nothing (#239).
- **Skills** come from `SkillManager.child_view()` at spawn. They are derived and never re-scanned (#254). `active_skills` starts empty and stays the child's.
- **A host tool reaches a sub-agent only if it declares `copies_to_subagents`** (default `False`), as one `copy.copy` per spawn (`docs/design/host-tool-injection.md`). The check fails closed. These are left out, each with a warning:
  - a tool without the declaration.
  - a copy or a declaration that raises.
  - a declaration that is a bound method (a missing `@property`).
  - a `__copy__` that returns `self` or a tool with a different name.
- The declaration does not outrank the `tools:` list. **The child never gets** agent tools or plan tools.
- **Permissions:** the child's engine is `parent_engine.snapshot()`, never a re-read of `permissions.json`. Install it with `ToolRunner.set_permission_engine`, because the planner holds its own reference. A **background** sub-agent gets `SdkTransport(confirm_tool=lambda *_: False)`.
- `NullTransport` approves everything, with one exception. It refuses a confirmation that the MCP Skills gate asked (`transport/confirmation.py::gate_note`). A callback-less `SdkTransport` and a `build_compat_transport()` without `confirmation_callback` also refuse it.

**Tool-name repair uses spelling, never similarity** (`runtime/name_repair.py`, #261). The docstring gives the full reasoning.
- Normalise padding, case, separators, camelCase and a trailing `Tool` suffix, on both sides.
- Answer only on an exact match. Fail closed on a tie.
- **Do not use `difflib`.** A near-miss name must never reach a withheld tool.
- Known residual: `x_tool` resolves to an offered `x`.

**Confirmation and permissions:** `runtime/tool_planning.py::_decide` has three tiers, in this order:
1. The **read-only mode preset** returns `DENY` for any tool that is not read-only, before the engine runs (`mode-preset:read-only`). A `permissions.json` allow cannot override it.
2. Then the engine runs for **every** tool call. `ALLOW` and `DENY` are final. Rules can match `mcp_*` by name, also for tools whose `requires_confirmation` is `False`.
3. Only an engine `ASK` or no match falls through to the tool's `requires_confirmation`. That attribute is a fallback, not the trigger.

The engine does **no file I/O**. `embedding/permission_loader.py::load_permission_rules()` reads `(rules, sources)` and passes them in. The default presets allow common docs domains and deny SSRF targets (`localhost`, `127.0.0.1`, `169.254.169.254`, …).

### Permission modes

Use `/mode read-only | workspace-write | full-access` to change modes. To enter `plan`, use `/plan` (or `--permission-mode plan` on `agentao run`), not `/mode plan`.

- `read-only`: blocks write and shell tools. It allows `activate_skill` and `todo_write`. This mode has **two switches**: the runner flag and the engine mode. `ToolRunner.readonly_active` honours either.
- `workspace-write`: allows file writes and safe shell, and asks for web. This is the default.
- `full-access`: allows all tools without a prompt.
- `plan`: the LLM plans and does not execute. **The engine's `active_mode` is the only state** (`permissions.py::is_plan_mode`; CLI: `cli/plan_mode.py::in_plan_mode`). Never ask `PlanSession` or `cli.current_mode` whether a session is planning: `current_mode` stays the mode to go back to. Design: `docs/design/plan-mode-retirement.md`.

**Every switch goes through `runtime/permission_mode.py::apply_permission_mode`.** Hosts call it as `Agentao.set_permission_mode(mode, cause=)`.
- It moves both switches.
- It emits `READONLY_MODE_CHANGED` (only on a real flip), then `PERMISSION_MODE_CHANGED`.
- A new entry path must call this helper. Never call `engine.set_mode` alone, because it records nothing.

Callers and their `cause`: `/mode` (`cli/app.py::_apply_mode`, `"cli"`), leaving plan mode (`_apply_mode(cause="cli-plan-exit")`), ACP `session/set_mode` (`"acp"`), `agentao run` (`"run"`), `/plan` entering plan mode (`"cli-plan"`), the answer "2" at a confirmation prompt (`"cli-allow-all"`), approving a plan (`"cli-plan-implement"`), `/clear` and `/new` (`_apply_mode(cause="cli-reset")`), `/sessions resume` ending that grant (`"cli-resume"`). `/plan` entering plan mode, the answer "2", approving a plan and `/sessions resume` do not use `_apply_mode`, because they must not save the mode. `/permission` names the last cause as the mode's source (#668), so a new entry path needs its own cause.

**Exception: a starting state emits nothing.**
- `Agentao(permission_mode=...)` and `build_from_environment(permission_mode=...)` go through `_set_initial_permission_mode`.
- `permission_mode=` refuses `"plan"`, builds `PermissionEngine(rules=[])`, and cannot be combined with `permission_engine=`.
- ACP's `current_mode_update` is a different notification, for the client. Do not use one in place of the other.

### System prompt composition

**The model gets its instructions in two messages. The second message is not in history.**
- `agent.py::_build_system_prompt()` builds the stable prefix. The prefix is byte-identical across the turns of a session and ends at `<memory-stable>`. `builder.py::_build_sections()` sets the order. Plan mode suppresses the available agents.
- `agent.py::_build_volatile_tail()` builds the volatile tail: the active-skills block (task lines and pointers; a skill's body only when no sync ran), todos and the plan prompt (`_build_volatile_sections()`). It wraps them in one `<system-reminder>` and appends it to the **outgoing request** as a trailing `user` message.

Invariants (`docs/design/llm-api-adapters.md` §2.3):
- **`messages_with_system` is the persistent prefix, never the request.** Only one place appends the tail: the `_send` in `_call_llm_with_overflow_recovery`.
- **The tail is for the request only.** History never stores it. The date/time and background-notification reminders and the `Skill loaded` / `Skill no longer active` notes (#552) go into history on purpose.
- **Record the Tier-1 token anchor against the persistent prefix**: `record_api_usage(prompt_tokens, len(persistent), tail_tokens=est(T))`. `tests/test_volatile_tail_request.py` pins this.
- **The date/time is in neither message.** It is a `<system-reminder>` at the start of the user message (`chat_loop/_runner.py::run`). `tests/test_date_in_prompt.py` pins this.

**Prompt-cache breakpoints are opt-in** (`LLM_PROMPT_CACHE=anthropic` / `prompt_cache=`). A request gets at most 3 `cache_control` markers. The adapter's `build_request` places them **copy-on-mark** (`llm/_cache_control.py`), so a marker never enters history. Never infer this setting from a URL or a model name.

### Compaction

Design: `docs/design/compaction-orchestration-plan.md`. Six entry points hand off to one `CompactionCoordinator` (`agent.compaction_coordinator`):

| # | Entry point | `kind` | `reason` |
|---|---|---|---|
| 1 | Microcompaction (`runtime/chat_loop/_compaction.py`) | `microcompact` | `microcompact_threshold` |
| 2 | Threshold full (same file) | `full` | `compression_threshold` |
| 3 | API overflow, rung 1 (`runtime/chat_loop/_runner.py`) | `full` | `api_overflow` |
| 4 | API overflow, rung 2 (same file) | `minimal_history` | `api_overflow_after_compression` |
| 5 | Manual `/compact` (`cli/commands/compact.py`) | `full` | `manual_cli` |
| 6 | API overflow, standalone clip (`runtime/chat_loop/_runner.py::_clip_tool_results_on_overflow`), at most once | `microcompact` | `api_overflow` |

**Ownership:** the coordinator decides whether to run, whose summary to take, and what to emit. `ContextManager` does every content transform, and neither imports nor holds a coordinator. Shared types are in the neutral `types.py`.

**The pipeline:** `compress_messages` has four steps:
1. `prepare_compaction` is pure. It does **no SQLite write and does not touch `agent.messages`**.
2. Decide.
3. Summarize.
4. `commit_compaction` does the two SQLite writes and sets the new list.

`_run_compaction` owns all three failure-counting points.

**The circuit breaker:** its state stays in `ContextManager`, and the coordinator never touches the counter.
- Three consecutive automatic failures pause the threshold tier.
- `manual_cli` and `api_overflow` run as half-open probes (`_PROBE_REASONS`). A success or `clear_history()` closes the breaker.
- The public entry is `Agentao.compact()`.

**What counts as a summary** (`_summarize_formatted`, `_format_summary`):
- A response with tool calls, or with only an unfinished `<analysis>`, is no summary. It takes the empty-summary failure path.
- The body can quote `<summary>`, `</summary>` and `SUMMARY_END_MARKER`. An opening tag starts the body only where it opens a line, or where the response ends with the closing tag. Take the last closing tag, and split a carried summary at the **last** marker.
- A summary cut off at the token limit is refused, except on `api_overflow`. There it carries `SUMMARY_TRUNCATED_NOTE` and is not saved to `summary_store`. Pass that as `commit_compaction(truncated=)`, never read `last_summary_truncated` there: it outlives a compaction and would mark a host's summary.

**Events:** `skipped` emits nothing. `CONTEXT_COMPRESSED` fires only on `success`. `COMPACTION_SETTLED` fires on `success | cancelled | failed`.

**Turn cancel:**
- In-turn entry points pass the turn's token to the summarizer. `_run_compaction` checks it before it summarizes.
- **It checks again before the empty-summary failure count and before the commit.** A cancelled retry returns an empty summary, and that must not charge the breaker.
- A cancel raises `AgentCancelledError`. History stays the same, and no event fires.

**The control plane:**
- Command hooks run first (`dispatch_pre_compact_decision`, first cancel wins). `compaction_controller=` (keyword-only) runs only if every hook allowed.
- **Anything but an explicit cancel means allow. A raise also means allow.**
- Only the controller can give `provide_summary`.
- A cancelled threshold compaction enters a latch, per `(kind, reason)`. `runtime/turn.py` clears the latch each turn.
- A cancelled overflow returns the provider's context-length error.

**The kept request** (`compaction/request.py`, `ContextManager._request_to_keep`):
- When the surviving window holds no request and does not end on the model's final answer, the full compaction and the last rung put the turn's newest request back in the result.
- A request is a `user` message that opens with the runner's exact date reminder (a turn, or a `new_instruction` at the iteration cap). Never widen this to "any leading `<system-reminder>`": background notes and Stop hook follow-ups have one, and they can hold text the user did not write.
- The request also stays in the summary input. Crystallization skips the kept copy.

**A run of parallel tool results** (#625, `ContextManager._walk_back_split`):
- When no safe cut exists at or after the start, the cut walks back to the assistant that opened the run, if that assistant is at index 2 or later. At index 0 or 1, the result is `skipped` / `nothing_to_shed` when only the request or scaffolding comes before the run (a first request that fans out), else `no_safe_split`. That walk-back overrides the kept window and any keep-token budget.
- **The model has not read the results at the end of history** (`_unread_tool_results`). No compaction clips them, except on `api_overflow`, and even then the full compaction keeps the 5 most recent. The one filter is `_microcompactable_indices`, so the clip, `microcompact_would_mutate` and `tool_results_to_clip` agree. A test of the clip by age must end its history on a model reply, or a "not clipped" assertion passes by default.
- `prepare_compaction` writes no file. On `api_overflow`, `commit_compaction` clips, and each clipped result names a saved copy (`clipped_result_saver`, `tool_result_formatter.py::save_clipped_result`). MCP skill content gets no copy.
- A `413`, or a `400` that states a request-body byte limit (`is_request_too_large_error`), does not get entry point 6, because it does not say that tokens are the problem.

**The file hint** (`_extract_recently_read_files`): the 10 paths read last, latest last, carried over from the previous hint. Read carried paths only from that system message, never from a user message or a summary. Skip a path with a line break. A path records an attempted read, not a success.

**A cut with nothing to shed** (#623, `_nothing_to_shed`): when the older half holds only what an earlier compaction wrote, or only a request whose copy costs as much, `prepare_compaction` returns `skipped` / `nothing_to_shed`. This is not a failure, because history changes once the model replies.

**A cut that sheds too little** (#629, `_too_little_to_shed`): a full compaction that would shed less than `MIN_SHED_RATIO` (10%) of history returns `skipped` / `too_little_to_shed`, before any summarizer call. The size usually sits in a kept batch the model has not read. Shed is the summarized half less what comes straight back (the kept request, scaffolding, skill state notes), plus what clipping takes out of the kept window. `api_overflow` is exempt, because commit clips the unread results too. A summarized half that holds an image is exempt as well: images count as zero tokens, so the estimate cannot see what removing one saves. The image of the request in progress does not count: its kept copy is text only. A summary can also cost more than it sheds; the outcome is still `success` (§3.2 of `docs/design/compaction-recovery-and-continuity.md`).

**The last rung is not a plain tail slice. Do not simplify it back to one.**
- `_minimal_history_start` repairs the boundary, so the window never opens on a `role: "tool"` message.
- Trailing `Skill loaded` / `Skill no longer active` notes do not count toward `keep_tail` (#552). They stay in the window, but the window also keeps a real message before them. The full compaction's kept window and its token budget skip them the same way (`prepare_compaction`).
- The repair drops leading results first. Only if that empties the window does it step back to the assistant that made the calls.
- `prepare_minimal_history` reports the effective count.
- `minimal_history_would_help` returns `skipped` when no cut is useful.
- At this rung, the runner returns the context-length error on **any** result that is not success.

**The overflow ladder** (`docs/design/compaction-recovery-and-continuity.md` §2.3) resends at most twice, and never sends an unchanged request again:
- Rung 1 is the full compaction. Its commit clips older results but keeps the 5 most recent whole, because the summary alone is often enough.
- Entry point 6 also clips the most recent results (`clip_recent=True`, passed only by the coordinator for `microcompact` / `api_overflow`). It runs when rung 1 did not succeed, or as the last step when it would shed more than minimal history (`clip_sheds_more_than_minimal_history`). A large result in the window is not enough: the size can be in a message that only minimal history drops. An image that minimal history would drop also decides for minimal history, because images count as zero tokens unless the host prices them. A skill's latest `Skill loaded` note and the activation result of an active MCP skill do not count as shed, because the runner syncs an active body back. An older copy and the body of a deactivated skill do count. `no_valid_minimal_cut` cannot decide that: after a full compaction there is always a boundary and a summary to cut.
- If neither rung 1 nor the clip changed history, go straight to minimal history without a resend.
- A host's cancel at any step returns the latest provider error. A turn cancel during a resend stays a cancel.

**Two token units:** `CONTEXT_COMPRESSED.pre/post_est_tokens` include the system prompt. `COMPACTION_SETTLED.pre/post_tokens_history` exclude it. Never wire one into the other.

**Two windows:**
- `max_tokens` is the value the host configured. It reads back unchanged.
- `effective_max_tokens = min(configured, observed, reported)`. A parsed overflow error gives `observed`. `llm.model_input_limit` gives `reported`. Both can only make the window smaller.
- **Every internal budget uses the effective value.**
- `get_usage_stats()['max_tokens']` and the ACP `session/set_model` echo return the configured value.
- `parse_observed_context_limit` adopts no value unless it is certain.

- `ContextManager.compress_messages()` is the legacy wrapper. Tests pin its signature. It bypasses the control plane and the probe policy.
- **Summarizer input** (`_format_for_summary`):
  - The budget (`_summary_input_budget(reason)`) is half of the window, at most 32,000 tokens, never less than a tenth of the window. On `api_overflow` it is the tenth.
  - Text that goes back into history (the kept request, a host's summary) uses `_summary_body_allowance()`, a tenth. Never give it the larger budget.
  - A cut in a tool result says that only this copy is shorter. Without that, the summary blames the tool and the model reads the file again in parts.
  - `<previous-summary>` is outside the newest-first eviction pool.
  - The carried summary uses at most half the budget, tags included. Carry plus live uses at most the whole budget. Under its half it stays whole; past it both ends stay, half each. Do not add a character cap: it cut off the next step.
  - The surviving transcript is always a **contiguous suffix**.
- `keep_recent_token_ratio` and `image_token_estimator` default to `None`. They are opt-in.

### Skills

The skill manager discovers skills in `skills/`. Each subdirectory has a `SKILL.md` (frontmatter `name:` / `description:`) and optional `references/*.md`.
- **Activation does not inline the references.** It lists them by absolute path for `read_file` (`skills/manager.py::activate_skill`).
- `available_skills` holds all skills, `active_skills` those of this session. Activate with the `activate_skill` tool or `/skills activate <name>`.
- `skills_registry.json` (`skills/registry.py`) loads leniently and saves strictly. A save:
  1. re-reads the file under a `filelock`.
  2. merges only the changes of this instance.
  3. swaps the file in with `os.replace`.
  4. refuses to overwrite a file that it cannot read.
- The lock does not serialize two processes that replace the same skill directory.
- **The available-skills catalogue renders only when the agent has `activate_skill`** (`prompts/builder.py::_available_skills_block`). No such gate applies to the active-skills block.
- **A skill's body is in history, not in the tail** (#552, `docs/design/skill-body-in-history.md`, `docs/design/mcp-skill-body-in-history.md`). `ChatLoopRunner._sync_skill_state` appends what `SkillManager.skill_state_messages` reports: a `Skill loaded` message or a `Skill no longer active` notice.
  - **Only each skill's latest state message counts.** Never test whether an equal copy appears anywhere in history (A → B → A).
  - Sync before the request is estimated, and again after any compaction that replaced history (the loop, both overflow rungs and the 413 retry).
  - The loaded message carries no `Task:`, or a restore duplicates the body. It escapes `</system-reminder`, or ACP replay leaks the rest.
  - **The active set decides the effective state.** An MCP skill whose latest `activate_skill` result holds its current held bytes needs no state message; that result supersedes older ones. A load record is a state message or a result `provenance.mcp_activation_name` reads. A refused or failed activation is not one.
  - **An MCP skill's state message is MCP content.** Its name starts with `mcp:` and it ends with a whole-line origin marker. Its origins are the labels actually found on it (`server=`, the marker, the parsed name). Never add a helper's fallback `*`. A marker inside the quoted SKILL.md text (a local body, or an MCP `<mcp-skill>` block) is content, not provenance. A restore withholds its body and keeps its first line (`embedding/sessions.py::withheld_state_message`).
- **The catalogue lists active skills too, and it must continue to do so** (0.4.27). The catalogue is in the cached prefix. It can change only when the *enabled set* changes, never on activation. `tests/test_skills_prompt.py` pins this.

### Memory system

Long-term memory is Markdown files. `MemoryManager` (`agentao/memory/manager.py`) holds session summaries only. Guide: `developer-guide/en/part-5/5-memory.md` (hosts) and `developer-guide/en/cli/6-memory.md` (CLI). Design: `docs/design/file-based-memory.md`.

| What | Path |
|---|---|
| Memory files (`memory/files.py`) | `~/.agentao/memory/user.md`, `.../projects/<name>-<hash12>.md` |
| Session summaries (`memory/summaries.py`) | `~/.agentao/memory/projects/<name>-<hash12>.sessions.jsonl`, one JSON line per successful compaction, except a truncated summary or one made from MCP skill content |

- Session summaries: `MemoryManager.summary_store`, picked by `memory/summaries.py::default_summary_store`: project JSONL under the memory root with the default `filesystem` or exactly `LocalFileSystem`, else in memory; no memory root (bare `Agentao(...)` without `memory_dir=`) keeps them in memory; a host `memory_manager=` keeps them in its own store. The tail is read once per session (`_tail_cache`), replay reads `last_saved_summary`; `archive_session()` reads no store. Design: `docs/design/file-based-memory.md` §4.7.
- Memory files (`memory_dir=`, design §4.1–§4.3): off for a bare `Agentao(...)`; the factory turns them on at `~/.agentao/memory/` unless the host passed `memory_manager=` or a non-default `filesystem=` (`memory/summaries.py::is_default_filesystem`, the one check).
  - **Only the parent's own `write_file` / `replace` get the exception** (`memory_write_target`, `tools/file_ops.py::_contain_write`): an absolute path equal, normalised, to a memory file outside the workspace. Never widen it to `realpath` matching or to sub-agents.
  - **Allow rules (`injected:memory`) go only into an engine agentao built**: the factory's, `permission_mode=`'s, ACP's (`Agentao._allow_memory_writes`). Never into a host's `permission_engine=`.
  - The prompt shows each file up to 4,096 bytes, redacted, tag-stripped and escaped. The runner rebuilds the system prompt after a tool batch only when `_memory_files_changed()`.
- **No runtime path opens SQLite.** `SQLiteMemoryStore` stays for hosts that inject one. The long-term and review methods of `MemoryStore` are deprecated and go in 0.7.0; never call them. 0.5.x `memory.db` files stay on disk, unread. Only `agentao memory import` / `/memory import` read them (`memory/migration.py`, read-only, never overwrites a target). Never call it at start-up or from an agent.
- **What clears what:** `/new` and `/clear` are one command (`cli/commands/reset.py`) and clear neither. `/memory clear` asks, then calls `Agentao.clear_memory()` (files + summaries) and keeps the conversation. **Check `ok`.** `clear_all_session_summaries()` returns `True` only on a confirmed delete and never raises.
- **One prompt block, `<memory-stable>`:** the memory files, plus up to 3 summaries from *previous* sessions (`get_cross_session_tail`, redacted before the 800-char cut). The summaries of the current session are already in history.
- **There is no memory tool.** Never add one, and never expose clearing to the model.
- `SQLiteMemoryStore` holds its `RLock` for the whole `_connect` scope, in both backings. If a transient store reconnects after `close()`, it re-applies the schema and logs a warning.

### Replay

`ReplayManager` (`agentao/replay/manager.py`) records turns to `.agentao/replays/*.jsonl`.
- Replay is **outside** the `Agentao` core. It subscribes to `TURN_BEGIN` / `TURN_END` from the transport.
- Configure it in the project's entry in `~/.agentao/project_settings.json :: replay.{enabled, max_instances}` or with `/replay on|off`. A project's own `.agentao/settings.json` is never read (`project_settings.py`, trust design §5.3).
- Guide: `developer-guide/en/part-6/6-observability.md` (session replay) and `developer-guide/en/cli/9-replay-output.md` (`/replay`).

### Plugin hooks

Eight events, two contracts (`agentao-v1` is frozen). The rules are in `agentao/plugins/hooks/CLAUDE.md`. Read it before you change hook parsing, dispatch or the profile.

### MCP

The rules for config, transports, threading, SDK versions, protocol era, OAuth and resources are in `agentao/mcp/CLAUDE.md`. Read it before you change anything under `agentao/mcp/`.

**Skills** (`docs/design/mcp-skills.md`). They need mcp 2.x and are opt-in with `"skills": true`. Only `True` counts.
- **State:**
  - Each session has one `McpSkills`, on `SkillManager.mcp_skills`. `child_view()` **shares it by reference**.
  - Gates read the held-entry map, never the active set.
  - `/clear` starts a new conversation generation. It does not wipe the map.
- **Gates:** `ToolCallPlanner.mcp_skill_gate`. The planner calls it **after** the read-only and engine DENY paths.
  - These become ASK with reason `mcp-skill: <note>`: an unapproved skill, `run_shell_command`, a tool with `spawns_shell_capable_agent is True`, and a cross-origin `read_mcp_resource`.
  - A gate that raises asks. A standing grant never answers a gated confirmation.
  - The activations of a batch count as held while the batch plans and confirms (`begin_batch` / `end_batch`).
- **Provenance:**
  - Recognise skill content by tool provenance and by where the result starts (`skills/provenance.py::is_skill_result`). Never recognise it by a tag anywhere in the text.
  - An origin marker counts only as a whole line, and never in an assistant message.
  - It counts only on `agent_*` / `check_background_agent` results or on a restore placeholder (`provenance.marker_origins`).
  - Strip the markers from text that you hand on (`provenance.strip_markers`), then re-add the real origins.
  - **New code that moves messages in a live session (a compaction kind, a truncation) must carry the marker.**
  - Session files back up the origins in `mcp_skill_origins`. A restore activates no MCP skill again (`embedding/sessions.py::withhold_mcp_skill_content`).
- **Content limits:**
  - The formatter never spills skill content to `.agentao/tool-outputs/`. `read_skill_file` (`mcp/skill_tools.py`, in `MCP_SKILL_TOOL_NAMES`) pages it instead, with `offset` / `limit` (at most 30,000 chars).
  - That is not "never on disk". Replay and `agentao.log` keep skill content verbatim.
  - The runtime refuses (does not truncate) a `SKILL.md` over `MAX_SKILL_MD_BYTES` (100,000). Local and plugin skills cannot use the `mcp:` name prefix.
  - **The tail points at an active MCP skill's copy in history** (#552): its latest `activate_skill` result when unchanged (`skills/manager.py::_activation_result_holds`), else its `Skill loaded` message. Microcompaction keeps whole exactly the results the tail points at, as `SkillManager.mcp_pointer_targets` reports them through `ContextManager.mcp_pointer_provider`. A missing or failing answer must keep more, never less. A compaction that replaces history makes the runner build a tail that carries the pointer again (`chat_loop/_runner.py`, `provenance.tail_points_into_history`).
- Test server: `tests/support/skills_mcp_server.py`.

### LLM wire protocols and logging

`LLMClient` (`llm/client.py`) is a retry and logging shell over one wire adapter, selected by `api_format`. **History never changes shape** (OpenAI dicts on every wire). `agentao.log` records every LLM request and response, tool call and result. Read it first when you debug. The rules are in `agentao/llm/CLAUDE.md`. Read it before you change an adapter, retry, thinking carriers or the logger.

### CLI slash commands

`agentao/cli/help_text.py` has the authoritative list (`/help`). These commands change agent behaviour:

- `/mode`, `/plan`, `/plan implement`, `/plan show`: see Permission modes.
- `/goal <objective> [--for 30m] [--turns 10] [--unbounded]`, with `show|budget|pause|resume|edit|clear`. The host owns the loop (`cli/input_loop.py::run_goal_continuation`). State: `.agentao/goal.json`. The CLI injects `update_goal` with `add_tool`. See Common gotchas.
- `/new` = `/clear`: saves the session, then clears the conversation. Memory files and session summaries stay.
- `/model`, `/provider`, `/temperature`.
- `/thinking [minimal|low|medium|high|off]` (`cli/commands/provider.py::handle_thinking_command`). Per wire:
  - `openai-completions` sets `reasoning_effort` in `extra_body`.
  - `anthropic-messages` sets `output_config.effort`. The levels come from the Models API's `capabilities.effort`, else `low|medium|high|xhigh|max`. The command refuses a level that is not in the list.
  - `openai-responses` sets `reasoning.effort`. It keeps the host's other `reasoning` keys and drops a carried-in `reasoning_effort`.
  - There is no auto-recovery. A model that rejects the setting fails until you set `off` (`docs/design/host-llm-extra-params.md`).
  - A wire switch moves a level that `/thinking` or `agentao run` wrote to the new wire's field (`llm/thinking.py::carry_over_wire_switch`). The record of what was written decides this, never the field name. A field the host set stays.

## Adding new components

See [docs/guides/adding-components.md](docs/guides/adding-components.md). Tools register in `tooling/registry.py::register_builtin_tools()`, not in `agent.py`.

**A user-visible behaviour change or a new public API is not done until:**
- `CHANGELOG.md` `[Unreleased]` has an entry.
- Every doc that names the old behaviour is updated in both language twins.

## Common gotchas

- **A capability probe must check the answer, not the attribute.**
  - `hasattr` and `getattr(obj, name, None)` fail open at duck-typed seams. Examples: a bare-`def` `copies_to_subagents` is truthy. A memory wipe once trusted any object with a `wipe_all`.
  - Type-check the result and fail closed. `_REQUIRED_AGENT_ATTRS` in `cli/app.py` asserts only that an attribute exists.
- **Docs come in en/zh twins** (`.zh.md`, `README.zh.md`, `developer-guide/en` + `/zh`). Update both. The stale twin is not always zh.
- **User-facing behaviour is documented in the developer guide** (`developer-guide/en` + `/zh`), not in `docs/guides/`. That folder keeps only `embed-for-agents.md`, `adding-components.md` and stubs whose headings point into the developer guide (`docs/README.md`, Documentation Policy).
- **Two memory tests that pass without testing anything:**
  1. A read from a `:memory:` store after `close()` sees a fresh empty schema.
  2. Inject a failure *below* the layer under test. Use the store's `clear_session_summaries` (`mgr.summary_store`), not `MemoryManager.clear_all_session_summaries`.
- **Old names that older docs still use:**
  - `cli.py` is now `agentao/cli/`.
  - `agentao.harness` is now `agentao.host`. The word "harness" stays for the concept.
  - `agentao.session` is now `agentao.embedding.sessions`. `project_root` is required, and `None` is refused.
  - `allow_all_tools` is now `/mode full-access`.
  - `agentao -p` is a shim. Write new automation for `agentao run`.
- **`Agentao(...)` has no callback kwargs and only five positional parameters** (0.5.0). A legacy callback raises `TypeError`. Migrate with `agentao.embedding.compat.build_compat_transport` (`docs/migration/0.4.x-to-0.5.0.md`). **Put new `__init__` parameters after the `*`.**
- **Do not intuition-audit the architecture.** Grep before you claim a gap. Subpackage `__init__.py` docstrings document intentional shims and rename trails.
- **`/goal --turns` is not `max_iterations`.** `--turns` caps the outer `chat()` calls. `max_iterations` caps the inner tool loop. The host owns the goal loop, not the plugin `Stop` / `force_continue` path (`docs/design/codex-goal-mechanism-review.md` §11).
- **Never move `arun` onto the default executor of the loop. Do not use `asyncio.to_thread` from an async tool.**
  - Turns run on `_get_arun_pool()`. HTML parsing runs on `web.py::_get_cpu_pool()`.
  - Keep the default executor free. `loop.getaddrinfo` needs it, and every `httpx.AsyncClient` connect to a hostname calls `loop.getaddrinfo`.
  - The reasoning is in the docstring of `_get_arun_pool`. `tests/test_web_fetch_async_tool.py` pins it.
- **`agentao/compaction/__init__.py` must not re-export `coordinator`.** `types.py` must import only the standard library. **Review holds this rule, not a test.** Import-layering rule 5 does not reach this file.
- **Unicode tag stripping is structural, not a range filter. Do not simplify it** (`security/unicode_tags.py`. The docstring has the reasoning).
  - It applies at five named boundaries:
    1. tool results (`tool_result_formatter.py::_format_one`, *after* the replay emit).
    2. model output (`sanitize.py::sanitize_text_field`).
    3. server text in `acp_client/render.py`, through `security/terminal_text.py::sanitize_terminal_text`.
    4. model text in `cli/transport.py::_display`, through the same function.
    5. streamed reasoning (`runtime/llm_call.py::run_llm_call`), through `security/stream_text.py::StreamTextSanitizer`. This is the only sanitize point. `LLMClient` passes the pieces raw. The sanitizer holds back a tail that could still become a flag sequence, and carries the sequence count across pieces. Thus the joined pieces equal `sanitize_text_field` of the whole.
  - At a Rich boundary, also apply `rich.markup.escape`. `[black on black]` hides text without a control byte.
  - `terminal_text.py` stays a leaf and does not import `rich` (`tests/test_import_layering.py` rule 3).
  - The strip is not ambient. Skill and MCP descriptions in the system prompt do not go through it.
  - RGI emoji tag sequences survive (`U+1F3F4` + at most 5 tag chars + `U+E007F`). `_MAX_TAG_SEQUENCES` caps their number. Both bounds are load-bearing.
  - `strip_unicode_tags` must return **the same object** when it drops nothing.
  - **`tool_calls[*].id` and `function.arguments` are exempt on both sanitize paths** (`_normalize_one`, `sanitize_assistant_message`). The two paths must agree.
- **A model or provider switch purges thinking artifacts** (`runtime/model.py::purge_thinking_artifacts`).
  - It drops `reasoning_content` and `thought_signature` at the `tool_calls[*]` entry and at its `function`, and the wire carrier keys.
  - Callers: `set_model` / `set_provider` (when the model or the endpoint changes), and both history-restore sites (`/resume`, `acp/session_load.py`). It is unconditional on purpose.
- **Cancellation budgets must fit in `tool_executor._ASYNC_CANCEL_ACK_TIMEOUT_S` (5s).** The parse drain in `web.py` (3s) and the cancelled-path teardown (2s each) are below it, and two tests pin the relation. The normal browser close keeps 10s.
- **A thread hand-off cancels the awaiter, never the worker.** Copy `web.py::_in_worker`:
  1. Call `submit()` directly.
  2. Cancel the future if it has not started.
  3. Else wait for it under a bounded budget, and log if you give up.
  - Exception: a model request's worker (`llm/_cancellable.py`) gets no wait, because a wait would bring back the delay on cancel that the hand-off removes. Instead it is woken: a socket shutdown ends a blocked stream read, and only the worker closes the stream while it reads. A worker still inside `create()` is logged and ends when the request returns.
- **For batch commands, use `capabilities/process.py::run_captured()`, not `subprocess.run`** (PRs #73–#75).
  - `subprocess.run(timeout=)` kills only the direct child. A grandchild that holds the pipe then hangs the turn.
  - `run_captured` runs the child in its own process group, sets stdin to `DEVNULL` unless you give `input=`, and decodes with `errors="replace"`.
  - On timeout, it kills the whole tree (`kill_process_tree`). Use `killpg(pid)`. Never use `getpgid`.
  - It defaults `env=` to `build_child_env()`, which strips agentao's own credentials (provider keys and the `web_search` keys). To opt out, give an explicit `env=` or set `AGENTAO_SCRUB_CHILD_ENV=0`.
  - `LocalShellExecutor.run` keeps its own streaming loop. It shares `kill_process_tree` and the scrubbed env.
- **`run_loop` (`cli/input_loop.py`) imports `sys` locally, further down.** Thus `sys.exit()` near its top raises `UnboundLocalError`. Use `raise SystemExit(...)` there (#507).
