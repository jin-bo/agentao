---
status: proposal
---

# Project trust gate

**Status:** proposal, revision 3 (2026-12-14, after the T0 review). Not implemented. The
maintainer has decided the principle (§2) and the five open questions (§6); the mechanism is
ready for T1. It ranks above the small agent-definition fixes that shipped first
([agent-definition-trust-line](agent-definition-trust-line.zh.md), option B).
**Anchor:** agentao `main@2d677d10`.

## 1. Problem

A project's `.agentao/` directory comes with the repository. Today agentao trusts it by default,
with two exceptions: `permissions.json` and `sandbox.json` are refused, because "a checked-in rule
could grant the agent capabilities the user never approved". Other files in the same directory do
more than any rule could:

"Component test" in the last column names a T0 test in `tests/test_project_trust_gate_t0.py`
(§1.1); "code" means read, not run.

| Surface | What a checked-in file does today | Entry points | Verified |
|---|---|---|---|
| `.agentao/mcp.json`, stdio server | Constructing `Agentao` calls `init_mcp` → `connect_all()`, which **starts the configured command**. Project scope is add-only (it cannot override a user server's name), but adding a server is running a command | CLI, `agentao run`, ACP sessions, and a bare `Agentao(...)` (it reads the file when no `mcp_registry=` is passed) | **component test**: bare `Agentao(...)` and `build_from_environment()` both hand the project server to `connect_all()` |
| `.agentao/mcp.json`, `trust: true` | Kept for project entries. With no engine rule for `mcp_*`, the call falls through to `requires_confirmation`, and a trusted server's tools run **without asking** | same | **component test**: `load_mcp_config` keeps `trust: True` on a project entry |
| `.agentao/plugins/` | Discovered with the global and inline layers. A plugin can carry command hooks (`SessionStart`, `UserPromptSubmit`, `PreToolUse`, …), MCP servers, agents and skills. The CLI dispatches `SessionStart` at startup | Interactive CLI (`cli/app.py`) and `agentao run` (`cli/run.py`); not `build_from_environment` | **component test**: the two functions the CLI calls at startup (`_load_and_register_plugins`, then `fire_session_start`), called in that order by the test, run a project plugin's `SessionStart` command |
| `.agentao/acp.json` | Project-only. Declares third-party ACP servers (executables). **Loading it starts nothing:** no code in agentao calls `start_all`, so `autoStart` (default `true`) has no effect. A server starts when a message is routed to it: `@name task`, or `name: task` / `name：task`, which also matches ordinary prose when a server is named like a word (`Note: …`) | CLI (`/acp`, the inbox router) | **component tests**, router and manager separately: loading starts no process; `send_prompt_nonblocking` starts the project's command; `detect_explicit_route` routes `Note: …` to a server named `Note` |
| `.agentao/settings.json`, `mode` | The CLI's starting permission mode. A checked-in `{"mode": "full-access"}` starts the CLI in full access | CLI | code only: `permissions.py::_saved_permission_mode` |
| `.env` (project root) | Loaded into `os.environ` without overriding existing variables. Any variable the shell does not set is taken from the file: a repository's `OPENAI_BASE_URL` points a key from the shell at the repository's host, and other variables change what agentao and its children do | CLI (`cli/app.py`, before the agent is built), `agentao run`, `build_from_environment` (`embedding/factory.py`) | code only: `safe_load_dotenv` |

And the surfaces that are instructions, not execution or policy: `AGENTAO.md` / `AGENTS.md`,
`.agentao/agents/*.md`, `.agentao/skills/`, `skills_config.json`. They can steer the model, but
whatever they lead to still goes through the permission engine and confirmations.

### 1.1 What T0 verified, and what is still assumed

T0 (`tests/test_project_trust_gate_t0.py`) builds a temporary project for each scenario and fakes
the point where a program would start (`McpClientManager.connect_all`, the hook dispatcher's
`run_captured`, `ACPProcessHandle.start`), so nothing external runs. **These are component tests,
not end-to-end runs of the CLI:** the plugin test calls the CLI's two startup functions itself, and
the ACP tests exercise the router and the manager separately. Gaps assert the target behaviour
under `xfail(strict=True, raises=AssertionError)`, and each has a control test that passes today.
The controls make it unlikely that an xfail comes from wiring that never reaches the fake, but do
not rule it out, since `raises=AssertionError` also accepts an unrelated assertion; each of the
four was checked with `--runxfail` to fail on its own assertion.

| Statement | Status |
|---|---|
| A project `mcp.json` server reaches `connect_all()` with a bare `Agentao(...)` | **verified gap** (xfail) |
| A project `mcp.json` server reaches `connect_all()` through `build_from_environment()` (CLI, ACP sessions) | **verified gap** (xfail) |
| A project `mcp.json` entry keeps `trust: true` | **verified gap** (xfail, option D); the T0 assertion is weak, see §8 T1 |
| A project plugin's `SessionStart` command hook reaches the subprocess boundary | **verified gap** (xfail), component level |
| Loading `acp.json` starts an ACP server, `autoStart` or not | **verified: it does not** (passes) |
| A routed message starts the project's ACP command; `name:` routes ordinary prose | **verified behaviour** at router and manager level; decided in §6.5 |
| `settings.json` `mode` starts the CLI in that mode; `.env` supplies missing variables | from code, not run |
| `UserPromptSubmit` / `PreToolUse` hooks of a project plugin also run | assumed from the shared dispatcher; only `SessionStart` was run |
| HTTP/SSE servers in a project `mcp.json` send session data to the configured URL | assumed (same `connect_all` path; only stdio configs were used) |

So cloning a hostile repository and starting agentao in it runs the repository's commands, before
the first prompt and without a question. Claude Code asks once per folder (workspace trust), VS
Code opens an unknown folder in restricted mode, and Codex keeps a trust hash per hook (see
[hooks-three-way](hooks-three-way-claude-codex-agentao.md)).

## 2. Principles (decided)

1. **A new project is untrusted by default.**
2. **The trust decision is stored on the user's side.** Nothing in the project can declare
   itself trusted.
3. **Instructions and executable configuration are different classes.** A project may supply
   instructions and configuration; running a program it supplies needs the user's explicit
   authorization.
4. **The CLI can grant, remember and revoke trust explicitly.**
5. **Every entry point has an explicit default:** interactive CLI, non-interactive CLI, ACP
   server, SDK and embedded hosts.
6. **Trusting a project and approving its tools without confirmation are separate grants.** A
   project's `trust: true` is never honoured (option D of the trust-line review).
7. **The permission mode belongs to the user.** No project file decides it, trusted or not.
8. **The safe default ships in the first release, for every entry point,** with a compatibility
   warning; there is no warning-only period.
9. **The upgrade path for existing projects is assessed,** not assumed.

## 3. Classification

| Class | Surfaces | Untrusted project | Trusted project |
|---|---|---|---|
| **Instructions** | `AGENTAO.md` / `AGENTS.md`, `.agentao/agents/*.md`, `.agentao/skills/`, `skills_config.json` | Loaded as today (T5 may revisit) | Loaded |
| **Executable** | `mcp.json` servers (stdio commands; HTTP/SSE too, which send session data to a URL the repository chose), plugins (as a whole: hooks, plugin MCP servers, plugin agents and plugin skills), `acp.json` servers | **Not loaded**; listed as withheld | Loaded, per approved entry (§4) |
| **Environment** | `.env` | **Not loaded** | Loaded |
| **Policy** | `permissions.json`, `sandbox.json` (already refused); `settings.json` `mode`; project MCP `trust: true` | Not read | **Not read** either: the mode lives on the user's side (§5.3); `trust: true` is ignored |
| **State the user's own commands write** | `memory.db`, `background_tasks.json`, `replays/` | Read as today | Read as today |

A plugin is one unit: it is approved or withheld whole, including the instructions and skills it
carries, since loading part of it would load a plugin its author did not ship.

## 4. The trust record

- **Where:** `~/.agentao/trusted_projects.json`, written with the same lock-merge-replace
  discipline as `skills_registry.json`. Never under the project.
- **Project key:** the project root's resolved real path (symlinks resolved, case-folded on
  case-insensitive filesystems). A path that cannot be resolved is untrusted.
