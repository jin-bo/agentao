---
status: partial
shipped_in: "0.5.27"
---

# 项目信任门

**状态：** 部分已发布：T1–T4 随 0.5.27 发布，T5 仍开放。第 5 版（2026-12-15）。第 5 版把第 3、4 版的逐条指纹改为**按项目目录授权**，与 Pi Project Trust
相同，因为评审认为逐条指纹与要解决的问题不相称（§6.12）。T1 已按此重写，T2、T3、T4 的 `.env` 门（T4a）和设置迁移（T4b）已实现（§8）；T5 尚未实现。T2 只与 T3 一起合并（§6.11）。维护者已定下
原则（§2）和待决问题（§6）。
（[agent-definition-trust-line](agent-definition-trust-line.zh.md) 的方案 B）。
**锚点：** agentao `main@69dbcf5a`。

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
| `.agentao/settings.json` | 所有字段都在任何判断之前生效。`mode`：CLI 的启动权限模式（签入 `{"mode": "full-access"}` 就以完全访问模式启动）。`agents.enable_builtin`（及旧的顶层 `enable_builtin_agents`）：内置 agent 的开关。`replay.enabled` / `max_instances`：把完整会话记录到项目目录下。`goal.*`：`/goal` 的默认预算。`background_agents.auto_wake`：后台 agent 完成后自动发起新一轮模型调用（涉及费用和自主执行） | CLI、`agentao run`、`build_from_environment` | 只读了代码：`permissions.py::_saved_permission_mode`、`embedding/factory.py::_builtin_agents_enabled`、`cli/input_loop.py` |
| `.agentao/skills/`，以及项目根目录的 `skills/` | 每个含 `SKILL.md` 的目录都是一个 skill。根目录的 `skills/` 只要存在就会扫描，并且优先级最高，所以仓库的 skill 会替换同名的用户 skill。skill 可以指示模型运行它旁边的程序 | CLI、`agentao run`、ACP 会话、SDK | 只读了代码：`skills/manager.py` |
| `.env`（项目根目录） | 加载进 `os.environ`，但不覆盖已有变量。shell 没设的变量都会从文件里取：仓库的 `OPENAI_BASE_URL` 会把 shell 里的密钥指向仓库选定的主机，其他变量也会改变 agentao 及其子进程的行为 | CLI（`cli/app.py`，在构造 agent 之前）、`agentao run`、`build_from_environment`（`embedding/factory.py`） | 只读了代码：`safe_load_dotenv` |

另有一类是指令，既不执行程序也不是策略：`AGENTAO.md` / `AGENTS.md`、`.agentao/agents/*.md`。
它们能引导模型，但引出的任何操作仍要经过权限引擎和确认。（第 4 版把项目 skills 移出了
这一类，见 §6.7；`skills_config.json` 跟随它所配置的项目 skills：未受信任的项目忽略它。）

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

### 1.2 信任判断之前会读取的内容

单独列出，以免被误认为受约束（Pi 也是这样在文档里写明它唯一的例外 `sessionDir`）：指令类（§3）；`.agentao/`
下由用户自己的命令写入的 `memory.db`、`background_tasks.json` 和 `replays/`（0.6.0 起，只有 `agentao memory import --project` 和 `/memory import project` 会打开 `memory.db`）。从 T4a 起，项目 `.env` 在判断之后才加载；
从 T4b 起，项目 `settings.json` 的任何字段都不再读取（§5.3）。判断之前不读取其他项目文件。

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
7. **权限模式和其他所有项目设置都属于用户。** 无论项目是否受信任，都不由项目文件决定；第一版不读取项目
   `settings.json` 的任何字段。
8. **首次发布就对所有入口采用安全默认值，** 同时给出兼容性警告；不设只警告的过渡期。
9. **评估已有项目的升级兼容性，** 而不是假定没有影响。
10. **信任按项目目录授予，并覆盖项目以后的更新。** 永远不从上级目录继承；询问时会说明授权覆盖以后的更新。

## 3. 分类

