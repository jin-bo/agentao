---
status: proposal
---

# ACP 会话中的插件

**状态：** 提案。撰写于 2026-12-19。
**读者：** agentao 维护者；ACP 客户端作者；用户会在编辑器里运行 agentao 的插件作者。
**起因：** #748，在为 #737 设计 Stop hook 检查时发现（`stop-hook-turn-tool-calls.md` §2 第 3、4 点）。
**英文版：** `acp-plugins.md`。

## 1. 问题

在 `agentao --acp` 会话里，插件不起任何作用。#737 的报告人用的是 ACP，所以声明检查示例插件（#749）在那里帮不上忙。

两个原因，都在源码中核对过：

1. **ACP 默认工厂不加载插件。** 默认工厂是 `acp/session_new.py::default_agent_factory`，它调用 `embedding.build_from_environment()`。只有交互式 CLI（`cli/app.py`）和 `agentao run`（`cli/run.py`）调用 `cli/subcommands.py::_load_and_register_plugins`。在受信任的临时项目里放一个真实的 Stop 插件实际运行确认：`session/new` 和 `session/load` 上都是 0 条 hook 规则。`acp/_lifecycle.py` 会触发 `SessionStart` / `SessionEnd`，但没有规则时两者都直接返回。
2. **ACP 下工具 hook 拿不到 session id。** `session_new.py` 和 `session_load.py` 直接设置 `agent._session_id`，跳过了 `agent.tool_runner._session_id`，而 `PreToolUse` / `PostToolUse` 的 payload 读的正是后者。`Agentao._adopt_session_id` 会同时设置两者，但 ACP 没有调用它。于是 Stop hook 带的是 ACP session id，工具 hook 带的是 `None`。

issue 标题说的是 "hooks"，但第 1 个原因范围更大。`_load_and_register_plugins` 加载的是**整个**插件：skill、agent、MCP 服务器和 hook 规则。目前在 ACP 下它们一个都不加载。

## 2. 约束

- **插件要么整体加载，要么不加载。** 项目信任设计把插件视为一个整体："loading part of it would load a plugin its author did not ship"（`project-trust-gate.md` §4）。所以 ACP 加载整个插件，而不是只加载 hook 规则。
- **项目插件由项目信任决定。** 每个 ACP 会话已经有一个信任决定：`session_new.py::session_project_trust`，依据会话 `cwd`、`--trust-project PATH` 和用户的记录得出，保存在 `agent.project_trust` 上。对不受信任的项目，`PluginManager` 不加载 `.agentao/plugins/`，但仍加载用户级插件（`embedding/plugins/manager.py`）。
- **ACP 不得导入 CLI**（`tests/test_import_layering.py` 规则 1），核心代码也不得导入 CLI（规则 1）。加载器必须移出 `cli/`。
- **宿主注入的 `agent_factory` 自行决定。** ACP 服务端不为它解析 LLM 设置，也不替它做信任决定（`session_project_trust` 对它返回 `None`）。插件遵循同样的规则。
- **ACP 客户端的 MCP 服务器属于会话，优先级更高。** 它们以 `extra_mcp_servers` 传入，覆盖同名的文件配置服务器（`session_new.py`）。

## 3. 设计

### 3.1 把加载器移到 `embedding/`

新增 `agentao/embedding/plugins/register.py::register_plugins(agent, *, inline_dirs=()) -> PluginLoadReport`。函数体就是现在 `_load_and_register_plugins` 的内容，只按 §3.4 改 MCP 规则。

- 把 `PluginLoadReport` 从 `cli/session_diagnostics.py` 移到 `embedding/plugins/`，旧名字仍可从 `cli/session_diagnostics.py` 导入。
- `cli/subcommands.py::_load_and_register_plugins(agent)` 保留，变成传入 `_plugin_inline_dirs` 的一行包装。CLI 行为不变。
- `register_plugins` 是公开的，宿主可以调用（§3.5）。这需要 `CHANGELOG.md` 条目和中英文的宿主 API 文档。

### 3.2 在 ACP 默认工厂中加载插件

在 `session/new` 和 `session/load` 中，当 agent 由默认工厂构造时：

1. 构造 agent（与现在相同）。
2. 绑定 session id（§3.3）。
3. `register_plugins(agent)`，使用 `agent.project_trust`，即该会话自己的信任决定。
4. 仅 `session/load`：恢复历史（与现在相同）。
5. 通过 `session_start_publisher` 触发 `SessionStart`（与现在相同），此时能找到规则。

顺序很重要：`SessionStart` 必须能看到规则，所以加载在第 5 步之前；插件的 skill 和 agent 必须在第一轮之前注册。加载是否也必须在第 4 步恢复历史之前（恢复的历史可能提到插件 skill），在实现时对照 `cli/app.py` 中 CLI 的顺序确认。

