---
status: proposal
---

# Interactive CLI: approval scope, terminal output and run feedback

**Status:** built, not released. All six PRs target 0.6.5 (§12). Written 2027-01-01.
**Audience:** agentao maintainers; hosts that embed `AgentaoCLI` through `agent_factory`, or use `ACPManager` directly.
**Origin:** the local review report `agentao-cli-ui-improvement-lean.zh.md` (not in the repository). §11 lists where this design differs from it. Revised the same day after a design review.
**Baseline:** agentao `main@90b76f4e`. "Today" below means that version.
**Twin:** `cli-ui-improvements.zh.md`.

## 1. Decision

**Keep Rich, prompt_toolkit and the terminal's own scrollback, and improve the CLI in six PRs.** First make an approval do what it says, then make terminal output safe and accurate, then improve feedback and input.

| PR | Content | Section |
|---|---|---|
| 1 | `Esc` works at once; an ACP approval sends only the option the user chose | §3 |
| 2 | No crash on error text, terminal sanitizing, plain-stream state, a bare `/` | §4 |
| 3 | Local approval: `replace` shown as a diff, a second key for full access | §5 |
| 4 | Status: context usage, thinking level, permission mode, iteration menu | §6 |
| 5 | Run feedback: one status line, the task list, a toolbar that fits | §7 |
| 6 | Help, completion and session selection | §8 |

PR 1 and PR 2 are bug fixes, do not depend on each other, and can go into the next patch release. PR 3 needs the key reader of PR 1 (§3.1), and PR 5 needs the stream state of PR 2 (§4.3). The other PRs are independent; merge them in table order. §12 gives the releases.

**Not in this round** (reasons in §9): streaming Markdown, reject with a reason, scoped session grants, input during a turn, a full-screen UI.

## 2. Problem

"Reproduced" means a probe script ran the real code. "Code" means it was read from the source.

| # | Today | Where | Basis |
|---|---|---|---|
| 1 | When an ACP server offers only `allow_always`, `1` prints "Approved (once)" and sends the permanent grant | `cli/commands_ext/acp.py::_handle_inline_interaction` | Reproduced |
| 2 | When no offered option matches, the client sends an ID the server never offered, for example `reject_once` | `acp_client/manager/interactions.py` | Reproduced |
| 3 | When error text contains `[/…]`, the exception handler in `run_loop` raises `MarkupError` itself and the CLI exits. Typing `/[/x]` is enough | `cli/input_loop.py::run_loop` | Reproduced |
| 4 | `ESC c` (terminal reset) and the start of an OSC sequence in shell output reach the terminal | `cli/display.py::_strip_ansi` | Reproduced |
| 5 | With Markdown off, model text goes to the terminal unsanitized | `cli/transport.py::on_llm_text` | Code |
| 6 | With Markdown off, the spinner is gone for the rest of the turn once the first text arrives | same | Reproduced |
| 7 | A deleted line such as `-- old` is drawn as a diff file header, and `+N −M` does not count it | `cli/display.py::_render_replace_diff`, `_diff_stats` | Reproduced |
| 8 | The toolbar shows the thinking level on `openai-completions` only | `cli/input_loop.py::get_status_toolbar` | Reproduced |
| 9 | After `/sessions resume`, `ctx %` is the previous session's value | `cli/commands/sessions.py::resume_session` | Code |
| 10 | The iteration-limit menu is in Chinese and hard-codes "100" | `cli/transport.py::on_max_iterations` | Code |
| 11 | On macOS and Linux, `Esc` alone does nothing: `readchar` waits for another character and joins it to the escape sequence, so a `3` pressed next is lost too | every menu that calls `readchar.readkey()` | Reproduced (PTY) |
| 12 | When a session has two files, `/export` with the older file's name exports the newer file | `cli/commands/export.py::_saved_session` | Reproduced |

## 3. PR 1: ACP approval

### 3.1 One key reader

Add `cli/_keys.py::read_key()`. It replaces all 7 calls of `readchar.readkey()` in `agentao/cli`: the ACP approval, the tool confirmation, the iteration limit, `/goal`, `/replay`, `/sessions delete all` and the skill-crystallization feedback.