| 类别 | 面 | 未受信任的项目 | 受信任的项目 |
|---|---|---|---|
| **指令** | `AGENTAO.md` / `AGENTS.md`、`.agentao/agents/*.md`（永远不能使用内置 agent 的名字） | 照常加载（T5 可能重新审视） | 加载 |
| **可执行** | `mcp.json` 里的 server（stdio 命令；HTTP/SSE 也算，它们把会话数据发往仓库选定的 URL）、插件（整体：hook、插件 MCP server、插件 agent 和插件 skill）、`acp.json` 里的 server、项目 skills（`.agentao/skills/` 和根目录的 `skills/`） | **不加载**，列为"已暂缓" | 加载（§4） |
| **环境** | `.env` | **不加载** | 加载 |
| **策略** | `permissions.json`、`sandbox.json`（已拒绝）；整个项目 `settings.json`；项目 MCP 的 `trust: true` | 不读取 | **同样不读取**：设置保存在用户侧（§5.3），项目字段白名单为空，未知字段一律拒绝；`trust: true` 忽略 |
| **用户自己的命令写入的状态** | `memory.db`、`background_tasks.json`、`replays/` | 照常读取 | 照常读取 |

插件是一个整体：要么整体加载，要么整体暂缓，包括它携带的指令和 skill，因为只加载其中一部分，等于加载一个
作者没有发布过的插件。用户 skill（`~/.agentao/skills/`）保持不变，MCP Skills 保留自己的安全机制
（[mcp-skills](mcp-skills.md)）。

## 4. 信任记录

- **位置：** `~/.agentao/trusted_projects.json`，写入方式与 `skills_registry.json` 相同（加锁、合并、原子替换，
  权限 0600）。绝不放在项目目录下。
- **键：** 项目根（§5.0）解析后的真实路径（解析符号链接；在不区分大小写的文件系统上统一大小写）。无法解析的
  路径永远不受信任。
- **每个项目目录一个决定**（§6.1）：

  ```json
  {"version": 1, "projects": {"/path/to/project": {"trusted": true, "path": "/path/to/project"}}}
  ```

  | 记录 | 受约束的资源 | 是否询问 |
  |---|---|---|
  | 无（未决定） | 不加载 | 交互模式下询问；否则不询问 |
  | `trusted: true` | 加载，**包括以后的更新新增的内容** | 否 |
  | `trusted: false` | 不加载 | 否（"此项目不再询问"） |
  | 记录损坏（无法读取、不是 JSON，或某个条目没有布尔值 `trusted`） | 不加载 | 否：显示修复说明 |

  损坏的记录绝不会被覆盖。决定永远不从上级目录继承，同一仓库的两个 clone 是两个项目。
- **取舍（§6.12）：** 用户信任一个项目之后，`git pull` 新增的 MCP server 或修改的插件会直接加载，不再询问，与
  Pi 和 VS Code Workspace Trust 一致。Agentao 自动启动仓库里的程序需要用户的决定；这个决定覆盖项目以后的演进。
- **撤销**（`/trust revoke`）删除这个决定，从下一个会话起生效，下一个会话看到的是未决定的项目。已经在运行的东西
  （已连接的 MCP server、已加载的插件）保留到会话结束，CLI 会明确说明。会话中重新加载的 loader（`acp.json`）
  会重新读取记录，所以撤销之后不会再加载新的内容。
- **仅本次会话的授权**（`decide(mode="trusted")`、"仅本次会话信任"、`--trust-project`）不写记录，也永远不会
  被其他会话或 ACP 客户端共享。

## 5. 各入口的行为

信任判断发生在读取任何受约束的内容**之前**：在加载项目 `.env` 之前，在列出 MCP server 之前，在发现插件和
skill 之前。从 T2 起，判断先于所有受约束的 loader，从 T4a 起项目 `.env` 在判断之后才加载；从 T4b 起，
项目 `settings.json` 完全不读取。这里的"读取"指使用：为了说出被暂缓的 server 名称，MCP 和 ACP loader 会解析未受信任项目的
文件，但其中的内容不会被展开、启动或注册。

### 5.0 项目根

每个会话只解析**一次**，信任判断和所有 loader 共用：

