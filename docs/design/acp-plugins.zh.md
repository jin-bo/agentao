---
status: proposal
---

# ACP 会话中的插件

**状态：** 提案。撰写于 2026-12-19，同日根据 #755 的评审修订。已在 `feat/748-acp-plugins` 上为 #748 实现，尚未发布；随版本发布改为 `shipped`。MCP 两次启动（§5）仍待处理。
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

- **插件要么整体加载，要么不加载。** 项目信任设计把插件视为一个整体："loading part of it would load a plugin its author did not ship"（`project-trust-gate.md` §3）。所以 ACP 加载整个插件，而不是只加载 hook 规则。
- **项目插件由项目信任决定。** 每个 ACP 会话已经有一个信任决定：`session_new.py::session_project_trust`，依据会话 `cwd`、`--trust-project PATH` 和用户的记录得出，保存在 `agent.project_trust` 上。对不受信任的项目，`PluginManager` 不加载 `.agentao/plugins/`，但仍加载用户级插件（`embedding/plugins/manager.py`）。
- **ACP 不得导入 CLI**（`tests/test_import_layering.py` 规则 1），核心代码也不得导入 CLI（规则 1）。加载器必须移出 `cli/`。
- **宿主注入的 `agent_factory` 自行决定。** ACP 服务端不为它解析 LLM 设置，也不替它做信任决定（`session_project_trust` 对它返回 `None`）。插件遵循同样的规则。
- **ACP 客户端的 MCP 服务器属于会话，优先级更高。** 它们以 `extra_mcp_servers` 传入，覆盖同名的文件配置服务器（`session_new.py`）。
- **宿主构造的 MCP 来源归宿主所有。** `Agentao(mcp_registry=)` 取代读文件，`Agentao(mcp_manager=)` 取代整个 manager（`tooling/mcp_tools.py::init_mcp`、`agent.py::_reinit_mcp`）。现在的加载器两者都不看：它用 `load_mcp_config` 作为冲突判断的基准。CLI 两者都不注入，所以无害，但作为公开函数就不行。

## 3. 设计

### 3.1 把加载器移到 `embedding/`

新增 `agentao/embedding/plugins/register.py::register_plugins(agent, *, inline_dirs=()) -> PluginLoadReport`。函数体就是现在 `_load_and_register_plugins` 的内容，只按 §3.4 改 MCP 规则。

- 把 `PluginLoadReport` 从 `cli/session_diagnostics.py` 移到 `embedding/plugins/`，旧名字仍可从 `cli/session_diagnostics.py` 导入。新增一个字段 `mcp_errors: list[PluginLoadError]`，记录现在的加载器只写日志的 MCP 合并错误（§3.4）。
- `cli/subcommands.py::_load_and_register_plugins(agent)` 保留，变成传入 `_plugin_inline_dirs` 的一行包装。CLI 行为不变。
- `register_plugins` 是公开的，宿主可以调用（§3.5）。这需要 `CHANGELOG.md` 条目和中英文的宿主 API 文档。

### 3.2 在 ACP 默认工厂中加载插件

在 `session/new` 和 `session/load` 中，当 agent 由默认工厂构造时：

1. 构造 agent（与现在相同）。
2. 绑定 session id（§3.3）。
3. `register_plugins(agent, inline_dirs=...)`（§3.6），使用 `agent.project_trust`，即该会话自己的信任决定。
4. 仅 `session/load`：灌入历史，然后 `restore_agent_skills`（与现在相同）。
5. 通过 `session_start_publisher` 触发 `SessionStart`（与现在相同），此时能找到规则。

**第 3 步在第 4 步之前。** `session_load.py::_instantiate_loaded_session` 灌入历史后紧接着调用 `restore_agent_skills`。保存的会话可能有已激活的插件 skill，插件没注册就找不到它。CLI 的顺序相同：`cli/app.py` 在启动时加载插件，早于任何 `/sessions resume`。加载放在 `_instantiate_loaded_session` 里、绑定 session id 之后，这样 `session/load` 和启动时恢复（`session/new` → `resume_session_on_new`）共用同一处。第 3 步也在第 5 步之前，所以 `SessionStart` 能看到规则，插件的 skill 和 agent 在第一轮之前注册。

