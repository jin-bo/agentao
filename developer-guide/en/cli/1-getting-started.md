# 1. Getting Started

The minimum loop is four commands: launch, chat, end-and-start-fresh, exit. Once you've done these, every other slash command is optional.

## Launch

```bash
uv run --extra cli agentao
# or
./run.sh
```

You drop into the REPL. The current working directory becomes the agent's `working_directory` — every file/glob/shell tool the agent runs is rooted here. **Always `cd` to the project you want the agent to work in before launching.**

```text
🌟 Agentao — terminal agent
Working dir: /Users/you/projects/my-app
Model: gpt-5.4 · Mode: workspace-write

Type your message or /help for commands.
>
```

`agentao --version` prints `agentao <version>` and exits; it works on a library-only install too. An unknown top-level flag, such as a typo in `agentao --sandbox-of`, is refused with `unrecognized arguments: …` and exit code 2 instead of being ignored.

## Plain message vs. slash command

| You type | What happens |
|----------|--------------|
| `Find the 3 largest files` | Sent to the agent. Triggers the LLM loop (think → tool → observe → answer). |
| `/help` | **Not** sent to the agent. The CLI handles it locally. |

That's the whole rule. Anything starting with `/` is a CLI command (session-level); anything else is a turn (agent-level).

## While the agent works

A spinner shows what the agent does now, and for how long:

```text
⠋ Thinking… 12s · Ctrl+C to interrupt
⠹ $ pytest tests/ · 8s · 12 passed
```

`Thinking…` and `Writing…` show the time of the whole turn. A tool shows its own time, and a shell command also shows its last line of output. When tools run in parallel, the line shows the one that started first and `+N more`. While background agents run, the line ends with their number, such as `bg 3`.

A turn longer than 10 seconds ends with one line: `Done · 26s · 4 tool calls`, or `Stopped · 26s · <reason>` when there is no complete answer.

The bottom bar shows the model, the permission mode, the context usage, the directory, the number of background agents and pending ACP requests. In a narrow terminal it first shortens the last two, to `bg 3` and `ACP 1`. Then it drops parts, the directory first. The permission mode always stays.

## `/help` — see every command

```text
> /help
```

Shows the slash commands by group, on one screen. `/help <command>` explains one command, for example `/help mcp`. `/help all` prints the full reference and the list of tools the agent has.

## `/status` — what state am I in

```text
> /status
```

Shows, in this order:

1. **Conversation summary** — model name, message count, token estimate, active skills
2. **Permission Mode** — one of `read-only` / `workspace-write` / `full-access` / `plan`, with a one-line description (full doc: [3. Permissions & Modes](./3-permissions-modes))
3. **Loaded sources** — where the active permission rules came from (defaults, project, user)
4. **Markdown Rendering** — `ON` / `OFF` (toggle via `/markdown` — see [9. Replay & Output](./9-replay-output))
5. **Task List** — `X/Y completed` if the agent has used the `todo_write` tool this session
6. **ACP servers** — `X/Y running`, plus inbox / pending-interaction counts (see [8. MCP / ACP / Plugins](./8-mcp-acp-plugins))

`/status` doesn't change anything — it's read-only diagnostics. Run it any time you've lost track of which model / mode / skills are live.

## `/diff` — what has changed in the repo

```text
> /diff
```

Shows the Git changes of the repository that holds the working directory, in three parts: **Staged changes** (`git diff --cached`), **Unstaged changes** (`git diff`) and **Untracked files** (names only, not their contents). It makes no model request and changes neither the index nor the working tree. A clean tree prints `Working tree clean`. A directory outside a Git repository prints `Not a Git repository`.

- **Long output is cut, and says so.** Each diff shows at most 500 lines, then `… N more lines omitted`. A diff over 4 MB is not shown at all. The untracked list shows at most 200 names, then `… and N more`. A changed binary file is one `Binary files … differ` line.
- **Repository config does not run.** `/diff` turns off `core.fsmonitor`, external diff drivers and `textconv`. A `filter.<name>.clean` driver can still run when git re-reads a modified file.
- It runs from the repository's top directory, so it covers the whole repository even when the working directory is a subdirectory. It takes no arguments.

## `/clear` and `/new` — start a fresh session

Two names for one command. It saves the current session, then starts an empty conversation.

| Clears | Keeps |
|--------|-------|
| Conversation history, context counters, active skills | Long-term memory files, session summaries, model, discovered skills |

It resets the permission mode to `workspace-write`. `/clear all` is a backward-compatible alias.

It takes no argument. Any other argument (`/clear just the conversation`) prints a notice and does nothing: no reset, no `SessionEnd` / `SessionStart` hook.

Before 0.6.0, `/clear` also deleted all memories and session summaries. Now only [`/memory clear`](./6-memory#memory-clear-clear-and-new) deletes them.

When to use:
- The current task is done; you don't want its context bleeding into the next one
- Token usage is climbing (see `/context` in [7. Context & Status](./7-context-status))
- You changed your mind and want to start over. If the old session was compacted, a short part of its summary can still reach the new one: see [6. Memory](./6-memory#memory-clear-clear-and-new)

To resume or delete a saved session, use `/sessions` — see [11. Sessions, Agents & Tasks](./11-sessions-agents).

## `/exit` and `/quit` — leave cleanly

```text
> /exit
```

Both do the same thing: flush any in-flight work, close MCP / ACP subprocesses, save the session, and return to your shell. **Don't `Ctrl+C` to leave** — that bypasses cleanup and can leave child processes around. Save `Ctrl+C` for *cancelling the current turn* (the agent stops, the REPL stays open).

## Pitfalls on day one

| Symptom | Cause |
|---------|-------|
| Slash command typed mid-message gets sent to the agent | Slash commands only count when they're the **first** non-whitespace character |
| Agent can't see a file you know exists | You launched from the wrong directory — `working_directory` is locked at launch |
| `/clear` happened by accident, want it back | Sessions are persisted; use `/sessions list` and `/sessions resume <id>` |
| `/help` shows commands that don't work | You're on an older build — run `uv sync` and relaunch |

## Where to go next

| If you want to… | Read |
|-----------------|------|
| Switch model or provider | [2. Models & Providers](./2-models-providers) |
| Understand the confirmation prompts | [3. Permissions & Modes](./3-permissions-modes) |
| Plan before you act | [4. Plan Mode](./4-plan-mode) |

---

::: info Where this fits
The commands on this page (`/help`, `/status`, `/clear`, `/new`, `/exit`) are pure CLI session control. An embedding host manages lifecycle through `Agentao(...)` / `agent.close()` and reads status from `active_permissions()` / event streams instead. See [Part 2 · Lifecycle](/en/part-2/3-lifecycle) and [Part 4 · Host Contract](/en/part-4/7-host-contract).
:::

::: tip Authoritative help
This page describes behavior; the canonical command syntax lives in `/help` and [`agentao/cli/help_text.py`](https://github.com/jin-bo/agentao/blob/main/agentao/cli/help_text.py). When in doubt, trust `/help`.
:::