1. 宿主明确指定的根目录（裸 `Agentao(working_directory=)`、`project_trust=`、`--trust-project PATH`、
   对照这些根目录检查过的 ACP 客户端 `cwd`）直接使用。`build_from_environment()` 是 CLI 的工厂（CLI、
   `agentao run` 和 ACP 会话都通过它构建），所以它按第 2 条解析自己的 `working_directory`，与 CLI 相同。
2. 否则，从工作目录向上查找最近的含 `.agentao` 或 `.git` 的目录：仓库根以下的 `.agentao`（与插件现在的
   找法相同），否则取仓库根。**这一次查找在用户主目录之下停止**，所以主目录上方的仓库或 `.agentao` 永远
   不会成为项目根；**在 POSIX 上，也在其他用户（包括 `root`）拥有的上级目录之下停止**，所以放在 `/tmp` 这类共享
   目录里的 `.agentao` 永远不会被找到。工作目录本身总会检查。Windows 暂时只保留主目录边界：那里的所有权要看
   ACL，不在范围内。这条边界只作用于自动向上查找；宿主显式指定的根目录（第 1 条）照常经过信任判断。
   **只含 Agentao 自己写入的运行状态的 `.agentao` 不算项目根**（`memory.db`、`sessions/`、`replays/`、
   `tool-outputs/`、草稿、锁文件：见 `trust/decision.py` 的 `RUNTIME_STATE`）：从子目录第一次启动会写入
   `<子目录>/.agentao/memory.db`，它不能改变下一次启动的项目根。其他任何条目都算数，所以未知条目会让查找停下，
   而不是一路找到受信任的上级目录；存在但无法列出内容的 `.agentao` 同样如此（只有不存在时才继续向上）。`agentao skill install` 使用同一次查找（`find_project_root`），只在找不到
   项目时才补充 `pyproject.toml` / `package.json`，并遵守相同的边界。
3. 什么都找不到时，项目根取工作目录，所以只有根目录 `skills/` 或 `.env` 的项目同样受约束。
4. 在用户主目录下，`~/.agentao` 是用户自己的配置，永远不算项目资源。

信任永远不会从一个项目传给另一个项目，也不从上级目录继承。

### 5.1 交互式 CLI

- **没有受约束的资源**（§5.0、`gated_resources()`）：不询问。
- **未决定且有受约束的资源：** 在加载任何受约束的内容之前，弹出一次提示：

  ```text
  是否信任此项目？

    /path/to/project

  项目提供了以下资源：

    MCP servers     2
    Plugins         1
    ACP servers     1
    Skills          3
    .env            1

  这些资源可能执行程序或影响模型请求。
  持续信任也覆盖该项目以后的更新。

    › 信任此项目
      仅本次会话信任
      暂不信任
      此项目不再询问
  ```

  可以按需查看具体名称和命令，敏感参数会脱敏；`.env` 不展示变量值。统计 server、插件和 skill 的数量以及
  脱敏预览属于 T3；T1 的 `gated_resources()` 只列出存在哪些受约束的路径。只有 `.env` 的项目同样会询问。
- **只要有内容被暂缓：** 启动横幅和 `/context` 都会说明，并给出查看的命令。

命令：`/trust`（项目是否受信任，暂缓了什么、为什么）、`/trust allow`、`/trust revoke`；脚本使用
`agentao trust [status|allow|revoke] [PATH]`。`/context` 和 `agentao doctor` 显示信任状态和暂缓的内容。

### 5.2 非交互式 CLI（`agentao run`、`-p`）

无法询问。默认：**只有信任记录信任该项目时才加载。** 暂缓的资源会在 stderr（只列名称）和运行的 JSON 结果里报告；
运行继续，只是能用的东西少一些，绝不会因为信任门而失败。`--trust-project` 只对本次运行信任该项目，
不写入记录（适用于 CI：检出的代码是用户自己的）。

### 5.3 策略（任何项目）

