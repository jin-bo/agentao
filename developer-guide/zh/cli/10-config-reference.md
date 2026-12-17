# 10. 配置文件参考

这是一个 CLI 视角的**索引**页 — CLI 会读的所有配置文件都在这。每个文件的 schema 详情都在 [`docs/reference/configuration.zh.md`](https://github.com/jin-bo/agentao/blob/main/docs/reference/configuration.zh.md) 里，下表每行直接链到那边对应章节。

## 配置面总览

| 文件 | 项目路径 | 用户全局路径 | 谁在读 | Schema 参考 |
|---|---|---|---|---|
| **LLM 凭证** | 项目 `.env`（仅限受信任项目）、`~/.env` | shell env | `/model` `/provider` `/temperature` | [§2](https://github.com/jin-bo/agentao/blob/main/docs/reference/configuration.zh.md#2-env--llm-provider-配置) |
| **项目设置** | —*（不读取项目的 `.agentao/settings.json`）* | `~/.agentao/project_settings.json`，每个项目一条 | `/mode` 持久化、`/replay on/off` | [§3](https://github.com/jin-bo/agentao/blob/main/docs/reference/configuration.zh.md#3-项目设置--agentaoproject_settingsjson)、[下文](#project-settings) |
| **权限规则** | — *（项目文件被忽略）* | `~/.agentao/permissions.json` | `/mode` `/permission`、工具确认 UI | [§4](https://github.com/jin-bo/agentao/blob/main/docs/reference/configuration.zh.md#4-permissionsjson--工具权限规则) |
| **Shell 沙箱** | — *（项目文件被忽略）* | `~/.agentao/sandbox.json` | `/sandbox` | [Part 6.2](/zh/part-6/2-shell-sandbox) |
| **MCP 服务器** | `.agentao/mcp.json` | `~/.agentao/mcp.json` | `/mcp` | [§5](https://github.com/jin-bo/agentao/blob/main/docs/reference/configuration.zh.md#5-mcpjson--mcp-服务器注册表) |
| **ACP 服务器** | `.agentao/acp.json` | — | `/acp` | [§6](https://github.com/jin-bo/agentao/blob/main/docs/reference/configuration.zh.md#6-acpjson--acp-子代理注册表) |
| **Skill 启停** | `.agentao/skills_config.json` | — | `/skills enable` `/skills disable` `/skills manage` | [§7](https://github.com/jin-bo/agentao/blob/main/docs/reference/configuration.zh.md#7-skills_configjson--每个项目的-skill-启停) |
| **项目说明** | `AGENTAO.md`（cwd），否则 `AGENTS.md` | — | 每轮的系统提示 | [§8](https://github.com/jin-bo/agentao/blob/main/docs/reference/configuration.zh.md#8-agentaomd--项目说明) |
| **记忆库** | `.agentao/memory.db` | `~/.agentao/memory.db` | `/memory`、`save_memory` 工具 | [§9](https://github.com/jin-bo/agentao/blob/main/docs/reference/configuration.zh.md#9-memorydb--持久化记忆库) |
| **项目信任** | — *（永远不在项目下）* | `~/.agentao/trusted_projects.json` | 项目 MCP、插件、ACP、skill | [项目信任](#project-trust) |

## "改 X 改哪" 速查表

| 想改的 | 改这里 |
|---|---|
| 默认模型 / API key | `.env`（`OPENAI_API_KEY`、`OPENAI_MODEL`、`OPENAI_BASE_URL`） |
| 加第二个 provider | `.env`（`GEMINI_API_KEY` 等 — 见[第 2 章](./2-models-providers)） |
| 默认温度 | `.env`（`LLM_TEMPERATURE`） |
| 新会话默认权限模式 | 在该项目中运行 `/mode`（保存在 `~/.agentao/project_settings.json` → `mode`，见 [§3](https://github.com/jin-bo/agentao/blob/main/docs/reference/configuration.zh.md#3-项目设置--agentaoproject_settingsjson)） |
| 加放行 / 拒绝的 shell 命令 | `~/.agentao/permissions.json` |
| 加放行 / 拒绝的 web 域名 | `~/.agentao/permissions.json` |
| Windows 上改用 PowerShell 而不是 cmd | `~/.agentao/permissions.json` → `shell` |
| 默认沙箱 profile（macOS） | `~/.agentao/sandbox.json` → `default_profile` |
| 默认上下文窗口大小 | 环境变量 `AGENTAO_CONTEXT_TOKENS` |
| 默认是否录 replay | 在该项目中运行 `/replay on` / `/replay off`（`~/.agentao/project_settings.json` → `replay.enabled`） |
| Replay 保留实例上限 | `~/.agentao/project_settings.json` → 该项目的 `replay.max_instances` |
| 加 MCP 服务器 | `.agentao/mcp.json`（或 `/mcp add` — 写到同一文件） |
| 加 ACP 服务器 | `.agentao/acp.json` |
| 全局禁用某个有问题的 skill | `.agentao/skills_config.json`（或 `/skills disable <name>` — 同一文件） |
| 项目级、agent 永远要遵守的事 | `AGENTAO.md`（或从 [`examples/personas/`](https://github.com/jin-bo/agentao/tree/main/examples/personas) 拷一个） |

## 运行时改动 vs. 配置文件

部分 slash 命令的改动是**会话级**的，不会写到磁盘：

| Slash 命令 | 是否持久化 | 持久化到哪 |
|---|---|---|
| `/model <name>` | 否 | —（用 `.env` 里 `OPENAI_MODEL` 设默认） |
| `/provider <name>` | 否 | —（设 provider env 三元组） |
| `/temperature <n>` | 否 | `.env`（`LLM_TEMPERATURE`） |
| `/mode <mode>` | **是** | `~/.agentao/project_settings.json`（该项目的 `mode`） |
| `/context limit <n>` | 否 | —（仅当前进程；重启后读 `AGENTAO_CONTEXT_TOKENS`） |
| `/sandbox profile <name>` | 否 | —（要持久化，改 `~/.agentao/sandbox.json`） |
| `/replay on` / `/replay off` | **是** | `~/.agentao/project_settings.json`（该项目的 `replay.enabled`） |
| `/skills disable <name>` / `/skills enable <name>` / `/skills manage` | **是** | `.agentao/skills_config.json` |
| `/skills activate` / `/skills deactivate` | 否 | — |
| `/mcp add` / `/mcp remove` | **是** | `.agentao/mcp.json`（项目） |
| `/memory delete` / `/memory clear` | **是** | `memory.db`（软删） |

绝大多数"感觉是临时的"命令就是设计成临时的。要让设置跨会话保留，去改文件。

## 优先级速读

三件事记住：

1. **Permissions 仅用户级**。项目级 `permissions.json` 一旦生效，clone 进来的任何 repo 都能覆盖你的安全策略，所以 loader **忽略**它（带 warning）。改个人规则就改 `~/.agentao/permissions.json`。
2. **MCP 合并，但项目级仅可新增**。项目级条目能声明*新的* server name，不能把用户级定义的 `github` 重定向到不同 transport。同名冲突会跳过项目项 + warning。
3. **Memory 按作用域独立**。Project DB 和 user DB 都注入 prompt，project 不覆盖 user。用 `/memory user` 和 `/memory project` 分别看。

完整优先级规则见 [`docs/reference/configuration.zh.md` §1](https://github.com/jin-bo/agentao/blob/main/docs/reference/configuration.zh.md#1-配置面总览)。

## 项目信任 {#project-trust}

仓库可以带上会在你机器上启动程序的配置：MCP 服务器、插件（hook、插件 MCP 服务器）、ACP 服务器和 skill。只有**你**信任了这个项目，Agentao 才会加载项目里的这些配置。指令文件（`AGENTAO.md`、`AGENTS.md`）和项目 agent 照常加载。

| 项目里受约束的内容 | 未受信任的项目 |
|---|---|
| `.agentao/mcp.json` | 服务器被暂缓，名称记在 `agentao.log` 里 |
| `.agentao/plugins/`、`.agentao/plugins_config.json` | 插件被暂缓；不能替换或重新启用你自己的插件 |
| `.agentao/acp.json` | 服务器不会被列出、路由或启动 |
| `.agentao/skills/`、`skills/` | skill 被暂缓；不能替换你自己的 skill |
| `.agentao/skills_config.json` | 忽略；不能禁用你自己的 skill |

- **按项目目录决定，决定权在你。** 决定保存在 `~/.agentao/trusted_projects.json`，永远不放在项目目录下。信任一个项目也覆盖它以后的更新（`git pull` 新增的服务器会直接加载）。信任永远不从上级目录继承。
- **项目根**是从启动 Agentao 的目录向上找到的最近一个含 `.agentao` 或 `.git` 的目录。只含 Agentao 自己写入内容（`memory.db`、`sessions/`、0.5.27 之前 `/mode` 和 `/replay` 写入的 `settings.json` 等）的 `.agentao` 不算。查找在你的主目录之下停止；在 Linux 和 macOS 上，也在其他用户拥有的目录之下停止。
- **项目的 `"trust": true` 一律忽略**，无论在它的 `mcp.json` 里，还是在项目插件的 MCP server 上。 想让某个项目服务器的工具免确认，请在 `~/.agentao/permissions.json` 里写一条 allow 规则。
- **你自己的配置不受影响**：`~/.agentao/mcp.json`、`~/.agentao/plugins/`、`~/.agentao/skills/`。

### 如何决定 {#deciding}

**启动时。** 在终端里于一个你尚未决定、且带有受约束内容的项目中启动 `agentao` 时，Agentao 会在加载其中任何一项之前先询问：

```
Trust this project?

  /home/me/src/repo

It provides:

  MCP servers    1
  Skills         2

These can run programs or change model requests.
Trusting the project also covers its later updates.

  1) Trust this project
  2) Trust for this session only
  3) Not now
  4) Never ask for this project
  d) Show what it provides
```

| 选择 | 本次会话 | 保存的决定 |
|---|---|---|
| `1` 信任 | 加载 | 受信任 |
| `2` 仅本次会话 | 加载 | 不保存；下次启动再问 |
| `3` 暂不（回车、Ctrl-D、Ctrl-C 同此） | 暂缓 | 不保存；下次启动再问 |
| `4` 永不 | 暂缓 | 已拒绝；不再询问 |

`d` 列出服务器的命令与参数、插件和 skill 的名称。看起来像密钥的值会被遮蔽，`env` 只显示键名。没有终端时（管道、CI）不会询问，以已保存的决定为准。项目被暂缓时，欢迎界面会说明暂缓了什么，并提示 `/trust`。

**会话中。** `/trust allow` 和 `/trust revoke` 保存一个决定，**从下一次会话起**生效。`/trust` 显示已保存的决定、本次会话的决定，以及每类资源在本次会话中的实际状态，因为它们的加载时机不同：MCP 服务器和插件在 agentao 启动时加载（变化需要重启），skill 在每次 `/skills reload` 时加载，ACP 服务器在每次使用时判断。只有当某个名称下运行的服务器确实来自项目的 `mcp.json` 时，该项目 MCP 服务器才算已加载：用户级同名服务器在合并中优先，项目条目显示为已忽略，而不是等待重启。启动时已加载、之后从项目中移除的服务器显示为仍在运行。`/context` 用一行概括，`agentao doctor` 显示已保存的状态，`/mcp verbose` 列出本次 agentao 未加载的项目服务器及原因（未受信任，或在启动后才受信任、需要重启）。

**切换会话。** `/new`、`/clear` 和 `/sessions resume` 沿用正在运行的 agentao，所以下一个会话采用已保存的决定：

| 本次会话持有项目资源 | 已保存的决定允许 | 切换时 |
|---|---|---|
| 是 | 是 | 直接切换 |
| 是（"仅本次会话"授权，或之后撤销了信任） | 否 | 询问：信任（保存）、仅新会话，或留在本次会话（取消切换；需要不带这些资源的会话请重启） |
| 否 | 否 | 直接切换 |
| 否 | 是（之后执行了 `/trust allow`） | 直接切换；skill 和 ACP 服务器立即跟上，MCP 服务器和插件需重启（会提示） |

**在 shell 中。**

```bash
agentao trust [status] [PATH]   # 包含 PATH 的项目的决定（默认：.）
agentao trust allow [PATH]
agentao trust revoke [PATH]     # 恢复为未决定：下次启动时再问
                                # （项目目录已删除或移动时同样可用）
```

项目的 `.env` 也在这个决定之内：只有受信任的项目才会加载它，并且在询问之后才加载；只有 `.env` 的项目同样会询问。询问时的详情只列出变量名（便于发现指向别处的 `OPENAI_BASE_URL`），从不显示值。你自己的 `~/.env` 在任何项目中都会加载，优先级低于项目的 `.env`；项目以上的其他 `.env` 都不会被读取，所以放在上层目录里的 key 请移到 `~/.env` 或 shell 环境中。在你的主目录下，`~/.agentao/` 和 `~/.env` 是你自己的配置，从不算作项目的内容。无法读取 `~/.agentao/trusted_projects.json` 时，`agentao trust status` 以 `1` 退出。

**不询问的场合。** `agentao run` 按已保存的决定执行，从不询问；它在 stderr 和 JSON 的 `withheld` 字段中列出被暂缓的内容，然后照常运行。`agentao run --trust-project` 只对这一次运行信任项目，不保存任何内容；spec 文件不能授予信任。ACP 服务器只信任启动它的一方指定的根目录：`agentao --acp --stdio --trust-project PATH`（可重复）。会话的 `cwd` 解析出的项目根恰好是其中之一时，该会话受信任；其他会话按已保存的决定执行。客户端发送的任何内容都不能授予信任。

Schema 与行为：[`docs/reference/configuration.zh.md` §12](https://github.com/jin-bo/agentao/blob/main/docs/reference/configuration.zh.md#12-项目信任--trusted_projectsjson)。设计：[`docs/design/project-trust-gate.zh.md`](https://github.com/jin-bo/agentao/blob/main/docs/design/project-trust-gate.zh.md)。

## 项目设置 {#project-settings}

权限模式和其他按项目的设置（`agents.enable_builtin`、`replay`、`goal`、`background_agents.auto_wake`）**属于你**。它们保存在 `~/.agentao/project_settings.json`，每个项目目录一条，从不在仓库里。`/mode` 和 `/replay on|off` 写入这里，其余的直接编辑该文件（每条都带有 `path`，便于找到你的项目）。项目自己的 `.agentao/settings.json` **不会被读取**，受信任与否都一样：否则提交进仓库的 `{"mode": "full-access"}` 会让你以完全访问模式启动。

**升级。** 在仍有 `.agentao/settings.json` 的项目中第一次启动 CLI 时，Agentao 只保留 `"mode": "read-only"`（保存在你这一侧，所以升级不会放宽已有的限制）。`"full-access"` 不会被复制：会话以 `workspace-write` 启动，运行 `/mode full-access` 即可保存在你这一侧。其他字段都列为已忽略，并说明如何保存。这条提示只出现一次；项目文件保持原样，`agentao doctor` 会指出它被忽略。

## `AGENTAO.md` Persona Gallery

不想从空白开始写 `AGENTAO.md`，本仓在 [`examples/personas/`](https://github.com/jin-bo/agentao/tree/main/examples/personas) 下带了一个小型 persona gallery。每个 persona 就是一份 `AGENTAO.md`，拷进你的项目根目录即可。

| Persona | 风格 | 适合 |
|---|---|---|
| [`daily-driver/`](https://github.com/jin-bo/agentao/blob/main/examples/personas/daily-driver/AGENTAO.md) | 证据优先、隐私意识、工作目录井然有序 | 日常研究 / 编码助手 |
| [`kawaii-buddy/`](https://github.com/jin-bo/agentao/blob/main/examples/personas/kawaii-buddy/AGENTAO.md) | 可爱、中英混杂闲聊、关心你心情 | 情绪价值口袋助手 |

```bash
# 选一个，拷到你启动 agentao 的项目根
cp examples/personas/daily-driver/AGENTAO.md /path/to/your/project/AGENTAO.md
```

`AGENTAO.md` 每轮都会重新组进系统提示 — 改完下一条消息生效，不必重启。Gallery 当起点用，不是契约；放心改写。

## 内部状态文件

`.agentao/` 下存在但**不要**手动编辑的文件：

| 路径 | 用途 |
|---|---|
| `.agentao/background_tasks.json` | 子 agent 状态；内存里有镜像。之前对话和之前运行的已结束记录最多保留 50 条 |
| `.agentao/replay/*.jsonl` | Replay 录制 |
| `.agentao/sessions/` | 单次会话产物 |
| `.agentao/plan.md`、`.agentao/plan-history/` | Plan 模式状态 |
| `.agentao/tool-outputs/` | 工具输出缓存，位于会话工作目录下；超过 7 天的文件会被清理。落盘前会做密钥扫描——形似凭据的字符串以 `[REDACTED:<kind>]` 存储。会话文件与 `background_tasks.json` 则**有意不扫描**（它们在恢复会话时会回灌进对话） |

CLI 跑着的时候改它们会让状态对不上。非要改，先停 CLI。

## 校验你的配置

两个非交互命令可以在不启动 agent 的前提下检查上表中的所有文件：

```bash
agentao config validate      # 只看配置文件（.env / settings / permissions / mcp / replay / memory）
agentao config validate --json

agentao doctor               # 额外覆盖插件诊断、ACP schema、可选依赖探测
agentao doctor --json
```

可以放进 CI、`make check` 目标，或刚改完上表里某个文件后跑一下。Error（JSON 损坏、MCP 单条非 object、`LLM_TEMPERATURE` 解析失败等）退出 **1**；warning（fresh clone 少 API key、user/project MCP 同名碰撞）保持退出 **0** 以免 CI 误绊。完整说明见[第 12 章](./12-non-interactive#agentao-doctor-——-健康快照)。

## 接下来读什么

| 想做的事 | 读 |
|---|---|
| 上面任意文件的完整 schema | [`docs/reference/configuration.zh.md`](https://github.com/jin-bo/agentao/blob/main/docs/reference/configuration.zh.md) |
| 在 CI 中校验配置文件 | [12. 非交互入口 → `agentao config validate`](./12-non-interactive#agentao-config-validate-——-显式配置校验) |
| 有意识地改默认权限规则 | [Part 5.4 · 权限引擎](/zh/part-5/4-permissions) |
| 给项目写一份 `AGENTAO.md` | [Part 5.6 · 系统提示定制](/zh/part-5/6-system-prompt) |

---

::: info 这一章在体系里的位置
嵌入式宿主加载这些文件的方式完全相同。`.env` 变成构造器 kwargs（你也可以直接传），`permissions.json` 由同一个 `PermissionEngine` 消费，`mcp.json` / `acp.json` 由同一个 manager 处理。"宿主以代码方式配" 与 "用户改文件" 之间的边界由你的应用自己决定。
:::

::: tip 真相源头
Schema：[`docs/reference/configuration.md`](https://github.com/jin-bo/agentao/blob/main/docs/reference/configuration.md)（英文）· [`docs/reference/configuration.zh.md`](https://github.com/jin-bo/agentao/blob/main/docs/reference/configuration.zh.md)（中文）。Loader：见上表中的链接。Schema 文件是字段名和默认值的唯一权威，本索引只告诉你该看哪一行。
:::
