---
status: proposal
---

# Plugins in ACP sessions

**Status:** Proposal. Written 2026-12-19.
**Audience:** agentao maintainers; ACP client authors; plugin authors whose users run agentao from an editor.
**Origin:** #748, found while designing #737's Stop-hook check (`stop-hook-turn-tool-calls.md` §2, facts 3–4).
**Companion:** `acp-plugins.zh.md`.

## 1. Problem

Plugins do nothing in an `agentao --acp` session. The #737 reporter ran under ACP, so the claim-check example plugin (#749) cannot help them there.

Two causes, both checked in the source:

1. **The ACP default factory loads no plugins.** It is `acp/session_new.py::default_agent_factory`, which calls `embedding.build_from_environment()`. Only the interactive CLI (`cli/app.py`) and `agentao run` (`cli/run.py`) call `cli/subcommands.py::_load_and_register_plugins`. A run with a real Stop plugin in a trusted temporary project confirmed it: 0 hook rules on `session/new` and on `session/load`. `acp/_lifecycle.py` fires `SessionStart` / `SessionEnd`, but both return early with no rules.
2. **Tool hooks under ACP get no session id.** `session_new.py` and `session_load.py` set `agent._session_id` directly. They skip `agent.tool_runner._session_id`, the copy that `PreToolUse` / `PostToolUse` payloads read. `Agentao._adopt_session_id` sets both, but ACP does not call it. So the Stop hook would carry the ACP session id and the tool hooks `None`.

The issue title says "hooks", but cause 1 is wider. `_load_and_register_plugins` loads the **whole** plugin: skills, agents, MCP servers and hook rules. Under ACP none of them load today.

## 2. Constraints

- **A plugin loads whole or not at all.** The project-trust design treats a plugin as one unit: "loading part of it would load a plugin its author did not ship" (`project-trust-gate.md` §4). So ACP loads whole plugins, not hook rules alone.
- **Project trust decides project plugins.** Each ACP session already has a decision: `session_new.py::session_project_trust`, from the session `cwd`, `--trust-project PATH` and the user's record. It is on `agent.project_trust`. `PluginManager` withholds `.agentao/plugins/` for an untrusted project and still loads user-level plugins (`embedding/plugins/manager.py`).
- **ACP may not import the CLI** (`tests/test_import_layering.py`, rule 1). Core may not import the CLI either (rule 1). The loader must move out of `cli/`.
- **A host-injected `agent_factory` decides for itself.** The ACP server does not resolve its LLM settings or its trust (`session_project_trust` returns `None` for it). Plugins follow the same rule.
- **ACP client MCP servers are session-scoped and win.** They arrive as `extra_mcp_servers` and override file servers of the same name (`session_new.py`).

## 3. Design

### 3.1 Move the loader into `embedding/`

Add `agentao/embedding/plugins/register.py::register_plugins(agent, *, inline_dirs=()) -> PluginLoadReport`. It holds the body of today's `_load_and_register_plugins`, unchanged except for the MCP rule in §3.4.

- Move `PluginLoadReport` from `cli/session_diagnostics.py` to `embedding/plugins/`. Keep the old name importable from `cli/session_diagnostics.py`.
- `cli/subcommands.py::_load_and_register_plugins(agent)` stays, as a one-line wrapper that passes `_plugin_inline_dirs`. The CLI's behaviour does not change.
- `register_plugins` is public, so hosts can call it (§3.5). That needs a `CHANGELOG.md` entry and a host-API doc in both languages.

### 3.2 Load plugins in the ACP default factory

In both `session/new` and `session/load`, when the default factory built the agent:

1. Build the agent (as today).
2. Bind the session id (§3.3).
3. `register_plugins(agent)`. It uses `agent.project_trust`, the session's own decision.
4. `session/load` only: restore history (as today).
5. `SessionStart` through `session_start_publisher` (as today). It now finds the rules.

The order matters: `SessionStart` must see the rules, so loading comes before step 5, and plugin skills and agents must be registered before the first turn. Whether loading must also come before the history restore in step 4 (a restored history can name a plugin skill) is checked in the implementation, against the CLI's order in `cli/app.py`.

