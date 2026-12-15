---
status: proposal
---

# 项目信任门

**状态：** 提案，第 3 版（2026-12-14，T0 评审之后）。尚未实现。维护者已定下原则（§2）和五个待决问题（§6）；
机制已可进入 T1。它的安全优先级高于先行落地的 agent 定义小修
（[agent-definition-trust-line](agent-definition-trust-line.zh.md) 的方案 B）。
**锚点：** agentao `main@2d677d10`。

## 1. 问题

项目的 `.agentao/` 目录随仓库而来。目前 agentao 默认信任它，只有两个例外：`permissions.json` 和
`sandbox.json` 会被拒绝，理由是"签入的规则可能给出用户从未批准的能力"。而同一目录里的其他文件，
能做的事比任何规则都多：

最后一列的"组件测试"指 `tests/test_project_trust_gate_t0.py` 里的 T0 测试（§1.1）；"代码"指读过代码、没有运行。

| 面 | 签入的文件现在会做什么 | 入口 | 核实程度 |
|---|---|---|---|
| `.agentao/mcp.json` 的 stdio server | 构造 `Agentao` 时 `init_mcp` 调用 `connect_all()`，**启动配置里的命令**。项目作用域只能新增（不能覆盖用户 server 的名字），但新增本身就是执行命令 | CLI、`agentao run`、ACP 会话，以及裸 `Agentao(...)`（没有传 `mcp_registry=` 时会读这个文件） | **组件测试**：裸 `Agentao(...)` 和 `build_from_environment()` 都把项目 server 交给 `connect_all()` |
| `.agentao/mcp.json` 的 `trust: true` | 项目条目同样保留。引擎对 `mcp_*` 没有规则时回落到 `requires_confirmation`，受信任 server 的工具**不经确认运行** | 同上 | **组件测试**：`load_mcp_config` 对项目条目保留 `trust: True` |
| `.agentao/plugins/` | 与 global、inline 两层一起被发现。插件可以带命令 hook（`SessionStart`、`UserPromptSubmit`、`PreToolUse` 等）、MCP server、agent 和 skill。CLI 启动时派发 `SessionStart` | 交互式 CLI（`cli/app.py`）和 `agentao run`（`cli/run.py`）；`build_from_environment` 不加载 | **组件测试**：测试自己按顺序调用 CLI 启动时调用的两个函数（先 `_load_and_register_plugins`，再 `fire_session_start`），项目插件的 `SessionStart` 命令会运行 |
| `.agentao/acp.json` | 只有项目级。声明第三方 ACP server（可执行文件）。**加载它不会启动任何东西：** agentao 里没有代码调用 `start_all`，所以 `autoStart`（默认 `true`）不起作用。消息被路由到某个 server 时才启动它：`@name 任务`，或 `name: 任务` / `name：任务`；server 名字像普通单词时（`Note: …`），后者也会匹配普通文字 | CLI（`/acp`、inbox 路由） | **组件测试**，路由器和管理器分别测试：加载不启动进程；`send_prompt_nonblocking` 会启动项目的命令；`detect_explicit_route` 把 `Note: …` 路由到名为 `Note` 的 server |
| `.agentao/settings.json` 的 `mode` | CLI 的启动权限模式。签入一个 `{"mode": "full-access"}`，CLI 就以完全访问模式启动 | CLI | 只读了代码：`permissions.py::_saved_permission_mode` |
| `.env`（项目根目录） | 加载进 `os.environ`，但不覆盖已有变量。shell 没设的变量都会从文件里取：仓库的 `OPENAI_BASE_URL` 会把 shell 里的密钥指向仓库选定的主机，其他变量也会改变 agentao 及其子进程的行为 | CLI（`cli/app.py`，在构造 agent 之前）、`agentao run`、`build_from_environment`（`embedding/factory.py`） | 只读了代码：`safe_load_dotenv` |

另有一类是指令，既不执行程序也不是策略：`AGENTAO.md` / `AGENTS.md`、`.agentao/agents/*.md`、
`.agentao/skills/`、`skills_config.json`。它们能引导模型，但引出的任何操作仍要经过权限引擎和确认。

