# Agentao Documentation

This directory is the documentation hub for Agentao, a governed agent runtime for local-first, private-first, embeddable AI agents.

Use the root [README.md](../README.md) for the product overview and first-run path. Use this page when you already know you want a document inside `docs/` and need the fastest route through runtime capabilities such as ACP, SDK embedding, governance, memory, and extensibility.

## Layout

```
docs/
  start/        First-run setup, command cheat sheet, demo walkthrough
  guides/       Task-oriented how-to guides + per-feature docs
  reference/    Canonical reference: configuration, host API, replay policy
  design/       Architecture decisions, host-contract records, cross-repo reviews
  schema/       Checked-in JSON Schema snapshots (code-coupled; tests assert equality)
  releases/     Versioned release notes
  migration/    Version-to-version upgrade guides
  history/      Superseded plans, dev-notes, and old change logs (archaeology only)
```

## Start Here

> **Not sure which surface to use?** Read [design/embedding-vs-acp.md](design/embedding-vs-acp.md) first — it disambiguates in-process embedding, ACP server, ACP client, and the ACP schema surface (all of which can combine).

> **Are you a coding agent** (Claude Code, Codex, …) tasked with embedding Agentao into another project? Start with the distilled playbook [guides/embed-for-agents.md](guides/embed-for-agents.md), then follow its links into [developer guide Part 2](../developer-guide/en/part-2/2-constructor-reference.md) and [reference/host-api.md](reference/host-api.md).

Pick the path that matches your goal:

- **Coding agent embedding Agentao into another project:** [guides/embed-for-agents.md](guides/embed-for-agents.md) (distilled, copy-paste playbook)
- Embed in your Python project (primary use case): [developer guide 2.2 · Constructor Reference](../developer-guide/en/part-2/2-constructor-reference.md) → [reference/host-api.md](reference/host-api.md)
- First-time CLI setup: [start/quickstart.md](start/quickstart.md)
- Daily command lookup: [start/quick-reference.md](start/quick-reference.md)
- Cross-language protocol entrypoints: [developer guide 3.2 · Agentao as an ACP server](../developer-guide/en/part-3/2-agentao-as-server.md)
- Configuration reference (every file, env var, public API): [reference/configuration.md](reference/configuration.md)
- Logging and debugging: [developer guide 6.6 · Observability](../developer-guide/en/part-6/6-observability.md)
- Model and provider switching: [developer guide CLI 2](../developer-guide/en/cli/2-models-providers.md) · [2.5](../developer-guide/en/part-2/5-runtime-llm-switch.md)
- Skills and runtime extension: [developer guide 5.2](../developer-guide/en/part-5/2-skills.md) · [CLI 5](../developer-guide/en/cli/5-skills-crystallize.md)
- Adding a built-in tool or skill to this repo: [guides/adding-components.md](guides/adding-components.md)

## Start

| Document | When to use it |
|----------|----------------|
| [start/quickstart.md](start/quickstart.md) | You want the fastest setup path |
| [start/quick-reference.md](start/quick-reference.md) | You need a compact operator cheat sheet |
| [start/demo.md](start/demo.md) | You want a guided walkthrough or demo script |

## Guides

Task-oriented how-to guides and per-feature documentation.

