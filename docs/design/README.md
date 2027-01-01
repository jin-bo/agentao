# Design docs index · 设计文档索引

One line per doc. The history lives in each doc's own `Status:` paragraph; this index
says only what the doc is and where it stands. Docs stay flat and unnumbered: other docs,
code comments and tests cite them by path.

每篇一行。历史记录在各文档自己的 `Status:` / `状态：` 段落里；本索引只说明文档是什么、现在处于什么状态。
目录保持扁平、不编号：其它文档、代码注释和测试按路径引用它们。

> Each doc has a `.zh.md` twin **except** those marked *(en only)* or *(zh only)*.
> 除标注 *(en only)* / *(zh only)* 外，每篇都有 `.zh.md` 对照件。

## Status field · 状态字段

Every doc (and its twin) starts with YAML frontmatter. Both twins carry the same values;
`tests/test_design_doc_status.py` checks that, and that this index lists every doc with the same status.

每篇文档（及其对照件）都以 YAML frontmatter 开头，两份取值相同；`tests/test_design_doc_status.py`
校验这一点，并校验本索引列出了每篇文档且状态一致。

```yaml
---
status: shipped        # one of the values below
shipped_in: "0.5.26"   # shipped: the release; partial: the latest release that shipped a part
---
```

| `status` | Meaning · 含义 |
|---|---|
| `proposal` | Not built; draft, open question, or approved but not started · 未实现：草案、开放问题，或已批准未开工 |
| `partial` | Some of it shipped, the rest is still open · 部分已发布，其余仍开放 |
| `shipped` | Built and released; the doc is now the record of that design · 已实现并发布，文档作为设计记录 |
| `deferred` | Decided not now; reopens on a stated trigger · 决定暂缓，满足触发条件再开 |
| `declined` | Decided against · 决定不做 |
| `review` | Analysis or review record; builds nothing itself · 分析 / 评审记录，本身不立项 |
| `reference` | Living orientation or contributor notes · 长期有效的定位或贡献者说明 |

When a doc's status changes, update the frontmatter in both twins and move its line here.
状态变化时，同时更新两份 frontmatter，并把它在本索引中的行挪到对应分组。

---

## Orientation · 基础与定位 (`reference`)

- [path-a-roadmap](path-a-roadmap.md) — embed-first strategy, locked 2026-04-30; the anchor other records test against.
- [path-a-enterprise-review](path-a-enterprise-review.md) — measures Path A by enterprise use instead of public dependents; takes precedence over the roadmap's metrics, P1 gate and guardrail.
- [embedding-vs-acp](embedding-vs-acp.md) — which integration surface to use: embedding, `agentao run`, ACP server or ACP client.
- [acp-server-internals](acp-server-internals.md) — contributor notes on the ACP server's internals; public behaviour is in the developer guide.
- [review-method-rules](review-method-rules.md) — 33 rules for running a design review, each bought by a defect that got through.

## Open work · 进行中与提案 (`proposal` · `partial` · `deferred`)

- [plan-mode-retirement](plan-mode-retirement.md) · `partial` 0.6.1 — keep the `plan` permission mode and `/plan`, close two permission holes, and remove drafts and approval; the leftover interfaces go in 0.7.0 (open).
- [cli-ui-improvements](cli-ui-improvements.md) · `proposal` — six PRs for the interactive CLI: ACP approvals send only the option chosen, terminal output is safe, and approvals, status and session selection are clearer.
- [host-fs-policy](host-fs-policy.md) · `proposal` — a path-domain write boundary over the single filesystem chokepoint, shell included.
- [host-dx-primitives](host-dx-primitives.md) · `proposal` — a typed `tool_from_function` adapter for hosts; not approved.
- [stop-hook-turn-tool-calls](stop-hook-turn-tool-calls.md) · `partial` 0.5.28 — let a Stop hook check "ran" / "passed" claims against the turn's tool calls (#737); the plugin recipe (#749) and ACP hooks (#748) shipped, minted `prompt_id` open.
- [project-trust-gate](project-trust-gate.md) · `partial` 0.5.27 — untrusted by default: project MCP servers, plugins, ACP servers, skills and `.env` wait for the user's trust in the project directory, recorded on their side; every project setting moves there too; instructions still load (T5 open). Compared with Pi Project Trust in §9.
- [llm-api-adapters](llm-api-adapters.md) · `partial` 0.5.3 — wire adapters under `LLMClient`; Anthropic Messages and OpenAI Responses shipped, native Gemini not authorized.
- [background-subagent-wake](background-subagent-wake.md) · `partial` 0.5.7 — deliver background sub-agent results without a sleep loop; the ACP client gate is still open.
- [tool-result-media](tool-result-media.md) · `partial` 0.5.25 — MCP tool images reach the next request (opt-in `"images": true`); P3 not started.
- [subagent-runtime-safety-plan](subagent-runtime-safety-plan.md) · `partial` 0.4.24 — sub-agent engine, registry and MCP ownership; the defect is fixed, the factory, engine lock and MCP view are not built.
- [acp-server-conformance-review](acp-server-conformance-review.md) · `partial` 0.4.16 — ACP server against ACP v1: gaps G1–G6, three closed.
- [deepchat-acp-patch-revision](deepchat-acp-patch-revision.md) · `partial` 0.4.8 — what of a DeepChat ACP patch to upstream; only PR-7 is open, gated on the fork.
- [tool-search](tool-search.md) · `deferred` — deferred-loading tool discovery; waits for a trigger.
- [tool-selection-eval](tool-selection-eval.md) · `deferred` — measure whether the wrong-tool rate rises with tool count (tool-search trigger 2), separating selection from contract failures; M3 saw no selection error, M4/M5 deferred.
- [metacognitive-boundary](metacognitive-boundary.md) · `deferred` — the self-vs-project boundary as a host-injectable protocol.
- [system-prompt-profile](system-prompt-profile.md) · `deferred` — a host-injectable collaboration posture; use `project_instructions` instead for now.
- [code-mode-ptc-review](code-mode-ptc-review.zh.md) *(zh only)* · `deferred` — Code Mode / programmatic tool calling across four peers; not started until there is demand.

