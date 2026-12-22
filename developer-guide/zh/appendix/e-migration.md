# 附录 E · 从 LangChain / AutoGen / CrewAI 迁移

如果你已经在其他框架上建过 agent，Agentao 的心智模型大部分会让你觉得"眼熟"，但有几处承重点非常不同。本附录就是那本对照字典。

## E.1 一页心智对照表

| 概念 | LangChain | AutoGen | CrewAI | Agentao |
|------|-----------|---------|--------|---------|
| Agent 单元 | `AgentExecutor`（+ chain / graph） | `ConversableAgent` | `Agent` 角色 | `Agentao` 实例 |
| 工具 | `BaseTool` | 带 docstring 的函数 | `tool` 装饰器 | `Tool` ABC |
| 多 agent | LangGraph | `GroupChat` | `Crew` | 再起一个 `Agentao` 或 ACP 反向调另一个 |
| 记忆 | `ConversationBufferMemory` / 向量库 | agent 上的 `memory` | agent 上的 `memory` | Markdown 记忆文件（项目 + 用户）和会话摘要 |
| 流式 | callback / LCEL `astream` | `register_hook` | event hook | 文本用 `agent.astream()`；其余用 `Transport` + `AgentEvent` |
| 工具审批 | 用 `interrupt` 的 HITL | `a_human_input_mode` | `human_input=True` | `Transport.confirm_tool` |
| 外部模型上下文 | MCP 适配器 | function calling | 无 | 一等 MCP（stdio + Streamable HTTP + SSE） |
| 宿主进程隔离 | 无（进程内） | 无（进程内） | 无（进程内） | **ACP**（子进程） |

## E.2 从 LangChain 迁移

### 一致的部分

- **工具**——样板几乎一样。LC 的 `BaseTool.name/description/args_schema/_run` 与 Agentao 的 `Tool.name/description/parameters/execute` 一一对应
- **回调式流式**——LC 的 callback handler 和 Agentao 的 `Transport.emit(AgentEvent)` 目的相同
- **提示词拼装**——LC 的 system prompt 片段 → Agentao 的 `AGENTAO.md` + 技能

### 不同的部分

- **没有 LCEL / 图** —— Agentao 是一条执行回路，不是可组合流水线。如果你建了 chain DAG，先塌平成"一条系统提示 + 工具"。分支逻辑交给 LLM，而非框架
- **检索器不能当工具硬塞** —— 包一个薄的自定义工具，在 `execute()` 里调你现成的 `.get_relevant_documents()`
- **记忆不是向量库**：Agentao 的记忆是显示在提示词里的两个简短 Markdown 文件。如果你依赖向量召回，留着向量库，把它以 MCP 服务器或自定义工具暴露出来，让 LLM 去调。
- **默认跑很久** —— LC 有 `max_iterations`；Agentao 也有（`chat(max_iterations=)`）默认 100。为控本请调低

### 迁移食谱

1. 先移工具。`_run(self, **kw)` → `execute(self, **kw)`；`args_schema` Pydantic → `parameters` JSON Schema（或用 `pydantic.TypeAdapter` 生成）
2. 提示词文本放 `AGENTAO.md` + 技能文件。每请求的动态上下文仍放在用户消息里
3. `AgentExecutor(..., memory=ConversationBufferMemory())` 换成 `Agentao(...)`；历史自动存在 `agent.messages`
4. 接流式：LCEL `astream` → 回答文本用 `agent.astream()`（增量用于显示，结果以最后的 `TurnOutcome` 为准——见 [4.4](/zh/part-4/4-streaming-ui)）；其余 callback handler 换成 `SdkTransport(on_event=…)`
5. RAG：向量库以 MCP 服务器或 `Tool` 子类暴露

## E.3 从 AutoGen 迁移

### 一致的部分

- **对话循环** —— AG 的"agent 说话，工具被调，结果返回"与 Agentao 的内循环一致
- **异步友好** —— 两者都能在事件循环里运行。Agentao 用 `await agent.arun()` 或 `agent.astream()`

### 不同的部分

- **没有 `GroupChat`** —— AG 的强项是多 agent 编排。Agentao 支持子 agent（一个 `Agentao` 启另一个，或 ACP 反向调不同服务器），但没有内置的"群聊管理"。多角色场景请模型化为"技能 + 单 agent"，或自建协调器
- **内部只有一种消息格式** —— Agentao 在所有 provider 上都把历史和工具调用存成 OpenAI 风格的消息。线路上按 `api_format` 说 `openai-completions`（默认）、`anthropic-messages` 或 `openai-responses`，所以 provider 只要支持这三者之一，不必非说 OpenAI 格式（[2.2](/zh/part-2/2-constructor-reference)）
- **人类介入** —— AG 的 `human_input_mode` ≈ `Transport.confirm_tool` + `Transport.ask_user`
- **没有 `UserProxyAgent`** —— 用户在循环之外，通过 `chat()` 调用与 agent 通信。宿主代码就是"用户代理"

### 迁移食谱