加载失败只记日志，不让会话失败，与 CLI 一致。`PluginLoadReport` 保存在 `AcpSessionState` 上，供诊断使用。

### 3.3 所有 hook 使用同一个 session id

把两处直接的 `agent._session_id = session_id` 赋值都换成 `agent._adopt_session_id(session_id)`。它同时设置 `_session_id` 和 `tool_runner._session_id`；第二次调用或回合开始后调用会抛异常。这两种情况在此处都不会发生，所以一旦抛出就是真实的 bug，应当明确报错。

这个修复可以独立进行。它也修复了自行加载插件的宿主注入工厂的工具 hook。

### 3.4 MCP 优先级

只有当名字没被占用时，`register_plugins` 才添加插件的 MCP 服务器：既不能与文件配置的服务器同名（现有规则），现在也不能与 `agent._extra_mcp_servers` 中已有的服务器同名。在 ACP 下，这意味着客户端的会话服务器优先于同名的插件服务器，与它们优先于文件配置的规则一致。在 CLI 中，此时 `_extra_mcp_servers` 为空，因此没有变化。被跳过的名字作为警告写入报告。

### 3.5 使用自定义工厂的宿主

宿主注入的 `agent_factory` 保持现状：不加载插件。需要插件的宿主在自己的工厂里、做出信任决定之后调用 `register_plugins(agent)`。开发者指南的 ACP 和插件页面给出示例。

### 3.6 关闭插件

目前用户级插件（`~/.agentao/plugins/`）在 CLI 和 `agentao run` 中运行，在 ACP 下不运行。改动后它们也会在编辑器会话中运行。这正是目的，但也是行为变化：为终端安装的插件现在会在 IDE 会话中执行命令。

- 新增 `agentao --acp --no-plugins`，默认工厂随之跳过 §3.2 第 3 步。
- `CHANGELOG.md` 的 `[Unreleased]` 写明 ACP 会话现在会加载插件，并给出这个参数。

## 4. 不变的部分

- `agentao-v1` 与 `claude-code@profile-1`：payload 不变。ACP 下的工具事件将带上真实的 `session_id`，两种契约本来就定义了这个字段。
- CLI 与 `agentao run`：同一个加载器，同样的顺序，同样的输出。
- ACP 客户端的 MCP 服务器仍不受信任（`mcp_translate.py`，`trust: False`）。
- 子 agent 仍然没有 hook 规则（`stop-hook-turn-tool-calls.md` 的已知限制）。

## 5. 需要了解的事项

- **每个会话的开销。** 每次 `session/new` 和 `session/load` 都会重新发现插件，并重新启动每个插件 MCP 服务器。打开很多会话的编辑器每次都要付出这个开销。这与现在文件配置 MCP 服务器的按会话模式相同。
- **插件数据目录共享。** `${CLAUDE_PLUGIN_DATA}` 按插件区分，不按会话区分（`plugins/hooks/_paths.py`）。并发的 ACP 会话共用它，所以保存状态的 hook 必须按 `session_id` 区分，#749 的示例就是这样做的。插件指南需要写明这一点。
- **未加载的项目插件只记日志。** ACP 没有 CLI 那样的提示横幅。是否发送 `session/update` 通知待定（§7）。

## 6. 测试

| # | 测试 |
|---|---|
| 1 | 受信任项目下的 `session/new` 和 `session/load`：用户插件和项目插件都加载，`SessionStart` 运行插件的命令。 |
| 2 | 不受信任的项目：项目插件不加载，用户级插件加载。 |
| 3 | `--trust-project PATH` 仅在本进程内信任该根目录的项目插件。 |
| 4 | 一轮带工具调用的回合：`PreToolUse`、`PostToolUse` 和 `Stop` 带相同的 `session_id`，且等于 ACP session id。 |
| 5 | 不同项目中的两个并发会话：各自只看到自己的项目插件和自己的 session id。 |
| 6 | 宿主注入的工厂：不加载插件，除非它调用 `register_plugins`。 |
| 7 | `--no-plugins`：没有插件，也没有 hook 规则。 |
| 8 | 与 ACP 客户端服务器同名的插件 MCP 服务器：保留客户端的服务器，报告中有警告。 |
| 9 | 加载失败的插件：会话仍然启动，失败写入报告。 |
| 10 | CLI 与 `agentao run`：现有插件测试不加修改即通过。分层规则 1 仍然通过。 |
| 11 | 端到端：ACP 下的 #749 示例插件对一条没有依据的"所有测试都通过了"要求更正一次。 |

## 7. 待决问题

- **未加载项目插件的通知。** 每个会话发一条 `session/update` 通知列出它们，还是只记日志？通知对不受信任项目的用户有帮助，但各客户端对通知的呈现方式不同。
- **ACP 的 `--plugin-dir`。** CLI 的内联插件目录在 `--acp` 下不可用。现在就加这个参数，还是等有人提出需求？