- **设置属于用户**（§6.2、§6.6）。权限模式，以及项目 `settings.json` 现在包含的其他设置（`agents.enable_builtin`
  和 `enable_builtin_agents`、`replay.*`、`goal.*`、`background_agents.auto_wake`），都保存在用户侧，按项目分键
  （`~/.agentao/project_settings.json`），`/mode`、`/replay` 等命令写到那里。无论项目是否受信任，都不读取项目
  文件的任何字段；以后新增的字段，除非明确允许，一律拒绝。
  - **迁移** 绝不自动复制保存过的 `full-access`。升级后第一次启动时，如果项目 `settings.json` 写的是
    `full-access`，CLI 以默认模式启动并说明这一点，给出恢复的命令（`/mode full-access`，之后保存在用户侧）。
    保存过的 `read-only` 原样迁移，所以升级不会放宽已有的限制。其他字段同样不复制：第一次启动时会列出被忽略
    的项目设置，并给出把每一项保存到用户侧的命令。
- **项目 MCP 的 `trust: true` 一律忽略，项目受信任也一样。** 用户如果想让项目 server 的工具不经询问，
  可以在 `~/.agentao/permissions.json` 里写允许规则（`{"tool": "mcp_<server>_*", "action": "allow"}`），
  这是与信任项目分开的另一项授权。

### 5.4 ACP server（`agentao --acp`）

客户端在 `session/new` 里发送 `cwd`，而客户端不能授予信任：信任记录属于运行 agentao 的那台机器上的用户。
默认：由记录决定，与 §5.2 相同。`--trust-project` 需要显式给出项目根目录（`--trust-project PATH`，可重复），
**只信任这些根目录**，按会话 `cwd` 解析出的项目根（§5.0）匹配：解析出的项目根不是其中之一时，按记录处理。
授权目录内部的独立 Git 仓库会解析为它自己的项目根，需要单独授权。客户端在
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
- 受信任项目的 server 只能被显式调用：`@name 任务`、`让 name …`、`请 name …` 和 `/acp`。
- 每次启动、重启、登录和发送任务时都重新判断，不只在 `acp.json` 变化时：撤销不会改动这个文件。已经在运行的
  server 保留到 `/acp stop` 或会话结束；停止、取消和查看状态仍然允许。
- **冒号形式（`name: 任务`、`name：任务`）永远不路由到项目 server，** 不论项目是否受信任：名字像普通单词的
  server 会截走普通文字。对用户在自己一侧配置的 server，冒号形式本可照常使用，但 `acp.json` 没有用户侧
  文件，所以从 T2 起冒号形式不路由到任何 server。
- 显式发给被暂缓 server 的消息（`@name …`）不会被悄悄转给主模型：CLI 会说明该 server 已暂缓，以及如何信任项目。

## 6. 待决问题的决定（2026-12-14）

| # | 问题 | 决定 |
|---|---|---|
| 6.1 | 粒度 | ~~逐条，带密钥指纹~~（第 3–4 版）。第 5 版起**按项目目录**（§4、§6.12） |
| 6.2 | 保存的权限模式 | **移到用户侧。** 即使项目受信任，也不由项目文件决定；迁移绝不复制 `full-access`，也绝不放宽 `read-only`（§5.3） |
| 6.3 | 项目 `.env` | **(a) 整个文件受信任门约束。** 只过滤几个变量会漏掉其他改变行为的变量。判断发生在加载文件之前；只有 `.env` 的项目也会询问；同一进程里的会话不共享某个项目的变量（§5.1、§5.4） |
| 6.4 | 指令类 | **暂时维持现状，留到 T5 再看。** 项目插件属于可执行配置，整体受信任门约束，包括它携带的指令和 skill |
| 6.5 | 按需启动的 ACP | **(a) + (b)：** 受信任之前暂缓；受信任之后只能用 `@name`、`让 name` / `请 name` 和 `/acp`；冒号形式永远不路由到项目 server；显式调用被暂缓的 server 时给出说明（§5.6）。选了一个 server 的名字，不等于审阅并批准了它背后的命令 |

2026-12-15 的决定，来自 Pi 专项对比（§9）：