1. 找 AG 里最"自主"的那个 agent——它就是你的 `Agentao`
2. 其他 `ConversableAgent` 折叠成：无状态 → 工具；塑造行为 → 技能
3. `GroupChat` 管理器变成你的宿主代码（FastAPI 接口、调度循环），决定何时调 `agent.chat()`
4. `register_function` 调用迁到 `Tool` 子类

## E.4 从 CrewAI 迁移

### 一致的部分

- **role / goal / backstory** —— CrewAI 每 agent 的 `role` + `goal` + `backstory` → Agentao 的 `AGENTAO.md` + 激活的技能
- **工具是独立单元** —— CrewAI `@tool` ≈ Agentao `Tool` 子类

### 不同的部分

- **没有 `Crew` 编排器** —— CrewAI 的显式 `tasks` / `process` 管线与 Agentao 风格相反。Agentao 里由 LLM 根据"工具 + 技能 + 用户消息"决定下一步。多步工作流放提示里或放宿主侧循环，不放框架配置
- **层级 vs 扁平** —— CrewAI 的 `Process.hierarchical` / `sequential` 变成"一个超级 agent + 技能"或宿主侧编排
- **没有管理器 agent 抽象** —— 有的话，把它重塑成宿主代码，多次以不同提示调 `agent.chat()`

### 迁移食谱

1. 挑最有用的 CrewAI agent——连带工具先移过来
2. `Process.sequential`：写一个宿主侧函数调 `agent.chat("step 1 …")`，检查输出，再 `agent.chat("step 2 …")`
3. `Process.hierarchical`：管理器变宿主代码；worker agent 变成额外 `Agentao` 实例（隔离）或技能（仅改语气/思路时）
4. 移工具
5. `memory=True` 换成 `memory_dir=`（见 [5.5](/zh/part-5/5-memory)）

## E.5 决策矩阵——要不要迁

**不要**迁如果：

- 你重度依赖 LangGraph DAG（留 LC）或 AutoGen 的 group chat（留 AG）
- RAG 管道很深且不愿包装成 MCP
- 只要 Python 进程内，跨语言不是目标，并且老框架上运维已经成熟

**想**迁如果：

- 你需要可嵌入（Python SDK + 非 Python 宿主用 ACP）
- 你需要严格沙箱 + 权限（见 [Part 6](/zh/part-6/)）
- 你需要一等 MCP 和一个小而可审的内核
- 你想要确定性生命周期（`chat()` → `close()`）而非长生命周期链

## E.6 平滑迁移的模式

| 模式 | LC / AG / CrewAI | Agentao |
|------|------------------|---------|
| "调我们 API 的工具" | BaseTool | `Tool` 子类 |
| "把公司政策注入提示" | system message | `AGENTAO.md` |
| "任务特定行为切换" | 系统提示分支 | 技能（按需激活） |
| "写操作需人审" | HITL 回调 | `Transport.confirm_tool` |
| "按用户区分的对话记忆" | 按用户的 `ConversationBufferMemory` | 对话用按用户保存的 `messages`；长期记忆用按用户的 `memory_dir=` |
| "文档 RAG" | retriever 工具 | MCP filesystem / 自定义 retriever 工具 |
| "取消进行中的轮" | LCEL abort / AG cancel | `CancellationToken` |

## E.7 Headless 运行时——`nonInteractivePolicy` 形态变更（Week 3）

Week 3 之前的裸字符串形式不再接受。`AcpClientConfig.from_dict` / `load_acp_client_config` 在**配置加载阶段**直接抛 `AcpConfigError`——不会拖到 `send_prompt` 阶段才炸。

之前：

```json
{
  "servers": {
    "my-server": {
      "command": "…",
      "args": [],
      "env": {},
      "cwd": ".",
      "nonInteractivePolicy": "reject_all"
    }
  }
}
```

之后：

```json
{
  "servers": {
    "my-server": {
      "command": "…",
      "args": [],
      "env": {},
      "cwd": ".",
      "nonInteractivePolicy": { "mode": "reject_all" }
    }
  }
}
```

要点：

- 可以直接删掉 `nonInteractivePolicy`，默认等价于 `{"mode": "reject_all"}`
- 仅想针对某次调用覆盖默认值时，**不要改配置**，直接用 `ACPManager.send_prompt` / `ACPManager.prompt_once` 的 `interaction_policy=` kwarg。见 [3.4 反向 ACP 调用](/zh/part-3/4-reverse-acp-call)
- 不提供静默兼容。如果需要批量迁移老配置，脚本里先用 `AcpClientConfig.from_dict` dry-run，捕获 `AcpConfigError`，再把报错的 server 显式改写

## E.8 迁移时的常见坑

1. **过度抽象** —— 不需要 DAG，信 LLM + 工具
2. **低估工具描述的重要性** —— Agentao 没有思维链脚手架；工具描述和 AGENTAO.md **就是**行为计划，要写厚
3. **多租户共用记忆** —— 工厂默认的 `user.md` 是整个账户共用的一个文件，只适合单用户场景。为每个租户传各自的 `memory_dir=` 或 `memory_manager=`（见 [6.4](/zh/part-6/4-multi-tenant-fs)）
4. **不开确认** —— 其他框架常常默认"什么都问"。Agentao 让你白名单——请在审过工具的爆炸半径之后再白名单