- **POSIX:** after `Esc`, wait at most 0.1 s for more. If nothing comes, return `Esc`; otherwise read the whole sequence and return it as one key, so an arrow key is never taken for `Esc`. A sequence that arrives later than that on a slow connection counts as `Esc`, which rejects: the safe direction.
- **Windows:** keep `readchar`, which does not wait there.
- `Ctrl+C` still raises `KeyboardInterrupt`.
- **Discard what was typed before the read** (`TCSAFLUSH`), as `readchar` does. Otherwise a `1` typed during the run would approve the request that appears next.

The input layer of prompt_toolkit is not used. It can tell `Esc` apart, but it changes the terminal mode with `TCSANOW`, which keeps characters typed earlier. In a probe, the POSIX method above was right for `Esc`, an arrow key, an arrow key that arrives in two parts, `Ctrl+C`, a Chinese character and a `1` typed early.

### 3.2 The menu is built from the server's options

The menu lists only what the server offered. Each option gets one key, and each key stands for exactly one `optionId`:

1. The first option of each standard `kind` gets a fixed key: `1` = `allow_once`, `2` = `allow_always`, `3` = `reject_once`, `4` = `reject_always`.
2. Every other option (no `kind`, an unknown `kind`, a second one of the same kind) gets the next key from `5` to `9`.
3. An option without an ID is not shown. Options past `9` cannot be chosen, and the menu says how many there are.
4. When an `optionId` occurs more than once, none of those options can be chosen, and the menu says why. The client cannot know which one the server would apply.

A standard option that was not offered has no line, and its key does nothing. The fixed keys therefore keep their meaning: `1` can never become a permanent grant.

Each line first says what the option does, in the client's words for its `kind`, then shows the server's name for it. The client's words come first because a server may name a permanent grant `Yes, once`. The name takes one line only (§3.5). Without a known `kind` the line says `Scope not stated`. The client does not guess.

```text
Permission request from 'reviewer' (remote)
      Run command
      command: make release

  2  Allow all future calls, as the server decides — Allow always
  3  Reject this call — Reject

Esc  Reject this call
```

The server records and interprets a remote permanent grant. It has nothing to do with local `full-access`, and the wording must not mix the two.

### 3.3 `Esc` and `Ctrl+C`

`Esc` never selects a permanent option:

- If a `reject_once` can be chosen, `Esc` sends it, and the menu says `Esc  Reject this call`.
- Otherwise `Esc` sends ACP's `{"outcome": {"outcome": "cancelled"}}`, and the menu says `Esc  Cancel the request`. A request with no options at all takes this path too.

Reading a key raises `KeyboardInterrupt` on `Ctrl+C` and never returns it as a key, so the existing `CTRL_C` branch never runs. The two paths are handled separately:

| Situation | Today | After |
|---|---|---|
| During `/acp send` | Cancels the whole turn and leaves the request unanswered | Answers `cancelled`, then cancels the turn |
| The inbox at an idle prompt | The request stays pending and the menu comes back | Answers `cancelled` and returns to the prompt |

### 3.4 New: `ACPManager.answer_permission`

```python
def answer_permission(self, name: str, request_id: str, option_id: str | None) -> bool
```

- A request that does not exist, is already settled or belongs to another server returns `False`, as in `approve_interaction`.
- So does a request whose server process was since stopped or restarted. It is settled, and nothing is sent.
- A request that is not a permission request raises `ValueError`.
- `option_id` must match exactly one option in that request. A missing or repeated ID raises `ValueError`.
- `None` sends `cancelled`.
- All checks run before anything is sent. After a failed check, nothing was sent and the request is still pending. `True` means that it is now settled locally.

The CLI moves to this method. `approve_interaction` and `reject_interaction` stay as they are, because a host may rely on their fallback; their docstrings must say that they fall back. The non-interactive policies (`accept_all` / `reject_all`) do not change either.

A change inside the CLI alone is not enough: neither existing method can send `cancelled` or name an option ID.

**Echo.** Call first, then print the chosen option, for example `Answered: Reject this call — Reject`. On `False`, print `This request is no longer pending.` A failed send is only logged today, so the text must not claim that the server received the answer.

### 3.5 Show the whole request, and let it forge no menu

