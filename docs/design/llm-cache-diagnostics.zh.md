---
status: shipped
shipped_in: "0.5.26"
---

# 缓存诊断：两次请求之间变了什么

状态：已随 0.5.26 发布（第 3 版，两轮评审后修订）。目标版本：0.5.26。部分借鉴自 pi-mono `d71e7d693`（"compare served model IDs in cache miss detection"）。
英文版：[llm-cache-diagnostics.md](llm-cache-diagnostics.md)。

## 1. 问题

长会话花掉的 Token 比预期多时，读 replay 或 `agentao.log` 的人需要知道每次请求的三件事：

- 工具定义有没有变？
- 服务商实际返回的是哪个模型？
- 缓存读取量和写入量是 0，还是根本没有上报？

现在这三件事都读不出来。本设计把它们记录下来。它不判断两次请求能否共用缓存前缀，也不解释缓存读取量为什么下降（§7）。

**1. 工具定义的变化看不见。** `runtime/llm_call.py:61–67` 的 `tools_hash` 只对排序后的工具**名**做哈希。实验中把参数名从 `query` 改成 `keywords`，工具名保持 `mcp_demo_search`，两次请求的 `tools_hash` 都是 `0ef83aab362fc718`。`agentao.log` 也有同样的盲区：`llm/_logging.py:353–361` 只比较工具名，记的是 `Tools (N available, unchanged)`。服务商把工具 schema 当作提示词的一部分来缓存，恰恰是这种变化会引起缓存写入。

**2. 没有记录实际响应的模型，有些位置也根本没读。** `LLM_CALL_STARTED` 带的是配置里的 `agent.llm.model`。`_StreamAccumulator` 一开始就把 `response_model` 设为配置模型（`llm/_stream_response.py:94`），只有适配器从响应里读到模型名时才会覆盖它。有两个适配器漏读了服务商给出模型名的位置：

| 线路 | 漏读的情况 | 代码 |
|---|---|---|
| Chat Completions | 模型名只出现在最后一个只含 usage 的 chunk 里 | `_openai_completions.py:350` 在 `:401` 读 `chunk.model` 之前，就跳过（`continue`）了没有 `choices` 的 chunk |
| Responses | 模型名只出现在结束事件里 | `_openai_responses.py:687` 只从 `response.created` 读模型 |

评审用真实 `openai` SDK 加模拟 HTTP 响应复现了这两处：

| 服务商返回 | 现在记录的 |
|---|---|
| Chat：只在最后一个 chunk 给出 `served` | 配置模型 `m` |
| Responses：只在结束事件给出 `served` | 配置模型 `m` |
| Responses：开始给出 `early`，结束给出 `served` | `early` |

所以读的人分不清"服务商返回了模型 X"和"服务商什么都没说"，有时读到的 X 还是错的。

**3. "未上报"和"为 0"看起来一样。** 信息在适配器内部就丢了，`cache_token_counts()`（`llm/_usage.py:54–74`）根本看不到：

- Anthropic 的 `_Usage` 读的是 `fields.get("cache_read_input_tokens", 0)`（`_anthropic_messages.py:474–480`）。
- Responses 的 `_Usage` 读的是 `positive_int(None)`，结果为 0（`_openai_responses.py:484–492`）。

以下四种情况最后都是 `(0, 0)`：

- 两者都未上报
- 只上报了读取量 0
- 只上报了写入量 0
- 两者都上报为 0

读取量和写入量是分别上报的，一个标记描述不了。agent-events 指南写明"服务商未给出时为 `0`"，这一点保持不变。`agentao.log` 也丢了同样的信息：它直接打印计数，未上报的计数显示为 `0`（`_logging.py:418–420`，`tests/test_llm_response_log.py:69` 还断言了这一点）。它还把回退的模型名当作服务商给出的来打印（`_logging.py:392`）。

## 2. 决策

