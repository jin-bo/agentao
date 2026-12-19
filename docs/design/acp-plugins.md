---
status: proposal
---

# Plugins in ACP sessions

**Status:** Proposal. Written 2026-12-19, revised the same day after review of #755. Implemented for #748 on `feat/748-acp-plugins`, unreleased; the status moves to `shipped` with the release. The MCP double start (§5) stays open.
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

- **A plugin loads whole or not at all.** The project-trust design treats a plugin as one unit: "loading part of it would load a plugin its author did not ship" (`project-trust-gate.md` §3). So ACP loads whole plugins, not hook rules alone.
- **Project trust decides project plugins.** Each ACP session already has a decision: `session_new.py::session_project_trust`, from the session `cwd`, `--trust-project PATH` and the user's record. It is on `agent.project_trust`. `PluginManager` withholds `.agentao/plugins/` for an untrusted project and still loads user-level plugins (`embedding/plugins/manager.py`).
- **ACP may not import the CLI** (`tests/test_import_layering.py`, rule 1). Core may not import the CLI either (rule 1). The loader must move out of `cli/`.
- **A host-injected `agent_factory` decides for itself.** The ACP server does not resolve its LLM settings or its trust (`session_project_trust` returns `None` for it). Plugins follow the same rule.
- **ACP client MCP servers are session-scoped and win.** They arrive as `extra_mcp_servers` and override file servers of the same name (`session_new.py`).
- **A host-built MCP source is the host's.** `Agentao(mcp_registry=)` replaces the file read, and `Agentao(mcp_manager=)` replaces the whole manager (`tooling/mcp_tools.py::init_mcp`, `agent.py::_reinit_mcp`). Today's loader ignores both: it reads `load_mcp_config` for its collision base. That is harmless in the CLI, which injects neither, but not for a public helper.

## 3. Design

### 3.1 Move the loader into `embedding/`

Add `agentao/embedding/plugins/register.py::register_plugins(agent, *, inline_dirs=()) -> PluginLoadReport`. It holds the body of today's `_load_and_register_plugins`, unchanged except for the MCP rules in §3.4.

- Move `PluginLoadReport` from `cli/session_diagnostics.py` to `embedding/plugins/`. Keep the old name importable from `cli/session_diagnostics.py`. Add one field, `mcp_errors: list[PluginLoadError]`, for the MCP merge errors that today's loader only logs (§3.4).
- `cli/subcommands.py::_load_and_register_plugins(agent)` stays, as a one-line wrapper that passes `_plugin_inline_dirs`. The CLI's behaviour does not change.
- `register_plugins` is public, so hosts can call it (§3.5). That needs a `CHANGELOG.md` entry and a host-API doc in both languages.

### 3.2 Load plugins in the ACP default factory

In both `session/new` and `session/load`, when the default factory built the agent:

1. Build the agent (as today).
2. Bind the session id (§3.3).
3. `register_plugins(agent, inline_dirs=...)` (§3.6). It uses `agent.project_trust`, the session's own decision.
4. `session/load` only: hydrate history, then `restore_agent_skills` (as today).
5. `SessionStart` through `session_start_publisher` (as today). It now finds the rules.

**Step 3 comes before step 4.** `session_load.py::_instantiate_loaded_session` calls `restore_agent_skills` right after it hydrates history. A saved session can hold an active plugin skill, and that skill is not found unless its plugin is registered. The CLI has the same order: `cli/app.py` loads plugins at startup, before any `/sessions resume`. The load goes inside `_instantiate_loaded_session`, after the session id is bound, so `session/load` and the startup resume (`session/new` → `resume_session_on_new`) share it. Step 3 also comes before step 5, so `SessionStart` sees the rules, and plugin skills and agents are registered before the first turn.

