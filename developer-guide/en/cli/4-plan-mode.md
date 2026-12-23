# 4. Plan Mode

In plan mode the agent researches a task and proposes an approach. It cannot change your files. You read the proposal in the conversation, leave plan mode, and decide when to implement it.

## `/plan` — turn plan mode on or off

```text
> /plan
Plan mode ON  (the LLM researches and proposes; file writes are denied)
Ask what to plan. /plan again leaves plan mode and restores workspace-write.

> We need to add OAuth login. Read the code and propose an approach.
[the agent reads files and answers with a proposal]
> Use the existing session middleware instead of a new one.
[the agent revises the proposal]

> /plan
Plan mode OFF. Permission mode: workspace-write (file writes allowed)

> Implement the proposal.
```

::: warning The second `/plan` can restore write access
Leaving plan mode restores the permission mode you had before: `read-only`, `workspace-write` or `full-access`. The exit line names it. If you had answered `2` ("allow all tools during this session") before `/plan`, that answer is in force again, and the CLI says so. `/mode <mode>` ends it.
:::

Leaving plan mode does not start the implementation. Send a message when you want it.

`/plan` takes no argument. `/plan show`, `/plan implement`, `/plan clear` and `/plan history` were removed in 0.6.1: they print a note and do not change the permission mode.

## What works in plan mode

| Tool | In plan mode |
|------|--------------|
| Reading and searching files, `ask_user` | Allowed |
| `write_file`, `replace`, `todo_write` | Denied |
| Shell | One simple read-only command per call runs, such as `git diff`, `ls` or `grep`. Pipes, `&&`, quotes, globs and any other command are denied |
| Web | As in `workspace-write`: trusted docs domains run, others ask |
| Sub-agents | Allowed. They get the same limits, see below |
| MCP and host tools | Denied, unless the tool is read-only: a trusted server's tool marked `readOnlyHint`, or a host tool that sets `is_read_only` |

- No `allow` rule of yours makes a denied tool run in plan mode.
- A confirmation prompt answers one call only. "Allow all tools during this session" is not offered.
- `/mode` cannot switch, and a goal cannot start or resume, until you leave plan mode.
- The agent cannot stop a background agent. Do it yourself with `/agent cancel <id>`.

## Sub-agents

The agent can delegate research. A sub-agent takes the permissions in force when it starts and keeps them:

- One that starts in plan mode cannot write, also after you leave plan mode.
- **A background sub-agent that started before `/plan` keeps its old permissions and can still write files.** Look at `/agent status`, and stop it with `/agent cancel <id>` if that matters.

## Other ways in

- `agentao run --permission-mode plan` runs once in plan mode ([12. Non-Interactive Entry Points](./12-non-interactive)). A denied call ends the run with exit code `3`.
- A host calls `agent.set_permission_mode("plan")`, and an ACP client uses `session/set_mode` with `modeId: "plan"`. In the CLI, `/plan` also leaves a plan mode that a host switched on.

The model gets the same instructions from every entry point.

## Pitfalls

- **Nothing is saved.** The proposal is in the conversation only. To keep it, leave plan mode and ask the agent to write it to a file.
- **`/clear` or `/new` in plan mode** starts the new session in `workspace-write`, whatever the mode was before `/plan`.
- **`/sessions resume` in plan mode** stays in plan mode and ends an "allow all tools" answer.
- **Plan files from older versions** (`.agentao/plan.md`, `.agentao/plan-history/`) stay on disk. Agentao does not read or delete them.

## Where to go next

| Want to… | Read |
|----------|------|
| Understand the other permission modes | [3. Permissions & Modes](./3-permissions-modes) |
| Let the agent work on a goal for many turns | [13. Long-Task Goals](./13-goal) |
| Save an approach as a reusable skill | [5. Skills & Crystallize](./5-skills-crystallize) → `/crystallize` |
| See where the plan-mode instructions go in the prompt | [Part 5.6 · System Prompt Customization](/en/part-5/6-system-prompt) |

---

::: tip Authoritative help
Command syntax: `/help`. Behavior: [`agentao/cli/commands/planning.py:handle_plan_command`](https://github.com/jin-bo/agentao/blob/main/agentao/cli/commands/planning.py). Design: [`plan-mode-retirement.md`](https://github.com/jin-bo/agentao/blob/main/docs/design/plan-mode-retirement.md).
:::
