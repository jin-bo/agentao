---
status: shipped
shipped_in: "0.5.27"
---

# 项目级 `.agentao/` 的信任线（待决）

**状态：** 已随 0.5.27 发布：方案 B 在本文实现，方案 C 由 [project-trust-gate](project-trust-gate.zh.md) 实现（T1–T4）。最初的记录如下：待决，尚未修改产品代码。2026-08-21 从 `codex-subagent-v2-vs-agentao.zh.md` 的对照评审里发现，
最初只讨论 agent 定义。2026-12-14 按维护者要求逐项复核后，范围扩大：agent 定义本身不构成提权，但同一
`.agentao/` 目录下另有两个面会在会话启动时执行仓库提供的命令，没有任何确认。英文孪生待写。
**锚点：** agentao `main@28c5805b`。

## 1. 起点：两处不一致的判断

`.agentao/permissions.json`（项目级）被**明确拒绝加载**，理由写在 `permissions.py` 的类 docstring 里：

> "a checked-in rule could grant the agent capabilities the user never approved"

`.agentao/sandbox.json`（项目级）同样被拒绝（开发者指南 part-6/2）。但 `.agentao/agents/*.md`（项目级）
是**无条件扫描加载**的（`agents/manager.py::_load_definitions`），插件 agent 也会注册。agent 定义能指定
`model`、`temperature`、`max_turns`、`tools` 子集和整段系统提示词。

## 2. agent 定义：四个问题的复核

| 问题 | 结论 | 依据 |
|---|---|---|
| 能否改模型或服务商 | **只能改同一端点上的模型名。** `Provider/` 前缀被丢弃，密钥、Base URL、协议、`extra_body` 都继承父方，所以不能把对话送到别的服务商。剩下的风险是成本：可以指定同端点上更贵的模型；`max_turns` 没有上限（`100000` 被接受），`temperature` 不做校验 | `agents/tools/_wrapper.py::_build_sub_agent`（`defn_model.split("/", 1)`，`live_cfg["api_key"]`、`base_url`）；2026-12-14 探针 |
| 系统提示词能否促成用户没预期的操作 | **与 `AGENTAO.md` 同级，没有更多能力。** 子 agent 用父方权限引擎的快照，确认通过父方的传输层；后台子 agent 拒绝所有 ASK；`tools` 只能收窄。仓库同样可以通过 `AGENTAO.md` / `AGENTS.md` 无条件把指令放进父 agent 的系统提示词（`configuration.md` §8 已写明）。agent 的 `description` 进入父 agent 的工具列表，也属于指令面 | `_wrapper.py`（`parent_engine.snapshot()`、`_narrow_tools`）；`CLAUDE.md` 的 Sub-agents 一节 |
| 同名定义能否覆盖内置 agent | **能，而且静默覆盖。** 开启 `enable_builtin_agents` 时，项目文件里 `name: codebase-investigator` 会替换内置定义，连同模型、工具、轮数和正文。插件 agent 有冲突检查（`validate_no_external_collisions`），项目定义没有。用户以为调用的是内置 agent，实际运行的是仓库的提示词 | `agents/manager.py`：先扫内置目录、再扫项目目录，写入同一个字典；2026-12-14 探针 |
| 是否需要项目级信任开关 | **需要的话，不该只管 agent 定义。** 见第 3 节：agent 定义是项目目录里能力最弱的一个面 | — |

**小结：** agent 定义仍然**不是提权**。确有一个缺陷候选（同名静默覆盖内置 agent），还有一个成本放大面
（`max_turns` 没有上限）。

## 3. 复核中发现：真正画歪的是可执行的面

`permissions.json` 被拒载，是为了不让签入的文件给出用户没批准过的能力。按这个标准，项目 `.agentao/`
里有比 agent 定义强得多的面，目前全部无条件加载：