A failure of one plugin that cannot cost a hook does not fail the session. Discovery errors, an MCP name clash, and a skill or agent that does not resolve or register in a plugin without hooks are caught inside `register_plugins` and recorded in the report. Two plugin failures raise `PluginFailClosedError` instead, before anything is registered: a hooks file that fails as a whole (#760), and a skill or agent that does not load in a plugin with hooks (#761). Going on would run the plugin without its hooks, a guard among them. That error, like any exception that escapes the loader, **fails the session** (fail closed). The handler closes the agent and does not register the session, as the interactive CLI fails to start (`cli/app.py`) and `agentao run` exits `1` (#757). The `PluginLoadReport` goes on `AcpSessionState` for diagnosis.

### 3.3 One session id for every hook

Replace both direct `agent._session_id = session_id` assignments with one helper in `acp/`:

- If `callable(getattr(agent, "_adopt_session_id", None))`, call it. It sets `_session_id` and `tool_runner._session_id` together. It raises `RuntimeError` on a second call or after a turn has started. Neither can happen at this point for an agent the factory just returned, so that `RuntimeError` propagates and fails the session.
- Otherwise the agent is duck-typed (a host's own class, or a test double such as `tests/support/acp_agents.py::FakeAgent`). Keep today's best effort: set `_session_id`, and `tool_runner._session_id` when `tool_runner` exists. Log a failure and go on.

A host factory must not call `_adopt_session_id` itself. The ACP server binds the id after the factory returns, and a second call raises.

This fix stands alone. It also fixes the tool hooks of a host-injected factory whose host loads plugins itself.

### 3.4 MCP precedence

Today a plugin MCP server whose name is taken by a file server is an error for that plugin: `embedding/plugins/mcp.py::merge_plugin_mcp_servers` drops **all** of that plugin's servers (an atomic reject per plugin) and returns a `PluginLoadError`. The loader logs it, and the plugin's skills, agents and hooks still load. This design keeps that rule and changes two inputs:

- **The collision base is what the agent connects to.** It is `agent._mcp_registry.list_servers()` when a registry is set (the ACP default factory always sets a `FileBackedMCPRegistry`), else `load_mcp_config`, as `init_mcp` does. Then it adds the names in `agent._extra_mcp_servers`. So a plugin server named like an ACP client server is the same error as one named like a file server. The client's server stays. The CLI's `_extra_mcp_servers` is empty at that point, so the CLI does not change.
- **An injected `mcp_manager=` takes no plugin servers.** `_reinit_mcp` would replace the host's manager with one it built, so `register_plugins` skips the MCP step and records one error per plugin that brought servers.

Each error goes in `PluginLoadReport.mcp_errors`, as well as in the log.

### 3.5 Hosts with their own factory

A host-injected `agent_factory` keeps today's behaviour: no plugins. A host that wants them calls `register_plugins(agent)` in its factory, after it decides trust. It must not call `_adopt_session_id` there (§3.3). The developer guide's ACP and plugin pages show this.

### 3.6 CLI flags: opting out and inline plugins

Today a user-level plugin (`~/.agentao/plugins/`) runs in the CLI and in `agentao run`, but not under ACP. After this change it runs in editor sessions too. That is the point, but it is a behaviour change: a plugin installed for the terminal now runs commands in IDE sessions.

- Add `agentao --acp --no-plugins`. The default factory then skips §3.2 step 3. Without `--acp`, the flag is refused with exit 2, as `--stdio` and `--trust-project PATH` are (`cli/entrypoints.py`). The flag is defined in `cli/_light.py`, which ACP uses without the `[cli]` extra.
- **Support `agentao --acp --plugin-dir DIR`.** The top-level parser already accepts `--plugin-dir`, and `cli/_light.py::dispatch_acp_or_login` drops it without a word, so today a user can believe it took effect. `register_plugins` already takes `inline_dirs`, so passing them through costs little. They apply to every session of the process and keep the CLI's rule: an inline plugin is the user's own choice, so project trust does not gate it. `--no-plugins` with `--plugin-dir` is a usage error.
- `CHANGELOG.md` `[Unreleased]` says that ACP sessions now load plugins and names both flags.

## 4. What does not change

- `agentao-v1` and `claude-code@profile-1`: no payload change. ACP payloads gain a real `session_id` on tool events, which both contracts already define.
- The CLI and `agentao run`: same loader, same order, same output.
- ACP client MCP servers stay untrusted (`mcp_translate.py`, `trust: False`).
- Sub-agents still get no hook rules (`stop-hook-turn-tool-calls.md`, known limits).

## 5. Things to know

- **Cost per session.** Each `session/new` and `session/load` runs plugin discovery. When any loaded plugin brings an MCP server, the cost is larger than the plugin's own servers. `build_from_environment` already connected the file and ACP client servers, and `_reinit_mcp` disconnects them all and starts the merged set again. So a session pays two cold starts of each such server: two `npx` or `uvx` launches, and two connections to each HTTP server. A non-idempotent server sees two connects. The CLI has the same double start today. A session whose plugins bring no MCP server pays only discovery.
  A later change can remove the double start: resolve plugin MCP servers before the build, and pass them in with the client's servers. That splits the loader in two, so it is not part of this change.
- **Shared plugin data.** `${CLAUDE_PLUGIN_DATA}` is per plugin, not per session (`plugins/hooks/_paths.py`). Concurrent ACP sessions share it, so a hook that keeps state must key it by `session_id`, as the #749 example does. The plugin guide must say so.
- **Withheld project plugins are only logged.** ACP has no banner like the CLI's. No `session/update` notice is sent (§7).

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
| 8 | A plugin MCP server named like an ACP client server: the client's server stays, none of that plugin's servers load, and `report.mcp_errors` holds the collision. |
| 9 | A plugin without hooks whose skill fails to register: the session still starts, the failure is in the report, and no part of that plugin loads. The same failure in a plugin with hooks (#761), or an exception that escapes the loader: the session fails, its agent is closed, and no session is registered. |
| 10 | CLI and `agentao run`: existing plugin tests pass unchanged. Layering rule 1 still passes, and so do `tests/test_cli_bare_install.py` and `tests/test_plugin_boundary_contract.py`. |
| 11 | End to end: the #749 example plugin under ACP asks once for a correction of an unsupported "all tests passed". |
| 12 | `session/load`, and a startup resume, of a session saved with an active plugin skill: the skill is active again. |
| 13 | A duck-typed agent without `_adopt_session_id`: the session starts and `_session_id` is set. An agent whose id is already adopted: the session fails. |
| 14 | `--acp --plugin-dir DIR` loads that plugin in every session. `--no-plugins` without `--acp`, and with `--plugin-dir`, exits 2. |
| 15 | `register_plugins` on an agent with an injected `mcp_manager=`: the host's manager stays, and each plugin that brought servers has an entry in `report.mcp_errors`. A registry-backed agent: the collision base is the registry's servers. |

## 7. Decided after review

- **Notice for withheld project plugins: log only.** `acp/_lifecycle.py` already records that a `session/update` sent before the `session/new` response can be dropped by a strict client, and clients render notices differently. Revisit if a client asks for it, or if ACP gains a place for it.
- **`--plugin-dir` for ACP: supported** (§3.6). The flag already parses, so refusing it and supporting it cost about the same, and support helps plugin authors who test in an editor.