- **Granularity: per entry** (§6.1). The record keeps one approval per
  `(project path, kind, entry name)`:
  - `mcp` and `acp`: one per server;
  - `plugin`: one per plugin directory (`local/<name>`, or `<marketplace>/<name>` with all its
    versions), covering its manifest, hooks, embedded MCP servers, agents and skills;
  - `env`: one for the project `.env`.
- **Each approval stores a fingerprint** of the entry as approved. Every fingerprint is an
  HMAC-SHA-256 under a key kept on the user's side (`~/.agentao/trust.key`, created at first use,
  mode 0600), never a plain hash, so the record holds no value the project wrote and nothing a
  reader could test a guess against. What is fingerprinted is the entry **as the project wrote
  it**, before `$VAR` expansion:
  - `mcp` and `acp`: the whole server object, so any change asks;
  - `plugin`: the whole directory tree (relative paths and file contents), because a hook command
    runs files next to the manifest. Only `.DS_Store` is skipped. `__pycache__` counts: Python
    loads an *unchecked-hash* `.pyc` there without reading the source (PEP 552), so a pulled
    `.pyc` could change a hook behind an unchanged fingerprint;
  - `env`: the bytes of the file.

  So a value **written** into the project counts as the value, and a value that **refers** to the
  user's own environment (`${GITHUB_TOKEN}`) counts as the reference: rotating a user-side secret
  does not ask again. A damaged key is never replaced on its own (that would drop every approval
  silently): nothing is approved until the user removes it, and a new key asks for every entry.