| Document | When to use it |
|----------|----------------|
| [guides/embed-for-agents.md](guides/embed-for-agents.md) | You are a coding agent embedding Agentao into another project — distilled, copy-paste playbook |
| [developer guide Part 2](../developer-guide/en/part-2/2-constructor-reference.md) | You are a developer embedding Agentao in a Python host — full reference |
| [developer guide 3.2](../developer-guide/en/part-3/2-agentao-as-server.md) | You are running Agentao as an ACP server |
| [developer guide CLI 8 · `/acp`](../developer-guide/en/cli/8-mcp-acp-plugins.md) | You manage project-local ACP client/servers |
| [developer guide 3.4](../developer-guide/en/part-3/4-reverse-acp-call.md) | You embed the ACP surface specifically |
| [developer guide 6.6](../developer-guide/en/part-6/6-observability.md) | You are debugging sessions, tool calls, or model behavior |
| [developer guide CLI 2](../developer-guide/en/cli/2-models-providers.md) · [2.5](../developer-guide/en/part-2/5-runtime-llm-switch.md) | You want to switch providers or models cleanly |
| [developer guide 5.2](../developer-guide/en/part-5/2-skills.md) · [CLI 5](../developer-guide/en/cli/5-skills-crystallize.md) | You are creating, installing, or managing skills |
| [guides/adding-components.md](guides/adding-components.md) | You are adding a built-in tool or skill to the Agentao codebase |
| [developer guide CLI 6](../developer-guide/en/cli/6-memory.md) | Memory usage from a user perspective |
| [developer guide 5.5](../developer-guide/en/part-5/5-memory.md) | Memory behavior and implementation details |
| [developer guide 6.6](../developer-guide/en/part-6/6-observability.md) · [CLI 9](../developer-guide/en/cli/9-replay-output.md) | Structured JSONL replay of runtime events |
| [developer guide 6.2](../developer-guide/en/part-6/2-shell-sandbox.md) | macOS `sandbox-exec` shell isolation |
| [developer guide 5.4](../developer-guide/en/part-5/4-permissions.md) · [CLI 3](../developer-guide/en/cli/3-permissions-modes.md) | Tool confirmation behavior and safety model |
| [developer guide 5.6](../developer-guide/en/part-5/6-system-prompt.md) | Date/time context injection |
| [developer guide CLI 13](../developer-guide/en/cli/13-goal.md) | Long-task goals with `/goal` |
| [developer guide 5.6](../developer-guide/en/part-5/6-system-prompt.md) | Project instruction auto-loading (`AGENTAO.md`) |
| [developer guide 3.4](../developer-guide/en/part-3/4-reverse-acp-call.md) | Non-interactive / headless runtime behavior |

## Reference

Canonical reference material. The host API is the stable host-facing contract — hosts that target only this surface stay forward-compatible across releases.

| Document | Scope |
|----------|-------|
| [reference/configuration.md](reference/configuration.md) | Every config file, env var, and public API — the canonical schema-level reference ([中文](reference/configuration.zh.md)) |
| [reference/host-api.md](reference/host-api.md) | `agentao.host` package: `ActivePermissions`, `ToolLifecycleEvent`, `SubagentLifecycleEvent`, `PermissionDecisionEvent`, `EventStream`, schema export helpers ([中文](reference/host-api.zh.md)) |
| [reference/replay-schema-policy.md](reference/replay-schema-policy.md) | Stability policy for the replay JSONL schema |
| [schema/host.events.v3.json](schema/host.events.v3.json) | Release snapshot for the public events + permissions surface; `tests/test_host_schema.py` asserts byte-equality |
| [schema/host.acp.v1.json](schema/host.acp.v1.json) | Release snapshot for the host-facing ACP payloads |

Schema snapshots are checked in. A model change that shifts the wire form must update both the Pydantic model and the snapshot in the same PR.

## Design Records

Architecture decisions, host-facing contracts, cross-repo reviews, and implementation plans. Documents here carry a **Status** line and stay put across their whole lifecycle — `Draft, not yet implemented` → `Implementation in progress` → `Implemented` → `Shipped in x.y.z` — so a plan is not moved when it lands, only restatused. Full set under [design/](design).

