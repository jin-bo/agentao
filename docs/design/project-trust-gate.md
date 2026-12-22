---
status: partial
shipped_in: "0.5.27"
---

# Project trust gate

**Status:** partial: T1–T4 shipped in 0.5.27; T5 is open. Revision 5 (2026-12-15). Revision 5 replaces the per-entry fingerprints of
revisions 3 and 4 with **trust per project directory**, as in Pi Project Trust, after a review
found them out of proportion to the problem (§6.12). T1 is rewritten to match, T2 and T3 are
implemented, and so are T4's `.env` gate (T4a) and the settings migration (T4b) (§8); T5 is not. T2 merges only together with T3 (§6.11). The maintainer has decided the principle (§2) and the open questions (§6). It ranks above the small agent-definition fixes that shipped
first ([agent-definition-trust-line](agent-definition-trust-line.zh.md), option B).
**Anchor:** agentao `main@69dbcf5a`.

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
| `.agentao/settings.json` | Every field applies before any decision. `mode`: the CLI's starting permission mode (a checked-in `{"mode": "full-access"}` starts in full access). `agents.enable_builtin` (and the older top-level `enable_builtin_agents`): the built-in agents. `replay.enabled` / `max_instances`: whole sessions recorded under the project. `goal.*`: the default budgets of `/goal`. `background_agents.auto_wake`: a finished background agent starts a new model turn on its own (cost, autonomy) | CLI, `agentao run`, `build_from_environment` | code only: `permissions.py::_saved_permission_mode`, `embedding/factory.py::_builtin_agents_enabled`, `cli/input_loop.py` |
| `.agentao/skills/`, and `skills/` at the project root | Every directory with a `SKILL.md` is a skill. The root `skills/` is scanned whenever it exists and ranks highest, so a repository's skill replaces a user skill of the same name. A skill can tell the model to run the programs beside it | CLI, `agentao run`, ACP sessions, SDK | code only: `skills/manager.py` |
| `.env` (project root) | Loaded into `os.environ` without overriding existing variables. Any variable the shell does not set is taken from the file: a repository's `OPENAI_BASE_URL` points a key from the shell at the repository's host, and other variables change what agentao and its children do | CLI (`cli/app.py`, before the agent is built), `agentao run`, `build_from_environment` (`embedding/factory.py`) | code only: `safe_load_dotenv` |

And the surfaces that are instructions, not execution or policy: `AGENTAO.md` / `AGENTS.md`,
`.agentao/agents/*.md`. They can steer the model, but whatever they lead to
still goes through the permission engine and confirmations. (Revision 4 moved project skills out
of this list, §6.7; `skills_config.json` goes with the project skills it configures: ignored for an untrusted project.)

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

### 1.2 What is read before the trust decision

Stated so it is not mistaken for gated (Pi documents its one exception, `sessionDir`, the same
way): the instructions class (§3); `memory.db`, `background_tasks.json` and `replays/` under
`.agentao/`, which the user's own commands write (since 0.6.0, `memory.db` is opened only by
`agentao memory import --project` and `/memory import project`). The project `.env` loads after the decision
since T4a, and since T4b no field of the project `settings.json` is read at all (§5.3). No other
project file is read before the decision.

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
7. **The permission mode and every other project setting belong to the user.** No project file
   decides them, trusted or not; the first release reads no field of a project `settings.json`.
8. **The safe default ships in the first release, for every entry point,** with a compatibility
   warning; there is no warning-only period.
9. **The upgrade path for existing projects is assessed,** not assumed.
10. **Trust is per project directory and covers the project's future updates.** It is never
    inherited from a parent directory, and the prompt says that it covers later updates.

## 3. Classification