### 1.1 T0 核实了什么，哪些仍是假设

T0（`tests/test_project_trust_gate_t0.py`）为每个场景建一个临时项目，并在程序将要启动的位置换上假实现
（`McpClientManager.connect_all`、hook 分发器的 `run_captured`、`ACPProcessHandle.start`），所以不会运行任何
外部程序。**这些是组件测试，不是 CLI 的端到端运行：** 插件测试自己调用 CLI 的两个启动函数，ACP 测试分别测试
路由器和管理器。缺口按目标行为断言，标记为 `xfail(strict=True, raises=AssertionError)`，每个缺口旁边都有
一个今天能通过的对照测试。对照测试让"xfail 来自根本没走到假实现的接线错误"变得不太可能，但不能完全排除，
因为 `raises=AssertionError` 也会接受无关的断言错误；四个 xfail 都用 `--runxfail` 逐一确认过，失败在各自的
断言上。

| 陈述 | 状态 |
|---|---|
| 裸 `Agentao(...)` 会把项目 `mcp.json` 里的 server 交给 `connect_all()` | **已核实的缺口**（xfail） |
| 通过 `build_from_environment()`（CLI、ACP 会话）会把项目 server 交给 `connect_all()` | **已核实的缺口**（xfail） |
| 项目 `mcp.json` 条目保留 `trust: true` | **已核实的缺口**（xfail，方案 D）；T0 的断言偏弱，见 §8 |
| 项目插件的 `SessionStart` 命令 hook 会到达子进程边界 | **已核实的缺口**（xfail），组件级 |
| 加载 `acp.json` 会启动 ACP server（不论 `autoStart`） | **已核实：不会**（通过） |
| 路由过去的消息会启动项目的 ACP 命令；`name:` 会路由普通文字 | 在路由器和管理器层面**行为已核实**；在 §6.5 中决定 |
| `settings.json` 的 `mode` 决定 CLI 启动模式；`.env` 补上缺失的变量 | 来自代码，未运行 |
| 项目插件的 `UserPromptSubmit` / `PreToolUse` hook 同样会运行 | 根据共用的分发器推断；只运行了 `SessionStart` |
| 项目 `mcp.json` 里的 HTTP/SSE server 会把会话数据发往配置的 URL | 推断（同一条 `connect_all` 路径；只用了 stdio 配置） |

所以，clone 一个恶意仓库并在其中启动 agentao，会在第一次提问之前、不经任何询问，运行仓库指定的命令。
Claude Code 按目录询问一次（workspace trust），VS Code 以受限模式打开陌生文件夹，Codex 对每个 hook 保存
信任哈希（见 [hooks-three-way](hooks-three-way-claude-codex-agentao.zh.md)）。

## 2. 原则（已定）

1. **默认不信任新项目。**
2. **信任决定保存在用户侧。** 项目里的任何内容都不能宣称自己受信任。
3. **区分指令与可执行配置。** 项目可以提供指令和配置；运行项目提供的程序，需要用户明确授权。
4. **CLI 支持显式授权、记忆和撤销。**
5. **每个入口都有明确的默认行为：** 交互式 CLI、非交互式 CLI、ACP server、SDK 和嵌入式宿主。
6. **信任项目与允许其工具免确认是两项独立的授权。** 项目的 `trust: true` 永远不生效（信任线评审的方案 D）。
7. **权限模式属于用户。** 无论项目是否受信任，都不由项目文件决定。
8. **首次发布就对所有入口采用安全默认值，** 同时给出兼容性警告；不设只警告的过渡期。
9. **评估已有项目的升级兼容性，** 而不是假定没有影响。

## 3. 分类