A loading failure is logged and does not fail the session, as in the CLI. The `PluginLoadReport` goes on `AcpSessionState` for diagnosis.

### 3.3 One session id for every hook

Replace both direct `agent._session_id = session_id` assignments with `agent._adopt_session_id(session_id)`. It sets `_session_id` and `tool_runner._session_id` together. It raises on a second call or after a turn has started. Neither can happen at this point, so a raise is a real bug and should fail loudly.

This fix stands alone. It also fixes the tool hooks of a host-injected factory whose host loads plugins itself.

### 3.4 MCP precedence

`register_plugins` adds a plugin's MCP server only when its name is not already taken: not by a file-configured server (today's rule), and now also not by a server already in `agent._extra_mcp_servers`. Under ACP that means the client's session servers win over a plugin server of the same name, matching their precedence over files. In the CLI, `_extra_mcp_servers` is empty at that point, so nothing changes. The skipped name goes in the report as a warning.

### 3.5 Hosts with their own factory

A host-injected `agent_factory` keeps today's behaviour: no plugins. A host that wants them calls `register_plugins(agent)` in its factory, after it decides trust. The developer guide's ACP and plugin pages show this.

### 3.6 Opting out

Today a user-level plugin (`~/.agentao/plugins/`) runs in the CLI and in `agentao run`, but not under ACP. After this change it runs in editor sessions too. That is the point, but it is a behaviour change: a plugin installed for the terminal now runs commands in IDE sessions.

- Add `agentao --acp --no-plugins`. The default factory then skips §3.2 step 3.
- `CHANGELOG.md` `[Unreleased]` says that ACP sessions now load plugins and names the flag.

## 4. What does not change

- `agentao-v1` and `claude-code@profile-1`: no payload change. ACP payloads gain a real `session_id` on tool events, which both contracts already define.
- The CLI and `agentao run`: same loader, same order, same output.
- ACP client MCP servers stay untrusted (`mcp_translate.py`, `trust: False`).
- Sub-agents still get no hook rules (`stop-hook-turn-tool-calls.md`, known limits).

## 5. Things to know

- **Cost per session.** Each `session/new` and `session/load` runs plugin discovery, and starts each plugin MCP server again. An editor that opens many sessions pays it each time. This is the same per-session model as file MCP servers today.
- **Shared plugin data.** `${CLAUDE_PLUGIN_DATA}` is per plugin, not per session (`plugins/hooks/_paths.py`). Concurrent ACP sessions share it, so a hook that keeps state must key it by `session_id`, as the #749 example does. The plugin guide must say so.
- **Withheld project plugins are only logged.** ACP has no banner like the CLI's. Whether to send a `session/update` notice is open (§7).

## 6. Tests

| # | Test |
|---|---|
| 1 | `session/new` and `session/load` with a trusted project: user and project plugins load, and `SessionStart` runs the plugin's command. |
| 2 | Untrusted project: project plugins are withheld and user-level plugins load. |
| 3 | `--trust-project PATH` trusts that root's project plugins for this process only. |
| 4 | One turn with a tool call: `PreToolUse`, `PostToolUse` and `Stop` carry the same `session_id`, equal to the ACP session id. |
| 5 | Two concurrent sessions in different projects: each sees only its own project plugins and its own session id. |
| 6 | Host-injected factory: no plugins, unless it calls `register_plugins`. |
| 7 | `--no-plugins`: no plugins and no hook rules. |
| 8 | A plugin MCP server named like an ACP client server: the client's server stays, and the report holds a warning. |
| 9 | A failing plugin: the session still starts, and the failure is in the report. |
| 10 | CLI and `agentao run`: existing plugin tests pass unchanged. Layering rule 1 still passes. |
| 11 | End to end: the #749 example plugin under ACP asks once for a correction of an unsupported "all tests passed". |

## 7. Open questions

- **Notice for withheld project plugins.** Send one `session/update` notice per session that names them, or only log? A notice helps users of an untrusted project, but clients render notices differently.
- **`--plugin-dir` for ACP.** The CLI's inline plugin directories are not offered under `--acp`. Add the flag now, or wait for a request?