## Shipped · 已发布 (`shipped`)

- [entrypoint-extra-tools](entrypoint-extra-tools.md) · 0.6.2 — a host's tools in the interactive CLI, `agentao run` and ACP through `entrypoint()`.
- [compaction-recovery-and-continuity](compaction-recovery-and-continuity.md) · 0.6.0 — context overflow recovery, summary validation and file hints across compactions.
- [file-based-memory](file-based-memory.md) · 0.6.0 — replaces `save_memory` with Markdown per scope and stores session summaries in project JSONL. Explicit SQLite import covers long-term facts only.
- [acp-plugins](acp-plugins.md) · 0.5.28 — load whole plugins in ACP sessions under the session's project trust, and give tool hooks the ACP session id (#748); the MCP double start (§5) stays open.
- [agent-definition-trust-line](agent-definition-trust-line.zh.md) *(zh only)* · 0.5.27 — project agent definitions are not an escalation; decided B + C: a built-in name is kept and fields are checked (B); the executable surfaces moved to project-trust-gate.
- [llm-cache-diagnostics](llm-cache-diagnostics.md) · 0.5.26 — what a reader needs to explain a cache miss: tool digest, served model, reported cache counts, replay Δ marks.
- [mcp-tool-schema-compat](mcp-tool-schema-compat.md) · 0.5.26 — the probe, check and rule table for MCP tool schemas a provider rejects.
- [skill-body-in-history](skill-body-in-history.md) · 0.5.18 — a local skill's body goes into history once instead of every request's tail.
- [mcp-skill-body-in-history](mcp-skill-body-in-history.md) · 0.5.18 — the same for MCP skills without an intact `activate_skill` result.
- [mcp-tool-list-changed](mcp-tool-list-changed.md) *(en only)* · 0.5.18 — opt-in `"refresh_tools": true` re-lists a server's tools on `list_changed`.
- [subagent-event-channels](subagent-event-channels.md) · 0.5.17 — sub-agent events join the parent's call; `relay_subagent_events=True`.
- [subagent-event-bridge](subagent-event-bridge.md) · 0.5.13 — a foreground sub-agent reports through an event forwarder instead of legacy callbacks.
- [host-api-ergonomics-review](host-api-ergonomics-review.md) · 0.5.12 — `astream`, `TextDelta` / `TurnOutcome`, `permission_mode=` and typed host methods; F6 deferred.
- [mcp-oauth](mcp-oauth.md) · 0.5.11 — OAuth for remote MCP servers, with credential profiles.
- [mcp-skills](mcp-skills.md) *(en only)* · 0.5.10 — client support for the MCP Skills extension, opt-in `"skills": true`.
- [mcp-resources](mcp-resources.md) *(en only)* · 0.5.10 — MCP resources for the model through three tools, modelled on pi 1.0.
- [0-5-0-removal-checklist](0-5-0-removal-checklist.md) · 0.5.0 — the inventory for removing the 0.4.x back-compat surface.
- [host-tool-injection](host-tool-injection.md) · 0.4.24 — `extra_tools` / `disable_tools` (0.4.9) and `copies_to_subagents`.
- [session-lifecycle-source-vs-codex](session-lifecycle-source-vs-codex.md) · 0.4.23 — session lifecycle `source` values across CLI, ACP and compaction, plus hook user notices.
- [powershell-support-lightweight](powershell-support-lightweight.md) · 0.4.22 — opt-in PowerShell on Windows.
- [hooks-claude-contract-conformance-plan](hooks-claude-contract-conformance-plan.md) · 0.4.21 — a versioned Claude-compatible hook contract.
- [compaction-orchestration-plan](compaction-orchestration-plan.md) · 0.4.20 — six compaction entry points behind one `CompactionCoordinator`.
- [pi-mono-pull-review-2026-08-21](pi-mono-pull-review-2026-08-21.md) · 0.4.20 — pi-mono 08-10→08-20; zero borrows, two config-path defects fixed.
- [lint-gate](lint-gate.md) · 0.4.19 — the CI `ruff check .` gate: which rules and why.
- [mcp-tool-list-pagination](mcp-tool-list-pagination.md) · 0.4.19 — read the `tools/list` cursor; tools past page 1 were invisible.
- [cli-host-agent-factory](cli-host-agent-factory.md) · 0.4.16 — `agent_factory` on `AgentaoCLI` for thin Python hosts.
- [acp-client-audit](acp-client-audit.md) · 0.4.16 — audit of `agentao/acp_client/`; AC1–AC8 fixed.
- [mcp-streamable-http](mcp-streamable-http.md) · 0.4.14 — MCP Streamable HTTP; a bare `url` defaults to it.
- [codex-goal-mechanism-review](codex-goal-mechanism-review.md) · 0.4.13 — Codex `/goal` teardown and agentao's `/goal` design (§11).
- [acp-g4-plan-modes-commands](acp-g4-plan-modes-commands.md) · 0.4.12 — permission modes and the plan over ACP; slash commands declined.
- [optimization-opportunities-review](optimization-opportunities-review.md) · 0.4.12 — complexity, per-turn cost, duplication and packaging audit; Tier 3 declined.
- [host-llm-extra-params](host-llm-extra-params.md) · 0.4.10 — host LLM request passthrough `extra_body`.
- [host-tool-allowlist](host-tool-allowlist.md) · 0.4.9 — `enabled_tools`, the additive dual of `disable_tools`.
- [runtime-tool-injection](runtime-tool-injection.md) · 0.4.9 — `add_tool` / `remove_tool`.
- [run-spec-parameters](run-spec-parameters.md) · 0.4.8 — `agentao run` spec parameters; no CHANGELOG entry exists for it.
- [permission-hardening-plan](permission-hardening-plan.md) · 0.4.3 — shell hardline scanner hardening; the floor is regex.
- [embedded-host-contract](embedded-host-contract.md) *(en only)* · 0.3.1 — the public host contract: events, `ActivePermissions`, ACP schema.

