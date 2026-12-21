# 5.7 插件 Hooks —— 控制平面扩展

> **本节你会学到**
> - **为什么** Hooks 单独成章——它和前六节扩展点在不同轴上
> - **8 个事件**各自的触发点和能做什么（含 Phase B 的 `Stop` 控制面）
> - **写一条规则**：`hooks.json` 字段、command vs prompt、per-event 限制
> - **裁决**：四种附件、`UserPromptSubmitResult` 与 `StopHookResult`、`matched_rule_count == 0` 的静默规则

§5.1–§5.6 都在能力平面上做文章。这一节换到另一条轴：控制平面。

## 5.7.1 它解决什么问题

前六节的能力平面（Tool / Skill / MCP / Permission / Memory / SystemPrompt）都在回答**同一个问题**：

> "怎么给 agent 加新能力？"

Hooks 在回答**另一个问题**：

> "agent 走到 X 这一步时，我能不能先看一眼 / 拦一下 / 塞点东西进去？"

前者是**能力平面**（capability plane），后者是**控制平面**（control plane）。两条轴正交——同一个 plugin 完全可以一边注册 Tool，一边挂一条 `PreToolUse` hook 来审计这个 Tool 的调用。

::: tip 怎么判断该挑哪条轴
能力平面是"agent 不知道你的业务在做什么；你写一个 X 把业务接进去"。
控制平面是"agent 已经在做某件事了；运行时把这一刻**暴露给你**，你决定是放行、阻断、还是改写"。
:::

关于格式：Agentao 的 hook 系统**对齐 Claude Code 的 `hooks.json` 格式**——在 Agentao 写的 hook 规则 Claude Code 可以直接读，反向也成立。两个例外是 `Stop` 和 `PreCompact`，它们沿用 Claude Code 的 flat snake_case 顶层 schema，而不是 Agentao 的 `{event, data}` 信封（见 `CLAUDE_FLAT_EVENTS`）。

::: warning 本章是**规则作者**视角
你会学到怎么写一条 hook 规则、它何时跑、能输出什么。

