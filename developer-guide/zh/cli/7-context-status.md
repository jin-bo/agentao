# 7. 上下文与状态

`/context` 显示 token 用量并能调上限。`/status` 是会话状态的一屏快照。两者合在一起就是仪表盘。

`/status` 在 [1. 起步](./1-getting-started#status-—-我现在是什么状态) 已讲过；本页聚焦 `/context` 和"为什么这次会话越用越贵"这个更大的问题。

## `/context` — token 预算仪表盘

```text
> /context

Context Window Status:
  Estimated tokens: 47,231 (last request, as the API counted it)
  Max tokens:       256,000
  Usage:            18.4%
  Messages:         54
  Instructions:     AGENTAO.md (~1,204 tokens; AGENTS.md also present, not read; read at session start)
  Project trust:    trusted (project resources loaded)
  Compact failures: 0/3
  Last compact:     2026-04-30 14:08:12  82,419 → 31,204 tokens | 21 summarized, 18 kept
  Re-injected files: src/auth.py, tests/test_auth.py
```

| 字段 | 含义 |
|---|---|
| Estimated tokens | 两种口径之一，行尾会写明是哪一种。`(last request, as the API counted it)` —— 上一次请求的真实大小，滞后一步：之后追加的回复和工具结果不在里面。`(local estimate)` —— 对当前历史的本地估算，出现在第一次响应之前和刚压缩完之后。压缩阈值两者都不单独用：已发送的部分取 API 计数，只估算之后新增的部分 |
| Max tokens | 配置的上限（默认 256,000） |
| Effective | 仅当 provider 对窗口有过说法时才显示：`min(配置值, 观测值, 报告值)`，并逐项写明来源 —— `provider asserted N`（从溢出错误里学到）和 `Models API reports N`（模型的 `max_input_tokens`；目前只有 `anthropic-messages` 线路会查）。低于 Max tokens 时为黄色 —— 这就是压缩比配置值所暗示的更早触发的原因 |
| Usage | `Estimated / Effective`（没有 Effective 行时即 `Max`）。颜色：绿（<55%）、黄（<80%）、红（≥80%） |
| Messages | `agent.messages` 里的消息数 |
| Instructions | 系统提示里的项目指令从哪来。Agentao 在会话开始时读一次工作目录下 `AGENTAO.md`、`AGENTS.md` 中第一个存在的文件；这一行写出该文件名、大小，以及存在但没被读取的其它指令文件。`set by the host` —— 宿主传了 `project_instructions=`（`agentao run` 即 spec 里的 instructions）。`could not be read` —— 文件存在但读取失败，原因见 `agentao.log`，且不会退而读下一个文件。`none` —— 没有指令文件。修改文件要到新会话才生效，当前会话不会重新读取 |
| Project trust | 本次会话是否加载了项目的 MCP 服务器、插件、ACP 服务器和 skill（[项目信任](/zh/cli/10-config-reference#project-trust)）：本次会话的决定（`trusted for this session only`，或所跟随的已保存决定），以及与之不一致的部分：需要重启才能加载的 MCP 服务器和插件、需要 `/skills reload` 的 skill，或被暂缓的内容并提示 `/trust`。没有受约束的内容时显示 `nothing in the project needs trust` |
| Compact failures | 本会话中自动压缩失败次数 / 熔断阈值。打到阈值就关掉自动压缩 |
| Last compact | 上次自动压缩的时间、压缩前后 token 数、被摘要的消息数 vs 保留的消息数 |
| Re-injected files | 压缩后按路径列出的文件中的最后 5 个，最近读取的排在最后。列表只有路径，没有文件内容 |

::: tip 为什么颜色阈值都低于 100%
不是说"到 100% 才崩"。自动压缩在远未到模型硬上限时就触发了 — 因为预算的一部分要留给下一轮回答和工具输出。看到红色 80%+ 时压缩快来了。
:::

底栏以 `ctx 18%` 显示同一个百分比，55% 起变黄，80% 起变红。每轮结束、会话开始或恢复时更新，`/compact`、`/context limit`、`/model` 和 `/provider` 之后也会更新。`ctx —` 表示无法估算用量。

## `/context limit <n>` — 改预算

```text
> /context limit 100000
Context limit set to 100,000 tokens

> /context limit 500000
Context limit set to 500,000 tokens
```

它的作用：

- 设置 `context_manager.max_tokens`，**仅本会话**
- 影响自动压缩触发点（压缩在接近这个值之前就会启动）
- 它是**上限**，不是最终值：实际使用的预算取三者中最小的 — 这个值、provider 在上下文溢出报错里声明过的上限、以及（在 `anthropic-messages` 线路上）Models API 为该模型报告的 `max_input_tokens`。后两者只会收窄；模型宣称 1M 并不会把 256K 的设置抬高
- 重启后复位 — 要持久化，设置环境变量 `AGENTAO_CONTEXT_TOKENS`（见 [10. 配置文件参考](./10-config-reference)）

最低值 1,000，再低 CLI 拒绝。

什么时候调低：
- 想让压缩更早触发（更便宜的轮次，代价是更多的摘要）
- 在用真实窗口比 256K 小的小模型

什么时候调高：
- 用 1M 上下文模型，想少触发压缩
- 长时段、文件密集的 plan 会话，模型确实需要更多状态

## 自动压缩到底做了什么

`/context` 用量逼近上限时，context manager 会：

1. 从对话里挑一段更早的消息块
2. 让 LLM 把它们摘要成一个 `[Conversation Summary]` 块
3. 在 `agent.messages` 里把那段消息替换成摘要
4. 保留最近 N 条消息 + 进行中的工具循环不动
5. 列出被摘要的消息里最近用 `read_file` 读过的 10 个文件路径，方便 agent 重新读取（即 `Re-injected files`）。上一次压缩列出的路径会继承下来。不会放回文件内容
6. 把摘要追加到本项目的会话摘要文件（见 [6. 记忆](./6-memory)）

摘要既存在于活的消息历史里（下一轮看得见），又存在摘要文件里（本项目以后的会话能看到）。

**进行中那一轮的请求会保留下来。** 如果切点落在一轮中间，开启这一轮的请求会原样放回摘要之后，并附一条说明，让模型继续这项工作。上下文溢出的最后一步不保留摘要，同样适用这条规则。超过上下文窗口 10% 的请求只保留开头和结尾，并标明缺了多少。图片不保留。模型已作答后执行 `/compact` 不保留副本。后续请求开启新一轮后，下一次压缩会丢弃这份副本。这一切不需要任何前缀：`[PIN]` 已不再有特殊含义。

**模型还没读过的结果保持完整。** 一大批并行工具调用可能占满保留窗口。这时切点会回退到发起这些调用的 assistant 消息，更早的历史仍然会被摘要。任何压缩都不会裁剪这些结果，即使请求仍然超过上限。窗口 55-80% 时的廉价裁剪要等模型读过才裁，也不保存副本。如果 provider 拒绝了请求，压缩才把它们裁到 3,000 字符（最新 5 个除外），每个被裁的结果都会指向 `.agentao/tool-outputs/` 里的完整副本，模型可以读取。MCP skill 内容只裁剪，不保存副本。一轮第一步就并行调用时没有可摘要的内容，所以只做裁剪。

第 2 步执行期间（可能要一分钟），这一轮的 `Thinking…` 转圈会变成 `Compacting context (12s)`；完成后会显示 `Context compacted · 54 → 19 messages · 14s`（或 `Compaction made no change — <reason> · 14s`），转圈再变回 `Thinking…`。如果连续失败已让自动压缩暂停，会另有一行说明。

"熔断器"是兜底：如果压缩本身失败（LLM 超时、解析错）连续超过 `CIRCUIT_BREAKER_LIMIT` 次，本会话剩余时间自动压缩关闭 — 拒绝一轮总比螺旋崩溃好。

## `/compact` — 手动立即压缩

`/compact` 走的是和自动压缩**完全一样**的全量压缩路径，只是现在就执行，不等用量条爬上去。

它不接受参数。自 0.5.17 起，`/compact <文字>` 只打印提示，不执行压缩；之前文字会被静默丢弃。目前还不支持给摘要指定重点。

```text
> /compact
⠋ Compacting context (12s)
Compacted history: 54 → 19 messages, ~47,231 → ~12,880 tokens (6.4% of window) · 14s.
```

执行期间会显示 `Compacting context (12s)` 转圈提示，实时显示摘要调用已用的时间；结果行末尾附上总耗时。

发生了什么：

- 调用 `context_manager.compress_messages(..., is_auto=False)` — 把较老的一块消息摘要成 `[Conversation Summary]`，保留最近的消息 + 正在进行的工具循环，重新挂回最近读过的文件。
- 触发和自动压缩相同的 `CONTEXT_COMPRESSED`、session-summary 可观测事件，并派发匹配的 `PreCompact` 插件 hook（`trigger="manual"`）—— 所以 replay 和 hook 看到手动 `/compact` 和看到阈值触发的路径是一样的。
- 刷新底栏里显示的上下文用量百分比。

什么时候用：

- **开一个大任务之前** —— 你知道历史已经臃肿，与其让压缩在某一轮中间发生，不如现在就付掉摘要成本。
- **`/sessions` 恢复之后** —— 在第一轮新对话前先把恢复出来的长历史压一下。
- **账单在涨** —— `/context` 显示 50%+ 但还没到自动压缩的触发点。

边界情况：

- 少于 5 条消息 → `Not enough conversation history to compact yet.`（没什么可摘要的）。
- 压缩推进不了 —— 熔断器开着、找不到安全的切分点、较早的消息只有请求和之前的摘要、或摘要 LLM 调用失败 —— 会得到 `Compaction made no change …`，历史原样不动（看 `agentao.log`）。
- 和自动压缩一样有损：不在摘要里、也不在重新挂回的文件里的东西，从 agent 视角看就没了。

## `/status` 速查（完整在第 1 章）

```text
> /status
```

| 信号 | 建议动作 |
|---|---|
| 会话摘要里消息数巨大 | 考虑 `/clear` 轮换 |
| Permission Mode 是 `full-access` | 考虑切回 `workspace-write` |
| Loaded sources 列出意料之外的路径 | 审一下 `~/.agentao/permissions.json` 和内建 preset |
| Markdown rendering OFF 但你想 ON | `/markdown` 切换 |
| Task List 显示有待办 | Agent 有未完成 todo — 让它继续 |
| ACP servers `0/N running` | 服务器挂了或没启动 — `/acp status` 排查 |

## 结合两者：诊断流

感觉不对劲就两个一起跑：

```text
> /status      # 看什么被加载了 / 怎么运行
> /context     # 看花了多少
```

| 现象 | 先看哪个 |
|---|---|
| 每轮都慢 | `/context` — 用量 % 和上次压缩时间 |
| 账单飙升 | `/context` 看 token，`/status` 看激活的 skills（每个 skill 都加大 prompt） |
| Agent 忘了显然该记得的事 | `/memory`（第 6 章）：文件里有没有，是否落在 4 KB 截断之前？ |
| 工具一直失败 | `/status` 看权限模式，`/mcp` / `/acp`（第 8 章） |

## 容易踩的坑

- **`Estimated tokens` 是估计值** — Manager 用按字符的启发式算法，不是模型的 tokenizer。真实 OpenAI/Anthropic 计数可能差 5–15%。用来看趋势，别当精确数字。
- **压缩是有损的** — 没进摘要也没被重新挂回的内容，从 agent 视角就没了。Agent 突然"忘"了某事，看一眼 `Last compact` — 可能在那一刻被摘要掉了。
- **会话中调低 `limit` 会立即触发压缩** — 把上限设到当前用量以下，下一轮会激进压缩。有时是想要的，有时是惊喜。
- **Re-injected files 反映的是"最近"，不是"重要"** — 一个关键文件如果没被碰一段时间，可能在压缩里没保留下来。要保住就让 agent 再读一次。

## 接下来读什么

| 想做的事 | 读 |
|---|---|
| 查看有多少记忆进入上下文 | [6. 记忆](./6-memory) → `/memory` |
| 在配置里调压缩阈值 | [10. 配置文件参考](./10-config-reference) |
| 理解嵌入式压缩 API | [Part 4 · 事件层](/zh/part-4/) |

---

::: info 这一章在体系里的位置
Context manager 是 `agent.context_manager`。嵌入式宿主可以调用 [`agent.get_context_usage()`](/zh/appendix/a-api-reference#agentao-get-context-usage-0-6-2) 来驱动宿主侧的"上下文条" UI，或者调用 `agent.compact()` 强制压缩。两条路径上自动压缩触发逻辑一致。
:::

::: tip 真相源头
命令语法：`/help`。`/context` 实现：[`agentao/cli/commands/context.py`](https://github.com/jin-bo/agentao/blob/main/agentao/cli/commands/context.py)。`/compact` 实现：[`agentao/cli/commands/compact.py`](https://github.com/jin-bo/agentao/blob/main/agentao/cli/commands/compact.py)。压缩逻辑：[`agentao/context_manager.py`](https://github.com/jin-bo/agentao/blob/main/agentao/context_manager.py)。
:::