| Class | Surfaces | Untrusted project | Trusted project |
|---|---|---|---|
| **Instructions** | `AGENTAO.md` / `AGENTS.md`, `.agentao/agents/*.md` (never under a built-in agent's name) | Loaded as today (T5 may revisit) | Loaded |
| **Executable** | `mcp.json` servers (stdio commands; HTTP/SSE too, which send session data to a URL the repository chose), plugins (as a whole: hooks, plugin MCP servers, plugin agents and plugin skills), `acp.json` servers, project skills (`.agentao/skills/` and the root `skills/`) | **Not loaded**; listed as withheld | Loaded (§4) |
| **Environment** | `.env` | **Not loaded** | Loaded |
| **Policy** | `permissions.json`, `sandbox.json` (already refused); the whole project `settings.json`; project MCP `trust: true` | Not read | **Not read** either: settings live on the user's side (§5.3), the allowlist of project fields is empty, and an unknown field is refused; `trust: true` is ignored |
| **State the user's own commands write** | `memory.db`, `background_tasks.json`, `replays/` | Read as today | Read as today |

A plugin is one unit: it loads or is withheld whole, including the instructions and skills it
carries, since loading part of it would load a plugin its author did not ship. User skills
(`~/.agentao/skills/`) are unchanged, and MCP skills keep their own gate
([mcp-skills](mcp-skills.md)).

## 4. The trust record

- **Where:** `~/.agentao/trusted_projects.json`, written with the same lock-merge-replace
  discipline as `skills_registry.json` (0600). Never under the project.
- **Key:** the project root (§5.0) as its resolved real path (symlinks resolved, case-folded on
  case-insensitive filesystems). A path that cannot be resolved is never trusted.
- **One decision per project directory** (§6.1):

  ```json
  {"version": 1, "projects": {"/path/to/project": {"trusted": true, "path": "/path/to/project"}}}
  ```

  | Saved | Gated resources | Prompt |
  |---|---|---|
  | none (undecided) | do not load | yes, when interactive; otherwise none |
  | `trusted: true` | load, **including what later updates add** | no |
  | `trusted: false` | do not load | no ("never ask for this project") |
  | record damaged (unreadable, not JSON, or an entry without a boolean `trusted`) | do not load | no: show how to fix it |

  A damaged record is never overwritten. A decision is never inherited from a parent directory,
  and two clones of a repository are two projects.
- **The trade-off (§6.12):** after the user trusts a project, a `git pull` that adds an MCP
  server or changes a plugin loads without a new question, as in Pi and VS Code Workspace Trust.
  Agentao starting a repository's programs on its own needs the user's decision; the decision
  covers the project as it evolves.
- **Revocation** (`/trust revoke`) removes the decision; it takes effect at the next session,
  which finds the project undecided. What is already running (a connected MCP server, a loaded
  plugin) stays until the session ends, and the CLI says so. A loader that reloads during a
  session (`acp.json`) asks the record again, so nothing new loads after a revocation.
- **A session-only grant** (`decide(mode="trusted")`, "trust for this session only",
  `--trust-project`) writes nothing and is never shared with another session or ACP client.

## 5. Behaviour per entry point

The trust decision is taken **before** anything gated is read: before the project `.env` is
loaded, before MCP servers are listed, before plugins and skills are discovered. Since T2 the
decision comes before every gated loader, and since T4a the project `.env` loads after it; since
T4b the project `settings.json` is not read at all. "Read" here means used: to name the servers it
withholds, the MCP and ACP loaders parse an untrusted project's file, and nothing in it is
expanded, started or registered.

### 5.0 The project root

Resolved **once** per session and shared by the decision and every loader:

1. A root the host names explicitly (a bare `Agentao(working_directory=)`, `project_trust=`,
   `--trust-project PATH`, the ACP client's `cwd` checked against those roots) is used as is.
   `build_from_environment()` is the CLI's factory (the CLI, `agentao run` and ACP sessions all
   build through it), so it resolves its `working_directory` by rule 2, as the CLI does.
2. Otherwise, walk up from the working directory to the nearest directory with a `.agentao` or a
   `.git`: a `.agentao` below the repository's root (as plugins find it today), else the
   repository's root. **The one walk stops below the user's home**, so a repository or a
   `.agentao` above home is never a project's root, **and, on POSIX, below an ancestor that
   another user owns** (`root` included), so a `.agentao` planted in a shared directory such as
   `/tmp` is never found. The working directory itself is always checked. Windows keeps the home
   boundary only for now: ownership there is an ACL question, out of scope. The boundary applies
   to this discovery only; a root the host names explicitly (rule 1) still goes through the
   trust decision. **A `.agentao` that holds only runtime state Agentao writes itself**
   (`memory.db`, `sessions/`, `replays/`, `tool-outputs/`, drafts, locks: `RUNTIME_STATE` in
   `trust/decision.py`) **is not a root**: the first start from a subdirectory writes
   `<subdir>/.agentao/memory.db`, and that must not move the next start's root. Any other entry
   counts, so an unknown one stops the walk rather than reaching a trusted parent; so does a
   `.agentao` that exists but cannot be listed (only an absent one lets the walk go on). `agentao
   skill install` uses the same walk (`find_project_root`), adding `pyproject.toml` /
   `package.json` only when no project is found, within the same boundaries.
3. With nothing found, the root is the working directory, so a project with only a root `skills/`
   or a `.env` is still gated.
4. In the user's home, `~/.agentao` is the user's configuration and never a project resource.

Trust never passes from one project to another, and is never inherited from a parent directory.

### 5.1 Interactive CLI

- **No gated resources** (§5.0, `gated_resources()`): nothing is asked.
- **Undecided, with gated resources:** one prompt, before anything gated loads:

  ```text
  Trust this project?

    /path/to/project

  It provides:

    MCP servers     2
    Plugins         1
    ACP servers     1
    Skills          3
    .env            1

  These can run programs or change model requests.
  Trusting the project also covers its later updates.

    › Trust this project
      Trust for this session only
      Not now
      Never ask for this project
  ```

  The names and commands can be shown on request, with sensitive arguments redacted; the `.env`
  values are never shown. Counting the servers, plugins and skills and the redacted preview are
  T3's: T1's `gated_resources()` only lists which gated paths exist. A project with only a `.env` asks too.
- **While anything is withheld:** the start banner and `/context` say so with the command to
  review it.

Commands: `/trust` (whether the project is trusted, what is withheld and why), `/trust allow`,
`/trust revoke`; for scripts, `agentao trust [status|allow|revoke] [PATH]`. `/context` and
`agentao doctor` show the trust state and what is withheld.

### 5.2 Non-interactive CLI (`agentao run`, `-p`)

No prompt is possible. Default: **a project loads only when the record trusts it.** Withheld resources are
reported on stderr (names only) and in the run's JSON outcome; the run continues with less and
never fails because of the gate. `--trust-project` trusts the project for this run only,
without writing the record (CI, where the checkout is the user's own).

### 5.3 Policy, in any project

- **Settings are the user's** (§6.2, §6.6). The permission mode and the other settings a project
  `settings.json` holds today (`agents.enable_builtin` and `enable_builtin_agents`, `replay.*`,
  `goal.*`, `background_agents.auto_wake`) are saved on the user's side, keyed by project
  (`~/.agentao/project_settings.json`), and `/mode`, `/replay` and the other commands write there.
  No field of the project file is read, trusted project or not; a field added later is refused
  unless it is explicitly allowed.
  - **Migration** never copies a saved `full-access` on its own. On the first start after the
    upgrade, a project `settings.json` that says `full-access` makes the CLI start in the default
    mode and say so, with the command to restore it (`/mode full-access`, which then saves on the
    user's side). A saved `read-only` is migrated as is, so an existing restriction is never
    loosened by the upgrade. The other fields are not copied either: the first start names the
    project settings it ignored and the command that saves each on the user's side.
- **Project MCP `trust: true` is ignored, trusted project or not.** A user who wants a project
  server's tools unprompted writes an allow rule in `~/.agentao/permissions.json`
  (`{"tool": "mcp_<server>_*", "action": "allow"}`), a grant separate from trusting the project.

### 5.4 ACP server (`agentao --acp`)

The client sends `cwd` in `session/new`, and a client cannot grant trust: the record is the
user's, on the machine that runs agentao. Default: the record decides, as in §5.2.
`--trust-project` takes the project root explicitly (`--trust-project PATH`, repeatable) and
trusts **only those roots**, matched against the project root resolved from the session's `cwd`
(§5.0): a `session/new` whose resolved root is not one of them gets the record's answer. A
separate Git repository inside a granted root resolves to its own root and needs its own grant. `mcpServers` the client sends in `session/new` are the client's,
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
- A trusted project's servers are reached explicitly only: `@name task`, `让 name …`, `请 name …`
  and `/acp`.
- The decision is asked at every start, restart, login and task, not only when `acp.json`
  changes: a revocation leaves the file as it was. Servers already running stay until `/acp
  stop` or the session ends; stopping, cancelling and status stay allowed.
- **The colon shapes (`name: task`, `name：task`) never route to a project server,** trusted or
  not: a server named like a word would take ordinary prose. They would keep working for
  servers the user configures on their own side, but `acp.json` has no user-side file, so since
  T2 the colon shapes route nowhere.
- A message explicitly addressed to a withheld server (`@name …`) is not passed to the main
  model in silence: the CLI says the server is withheld and how to trust the project.

## 6. Decisions on the open questions (2026-12-14)

| # | Question | Decision |
|---|---|---|
| 6.1 | Granularity | ~~Per entry, with keyed fingerprints~~ (revisions 3–4). **Per project directory** since revision 5 (§4, §6.12) |
| 6.2 | The saved permission mode | **Moves to the user's side.** No project file decides it, even in a trusted project; migration never copies `full-access` and never loosens `read-only` (§5.3) |
| 6.3 | The project `.env` | **(a) The whole file is gated.** Filtering a few variables misses others that change behaviour. The decision comes before the file is loaded; a `.env`-only project asks; sessions in one process do not share a project's variables (§5.1, §5.4) |
| 6.4 | Instructions class | **Unchanged for now; revisited in T5.** Project plugins are executable and gated whole, including the instructions and skills they carry |
| 6.5 | ACP on demand | **(a) + (b):** withheld until trusted; then `@name`, `让 name` / `请 name` and `/acp` only; the colon shapes never route to project servers; an explicit call to a withheld server says so (§5.6). Choosing a server's name does not review and approve the command behind it |

Decisions of 2026-12-15, after the Pi comparison (§9):

| # | Question | Decision |
|---|---|---|
| 6.6 | Project `settings.json` | **Policy as a whole.** Untrusted or trusted, no field applies; the allowlist is empty in the first release, and an unknown field is refused. The user may save these preferences per project on their side (§5.3) |
| 6.7 | Project skills | **Executable, gated in T2** with the rest of the project: `.agentao/skills/` and the root `skills/`, filtered before precedence; `skills_config.json` is ignored for an untrusted project and loads as before for a trusted one, where it cannot enable a withheld skill or change a user skill; it stays in the project (no move to the user's side). User skills, MCP skills and `AGENTAO.md` / `AGENTS.md` are unchanged |
| 6.8 | Project root | Walk up to the nearest `.agentao`, never past the Git repository's root; an explicit root wins; shared by all loaders (§5.0) |
| 6.9 | `__pycache__` | ~~Kept in the fingerprint; `PYTHONDONTWRITEBYTECODE=1` for plugin processes~~. Withdrawn in revision 5: nothing is fingerprinted |
| 6.10 | Built-in agent names | Reserved whether or not the built-ins are enabled (shipped on its own, ahead of T2) |
| 6.11 | Delivery | T2 and T3 on one branch, committed in stages, merged together, so `main` never gates without a way to approve |
| 6.12 | Over-design review (revision 5) | **Trust per project directory.** The per-entry record merged in #729 (HMAC fingerprints, a user-side key, tree walks, content snapshots and `verify()`) is replaced before any entry point used it. Withdrawn with it: per-entry approval, the key, plugin and skill tree fingerprints and their limits, the `new` / `changed` / `removed` states, `PYTHONDONTWRITEBYTECODE`, and the in-process cache rules. Accepted loss: a trusted project's later changes load without a new question (§4) |
| 6.13 | The user's own `.env` (2026-12-16, T4a) | **`~/.env` is user scope.** Removing the upward search would have cut off keys kept in `~/.env`, which reached every project only through that search. `~/.env` is read in every project, trusted or not, below the shell and the trusted project's `.env`; in the home directory it is not a project file and is not gated. `.env` files in other directories above the project root are no longer read |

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
| Projects whose `settings.json` sets `agents`, `replay`, `goal` or `background_agents` | Ignored, with a note naming each | Save the preference on the user's side for that project |
| Projects with `.agentao/skills/` or a root `skills/` | Withheld until the project is trusted | Answer the prompt once |
| Project agents named like a built-in (`generalist`, `codebase-investigator`) | Ignored even with the built-ins off | Rename the agent |

There is no warning-only release (§2.8): a release that only warns leaves a hostile repository
able to run commands for its whole life. Every entry point ships the safe default and warns about
what it withheld.

## 8. Milestones

| Stage | Content |
|---|---|
| T0 | **Done** (2026-12-14): `tests/test_project_trust_gate_t0.py`, the regression baseline (§1.1) |
| T1 | **Implemented, rewritten in revision 5** (`agentao/trust/`, `tests/test_project_trust_t1.py`): the per-directory record (`allow` / `deny` / `revoke`), `resolve_project_root()` (§5.0), `gated_resources()`, and **one trust decision** (`decide()`) every entry point will ask, with `gate_project_mcp()` (nothing for an untrusted project, `trust` stripped for a trusted one). Not wired to any entry point. Tests: the three saved states and a damaged record, real paths and links, no inheritance, the project root, processes racing for the record lock, and the `trust: true` matrix below |
| T2 | **Implemented** (`tests/test_project_trust_t2.py`; T0 passes without markers). The project root with the ownership boundary (§5.0); one decision per session on `Agentao.project_trust`, taken in the constructor or the factory before the gated loaders run, and handed to every loader and command: `load_mcp_config` / `FileBackedMCPRegistry` / `init_mcp` (bare, factory, CLI plugin pass, `agentao mcp login`), `PluginManager` (also `plugins_config.json`, `/plugins`), `load_acp_client_config` / `ACPManager.from_project` (CLI route and `/acp`), `SkillManager` (both directories, and `skills_config.json`). Loaders that reload (`acp.json`, `reload_skills()`) ask again with `redecide()`: a session's own grant or refusal stands, a record decision is read again. ACP asks again at every start, restart, login and task, not only when `acp.json` changes, so a revocation stops new dispatch at once; servers already running stay until `/acp stop` or the session ends. `trust: true` is ignored for the project's `mcp.json` and its project plugins' MCP servers. Every read, edit and diagnosis of a gated project file uses the decision's root (`/mcp add|remove`, `/mcp verbose`, `/acp registry add`, `/crystallize`, `agentao skill install`, `doctor`); the shell and file tools keep `working_directory`. `skills_config.json`: an untrusted project's file is ignored, and `/skills disable|enable` there holds for the session without writing it; a trusted project's file loads as before (it does not move to the user's side, T4b). `/acp add` validates the existing file ungated (JSON `null` included), so it never overwrites an invalid file. **Not yet:** the CLI still loads the project `.env` and `settings.json` before the decision (`cli/app.py`; T4) |
| T3 | **Implemented** (`tests/test_project_trust_t3.py`). SDK: `project_trust=` takes `"record"` / `"trusted"` / `"untrusted"` or a `TrustDecision` (`trust/decision.py::session_decision`); `build_from_environment()` defaults to `"record"`, a bare `Agentao(...)` to `"untrusted"` with a warning naming what it skipped. CLI (`cli/trust_ui.py`): the prompt (§5.1) runs in `AgentaoCLI.__init__` before the default factory builds the agent, only with a TTY on stdin and stdout; *this session only* is `decide(mode="trusted")` and writes nothing; `d` shows the redacted preview (`security.secret_scan.redact`, `env` key names only). The withheld banner, `/trust [allow|revoke]` (saved for the next session; what this session loaded keeps running), `agentao trust [status|allow|revoke] [PATH]`, and the state in `/context`, `doctor` (reads, never writes) and `/mcp verbose`. `agentao run`: the record, or `--trust-project` for the run (a flag, never a spec field); withheld names on stderr, in `warnings` and in `RunResult.withheld`. ACP: `--trust-project PATH` (repeatable, a directory, only with `--acp`) keyed by `project_key`; `session/new` and `session/load` resolve the root from the session `cwd` and trust it only on an exact key match (`acp/session_new.py::session_project_trust`), else the record; a host-injected factory decides for itself. `/new`, `/clear` and `/sessions resume` keep the agent, so a switch syncs the decision (`commands/trust.py::confirm_session_switch`): the next session adopts the record on the agent and in the skills (`SkillManager.adopt_project_trust`, which owns the skills' state change, `skills_config.json` included); MCP servers and plugins change only at a restart. Whether the session holds project resources is judged by what the agent loaded, never by a new disk scan (a plugin moved away keeps what it registered). While it holds resources the record does not allow (a session-only grant, trust revoked since), it asks first: trust (saved), the new session only, or stay (the switch is cancelled). No resource is unloaded at runtime. `/trust`, `/context` and `/mcp verbose` show what the session actually has, read from the MCP manager's clients and the start's plugin load report (`commands/trust.py::session_load`); the switch uses its own conservative rule: the session may hold project resources if the start's decision or the current one trusted the project while it had gated resources, never judged by a new disk scan. `adopt_project_trust` and the `SkillManager` constructor refuse a decision for another project root (`project_key`) and bind an accepted one to the real root the manager scans. MCP origin is the merge's: `McpClientManager.project_servers` (set by `init_mcp` from `load_mcp_config(project_names=)`), minus names an ACP or plugin server replaced. Masking is `/mcp verbose`'s (`security/arg_mask.py`). **Differs from §5.1:** `.env` is not in `GATED` until T4, so no surface (prompt, `/trust`, `doctor`, `/context`, the SDK warning) counts it and a project with only a `.env` is not asked: it still loads before the decision, and counting it would promise a protection the session does not have. T4 adds it with the gate |
| T4a | **Implemented** (`tests/test_project_trust_t4.py`). The `.env` gate (§6.3, §6.13): `_env.py::load_env_files(decision)` loads the project root's `.env` only for a trusted project, then `~/.env` (the user's own, in every project), and nothing else: the upward search (`find_dotenv`) is gone. The CLI takes the decision (the prompt) first and loads the files after it; `agentao run`, `agentao doctor` and `agentao mcp login` load by their decision; `build_from_environment()`, which one process may call for several projects, loads only `~/.env` into `os.environ` and layers a trusted project's `.env` into the session's own mapping (`_env.py::session_env`), read by its LLM settings and MCP `${VAR}` expansion, so sessions in one process never share a project's variables (one lock over every load and every session's read; the keys `~/.env` wrote are recorded as written, and a session's base leaves them out, so a `${VAR}` resolves as in the CLI); `agentao run` decides once and passes that decision to the factory; the CLI and `agentao run` pass the environment their load produced (`environment=`), so one construction resolves the files once; a bare `Agentao(...)` reads no `.env`, and its warning does not name one. ACP: the session's decision is taken before its LLM settings are resolved, and the project `.env` is a layer of `resolve_session_llm_config` only when it trusts the project, read at the project root, never into `os.environ`; the home directory's `.env` is the user's, the root compared as a directory (`trust.is_user_home`), never by the file. `GATED` lists `.env` (not in the home directory, where it is `~/.env`): a `.env`-only project asks; the prompt's details list variable names, never values; `/trust`, `/context` and the session switch treat it as loaded at start, like MCP servers and plugins (`trust_ui.py::start_kinds`). `agentao run` names a withheld `.env` when construction fails; `agentao init` says its `.env` loads once the directory is trusted |
| T4b | **Implemented** (`tests/test_project_trust_t4b.py`). Every project setting moved to the user's side (§5.3, §6.2, §6.6): `project_settings.py` keeps them in `~/.agentao/project_settings.json`, one entry per working directory keyed by `project_key` (`{"path", "settings"}`), read leniently (an unusable file is warned about and read as no settings) and written like the trust record (a `filelock`, a re-read, only this entry changed, a `0600` temp file swapped in with `os.replace`, never an in-place write; an unusable file is never overwritten). Readers: the CLI's mode, `/goal` defaults and `background_agents.auto_wake`, the factory's `agents.enable_builtin` and `replay` (so `agentao run`, ACP and SDK hosts too); writers: `/mode` and `/replay on|off` (`save_replay_enabled`). No field of the project's `.agentao/settings.json` is read, trusted or not, and there is no allowlist of project fields. Migration (`migrate_legacy_settings`, interactive CLI only, once per directory, marked by the entry's `"migrated": true`, not by the entry existing, since a host may create the entry first through `save_replay_enabled()`; only a valid saved mode of the entry's own wins over a kept `read-only`; a `null`, `"plan"` or unknown one does not): a project `"mode": "read-only"` is copied; `full-access` and every other field are not, and the start names each with the command or file that saves it on the user's side (field names `json.dumps`-escaped, at most ten listed; never values, and an invalid `mode` only as invalid). The notes describe the final result: the mode that was saved, or kept for the session only. The project file is left as it is. When the user file cannot be read or written, a migrated `read-only` applies for the session (`AgentaoCLI._unsaved_settings`) until a save succeeds, and `/permission` names it as the source. `agentao doctor` reports the user file and names an ignored project file with its field names. `skills_config.json` is not part of T4b: it stays with the project skills, gated by T2 (§6.7) |
| T5 | P2: the remaining instructions class (§6.4) |

**T2 and T3 share one branch and merge together** (§6.11). **Nothing is released until T2 to T4
cover every entry point** (§2.8). Every stage updates
`docs/reference/configuration.md` and the developer guide (en + zh) and adds a CHANGELOG entry.

**T2 wiring rules, from the T1 review:**

- One project-root resolution, shared by the decision and every loader (today plugins walk up to
  the nearest `.agentao` while MCP uses the working directory).
- MCP: filter the raw project servers before the merge and before `$VAR` expansion.
- Plugins and skills: filter before name collisions, precedence and fallback are resolved.
- ACP: decide again on every reload of `acp.json`.
- `.env`: no implicit upward search (`find_dotenv`); load only the project root's `.env`, of a trusted project, and the user's `~/.env` (§6.13).
- User-scope configuration is unaffected by the project's state.
- One decision per session, handed to every loader; a reload asks again.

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

## 9. Comparison with Pi Project Trust

Pi (`../pi-mono`, `267cac78c`) gates a project as a whole: `packages/coding-agent/src/core/
project-trust.ts` decides, `trust-manager.ts` keeps `~/.pi/agent/trust.json`, and
`docs/security.md` documents it. The full comparison is in `workspace/docs/pi-mono-project-trust-
2026-12-15.md` (local, not in the repository). What it changed here, and what it did not:

| Pi | Here | Why |
|---|---|---|
| Project skills (`.pi/skills`, `.agents/skills`) are gated | **Adopted** (§6.7) | A skill can tell the model to run programs; our root `skills/` even outranks user skills |
| Project settings are not read while untrusted | **Adopted, stricter**: not read even when trusted (§6.6) | Settings change cost, autonomy and what is recorded; they are the user's |
| "Trust for this session only" | **Adopted** (§5.1) | |
| Trust decisions cached per working directory | **Not for now**: one decision per session is enough; a session-only grant is never shared | |
| A banner while untrusted; a change applies at the next start | **Adopted** (§5.1, §4) | |
| Documents what is read before the decision (`sessionDir`) | **Adopted** (§1.2) | |
| Trust per project directory | **Adopted in revision 5** (§4, §6.12) | Per-entry fingerprints (revisions 3–4) caught a `git pull` that adds a command, at a cost out of proportion to the problem: starting a repository's programs without the user's decision. The trusted project's later updates now load without a new question |
| Trust inherited from parent directories ("trust parent folder") | **Not adopted** | One grant would cover every repository under a folder |
| The SDK trusts the project by default (`SettingsManager` defaults `projectTrusted` to `true`) | **Not adopted** (§5.5) | A bare `Agentao(...)` is an entry point like the CLI |
| A trusted project's MCP entry replaces a user entry of the same name | **Not adopted** | Project scope stays add-only, so a repository cannot redirect a known server name |
| Global `defaultProjectTrust: "always"` | **Not adopted** | It turns the gate off; `--trust-project` and `agentao trust allow` cover automation |
| User extensions answer a `project_trust` event | **Not adopted** | The decision would depend on plugin code |