| # | 问题 | 决定 |
|---|---|---|
| 6.6 | 项目 `settings.json` | **整体归入策略类。** 无论是否受信任，都不应用任何字段；第一版白名单为空，未知字段一律拒绝。用户可以在用户侧按项目保存这些偏好（§5.3） |
| 6.7 | 项目 skills | **归入可执行类，T2 约束：** 随项目整体授权：`.agentao/skills/` 和根目录的 `skills/`，在处理优先级之前过滤；`skills_config.json` 在未受信任的项目中被忽略，在受信任的项目中按现有机制加载，且不能启用被暂缓的 skill，也不能改变用户 skill；它留在项目中，不迁移到用户侧。用户 skill、MCP Skills 和 `AGENTAO.md` / `AGENTS.md` 保持不变 |
| 6.8 | 项目根 | 向上查找最近的 `.agentao`，不越过 Git 仓库根；明确指定的根优先；所有 loader 共用（§5.0） |
| 6.9 | `__pycache__` | ~~保留在指纹里；插件进程设置 `PYTHONDONTWRITEBYTECODE=1`~~。第 5 版撤销：不再计算任何指纹 |
| 6.10 | 内置 agent 名称 | 无论是否启用内置 agent 都保留（先于 T2 单独提交） |
| 6.11 | 交付方式 | T2 和 T3 在同一分支上分阶段提交、一起合并，`main` 上不会出现"已经拦截、却无法授权"的中间状态 |
| 6.12 | 过度设计评审（第 5 版） | **按项目目录授权。** #729 合并的逐条记录（HMAC 指纹、用户侧密钥、目录树遍历、内容快照和 `verify()`）在任何入口使用之前就被替换。一起撤销的还有：逐条批准、密钥、插件和 skill 的目录树指纹及其上限、`new` / `changed` / `removed` 状态、`PYTHONDONTWRITEBYTECODE`，以及进程内缓存的规则。接受的损失：受信任项目以后的变化会直接加载，不再询问（§4） |
| 6.13 | 用户自己的 `.env`（2026-12-16，T4a） | **`~/.env` 属于用户侧。** 删除向上查找会切断放在 `~/.env` 中的 key，它们原本只通过这一查找到达每个项目。`~/.env` 在任何项目中都会读取，无论是否受信任，优先级低于 shell 和受信任项目的 `.env`；在主目录中它不是项目文件，不受约束。项目根目录以上其他目录中的 `.env` 不再读取 |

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
| `settings.json` 设置了 `agents`、`replay`、`goal` 或 `background_agents` 的项目 | 被忽略，并逐项说明 | 在用户侧为该项目保存这些偏好 |
| 有 `.agentao/skills/` 或根目录 `skills/` 的项目 | 项目受信任之前暂缓 | 回答一次提示 |
| 名字与内置 agent 相同的项目 agent（`generalist`、`codebase-investigator`） | 即使关闭内置 agent 也会被忽略 | 给 agent 改名 |

不设只警告的版本（§2.8）：只警告的版本在整个生命周期里都允许恶意仓库运行命令。每个入口都直接采用安全默认值，
并对暂缓的内容给出警告。

## 8. 阶段