## Reviews & decisions · 评审与决策记录 (`review` · `declined`)

- [builtin-tools-four-way-codex-gemini-pi-agentao](builtin-tools-four-way-codex-gemini-pi-agentao.md) — built-in tools across four harnesses; finding 3 shipped in 0.5.4.
- [hooks-three-way-claude-codex-agentao](hooks-three-way-claude-codex-agentao.md) — hooks across three harnesses; the evidence behind the conformance plan.
- [pi-mono-compaction-vs-agentao](pi-mono-compaction-vs-agentao.md) — compaction against pi-mono; both P1s shipped in 0.4.20.
- [codex-compaction-vs-agentao](codex-compaction-vs-agentao.zh.md) *(zh only)* — compaction against Codex; the one P1 shipped in 0.4.20.
- [codex-subagent-v2-vs-agentao](codex-subagent-v2-vs-agentao.zh.md) *(zh only)* — Codex multi-agent V2 against agentao sub-agents.
- [subagent-discovery-entrypoint-review](subagent-discovery-entrypoint-review.md) — sub-agent discovery across the three entry points.
- [pi-1.0-lessons-for-agentao](pi-1.0-lessons-for-agentao.zh.md) *(zh only)* — Pi 1.0 comparison; recommendations, not a plan.
- [pi-mono-pull-review-2026-08](pi-mono-pull-review-2026-08.md) — pi-mono v0.80.6→v0.83.0; three landed, two deferred.
- [pi-mono-borrow-review](pi-mono-borrow-review.md) — pi-mono v0.66→v0.73; the demand-gate precedent.
- [pi-mono-tools-review](pi-mono-tools-review.md) — tool-level diff against pi-mono.
- [pi-mono-openai-stream-fix](pi-mono-openai-stream-fix.md) — pi-mono's OpenAI-compatible stream fix and agentao's gaps.
- [otel-peer-survey](otel-peer-survey.zh.md) *(zh only)* — OpenTelemetry across 12 peers; does not start P1.2.
- [openworker-borrow-review](openworker-borrow-review.zh.md) *(zh only)* — OpenWorker; zero borrows, one permission fail-open found.
- [refactor-audit-2026-07](refactor-audit-2026-07.md) — full-tree refactor audit and its reverse review; read the declined half first.
- [vendor-sdk-convergence-review](vendor-sdk-convergence-review.md) — vendor agent SDKs converging on Path A; a trigger determination.
- [core-boundary-review](core-boundary-review.md) — core vs host package boundary against Codex.
- [codex-reverse-review](codex-reverse-review.md) *(en only)* — reverse review of Codex changes, May 2026.
- [dynamic-workflows-review](dynamic-workflows-review.zh.md) *(zh only)* · `declined` — Claude Code Dynamic Workflows; not adopted, no alternative designed.

---

### Where does a new doc go? · 新文档放哪一组？

Add the frontmatter first, then add one line to the group its status names. Keep the line to
what the doc is and where it stands; put the history in the doc.

先加 frontmatter，再按状态在对应分组加一行。这一行只写文档是什么、处于什么状态；历史写进文档本身。