不会让 hook 丢失的单个插件失败不让会话失败。发现错误、MCP 同名冲突，以及不带 hook 的插件中无法解析或注册的 skill 或 agent，都在 `register_plugins` 内部捕获并写入报告。有两种插件失败改为在注册任何东西之前抛出 `PluginFailClosedError`：hooks 文件整体失败（#760），以及带 hook 的插件中有 skill 或 agent 无法加载（#761）。继续运行会让插件在缺少自身 hook 的情况下运行，其中可能有起防护作用的 hook。这个异常和其他逃出加载器的异常一样，**让会话失败**（fail closed）：处理函数关闭 agent，不注册会话，与交互式 CLI 无法启动（`cli/app.py`）、`agentao run` 以 `1` 退出（#757）一致。`PluginLoadReport` 保存在 `AcpSessionState` 上，供诊断使用。

### 3.3 所有 hook 使用同一个 session id

把两处直接的 `agent._session_id = session_id` 赋值都换成 `acp/` 中的一个辅助函数：

- 若 `callable(getattr(agent, "_adopt_session_id", None))`，调用它。它同时设置 `_session_id` 和 `tool_runner._session_id`；第二次调用或回合开始后调用会抛 `RuntimeError`。对工厂刚返回的 agent，这两种情况都不应发生，所以该 `RuntimeError` 向上抛出，会话失败。
- 否则 agent 是 duck-typed 的（宿主自己的类，或 `tests/support/acp_agents.py::FakeAgent` 这类测试替身）。保留现在的尽力而为：设置 `_session_id`，有 `tool_runner` 时也设置 `tool_runner._session_id`；失败只记日志并继续。

宿主工厂不得自行调用 `_adopt_session_id`。ACP 服务端在工厂返回后绑定 id，第二次调用会抛异常。

这个修复可以独立进行。它也修复了自行加载插件的宿主注入工厂的工具 hook。

### 3.4 MCP 优先级

现在，插件 MCP 服务器与文件配置服务器同名时，是该插件的错误：`embedding/plugins/mcp.py::merge_plugin_mcp_servers` 丢弃该插件的**全部**服务器（按插件原子拒绝），并返回 `PluginLoadError`。加载器只记日志，插件的 skill、agent 和 hook 仍会加载。本设计保留这条规则，改动两个输入：

- **冲突基准就是 agent 实际连接的服务器。** 设置了 registry 时是 `agent._mcp_registry.list_servers()`（ACP 默认工厂总会设置 `FileBackedMCPRegistry`），否则是 `load_mcp_config`，与 `init_mcp` 一致；再加上 `agent._extra_mcp_servers` 中的名字。于是与 ACP 客户端服务器同名的插件服务器，与和文件服务器同名一样，属于错误；客户端的服务器保留。CLI 此时 `_extra_mcp_servers` 为空，因此 CLI 不变。
- **注入了 `mcp_manager=` 时不接收插件服务器。** `_reinit_mcp` 会用自己构造的 manager 替换宿主的，所以 `register_plugins` 跳过 MCP 这一步，并为每个带服务器的插件记一条错误。

每条错误既写日志，也写入 `PluginLoadReport.mcp_errors`。

### 3.5 使用自定义工厂的宿主

宿主注入的 `agent_factory` 保持现状：不加载插件。需要插件的宿主在自己的工厂里、做出信任决定之后调用 `register_plugins(agent)`，但不得在那里调用 `_adopt_session_id`（§3.3）。开发者指南的 ACP 和插件页面给出示例。

### 3.6 CLI 参数：关闭插件与内联插件

目前用户级插件（`~/.agentao/plugins/`）在 CLI 和 `agentao run` 中运行，在 ACP 下不运行。改动后它们也会在编辑器会话中运行。这正是目的，但也是行为变化：为终端安装的插件现在会在 IDE 会话中执行命令。

- 新增 `agentao --acp --no-plugins`，默认工厂随之跳过 §3.2 第 3 步。不带 `--acp` 时以 exit 2 拒绝，与 `--stdio`、`--trust-project PATH` 一致（`cli/entrypoints.py`）。该参数定义在 `cli/_light.py` 中，ACP 不装 `[cli]` extra 也用它。
- **支持 `agentao --acp --plugin-dir DIR`。** 顶层 parser 已经接受 `--plugin-dir`，而 `cli/_light.py::dispatch_acp_or_login` 会一声不响地丢掉它，用户可能以为它生效了。`register_plugins` 本来就接受 `inline_dirs`，透传成本很低。它们作用于该进程的每个会话，沿用 CLI 的规则：内联插件是用户自己的选择，不受项目信任约束。`--no-plugins` 与 `--plugin-dir` 同时使用属于用法错误。
- `CHANGELOG.md` 的 `[Unreleased]` 写明 ACP 会话现在会加载插件，并给出这两个参数。