| # | 决策 | 理由 |
|---|---|---|
| D1 | 新增叶子模块 `agentao/llm/_tool_digest.py::tool_schema_digest(tools) -> Optional[str]`：对 `json.dumps(tools or [], ensure_ascii=False, separators=(",", ":"))` 做 SHA-256，取前 16 位十六进制。不对键排序。工具列表无法序列化时（循环引用、非字符串键、嵌套超过递归上限）返回 `None`：事件记为 `None`，日志列出工具名并标为 `digest unavailable`，保留上一次的摘要。请求照常发送 | 覆盖 runner 提供的完整工具定义及顺序：工具名、描述和参数。保留键顺序，因为它是实际发送字节的一部分。只存摘要，从不存 schema 原文。做成叶子模块，是因为 `runtime/` 和 `llm/_logging.py` 都要用 |
| D2 | 两个使用方都对 runner 传入的原始 OpenAI 格式列表做摘要。Chat Completions 的 `log_view()` 改为让 `tools` 取这个原始参数，和另外两个适配器的日志一致。只改日志视图，实际请求体保留 `cache_control` 标记。不做递归移除标记 | 现在 `log_view()` 直接返回请求 kwargs，其中的 `tools` 已经带上了 `cache_control`（`_openai_completions.py:251–255`、`:278–285`）。评审实测同一次请求：runner 的列表摘要为 `127a65fc63ff7981`，日志里的列表为 `f71a35c21c71d1da`。共用一个函数不够，输入必须是同一个列表。递归移除还会误删本身就叫 `cache_control` 的工具参数。给定线路时转换是确定的，而 `api_format` 会和摘要一起记录（D3） |
| D3 | `LLM_CALL_STARTED` 新增 `tools_schema_hash` 和 `api_format`。`tools_hash` 保持原义（只含工具名） | 字段是增量的：replay 的 payload 是宽松的（`replay/schema.py`），读旧 replay 的代码照常工作。没有 `api_format`，模型名不变的 `/provider` 切换看起来就像什么都没变 |
| D4 | `agentao.log` 按通道比较 D1 摘要：`_ChannelLog`（`_logging.py:130`）新增 `tools_digest`，初值为空列表的摘要。每次请求都比较，**空列表或没有工具列表也算在内**。工具行只有两种状态：`Tools (N available, changed, <digest>): <names>`，或 `Tools (N available, unchanged)`。没有变化的空列表不记行，和现在一样。删除 `LLMClient._last_tools_hash` | 两类读者用同一套算法、同一份输入。`CLAUDE.md` 要求调试时先读 `agentao.log`，所以日志不能对变了的工具列表说 `unchanged`。现在空列表被跳过且不保存，`A → [] → A` 的最后一个 `A` 会被记成 unchanged。按通道保存，辅助调用（每次一个新的 `_ChannelLog`）就不会改动主通道的状态。不区分"工具名变化"和"只有定义变化"：日志打印工具名和摘要，读的人自己能比较 |
| D5 | 服务商给出模型名的每个位置都要读，以最后一个有效值（非空字符串）为准：Chat Completions 在跳过没有 `choices` 的 chunk **之前**读 `chunk.model`；Responses 在每个携带完整 response 的事件上读 `event.response.model`：`response.created`、`response.queued`、`response.in_progress`、`response.completed` 和 `response.incomplete`；Anthropic 保持读 `message_start`；非流式路径读 SDK 响应的 `model`。`_StreamAccumulator` 新增内部的 `response_model_reported`，每次读到时设置，并由 `_StreamAccumulator.build()` 传给 `_StreamResponse`，做法和现有的 `finish_reason_reported` 一样（`_stream_response.py:151–158`）。`LLM_CALL_COMPLETED` 新增 `response_model`：上报值，否则为 `None`。没有上报模型时，`agentao.log` 的模型行记为 `Model: <m> (fallback)`，`<m>` 是配置模型；非流式路径上 SDK 响应缺少模型时也是如此。事件仍为 `None` | 用 `None` 而不是配置模型，事件就不会说出服务商没说过的话，而且单凭 `None` 就能区分两种情况，事件不需要另加标记。日志仍然打印回退值，所以需要这个内部标记来标注。响应对象上的 `response.model` 保留回退值，供其他使用方读取。请求侧没有任何改动，Chat Completions 的 golden file 仍然成立（`llm/CLAUDE.md`） |
| D6 | `LLM_CALL_COMPLETED` 新增两个独立标记：`cache_read_tokens_reported` 和 `cache_creation_tokens_reported`。**SDK 解析后的值**是有效计数时才算已上报：是 `int`、不是 `bool`、不为负。SDK 在适配器拿到值之前就做了类型转换（openai 2.24.0 把 `true` 转成 `1`，把 `"42"` 转成 `42`），所以判断针对解析后的值，不读原始 HTTP 响应。各适配器在**归一化之前**记录：Anthropic 的 `_Usage` 检查 `fields` 里的值，Responses 的 `_Usage` 检查 `getattr(details, ...)`，两个包装类把标记作为属性暴露。新增 `_usage.py::cache_token_reports(usage) -> (bool, bool)`：有这些属性时直接读；否则按 `cache_token_counts` 的同一顺序、用同一个有效性判断读原始 SDK usage。`agentao.log` 用同一组标记：未上报的计数记为 `Cache Creation Tokens: not reported` | 标记必须在信息还存在的地方记录。对没有经过 SDK 模型的 usage 对象，同一个判断仍起保护作用。它和 `cache_token_counts` 已经拒绝的值一致（`tests/test_cache_usage_totals.py:143`：`True`、`-3`、字符串），区别只是有效的 0 算已上报。计数保持原样（未给出时为 0），会话累计、`TurnOutcome` 和指南的约定都不动。用两个标记，是因为旧的计数字段改成 `None` 会破坏现有读者 |
| D7 | 本改动之前写的 replay 没有这些新字段。缺字段表示"未知"，既不表示"未上报"，也不表示"未命中" | 否则每份旧 replay 读起来都是一连串缓存未命中 |
| D8 | 仅作文档说明：缓存读取比例是 `cache_read_tokens / prompt_tokens`，两者从不相加。不计算、也不判断这个比例 | 每条线路的 `prompt_tokens` 都已包含缓存部分。在 Anthropic 上它是 `input_tokens + cache_creation + cache_read`（`_anthropic_messages.py:462–467`）。比例下降本身不是信号：`800/1000 → 800/2000` 读取的仍是 800 个 Token |
| D9 | replay 渲染只展示观测到的事实（`cli/replay_render/`）。`llm_call_completed` 行（`_summary.py`）在 `response_model` 不为 `None` 时显示 `model=<served>`；对应标记表示已上报时显示 `cached=N` 和 `cache-write=N`，包括 0。没有标记时（旧 replay，D7）沿用现在的规则：非零才显示。raw 视图（`_views.py::_render_replay_raw`）记住文件中上一条 `llm_call_started`，按调用方分开：主代理跨轮次比较；子代理按各自的 `turn_id` 比较，不与父代理或兄弟子代理交叉比较（兄弟子代理共用同一个 `parent_turn_id`）。当 `system_prompt_hash`、`tools_schema_hash` 或 `api_format` 与它不同时，在本条 started 行后加 `Δsystem`、`Δtools` 或 `Δwire`。两条事件都有该字段才标记。grouped 视图不变 | 现在只有非零时才显示 `cached=`（`_summary.py:181`），信息量最大的"上报为 0"反而从不出现。`_summarize_replay_event` 一次只渲染一个事件，相邻差异应由遍历文件的视图来做。渲染只陈述事实，不判断两次调用是否可比较，也不判断读取量为什么下降（§7） |