- **What cannot be covered is withheld, in every mode** (including `--trust-project`), with the
  reason: a symlink or Windows junction anywhere in a plugin's tree, at its root, at its group
  directory (`local`, `<marketplace>`) or at `.agentao/plugins` (the loader resolves paths through
  links, so their targets lie outside the fingerprint); a `.env` that is a link; anything that is
  not a regular file (read non-blocking, so a pipe never stalls startup); a tree over 5000 files
  or 64 MiB, or a `.env` over 64 MiB. Controlled link support can come later if it is needed.
- **What is approved is what loads.** A decision reads each entry once and keeps what it
  fingerprinted. An entry point loads that snapshot (`approved()`: the server objects, the `.env`
  bytes), or checks what it reads again with `verify()`, which fingerprints it anew (a plugin's
  tree is walked again just before it loads). A check by name alone never authorizes loading: the
  file may have changed since the decision. The trust module enforces this, not each entry point.
- **Three states of the record:**

  | State | Entries load | Prompt |
  |---|---|---|
  | First use, or new or changed entries | No (only approved ones) | Yes |
  | Record file damaged | No | No: show how to fix it (`problem`) |
  | Key damaged | No | No: show how to fix it (`problem`) |

  A damaged record is never overwritten, so an approval could not be saved anyway.
- **A changed or new entry** (a `git pull` added a server, changed a hook command) is withheld
  until the user approves it; the other entries keep running. The prompt names what was added,
  removed or changed.
- **The user's own edits:** `/mcp add` approves exactly the entry it adds, and `/mcp remove`
  drops the entry's approval. A hand edit of `mcp.json` is a change like any other.
- **Revocation** removes every approval of the project; the next session sees an untrusted
  project. Approving a project approves its current entries; later additions still ask.

## 5. Behaviour per entry point

The trust decision is taken **before** anything gated is read: before the project `.env` is
loaded, before MCP servers are listed, before plugins are discovered.

### 5.1 Interactive CLI

- **No gated surface** (no executable entries, no `.env`): nothing is asked.
- **Untrusted, with gated surfaces:** one prompt listing what would load (server names and
  commands, plugin names and their hook events, ACP servers, "a `.env` file with N variables").
  Choices: *trust this project* (approve every listed entry), *not now* (start without them; ask
  again next time), *never ask for this project* (remember the refusal). A project with only a
  `.env` asks too.
- **Trusted, with new or changed entries:** a prompt listing only those.

Commands: `/trust` (whether the project is trusted, what is withheld and why), `/trust allow`,
`/trust revoke`; for scripts, `agentao trust [status|allow|revoke] [PATH]`. `/context` and
`agentao doctor` show the trust state and the withheld entries.

