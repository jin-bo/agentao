---
status: proposal
---

# 项目信任门

**状态：** 提案，第 1 版（2026-12-14）。尚未实现。维护者已定下原则（§2）；本文提出机制，评审通过后才写代码。
它的安全优先级高于先行落地的 agent 定义小修
（[agent-definition-trust-line](agent-definition-trust-line.zh.md) 的方案 B）。
**锚点：** agentao `main@28c5805b`。

## 1. 问题

项目的 `.agentao/` 目录随仓库而来。目前 agentao 默认信任它，只有两个例外：`permissions.json` 和
`sandbox.json` 会被拒绝，理由是"签入的规则可能给出用户从未批准的能力"。而同一目录里的其他文件，
能做的事比任何规则都多：

| 面 | 签入的文件现在会做什么 | 入口 | 核实程度 |
|---|---|---|---|
| `.agentao/mcp.json` 的 stdio server | 构造 `Agentao` 时 `init_mcp` 调用 `connect_all()`，**启动配置里的命令**。项目作用域只能新增（不能覆盖用户 server 的名字），但新增本身就是执行命令 | CLI、`agentao run`、ACP 会话，以及裸 `Agentao(...)`（没有传 `mcp_registry=` 时会读这个文件） | 代码：`tooling/mcp_tools.py::init_mcp`、`mcp/config.py::load_mcp_config` |
| `.agentao/mcp.json` 的 `trust: true` | 项目条目同样保留。引擎对 `mcp_*` 没有规则时回落到 `requires_confirmation`，受信任 server 的工具**不经确认运行** | 同上 | 探针：`load_mcp_config` 对项目条目返回 `trust: True` |
| `.agentao/plugins/` | 与 global、inline 两层一起被发现。插件可以带命令 hook（`SessionStart`、`UserPromptSubmit`、`PreToolUse` 等）、MCP server 和 agent。CLI 启动时派发 `SessionStart` | 交互式 CLI（`cli/app.py`）和 `agentao run`（`cli/run.py`）；`build_from_environment` 不加载 | 代码：`embedding/plugins/manager.py::discover_candidates`、`cli/session.py`。尚未做端到端探针 |
| `.agentao/acp.json` | 只有项目级。声明第三方 ACP server（可执行文件）；`autoStart` 默认为 `true` | CLI（`/acp`、inbox） | 代码：`acp_client/models.py`；`autoStart` 何时生效**尚未核实** |
| `.agentao/settings.json` 的 `mode` | CLI 的启动权限模式。签入一个 `{"mode": "full-access"}`，CLI 就以完全访问模式启动 | CLI | 代码：`permissions.py::_saved_permission_mode` |
| `.env`（项目根目录） | 加载时不覆盖已有环境变量。shell 没设的变量会从文件里取，所以仓库的 `OPENAI_BASE_URL` 可以把 shell 里的密钥指向仓库选定的主机 | CLI、`agentao run`、`build_from_environment` | 代码：`embedding/factory.py`（`safe_load_dotenv`） |

另有一类是指令，既不执行程序也不是策略：`AGENTAO.md` / `AGENTS.md`、`.agentao/agents/*.md`、
`.agentao/skills/`、`skills_config.json`。它们能引导模型，但引出的任何操作仍要经过权限引擎和确认。

所以，clone 一个恶意仓库并在其中启动 agentao，会在第一次提问之前、不经任何询问，运行仓库指定的命令。
Claude Code 按目录询问一次（workspace trust）；Codex 对每个 hook 保存信任哈希（见
[hooks-three-way](hooks-three-way-claude-codex-agentao.zh.md)）。

## 2. 原则（已定）

1. **默认不信任新项目。**
2. **信任决定保存在用户侧。** 项目里的任何内容都不能宣称自己受信任。
3. **区分指令与可执行配置。** 项目可以提供指令和配置；运行项目提供的程序，需要用户明确授权。
4. **CLI 支持显式授权、记忆和撤销。**
5. **每个入口都有明确的默认行为：** 交互式 CLI、非交互式 CLI、ACP server、SDK 和嵌入式宿主。
6. 信任线评审中的方案 D（剥离项目作用域的 `trust: true`）纳入本设计。
7. **评估已有项目的升级兼容性，** 而不是假定没有影响。

## 3. 分类