Show argument values and text content in full. The limits of 6 arguments, 80 characters and 2 content entries go away. The options come after the content, so long content cannot push them off the screen.

All server text goes through `sanitize_terminal_text` and is printed as `rich.text.Text`. That function keeps newlines and tabs on purpose, so the layout needs limits too. Without them, an option name with several lines could draw a false menu line:

- **One-line fields** (server name, title, `kind`, argument names, option names): runs of whitespace become one space. An option name longer than the rest of its line is cut with `…` and never wraps.
- **Multi-line fields** (argument values, text content): every line is indented, wrapped lines included. A menu line never uses that indent.

## 4. PR 2: terminal output

### 4.1 One way to print plain text

Add `plain_text(value, style)` to `cli/_globals.py`. It applies `sanitize_terminal_text`, replaces half of a cut emoji, which the terminal cannot encode, and returns a `rich.text.Text`, so no markup is parsed.

**First users:** the unknown-command line and both exception branches of `run_loop`, the error line of `confirm_tool_execution`, `resume_session`, the `/model` list error, the task text of `/todos`, errors and server text in `commands_ext/acp.py`, and the final answer in plain mode.

`agentao/cli` has dozens more prints that interpolate values directly. **They are out of scope for this PR.** Once the handler in `run_loop` is safe, a `MarkupError` elsewhere shows as one error line and no longer ends the CLI.

The final Markdown answer and the text kept after an interrupt are sanitized before they go to `Markdown`. `/copy`, history and logs keep the original text.

### 4.2 Shell output