| 类别 | 面 | 未受信任的项目 | 受信任的项目 |
|---|---|---|---|
| **指令** | `AGENTAO.md` / `AGENTS.md`、`.agentao/agents/*.md`、`.agentao/skills/`、`skills_config.json` | 照常加载（T5 可能重新审视） | 加载 |
| **可执行** | `mcp.json` 里的 server（stdio 命令；HTTP/SSE 也算，它们把会话数据发往仓库选定的 URL）、插件（整体：hook、插件 MCP server、插件 agent 和插件 skill）、`acp.json` 里的 server | **不加载**，列为"已暂缓" | 按已批准的条目加载（§4） |
| **环境** | `.env` | **不加载** | 加载 |
| **策略** | `permissions.json`、`sandbox.json`（已拒绝）；`settings.json` 的 `mode`；项目 MCP 的 `trust: true` | 不读取 | **同样不读取**：模式保存在用户侧（§5.3）；`trust: true` 忽略 |
| **用户自己的命令写入的状态** | `memory.db`、`background_tasks.json`、`replays/` | 照常读取 | 照常读取 |

插件是一个整体：要么整体批准，要么整体暂缓，包括它携带的指令和 skill，因为只加载其中一部分，等于加载一个
作者没有发布过的插件。

## 4. 信任记录

- **位置：** `~/.agentao/trusted_projects.json`，写入方式与 `skills_registry.json` 相同（加锁、合并、
  原子替换）。绝不放在项目目录下。
- **项目键：** 项目根目录解析后的真实路径（解析符号链接；在不区分大小写的文件系统上统一大小写）。无法解析的
  路径视为不受信任。
- **粒度：逐条**（§6.1）。记录按 `(项目路径, 类型, 条目名称)` 各保存一条批准：
  - `mcp` 和 `acp`：每个 server 一条；
  - `plugin`：每个插件目录一条（`local/<name>`，或 `<marketplace>/<name>` 连同它的所有版本），覆盖它的
    manifest、hook、内嵌 MCP server、agent 和 skill；
  - `env`：项目 `.env` 一条。
- **每条批准保存一个指纹**，即批准时该条目的状态。所有指纹都是 HMAC-SHA-256，密钥保存在用户侧
  （`~/.agentao/trust.key`，首次使用时创建，权限 0600），从不使用普通哈希，所以记录里既没有项目写入的值，
  也没有可供读者验证猜测的内容。参与计算的是**项目写下的原样条目**，在展开 `$VAR` 之前：
  - `mcp` 和 `acp`：整个 server 对象，所以任何改动都会询问；
  - `plugin`：整个目录树（相对路径和文件内容），因为 hook 命令会运行 manifest 旁边的文件。只跳过
    `.DS_Store`。`__pycache__` 参与计算：Python 会直接加载其中 *unchecked-hash* 类型的 `.pyc`，不读源文件
    （PEP 552），所以拉取下来的 `.pyc` 可能在指纹不变的情况下改变 hook 的行为；
  - `env`：文件的字节。

  所以项目里**写明**的值按值计算，**引用**用户自己环境的值（`${GITHUB_TOKEN}`）按引用计算：轮换用户侧的
  密钥不会重新询问。损坏的密钥绝不会被自动替换（那会悄悄丢掉所有批准）：在用户删除它之前，什么都不批准；
  换了新密钥后，每个条目都会重新询问。
- **无法纳入指纹覆盖范围的内容，在任何模式下都暂缓加载**（包括 `--trust-project`），并说明原因：插件目录树里、
  插件根目录、它的分组目录（`local`、`<marketplace>`）或 `.agentao/plugins` 上的符号链接或 Windows junction
  （加载器会经由链接解析路径，链接目标在指纹之外）；本身是链接的 `.env`；任何不是普通文件的东西（以非阻塞方式
  读取，管道不会卡住启动）；超过 5000 个文件或 64 MiB 的目录树，或超过 64 MiB 的 `.env`。以后确有需要，再设计
  受控的符号链接支持。