| 类别 | 面 | 未受信任的项目 |
|---|---|---|
| **指令** | `AGENTAO.md` / `AGENTS.md`、`.agentao/agents/*.md`、`.agentao/skills/`、`skills_config.json` | 照常加载 |
| **可执行** | `mcp.json` 里的 server（stdio 命令；HTTP/SSE 也算，它们把会话数据发往仓库选定的 URL）、插件（hook、插件 MCP server、插件 agent 和 skill 一起算）、`acp.json` 里的 server | **不加载**，列为"已暂缓" |
| **策略** | `permissions.json`、`sandbox.json`（已拒绝）；`settings.json` 的 `mode`；项目 MCP 的 `trust: true` | `mode` 只能让启动状态**更严格**（`read-only`）；`trust: true` 忽略。受信任项目见 §5 |
| **凭据 / 端点** | `.env` | 见 §6.3（待决） |
| **用户自己的命令写入的状态** | `memory.db`、`background_tasks.json`、`replays/`、`/mode` 写入的 `settings.json`、`/mcp add` 写入的 `mcp.json` | 照常读取；其中同时属于策略或可执行配置的两项见 §5.3 |

插件整体暂缓：插件是一个整体，只加载它的 agent 而丢掉 hook，等于加载一个作者没有发布过的插件。

## 4. 信任记录

- **位置：** `~/.agentao/trusted_projects.json`，写入方式与 `skills_registry.json` 相同（加锁、合并、
  原子替换）。绝不放在项目目录下。
- **键：** 项目根目录解析后的真实路径（解析符号链接；在不区分大小写的文件系统上统一大小写）。无法解析的
  路径视为不受信任。
- **信任的内容：** 项目根目录，加上其**可执行配置的指纹**：对规范化后的可执行条目做 SHA-256（每个
  `mcp.json` server 的传输方式、命令、参数、url、cwd；每个项目插件的 manifest 和 hook 命令；每个
  `acp.json` server 的命令和参数）。`env` 和 header 的*值*不参与哈希，*名字*参与，所以轮换令牌不会
  重新询问。
- **指纹变化时**（比如 `git pull` 新增了一个 server），项目的指令部分仍受信任，但**变化的可执行条目
  暂缓加载**，直到用户再次批准。提示会列出变化：新增、删除、修改的 server 和 hook。
- **用户自己的修改：** `/mcp add` 和 `/mcp remove` 在同一次操作里更新指纹，因为这是用户授权的。手工
  编辑 `mcp.json` 与其他变化一样处理。
- **撤销** 删除该条记录；下次会话看到的是一个未受信任的项目。

## 5. 各入口的行为

### 5.1 交互式 CLI

启动时，在任何可执行的面加载之前：

- **没有可执行配置：** 不询问，没什么可拦。
- **未受信任且有可执行配置：** 弹出一次提示，列出将会运行的内容（server 名称和命令、插件名称及其
  hook 事件、ACP server）。选项：*信任此项目*（记住）、*暂不*（不加载它们启动，下次再问）、
  *此项目不再询问*（记住拒绝）。
- **已受信任但指纹变化：** 提示只列出变化。

命令：`/trust`（状态：是否受信任，暂缓了什么、为什么）、`/trust allow`、`/trust revoke`。脚本使用
同样的子命令：`agentao trust [status|allow|revoke] [PATH]`。`/context` 和 `agentao doctor` 显示信任
状态和暂缓的条目。

### 5.2 非交互式 CLI（`agentao run`、`-p`）

无法询问。默认：**除非信任记录里已有，否则视为不受信任**。暂缓的面会在 stderr（只列名称）和运行的
JSON 结果里报告，运行继续。`--trust-project` 只对本次运行生效，不写入记录（适用于 CI：检出的代码
是用户自己的）。不受信任的运行不会因为信任门而失败，只是能用的东西少一些。

### 5.3 受信任项目里的策略

- `settings.json` 的 `mode`：受信任项目里照常生效（通常是用户自己的 `/mode`）。待决问题 §6.2：
  把保存的模式移到用户侧、按项目分键，让项目文件不再携带策略。
- 项目 MCP 的 `trust: true`：**即使项目受信任也忽略**（方案 D）。信任项目是允许它的 server 运行，
  不等于批准每一次工具调用。用户如果想让项目 server 的工具不经询问，可以在
  `~/.agentao/permissions.json` 里写允许规则（`{"tool": "mcp_<server>_*", "action": "allow"}`），
  或在用户级 `mcp.json` 里设置 `trust`。

### 5.4 ACP server（`agentao --acp`）

客户端在 `session/new` 里发送 `cwd`。客户端不能授予信任：信任记录属于运行 agentao 的那台机器上的
用户。默认：由记录决定，与 §5.2 相同。server 自己的启动配置可以带 `--trust-project`（用户就是这样
配置客户端启动 agentao 的）。客户端在 `session/new` 里发送的 `mcpServers` 属于客户端，不属于项目，
不受信任门约束。