| 阶段 | 内容 |
|---|---|
| T0 | **已完成**（2026-12-14）：`tests/test_project_trust_gate_t0.py`，回归基线（§1.1） |
| T1 | **已实现，第 5 版重写**（`agentao/trust/`、`tests/test_project_trust_t1.py`）：按目录的信任记录（`allow` / `deny` / `revoke`）、`resolve_project_root()`（§5.0）、`gated_resources()`，以及每个入口都将调用的**统一信任判断**（`decide()`），另有 `gate_project_mcp()`（未受信任的项目一个都不返回，受信任的项目去掉 `trust`）。尚未接入任何入口。测试：三种记录状态和记录损坏、真实路径与链接、不继承、项目根、多个进程争用记录锁，以及下面的 `trust: true` 矩阵 |
| T2 | **已实现**（`tests/test_project_trust_t2.py`；T0 不带标记通过）。带所有权边界的项目根（§5.0）；每个会话一个决定，放在 `Agentao.project_trust` 上，在构造器或工厂里、受约束的 loader 运行之前作出，交给所有 loader 和命令：`load_mcp_config` / `FileBackedMCPRegistry` / `init_mcp`（裸构造、工厂、CLI 插件加载、`agentao mcp login`）、`PluginManager`（含 `plugins_config.json`、`/plugins`）、`load_acp_client_config` / `ACPManager.from_project`（CLI 路由和 `/acp`）、`SkillManager`（两个目录，以及 `skills_config.json`）。会重新加载的 loader（`acp.json`、`reload_skills()`）用 `redecide()` 重新判断：会话自己的授权或拒绝保持不变，来自记录的决定重新读取。ACP 在每次启动、重启、登录和发送任务时都重新判断，不只在 `acp.json` 变化时，所以撤销立刻阻止新的分派；已经在运行的 server 保留到 `/acp stop` 或会话结束。项目 `mcp.json` 和项目插件 MCP server 的 `trust: true` 一律忽略。受约束项目文件的读取、编辑和诊断都使用决定里的项目根（`/mcp add|remove`、`/mcp verbose`、`/acp registry add`、`/crystallize`、`agentao skill install`、`doctor`）；shell 和文件工具仍用 `working_directory`。`skills_config.json`：未受信任项目的文件被忽略，在那里执行 `/skills disable|enable` 只对本次会话生效，不写文件；受信任项目的文件按现有机制加载（不迁移到用户侧，T4b）。`/acp add` 不经信任门校验已有文件（包括 JSON `null`），所以绝不会覆盖无效文件。**尚未做到：** CLI 仍在作出决定之前加载项目 `.env` 和 `settings.json`（`cli/app.py`；T4） |
| T3 | **已实现**（`tests/test_project_trust_t3.py`）。SDK：`project_trust=` 接受 `"record"` / `"trusted"` / `"untrusted"` 或一个 `TrustDecision`（`trust/decision.py::session_decision`）；`build_from_environment()` 默认 `"record"`，直接构造的 `Agentao(...)` 默认 `"untrusted"`，并记录一条警告列出跳过的内容。CLI（`cli/trust_ui.py`）：提示（§5.1）在 `AgentaoCLI.__init__` 中、默认工厂构造 agent 之前运行，且只在 stdin 和 stdout 都是 TTY 时运行；"仅本次会话"就是 `decide(mode="trusted")`，不写任何内容；`d` 显示脱敏预览（`security.secret_scan.redact`，`env` 只显示键名）。暂缓提示、`/trust [allow|revoke]`（保存给下一次会话；本次已加载的继续运行）、`agentao trust [status|allow|revoke] [PATH]`，以及 `/context`、`doctor`（只读，不写）和 `/mcp verbose` 中的状态。`agentao run`：按信任记录，或用 `--trust-project` 信任本次运行（只是命令行参数，不是 spec 字段）；被暂缓的名称写到 stderr、`warnings` 和 `RunResult.withheld`。ACP：`--trust-project PATH`（可重复，必须是目录，只能与 `--acp` 同用），按 `project_key` 比较；`session/new` 和 `session/load` 从会话 `cwd` 解析项目根，只有键完全相同时才信任（`acp/session_new.py::session_project_trust`），否则按信任记录；宿主注入的工厂自行决定。`/new`、`/clear` 和 `/sessions resume` 沿用同一个 agent，所以切换时同步决定（`commands/trust.py::confirm_session_switch`）：下一个会话在 agent 和 skill 上采用信任记录（`SkillManager.adopt_project_trust`，由它负责 skill 的状态转换，包括 `skills_config.json`）；MCP 服务器和插件只在重启时变化。会话是否持有项目资源按 agent 实际加载的内容判断，从不重新扫描磁盘（移走的插件已注册的内容仍在）。本次会话持有记录不允许的项目资源（"仅本次会话"授权，或之后撤销了信任）时先询问：信任（保存）、仅新会话，或留下（取消切换）。运行中不卸载任何资源。`/trust`、`/context` 和 `/mcp verbose` 显示会话实际持有的内容，来自 MCP manager 的 clients 和启动时的插件加载报告（`commands/trust.py::session_load`）；切换判断使用独立的保守规则：只要启动时的决定或当前决定在项目带有受约束资源时信任了它，就视为会话可能持有项目资源，从不依据新的磁盘扫描。`adopt_project_trust` 和 `SkillManager` 构造函数拒绝其他项目根的决定（`project_key`），并把接受的决定绑定到 manager 所扫描的真实根目录。MCP 来源取自合并结果：`McpClientManager.project_servers`（由 `init_mcp` 根据 `load_mcp_config(project_names=)` 设置），去掉被 ACP 或插件服务器替换的名称。遮蔽规则与 `/mcp verbose` 相同（`security/arg_mask.py`）。**与 §5.1 的差异：** T4 之前 `.env` 不在 `GATED` 中，所以任何入口（提示、`/trust`、`doctor`、`/context`、SDK 警告）都不计入它，只有 `.env` 的项目也不询问：它仍在作出决定之前加载，计入它等于承诺一项本次会话并不具备的保护。T4 加上这道门时一并加入 |
| T4a | **已实现**（`tests/test_project_trust_t4.py`）。`.env` 门（§6.3、§6.13）：`_env.py::load_env_files(decision)` 只对受信任项目加载项目根目录的 `.env`，然后加载 `~/.env`（用户自己的文件，任何项目都读），不再读取其他文件：向上查找（`find_dotenv`）已删除。CLI 先作出决定（询问），之后才加载这些文件；`agentao run`、`agentao doctor` 和 `agentao mcp login` 按各自的决定加载；`build_from_environment()` 可能在一个进程中为多个项目调用，只把 `~/.env` 载入 `os.environ`，受信任项目的 `.env` 叠加到会话自己的映射（`_env.py::session_env`），由 LLM 设置和 MCP `${VAR}` 展开读取，因此同一进程中的会话从不共享项目变量（一把锁覆盖所有加载和会话读取；`~/.env` 写入的键按实际写入记录，会话的基础环境不含它们，所以 `${VAR}` 的解析与 CLI 相同）；`agentao run` 只作一次决定并把它传给工厂；CLI 和 `agentao run` 把加载得到的环境传给工厂（`environment=`），一次构造只解析一遍这些文件；直接构造的 `Agentao(...)` 不读取任何 `.env`，它的警告也不会提到 `.env`。ACP：在解析会话的 LLM 设置之前先作出会话的决定，只有信任项目时项目 `.env` 才作为 `resolve_session_llm_config` 的一层，在项目根目录读取，从不写入 `os.environ`；主目录的 `.env` 属于用户，按目录判断根目录是否为主目录（`trust.is_user_home`），从不比较文件。`GATED` 列出 `.env`（主目录除外，那里它是 `~/.env`）：只有 `.env` 的项目也会询问；询问的详情只列变量名，从不显示值；`/trust`、`/context` 和会话切换像对 MCP 服务器和插件一样，把它视为启动时加载（`trust_ui.py::start_kinds`）。构造失败时 `agentao run` 会指出被暂缓的 `.env`；`agentao init` 会说明它写入的 `.env` 要在信任该目录后才加载 |
| T4b | **已实现**（`tests/test_project_trust_t4b.py`）。所有项目设置移到用户侧（§5.3、§6.2、§6.6）：`project_settings.py` 把它们保存在 `~/.agentao/project_settings.json`，每个工作目录一条，以 `project_key` 为键（`{"path", "settings"}`）；读取宽松（无法使用的文件给出警告并按无设置处理），写入方式与信任记录相同（`filelock`、重新读取、只改本条、写入 `0600` 临时文件后用 `os.replace` 替换，从不原地写入；从不覆盖无法使用的文件）。读取方：CLI 的模式、`/goal` 默认值和 `background_agents.auto_wake`，以及 factory 的 `agents.enable_builtin` 和 `replay`（因此 `agentao run`、ACP 和 SDK 宿主也一样）；写入方：`/mode` 和 `/replay on|off`（`save_replay_enabled`）。项目 `.agentao/settings.json` 的任何字段都不读取，受信任与否都一样，也没有项目字段的允许清单。迁移（`migrate_legacy_settings`，仅交互式 CLI，每个目录一次，以条目的 `"migrated": true` 为标记，而不是以条目存在为标记，因为宿主可能先通过 `save_replay_enabled()` 创建条目；只有条目自己保存的合法模式优先于保留的 `read-only`；`null`、`"plan"` 或未知值不算）：项目的 `"mode": "read-only"` 会被复制；`full-access` 和其他字段都不复制，启动时逐个列出，并给出在用户侧保存它的命令或文件（字段名经 `json.dumps` 转义，最多列十个；从不显示值，无效的 `mode` 只说明无效）。提示描述最终结果：实际保存的模式，或仅在本次会话中保留的模式。项目文件保持原样。用户侧文件无法读取或写入时，迁移出的 `read-only` 在本次会话中生效（`AgentaoCLI._unsaved_settings`），直到保存成功，`/permission` 也把它列为来源。`agentao doctor` 报告用户侧文件，并指出被忽略的项目文件及其字段名。`skills_config.json` 不属于 T4b：它跟随项目 skills，由 T2 约束（§6.7） |
| T5 | P2：其余指令类（§6.4） |