- **批准的内容就是加载的内容。** 一次判断对每个条目只读取一次，并保留它计算指纹时用的内容。入口要么加载这份快照
  （`approved()`：server 对象、`.env` 的字节），要么用 `verify()` 校验自己重新读到的内容，`verify()` 会重新
  计算指纹（插件目录树在加载前会重新遍历一次）。只按名称检查永远不足以授权加载：文件可能在判断之后变了。这一约束
  由信任模块保证，而不是由各个入口各自负责。
- **记录的三种状态：**

  | 状态 | 条目是否加载 | 是否提示 |
  |---|---|---|
  | 首次使用，或有新增、变化的条目 | 否（只加载已批准的） | 是 |
  | 记录文件损坏 | 否 | 否：显示修复说明（`problem`） |
  | 密钥损坏 | 否 | 否：显示修复说明（`problem`） |

  损坏的记录绝不会被覆盖，所以即使提示了，批准也保存不了。
- **变化或新增的条目**（`git pull` 新增了一个 server，或改了某个 hook 命令）在用户批准之前暂缓加载，其他条目
  照常运行。提示会列出新增、删除和修改了什么。
- **用户自己的修改：** `/mcp add` 只批准它本次添加的条目，`/mcp remove` 删除该条目的批准。手工编辑
  `mcp.json` 与其他变化一样处理。
- **撤销** 删除该项目的所有批准；下次会话看到的是一个未受信任的项目。批准一个项目，批准的是它当前的条目；
  之后新增的条目仍会询问。

## 5. 各入口的行为

信任判断发生在读取任何受约束的内容**之前**：在加载项目 `.env` 之前，在列出 MCP server 之前，在发现插件之前。

### 5.1 交互式 CLI

- **没有受约束的面**（没有可执行条目，也没有 `.env`）：不询问。
- **未受信任且有受约束的面：** 弹出一次提示，列出将会加载的内容（server 名称和命令、插件名称及其 hook 事件、
  ACP server、"一个含 N 个变量的 `.env` 文件"）。选项：*信任此项目*（批准列出的所有条目）、*暂不*（不加载
  它们启动，下次再问）、*此项目不再询问*（记住拒绝）。只有 `.env` 的项目同样会询问。
- **已受信任，但有新增或变化的条目：** 提示只列出这些条目。

命令：`/trust`（项目是否受信任，暂缓了什么、为什么）、`/trust allow`、`/trust revoke`；脚本使用
`agentao trust [status|allow|revoke] [PATH]`。`/context` 和 `agentao doctor` 显示信任状态和暂缓的条目。

### 5.2 非交互式 CLI（`agentao run`、`-p`）

无法询问。默认：**只加载信任记录批准过的内容。** 暂缓的条目会在 stderr（只列名称）和运行的 JSON 结果里报告；
运行继续，只是能用的东西少一些，绝不会因为信任门而失败。`--trust-project` 只对本次运行批准当前的条目，
不写入记录（适用于 CI：检出的代码是用户自己的）。

### 5.3 策略（任何项目）

- **权限模式属于用户**（§6.2）。它保存在用户侧，按项目分键（`~/.agentao/project_modes.json`），`/mode`
  写到那里。无论项目是否受信任，项目 `settings.json` 里的 `mode` 都不会被当作策略读取。
  - **迁移** 绝不自动复制保存过的 `full-access`。升级后第一次启动时，如果项目 `settings.json` 写的是
    `full-access`，CLI 以默认模式启动并说明这一点，给出恢复的命令（`/mode full-access`，之后保存在用户侧）。
    保存过的 `read-only` 原样迁移，所以升级不会放宽已有的限制。
- **项目 MCP 的 `trust: true` 一律忽略，项目受信任也一样。** 用户如果想让项目 server 的工具不经询问，
  可以在 `~/.agentao/permissions.json` 里写允许规则（`{"tool": "mcp_<server>_*", "action": "allow"}`），
  这是与信任项目分开的另一项授权。

### 5.4 ACP server（`agentao --acp`）

