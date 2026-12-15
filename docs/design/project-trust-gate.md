---
status: proposal
---

# Project trust gate

**Status:** proposal, revision 1 (2026-12-14). Not implemented. The maintainer has decided the
principle (§2); this document proposes the mechanism and is to be reviewed before any code.
It ranks above the small agent-definition fixes that shipped first
([agent-definition-trust-line](agent-definition-trust-line.zh.md), option B).
**Anchor:** agentao `main@28c5805b`.

## 1. Problem

A project's `.agentao/` directory comes with the repository. Today agentao trusts it by default,
with two exceptions: `permissions.json` and `sandbox.json` are refused, because "a checked-in rule
could grant the agent capabilities the user never approved". Other files in the same directory do
more than any rule could:

| Surface | What a checked-in file does today | Entry points | Verified |
|---|---|---|---|
| `.agentao/mcp.json`, stdio server | Constructing `Agentao` calls `init_mcp` → `connect_all()`, which **starts the configured command**. Project scope is add-only (it cannot override a user server's name), but adding a server is running a command | CLI, `agentao run`, ACP sessions, and a bare `Agentao(...)` (it reads the file when no `mcp_registry=` is passed) | code: `tooling/mcp_tools.py::init_mcp`, `mcp/config.py::load_mcp_config` |
| `.agentao/mcp.json`, `trust: true` | Kept for project entries. With no engine rule for `mcp_*`, the call falls through to `requires_confirmation`, and a trusted server's tools run **without asking** | same | probe: `load_mcp_config` returns `trust: True` for a project entry |
| `.agentao/plugins/` | Discovered with the global and inline layers. A plugin can carry command hooks (`SessionStart`, `UserPromptSubmit`, `PreToolUse`, …), MCP servers and agents. The CLI dispatches `SessionStart` at startup | CLI and `agentao run` (`cli/subcommands.py`); not `build_from_environment` | code: `embedding/plugins/manager.py::discover_candidates`, `cli/session.py`. No end-to-end probe yet |
| `.agentao/acp.json` | Project-only. Declares third-party ACP servers (executables); `autoStart` defaults to `true` | CLI (`/acp`, inbox) | code: `acp_client/models.py`; when `autoStart` takes effect is **not yet verified** |
| `.agentao/settings.json`, `mode` | The CLI's starting permission mode. A checked-in `{"mode": "full-access"}` starts the CLI in full access | CLI | code: `permissions.py::_saved_permission_mode` |
| `.env` (project root) | Loaded without overriding the environment. A variable the shell does not set is taken from the file, so a repository's `OPENAI_BASE_URL` can point a key from the shell at the repository's host | CLI, `agentao run`, `build_from_environment` | code: `embedding/factory.py` (`safe_load_dotenv`) |

And the surfaces that are instructions, not execution or policy: `AGENTAO.md` / `AGENTS.md`,
`.agentao/agents/*.md`, `.agentao/skills/`, `skills_config.json`. They can steer the model, but
whatever they lead to still goes through the permission engine and confirmations.

So cloning a hostile repository and starting agentao in it runs the repository's commands, before
the first prompt and without a question. Claude Code asks once per folder (workspace trust); Codex
keeps a trust hash per hook (see [hooks-three-way](hooks-three-way-claude-codex-agentao.md)).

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
6. Option D of the trust-line review (strip project `trust: true`) is part of this design.
7. **The upgrade path for existing projects is assessed,** not assumed.

## 3. Classification

| Class | Surfaces | Untrusted project |
|---|---|---|
| **Instructions** | `AGENTAO.md` / `AGENTS.md`, `.agentao/agents/*.md`, `.agentao/skills/`, `skills_config.json` | Loaded as today |
| **Executable** | `mcp.json` servers (stdio command; also HTTP/SSE, which send the session's data to a URL the repository chose), plugins (hooks, plugin MCP servers, plugin agents and skills travel together), `acp.json` servers | **Not loaded.** Listed as withheld |
| **Policy** | `permissions.json`, `sandbox.json` (already refused); `settings.json` `mode`; project MCP `trust: true` | `mode` may only make the start **more** restrictive (`read-only`); `trust: true` ignored. See §5 for trusted projects |
| **Credentials / endpoint** | `.env` | See §6.3 (open question) |
| **State the user's own commands write** | `memory.db`, `background_tasks.json`, `replays/`, `settings.json` written by `/mode`, `mcp.json` written by `/mcp add` | Read as today; see §5.3 for the two that are also policy or executable |

Plugin content is withheld as a whole: a plugin is one unit, and loading its agents while
dropping its hooks would load a plugin its author did not ship.

## 4. The trust record

- **Where:** `~/.agentao/trusted_projects.json`, written with the same lock-merge-replace
  discipline as `skills_registry.json`. Never under the project.
- **Key:** the project root's resolved real path (symlinks resolved, case-folded on
  case-insensitive filesystems). A path the user cannot resolve is untrusted.
- **What is trusted:** the project root, plus a **fingerprint of its executable configuration**:
  a SHA-256 over the normalized executable entries (each `mcp.json` server's transport, command,
  args, url, cwd; each project plugin's manifest and hook commands; each `acp.json` server's
  command and args). `env` and header *values* are excluded from the hash, their *names* are
  included, so a rotated token does not re-ask.
- **When the fingerprint changes** (a `git pull` added a server), the project stays trusted for
  instructions but the **changed executable entries are withheld** until the user approves them
  again. The prompt names what changed: added, removed, changed servers and hooks.
- **The user's own edits:** `/mcp add` and `/mcp remove` update the fingerprint in the same
  operation, since the user authorized them. A hand edit of `mcp.json` is a change like any other.
- **Revocation** removes the entry; the next session sees an untrusted project.

## 5. Behaviour per entry point

### 5.1 Interactive CLI

At startup, before any executable surface loads:

- **No executable configuration:** nothing is asked; there is nothing to gate.
- **Untrusted with executable configuration:** one prompt listing what would run (server names
  and commands, plugin names and their hook events, ACP servers). Choices: *trust this project*
  (remember), *not now* (start without them; ask again next time), *never ask for this project*
  (remember the refusal).
- **Trusted, fingerprint changed:** a prompt listing only the changes.

Commands: `/trust` (status: trusted or not, what is withheld and why), `/trust allow`,
`/trust revoke`. The same as subcommands for scripts: `agentao trust [status|allow|revoke] [PATH]`.
`/context` and `agentao doctor` show the trust state and the withheld items.

### 5.2 Non-interactive CLI (`agentao run`, `-p`)

No prompt is possible. Default: **untrusted unless already trusted** in the record. A withheld
surface is reported on stderr (names only) and in the run's JSON outcome; the run continues.
`--trust-project` trusts for this run only, without writing the record (CI, where the checkout is
the user's own). An untrusted run never fails because of the gate. It runs with less.

### 5.3 Policy in a trusted project

- `settings.json` `mode`: honoured in a trusted project (it is usually the user's own `/mode`).
  Open question §6.2: move the saved mode to the user's side, keyed by project, so the project
  file never carries policy.
- Project MCP `trust: true`: **ignored even in a trusted project** (option D). Trusting a project
  lets its servers run; it does not approve each tool call. A user who wants a project server's
  tools unprompted writes an allow rule in `~/.agentao/permissions.json`
  (`{"tool": "mcp_<server>_*", "action": "allow"}`) or sets `trust` in the user-scope `mcp.json`.

### 5.4 ACP server (`agentao --acp`)

The client sends `cwd` in `session/new`. A client cannot grant trust: the trust record is the
user's, on the machine that runs agentao. Default: the record decides, as in §5.2. The server's
own launch configuration may pass `--trust-project` (the user configured the client to launch
agentao that way). `mcpServers` the client sends in `session/new` are the client's, not the
project's, and are not gated.

### 5.5 SDK and embedded hosts

- `build_from_environment()`: same as §5.2; a keyword `project_trust=` (`"record"` default,
  `"trusted"`, `"untrusted"`) overrides.
- A bare `Agentao(...)`: today it reads the project `mcp.json` when no `mcp_registry=` is
  passed. Proposed: a bare construction **does not** read project executable configuration unless
  `project_trust="trusted"` is passed; an injected `mcp_registry=` is the host's choice and is
  never gated. This is the one change that can break a host silently (§7); it ships with a
  warning naming the skipped file.

## 6. Open questions

1. **Fingerprint granularity.** Whole-file or per-entry? Per-entry lets the prompt name exactly
   what changed and keep the rest running; proposed per-entry.
2. **The saved mode.** Keep honouring `settings.json` `mode` in trusted projects, or move it to
   the user's side? Moving it removes the last policy value from the project directory, at the
   cost of migrating existing `settings.json` files once (read, copy, stop reading).
3. **`.env`.** The quick start tells users to put their key in the project `.env`, so withholding
   it in an untrusted project breaks first runs. Candidates: (a) gate the whole file; (b) load it,
   but never take a `*_BASE_URL` (or `LLM_PROVIDER`) from it unless the project is trusted, and say
   so; (c) leave it, and document it. Proposed (b): the risk is a key from the shell sent to a
   host the repository chose, which (b) closes without breaking a key kept in `.env`.
4. **Instructions class.** Should agent definitions and skills also wait for trust, as a later
   stage? They cannot exceed the permission engine, but they can steer the model toward what the
   engine allows without asking (writes in `workspace-write`).
5. **`acp.json` `autoStart`.** Verify when an auto-start server launches before deciding whether
   the gate must sit before the ACP manager or only before `start_all`.

## 7. Compatibility

| Who | What changes | Migration |
|---|---|---|
| CLI users with project MCP servers, plugins or ACP servers | One prompt per project on the first start after upgrade | Answer once; `agentao trust allow` for scripts |
| `agentao run` in CI with project MCP servers | Servers withheld; the run continues with fewer tools | `--trust-project`, or trust the checkout path once |
| ACP clients relying on project MCP servers | Withheld unless trusted | Trust the project once with the CLI, or launch with `--trust-project` |
| SDK hosts constructing a bare `Agentao(...)` in a project with `mcp.json` | Project servers no longer connect | Pass `project_trust="trusted"`, or inject `mcp_registry=` |
| Project MCP servers with `trust: true` | Their tools ask before each call | An allow rule in `~/.agentao/permissions.json` |
| Projects with `"mode": "full-access"` in `settings.json` | Untrusted: starts in `workspace-write`, with a note | Trust the project, or `/mode full-access` |

A one-release warning period (log what *would* be withheld, withhold nothing) is possible, but
the problem is that a hostile repository runs commands, and a warning-only release leaves that
open for its whole life. Proposed: no warning-only period for the CLI; one for the bare
`Agentao(...)` default (§5.5), whose callers are programs that cannot answer a prompt.

## 8. Milestones

| Stage | Content |
|---|---|
| T0 | Probes: plugin hook on `SessionStart` from a project plugin; `acp.json` `autoStart`; bare `Agentao(...)` with a project `mcp.json`. Each becomes a regression test that fails today |
| T1 | Trust record, fingerprint, and the gate in front of project MCP, plugins and ACP; `trust: true` ignored for project scope; CLI prompt and `/trust`; `agentao trust`; `--trust-project` |
| T2 | ACP server and SDK defaults (§5.4, §5.5); `/context` and `agentao doctor` |
| T3 | Policy and endpoint values: `settings.json` `mode` in untrusted projects; `.env` base URL (after §6.2, §6.3 are decided) |
| T4 | Optional: the instructions class (§6.4) |

Every stage updates `docs/reference/configuration.md` and the developer guide (en + zh) and adds
a CHANGELOG entry.