`_OutputBuffer.render` removes whole escape sequences first, then applies `sanitize_terminal_text` to each line. The pattern gains OSC sequences (up to `BEL` or `ESC \`); without that, sanitizing leaves fragments such as `]0;title`. The `\r` overwrite handling runs before this and does not change.

The file that keeps the full output of a truncated result does not change.

### 4.3 State of the plain-text stream

`_streaming_started` means two things today: "the current line is still open" and "the final answer has been shown". Resetting it when a tool starts would make a turn print the same sentence twice: the model writes a sentence and calls a tool, the turn then reaches the iteration limit, and `chat()` returns the sentence that was already streamed (reproduced).

Split it in two, held by `cli/plain_stream.py::PlainStream`, one per turn:

| State | Meaning | Changes when |
|---|---|---|
| `line_open` | The cursor is at the end of a line of streamed text | `LLM_TEXT` opens it; `close_stream` below closes it |
| `_shown` | The text shown for the latest model call | The first `LLM_TEXT` of a call starts it again; `LLM_CALL_COMPLETED` marks the end of a call |

**`close_stream`** prints the tail that the sanitizer holds back, prints a newline and closes the line. `emit_event` calls it before it handles any event except `LLM_TEXT`, `LLM_RETRY` and blank reasoning, and the end of the turn calls it once more. Hook notices, reasoning, approvals and tool headers then all start on their own line, without a list of event types.

`LLM_RETRY` drops the held-back tail. A retry happens only while no text has been shown, so there is no line to close.

**At the end of the turn**, compare the return value of `chat()` with `_shown`, both sanitized the same way and stripped:

- Equal: print nothing more.
- The return value starts with the shown text, and whitespace follows: print only the rest. The whitespace matters, because a rewrite of `No` to `Notable` starts with it too.
- Anything else (a Stop hook's rewrite, an interrupt notice, an error): print the whole return value.

The third case also fixes an omission: today, once any text has streamed, neither `[Interrupted by user]` nor a rewritten answer is shown.

Each model call uses one `StreamTextSanitizer`, and its output then goes through `sanitize_terminal_text`. The first handles emoji tag sequences split across pieces, the second removes control characters. Neither replaces the other.

`on_llm_text` only stops the spinner and no longer sets `current_status` to `None`, so the spinner comes back when a tool runs.

### 4.4 A bare `/`

A bare `/` prints a one-line hint and makes no model call. Any other input that starts with `/` is still a slash command.

## 5. PR 3: local approval

### 5.1 `replace` is shown as a diff

The prompt shows a diff in place of `old_text` and `new_text`, and lists every other argument as before.

- The diff contains all lines and folds no context. An approval must not leave out what will run.
- The heading is `Proposed replacement`, with `first match` or `all matches`. The tool's matching can differ from the literal text, so this is a proposal and not the result.
- A line too long for the terminal continues on a row that starts with `↪`, so wrapped text is not taken for a diff line.
- Control characters are removed from a line, and a row below it says how many.
- A difference in the final newline is marked. A carriage return shows as `␍`, except in the line endings of a text where every line ends in CRLF. When the diff is empty, both arguments are shown as text.

Other tools still show their full arguments.

### 5.2 Diff line types

`_render_replace_diff` and `_diff_stats` share one function that returns a list of `(type, text)`. The first two lines of `difflib.unified_diff` are always the file header. Every other line is classified by its first character, not by a `---` / `+++` prefix.

### 5.3 A second key for full access

`2` first shows the scope, then waits for one more key:

```text
Give full access for this session?
Tools that normally ask will run without asking. Mandatory checks still apply.
End it with /mode workspace-write.
y  Allow this call and grant it    Esc  Reject this call    other keys  Back
```

| Key | Result |
|---|---|
| `y` / `Y` | Allows this call and switches to full-access |
| `Esc`, `Ctrl+C`, a failed read | Rejects this call; permissions do not change |
| Any other key, `2` included | Back to the menu; permissions do not change and the call is still undecided |

The second line does not say that every tool stops asking, because the MCP Skills gate still asks. The third line names the mode in force before the grant, the value that `_pre_grant_mode` will record. `/mode` without an argument only shows the mode and does not end the grant, so the text must not say `/mode` alone.

A wrong key goes back to the menu rather than rejecting. Otherwise the model would receive a rejection that the user never made.

Plan mode and the MCP Skills gate still do not offer `2`. The grant still goes through `apply_permission_mode(cause="cli-allow-all")`.

## 6. PR 4: status

- **Context usage.** Add `refresh_ctx_pct(cli)`. Call it at the end of a turn, after the `SessionStart` hooks (start, `/clear`, resume), after `/context limit`, and after a model or provider switch. `/compact` keeps the value it computed. When the estimate fails, show `ctx —`. The colours use the two compaction thresholds of `ContextManager`, as `/context` does.
- **Thinking level** comes from `llm/thinking.py::sent_thinking`, so all three wires show the value that is sent.
- **Permission mode.** The prompt, the toolbar, `/mode` and `/status` all read the engine's `active_mode`. While planning, `/mode` shows `plan` and names the mode that leaving it restores. `current_mode` keeps its meaning: the mode to go back to.
- **The iteration menu** is in English and uses the `max_iterations` it was given, for example `Continue for up to 7 more iterations`. The default instruction becomes `Continue`.

## 7. PR 5: run feedback

### 7.1 One status line

One Rich renderable replaces the `threading.Timer` of each tool. It works like `commands/compact.py::_CompactingStatus`: it computes the elapsed time on every refresh.

```text
⠋ Thinking… 12s · Ctrl+C to interrupt
⠙ Writing… 14s · Ctrl+C to interrupt
⠹ $ pytest tests/ · 8s · 12 passed
```

- `Thinking` and `Writing` show the time of the whole turn; a tool shows its own. Markdown mode switches to `Writing` when the first text arrives, and still renders the answer whole at the end.
- With parallel tools, the line shows the one that started first and still runs, plus `+N more`. While a sub-agent's tool runs, its `agent_*` tool is not counted: it started first and would hide the work.
- A shell command shows its last non-empty line. `_OutputBuffer.feed` records that line as it goes, so a refresh does not read the whole buffer. The line is sanitized and cut to the display width.
- Redrawing stops during a confirmation, a question, reasoning text and streamed text. Automatic compaction keeps its own status line and gives the spinner back when it ends.

### 7.2 Turn summary

A turn longer than 10 seconds ends with one line:

| `agent.last_turn` | Line |
|---|---|
| `status` is `ok` and `incomplete_reason` is not set | `Done · 26s · 4 tool calls` |
| Any other `TurnOutcome` | `Stopped · 26s · <reason>`: `incomplete_reason`, else `status` |
| Not a `TurnOutcome`, or still the object from before the turn | `26s`, with no claim about the result |

The third row is needed because `last_turn` is not in the `agent_factory` contract (`cli/app.py::_REQUIRED_AGENT_ATTRS`). Check the type, not only that the attribute exists. `tool_count` counts the calls the model made, rejected ones included.

### 7.3 Task list

After a successful `todo_write` in the main session, show the list with the renderer that `/todos` uses. Above 10 items, show the items in progress, the completed count and a pointer to `/todos`. A sub-agent's list is not shown: its events carry `child_task_id`. The `[name n/max]` label cannot tell them apart, because `TOOL_COMPLETE` does not carry it.

### 7.4 Toolbar width

The rule is as wide as the terminal, not a fixed 300 columns. When the content does not fit, first shorten the background agents and ACP requests (`bg 3`, `ACP 1`). Then drop parts from the end of this order: permission mode, pending ACP requests, context usage, background agents, model, directory. Width is measured in display columns; a Chinese character takes two.

## 8. PR 6: help, completion and sessions

- **Help.** `/help` shows a grouped summary of at most 16 lines at 80 columns. `/help <command>` explains one command, and `/help all` shows the full reference. `CLI_HELP_TEXT` stays, because the `cli_help` tool uses it.
- **Completion.** Top-level commands get a one-line description, and `/mcp login`, `/mcp logout` and `/mcp resources` are added. `/sessions resume` and `/skills activate` complete their values from local data. `/model` uses only a list already fetched; a key press never causes a network request. The draft after the cursor is kept.
- **Session picker.** In an interactive terminal, `/sessions` opens a list that can be filtered, built like `cli/skills_picker.py`. `/sessions list` and a non-terminal still print text.
- **Session matching.** `/sessions resume`, `/export` and `/sessions clone` share a pure function over the list as read, with no grouping yet. It tries in order:
  1. The full session ID: its newest file.
  2. The full file name without the extension: that file, even when the session has a newer one.
  3. A prefix. Group the matching files by session ID and keep the newest of each. When several sessions remain, list them and switch to none.

  Grouping must come last, or step 2 cannot find an older file. The first two steps agree with `embedding/sessions.py::_resolve_session_file`.
- **Read the file that matched.** `/export` looks the session up again by its ID today, so it reads the newest file. It must read by the file name of the match.

**Behaviour change:** `/sessions resume ab` and `agentao --resume ab` take the newest match today. After this they report the ambiguity. At launch, an ambiguous ID starts a new session, as any other failed resume does. `--acp --resume` uses a different resolver and does not change.

## 9. Not in this round

| Item | Reason |
|---|---|
| Streaming Markdown | The largest gain, but it needs its own design. A Stop hook can rewrite the answer, and text in scrollback cannot be taken back; tables and code fences also have to be held. `Writing…` removes the "no feedback" part first |
| Reject with a reason | The reason has to reach the tool result, which touches the transport interface and not only the UI |
| Scoped session grants | Permission semantics: scope, revocation, and the relation to hook rewrites and gates must be settled first |
| Input or queueing during a turn | The input line would share the screen with output and compete with single-key approvals for the keyboard |
| Full-screen UI | Loses the terminal's own scrolling and copying; the gain does not pay for the rewrite |
| Sending a message that starts with a path to the model | It depends on whether the first directory exists, so the same input acts differently on different machines, and a mistyped command could reach the model. Design it when there is a real need |
| Sound, OSC 52 copy, Git branch | Can be added on their own; they do not affect this design |

## 10. Tests and delivery

Each PR's regression tests must fail on the baseline first, then prove the fix.

| PR | Must cover |
|---|---|
| 1 | `read_key` in a real PTY (skipped on Windows): `Esc` alone, an arrow key, `Ctrl+C`, a `1` typed early; a mocked return value cannot find this bug. The menu: only `allow_always`, only `allow_once`, only `reject_always`, no options, no `kind`, two options of one kind, non-standard IDs; each asserts that menu, key and sent JSON agree. `Ctrl+C` is simulated by raising `KeyboardInterrupt`, never by returning `"\x03"`. The seventh argument is visible. An option name with several lines takes one line, and every line of a multi-line argument is indented. A repeated ID, a settled request, the wrong server and a request that is not a permission request all send nothing |
| 2 | `/[/x]`, `/`, `/status`, `/exit` in a row exit normally. An exception and its `cause` that contain `[/tmp/x]`. Shell output with `ESC c`, OSC 52 and a title sequence. Plain mode: text → tool → iteration limit prints the text once; text → hook notice starts a new line; the interrupt notice is visible; a flag emoji split across pieces is whole |
| 3 | Colour and count for deleting `-- old` and adding `++ new`. `2` followed by `y`, `2`, `n`, `Esc` and `Ctrl+C`, asserting the return value and the permission mode. Cases that always return `"2"` must become finite key sequences; see below the table |
| 4 | The thinking level on three wires. Usage after a resume includes what the hooks added. A failed resume changes nothing. The menu with a budget of 7 |
| 5 | A host without `last_turn`, or with one that did not change. 48, 60, 80 and 120 columns, and Chinese text. No status line is left behind after parallel tools, a sub-agent, an approval pause, a compaction or `Ctrl+C` |
| 6 | `abc` and `abcdef`: `abc` matches exactly, `ab` is ambiguous, `abcd` is unique. Two files of one session are not ambiguous; given the older file's name, resume, `/export` and `/sessions clone` all take the older file. A resume fires its lifecycle events once |

**Existing tests.** After PR 1, the patches of `readchar.readkey` in about 12 test files move to `read_key`. After PR 3, a tool-confirmation case that always returns `"2"` loops forever and needs a sequence such as `["2", "y"]`. They are in `tests/test_menu_confirmation.py`, `tests/test_readchar_confirmation.py`, `tests/test_permission_mode_events.py`, `tests/cli/test_plan_mode_state.py`, `tests/cli/test_session_diagnostics.py` and `tests/cli/test_resume_ends_session_grant.py`.

**Reach.** The output of `agentao run`, `-p` and ACP stdio must not change.

**Docs.** Each PR updates `[Unreleased]` in `CHANGELOG.md` and both languages of the developer guide: PR 1 `cli/8-mcp-acp-plugins.md`, PR 3 `cli/3-permissions-modes.md`, PR 4 `cli/7-context-status.md`, PR 6 `cli/11-sessions-agents.md` and `cli/12-non-interactive.md`. The new method of §3.4, the second key of §5.3 and the ambiguity rule of §8 go into the changelog.

## 11. Differences from the review report

| Report | This design | Reason |
|---|---|---|
| The ACP fix is in the second PR, with the status fixes | It is PR 1, alone | It widens what the user granted, so it ships first |
| The blocked `Esc` is not mentioned | A key reader, in PR 1 | Without it, the `Esc` rules of an approval cannot work |
| Changes stay inside `agentao/cli/` | `ACPManager` gains one method | The existing methods can neither cancel nor name an option |
| `3`, `Esc` and `Ctrl+C` may all select a permanent rejection, with a notice | `Esc` and `Ctrl+C` never select a permanent option | A notice does not replace correct behaviour, and the `Ctrl+C` branch never runs |
| Reset the stream state before a tool starts | Two states | A plain reset prints the text twice |
| Print the held-back tail before two tool events only | Close the line before every event but two | Hook notices and reasoning also follow text |
| Shell output not mentioned | Sanitized too | Command output is just as untrusted |
| A repeated `2` does not allow; what happens next is not said | Back to the menu | A wrong key must not become a rejection |

## 12. Releases and open question

All six PRs target 0.6.5 and merge in number order.

- **0.6.5 needs PR 1 and PR 2.** Any other PR that is not ready moves to the next 0.6.x and does not delay the release.
- The wrong file in `/export` (PR 6) is a separate bug and can merge earlier on its own.
- The second key of PR 3 and the ambiguity rule of PR 6 change behaviour and go under `Changed` in the changelog. The ambiguity rule need not wait for 0.7.0: `/sessions delete` already works this way in 0.6.5, and `--resume` exists only in the interactive CLI.

**Open: the fallback in `approve_interaction` and `reject_interaction`.** It does not change in 0.6.x. Whether 0.7.0 makes it strict depends on whether a host relies on it.