宿主侧的 hooks list / disable / hot-reload API **故意不暴露**——那部分不在 [4.7 嵌入式 Harness 合约](/zh/part-4/7-host-contract#_4-7-8-不在合约里的东西) 里。如果你在做 SaaS 平台、想给租户提供"管理 hook 开关"的能力，目前的答案是：在自己的 plugin 装载层做，**不要**绕到 `agentao.host` 里去找 API。
:::

## 5.7.2 八个事件一览

| 事件 | 触发点 | 主要能做的 |
|------|--------|-----------|
| `UserPromptSubmit` | 用户消息进入 turn 之前 | 注入上下文 / 阻断本轮 / 拒绝继续 |
| `SessionStart` | 一个 session 开启 | 初始化、写日志、加载长期上下文 |
| `SessionEnd` | session 关闭 | 清理、归档、上报指标 |
| `PreToolUse` | 工具调用前 | 拦截危险参数、审计、打 trace |
| `PostToolUse` | 工具调用成功后 | 后处理结果、写审计、改 next-step 输入 |
| `PostToolUseFailure` | 工具调用抛错后 | 错误归类、降级、决定要不要终止 turn |
| `Stop` | turn 退出（含 `final_response` / `max_iterations` / `doom_loop`） | `force_continue` 再来一轮 / `suppress_output` / `system_message` |
| `PreCompact` | 上下文压缩之前（`microcompact` / `full` / `minimal_history`） | **观察**——记录、报警，不能拦截或改写 |

来源：`agentao/plugins/models.py` 中的 `SUPPORTED_HOOK_EVENTS`。

被 `UserPromptSubmit` 钩子拦截或停止的提示词正文不会写入回放。`TURN_BEGIN` 仍包含原始输入；订阅事件的宿主及日志组件仍可能接收或保存它。 见 [6.6 · 隐私与截断](../part-6/6-observability#隐私与截断)。

::: info `Stop` 是控制点，`PreCompact` 是观测点
Phase B 落地之后，`Stop` 上的 hook 可以让 chat-loop **再发起一轮 LLM**（通过 `force_continue` + `follow_up_message`）——这是真正的**控制信号**，会改变 turn 走向。
`PreCompact` 始终是 observe-only：`outcome` 恒为 `"allow"`，你可以记录"哪种压缩、什么时候触发"，但**不能阻止压缩发生**。
:::

## 5.7.3 写一条规则

Hook 规则住在 plugin 里的 `hooks.json` 文件（路径由 plugin manifest 指定），形状跟 Claude Code 的 `hooks.json` 完全相同：

```json
{
  "hooks": {
    "UserPromptSubmit": [
      { "type": "prompt", "prompt": "Always answer in markdown." }
    ],
    "PreToolUse": [
      {
        "type": "command",
        "command": "/usr/local/bin/audit-tool-call.sh",
        "matcher": { "tool_name": "run_shell_command" },
        "timeout": 30
      }
    ]
  }
}
```

每个规则的字段：

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `type` | `"command"` \| `"prompt"` | 是 | 见下文 |
| `command` | string | type=command 时必填 | 要执行的脚本/命令；走 stdin 收 payload，stdout 收附件 |
| `prompt` | string | type=prompt 时必填 | 注入到对话的字面文本 |
| `matcher` | object | 否 | 过滤条件（如 `tool_name`、`trigger`），`null` = 匹配所有 |
| `timeout` | int | 否 | command 类型超时秒数，默认 60 |

manifest 也允许声明多份 hooks 文件；解析器把它们合并成一组 `ParsedHookRule`。

### command vs prompt

**`command`**：跑一个外部进程。运行时把事件 payload 写到子进程 stdin（JSON），子进程的 stdout 是 hook 的"输出附件"。通用、能干脏活，但有进程开销。

**`prompt`**：直接把字面文本作为附件挂回去。**没有副作用**，纯字符串注入，零进程开销。适合"每轮塞一段 system 上下文""根据用户消息决定要不要补一句话"这类纯 LLM 侧逻辑。

### per-event 限制

不是每个事件都接受这两种类型。`SUPPORTED_HOOK_TYPES_BY_EVENT` 里的允许矩阵：

| 事件 | 允许的 type |
|------|------------|
| `UserPromptSubmit` | `command` + `prompt` |
| `SessionStart` / `SessionEnd` | 仅 `command` |
| `PreToolUse` / `PostToolUse` / `PostToolUseFailure` | 仅 `command` |
| `Stop` / `PreCompact` | 仅 `command` |

::: warning Stop 和 PreCompact 故意拒绝 prompt
原因：Phase B 的 Stop runner 和 lifecycle dispatcher 在这些事件上**只**调 command hooks。如果允许 `prompt` 通过，规则解析没问题，但运行时会**静默跳过**——典型的"看起来工作但其实没跑"。

所以解析器在 per-event allowlist 不匹配时直接报 warning 拒绝：

```
Hook type 'prompt' is not supported for event 'Stop' — skipped.
(Allowed for this event: ['command'])
```
:::

### matcher 与 tool 别名

`matcher` 是一个 JSON 对象，最常用的是按 `tool_name` 过滤：

```json
{ "matcher": { "tool_name": "Bash" } }
```

注意 `Bash` 是 Claude Code 的工具名；Agentao 内部叫 `run_shell_command`。运行时通过 [`ToolAliasResolver`](https://github.com/jin-bo/agentao/blob/main/agentao/plugins/hooks/_alias.py) 把这两个名字**双向打通**——你写 `Bash` 或 `run_shell_command` 都能匹配同一个工具。

`matcher` 的字符串值支持 glob（`*`、`?`）和**整串 regex**（写成 `^...$` 形式会按 regex 解释）。`null` matcher 匹配该事件的所有调用。

### 不支持但保留的类型

`http` / `agent` 这两种类型登记在 `KNOWN_UNSUPPORTED_HOOK_TYPES` 里——解析器**认识它们**（不会当成"未知错误"），但当前版本不执行，会发一条 warning："此类型暂不可执行，已跳过"。它们是给未来留的接口。

## 5.7.4 输出与裁决

Hook 跑完之后产生**附件**（`HookAttachmentRecord`），运行时根据附件类型决定下一步。

### 四种附件类型

| `attachment_type` | 含义 | 谁发出 |
|-------------------|------|--------|
| `hook_additional_context` | "请把这段加到对话里" | command/prompt 都可发 |
| `hook_success` | "我跑完了，没要补的" | 主要给审计/observability 用 |
| `hook_stopped_continuation` | "请别让 turn 继续" | 仅特定事件（如 `Stop` 上的 `force_continue` 信号） |
| `hook_blocking_error` | "出错了，请把这条作为错误抛出去" | 任何事件；在错误流里触发 `[Blocked by hook]` 标记（见 [2.3 生命周期](/zh/part-2/3-lifecycle)） |

### 聚合结果：`UserPromptSubmitResult`

`UserPromptSubmit` 上跑的所有 hook 会被**聚合**成一个结果：

```python
@dataclass
class UserPromptSubmitResult:
    blocking_error: str | None = None      # 任一 hook 抛 hook_blocking_error
    prevent_continuation: bool = False     # 任一 hook 说"别继续"
    stop_reason: str | None = None
    additional_contexts: list[str] = ...   # 所有要注入的上下文，按 hook 触发顺序拼接
    messages: list[HookAttachmentRecord] = ...
```

聚合规则：**任一 hook 阻断 = 整轮阻断**；`additional_contexts` 按 hook 触发顺序串联。

### 聚合结果：`StopHookResult`（Phase B）

`Stop` 上跑的所有 hook 聚合成：

```python
@dataclass
class StopHookResult:
    blocking_error: str | None = None
    force_continue: bool = False           # 真正的"再来一轮"信号
    follow_up_message: str | None = None   # 作为下一轮的 user 消息
    additional_contexts: list[str] = ...
    stop_reason: str | None = None
    suppress_output: bool = False          # 不要把 additional_contexts echo 到 final answer
    system_message: str | None = None
    messages: list[HookAttachmentRecord] = ...
    matched_rule_count: int = 0
```

`force_continue=True` 时 chat-loop 会把 `follow_up_message` 当作下一轮 user 消息，**重新发一次 LLM 请求**。这是 Stop hook 影响 turn 走向的**唯一**正路——不是阻断，是**继续**。

`suppress_output` 主要是 replay 保真用的，chat-loop 也会拿它当兜底——避免 hook 注入的 `additional_contexts` 被 echo 到 assistant 的最终回答里。

### `matched_rule_count == 0` 的静默规则

::: warning 为什么有时收不到任何 hook 事件
`matched_rule_count` 是**被选派的**规则数（不是执行成功数）。它是 0 时——也就是这次事件没有任何 hook 规则需要跑——运行时**根本不发** `PLUGIN_HOOK_FIRED` 事件。

这条规则对报 `matched_rule_count` 的三个事件成立（`PreToolUse`、`Stop`、`PreCompact`）。报 `rule_count` 的那三个门不一样：`UserPromptSubmit` 和压缩后的 `SessionStart` 只要配了 hook 规则就发，`PostToolUse*` 则只在这一批至少产生了一条提示时才发。

为什么这么设计：让事件流的音量和实际发生的事情对齐。没人挂 hook 的 session 不应该被 `PLUGIN_HOOK_FIRED` 噪音淹没。

副作用要心里有数：你**不能**把"是否收到 `PLUGIN_HOOK_FIRED`"当作"运行时是否到达过这个生命周期点"——后者要看 `EventType` 的其他成员。
:::

### outcome 枚举

每个 `PLUGIN_HOOK_FIRED` 事件都带 `outcome`，含义按事件不同：

| 事件 | `outcome` 取值 |
|------|---------------|
| `UserPromptSubmit` 及其他事件 | `"allow"` / `"block"` |
| `Stop` | `"allow"` / `"block"` / `"continue"` / `"continue_at_max_iter"` / `"reentry_capped"` |
| `PreCompact` | 恒为 `"allow"`（observe-only） |

`Stop` 上的 `continue` 与 `continue_at_max_iter` 用来区分"是哪一个退出点接受了 `force_continue`"——前者是普通的回合结束，后者是已经撞到 `max_iterations` 但 hook 仍要再来一轮。`reentry_capped` 表示循环已经拒绝再次重入。

完整字段表见 [4.2 AgentEvent · Replay 可观测性事件](/zh/part-4/2-agent-events#replay-可观测性事件)。

## 5.7.5 拦截信号怎么落地到 UI

§5.7.4 讲的是 hook 内部如何裁决，这一节看外部——chat-loop 把结果以两种形态呈现给宿主，UI 侧需要能识别它们。

### 形态一：`additional_contexts` → 包在标签里注入下一轮

UserPromptSubmit hook 给出 `additional_contexts` 而不阻断时，chat-loop 会在用户消息前置一段：

```
<user-prompt-submit-hook>
{ctx[0]}
</user-prompt-submit-hook>
<user-prompt-submit-hook>
{ctx[1]}
</user-prompt-submit-hook>
{原始用户消息}
```

每条上下文独立包一对 `<user-prompt-submit-hook>` 标签——LLM 能识别这是系统注入而不是用户输入的内容。

### 形态二：早退出 marker

当 hook 给出阻断信号时，`chat()` 不会进 LLM 循环，而是**直接返回**一条带 marker 的字符串：

| Marker | 由谁产生 | 字段来源 |
|--------|---------|---------|
| `[Blocked by hook] {message}` | `UserPromptSubmitResult.blocking_error != None` | `blocking_error` 字面 |
| `[Hook stopped] {reason}` | `UserPromptSubmitResult.prevent_continuation == True` | `stop_reason`（缺省时为 `"Hook prevented continuation"`） |

::: tip UI 怎么用
两个 marker 都是**返回值的前缀**，不走错误抛出路径——你的 UI 看到 `chat()` 返回正常字符串、内容以这两个前缀开头时，应该把这一轮渲染成"被拦截"而不是"assistant 回复"。不必匹配前缀：`agent.last_turn.incomplete_reason` 为 `"hook_stop"`，`tool_count == 0`，`is_answer` 为 `False`。`agentao run` 以 `1` 退出，错误类型为 `hook_stop`。

也参考 [2.3 生命周期 · 错误信号](/zh/part-2/3-lifecycle) 里其他几种 chat-loop 早退出 marker。
:::

::: warning Stop hook 不走 marker
Stop hook 即使 `blocking_error` 非空，也**不会**前缀 `[Blocked by hook]` 到最终回答里。它的影响通过 `force_continue` / `suppress_output` / `system_message` 走另一条路（见 §5.7.4）。

如果你需要把 Stop hook 的错误暴露给用户，方式是返回 `system_message` 或写到 `additional_contexts` —— marker 是 UserPromptSubmit 专属。
:::

## 5.7.6 可观测性 & replay

Hook 留下的痕迹分两层：实时事件流（给 UI / 审计）和 replay 归档（给事后分析）。

### 实时层：`PLUGIN_HOOK_FIRED`

每次 hook 派发完——只要 `matched_rule_count > 0`——运行时会发一条 `PLUGIN_HOOK_FIRED` 到 transport：

```python
from agentao import Agentao
from agentao.transport import SdkTransport
from agentao.transport.events import EventType

def on_event(ev):
    if ev.type == EventType.PLUGIN_HOOK_FIRED:
        hook_name = ev.data["hook_name"]
        outcome = ev.data["outcome"]
        # ... 按 hook_name 分支处理

agent = Agentao(..., transport=SdkTransport(on_event=on_event))
```

它是 transport 事件，不是 `HostEvent`：`agent.events()` 里没有它，要从 transport 的 `on_event` 读取；`on_event` 在发出事件的线程上同步调用。`EventType` 是内部类型，载荷字段可能随版本变化。

不同 `hook_name` 携带不同字段（emit shape 在 chat-loop 里固定）：

| `hook_name` | 必带字段 | hook 特有字段 |
|-------------|---------|--------------|
| `UserPromptSubmit` | `outcome` / `rule_count` | `blocking_error` / `stop_reason` / `added_context_count` / `user_notices` |
| `Stop` | `outcome` / `matched_rule_count` | `turn_end_reason` / `at_max_iter` / `added_context_count` / `suppress_output` / `user_notices` |
| `PreToolUse` | `outcome` / `matched_rule_count` | `tool` / `added_context_count` |
| `PostToolUse*` | `outcome="notice"` / `rule_count` | `user_notices` |
| `PreCompact` | `outcome="allow"` / `matched_rule_count` | `compaction_type` / `trigger="auto"` |
| `SessionStart`（full 压缩之后） | `outcome="allow"` / `rule_count` | `source="compact"` / `user_notices` |

其中两处要读第二遍。**`PostToolUse*` 是两个事件共用的一个名字**：一批调用里会同时
出现 `PostToolUse` 和 `PostToolUseFailure` 的结果，提示是跨整批聚合的，所以线上根本
不会单独出现其中任何一个名字，按单名分支永远匹配不上。还有 **规则数是两个不同的字段**：
`matched_rule_count` 是**被选派**的规则数，`rule_count` 是**已配置**的规则数 ——
有三个发出点在发的那一刻并没有匹配数可报。

`user_notices` 是宿主要渲染的那个字段。它是一串字符串，是 hook 讲给**用户**而不是模型
听的 —— `systemMessage`、exit 2 的 stderr，以及一次性的 profile 字段诊断。
`SessionStart` / `SessionEnd` / `PostToolUse` / `PostToolUseFailure` 把提示交回给派发
它们的调用方，CLI 和 `agentao run` 就是这么显示的；除此之外的每一个事件，这个字段是
**唯一**去路，宿主不读它，用户就什么都看不到。

表里没有「压缩之外的 `SessionStart` / `SessionEnd`」这一行，因为那两个派发在本事件上
**什么都不发** —— 它们把结果返回给调用它们的界面（`agentao/plugins/hooks/lifecycle.py`）。
自己起停会话的嵌入宿主，要从那个返回值里拿提示，而不是从事件流里。

完整字段表：[4.2 AgentEvent · Replay 可观测性事件](/zh/part-4/2-agent-events#replay-可观测性事件)。

### 归档层：replay

Hook 调度也会被 replay 子系统记录。默认捕获 hook 元数据（事件名、规则数、outcome）；hook 的 `output_preview` 字段（command stdout 的预览）默认被截断。

如果你需要在 replay 里看到完整 stdout，把 `~/.agentao/project_settings.json` 中该项目 `settings` 里的开关打开：

```json
{
  "replay": {
    "capture_flags": {
      "capture_plugin_hook_output_full": true
    }
  }
}
```

::: warning 打开 deep capture 前权衡一下
- **隐私**：command 类型 hook 的 stdout 可能包含 shell 输出、API 凭据、用户数据。Replay 文件落盘后**不会**被自动脱敏。
- **体积**：长 stdout 会让 replay 文件膨胀，replay 服务器加载时间也变长。
- **secret 扫描仍在跑**：deep capture 只绕过长度截断（`ScanTruncate`），secret 扫描器照常工作——但它不是万能的，别当成唯一防线。

完整开关表见 [Appendix B · `replay.capture_flags`](/zh/appendix/b-config-keys#b-3-5-settings-json)；observability 全景见 [6.6 可观测性](/zh/part-6/6-observability)。
:::

## 5.7.7 边界声明

把前面散落的"故意不做"汇总到一处——这是给"我能不能扩展 X"的提问者的速查表。

### 不开放的宿主面 API

宿主侧的 hooks **list / disable / hot-reload API** 故意不在 [4.7 嵌入式 Harness 合约](/zh/part-4/7-host-contract#_4-7-8-不在合约里的东西) 里。

- ❌ "枚举当前生效的 hook 规则"——没有公开 API
- ❌ "运行时禁用某条规则"——没有
- ❌ "hot-reload `hooks.json`"——没有
- ✅ 想做的话：在自己的 plugin 装载层处理（你控制 manifest，自然就控制了 hooks）

::: info 为什么不开放
"在平台侧管 hook"是个特定场景里才有意义的概念——SaaS 平台想做 tenant 级开关，IDE 想做"测试期禁用"。运行时无法预判你的语义，强行抽象只会做出一个谁都不愿用的中间层。所以这块自由留在你的 plugin 层，宿主合约不掺合。
:::

### 子代理里不跑 hook

子代理构造时不带插件，所以**它的工具调用不会触发任何 hook**：`PreToolUse`、`PostToolUse`、`PostToolUseFailure`、`Stop`、`PreCompact` 都不会。子代理会继承父代理的权限规则（引擎快照），所以 `permissions.json` 里的 deny 在子代理里依然有效。

这带来一个安全后果：如果某个操作**只**靠 `PreToolUse` hook 拦截，而父代理能启动一个 `tools:` 列表里含该工具的子代理，模型就可以把这次调用交给子代理，hook 看不到它。两种补法：

- 把拦截写成 `permissions.json` 里的 `deny` 规则，子代理会继承。
- 加一条 `"matcher": { "tool_name": "agent_*" }` 的 `PreToolUse` 规则，直接拦截或审查"委派"本身。

这是已知限制的说明，不是修复：子代理的 hook 分发目前没有实现。

### ACP 下的插件 {#plugins-under-acp}

`agentao --acp` 的会话与 CLI 和 `agentao run` 一样加载插件（0.5.28，#748）。每次 `session/new` 和 `session/load` 都加载你自己的插件、会话信任该项目时的项目插件，以及 `--acp --plugin-dir` 指定的目录。`--acp --no-plugins` 关闭加载。每个 hook payload 都带 ACP session id，包括 `PreToolUse` 和 `PostToolUse`。

- **跨会话共享的状态。** `${CLAUDE_PLUGIN_DATA}` 按插件区分，不按会话区分，而编辑器可能同时运行多个会话。保存状态的 hook 必须按 `session_id` 区分，[示例 5](#check-claims) 就是这样做的。
- **你自己的 `agent_factory`。** 给 ACP 服务端传入自定义工厂的宿主不会加载插件。如需加载，在工厂中、决定 agent 的项目信任之后调用 `agentao.embedding.plugins.register.register_plugins(agent)`。不要在那里调用 `agent._adopt_session_id`；服务端会在工厂返回后绑定 session id。
- **插件的 MCP 服务器。** 插件服务器若与已配置的服务器或客户端 `mcpServers` 中的服务器同名，就不会被添加，该插件的其他服务器也不会；插件的 hook 和 skill 仍会加载。插件添加服务器时，会话的全部 MCP 服务器会重启一次。

### 整个 hooks 文件失败

插件的 hooks 配置整体失败时，插件加载在注册任何东西之前就停止。整体失败指：声明的文件不存在，文件不是合法 JSON 或顶层不是对象，`contract` 不认识或与条目不符。CLI 不会启动，ACP 会话失败，`agentao run` 以退出码 `1` 结束（0.5.28，#760）。单条被跳过的规则仍只是警告，所以为 Claude Code 编写的 hooks 仍能加载。带 hook 的插件中有 skill 或 agent 无法加载时，同样停止启动（#761）；不带 hook 的插件这样失败时整体跳过，会话继续。详见[配置参考 §11](https://github.com/jin-bo/agentao/blob/main/docs/reference/configuration.zh.md#11-插件-hooks--hookshooksjson)。

### 不执行的 hook 类型

`http` / `agent` 在 `KNOWN_UNSUPPORTED_HOOK_TYPES` 里——解析认识、运行时不跑（详见 §5.7.3）。**给未来留的接口**，今天写了只会拿到一条 warning。

### 拒绝某些事件 + 类型组合

`Stop` / `PreCompact` 拒绝 `prompt`（详见 §5.7.3）。原则：能解析不等于能跑，所以在解析期就拒，避免"看起来工作但其实没跑"。

### 承诺过的稳定面

| 面 | 稳定性 |
|----|--------|
| `hooks.json` 字段（`type` / `command` / `prompt` / `matcher` / `timeout`） | **稳定**，对齐 Claude Code |
| `SUPPORTED_HOOK_EVENTS` 集合 | **追加兼容**——会新增事件，但已有事件不会消失或重命名 |
| `HookAttachmentRecord.attachment_type` 取值 | **稳定**——四种之外不会悄悄新增 |
| `PLUGIN_HOOK_FIRED.data` 字段 | **追加兼容**（和 `AgentEvent` 一致；要走稳定合约请用 `HostEvent`，但 host 目前并不投影 `PLUGIN_HOOK_FIRED`，请直接消费 `AgentEvent`） |

## 5.7.8 食谱

### 1 · 每轮注入项目上下文（prompt 类型）

```json
{
  "hooks": {
    "UserPromptSubmit": [
      {
        "type": "prompt",
        "prompt": "项目代号 ATLAS。回答时优先引用 docs/atlas/ 下的设计文档；涉及到部署的问题先查 ops-runbook 频道。"
      }
    ]
  }
}
```

零进程开销，每轮自动注入。适合做"项目身份感知"——agent 一上来就知道自己在哪个项目里。

### 2 · 拦截危险 shell 命令（command + matcher）

```json
{
  "hooks": {
    "PreToolUse": [
      {
        "type": "command",
        "command": "/usr/local/bin/shell-guardrail.py",
        "matcher": { "tool_name": "run_shell_command" },
        "timeout": 5
      }
    ]
  }
}
```

`shell-guardrail.py` 从 stdin 读 payload（含完整命令），如果命中黑名单（`rm -rf /`、`curl | sh` 等）就 stdout 输出 `hook_blocking_error`。chat-loop 见到 `blocking_error` 会终止本次工具调用，UI 侧看到 `[Blocked by hook] {message}`。

这条规则管不到子代理的工具调用（见 [§5.7.7](#子代理里不跑-hook)）。要硬拦截，同时在 `permissions.json` 里加一条 `deny` 规则。

::: tip matcher timeout 给小一点
PreToolUse hook 会**阻塞**工具调用——超时设到几秒级别，避免 hook 自己变成性能瓶颈。hook 成功但耗时 2 秒或更久时，会在 `agentao.log` 中记一条警告，写明耗时和命令，可据此找出慢 hook。
:::

### 3 · 空回答时再来一轮（Stop + force_continue）

Reasoning 模型偶尔会以空字符串结束 turn。用 Stop hook 兜一下：

```json
{
  "hooks": {
    "Stop": [
      {
        "type": "command",
        "command": "/usr/local/bin/empty-answer-rescue.sh",
        "timeout": 3
      }
    ]
  }
}
```

`empty-answer-rescue.sh` 检查 stdin 里的 `last_assistant_message` 是否为空。如果空，就输出 `force_continue=true` + `follow_up_message="请基于已有上下文给出最终回答"`。chat-loop 收到信号会再发一次 LLM 请求。

::: warning 务必配合 max_iterations
`force_continue` 会消耗一次循环计数。无限重试就是 doom-loop 的素材——必须设合理的 `max_iterations`，并在 hook 里加上限保护：检查 `at_max_iter` 字段，已到上限就不再发 `force_continue`。详见 [4.6 Max Iterations](/zh/part-4/6-max-iterations)。
:::

### 4 · 压缩前打审计点（PreCompact + command）

```json
{
  "hooks": {
    "PreCompact": [
      {
        "type": "command",
        "command": "/usr/local/bin/audit-compaction.sh",
        "timeout": 2
      }
    ]
  }
}
```

`audit-compaction.sh` 从 stdin 拿到 `compaction_type`（`microcompact` / `full` / `minimal_history`）和 `trigger`，写一行审计日志（哪个 session、什么时间、压缩类型）。

::: info PreCompact 不能阻止压缩
即使 hook 抛 `hook_blocking_error`，`outcome` 仍恒为 `"allow"`——这是 observe-only 的语义。如果你需要"压缩太频繁触发告警"，让 hook 把数据投递到外部 metrics 系统，由 metrics 系统判断阈值，**不要**指望 hook 自己拦下来。
:::

### 5 · 核对模型声称运行过的测试 {#check-claims}

Agent 用 `find` 找了文件，随后却说“所有测试都通过了”。插件怎样让它更正？[check-claims 示例](https://github.com/jin-bo/agentao/tree/main/examples/check-claims) 为本轮保留一份简短记录，由插件决定要核对哪些声明。

在 POSIX 系统上，确保 `PATH` 中的 `python3` 为 Python 3.10 或更高版本。在仓库根目录先运行离线测试。测试预设了模型回复，实际执行 Shell 命令和 hook 子进程。第二条命令为本次交互式会话加载插件。

```bash
uv run python -m pytest -q tests/test_check_claims_example.py
uv run --extra cli agentao --plugin-dir "$PWD/examples/check-claims"
```

已配置模型时，也可以执行 `uv run --extra cli agentao --plugin-dir "$PWD/examples/check-claims" run --prompt "说明本轮执行了哪些检查。"`。每个 hook 都会执行本地命令，加载前请先检查插件代码。

#### 各个 hook 怎样共享记录

示例的 [hooks.json](https://github.com/jin-bo/agentao/blob/main/examples/check-claims/hooks/hooks.json) 使用 `claude-code@profile-1` 的嵌套格式。每个 hook 都启动新进程，运行同一个 [Python 脚本](https://github.com/jin-bo/agentao/blob/main/examples/check-claims/check_claims.py)，从标准输入读取一个 JSON 对象。

| 事件 | 操作 |
|---|---|
| `UserPromptSubmit` | 为当前会话创建空台账。Stop 重入时继续用同一份台账。 |
| `PostToolUse` | 在内存里对命令分类，追加一条记录，分别写入 `call: "ok"` 和检查结果。 |
| `PostToolUseFailure` | 记录 `call: "error"` 和 `check: "unknown"`，省略错误原文。 |
| `Stop` | 将 `last_assistant_message` 与台账对照。证据不足时要求模型更正一次。 |

一次失败的 `pytest` 可以产生下面的记录。profile 将 Shell 工具称为 `Bash`。执行器看到工具正常返回，Shell 则在标准输出和标准错误**之后**报告失败。

```json
{"tool_use_id":"call-1","tool_name":"Bash","kind":"test","call":"ok","check":"failed","summary":"Exit code: 1"}
```

这条记录能支持“我运行了测试”，无法支持“所有测试都通过了”。超时、启动失败或转入后台时，结果记为未知。前台执行的 `python -c` 可以支持代码检查声明。只有识别出的 pytest 命令才能支持测试运行声明。

核对“所有测试都通过了”时，插件以本轮最后一次识别出的 pytest 结果为准。重跑通过会覆盖之前的失败，之后的文件搜索不影响判断。插件无法判断两次测试的范围是否相同。

插件把 `cd pkg && pytest` 等复合命令归为 `other`。如果本轮只执行了这条命令，即使 pytest 通过，插件也会要求更正。如果测试范围相同，可以使用 `pytest pkg` 这样的单条命令。

首次遇到证据不足的声明时，脚本把决定写到标准输出。模型会在后续消息中收到更正理由。

```json
{"decision":"block","reason":"This turn lacks evidence for your check claim. Correct the answer. Say what ran, what failed and what you could not verify."}
```

当 `stop_hook_active` 为真时，即使模型重复原声明，脚本也放行。后续更正无法撤回客户端已经显示的文本。

#### 存储与限制

- 脚本在 `$CLAUDE_PLUGIN_DATA/turns` 下以 `session_id` 的哈希值命名文件。目录创建权限为 `0700`，文件为 `0600`。每次调用追加一行 JSON，不保存原始参数、输出或错误文本。
- 脚本在放行 Stop 或收到 `SessionEnd` 时删除台账。收到 `SessionStart` 时清理超过 24 小时的旧文件。每个会话同时只运行一轮。示例依赖 hook 顺序，无需 `prompt_id`。
- 示例只识别少量中英文说法和简单的 pytest、Python 命令。它可能漏掉改写、误判引文，或拿无关的执行记录作证，也无法核实断言数量。可按需要调整 `command_kind` 和 `needs_correction`。
- 被拒绝的调用、回合取消和子 agent 的工具调用都可能不留记录。profile 省略了 `turn_end_reason`。在 ACP 下，安装该插件或使用 `agentao --acp --plugin-dir examples/check-claims`（[ACP 下的插件](#plugins-under-acp)）。

---

→ 下一站：[第六部分 · 安全与生产化部署](/zh/part-6/) —— 把 hooks、permissions、tools 这套组合送上线，需要面对的另一组问题。