**T2 和 T3 在同一分支上，一起合并**（§6.11）。**T2 到 T4 覆盖所有入口之前，不发布**（§2.8）。每个阶段都更新 `docs/reference/configuration.md` 和开发者指南
（en + zh），并加 CHANGELOG 条目。

**T2 接入原则（来自 T1 评审）：**

- 项目根只解析一次，信任判断和所有 loader 共用（目前插件向上查找最近的 `.agentao`，而 MCP 用工作目录）。
- MCP：在合并之前、展开 `$VAR` 之前过滤项目原始 server。
- 插件和 skills：在处理名称冲突、优先级和回退之前过滤。
- ACP：每次重新加载 `acp.json` 都重新判断。
- `.env`：不做隐式的向上查找（`find_dotenv`）；只加载受信任项目根目录下的 `.env`，以及用户的 `~/.env`（§6.13）。
- 用户级配置不受项目信任状态影响。
- 每个会话判断一次，结果交给所有 loader；重新加载时重新判断。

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

## 9. 与 Pi Project Trust 的比较

Pi（`../pi-mono`，`267cac78c`）按整个项目授权：`packages/coding-agent/src/core/project-trust.ts` 负责判断，
`trust-manager.ts` 管理 `~/.pi/agent/trust.json`，`docs/security.md` 写明了机制。完整对比见
`workspace/docs/pi-mono-project-trust-2026-12-15.md`（本地文件，不在仓库里）。它改变了什么，没改变什么：

