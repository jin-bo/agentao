# 5.5 Memory System

> **What you'll learn**
> - The two kinds of data memory holds: long-term Markdown files and session summaries
> - When each is on, where it is stored, and how to isolate tenants
> - How to show and clear memory from your host

Memory lets the agent **remember across sessions**: user preferences, project facts, conventions. It is distinct from conversation history, which holds this session's messages.

| Kind | Storage | Who writes it |
|------|---------|---------------|
| **Long-term memory** | Two Markdown files, `user.md` and `projects/<name>-<hash12>.md` | The model, with `write_file` and `replace`; the user, with any editor |
| **Session summaries** | The project's `.sessions.jsonl`, or in memory | The context compactor |

Both reach the model in one block, `<memory-stable>`, at the end of the system message.

::: warning Changed in 0.6.0
Memory was SQLite until 0.5.x. The `save_memory` tool, the `<memory-context>` recall, the memory crystallizer, its review queue and `MemoryGuard` are gone. Agentao opens no `memory.db` any more: the file stays on disk, and nothing in it reaches the model until you [import it](#import-0-5-x-memories). See [Hosts written for 0.5.x](#hosts-written-for-0-5-x).
:::

## Markdown memory files

Long-term memory is two Markdown files that the model edits with its ordinary file tools. There is no memory tool: `save_memory` was removed in 0.6.0 (design [`file-based-memory.md`](https://github.com/jin-bo/agentao/blob/main/docs/design/file-based-memory.md) §4.1–§4.3).

```
<memory root>/                 # default ~/.agentao/memory/
  user.md                      # facts true in every project
  projects/
    <name>-<hash12>.md         # facts about this project
    <name>-<hash12>.sessions.jsonl
```

**When it is on** (`memory_dir=`, keyword-only):

| Construction | Long-term memory files |
|--------------|------------------------|
| A bare `Agentao(...)` | Off |
| `build_from_environment()` | On, at `~/.agentao/memory/` |
| `build_from_environment(memory_manager=...)` | Off. The host's manager may be how it isolates users or tenants, so the running account's `user.md` stays out of those sessions |
| `build_from_environment(filesystem=...)`, anything but `None` or exactly a `LocalFileSystem` | Off, for the same reason. A `LocalFileSystem` subclass counts as a host filesystem |
| Either, with an explicit `memory_dir=` | That root; `None` turns it off |

A relative `memory_dir` is taken from `working_directory`. Do not put it inside a working directory's `.agentao/`: the factory reads an unknown entry there as project configuration, so the next start can resolve another project root and open new, empty project files. Without a `memory_manager=`, the root also holds the project's session summaries, under the rules in [Session summaries](#session-summaries).

**What the model sees.** At the end of the system message, a *Long-term Memory* section names the two absolute paths and how to use them. The instructions follow the tools the agent actually has: appending a bullet with `write_file(..., append=true)`, changing or forgetting a line with `replace`, and reading the file back with `read_file`. The files' content goes into `<memory-stable>` as `<memory-file>` elements. Each file shows at most 4,096 bytes, cut at the last complete line and followed by a note that asks the model to consolidate it. Each file is redacted (`secret_scan.redact`), tag-stripped and XML-escaped first. A memory file that is a symlink is shown as a one-line note and not read. After each tool batch the files are read again, and the system message is rebuilt only when their rendered content changed.

**Writing outside the workspace.** The memory files are usually outside the workspace, where `write_file` and `replace` refuse to write. The parent agent's own two tools make one exception: an absolute `file_path` that, normalised, equals a memory file's path exactly. A `~/…`, relative or aliased spelling is not a memory write, and a memory file that is a symlink is refused. Sub-agents get no exception. A memory file inside the workspace is an ordinary workspace file.

**Permissions.** Without a rule, a write under `~/.agentao/` asks in `workspace-write`. So agentao adds one `allow` rule per file and tool (source `injected:memory`) to an engine **it built**: the factory's, the `permission_mode=` preset's, and the ACP server's. A `permission_engine=` you pass is never changed, so there a memory write asks. Your own `deny` rules still come first.

**Directories.** With the default local filesystem, the root and `projects/` are created with mode `0700` at start if they are missing. No file is created. If you turn memory on under your own `filesystem=` with `memory_dir=`, the files are read through it and no directory is created: you own the layout and must allow the paths.

The model is told never to store credentials, but nothing stops a write. Redaction applies where the content leaves the file, in the prompt. The cross-session summary tail is redacted the same way, before its last 800 characters are taken.

## Session summaries

The context compactor saves a summary only when a full compaction **succeeds** (`ContextManager.commit_compaction`). A skipped, cancelled or failed compaction writes nothing. Microcompaction writes no summary. A summary whose window held MCP-skill content is not saved either.

A summary reaches the model through exactly one channel:

| Summary from | Channel |
|--------------|---------|
| The current session | `agent.messages`, as a `[Conversation Summary]` block |
| An earlier session | The `<session>` part of `<memory-stable>` |

`get_cross_session_tail()` takes the 10 newest summaries, drops those whose `session_id` is the current one, and joins up to 3 of the rest. It keeps the newest 800 characters of them (`SESSION_TAIL_CHARS`). The tail is read once per session, at the first prompt build, and again only after `archive_session()` or a clear. A turn or a compaction reads no summary file.

Where summaries are stored (first match wins):

| Case | Store |
|------|-------|
| The host passed `memory_manager=` | That manager's `project_store`, or the `summary_store=` it was built with |
| No memory root (a bare `Agentao(...)` without `memory_dir=`, or `memory_dir=None`), or no project key for the root | In memory: kept across sessions of that agent, gone when it closes |
| The default `filesystem` (`None`) or exactly a `LocalFileSystem` | `<memory root>/projects/<name>-<hash12>.sessions.jsonl`; the factory's root is `~/.agentao/memory/` |
| Any other `filesystem=` | In memory |

The project file is shared by sessions started at the project root and in its subdirectories. It holds one JSON object per line, appended after each successful compaction. A summary that was cut off at the token limit is not written. Lines that cannot be read are skipped. A summary file that is itself a symlink is not read or written. Clearing deletes the file. Summaries that 0.5.x wrote to `.agentao/memory.db` stay there and are no longer read.

The current session id is set by `archive_session(session_id)`. The CLI and ACP pass the conversation id, so a resumed conversation keeps its own summaries out of the tail. **A host that resumes its own conversations must do the same:**

```python
agent.memory_manager.archive_session(conversation_id)
```

Without an argument, `archive_session()` picks a fresh random id. The resumed conversation's own summaries then come back as an "earlier session", and the model sees them twice. `archive_session()` returns `None` and reads no store.

## A store that cannot be read

Memory never stops the session. A memory file that cannot be read is left out of the prompt, with a warning in `agentao.log`. A summary that cannot be saved logs a warning, and the compaction stays. A summary store that cannot be read leaves the earlier sessions' summaries out.

`MemoryManager.take_store_problems()` returns one message per session-summary store that could not be opened or read, each message once. The CLI prints them before the prompt and after each `/goal` turn. A host that embeds Agentao can call it after each turn:

```python
reply = agent.chat(message)
for problem in agent.memory_manager.take_store_problems():
    ui.warn(problem)
```

## Choosing what your host keeps

| You want | Pass |
|----------|------|
| No long-term memory, summaries in memory only | A bare `Agentao(...)`, or `build_from_environment(memory_dir=None)` |
| Both, on disk under your own directory | `memory_dir=<dir>` |
| Summaries in your own store, no Markdown files | `memory_manager=MemoryManager(project_store=<your store>)` |
| Both of the last two | `memory_manager=` and `memory_dir=` |

Agents built by `build_from_environment()` share `~/.agentao/memory/user.md`, and working directories under one project root share its project files and their clear. Distinct `working_directory` values alone are **not** isolation. For multi-tenant isolation, see [6.4 Multi-tenant & filesystem](/en/part-6/4-multi-tenant-fs#the-user-level-memory-trap).

A manager you pass in is yours to close: `agent.close()` leaves it open, so call `agent.memory_manager.close()` after it.

### Your own summary store

`MemoryManager(project_store=...)` keeps session summaries in any object with the `MemoryStore` summary methods (`agentao/capabilities/memory.py`):

```python
save_session_summary(record) -> None
list_session_summaries(session_id=None, limit=20) -> list   # newest first
clear_session_summaries(session_id=None) -> int             # None clears every session
```

The other methods of the `MemoryStore` protocol, for long-term memories and the review queue, are deprecated. Agentao does not call them, and 0.7.0 removes them. `SQLiteMemoryStore` still has them too, for a host that uses the store directly.

## Sub-agent memory boundary

A sub-agent shares no memory with its parent (`agents/tools/_inherit.py::_child_memory_manager`). It gets no memory files, no memory instructions and no exception to write one. Its compaction summaries go to a store in memory that is discarded with it. Its briefing comes from `parent_context`, and it reports facts worth keeping to the parent.

## Memory management UI in your host

```python
# Show: the two paths and their state
if agent.memory_files is not None:
    for path, state in agent.memory_files.describe():
        print(path, state)              # e.g. "312 bytes", "not created yet"

# This session's summaries
for record in agent.memory_manager.get_recent_session_summaries(limit=10):
    print(record.summary_text)

# Clear everything
result = agent.clear_memory()
if not result.ok:
    print("still in place:", ", ".join(result.not_cleared))
```

`Agentao.clear_memory()` empties each existing Markdown file, then deletes the session summaries in the manager's store. It confirms each step by reading back, goes on when one step fails, never raises, and leaves the conversation alone. The result has:

| Field | Meaning |
|-------|---------|
| `ok` | Nothing is left in `not_cleared`. **Check this one** |
| `files_cleared` | Paths of the files that were emptied. A file that did not exist is in no list |
| `session_summaries_cleared` | Whether the summaries were confirmed deleted |
| `not_cleared` | The paths, or `"session summaries"`, that could not be confirmed. A memory file that is a symlink is not written through, so it is listed here |

To delete only the summaries, call `agent.memory_manager.clear_all_session_summaries()`. It returns `True` only when the delete was confirmed.

**Compliance value**: "show the user what AI remembers about them" and a "forget me" button are often SaaS hard requirements.

::: warning Before building "forget me"
`clear_memory()` reaches the current files of one agent. It does not reach:

- **`user.md` and the summaries of other roots.** With the factory's defaults, `user.md` belongs to the running account, not to one of your tenants.
- **0.5.x data.** The old `memory.db` files are not changed, even by an import, so their rows stay. Dispose of the files yourself.
- **Transcripts.** Saved sessions, replay files and `agentao.log` keep their own copies of what was said.
- **Another running session.** It keeps the summaries it already read until it changes session.
:::

## Memory vs conversation history vs AGENTAO.md

| Content | Use |
|---------|-----|
| "What we just discussed this turn" | Conversation history (`agent.messages`; cleared by `clear_history()`) |
| "User is always a Python + tabs person" | Memory (`user.md`) |
| "This project uses Ruff for linting, port 8080" | `AGENTAO.md` (project-level constraint, committed to git) |
| "Technical plan needed for this turn" | Plan mode (doesn't cross sessions) |

## Hosts written for 0.5.x

| 0.5.x | 0.6.0 |
|-------|-------|
| `MemoryManager.wipe_all()` | `Agentao.clear_memory()`. The old name raises `AttributeError`: a wipe that left the Markdown files in place must not look like a success |
| `mm.get_all_entries()`, `search()`, `upsert()`, `delete()`, `save_from_tool()`, the review-queue methods | Removed from the manager. Read or edit the Markdown files. For your own key/value data, use a store of your own, or `SQLiteMemoryStore` directly until 0.7.0 |
| `MemoryManager(..., guard=...)`, `MemoryGuard`, `SensitiveMemoryError` | Removed. The prompt redacts credentials instead |
| `MemoryManager(user_store=...)` | Accepted and closed, but nothing reads or writes it |
| `clear_all_session_summaries()` returned a count | Returns `True` or `False` and never raises |
| `agent.memory_tool`, `agent.memory_retriever` | Removed |
| `disable_tools={"save_memory"}`, or `save_memory` in `enabled_tools=` | Remove the name: it is no longer a built-in, so `Agentao(...)` raises `ValueError`. To turn long-term memory off, pass `memory_dir=None` |
| `EventType.MEMORY_WRITE`, `MEMORY_DELETE` | Never emitted. The names stay so that old replay files load |
| `ContextManager(llm, memory_tool, ...)` | `ContextManager(llm, max_tokens=..., memory_manager=...)` |
| The `[i18n]` extra | Empty. It only brought the Chinese segmenter for recall |

### Import 0.5.x memories

Your users can run `agentao memory import` ([CLI 6 · Memory](/en/cli/6-memory#import-memories-from-0-5-x)) when they use the default memory root. With your own `memory_dir=`, call the same function once per store:

```python
from agentao.memory.migration import import_legacy

result = import_legacy(
    old_workspace / ".agentao" / "memory.db",
    "project",                          # the rows to take: "user" or "project"
    agent.memory_files.project_path,    # or .user_path
)
if result.status == "failed":           # else "imported", "skipped" or "empty"
    print(result.error)
```

- A bare 0.5.x `Agentao(...)` had no user store, so it saved every memory with the scope `"project"`.
- It uses the local disk directly, not the agent's `filesystem=`. Calling it is your authorisation.
- It creates the target and never changes an existing one (`"skipped"`). It opens the database read-only, and returns a failure instead of raising it.
- Session summaries are not imported.

## ⚠️ Common pitfalls

::: warning Don't ship without these
- ❌ **Cramming big documents into memory**: each file shows only its first 4,096 bytes
- ❌ **Shared memory across tenants**: the default `user.md` belongs to the process account
- ❌ **Forgetting memory outlives `clear_history()`**: "new conversation" still remembers

Each pitfall below has the full fix.
:::

### ❌ Cramming big documents into memory

A memory file is for short statements. Keep a long document in the repository, and let the agent `read_file` it on demand.

### ❌ Shared memory across tenants

Two tenants whose agents come from `build_from_environment()` with its defaults read the **same** `user.md`. Inject a `memory_manager=` per tenant; that also turns the Markdown files off, unless you add a per-tenant `memory_dir=`.

### ❌ Forgetting memory outlives `clear_history()`

A user clicks "new conversation" → `agent.clear_history()`: that clears the conversation, not the memory. If it should forget everything, also call `agent.clear_memory()` **and check `result.ok`**.

## TL;DR

- Long-term memory is two Markdown files that the model edits with `write_file` and `replace`. Session summaries go to a project JSONL file.
- `build_from_environment()` turns both on under `~/.agentao/memory/`. A bare `Agentao(...)` has no files and keeps summaries in memory; `memory_dir=` turns both on under your directory.
- `clear_history()` does **not** clear memory. `Agentao.clear_memory()` does; check `result.ok`.
- Tenants need their own `memory_manager=`, and their own `memory_dir=` if they need long-term memory.

→ Next: [5.6 System Prompt Customization](./6-system-prompt)