## 4. 不变的部分

- `agentao-v1` 与 `claude-code@profile-1`：payload 不变。ACP 下的工具事件将带上真实的 `session_id`，两种契约本来就定义了这个字段。
- CLI 与 `agentao run`：同一个加载器，同样的顺序，同样的输出。
- ACP 客户端的 MCP 服务器仍不受信任（`mcp_translate.py`，`trust: False`）。
- 子 agent 仍然没有 hook 规则（`stop-hook-turn-tool-calls.md` 的已知限制）。

## 5. 需要了解的事项

- **每个会话的开销。** 每次 `session/new` 和 `session/load` 都会发现插件。只要有一个已加载的插件带 MCP 服务器，开销就不止插件自己的服务器：`build_from_environment` 已经连接了文件和 ACP 客户端服务器，`_reinit_mcp` 会把它们全部断开，再启动合并后的整组。于是一个会话里每个这样的服务器要冷启动两次：`npx` 或 `uvx` 启动两次，HTTP 服务器连接两次；非幂等的服务器会看到两次连接。CLI 现在也有同样的两次启动。插件不带 MCP 服务器的会话只付发现的开销。
  以后可以去掉两次启动：在构造之前解析插件 MCP 服务器，与客户端服务器一起传入。这要把加载器拆成两段，不在本次改动内。
- **插件数据目录共享。** `${CLAUDE_PLUGIN_DATA}` 按插件区分，不按会话区分（`plugins/hooks/_paths.py`）。并发的 ACP 会话共用它，所以保存状态的 hook 必须按 `session_id` 区分，#749 的示例就是这样做的。插件指南需要写明这一点。
- **未加载的项目插件只记日志。** ACP 没有 CLI 那样的提示横幅。不发送 `session/update` 通知（§7）。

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
| 8 | 与 ACP 客户端服务器同名的插件 MCP 服务器：保留客户端的服务器，该插件的服务器一个都不加载，`report.mcp_errors` 中有这条冲突。 |
| 9 | 不带 hook、skill 注册失败的插件：会话仍然启动，失败写入报告，该插件的任何部分都不加载。带 hook 的插件同样失败（#761），或逃出加载器的异常：会话失败，agent 被关闭，不注册任何会话。 |
| 10 | CLI 与 `agentao run`：现有插件测试不加修改即通过。分层规则 1 仍然通过，`tests/test_cli_bare_install.py` 和 `tests/test_plugin_boundary_contract.py` 也通过。 |
| 11 | 端到端：ACP 下的 #749 示例插件对一条没有依据的"所有测试都通过了"要求更正一次。 |
| 12 | `session/load` 以及启动时恢复一个保存时有已激活插件 skill 的会话：该 skill 再次激活。 |
| 13 | 没有 `_adopt_session_id` 的 duck-typed agent：会话启动，`_session_id` 已设置。session id 已被采用的 agent：会话失败。 |
| 14 | `--acp --plugin-dir DIR` 在每个会话中加载该插件。不带 `--acp` 的 `--no-plugins`，以及与 `--plugin-dir` 同用时，exit 2。 |
| 15 | 对注入了 `mcp_manager=` 的 agent 调用 `register_plugins`：宿主的 manager 保留，每个带服务器的插件在 `report.mcp_errors` 中有一条。使用 registry 的 agent：冲突基准是 registry 的服务器。 |

## 7. 评审后的决定

- **未加载项目插件的通知：只记日志。** `acp/_lifecycle.py` 已经记录：在 `session/new` 响应之前发出的 `session/update` 可能被严格的客户端丢弃，而且各客户端呈现通知的方式不同。等客户端提出需求、或 ACP 有了合适的位置再考虑。
- **ACP 的 `--plugin-dir`：支持**（§3.6）。该参数本来就能解析，拒绝它和支持它成本相当，而支持能帮到在编辑器里测试的插件作者。
