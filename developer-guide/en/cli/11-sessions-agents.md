# 11. Sessions, Agents & Tasks

This page covers the REPL commands that behave like a workbench: resume saved sessions, inspect background sub-agents, view task lists, and inspect registered tools.

## `/sessions` — saved sessions

The current session is saved under `.agentao/sessions/` after every turn, including a turn you interrupt with Ctrl-C or one that fails. So a closed terminal, a killed process, or a crash keeps every turn completed before it. Each save replaces the previous file for the same session, so one session still takes one file. `/exit`, `/clear`, and `/new` save it once more and end it; only those three fire `SessionEnd` hooks, not the per-turn saves. The restore entry point is `/sessions`, not replay.

```text
> /sessions
> /sessions list
> /sessions resume a1b2c3
> /sessions rename Payments refactor
> /sessions clone
> /sessions delete a1b2c3
> /sessions delete all
```

| Command | Effect |
|---------|--------|
| `/sessions` | Choose a saved session from a list: type to search by title or id, `Enter` resumes it, `Esc` closes. Choosing the session you are in changes nothing. Outside a terminal it prints the list |
| `/sessions list` | List saved sessions, newest first |
| `/sessions resume <id>` | Resume a session by its id, its file name, or a prefix. A prefix that matches more than one session resumes none and lists the matches. Active skills are restored; the current model is kept |
| `/sessions rename <name>` | Name the current session. The name replaces the title derived from the first message in the list, and survives later saves, exit and resume. It is saved at once, even when no new message came; a session with no messages yet saves it with the first one. Whitespace and line breaks collapse to single spaces, and a name over 60 characters is cut |
| `/sessions clone [id]` | Save a copy of this session, or of a saved one (an id prefix that matches exactly one session), under a new id. You stay in the current session; resume the copy with `/sessions resume <new id>`. Each continues on its own. A named session's copy is named `<name> (copy)` |
| `/sessions delete <id>` | Delete one saved session. A prefix that matches more than one session deletes nothing and lists the matches |
| `/sessions delete all` | Delete all saved sessions, with single-key confirmation |

You can also resume at launch:

```bash
agentao --resume          # latest session
agentao --resume a1b2c3   # the session with this id or prefix
```

A name belongs to one session: `/new`, `/clear` and resuming another session start without it. Session files saved before names existed have no `name` field and keep their derived title. `/sessions resume` matches the id or file name, not the session's name; the `/sessions` list finds it by name.

A copy keeps the messages, compaction summaries, model, active skills and MCP skill origins. It shares the project's working directory and memory with the original, so it separates the conversation history only. Rotation keeps 10 session files. When 10 are saved, `/sessions clone` refuses rather than push the oldest one out; delete one first.

## `/agent` and `/agents` — sub-agents

Sub-agents are predefined capabilities that can run in the foreground or background. Built-ins live under `agentao/agents/definitions/`, and plugins can register more.

A project can define its own in `.agentao/agents/*.md`: frontmatter `name`, `description`, `tools`, `model`, `max_turns` and `temperature`, with the body as the agent's instructions. Agentao reads these like `AGENTAO.md`, as instructions from the repository. They cannot give a sub-agent more than its parent has: `tools` only narrows the parent's tools, the parent's permission rules apply, and the key and endpoint are the parent's. Three checks apply to every definition (since 0.5.27):

- A project definition never uses a built-in agent's name. When a project file uses one (`generalist`, `codebase-investigator`, or the same name with `_` in place of `-`), the file is ignored, with a warning in `agentao.log`, whether or not the built-ins are on. Rename the project agent.
- `max_turns` is at most 100; a larger value is lowered to 100. A value that is not a positive integer becomes 15.
- `temperature` must be a number from 0 to 2. Anything else is ignored, and the agent uses the parent's temperature.

```text
> /agent
> /agent codebase-investigator trace the auth data flow
> /agent bg generalist summarize the docs/ tree
> /agents
```

| Command | Effect |
|---------|--------|
| `/agent` or `/agent list` | List available sub-agents |
| `/agent <name> <task>` | Run in the foreground; the REPL waits for the result |
| `/agent bg <name> <task>` | Run in the background; prints `↗ Started bg <id>`, as does a background start by the model. The bottom bar then shows `bg 3 running`, and `update` while the agent has not read a result. At most 6 run at once; past that the launch is refused with a message, and nothing is queued |
| `/agent status` | List this conversation's background tasks and any still running |
| `/agent status --all` | Also list earlier conversations and earlier CLI runs (the newest 50 finished ones are kept) |
| `/agent status <id>` | Show one background task's result, or its failure. A task that ran but stopped short (budget exhausted, no output) is `unfinished`: it reports *Did not finish* **and still prints its run record**, which can hold a partial result |
| `/agent dashboard` or `/agents` | Open the live dashboard: active tasks first, then the last finished. `Ctrl+C` goes back to the prompt and the tasks keep running. Same scope as `/agent status`; add `--all` for earlier ones |
| `/agent cancel <id>` | Cancel a background task |
| `/agent delete <id>` | Remove a background-task record |

When a background task finishes while the REPL is waiting at an empty prompt, the CLI names the task, as in `⟳ 249de63c done · <task> — continuing`, and runs one turn so the main agent reads the result — whether the model launched the task or you did with `/agent bg`. It waits while you are typing, have images staged, or are in plan mode, and it pauses until you enter something after 3 wakes in a row, or as soon as you press Ctrl+C during a wake turn. Turn it off with `"background_agents": {"auto_wake": false}` in this project's `settings` in `~/.agentao/project_settings.json`; the result then reaches the agent with your next message.

## `/todos` — current task list

For complex work, the agent may use the `todo_write` tool to maintain a task list. The list is shown each time the agent changes it; a list of more than 10 tasks then shows only the tasks in progress. `/todos` prints the whole list.

```text
> /todos

Task List (2/4 completed):
  ✓ Read CLI docs
  ◉ Patch mismatched paths
  ○ Update /help
```

If there are no tasks, this session hasn't triggered multi-step task planning yet.

## `/tools` — tool registry

`/tools` lists every tool the current agent can call. `/tools <name>` prints its parameter schema.

```text
> /tools
> /tools run_shell_command
```

Use this when debugging “why didn't the agent call that tool”: first confirm the tool is registered, then inspect the permission mode.

## Where to go next

| Want to… | Read |
|----------|------|
| Review events after resuming | [9. Replay & Output](./9-replay-output) |
| Attach another agent over ACP | [8. MCP / ACP / Plugins](./8-mcp-acp-plugins) |
| Understand sub-agent events in an embedded host | [Part 4.2 · AgentEvent](/en/part-4/2-agent-events) |

---

::: tip Authoritative help
Command syntax: `/help`. Session restore: [`agentao/cli/commands/sessions.py:handle_sessions_command`](https://github.com/jin-bo/agentao/blob/main/agentao/cli/commands/sessions.py). Sub-agents: [`agentao/cli/commands_ext/agents.py`](https://github.com/jin-bo/agentao/blob/main/agentao/cli/commands_ext/agents.py). Tool listing: [`agentao/cli/commands/tools_intro.py:handle_tools_command`](https://github.com/jin-bo/agentao/blob/main/agentao/cli/commands/tools_intro.py).
:::