## E.9 从 0.2.x 迁移到 0.3.0

`working_directory=` 现在是必填关键字参数。0.2.16 在省略该参数时发出的 `DeprecationWarning` 已被替换为构造时直接抛出的 `TypeError`——不再有 `Path.cwd()` 懒惰回退。

从 0.2.15 一路升级到 0.3.3 的完整说明（含 `MemoryManager` 改为传入存储，以及 0.3.1 的宿主契约）见 [`docs/migration/0.2.15-to-0.3.3.md`](https://github.com/jin-bo/agentao/blob/main/docs/migration/0.2.15-to-0.3.3.md)。

### 方案一——传入显式 `Path`（最简单）

```python
from pathlib import Path
from agentao import Agentao

agent = Agentao(working_directory=Path("/srv/agent-workdir"), ...)
```

绝大多数调用点只需这一处修改。传入前先解析为绝对路径，冻结值才始终可预期。

### 方案二——用 `build_from_environment()` 进行 CLI 式自动发现

```python
from pathlib import Path
from agentao.embedding import build_from_environment

agent = build_from_environment(working_directory=Path("/srv/agent-workdir"))
```

`build_from_environment` 会读取 `.env`、发现 `.agentao/` 配置文件，并连接完整的 CLI 等价默认值（`~/.agentao/memory/` 下的记忆文件、MCP 文件配置、沙箱、回放）。显式传入 `working_directory=`；若省略，工厂回退到 `Path.cwd()`——CLI 入口点可接受，嵌入式宿主不应依赖此行为。

### 方案三——曾测试懒惰 cwd 默认行为的测试

在 0.2.x 中，有意不传 `working_directory=` 的测试会用以下方式压制警告：

```python
import warnings

with warnings.catch_warnings():
    warnings.simplefilter("ignore", DeprecationWarning)
    agent = Agentao(...)   # 懒惰 cwd 行为
```

在 0.3.0 中，相同的调用会抛 `TypeError`。将这些测试改为：

- 传入 `working_directory=tmp_path`（标准修法——当前测试套件的 `tests/test_per_session_cwd.py::_make_agent` 即采用此方式）。
- 若测试本身就是为了验证无参形式被拒绝，改用 `pytest.raises(TypeError)` 断言硬中断。

### 本地检查命令

```bash
pytest -W error::DeprecationWarning tests/
```

此命令将所有 `DeprecationWarning` 转为测试失败，在 0.3.0 静默破坏之前暴露仍在发出 0.2.x 警告的调用点。

## E.10 ACP 客户端——内部名字迁到子模块

`agentao.acp_client` 的嵌入合约见 [3.4 受支持的导入](/zh/part-3/4-reverse-acp-call#受支持的导入)。包根目录仍为老代码重新导出下面这些名字，但它们属于实现细节，请改从子模块导入：

| 之前 | 之后 |
|------|------|
| `from agentao.acp_client import ACPClient` | `from agentao.acp_client.client import ACPClient` |
| `from agentao.acp_client import ACPProcessHandle` | `from agentao.acp_client.process import ACPProcessHandle` |
| `from agentao.acp_client import AcpConnectionInfo` | `from agentao.acp_client.client import AcpConnectionInfo` |
| `from agentao.acp_client import Inbox, InboxMessage, MessageKind` | `from agentao.acp_client.inbox import ...` |
| `from agentao.acp_client import InteractionKind, InteractionRegistry, PendingInteraction` | `from agentao.acp_client.interaction import ...` |
| `from agentao.acp_client import AcpExplicitRoute, detect_explicit_route` | `from agentao.acp_client.router import ...` |

这些子模块路径供 Agentao 自己的 CLI 代码使用，不属于嵌入合约，只能算尽力而为。

## E.11 ACP 客户端——`get_status()` 返回 `ServerStatus`

`ACPManager.get_status()` 过去返回 `list[dict]`，键为 `name`、`state`、`pid`、`last_error`、`last_activity`、`description`、`inbox_pending`、`interactions_pending`、`stderr_lines`。现在返回 `list[ServerStatus]`，一个冻结的 dataclass（字段含义见 [3.4 状态字段](/zh/part-3/4-reverse-acp-call#状态字段)）。没有 dict 别名，也没有旁路接口。

| 旧写法 | 新写法 |
|--------|--------|
| `s["name"]` | `s.server` |
| `s["state"]` | `s.state` |
| `s["pid"]` | `s.pid` |
| `s["last_error"]` | `s.last_error` |
| `s["last_activity"]` | `mgr.get_handle(s.server).info.last_activity` |
| `s["description"]` | `mgr.get_handle(s.server).config.description` |
| `s["inbox_pending"]` | `s.inbox_pending`（该 server 的消息数）或 `mgr.inbox.pending_count`（全部 server） |
| `s["interactions_pending"]` | `s.interaction_pending`（单数） |
| `s["stderr_lines"]` | `len(mgr.get_server_logs(s.server, n=200))` |

---

附录至此结束。