## 3. 不在本设计内：Token 锚点

工具定义变化后，Tier-1 Token 锚点算的仍是旧的工具定义（`context_manager.py:554–588`）。修法是由 D1 摘要的变化触发 `invalidate_token_anchor()`（`context_manager.py:523`）。这属于 MCP 后台连接的设计，它是这个信号的第一个使用方。

现有两条路径也有同样的问题，各自只影响一次请求：

- `"refresh_tools": true`：runner 在 `_runner.py:558` 刷新，晚于 `:526` 的估算。
- `/goal` 注入 `update_goal`。

那份设计落地时应一并检查这两条。摘要在 `run_llm_call` 里计算，晚于估算，所以那份设计还得把摘要提前到构建请求工具列表的地方计算。

## 4. 开销

每次 LLM 调用都要对工具列表做 `json.dumps` 加 SHA-256，共两次（事件和日志各一次）。评审用 92 个模拟工具、71 KB JSON 实测，每次摘要约 0.85 ms。相对一次 LLM 调用这个量级很小，所以直接计算。不按列表对象缓存：那样要处理原地修改和嵌套变化。只有实际测量表明需要时再考虑。

## 5. 测试

- **摘要：**
  - 参数名、描述或顺序变化时摘要会变；列表相同时摘要相同；`None` 和 `[]` 的摘要相同。
  - 参数改名时 `tools_hash` 不变，以此固定 D3。
  - Chat Completions 打开 prompt cache 时，同一次请求里日志工具列表的摘要等于事件的 `tools_schema_hash`，而实际发送的请求体仍带 `cache_control`。以此固定 D2。