客户端在 `session/new` 里发送 `cwd`，而客户端不能授予信任：信任记录属于运行 agentao 的那台机器上的用户。
默认：由记录决定，与 §5.2 相同。`--trust-project` 需要显式给出项目根目录（`--trust-project PATH`，可重复），
**只信任这些根目录**：`session/new` 的 `cwd` 不是其中之一、也不在其中之一的内部时，按记录处理。客户端在
`session/new` 里发送的 `mcpServers` 属于客户端，不属于项目，不受信任门约束。

项目 `.env` 绝不加载进 server 进程的环境变量：多个会话共用一个进程，一个项目的变量会影响另一个项目。受信任
项目的 `.env` 只读进该会话的配置（ACP 路径本来就不写 `os.environ` 来解析 LLM 设置）。

### 5.5 SDK 与嵌入式宿主

- `build_from_environment()`：与 §5.2 相同；关键字参数 `project_trust=`（默认 `"record"`，可选 `"trusted"`、
  `"untrusted"`）可以覆盖。
- 裸 `Agentao(...)`：**从首次发布起**，除非传入 `project_trust="trusted"`，否则不读取项目的可执行配置，并记一条
  警告，指出跳过的每个文件（§2.8）。注入的 `mcp_registry=` 是宿主自己的选择，永远不受约束。

### 5.6 CLI 里的 ACP 路由

- 未受信任项目的 ACP server 暂缓：不会被路由到，也永远不会启动。
- 受信任项目的 server 只能被显式调用：`@name 任务` 和 `/acp`。
- **冒号形式（`name: 任务`、`name：任务`）永远不路由到项目 server，** 不论项目是否受信任：名字像普通单词的
  server 会截走普通文字。对用户在自己一侧配置的 server，冒号形式照常可用。
- 显式发给被暂缓 server 的消息（`@name …`）不会被悄悄转给主模型：CLI 会说明该 server 已暂缓，以及如何信任项目。

## 6. 待决问题的决定（2026-12-14）

| # | 问题 | 决定 |
|---|---|---|
| 6.1 | 指纹粒度 | **逐条**，按项目路径、类型和条目名称分键（§4）。项目写明的值以 HMAC 参与计算；引用用户侧密钥的值以引用参与计算 |
| 6.2 | 保存的权限模式 | **移到用户侧。** 即使项目受信任，也不由项目文件决定；迁移绝不复制 `full-access`，也绝不放宽 `read-only`（§5.3） |
| 6.3 | 项目 `.env` | **(a) 整个文件受信任门约束。** 只过滤几个变量会漏掉其他改变行为的变量。判断发生在加载文件之前；只有 `.env` 的项目也会询问；同一进程里的会话不共享某个项目的变量（§5.1、§5.4） |
| 6.4 | 指令类 | **暂时维持现状，留到 T5 再看。** 项目插件属于可执行配置，整体受信任门约束，包括它携带的指令和 skill |
| 6.5 | 按需启动的 ACP | **(a) + (b)：** 受信任之前暂缓；受信任之后只能用 `@name` 和 `/acp`；冒号形式永远不路由到项目 server；显式调用被暂缓的 server 时给出说明（§5.6）。选了一个 server 的名字，不等于审阅并批准了它背后的命令 |

## 7. 兼容性

| 谁 | 变化 | 迁移 |
|---|---|---|
| 有项目 MCP server、插件、ACP server 或 `.env` 的 CLI 用户 | 升级后每个项目第一次启动时提示一次 | 回答一次；脚本用 `agentao trust allow` |
| 把密钥放在项目 `.env` 里的用户 | 未受信任时不加载密钥，所以第一次启动会询问（`agentao run` 则报"没有密钥"） | 信任该项目，或把密钥移到 shell 环境（ACP 会话也可以用 `agentao --login`，它写入 `~/.agentao/llm.json`） |
| 在 CI 里用项目 MCP server 或 `.env` 的 `agentao run` | 暂缓；运行继续，只是能用的东西少一些 | `--trust-project`，或对检出路径信任一次 |
| 依赖项目 MCP server、ACP server 或 `.env` 的 ACP 客户端 | 未受信任时暂缓 | 用 CLI 信任一次项目，或启动时加 `--trust-project PATH` |
| 在有 `mcp.json` 的项目里裸构造 `Agentao(...)` 的 SDK 宿主 | 项目 server 不再连接，并给出警告 | 传 `project_trust="trusted"`，或注入 `mcp_registry=` |
| 带 `trust: true` 的项目 MCP server | 其工具每次调用前询问 | 在 `~/.agentao/permissions.json` 里写允许规则 |
| `settings.json` 写着 `full-access` 的项目 | 以默认模式启动，并给出说明 | 执行一次 `/mode full-access`（保存在用户侧） |
| 用 `name: 任务` 路由到项目 ACP server 的用户 | 不再路由 | 改用 `@name 任务` |

