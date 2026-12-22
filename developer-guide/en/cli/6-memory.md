# 6. Memory

The agent keeps long-term memory in two Markdown files. You and the agent edit the same files: it with its file tools, you with any editor. They survive across sessions, `/new` and `/clear`. This page is about reading, editing and clearing them.

::: warning Changed in 0.6.0
Memory was SQLite until 0.5.x, written with a `save_memory` tool. Memories saved then stay in `memory.db` until you [import them](#import-memories-from-0-5-x). `/memory list`, `search`, `tag`, `user`, `project`, `delete`, `status`, `crystallize` and `review` are gone: open the file instead.
:::

## Where memory lives

Everything is under `~/.agentao/memory/`:

| File | Holds |
|------|-------|
| `user.md` | Facts true in every project |
| `projects/<name>-<hash12>.md` | Facts about this project, shared by sessions started anywhere in it |
| `projects/<name>-<hash12>.sessions.jsonl` | One summary per successful context compaction, so a compacted session can still inform later sessions |

`<name>-<hash12>` comes from the project root's path, so a renamed or moved project, or a new worktree, starts with empty files. Rename the old ones to carry them over.

Conversation history is not memory. It is saved per session under `.agentao/sessions/`.

## What the agent does with memory

The system prompt gives the agent both paths. There is no memory tool.

- **"Remember …"**: it appends one bullet with `write_file`, to `user.md` or to the project file.
- **"Change …" or "forget …"**: it edits or removes the line with `replace`.
- **"What do you remember?"**: it reads the file.

These writes need no confirmation in `workspace-write`. In `read-only` and `plan` mode they are refused. Your own `deny` rules in `permissions.json` still win. A sub-agent cannot write memory outside the workspace; it reports facts worth keeping to the main agent.

## How memory enters the prompt

One block, `<memory-stable>`, at the end of the system prompt:

- **Each file's content**, up to 4 KB. A longer file is cut at the last full line, and the agent is asked to consolidate it. An edit shows up on the next turn, or after the tool call that made it.
- **Up to 3 summaries of previous sessions** in this project, at most 800 characters. This session's own summaries are not repeated there: they are already in the conversation as `[Conversation Summary]` blocks.

Strings that look like credentials are redacted in the prompt. The file itself keeps them.

To run `agentao run` without memory, pass [`--no-memory`](./12-non-interactive#long-term-memory-memory-no-memory).

## `/memory`: show the files

```text
> /memory

Memory files

/home/me/.agentao/memory/projects/shop-3f2a9c81d4e7.md (52 bytes)
- Tests run with `uv run pytest`
- Deploys go out on Tuesdays

/home/me/.agentao/memory/user.md (not created yet)

Edit the files directly, or ask the agent to. Use /memory import for 0.5.x long-term facts. Old session summaries stay in SQLite.
```

It prints each file's path, size and content, and says when only the start of a file reaches the model.

## Import memories from 0.5.x

Agentao 0.6.0 does not read the old databases by itself. Run the import once, from a terminal or in a session:

| Terminal | In a session | Imports |
|----------|--------------|---------|
| `agentao memory import` | `/memory import` | `~/.agentao/memory.db` into `user.md` |
| `agentao memory import --project` | `/memory import project` | The same, and `.agentao/memory.db` of the current directory into the project's file |

- **An existing file is never changed.** If the agent already wrote to `user.md`, the import skips it and says how many memories remain. Rename the file, run the import again, then merge the two. A file that `/memory clear` emptied also exists: delete it first.
- **`project` is your consent.** `.agentao/memory.db` may have come with the repository, and what it holds then reaches every later session of the project. Import it only if you trust it, and read the file afterwards.
- **One directory at a time.** 0.5.x kept a project database in the directory where it was started. If you started it in a subdirectory, run the command there. All of them go to the one file of the project, so only the first import writes it.
- **Not imported:** session summaries and items waiting for review. The databases are opened read-only and stay as they were.
- Each memory becomes one bullet, with its old key in parentheses. Strings that look like credentials are redacted.
- The oldest memory comes first. If the file is longer than 4 KB, the newest ones do not reach the model until you shorten it or ask the agent to consolidate it. The import says so.
- The terminal command needs no API key and no `[cli]` extra. It exits `1` when a database could not be read or a file could not be written; a skipped file is not an error.

## `/memory session`: this session's summaries

Shows this session's compaction summaries, at most the 10 newest and the last 2,000 characters. Use it to check what the agent still knows about turns it can no longer see.

## `/memory clear`, `/clear` and `/new`

| Command | Conversation | Session summaries | Long-term memory files |
|---------|--------------|-------------------|------------------------|
| `/new`, `/clear` | Cleared | Kept | Kept |
| `/memory clear` | Kept | Cleared | Cleared, after a confirmation |

- "Session summaries" means those of **every** session in this project. Other projects keep theirs.
- `/memory clear` empties `user.md` too, which every project shares. It lists what it will clear before it asks.
- After `/new` or `/clear`, the summaries of earlier sessions still reach the prompt: up to 3 of them, 800 characters in total. If the session you left was compacted, its summary is one of them.
- To delete only the summaries, delete the project's `.sessions.jsonl` in `~/.agentao/memory/projects/`, then start a new session. `/memory` shows the name of the project's `.md` file; the summary file has the same name with `.sessions.jsonl`.
- There is no backup and no undo. To forget one fact, edit the file or ask the agent.
- If something could not be cleared, the command names it instead of reporting success, and `agentao.log` has the reason. A memory file that is a symbolic link is not written through, so it is reported this way.

## Back up and move memory

The files are plain text, so copy them:

```bash
cp -R ~/.agentao/memory ~/agentao-memory-backup
```

On another machine, or at another path, the project files need the name of the project root there. Run `/memory` in the project to see it.

## Pitfalls

- **The agent saved something you did not want.** Delete the line, or tell the agent to. If there is a pattern, tell it ("don't save memories about X").
- **Memory ≠ skills.** A skill teaches the agent how to do a task; memory tells it what is true about you or the project.
- **Memory ≠ project rules.** Rules for everyone who works on the project belong in `AGENTAO.md`, in git.
- **Secrets.** The agent is told never to store credentials, but nothing stops a write. Do not ask it to remember passwords or tokens.
- **Long documents.** Keep them in a file and save the path.
- **Two sessions at once.** Two sessions that edit the same file at the same moment can lose one edit.

## Troubleshooting

### Memory doesn't reach the prompt

1. Run `/memory`. Check that the file has the text and that it is not past the 4 KB cut.
2. If it says `symbolic link, not read`, replace the link with a real file.
3. If it says `unreadable`, `agentao.log` has the reason. Check the file's permissions.
4. A fact in another project's file is not shown here. Move it to `user.md` if it holds everywhere.
5. `agentao doctor` lists the files, their sizes and the directory modes without starting a session.

### Session summaries are missing

- A summary is written only when a full compaction **succeeds**. A short session never compacts, so it has no summary.
- A summary cut off at the token limit is not used: the compaction fails with `summary_truncated`, and history stays as it was. It counts toward the breaker like an empty summary. The exception is a compaction after the API reports a context overflow: if the response already holds summary text, it is kept and marked incomplete, and `agentao.log` gets a warning, because the last step keeps no summary at all. Such a summary stays in the current session and is not saved for later ones.
- After three failed automatic compactions in a row, the breaker pauses automatic compaction. `/context` then shows `Compact breaker: open (3/3 consecutive failures, last: …)`. Run `/compact`: it runs as a probe, and a success closes the breaker. `/clear` also closes it.
- A compaction can be **cancelled** on purpose: by a `PreCompact` command hook that returns `{"hookSpecificOutput": {"compactionDecision": "cancel"}}`, or by a host's `compaction_controller=`. A cancel does not count toward the breaker and does not show in `/context`. Look for `Compaction cancelled:` in `agentao.log`.
- `/memory clear` deletes the summaries of **every** session. `/new` and `/clear` keep them.

## Where to go next

| Want to… | Read |
|----------|------|
| Diagnose context blow-up | [7. Context & Status](./7-context-status) |
| Use, isolate or clear memory from an embedding host | [Part 5.5 · Memory System](/en/part-5/5-memory) |
| See where memory sits in the system prompt | [Part 5.6 · System Prompt](/en/part-5/6-system-prompt) |

---

::: info Where this fits
`/memory` reads `agent.memory_files`, `/memory import` calls `agentao.memory.migration`, and `/memory clear` calls `Agentao.clear_memory()`. An embedding host has the same surface.
:::

::: tip Authoritative help
Command syntax: `/help`. Behavior: [`agentao/cli/commands_ext/memory.py`](https://github.com/jin-bo/agentao/blob/main/agentao/cli/commands_ext/memory.py). The files: [`agentao/memory/files.py`](https://github.com/jin-bo/agentao/blob/main/agentao/memory/files.py).
:::
