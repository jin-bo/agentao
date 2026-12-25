# 嵌入式 Harness API

**包名:** `agentao.host`
**状态:** Stable，自 0.3.1 起。
**设计文档:** [`docs/design/embedded-host-contract.md`](../design/embedded-host-contract.md)
**实施计划（历史档）:** [`docs/history/implementation/embedded-harness-contract-implementation-plan.md`](../history/implementation/embedded-harness-contract-implementation-plan.md)

Harness API 是宿主应用嵌入 Agentao 时面向外部的兼容性边界。运行时内部
类型（`AgentEvent`、`ToolExecutionResult`、`PermissionEngine`）有意不
对外暴露。

> **覆盖范围。** 本包是宿主**进程内**嵌入 Agentao 的稳定合约边界，
> 四个支柱：
>
> - **观测事件**——`ToolLifecycleEvent`、`SubagentLifecycleEvent`、
>   `PermissionDecisionEvent`。
> - **权限状态**——`ActivePermissions` 快照。
> - **流式文本**——`Agentao.astream()` 先产出 `TextDelta`，最后产出本轮的
>   `TurnOutcome`。它是交付 API，不是审计记录，见
>   [流式文本](#流式文本agentaoastream)。
> - **ACP schema surface**——ACP wire payload 的版本化 Pydantic 模型，
>   **只**为这种长尾场景导出：in-process 宿主**同时**还要把 Agentao
>   通过 ACP 再暴露给自己的客户端。普通 in-process 宿主用不到这层，
>   完全可以忽略所有 ACP 相关导出。
>
> 本包**不是**完整的聊天 runtime。驱动一轮执行用 `Agentao.arun()`，要流式
> 输出文本就用 `Agentao.astream()`。reasoning 文本和原始工具 I/O 仍不在
> 稳定契约内，它们在内部的 `Transport` / `AgentEvent` 流里。
>
> > 不确定要用这一层，还是 ACP server（`agentao --acp --stdio`），
> > 还是 ACP client（`ACPManager`）？见
> > [Embedding vs. ACP](../design/embedding-vs-acp.zh.md)。

> **导入纪律。** 所有公共类型只活在 `agentao.host` 模块下，**没有**
> 从顶层 `agentao` 包再 re-export。请始终
> `from agentao.host import ...`；不要假定 `agentao.ToolLifecycleEvent`
> 之类的快捷路径存在。唯一两处都有的名字是 `TurnOutcome`：
> `agentao.TurnOutcome` 早于这个导出就存在，是同一个类。

## 公共导出

| 符号 | 用途 |
|---|---|
| `ActivePermissions` | 当前权限策略的只读快照。 |
| `ToolLifecycleEvent` | 一次工具调用生命周期的对外信封。 |
| `SubagentLifecycleEvent` | 子 Agent 任务/会话的血统事件。`phase ∈ {spawned, completed, failed, cancelled}`；`failed` 同时覆盖"抛异常"和"跑完但没给出答案"两种形态——见[子 Agent 的 `failed` 有两种形态](#子-agent-的-failed-有两种形态)。 |
| `SubagentUsage` | 终态 `SubagentLifecycleEvent.usage` 上的各项 token 计数（0.5.2）——见[子 Agent 花了多少](#子-agent-花了多少)。 |
| `PermissionDecisionEvent` | 每次权限决策的对外投影。 |
| `HostEvent` | 上述三种事件的判别联合。 |
| `EventStream` | `agent.events()` 和观察者方法背后的流。由运行时构造，`agent.events()` 返回的迭代器从它读取；`Agentao` 把它设为私有，宿主只能通过这些方法接触它。要记录 agent 的事件，见 [Replay 投影](#replay-投影agentaohostreplay_projection)。见[事件订阅语义](#事件订阅语义)。 |
| `StreamSubscribeError` | 第一个异步迭代器还开着（已开始迭代且未关闭）时，第二个用相同 `session_id` 过滤条件接入就会抛出——在第二个迭代器第一次迭代时抛出，而不是调用 `agent.events()` 时。先关掉第一个（`aclosing`），或者用同步观察者做多路分发。 |
| `RFC3339UTCString` | 所有公共事件使用的受限时间戳类型。 |
| `export_host_event_json_schema()` | 事件 + 权限的规范 JSON schema。 |
| `export_host_acp_json_schema()` | 对外的 ACP 负载规范 JSON schema。 |
| `Tool`、`AsyncToolBase` | 通过 `Agentao(extra_tools=[...])` 传入的宿主工具的基类。重新导出 `agentao.tools.base` 里的规范类型——是稳定的导入路径，不是新的抽象层。 |
| `RegistrableTool` | `Union[Tool, AsyncToolBase]`——注册表和 `extra_tools=` 接受的类型。 |
| `CancellationToken` | `chat()` / `arun()` 的 `cancellation_token=` 参数接受的 token。重新导出 `agentao.cancellation.CancellationToken`（同一个类）。简单的异步调用可以直接取消任务来结束本轮；独立的停止按钮、跨任务取消、多个调用共用一个信号，或从别的线程取消同步的 `chat()`，就传 token。在信号处理函数里请调用 `cancel_from_signal(reason)`，不要调用 `cancel()`：信号恰好在主线程持有 token 的锁时到达，普通的 `cancel()` 会死锁。 |
| `TextDelta` | `Agentao.astream()` 产出的一段 assistant 文本。用于显示：所有增量拼起来不是答案，见[流式文本](#流式文本agentaoastream)。 |
| `TurnOutcome` | 一轮怎样结束：`text`、`status`、`incomplete_reason`、`tool_count`、`error`、`finish_reason_missing`，以及 `.is_answer`。是 `astream()` 的最后一项，也是 `agent.last_turn` 的返回值。与 `agentao.TurnOutcome` 是同一个类；定义在只依赖标准库的 `agentao.outcome`。 |
| `agentao.host.replay_projection` | 把 `EventStream` 桥接到 replay JSONL 的子模块——见下文 [Replay 投影](#replay-投影agentaohostreplay_projection)。 |

### 子 Agent 的 `failed` 有两种形态

`SubagentLifecycleEvent(phase="failed")` 以前只有一个含义：子 Agent
**抛了异常**。现在它还会在子 Agent 正常返回、但**始终没给出答案**时
触发——空 turn、只有 reasoning 没有答案、被输出长度截断、doom-loop 被
拦停、LLM 调用失败，或者 turn 预算耗尽。把这些报成 `completed` 会让
这份契约陈述一件不真实的事，所以它们落到 `failed`。

**对按 `phase == "failed"` 分支的宿主来说，这是一次破坏性的语义变更。**
原本在这个 phase 上呼叫 on-call、开事故单或重试父 turn 的宿主，现在会
被普通的"没答出来"触发——而这类情况很常见，通常并不是事故。请改用
`error_type` 区分两者：

| `error_type` | 含义 |
|---|---|
| `"incomplete:<reason>"` | 子 Agent 返回了但没答出来。不是异常。 |
| 其他任意值（如 `"ValueError"`、`"TimeoutError"`） | 子 Agent 抛了异常，值是异常类名。 |

`<reason>` 取自 `TurnOutcome.incomplete_reason` 的封闭词表
（`no_output`、`reasoning_only`、`length_truncated`、`doom_loop`、
`max_iterations`、`hook_stop`、`llm_error`）。**`max_iterations` 是这个集合
的成员，不是它之外的追加项**——本文早先一版论证过「turn 预算是与
`incomplete_reason` 正交的另一根轴、所以单独占一个 key」，0.4.19 已把它并入
词表，这一段就是那处更正。在*这个*面上仍然成立的是更窄的一句：子 agent 的
分类器在**读 `incomplete_reason` 之前**就先单独判了 turn 预算，所以
`max_iterations` 可以不经由 turn 的分类而直接出现在后缀里。另有两个兜底值（`error`、`unknown`）会在
turn 结果既没有答案、也没给出原因时出现；请把任何不认识的后缀一律当作
"停在半路、原因未分类"处理，不要按列表做穷举匹配。第三个兜底值
`cancelled` 在 0.4.24 之前也会出现，见下。

```python
if isinstance(ev, SubagentLifecycleEvent) and ev.phase == "failed":
    if (ev.error_type or "").startswith("incomplete:"):
        metrics.non_answer(ev.error_type.split(":", 1)[1])   # 预期内
    else:
        pager.fire(ev.error_type)                            # 真崩了
```

**取消有自己的 phase，而从 0.4.24 起它才真正用上。** 运行**中**被取消的
子 Agent 过去报的是 `phase="failed"` + `error_type="incomplete:cancelled"`，
而在开跑**前**被取消的报 `phase="cancelled"` —— 同一个用户动作，因时机不同
落在两个 phase 上。现在两者统一为 `phase="cancelled"`，该 phase 上
`error_type` 恒为 `None`：原先从 `error_type` 里解析 `incomplete:cancelled`
的宿主，改读 phase 即可。`BackgroundTaskStore` 的记录同步变化
（`status="cancelled"`、`incomplete_reason=None`），并保留这次跑出来的部分
结果与计数。

### 子 Agent 花了多少

终态的 `SubagentLifecycleEvent` 带 `usage`（0.5.2）：一个 `SubagentUsage`，
含 `prompt_tokens`、`completion_tokens`、`cache_read_tokens`、
`cache_creation_tokens` 和（0.5.15）`reasoning_tokens` —— 与 `agentao run` 的
`usage` 是同样的量、同样的名字。`prompt_tokens` 是**整个**输入，两项缓存计数
是它的**组成部分**而不是额外相加。`reasoning_tokens` 是 `completion_tokens`
的组成部分，线路不提供时（`anthropic-messages`）为 0。它是这个子 Agent 的请求**上报**的数，按整次运行求和，失败或被取消
的运行同样计入；agentao 不套用任何价格。

`usage` 在 `spawned` 上、在开跑前就被取消的运行上、以及在构造阶段就抛异常
的运行上为 `None` —— 没有子 Agent 可读。`None` 表示"没读到"，不表示"零"。

**事件发布之前，同样的数已经计入父级的会话累计**，两条路径都是如此。0.5.2
之前，后台子 Agent 的终态事件（以及它的 `BackgroundTaskStore` 记录）先发出、
累计后更新，于是在 `completed` 上读 `agent.llm.total_prompt_tokens` 的处理
函数读到的仍是不含这次运行的数。不要把 `event.usage` 再加到事件之后读到的
累计上：它已经在里面了。`BackgroundTaskStore` 记录在 `usage` 键下带同一个
字典；旧的 `tokens` 键是另一回事，是对子 Agent 最终历史大小的本地估算。
从 0.5.2 之前写出的文件里恢复的记录根本没有 `usage` 键——请用
`.get("usage")` 读取。

每个计数都是非负整数，schema 里也这样写明（`minimum: 0`）。它们是对子 Agent
的 client 做一次持锁读取得到的（`LLMClient.usage_snapshot()`），所以即使被
取消的运行还有流在另一个线程上收尾，这几个数描述的也是同一时刻。

两个发事件的位置行为一致：前台子 Agent 调用，以及后台
（`run_in_background=True`）worker。后台的 `BackgroundTaskStore` 记录
同步变化，所以 `check_background_agent` 对"没答出来"同样报 `failed`
——并且会把这次跑出来的部分结果一并带上。

### 后台子 Agent 结束后继续

后台子 Agent 的结果以排队通知的形式交给父级，而这个队列只在父级**下一次**
LLM 请求时才被取出。父级这一轮如果已经结束，在有人开启下一轮之前，没有人
会读它。运行时自己从不开启一轮——要不要花一轮没人要求的调用，由宿主决定。
交互式 CLI 的决定是要（`background_agents.auto_wake`，见 configuration.md
§3）；嵌入宿主想要同样的效果，可以从事件流里做：

- 对 `parent_task_id` 有值的终态 `SubagentLifecycleEvent`（`completed` /
  `failed` / `cancelled`）作出反应——有这个字段就表示是后台任务。
- 只有当原会话仍是当前会话、没有正在运行的轮次、且此后跑过的那一轮没有
  处理过它时，才继续。
- 在宿主平常驱动轮次的地方（队列、任务）开启这一轮，不要在事件处理函数里
  直接跑；用一条普通的用户消息，例如
  `"[Background agent finished — review the update and continue]"`。这一轮
  的第一次请求会取出所有排队的通知。

在每条后台终态路径上，通知都在终态事件发布**之前**入队。但这只是产生的
先后：**事件是提示，不证明通知仍在队列里。**正在运行的父级轮次可能已经把它
取走；会话重置（`clear_history()`、`/new`）会丢弃排队的通知，并让重置前启动
的任务此后的通知静默，而它们的终态事件照样会到。继续之后什么也没读到，代价
是一轮调用；请用宿主自己的会话和轮次记录来防范，而不是去读队列——队列不是
公开 API。

**或者让模型在轮次内等待。** `check_background_agent` 有一个可选参数
`wait_seconds`（默认 `0`，最多 1800）：一次调用会阻塞到子代理结束，并在同一轮
内返回结果。ACP 客户端只能由自己开启轮次，所以走这条路。取消这一轮——ACP 的
`session/cancel`、Ctrl+C、传给 `chat()` 的 token——会在半秒内结束等待，但子代理
继续运行；只有 `cancel_background_agent` 能停掉它。等待超时时会明说，并告诉
模型不要重复同样的等待。等待期间，工具每分钟通过普通的工具输出流（`TOOL_OUTPUT`、
ACP 的 `tool_call_update`）报告一次进度。1800 秒这个上限是暂定的：请核对你的
客户端自己的 prompt 轮次超时，因为客户端先放弃的等待会从外部结束这一轮。

### 权限姿态

模式用字符串值表示——`"read-only"`、`"workspace-write"`、`"full-access"`、
`"plan"`——与 `ActivePermissions.mode` 的取值相同。`PermissionMode` 不属于这个
接口；凡是接受字符串的地方，仍然也接受这个枚举。

| 入口 | 行为 |
|---|---|
| `Agentao(permission_mode="read-only")` | 取值为 `"read-only"`、`"workspace-write"` 或 `"full-access"`；`"plan"` 抛 `ValueError`（构造之后用 `set_permission_mode("plan")` 进入 plan 模式）。agent 以该模式启动，引擎和只读闸门一致，且**不发任何事件**——起始状态不是一次切换。默认 `None`：不建引擎。对调用方只有一条规则：**你传入的引擎与模式互斥**（抛 `ValueError`）。`Agentao(permission_mode=)` 构造 `PermissionEngine(project_root=working_directory, rules=[])`，不读取任何规则文件；`build_from_environment(permission_mode=)` 把模式应用到工厂从权限文件加载的那个引擎上——那是工厂内部的引擎，不是你传入的——所以用户的规则保留。模式写错会在打开任何东西之前被拒绝。 |
| `Agentao.set_permission_mode(mode)` | 切换权限姿态并记录（`cause="host"`）。接受字符串或枚举；未知字符串抛 `ValueError`，其他类型抛 `TypeError`。**返回切换前的模式，类型是 `PermissionMode`**，不是字符串。agent 没有引擎时抛 `ValueError`。 |

规则（`rules=`）仍需要你自己从 `agentao.permissions` 构造 `PermissionEngine`。
剩下的每个"问"都由 transport 回答，而 `NullTransport` 一律回答"是"——见
[开发者指南 5.4 · PermissionMode：四种预设](../../developer-guide/zh/part-5/4-permissions.md)（`NullTransport` 下仍会拦住调用的情况）。

### 加载插件（`register_plugins`，0.5.28）

`Agentao(...)` 和 `build_from_environment()` 不加载插件。要让已构造的 agent 加载
CLI 会加载的插件，在构造之后、第一轮之前调用一次
`agentao.embedding.plugins.register.register_plugins(agent, *, inline_dirs=())`。
它返回 `PluginLoadReport`（`plugins`、`failures`、`hook_rules`、`hook_warnings`、
`mcp_errors`、`discovery_warnings`、`discovery_errors`）。

- 仅当 `agent.project_trust` 信任项目时才加载项目插件。`inline_dirs` 是宿主自己的
  选择，不受信任约束。
- 插件 MCP 服务器若与 agent 已用的名字同名（其 `mcp_registry=` 或配置文件，或
  `extra_mcp_servers=`），不会被添加，该插件的其他服务器也不会。注入了
  `mcp_manager=` 时，不添加任何插件服务器。每种情况都记入 `mcp_errors`。
- 当插件会在缺少自带 hook 的情况下运行时，它抛出 `PluginFailClosedError`（同一模块）：
  hooks 文件整体失败时为 `PluginHookConfigError`（#760），带 hook 的插件中有 skill 或
  agent 无法加载时为 `PluginLoadFailClosedError`（#761）。`failures` 保存
  `(plugin_name, plugin_root, reason)`。请丢弃该 agent：注册前的检查发现失败时什么都
  没有注册，但注册之后才失败时（宿主自己的 skill 或 agent manager，没有
  `plugin_skill_errors` / `plugin_agent_errors`），前面的插件仍已注册。不带 hook 的插件
  同样失败时记入 `failures`，不加载。
- ACP 服务端为默认工厂构造的会话调用它。宿主的 `agent_factory` 需自行调用，且不得
  调用 `_adopt_session_id`：服务端在工厂返回后绑定 session id。见
  [`acp-plugins.md`](../design/acp-plugins.md)。

## 流式文本（`Agentao.astream`）

`Agentao.astream(prompt, *, max_iterations=100, images=None, cancellation_token=None)` 运行一轮，
边生成边产出 assistant 文本，最后产出本轮的 `TurnOutcome`：

```python
from contextlib import aclosing  # Python 3.10+
from agentao.host import TextDelta, TurnOutcome

async with aclosing(agent.astream(prompt)) as stream:
    async for item in stream:
        if isinstance(item, TextDelta):
            send_to_ui(item.text)
        else:                         # TurnOutcome，总是最后一项
            store(item.text) if item.is_answer else report(item)
```

**增量用于显示，结果以 outcome 为准。** 所有 `TextDelta` 拼起来不等于
`TurnOutcome.text`。本轮里每一次 LLM 调用都会流出文本，包括以工具调用结束
的那次，所以“我先看一下文件”这类说明文字会作为增量到达，却不在最终文本里。
最终文本也可能是没有任何增量带过的字符串：`[No response]` 占位、中止说明或
`[LLM API error: …]`。增量拿来显示；要保存或据以行动的取 `TurnOutcome.text`，
并先用 `is_answer` 检查。

**提前离开时要关闭它。** 单用 `break` 不会关闭异步生成器：它要等被垃圾回收
或事件循环关闭时才关闭，只要还有引用持有它，本轮就不会结束：它一直流到队列满（64 个增量），然后停在那里等待，同时一直占着 agent，之后的轮次会抛 `TurnInProgressError`。`aclosing(...)`
在退出时确定地关闭它。关闭流，或取消
消费它的任务，都会取消本轮，并像被取消的 `arun()` 一样有界地等待清理。这样
取消的一轮不会再产出任何东西；本轮结束后 `agent.last_turn` 会记下它。关闭流时
还在排队等 worker 的一轮根本不会开始，`agent.last_turn` 不会为它更新。

**契约的其余部分：**
- 只有本轮返回时才产出 `TurnOutcome`：有答案的、没有答案的（`is_answer` 为假，
  例如 `llm_error`），或被取消的（`status="cancelled"`）。抛出异常的一轮不产出
  结果：异常在已流出的文本之后从迭代器抛出，`agent.last_turn` 以
  `status="error"` 记下它。
- 结果是本次调用的，即使在你读取之前同一个 agent 上另一个调用方的轮次已经
  跑过。`agent.last_turn` 是最近一轮的。
- 和 `arun()` 一样一次只跑一轮：同一个 agent 上的第二轮在 worker 开始执行时
  从迭代器抛出 `TurnInProgressError`（`arun` 线程池忙时可能先等一会儿）。
  被拒绝的流不会收到正在运行那一轮的任何内容；它没有开始任何一轮，所以
  `agent.last_turn` 不会为它更新。
- `cancellation_token=` 会关联到流自己的 token，取消它就结束本轮；流结束时
  解除关联。关联是单向的：关闭流而取消的一轮不会取消你的 token，所以要看
  结果的 `status`。
- 队列和 `events()` 一样有界：消费方不读时本轮会变慢，内存不会增长。
- 流通过订阅 agent 的 transport 接入，从不替换它，所以确认和 replay 都不受
  影响。transport 没有 `subscribe()` 时，`astream()` 在调用时、本轮开始前就
  抛 `TypeError`。`NullTransport` 和 `SdkTransport` 都支持订阅。继承它们并
  覆盖 `emit()` 的子类必须调用 `super().emit()`：否则任何事件都到不了流，
  `astream()` 会在本轮结束后抛 `RuntimeError`，不产出结果（`agent.last_turn`
  里有）。
- 不包含：reasoning 文本、工具和权限事件（仍在 `events()` 上），以及子
  agent 的文本——子 agent 运行在自己的 transport 上。
- `TextDelta` 和 `TurnOutcome` 不是 `HostEvent` 成员，不投影进 replay，也不
  在 `docs/schema/host.events.v3.json` 里；文本已经通过内部流进入 replay。

## 压缩（`Agentao.compact`）

```python
outcome = agent.compact()                              # 一次手动压缩
outcome = agent.compact(reason="api_overflow")         # 代表溢出恢复阶梯
```

返回 `CompactionOutcome`（`agentao.compaction.types`）—— `status` 取
`success | cancelled | failed | skipped`，`detail` 指明具体是哪一种
（`circuit_open`、`history_too_short`、`nothing_to_shed`、`too_little_to_shed`、`no_safe_split`、`summary_empty`、
`summary_truncated` …）。
**除 `success` 外，任何状态下历史都逐字节不变。** 两个 token 字段都**不含**
system prompt，没有估算的路径上为 `None`。

`reason` 选的是**适用哪条策略**，不只是一个标签：`manual_cli`（默认）与
`api_overflow` 会以半开探针的身份穿过已打开的熔断器；`compression_threshold`
则被它暂停。`compact()` 的类型只接受这三个值（`agentao.compaction.types`
里的 `ManualCompactionReason`）；运行时并不检查 `reason`。

**`ContextManager.compress_messages()` 是内部变换，不是这个。** 它的签名和返回
类型都保留，但它只交回一个裸列表——说不出有没有变、也说不出为什么没变——而且
**绕过** host 控制面（`PreCompact` 分发）与熔断器的探针策略。它没有被废弃，只是
对 host 代码来说层级不对。

### 否决或替换一次压缩

两层，按此顺序征询。**任一层否决即否决。**

**命令 hook** —— `PreCompact` hook 在 stdout 打印下面这段即可取消：

```json
{"hookSpecificOutput": {"compactionDecision": "cancel",
                        "compactionDecisionReason": "重构做到一半"}}
```

**第一个 cancel 生效**，随后的 hook 不再 fork。键名是 `compactionDecision`，
不是 `permissionDecision`——一个 agentao 里从未存在过的键，任何脚本都不可能
误产出它，这正是**不需要任何 opt-in 开关**的完整理由。**凡不是显式 `cancel`
的一律按 allow 处理**，包括未知取值（会记日志）：一个笔误不该能把压缩一直
拦到上下文炸掉。exit code 2 仍不予采纳。hook **不能**提供摘要文本——它没有
信任边界，而摘要文本会永久改写历史。

**`compaction_controller=`**（仅关键字构造参数，至多一个）：

```python
def controller(ctx: CompactionDecisionContext) -> CompactionDecision:
    if ctx.kind == "full" and ctx.messages_to_summarize > 200:
        return CompactionDecision("provide_summary", summary=my_summary())
    return CompactionDecision("allow")

agent = Agentao(..., compaction_controller=controller)
```

`ctx` 带的是计数、预算和近期读过的路径，**从不带消息正文**。它是一道脱敏边界，
且永不序列化；需要正文的 host 自己读 `agent.messages`。`provide_summary` 只在
`ctx.can_provide_summary`（即 `kind == "full"`）时合法。

契约是 **fail-open，而且这是硬规则**：抛异常、返回 awaitable（v1 是同步的）、
未知 `action`、或 `provide_summary` 不带文本，一律按 allow 处理并告警。六个压缩
入口里有**三个就是 API 溢出恢复阶梯**，controller 里逸出一个异常会把「上下文太长」
变成「这一轮直接崩」。没有超时——它挂住就挂住这一轮，和 host 其它回调一样。

host 摘要在提交前会被校验（非空、是 `str`、不超过 `ctx.max_summary_tokens`、
不含摘要结束标记）。不合格的会被拒绝，然后**内建摘要器照跑一次**，就当 host 说了
`allow`；`outcome.detail` 记下是哪一项没过。**熔断器计的永远是内建摘要器的失败**，
所以一个坏 controller 绝无可能把自动压缩关掉。

**取消在各入口分别意味着什么。** 所有情况下历史都逐字节不变。

| 被取消的 | 结果 |
|---|---|
| 微压缩 | 跳过这一趟；不报错；本轮不再问 |
| 阈值压缩 | 本轮不再问；若 API 随后真的溢出，会**再问一次**，`reason=api_overflow`——那是另一个问题 |
| 溢出后的独立裁剪（0.5.20+） | 完整压缩找不到切点或失败时（被取消时不会），以 `kind=microcompact`、`reason=api_overflow` 询问。自 0.6.0 起，完整压缩成功、重发仍溢出，且裁剪工具结果比最小历史缩减得更多时，也会询问。每次溢出最多问一次。`tool_results_to_clip` 可能包含模型还没读过的结果，自 0.6.0 起也包含最近 5 条。取消后返回 provider 最近一次的错误 |
| API 溢出（两级都是） | 把 provider 最近一次的 context-length 错误返回给调用方，**不会**悄悄落到 `messages[-2:]` |
| 无信息的 `413`（0.5.17+） | 把 provider 的 `413` 返回给调用方。正文既不说 token 溢出、也不提图片的 `413` 同样以 `reason=api_overflow` 询问，但只压缩一次、重试一次：不进入最小历史裁剪，也不单凭这个错误删除图片。自 0.5.24 起，说明请求体字节上限的 `400`（`decoded body exceeds N bytes`，OpenCode Go）也这样处理 |
| 手动 `/compact` | 报 cancelled；紧接着重试会照常分发（它从不进闩锁） |

**不接受任意替换消息列表**：agentao 的历史是扁平列表，`tool_calls[*].id`
必须逐字节往返；host 交回一条孤儿 tool result 就会造出 provider 拒收的请求，
而那时历史已经被销毁了。

### 两个上下文窗口

| | 含义 | 谁写 |
|---|---|---|
| `context_manager.max_tokens` | host **配置的**值 | host（`max_context_tokens=`、`/context limit`、ACP `contextLength`） |
| `context_manager.effective_max_tokens` | `min(configured, observed, reported)` | 派生，只读 |
| `context_manager.observed_limit` | **provider 自己声明的**窗口，从溢出错误里学到 | agentao |
| `context_manager.reported_limit` | **provider 的 Models API 给出的**窗口（`max_input_tokens`），从 `llm.model_input_limit` 实时读取；没被告知时为 `None` —— 目前只有 `anthropic-messages` 线路会查，且是在为某个模型发出第一个请求时才查，在那之前为 `None` | agentao |

**所有内部预算**——压缩阈值、微压缩带、摘要输入预算、`usage_percent`——都以
**effective** 窗口计。**`get_usage_stats()['max_tokens']` 与 ACP
`session/set_model` 的回显仍返回 configured**：前者是为了不动既有读者，后者是因为
`session/set_model` 是 setter，回显必须等于刚写进去的值，否则客户端会把 agentao 的
自愈读成一次写入失败。`effective_max_tokens`、`observed_limit`、
`observed_limit_provenance`、`reported_limit` 都是 `get_usage_stats()` 上的**新增**键。

宿主要显示用量时，请调用 `agent.get_context_usage()`（0.6.2）。它返回
`estimated_tokens`、`token_count_source`（`api` 或 `local`）、`max_tokens`、
`effective_max_tokens`、`usage_percent`、`message_count` 和 `token_breakdown`
（`system`、`messages`、`tail`、`tools`、`total`）。分项始终是对下一次请求的本地
估算，所以它的 `total` 可以与 `estimated_tokens` 不同。`get_usage_stats()` 里的
压缩诊断信息不在其中。

两个学到的上限都只能**收窄** —— Models API 报出比 host 配置更大的窗口，不构成去用它的理由。
observed 只能**收窄**：provider 在 N 上拒绝，是关于 N 的证据，不是越过 host 上限的
许可。切模型或切端点时它会被丢弃（并告警：新模型的窗口尚未验证）；单纯轮换凭据则
保持不动。

**这个解析拒绝猜。** 大多数溢出消息带**两个**数字——请求大小和上限——所以每条模式
都锚在**点名上限**的那句话上；越界值不采纳；**两条模式给出不同答案时什么都不采纳**。
它唯一的输入就是一次溢出错误，所以它**挡不住第一次**掉进恢复阶梯，只能减少之后再掉
进去的次数。

## 能力协议（`agentao.host.protocols`）

嵌入宿主通过向 `Agentao(filesystem=..., shell=..., mcp_registry=..., memory_manager=...)`
注入这些 `Protocol` 类型来重定向 IO。该子模块是协议及其值类型的稳定
re-export；**请始终从 `agentao.host.protocols` 导入，不要伸手到内部
的 `agentao.capabilities.*`**（后者是内部实现，可能会移动）。

```python
from agentao.host.protocols import (
    FileSystem, ShellExecutor, MCPRegistry, MemoryStore,
    FileEntry, FileStat, ShellRequest, ShellResult, BackgroundHandle,
    LaunchRequest, LegacyLaunch, WindowsLaunch,
    ShellSpec, ShellSpecProvider, ShellBlock, ShellDialect, Exhausted, AbsPath,
)
```

| 符号 | 用途 |
|---|---|
| `FileSystem` | 文件系统 IO 的协议（`read_bytes`、`read_partial`、`open_text`、`write_text`、`list_dir`、`glob`、`stat`、`exists`、`is_dir`、`is_file`）。`write_text` 带一条原子性要求——见下文。 |
| `ShellExecutor` | Shell 执行 + 后台句柄的协议。 |
| `MCPRegistry` | 运行时使用的 MCP 服务器/工具发现协议。 |
| `MemoryStore` | 宿主自己保存会话摘要的存储协议。其中长期记忆和复审队列的方法已弃用：0.6.0 不再调用，0.7.0 移除。 |
| `FileEntry`、`FileStat` | `FileSystem` 实现返回的值类型。 |
| `ShellRequest`、`ShellResult`、`BackgroundHandle` | `ShellExecutor` 实现的值类型。`ShellResult.stdout_omitted_bytes` / `stderr_omitted_bytes`（默认 `0`）表示某个流有多少字节没有保留，`stdout_omitted_at` / `stderr_omitted_at`（默认 `0`）表示它们在 `stdout` / `stderr` 中的字节偏移——`0` 表示在最前面，所以只保留尾部的执行器只需设置字节数。本地执行器每个流保留开头和末尾各 512 KiB，工具会在缺口所在的位置标出。`ShellRequest.cancellation_token`（默认 `None`）是这一轮的 `CancellationToken`：它触发时，本地执行器终止整个进程树，并返回 `ShellResult.cancelled=True`（默认 `False`）；忽略它的执行器照旧把命令运行到结束或超时。 |
| `LaunchRequest` 及其成员 `LegacyLaunch` / `WindowsLaunch` | `ShellRequest.launch` 携带的内容——见下文。 |
| `ShellSpec`、`Exhausted`、`ShellSpecProvider` | 执行器可选声明的解释器——见下文。 |
| `ShellBlock`、`ShellDialect` | 用户级 shell 配置与语法词汇，供自行解析 spec 的宿主使用。 |
| `AbsPath` | 上述类型书写路径用的 `NewType` 别名。 |

### `ShellRequest` 携带的是一次启动，不是一个命令串

**破坏性变更。** `ShellRequest` 不再有 `command`、`cwd`、`env` 三个字段，而是一个可判别的
`launch: LaunchRequest`（外加不变的传输字段 `timeout` 与 `on_chunk`）。请读 `request.launch`。
`request.command` 与 `request.cwd` 作为只读投影保留，仅供显示与日志；**`request.env` 已删除** ——
环境是 `launch.env`，一份执行器**原样设置**而不是自行计算的完整映射。

除非宿主配置了指定解释器，载荷都是 `LegacyLaunch`，它逐字段就是过去请求上的那三个，外加一个可选的
`executable`：

```python
def run(self, request: ShellRequest) -> ShellResult:
    launch = request.launch
    if isinstance(launch, LegacyLaunch):
        return self._spawn(
            launch.command, cwd=launch.cwd, env=dict(launch.env),
            shell=True, executable=launch.executable,   # None 表示保留你自己的默认
        )
    # WindowsLaunch：用 launch.command_line 启动 launch.application_name，中间不经过 shell。
    ...
```

`launch.executable` 是用户在 `shell` 块里点名的解释器，它必须压过执行器本来会选的那个 ——
这条设置的全部内容就是这个。`None` 表示「保留你自己的默认」。

`WindowsLaunch`（`application_name` + `command_line`）是 PowerShell 启动产出的形状：映像按路径固定，
而不是在启动时按名字解析；命令行原样传入。

### 声明解释器（可选）

执行器可以额外实现 `ShellSpecProvider` —— 一个回答 `ShellSpec | Exhausted` 的 `shell_spec` 属性 ——
因为只有它知道 Docker 或远端目标真正启动的是哪个解释器。它刻意**不是** `ShellExecutor` 的成员
（`runtime_checkable` 的 Protocol 上放非方法成员会让 `issubclass()` 直接抛错）。什么都不声明的执行器
被读作报告今天的平台默认，因此既有宿主原样可用。

声明了 `ShellSpec` 的执行器同时定下两半：`dialect` 是命令地板扫描时用的语法、也是提示词里 shell 指引
所说的语法；`interpreter` 是启动的绝对路径（`None` 表示用平台自己的答案）。`Exhausted` 是拒绝的那一支 ——
本平台跑不了的方言，或者没人安装的 PowerShell —— 之后每次 shell 调用都以该理由被拒，而不是回落到别的解释器。

替换**shell 工具本身**（用 `extra_tools` 注册一个名为 `run_shell_command` 的工具）的宿主必须在工具上
暴露 `shell_spec`：命令地板正是按这个名字挂钩的，注册会拒绝一个说不出自己方言的替代品 ——
用一种 shell 的模式去扫另一种 shell 的语法，返回的是一个干净的结果。

`Local*` 默认实现（如 `LocalFileSystem`、`LocalShellExecutor`）保留在
`agentao.capabilities` 中，因为它们是参考实现而非对外注入面的一部分。

### `FileSystem.write_text` 必须原子地替换

**替换已有内容**的实现必须给调用方一次原子替换：读者要么看到旧内容、
要么看到新内容，绝不能看到被截断或写了一半的文件。Agentao 跑在一个它
控制不了的宿主进程里，所以"先截断再写"会留出一个窗口——一次 Ctrl+C、
一次 OOM kill 或一个 `kill` 就会毁掉用户的文件。这是对**你自己的**实现
提出的要求，不只是对默认实现。

`LocalFileSystem.write_text` 是参考做法，其中两个可观测行为对包装或审计
文件系统的宿主有影响：

- 它会在目标所在目录里暂存一个**同级临时文件**，命名为
  `.{name}.*.tmp`，然后 `os.replace` 换入。审计包装层、文件 watcher 和
  虚拟文件系统看到的是这一对 create/rename，而不是对目标路径的一次写。
- **只读目标会抛 `PermissionError`。** `os.replace` 只需要*目录*的写
  权限，所以原子写本来会悄悄覆盖一个 `chmod 444` 的文件——而旧的直写
  路径是会拒绝的。这次拒绝是显式且刻意的。

有两种情况仍走直写路径，因为它们都不可能破坏已有内容：`append=True`，
以及目标尚不存在。

范围说明：这关掉的是*进程死亡*窗口。它没有 fsync，所以掉电级别的持久性
仍归宿主负责。

## Replay 投影（`agentao.host.replay_projection`）

Harness 事件流和 replay JSONL 是同一组事实的两种视图。本子模块把它们
桥接起来，让嵌入宿主只用维护一份审计产物，而不是两条平行流。

```python
from agentao.host.replay_projection import (
    HostReplaySink,
    replay_payload_to_host_event,
    host_event_to_replay_kind,
    host_event_to_replay_payload,
)
```

| 符号 | 用途 |
|---|---|
| `HostReplaySink(recorder, *, stream=None, turn_id_provider=None, skip_session=None)` | 正向投影。`Agentao.start_replay()` 会自动接线，宿主应走这条路。`stream=` 接受的是 `EventStream`，而 `Agentao` 把自己的那个设为私有；不传它时 sink 处于拉取模式，用 `agent.add_host_event_observer(sink.record)` 喂给它。之后每个发布的 `ToolLifecycleEvent` / `SubagentLifecycleEvent` / `PermissionDecisionEvent` 会被写入 `recorder` 作为一条 v1.2 replay 事件。写入失败仅记 WARNING 后吞掉——审计存储坏了不能拖垮运行时。`skip_session(session_id) -> bool` 对回答 `True` 的已观察事件不做记录；`start_replay()` 传入的那个会跳过转播的子代理事件（0.5.17）。 |
| `replay_payload_to_host_event(kind, payload)` | 反向投影。把一行 replay JSONL 还原回 `HostEvent` Pydantic 模型。会先剥掉 sanitizer 注入的可选元字段（`redaction_hits`、`redacted`、`redacted_fields`），让被脱敏过的事件仍能通过公共模型的 `extra="forbid"` 校验。 |
| `host_event_to_replay_kind(event)` / `host_event_to_replay_payload(event)` | 较底层的两个辅助函数，给 sink 与测试使用。分别返回 `None` / `model_dump(mode="json")`。 |

`Agentao.start_replay()` 会自动以 agent 的 `EventStream` 实例化
`HostReplaySink`；`end_replay()` 负责 detach 并清空。宿主应走这条路：
自己构造 sink 需要 `ReplayRecorder`（来自 `agentao.replay`，不在宿主接口面上），并通过 `agent.add_host_event_observer(sink.record)` 喂给它，因为 `Agentao` 把自己的 `EventStream` 设为私有；这样只记录宿主事件，不记录 `start_replay()` 通过 transport 适配器另外记录的 LLM 和工具轮次。不传 `turn_id_provider=`（`start_replay()` 从该适配器取得）时，写入的行带的是运行时自己的轮次 id，replay 读取端会把它们当成单独的轮次分组（`SubagentLifecycleEvent` 不带轮次 id，它的行不属于任何轮次）。
`start_replay()` 只在 replay 开启时记录。裸 `Agentao(...)` 起始时 replay 关闭，所以它的
`start_replay()` 返回 `None`：可以在构造时传
`replay_config=ReplayConfig(enabled=True)`（来自 `agentao.replay`），
也可以先在本项目的设置（`~/.agentao/project_settings.json`）里打开 `replay.enabled`，再调用
`agent.reload_replay_config()`。`build_from_environment()` 会替你读这个文件。

落盘形状就是公共 Pydantic 模型的 `model_dump(mode="json")`——与 v1.2
replay schema `oneOf` 判别器匹配的字节完全一致。版本兼容契约见
[`docs/reference/replay-schema-policy.md`](replay-schema-policy.md)。

## 类型门槛

`agentao.host` 在 `mypy --strict` 下保持干净：

```
uv run mypy --strict --package agentao.host
```

CI 的 `Typing gate` Job 在每个 PR 上强制执行。下游项目对自己代码运行
`mypy --strict` 时，可从这一接口面继承到干净的类型；
`tests/test_host_typing.py` 还包含一个模拟下游消费的脚本，覆盖每个
公共名称。

`Agentao` 自己的公开方法和属性也都有类型标注，包括 `events()` 和
`active_permissions()`，所以严格模式下的宿主从第一个调用起拿到的就是
契约里的类型，而不是 `Any`。同一个测试里的第二个消费者用
`mypy --strict --follow-imports=silent` 调用这些方法；`agentao.agent`
本身不受 `--strict` 约束。

## Schema 快照策略

每个发布版都附带一份签入仓库的 JSON schema 快照：

- `docs/schema/host.events.v3.json` —— 事件 + 权限
- `docs/schema/host.acp.v1.json` —— ACP 负载

`tests/test_host_schema.py` 会从 Pydantic 模型重新生成 schema，
并使用规范化 JSON（`json.dumps(..., sort_keys=True)`）逐字节比对快照。
任何会改变线格式的模型变更，必须在同一个 PR 内同时更新模型与快照。

兼容性规则：

- 增加可选字段：向后兼容。
- 删除字段、重命名字段、变更枚举值或字段语义：必须升 schema 版本并
  写发布说明。
- 公共事件**不得**直接复用内部 `AgentEvent.data` 负载；脱敏/裁剪在
  `agentao/host/projection.py` 内统一进行。
- 公共摘要字段（`summary`、`task_summary`、`reason`）必须经过脱敏与
  截断，永远不得携带原始用户输入、工具参数、工具输出或策略内部细节。
- 所有时间戳采用规范化的 `Z` 后缀，例如 `2026-04-30T01:02:03.456Z`，
  `+00:00` 偏移格式被有意拒绝以保持快照稳定。

## 运行时身份契约

公共事件依赖一组稳定的 id 字段。生成与归一化辅助函数位于
`agentao/runtime/identity.py`，并已在计划、执行、权限决策与子 Agent
派生的运行时边界完成接入。

| 字段 | 来源 |
|---|---|
| `session_id` | 优先使用持久化会话 id；构造时分配 UUID4 兜底。 |
| `turn_id` | 在 `agentao/runtime/turn.py` 入口生成 UUID4，对应一次用户提交的 Agent 循环。 |
| `tool_call_id` | 优先使用 LLM 提供的 id；缺失时生成 UUID4，并在计划阶段一次性归一化复用。 |
| `decision_id` | 每次权限决策生成一个 UUID4。 |
| `child_task_id` / `child_session_id` | 在子 Agent 派生时捕获，不在结束时回溯推断。每次运行两者都有（0.5.17 起）。`SubagentLifecycleEvent` 自身的 `session_id` 是父代理的。 |
| `parent_tool_call_id` | 启动这次子 Agent 运行的父代理 `agent_*` 调用的 `tool_call_id`（#580）。派生时设置，终态事件沿用。 |

`tool_call_id` 的唯一性范围是 `(session_id, turn_id, tool_call_id)`；
不假设提供方生成的 id 全局唯一。

## 事件订阅语义

`Agentao.events(session_id: str | None = None)` 返回 `HostEvent`
的异步迭代器。传 `session_id=` 进行过滤；传 `None` 订阅本 `Agentao`
实例下所有会话。

- 同会话顺序保证保留。
- 同一个 `tool_call_id` 内，`PermissionDecisionEvent` 必须在
  `ToolLifecycleEvent(phase="started")` 之前发出。
- 跨会话的全局顺序不做保证。
- 在订阅之前发出的事件直接丢弃 —— **不重放**。中途订阅的消费者只能
  接收到未来事件。
- 背压由宿主拉动；实现不会无界扩张队列；订阅队列满时，生产者会针对
  匹配的事件阻塞。
- 取消迭代器必须释放队列/订阅资源。
- MVP 每个 filter 仅允许 **一个 async 迭代器** 消费者
  （`Agentao.events(session_id=…)`）。如果第一个迭代器已开始迭代且未
  关闭，同 filter 的第二个迭代器会在它第一次迭代时（而不是调用
  `agent.events()` 时）抛出 `StreamSubscribeError`。多 sink 扇出（审计 / 指标 / replay）
  请使用同步 observer，见下文
  [同步 observer 扇出](#同步-observer-扇出)。

下表只描述 async 迭代器投递；observer 投递独立，见下一节。

| 状态 | 语义 |
|---|---|
| 无订阅者 | 公共事件直接丢弃，不阻塞 Agent 循环。 |
| 事件已发出后才出现订阅者 | 不重放，仅接收未来事件。 |
| 订阅队列有容量 | 按发射顺序入队匹配事件。 |
| 订阅队列已满 | 阻塞生产者直到出现容量或流被取消。 |
| 订阅取消 / 迭代器关闭 | 释放队列资源；后续事件遵循 "无订阅者" 行。 |

### 同步 observer 扇出

当宿主需要把每个事件投递到多个轻量 sink（审计日志、指标计数、
replay 记录器、调试打印）时，"单消费者 async 迭代器" 并不是合适
的工具——直接在 agent 上注册同步 observer。

```python
def audit(event: HostEvent) -> None:
    audit_log.write(event.model_dump_json())

def metrics(event: HostEvent) -> None:
    counter.labels(event.event_type).inc()

agent.add_host_event_observer(audit)
agent.add_host_event_observer(metrics)
```

语义：

- Observer 在 **生产者线程内联** 执行，先于 async 订阅者收到。回调
  必须便宜、不阻塞——任何阻塞 observer 都会对所有 emit 点形成压力。
- Observer 数量 **无上限**；一个事件按注册顺序广播到每个回调。
- Observer 抛出的异常会被捕获、WARNING 级别记录然后丢弃——一个坏
  sink 不会拖垮 runtime。
- Observer 收到 **全部** 事件（无 per-observer filter）；如需过滤，
  在回调内自行检查 `event.session_id`。
- `agent.remove_host_event_observer(callback)` 用于解除注册；幂等，重复调用安全。

`HostReplaySink` 就是这套机制的典型用户——见上文
[Replay 投影](#replay-投影agentaohostreplay_projection)。

## 想要更细粒度的事件？内部 `Transport` 通道

上面这套 host contract **故意保持窄**——三类 Pydantic 事件家族、有
版本化 schema 快照、有稳定性承诺，外加通过 `astream()` 送达的 assistant 文本。除此之外还有一条**更宽**的事件
通道：内部 `Transport` / `AgentEvent` 流。需要更细可视化（LLM 调用
用量、内存写删、hook 触发、skill 切换、上下文压缩）的宿主，可以在
构造时挂回调：

```python
from agentao import Agentao
from agentao.transport import SdkTransport

events = []
transport = SdkTransport(on_event=events.append)
agent = Agentao(transport=transport, ...)

# 一轮结束后：
for ev in events:
    print(ev.type, ev.data)            # ev 是 AgentEvent dataclass
    wire = ev.to_dict()                # {"type", "schema_version", "data"}
```

### 当前 `Transport` 都流些什么

权威清单见 `agentao/transport/events.py::EventType`。截至目前：

| 家族 | 成员 |
|---|---|
| Turn / loop | `TURN_START`、`TURN_BEGIN`、`TURN_END` |
| 工具执行（原始） | `TOOL_START`、`TOOL_OUTPUT`、`TOOL_COMPLETE`、`TOOL_RESULT` |
| LLM 调用 | `LLM_CALL_STARTED`、`LLM_CALL_COMPLETED`、`LLM_CALL_DELTA`、`LLM_CALL_IO`、`LLM_TEXT`、`THINKING` |
| 子 Agent（原始） | `AGENT_START`、`AGENT_END` |
| 交互 | `TOOL_CONFIRMATION`、`ASK_USER_REQUESTED`、`ASK_USER_ANSWERED` |
| 历史 | `BACKGROUND_NOTIFICATION_INJECTED`、`COMPACTION_STARTED`、`CONTEXT_COMPRESSED`、`COMPACTION_SETTLED`、`SESSION_SUMMARY_WRITTEN`、`IMAGES_REMOVED` |
| Memory | `MEMORY_CLEARED`（`MEMORY_WRITE` 和 `MEMORY_DELETE` 自 0.6.0 起不再发出） |
| Runtime 状态 | `SKILL_ACTIVATED`、`SKILL_DEACTIVATED`、`MODEL_CHANGED`、`PERMISSION_MODE_CHANGED`、`READONLY_MODE_CHANGED`、`PLUGIN_HOOK_FIRED` |
| 错误 | `ERROR` |

**两个压缩事件要一起读。** `CONTEXT_COMPRESSED` 只描述**真的改动了历史**
的那次压缩，且在改动之后发出。`COMPACTION_SETTLED` 是**一次压缩尝试**的终态
事件，被否决和失败的那些也在内（`status` 取 `success | cancelled | failed`）。
`skipped` 的尝试**两个都不发**，这是有意的：四类 skipped 里有三类**每轮迭代
都会重新触发**，一次一个事件就不是信号而是事件风暴。因**轮次本身被取消**而放弃
的尝试（自 0.5.5 起）同样两个都不发：历史没有改动，结局属于这一轮，按已取消的轮次
上报。`status: "cancelled"` 仍然只表示 hook 或 `compaction_controller` 否决了这次尝试。

两者的 token 字段是**不同单位，正因如此才取了不同的名字**。
`CONTEXT_COMPRESSED` 的 `pre_est_tokens` / `post_est_tokens` 量的是
`[system prompt] + messages`；`COMPACTION_SETTLED` 的
`pre_tokens_history` / `post_tokens_history` 只量消息列表本身。**不要把它们
接到一起。** 在 API 溢出的两级和微压缩上两者都是 `null` —— 在那些路径上补齐
它们意味着在最贵的时候做全量历史估算。

**`COMPACTION_STARTED`**（`trigger`、`kind`、`reason`；0.5.12+）在 `full` 压缩调用
摘要器（最慢的一步）之前发出，让 UI 能显示“正在压缩”而不是“正在思考”。只在这时
发出：微压缩和 `minimal_history` 不发（不调用模型），尝试在摘要之前被跳过、否决
或拒绝时不发，`compaction_controller` 自己提供摘要时也不发。每个开始之后都会有
同一次尝试的 `COMPACTION_SETTLED`（`success` 或 `failed`），除非这一轮在此期间
被取消——所以恢复 UI 不要依赖等到结束事件。它只是实时信号，不记入 replay；耗时
由 `COMPACTION_SETTLED.duration_ms` 给出。

**`IMAGES_REMOVED`**（`reason`、`images_removed`、`message_indices`）表示历史里的
图片部分被替换成了一段说明文字：服务商拒收了某张图片（`provider_rejected`；服务商
不会指明是哪一张，所以全部移除，这一轮以报错结束），或模型不接受图片输入
（`model_unsupported`；这一轮去掉图片后重试）。这是这次改写的唯一记录：
`LLM_CALL_DELTA` 只带这一轮新增的消息。

**前台 sub-agent 运行的 `child_task_id`**（0.5.17 起，#578）。每次运行有一个 id，
带在它的 `AGENT_START` 和 `AGENT_END` 上，也带在它转发给父代理的每个子事件上：
`TURN_START`、`TOOL_CONFIRMATION`、`TOOL_START`、`TOOL_OUTPUT` 和 `TOOL_COMPLETE`。
父代理自己的事件从不带它，所以这个键也能把转发来的子事件和父代理的事件区分开。
有 host 事件流时，这次运行的公开 `SubagentLifecycleEvent` 带同一个 id，两个通道可以
按它关联。请按这个 id 配对一次运行的事件，不要按 agent 名字。它是受支持的增量字段，
有测试钉住，但不在任何 schema 快照之内。回放的 `subagent_started` /
`subagent_completed` 行不记录它，但 `start_replay()` 经 `HostReplaySink` 写入的
`subagent_lifecycle` 行带同一个 `child_task_id`。ACP 客户端收不到它，后台
sub-agent 也不发这些事件。
`build_compat_transport` 的旧式回调也收不到它，只有 `confirmation_event_callback` 拿到的事件带着它。transport 事件不能把这次运行关联到父代理自己的 `agent_*` 工具调用。公开的
`SubagentLifecycleEvent` 可以：见下面的 `parent_tool_call_id`。

**`SubagentLifecycleEvent` 上的 `parent_tool_call_id`**（0.5.17 起，#580）。
sub-agent 运行的每个 phase 都带父代理那次 `agent_*` 调用的 `ToolLifecycleEvent`
的 `tool_call_id`，所以 host 按它关联调用和运行，不再按顺序配对。后台运行带启动它的
那次调用的 id，尽管那次调用在启动时就已结束。只有不经工具执行器启动的运行（例如直接调用
`AgentToolWrapper.execute()`）才是 `None`。这个字段在封闭模型上，所以在
`host.events.v3.json` 和 replay 1.6 里。transport 的 `AGENT_START` / `AGENT_END`
不带它。

**每次 sub-agent 运行都有 `child_session_id`**（0.5.17 起）。每次运行（前台和后台）
都有自己的 session id，在 `spawned` 之前生成。两个生命周期事件都把它带在
`child_session_id` 上，子代理自己的 host 事件也用它作 `session_id`。此前这个字段
总是 `None`。生命周期事件本身保持父代理的 `session_id`，所以
`events(session_id=<父代理>)` 仍能看到每次运行的开始和结束。父代理的 `events()`
流不带子代理自己的事件，除非 agent 用 `relay_subagent_events=True` 构建（见下）：子代理把它们发布在自己的流上。子代理建成之前就结束的运行
（启动前就被取消的后台运行，或构建失败）在两个事件上仍带它预留的 id，那个 session
里没有任何事件。

**转播子代理事件**（0.5.17 起，可选开启）。用 `Agentao(..., relay_subagent_events=True)`
构建后，子代理发布的每个 host 事件（`ToolLifecycleEvent`、`PermissionDecisionEvent`）
都会原样转播到父代理的 `events()` 流上，`session_id` 是这次运行的 `child_session_id`。
前台和后台运行都会转播。开关在构造时确定。
- **谁能看到：** `session_id=None` 的订阅者能看到。只订阅父代理 session 的看不到。
  只订阅某个子 session 的能收到子代理的事件，但永远收不到生命周期事件，因为它们在父代理的
  session 里。
- **顺序：** 对于在 `spawned` 之前就存在、并且一直开着的 `session_id=None` 订阅，
  一次运行的事件按 `spawned`、它的子 session 事件、它的终态事件的顺序到达。agent 在事件循环之外运行时（`arun()`，或在另一个线程上调用 `chat()`）这一点成立。在 `events()`
  绑定的循环线程上调用 `chat()` 没有这个保证，超过队列上限的事件还会被丢弃：请用 `arun()`。
- **晚到的订阅者：** `events()` 不补发历史，所以看到 `spawned` 才订阅，可能漏掉子代理
  最早的事件。请一开始就订阅一次。
- **背压：** 转播在子代理的线程上运行，所以消费者慢会拖慢子代理，和拖慢父代理一样。
- **Replay** 不记录转播事件，所以开关开或关，replay 文件里的行都一样。计数和用量仍在终态
  `SubagentLifecycleEvent` 上。

每个 `AgentEvent` 都带 `schema_version: int` 字段；这是载荷形状变化
的**唯一**信号。它是**所有事件类型共用的单个值**，不是按载荷分版本的
——bump 一次就把全部事件一起推高，而 pin 在旧值上的消费方会因此开始
拒收本来读得懂的事件。正是这种不对称决定了**新增**字段不 bump：未知的
键忽略掉就是了，bump 却没这个退路。只有当消费方已经在读的某个名字下、
形状或语义发生了变化，才动它。

### 稳定性——真正决定怎么用的部分

|  | `HostEvent`（本合约） | `AgentEvent`（`Transport`） |
|---|---|---|
| `docs/schema/` 下有 schema 快照？ | ✅ `host.events.v3.json` | ❌ |
| 字段重命名/删除会触发版本 bump？ | ✅ 由 `tests/test_host_schema.py` 强制 | ⚠️ best-effort `schema_version` bump —— 全局的，一动就动所有事件类型 |
| 有脱敏/投影层？ | ✅ `agentao/host/projection.py` 剥掉原始 input/output | ❌ 原始载荷（LLM_CALL_IO 可含完整 prompt 与工具 I/O） |
| 发布前跨版本兼容性审计？ | ✅ 是发布检查表项 | ❌ |
| 适合走长期稳定的 wire 协议？ | ✅ | ⚠️ 仅当你 pin 住 `schema_version` 并自负升级路径 |

### 什么时候用哪个

- **审计、合规、计费、第三方 UI：** `HostEvent`。schema 就是合约。
- **流式显示答案的聊天 UI：** `astream()`，旁边用 `events()` 看工具活动。
- **本进程诊断、开发面板、replay 抓包、自家团队用的成本看板：**
  `Transport` / `AgentEvent`。挂上去成本低、无投影开销、所有内部
  事实都能拿到。
- **同时用：** 很常见——用 `agent.add_host_event_observer` 挂观察者喂稳定
  sink，加一个 `SdkTransport(on_event=...)` 喂 firehose。两条路径
  独立运行、互不干扰。

### 回答 MCP Skills 闸门发起的确认（`gate_note`）

加载了 MCP skill 时，部分确认是**闸门确认**：激活 MCP skill、`run_shell_command`、启动能运行 shell 命令的子代理，以及对其他服务器调用
`read_mcp_resource`（`docs/design/mcp-skills.md`）。闸门确认需要一个人来回答，而且只对这一次调用有效。在 `confirm_tool` 里读取
`agentao.transport.gate_note()`：

- `None`：普通确认。按原来的方式回答，包括使用已记住的"总是允许"。
- 字符串：闸门确认，字符串说明了这次调用为什么被拦。把它展示给用户；不要用已记住的"总是允许"回答，也不要记住这次的回答。已记住的"总是拒绝"仍然可以拒绝。

```python
from agentao.transport import NullTransport, gate_note

class MyTransport(NullTransport):
    def confirm_tool(self, name, description, args):
        note = gate_note()
        if note is None and name in self.always_allowed:
            return True
        return self.ui.ask(name, note or description, args)  # note 有值时不要保存结果
```

`gate_note()` 是线程局部的：前台子代理的确认在子代理的线程上、经由父级的 transport 发起，所以要在 `confirm_tool` 内读取，不要缓存。
内置 transport 已经遵守这条规则：`NullTransport`、没有 `confirm_tool` 的 `SdkTransport`、没有 `confirmation_callback` 的
`build_compat_transport` 会批准所有确认，**唯独拒绝闸门确认**。CLI 即使在 `full-access` 下也会询问闸门确认，ACP 服务端对它只提供
`allow_once` / `reject_once`。

### 说明确认为什么被拒绝（`record_decline`，0.5.16）

`confirm_tool` 只返回 bool，所以默认情况下模型把每个 `False` 都读作一个人的"不"，结果里的收尾语会禁止任何其他路径。因为没有人能回答而拒绝的
transport 可以说明这一点：在 `confirm_tool` 里调用
`agentao.transport.record_decline(agentao.transport.APPROVAL_UNAVAILABLE)`，然后返回 `False`。模型收到的结果会说明非交互模式下无法审批，并允许改用当前权限规则允许的替代方式。`NonInteractiveTransport(policy="deny")` 就是这样做的（`agentao run --interaction-policy deny`）。

- 与 `gate_note()` 一样，它是线程局部的。请在 `confirm_tool` 内、在调用你的那个线程上调用它。在确认之外调用它不起作用。
- 闸门确认会忽略这个原因，仍返回普通的"未获批准"结果。
- 运行时只读取 `APPROVAL_UNAVAILABLE` 这一个原因。结果文本提到非交互模式，所以不要在有人明确拒绝时使用它。

### 包装 `NonInteractiveTransport`（0.5.16）

`confirm_tool` 拿不到调用 id，所以 `NonInteractiveTransport` 自己把每次确认与对应的调用配对。运行时在调用 `confirm_tool` 之前、在同一线程上发出 `TOOL_CONFIRMATION`（带 `call_id`）。`emit` 记下这个 id，该线程上的下一次 `confirm_tool` 取走它。拒绝记录或终止原因因此带上这个 `tool_call_id`，以及对应 ASK `permission_decision` 事件的 `matched_rule`。

包装它的 transport 只有同时转发这两个调用才能保持配对：先 `emit(TOOL_CONFIRMATION)`，再转发随后的 `confirm_tool`，按这个顺序同步转发，并留在运行时调用你的那个线程上。只转发 `confirm_tool`、不转发 `emit` 的包装会得到 `tool_call_id: null`，也没有规则。宿主直接调用 `confirm_tool` 时同样如此。不会按工具名猜测是哪一次调用。

### 已知缺口（两条通道目前都覆盖不到）

- **MCP server 生命周期。** Connect / disconnect / `auth_failed`
  两条通道都不发。MCP 掉线时宿主只能等工具调用开始失败才间接
  察觉。已记录在
  [PUBLIC_EVENT_PROMOTION_PLAN](../history/implementation/public-event-promotion-plan.md)。
- **LLM 速率限制信号。** Provider 端 429 只能从 `ERROR` 的文本里
  嗅出来。promote 成结构化的 `LLMCallEvent(error_type="rate_limited")`
  也在同一份 plan 里。
- **Turn 结果作为流式事件（push）。** 结果本身——模型到底答没答——已经
  可以同步拿到：`agent.last_turn` 返回一个 `TurnOutcome`（`text`、`status`、
  一套单一封闭词表的 `incomplete_reason`——`no_output`、`reasoning_only`、
  `length_truncated`、`doom_loop`、`max_iterations`、`hook_stop`、`llm_error`，
  或 `None`；`tool_count`；
  `error`；`finish_reason_missing`），`.is_answer` 把它折成一个判断。

  `finish_reason_missing` 是真正独立于那套词表的那一根轴（本文早先写它是
  「与 `max_iterations` 并列的第三根」，而 `max_iterations` 如今是词表成员、
  不再是一根轴）：这个
  turn 里至少有一次 LLM 调用结束时，provider 从未说明生成为何停止，所以
  "答案完整"这句话是 agentao 的 `"stop"` 兜底说的，不是 provider 说的。
  它**不影响** `.is_answer`——不发这个字段的服务端是每次都不发，否则每个
  turn 都会变成失败。想要严格语义的宿主自己写 `o.is_answer and not
  o.finish_reason_missing`；确知 provider 宽松的宿主继续忽略它即可。

  这是一个 **pull** 面：它回答
  "我刚 await 完的这个 turn 是怎么结束的"，覆盖 `chat()` / `arun()` 调用方、
  `agentao run` 和任何嵌入方。用 `astream()` 驱动本轮的宿主，会在流的
  最后一项拿到同一个 `TurnOutcome`。**尚未**进稳定契约的是 **push** 形态——一个
  不驱动 turn 的异步观察者可以订阅的 `HostEvent`。这个缺口现在**只剩主循环**：
  **子 agent** 的 turn 结果*已经*在公共面上了——没答出来的子 agent 会发
  `SubagentLifecycleEvent(phase="failed", error_type="incomplete:<reason>")`，
  见[子 Agent 的 `failed` 有两种形态](#子-agent-的-failed-有两种形态)。
  但**主**循环自己的 turn 仍然没有公共事件，所以这类观察者只能退回到内部
  `Transport` 的 `TURN_END`（未投射，且有上文的 `schema_version` 警告）。这条 **尚未**记录在
  [PUBLIC_EVENT_PROMOTION_PLAN](../history/implementation/public-event-promotion-plan.md)
  里；那份 plan 的范围是 `MCPLifecycleEvent` 和 `LLMCallEvent`，turn 结果
  事件属于新开一根支柱，不是范围微调。

## 非目标

- 公共 Agent 图存储 / 子孙查询 API。
- 对外的 hooks list/disable API。
- 对外的 MCP reload API。
- MCP 和 hook 的公共生命周期事件。
- 本地插件 export/import；远端插件分享。
- 外部会话导入。
- 生成的客户端 SDK。
- 超出签入快照的完整 schema 治理流水线。

这些项目刻意不纳入嵌入式 harness。CLI 可以基于相同事件构建自己的 UI，
但其本地存储与命令不会被提升为 harness API。