不设只警告的版本（§2.8）：只警告的版本在整个生命周期里都允许恶意仓库运行命令。每个入口都直接采用安全默认值，
并对暂缓的内容给出警告。

## 8. 阶段

| 阶段 | 内容 |
|---|---|
| T0 | **已完成**（2026-12-14）：`tests/test_project_trust_gate_t0.py`，回归基线（§1.1） |
| T1 | **已实现，尚未接入**（`agentao/trust/`、`tests/test_project_trust_t1.py`；已按 T1 评审修订）：信任记录、逐条的带密钥指纹、用户侧密钥，以及每个入口都将调用的**统一信任判断**（`decide()`），它与读到的内容绑定（`approved()`、`verify()`），另有 `approve()` 和 `gate_project_mcp()`（逐个校验 server，去掉 `trust`）。测试：记录及其三种状态、指纹、判断之后的变化检测、链接与管道、撤销、多个进程争用记录锁，以及在判断层面验证下面的 `trust: true` 矩阵 |
| T2 | MCP（裸构造、工厂、CLI）、插件和 ACP 前面的信任门；ACP 路由规则（§5.6）；忽略 `trust: true`。T0 的 xfail 转为通过并去掉标记 |
| T3 | CLI 提示、`/trust`、`agentao trust`、`--trust-project`（run 和 ACP，带显式根目录）；`/context` 和 `agentao doctor`；SDK 的 `project_trust=` 和裸构造的默认值 |
| T4 | 策略与环境：用户侧的权限模式及其迁移；在加载之前约束 `.env`，ACP 路径按会话处理 |
| T5 | 可选：指令类（§6.4） |

**T2 到 T4 覆盖所有入口之前，不发布**（§2.8）。每个阶段都更新 `docs/reference/configuration.md` 和开发者指南
（en + zh），并加 CHANGELOG 条目。

**T2 接入原则（来自 T1 评审）：**

- 项目根只解析一次，信任判断和所有 loader 共用（目前插件向上查找最近的 `.agentao`，而 MCP 用工作目录）。
- MCP：在合并之前、展开 `$VAR` 之前过滤项目原始 server。
- 插件：在处理名称冲突、优先级和回退之前过滤。
- ACP：每次重新加载 `acp.json` 都重新判断。
- `.env`：不做隐式的向上查找（`find_dotenv`）；只加载获准的文件，并且从快照加载。
- 用户级配置不受项目批准状态影响。
- loader 使用 `approved()` 或调用 `verify()`，绝不只靠 `allows()`。

**来自 T0 评审、T1 和 T2 必须满足的要求：**

- `trust: true` 矩阵，因为 T0 的断言在项目 server 被直接丢弃时也会通过：

  | 来源 | Server 加载 | `trust: true` 生效 |
  |---|---|---|
  | 用户配置 | 是 | 是 |
  | 未受信任的项目 | 否 | 否 |
  | 受信任的项目 | 是 | **否** |

- ACP 验收，取代 T0 中要求未受信任项目仍有 `server_names` 的测试：受信任项目加载配置时不启动任何东西；
  未受信任项目的 server 不能被路由过去的消息启动；受信任项目里的 `Note: …` 不会被路由。要通过 CLI 真实的
  路由入口（`try_acp_explicit_route`）及其配置重新加载路径来测，而不只是路由器和管理器。