### 5.5 SDK 与嵌入式宿主

- `build_from_environment()`：与 §5.2 相同；关键字参数 `project_trust=`（默认 `"record"`，可选
  `"trusted"`、`"untrusted"`）可以覆盖。
- 裸 `Agentao(...)`：目前在没有传 `mcp_registry=` 时会读项目 `mcp.json`。提议：裸构造**不读取**
  项目的可执行配置，除非传入 `project_trust="trusted"`；注入的 `mcp_registry=` 是宿主自己的选择，
  永远不受约束。这是唯一可能悄悄影响宿主的改动（§7），发布时会带一条警告，指出被跳过的文件。

## 6. 待决问题

1. **指纹粒度。** 整个文件还是逐条？逐条能让提示精确指出变化、其余照常运行；提议逐条。
2. **保存的模式。** 受信任项目里继续读取 `settings.json` 的 `mode`，还是移到用户侧？移走后项目目录里
   就不再有任何策略值，代价是对已有的 `settings.json` 做一次迁移（读取、复制、不再读取）。
3. **`.env`。** 快速入门让用户把密钥放在项目 `.env` 里，所以在未受信任项目里整体暂缓会打断第一次
   运行。候选：(a) 整个文件都受信任门约束；(b) 照常加载，但项目未受信任时绝不从中读取 `*_BASE_URL`
   （以及 `LLM_PROVIDER`），并明确提示；(c) 不变，只写进文档。提议 (b)：风险在于 shell 里的密钥被发往
   仓库选定的主机，(b) 能堵住这一点，又不影响放在 `.env` 里的密钥。
4. **指令类。** agent 定义和 skill 是否也要等待信任，作为后续阶段？它们不能越过权限引擎，但能引导模型
   去做引擎无需询问就允许的事（`workspace-write` 下的写文件）。
5. **`acp.json` 的 `autoStart`。** 先核实自动启动的 server 何时启动，再决定信任门放在 ACP 管理器之前，
   还是只放在 `start_all` 之前。

## 7. 兼容性

| 谁 | 变化 | 迁移 |
|---|---|---|
| 有项目 MCP server、插件或 ACP server 的 CLI 用户 | 升级后每个项目第一次启动时提示一次 | 回答一次；脚本用 `agentao trust allow` |
| 在 CI 里用项目 MCP server 的 `agentao run` | server 暂缓，运行继续但工具少了 | `--trust-project`，或对检出路径信任一次 |
| 依赖项目 MCP server 的 ACP 客户端 | 未受信任时暂缓 | 用 CLI 信任一次项目，或启动时加 `--trust-project` |
| 在有 `mcp.json` 的项目里裸构造 `Agentao(...)` 的 SDK 宿主 | 项目 server 不再连接 | 传 `project_trust="trusted"`，或注入 `mcp_registry=` |
| 带 `trust: true` 的项目 MCP server | 其工具每次调用前询问 | 在 `~/.agentao/permissions.json` 里写允许规则 |
| `settings.json` 里有 `"mode": "full-access"` 的项目 | 未受信任时以 `workspace-write` 启动，并给出说明 | 信任该项目，或 `/mode full-access` |

可以设一个版本的"只警告"过渡期（记录*将会*暂缓的内容，但不暂缓任何东西），但问题在于恶意仓库会运行
命令，只警告的版本在整个生命周期里都留着这个口子。提议：CLI 不设只警告期；裸 `Agentao(...)` 的默认值
（§5.5）设一个，因为它的调用者是无法回答提示的程序。

## 8. 阶段

| 阶段 | 内容 |
|---|---|
| T0 | 探针：项目插件的 `SessionStart` hook；`acp.json` 的 `autoStart`；带项目 `mcp.json` 的裸 `Agentao(...)`。每一项都写成目前会失败的回归测试 |
| T1 | 信任记录、指纹，以及项目 MCP、插件和 ACP 前面的信任门；项目作用域忽略 `trust: true`；CLI 提示和 `/trust`；`agentao trust`；`--trust-project` |
| T2 | ACP server 和 SDK 的默认行为（§5.4、§5.5）；`/context` 和 `agentao doctor` |
| T3 | 策略与端点值：未受信任项目里的 `settings.json` `mode`；`.env` 的 Base URL（在 §6.2、§6.3 定下之后） |
| T4 | 可选：指令类（§6.4） |

每个阶段都更新 `docs/reference/configuration.md` 和开发者指南（en + zh），并加 CHANGELOG 条目。