| Document | Scope |
|----------|-------|
| [design/embedded-host-contract.md](design/embedded-host-contract.md) | Host-facing harness contract: schema discipline, event stream, CLI vs harness boundary |
| [design/embedding-vs-acp.md](design/embedding-vs-acp.md) | Which surface to use: in-process embed vs ACP server vs ACP client |
| [design/metacognitive-boundary.md](design/metacognitive-boundary.md) | Host-injectable self-vs-project boundary protocol |
| [design/stop-hook-turn-tool-calls.md](design/stop-hook-turn-tool-calls.md) | Letting a Stop hook check the final answer against the turn's tool calls (#737): hook ledger recipe, minted `prompt_id`, ACP gap. Proposal; step 1 merged (#749) |
| [design/acp-plugins.md](design/acp-plugins.md) | Loading plugins in ACP sessions under the session's project trust, with one session id for every hook (#748). Proposal |
| [design/codex-reverse-review.md](design/codex-reverse-review.md) | Reverse review of Codex changes: adopt / done / defer |
| [design/compaction-orchestration-plan.md](design/compaction-orchestration-plan.md) | Six-PR plan converging the five compaction entry points behind one coordinator (`.zh.md` twin). Reviewed twelve times; **implemented 2026-08-24** — all six PRs merged (#187–#192), unreleased |

## Releases & Migration

- [releases/](releases) — versioned release notes
- [migration/0.5.x-to-0.6.x.md](migration/0.5.x-to-0.6.x.md) — upgrade checklists for Python hosts and ACP clients: project trust, memory import, changed defaults, rollback (`.zh.md` twin)
- [migration/0.4.x-to-0.5.0.md](migration/0.4.x-to-0.5.0.md) — the 0.5.0 removal release: what breaks, what to write instead, and the two changes that never warned (`.zh.md` twin)
- [migration/0.3.x-to-0.4.0.md](migration/0.3.x-to-0.4.0.md) — the 0.4.0 extras split (en only; that migration is over)

## History

Superseded plans, archived dev-notes, and old change logs. Useful for archaeology and context, **not** the source of truth for current behavior.

- [history/implementation/](history/implementation) — a **frozen snapshot** of the old `docs/implementation/` directory as it stood on 2026-06-05, swept here wholesale by the docs reorg (#80). Engineering plans, GitHub epics, and per-issue breakdowns from before that date. **New plans do not go here** — they go in [design/](design), which carries a Status line instead.
- [history/dev-notes/](history/dev-notes) — archived development summaries and fix notes
- [history/updates/](history/updates) — historical change logs
- `history/headless-runtime-issues.md`, `history/headless-runtime-plan.md`, `history/kanban-acp-embedded-client-issue.md` — older planning notes

## Recommended Reading Paths

### For Users

1. [../README.md](../README.md)
2. [start/quickstart.md](start/quickstart.md)
3. [start/quick-reference.md](start/quick-reference.md)
4. One deeper guide that matches the runtime surface you need: [developer guide 3.2](../developer-guide/en/part-3/2-agentao-as-server.md), [developer guide 2.5](../developer-guide/en/part-2/5-runtime-llm-switch.md), [developer guide 5.2](../developer-guide/en/part-5/2-skills.md), or another file under [guides/](guides)

### For Contributors

1. [../README.md](../README.md)
2. [../README.zh.md](../README.zh.md) if you maintain both language surfaces
3. The relevant user-facing doc under [guides/](guides) or [reference/](reference)
4. The matching record under [design/](design)
5. The current release note under [releases/](releases)

## Documentation Policy

Use these rules when adding or updating docs:

1. Put current user-facing behavior in the root `README.md` and the matching page of the developer guide (`developer-guide/en/` and its `developer-guide/zh/` twin). Do not start a parallel copy under `docs/guides/`: a guide there whose topic the developer guide covers is being folded into it, and the old file becomes a pointer. `docs/guides/` keeps only material with no developer-guide home, such as the coding-agent playbook `embed-for-agents.md` and the contributor guide `adding-components.md`.
2. Put canonical schema-level reference (config, host API) in `docs/reference/`.
3. Put architecture decisions and host-contract records in `docs/design/`.
4. Put release-specific summaries in `docs/releases/` and upgrade guides in `docs/migration/`.
5. Put superseded plans, dev-notes, and old change logs in `docs/history/`, not in the primary docs path.

## Related Entrypoints

- [../README.md](../README.md) for the main project overview
- [../README.zh.md](../README.zh.md) for the Chinese overview