- **`agentao.log` 工具行：** 两种状态；参数改名记为 `changed`；`A → [] → A` 每一步都记为 `changed`；两次主调用之间的辅助调用不改变主通道的状态。
- **`agentao.log` 响应块：** 没有上报模型时为 `Model: <m> (fallback)`；未给出的计数为 `not reported`。`tests/test_llm_response_log.py:69` 从 `0` 改为 `not reported`，因为那个 fixture 没有给出写入量。
- **每条线路，用真实 SDK、只替换 socket**（`tests/support/anthropic_wire.py`、`tests/support/openai_responses_wire.py`，以及 Chat Completions 的流式 fixture）：
  - 响应给出模型时能读到；没给出时 `response_model` 为 `None`。
  - §1 的三条回归：Chat 只在最后一个 chunk 给出 `served`；Responses 只在结束事件给出 `served`；Responses 先 `early` 后 `served`，读到 `served`。最后一条固定优先级。
  - 缺失、显式 0、有效正数各自得到正确的标记；§1 的四种缓存情况各自得到正确的一对标记，计数仍为 `(0, 0)`。
  - Responses 的 fixture 会严格校验每个事件（`tests/support/openai_responses_wire.py:177`），所以缺少 `model` 或 `cached_tokens` 的情况沿用现有 fixture 的做法：先校验事件，再删除字段。
  - `tests/test_openai_responses_adapter.py:326–333` 在 `response.created` 上给出 `gpt-test-2026`，在 `response.completed` 上给出 `gpt-test`，并断言前者。按 D5 以最后一个为准，所以这个 fixture 改为两个事件用同一个模型名。
- **`cache_token_reports()` 单元测试：** `True`、字符串和负数都算未上报。真实 SDK 在适配器拿到之前就会转换这类值，所以这些输入在这里测，不在线路上测。
- **`LLM_CALL_COMPLETED`：** 带上新字段；未上报时 `response_model` 为 `None`。
- **replay 渲染：**
  - 旧 replay 有 `system_prompt_hash`，但没有新字段：系统提示词变化仍显示 `Δsystem`，因为这个字段早已记录（`runtime/llm_call.py:102`）；不显示 `Δtools`、`Δwire` 和 `cached=0`。不需要版本判断。
  - 读取量上报为 0 时显示 `cached=0`；未上报时什么都不显示。
  - raw 视图中，两条 started 事件之间 `tools_schema_hash` 变化时显示 `Δtools`；值相同时不标记。
- Chat Completions 的 golden file（`tests/test_llm_api_extraction_noop.py`）**不重新生成**也能通过。

## 6. 要更新的文档（中英两版）

- `developer-guide/{en,zh}/part-4/2-agent-events.md`：`LLM_CALL_STARTED` / `LLM_CALL_COMPLETED` 的新字段。
- `developer-guide/{en,zh}/part-6/6-observability.md`：replay 行、`Δ` 标记和 `agentao.log` 的新写法。
- `CHANGELOG.md` 的 `[Unreleased]`。

## 7. 不做的事

- 判断两次调用是否可比较（同一端点、同一实际模型、中间没有压缩）。`api_format` 和模型名都相同，仍可能换了服务商（`runtime/model.py:185–195` 为此记录了 `base_url_changed`）；而且这条规则需要跨轮次、跨压缩、跨失败调用的状态。
- 判断缓存读取比例下降，或把未命中标为"无记录的变化"（D8）。
- 推断未命中的原因（TTL、淘汰）。
- grouped replay 视图中的 `Δ` 标记。
- 修改费用统计或会话累计。
- CLI 里实时的逐轮缓存警告。