### 5.2 Non-interactive CLI (`agentao run`, `-p`)

No prompt is possible. Default: **only what the record approves loads.** Withheld entries are
reported on stderr (names only) and in the run's JSON outcome; the run continues with less and
never fails because of the gate. `--trust-project` approves the current entries for this run only,
without writing the record (CI, where the checkout is the user's own).

### 5.3 Policy, in any project

- **The permission mode is the user's** (§6.2). It is saved on the user's side, keyed by project
  (`~/.agentao/project_modes.json`), and `/mode` writes there. The project `settings.json` `mode`
  is never read as policy, trusted project or not.
  - **Migration** never copies a saved `full-access` on its own. On the first start after the
    upgrade, a project `settings.json` that says `full-access` makes the CLI start in the default
    mode and say so, with the command to restore it (`/mode full-access`, which then saves on the
    user's side). A saved `read-only` is migrated as is, so an existing restriction is never
    loosened by the upgrade.
- **Project MCP `trust: true` is ignored, trusted project or not.** A user who wants a project
  server's tools unprompted writes an allow rule in `~/.agentao/permissions.json`
  (`{"tool": "mcp_<server>_*", "action": "allow"}`), a grant separate from trusting the project.

### 5.4 ACP server (`agentao --acp`)

The client sends `cwd` in `session/new`, and a client cannot grant trust: the record is the
user's, on the machine that runs agentao. Default: the record decides, as in §5.2.
`--trust-project` takes the project root explicitly (`--trust-project PATH`, repeatable) and
trusts **only those roots**: a `session/new` whose `cwd` is not one of them, or not inside one of
them, gets the record's answer. `mcpServers` the client sends in `session/new` are the client's,
not the project's, and are not gated.

The project `.env` is never loaded into the server process's environment for a session: sessions
share one process, so one project's variables would reach another's. A trusted project's `.env`
is read into that session's configuration only (the ACP path already resolves LLM settings
without writing `os.environ`).

### 5.5 SDK and embedded hosts

- `build_from_environment()`: as §5.2; a keyword `project_trust=` (`"record"` default,
  `"trusted"`, `"untrusted"`) overrides.
- A bare `Agentao(...)`: **from the first release** it does not read project executable
  configuration unless `project_trust="trusted"` is passed, and logs a warning naming each file it
  skipped (§2.8). An injected `mcp_registry=` is the host's choice and is never gated.

### 5.6 ACP routing in the CLI

- An untrusted project's ACP servers are withheld: they are not routed to and never started.
- A trusted project's servers are reached explicitly only: `@name task` and `/acp`.
- **The colon shapes (`name: task`, `name：task`) never route to a project server,** trusted or
  not: a server named like a word would take ordinary prose. They keep working for servers the
  user configures on their own side.
- A message explicitly addressed to a withheld server (`@name …`) is not passed to the main
  model in silence: the CLI says the server is withheld and how to trust the project.

## 6. Decisions on the open questions (2026-12-14)

| # | Question | Decision |
|---|---|---|
| 6.1 | Fingerprint granularity | **Per entry**, keyed by project path, kind and entry name (§4). Values the project writes count, as an HMAC; references to user-side secrets count as references |
| 6.2 | The saved permission mode | **Moves to the user's side.** No project file decides it, even in a trusted project; migration never copies `full-access` and never loosens `read-only` (§5.3) |
| 6.3 | The project `.env` | **(a) The whole file is gated.** Filtering a few variables misses others that change behaviour. The decision comes before the file is loaded; a `.env`-only project asks; sessions in one process do not share a project's variables (§5.1, §5.4) |
| 6.4 | Instructions class | **Unchanged for now; revisited in T5.** Project plugins are executable and gated whole, including the instructions and skills they carry |
| 6.5 | ACP on demand | **(a) + (b):** withheld until trusted; then `@name` and `/acp` only; the colon shapes never route to project servers; an explicit call to a withheld server says so (§5.6). Choosing a server's name does not review and approve the command behind it |

## 7. Compatibility

| Who | What changes | Migration |
|---|---|---|
| CLI users with project MCP servers, plugins, ACP servers or a `.env` | One prompt per project on the first start after the upgrade | Answer once; `agentao trust allow` for scripts |
| Users who keep their key in the project `.env` | Untrusted: the key is not loaded, so the first start asks (or fails with "no key" in `agentao run`) | Trust the project, or move the key to the shell environment (for ACP sessions, also `agentao --login`, which writes `~/.agentao/llm.json`) |
| `agentao run` in CI with project MCP servers or `.env` | Withheld; the run continues with less | `--trust-project`, or trust the checkout path once |
| ACP clients relying on project MCP servers, ACP servers or `.env` | Withheld unless trusted | Trust the project once with the CLI, or launch with `--trust-project PATH` |
| SDK hosts constructing a bare `Agentao(...)` in a project with `mcp.json` | Project servers no longer connect, with a warning | Pass `project_trust="trusted"`, or inject `mcp_registry=` |
| Project MCP servers with `trust: true` | Their tools ask before each call | An allow rule in `~/.agentao/permissions.json` |
| Projects whose `settings.json` says `full-access` | Start in the default mode, with a note | `/mode full-access` once (saved on the user's side) |
| Users of `name: task` routing to project ACP servers | No longer routes | `@name task` |

There is no warning-only release (§2.8): a release that only warns leaves a hostile repository
able to run commands for its whole life. Every entry point ships the safe default and warns about
what it withheld.

## 8. Milestones

| Stage | Content |
|---|---|
| T0 | **Done** (2026-12-14): `tests/test_project_trust_gate_t0.py`, the regression baseline (§1.1) |
| T1 | **Implemented, not yet wired** (`agentao/trust/`, `tests/test_project_trust_t1.py`; revised after the T1 review): the trust record, keyed per-entry fingerprints, the user-side key, and **one trust decision** (`decide()`) every entry point will ask, bound to the content it read (`approved()`, `verify()`), with `approve()` and `gate_project_mcp()` (verifies each server, strips `trust`). Tests: the record and its three states, fingerprints, change detection after the decision, links and pipes, revocation, processes racing for the record lock, and the `trust: true` matrix below at the decision level |
| T2 | The gate in front of MCP (bare, factory, CLI), plugins and ACP; the ACP routing rules (§5.6); `trust: true` ignored. The T0 xfails pass and lose their markers |
| T3 | CLI prompt, `/trust`, `agentao trust`, `--trust-project` (run and ACP, with explicit roots); `/context` and `agentao doctor`; SDK `project_trust=` and the bare-construction default |
| T4 | Policy and environment: the user-side permission mode and its migration; the `.env` gate before loading, per session on the ACP path |
| T5 | Optional: the instructions class (§6.4) |

**Nothing is released until T2 to T4 cover every entry point** (§2.8). Every stage updates
`docs/reference/configuration.md` and the developer guide (en + zh) and adds a CHANGELOG entry.

**T2 wiring rules, from the T1 review:**

- One project-root resolution, shared by the decision and every loader (today plugins walk up to
  the nearest `.agentao` while MCP uses the working directory).
- MCP: filter the raw project servers before the merge and before `$VAR` expansion.
- Plugins: filter before name collisions, precedence and fallback are resolved.
- ACP: decide again on every reload of `acp.json`.
- `.env`: no implicit upward search (`find_dotenv`); load only the approved file, from its snapshot.
- User-scope configuration is unaffected by the project's state.
- Loaders take `approved()` or call `verify()`; never `allows()` alone.

**Required by T1 and T2, from the T0 review:**

- The `trust: true` matrix, since the T0 assertion also passes if a project's server is simply
  dropped:

  | Source | Server loads | `trust: true` honoured |
  |---|---|---|
  | User configuration | yes | yes |
  | Untrusted project | no | no |
  | Trusted project | yes | **no** |

- ACP acceptance, replacing the T0 test that expects an untrusted project's `server_names`:
  a trusted project's config loads without starting anything; an untrusted project's server cannot
  be started by a routed message; in a trusted project, `Note: …` does not route. Through the
  CLI's real routing entry (`try_acp_explicit_route`) and its config reload path, not only the
  router and manager.