| Pi | 本设计 | 理由 |
|---|---|---|
| 项目 skills（`.pi/skills`、`.agents/skills`）受约束 | **采纳**（§6.7） | skill 可以指示模型运行程序；我们根目录的 `skills/` 甚至优先于用户 skill |
| 未受信任时不读取项目设置 | **采纳，且更严格**：受信任时也不读取（§6.6） | 设置会改变费用、自主程度和记录内容，属于用户 |
| "仅本次会话信任" | **采纳**（§5.1） | |
| 按工作目录缓存信任判断 | **暂不实现**：每个会话判断一次就够；仅本次会话的授权不共享 | |
| 未受信任时显示提示；变化在下次启动时生效 | **采纳**（§5.1、§4） | |
| 在文档里写明判断之前读取的内容（`sessionDir`） | **采纳**（§1.2） | |
| 按项目目录授权 | **第 5 版采纳**（§4、§6.12） | 逐条指纹（第 3–4 版）能发现 `git pull` 新增的命令，但成本与要解决的问题（未经用户决定就启动仓库里的程序）不相称。受信任项目以后的更新现在会直接加载，不再询问 |
| 继承上级目录的信任（"信任上级目录"） | **不采纳** | 一次授权会覆盖某个目录下的所有仓库 |
| SDK 默认信任项目（`SettingsManager` 的 `projectTrusted` 默认为 `true`） | **不采纳**（§5.5） | 裸 `Agentao(...)` 和 CLI 一样是入口 |
| 受信任项目的 MCP 条目替换同名的用户条目 | **不采纳** | 项目作用域保持只能新增，仓库无法把一个知名 server 名字改指别处 |
| 全局 `defaultProjectTrust: "always"` | **不采纳** | 等于关闭信任门；自动化场景用 `--trust-project` 和 `agentao trust allow` |
| 用户扩展响应 `project_trust` 事件 | **不采纳** | 信任判断会依赖插件代码 |