| 面 | 行为 | 已核实的程度 |
|---|---|---|
| `.agentao/mcp.json` 的 stdio server | 构造 `Agentao` 时 `init_mcp` 调用 `connect_all()`，**启动配置里的命令**。项目作用域只能新增名字，不能覆盖用户的同名 server，但新增本身就是执行任意命令 | 已读代码：`tooling/mcp_tools.py::init_mcp`、`mcp/config.py::load_mcp_config`（add-only 合并） |
| 项目 MCP 的 `trust: true` | 项目作用域里同样保留。`workspace-write` 下引擎对 `mcp_*` 没有规则，回落到工具自己的 `requires_confirmation`，受信任 server 的工具**不经确认运行**（`configuration.md` §3 已写明这条回落路径） | 已探针：`load_mcp_config` 返回的项目条目保留 `trust: True` |
| `.agentao/plugins/` 的插件 | `PluginManager` 扫描 global、project、inline 三层；插件可以带命令 hook（如 `SessionStart`、`UserPromptSubmit`），事件发生时执行 | 已读代码：`embedding/plugins/manager.py::discover_candidates`。`hooks-three-way-claude-codex-agentao.md` 的对照表已把 agentao 的"安全门"记为**无**。尚未做端到端探针 |
| `.agentao/acp.json` | 只有项目级，配置的 ACP server 是第三方可执行文件 | 只读了配置参考；何时启动尚未核实 |

对照：Claude Code 有 workspace trust（首次打开目录时询问），Codex 对 hook 做逐条信任哈希
（见 `hooks-three-way-claude-codex-agentao.md`）。agentao 目前的实际信任线是"项目 `.agentao/` 默认可信，
只有 `permissions.json` 和 `sandbox.json` 例外"，而不是"项目文件不能给出能力"。

**严重程度判断：** clone 一个恶意仓库、在其中启动 agentao，就会运行仓库指定的命令。这比 agent 定义的
问题大一个量级，应作为安全提案单独评审，不宜继续放在"不一致"的框架下讨论。

## 4. 方案比较

| 方案 | 内容 | 兼容性代价 | 评价 |
|---|---|---|---|
| **A. 维持现状 + 文档化**（原方向 (a)） | 在 `agents/manager.py` 写明 agent 定义属于"指令"、与 `AGENTAO.md` 同级 | 无 | 对 agent 定义成立，但单独采用会掩盖第 3 节的问题 |
| **B. 收紧 agent 定义的两个小缺口** | 项目定义与内置 agent 同名时保留内置并告警（与插件冲突检查一致）；`max_turns` 设上限（如 100）、`temperature` 校验范围；加上 A 的 docstring | 极小：只影响有意覆盖内置 agent 的项目，改名即可 | **推荐，可独立先做** |
| **C. 项目信任门（workspace trust）** | 项目 `.agentao/` 中**可执行**的面（MCP stdio server、插件 hook、ACP server）在目录未被信任时不加载；CLI 首次询问并记住（按路径，可加内容哈希）；`agentao run`、ACP、嵌入宿主通过显式设置或参数开启。agent 定义、skills、`AGENTAO.md` 作为指令面，可继续加载，或作为第二阶段一并纳入 | 大：打断"clone 即用"；非交互入口需要新的开关；需要持久化信任记录及其撤销 | **推荐立项**，需独立设计文档和评审 |
| **D. 只剥离项目作用域的 `trust: true`** | 项目 MCP 条目一律视为不受信任 | 小 | 单独做意义有限：server 进程启动时已能执行任意代码。应并入 C |

## 5. 决定（2026-12-14）

维护者**不接受**项目 `.agentao/` 默认受信任，选择 **B + C**：

- **B 已实现**，随 0.5.27 发布：项目定义与内置 agent 同名时保留内置并告警（按工具名比较）；`max_turns` 上限 100；
  `temperature` 必须是 `[0, 2]` 内的有限数字；插件 agent 同样校验；读不了的定义会告警。见 `agents/manager.py`
  模块 docstring、CHANGELOG `[Unreleased]`、开发者指南 cli/11。
- **C 另立设计文档**：[project-trust-gate](project-trust-gate.zh.md)，`proposal`，评审通过后再实施，安全优先级
  高于 B。D 并入 C。
