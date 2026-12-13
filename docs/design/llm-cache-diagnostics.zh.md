# 缓存诊断：两次请求之间变了什么

状态：草案，尚未实现。目标版本：0.5.26。部分借鉴自 pi-mono `d71e7d693`（"compare served model IDs in cache miss detection"）。
英文版：[llm-cache-diagnostics.md](llm-cache-diagnostics.md)。

## 1. 问题

长会话花掉的 Token 比预期多时，读 replay 或 `agentao.log` 的人应该能判断：相邻两次请求之间，缓存前缀是否可能保住；如果没保住，请求的哪一部分变了。现在有三个缺口让人判断不了。

**1. 工具定义的变化看不见。** `runtime/llm_call.py:61–67` 的 `tools_hash` 只对排序后的工具**名**做哈希。实验中把参数名从 `query` 改成 `keywords`，工具名保持 `mcp_demo_search`，两次请求的 `tools_hash` 都是 `0ef83aab362fc718`。`agentao.log` 也有同样的盲区：`llm/_logging.py:353–361` 只比较工具名，记的是 `Tools (N available, unchanged)`。服务商把工具 schema 当作提示词的一部分来缓存，恰恰是这种变化会引起缓存写入。

**2. 没有记录实际响应的模型。** `LLM_CALL_STARTED` 带的是配置里的 `agent.llm.model`。`_StreamAccumulator` 一开始就把 `response_model` 设为配置模型（`llm/_stream_response.py:94`），只有响应里给出模型名时，适配器才会覆盖它：

- `_openai_completions.py:402`
- `_anthropic_messages.py:834`
- `_openai_responses.py:690`

读的人分不清"服务商返回了模型 X"和"服务商什么都没说"。

**3. "未上报"和"为 0"看起来一样。** 信息在适配器内部就丢了，`cache_token_counts()`（`llm/_usage.py:54–74`）根本看不到：

- Anthropic 的 `_Usage` 读的是 `fields.get("cache_read_input_tokens", 0)`（`_anthropic_messages.py:474–480`）。
- Responses 的 `_Usage` 读的是 `positive_int(None)`，结果为 0（`_openai_responses.py:484–492`）。

以下四种情况最后都是 `(0, 0)`：

- 两者都未上报
- 只上报了读取量 0
- 只上报了写入量 0
- 两者都上报为 0

读取量和写入量是分别上报的，一个标记描述不了。agent-events 指南写明"服务商未给出时为 `0`"，这一点保持不变。

## 2. 决策

| # | 决策 | 理由 |
|---|---|---|
| D1 | 新增叶子模块 `agentao/llm/_tool_digest.py::tool_schema_digest(tools) -> str`：对 `json.dumps(tools, ensure_ascii=False, separators=(",", ":"))` 做 SHA-256，取前 16 位十六进制。不对键排序 | 覆盖工具名、描述、参数和顺序，即请求实际发送的工具列表的全部内容。保留键顺序，因为它是实际发送字节的一部分。只存摘要，从不存 schema 原文。做成叶子模块，是因为 `runtime/` 和 `llm/_logging.py` 都要用 |
| D2 | 摘要针对 runner 传入的规范 OpenAI 格式列表，不针对转换后的线路请求体 | 给定线路时转换是确定的，而 `api_format` 会和摘要一起记录（D3）。prompt cache 标记采用 copy-on-mark 放置（`llm/_cache_control.py`），不会动这个列表 |
| D3 | `LLM_CALL_STARTED` 新增 `tools_schema_hash` 和 `api_format`。`tools_hash` 保持原义（只含工具名） | 字段是增量的：replay 的 payload 是宽松的（`replay/schema.py`），读旧 replay 的代码照常工作。没有 `api_format`，模型名不变的 `/provider` 切换看起来就像什么都没变 |
| D4 | `agentao.log` 用同一个摘要。`LLMClient._last_tools_hash` 改存摘要字符串。摘要相同时记 `unchanged`，工具名不同时记 `changed: <names>`，只有摘要不同时记 `changed (definitions only)` | 两类读者用同一套算法。`CLAUDE.md` 要求调试时先读 `agentao.log`，所以日志不能对变了的工具列表说 `unchanged` |
| D5 | `_StreamAccumulator` 新增 `response_model_reported = False`。三个适配器里设置 `response_model` 的那三行，同时把它设为 `True`。非流式路径上，SDK 响应带非空 `model` 时为 `True`。`LLM_CALL_COMPLETED` 新增 `response_model`（上报值，否则为 `None`）和 `response_model_reported` | 用 `None` 而不是配置模型，事件就不会说出服务商没说过的话。响应对象上的 `response.model` 保留现有的回退值，供其他使用方读取。请求侧没有任何改动，Chat Completions 的 golden file 仍然成立（`llm/CLAUDE.md`） |
| D6 | `LLM_CALL_COMPLETED` 新增两个独立标记：`cache_read_tokens_reported` 和 `cache_creation_tokens_reported`。各适配器在**归一化之前**记录：Anthropic 的 `_Usage` 看键是否出现在 `fields` 里，Responses 的 `_Usage` 看 `getattr(details, ...)` 是否不为 `None`，两个包装类把标记作为属性暴露。新增 `_usage.py::cache_token_reports(usage) -> (bool, bool)`：有这些属性时直接读；否则按 `cache_token_counts` 的同一顺序读原始 SDK usage，字段不为 `None` 即算已上报 | 标记必须在信息还存在的地方记录。计数保持原样（未给出时为 0），会话累计、`TurnOutcome` 和指南的约定都不动 |
| D7 | 本改动之前写的 replay 没有这些新字段。缺字段表示"未知"，既不表示"未上报"，也不表示"未命中" | 否则每份旧 replay 读起来都是一连串缓存未命中 |
| D8 | 缓存读取比例是 `cache_read_tokens / prompt_tokens`，两者从不相加 | 每条线路的 `prompt_tokens` 都已包含缓存部分。在 Anthropic 上它是 `input_tokens + cache_creation + cache_read`（`_anthropic_messages.py:462–467`） |
| D9 | 同一会话中相邻两次调用满足以下条件时**可比较**：两者之间没有成功的压缩；`api_format` 相同；两者都 `response_model_reported` 且值相同；两者都 `cache_read_tokens_reported`。对可比较的一对，replay 渲染标出 `system_prompt_hash`、`tools_schema_hash`、`response_model` 中哪些变了。三者都没变而读取比例下降时，显示"无记录的变化"。不可比较的一对标出原因 | 这些是诊断线索，不是原因。请求什么都没变，服务商也可能淘汰前缀或让它过期。渲染只说什么变了，不猜为什么 |
| D10 | replay 渲染（`cli/replay_render/_summary.py`）：`llm_call_completed` 行在读取量上报为 0 时显示 `cached=0`，未上报时不显示；实际响应模型与开始时的模型不同时，才加 `model=<served>`。`llm_call_started` 行在与本会话上一次调用不同时，加 `Δsystem` / `Δtools` / `Δwire` | 现在只有非零时才显示 `cached=`（`_summary.py:181`），信息量最大的"上报为 0"反而从不出现 |

## 3. 不在本设计内：Token 锚点

工具定义变化后，Tier-1 Token 锚点算的仍是旧的工具定义（`context_manager.py:554–588`）。修法是由 D1 摘要的变化触发 `invalidate_token_anchor()`（`context_manager.py:523`）。这属于 MCP 后台连接的设计，它是这个信号的第一个使用方。

现有两条路径也有同样的问题，各自只影响一次请求：

- `"refresh_tools": true`：runner 在 `_runner.py:558` 刷新，晚于 `:526` 的估算。
- `/goal` 注入 `update_goal`。

那份设计落地时应一并检查这两条。摘要在 `run_llm_call` 里计算，晚于估算，所以那份设计还得把摘要提前到构建请求工具列表的地方计算。

## 4. 开销

每次 LLM 调用都要对工具列表做一次 `json.dumps` 加 SHA-256。`tool-search.md` 里 92 个工具的配置约 70 KB JSON（可用 `scripts/measure_tool_tokens.py` 重建）。实现时实测；若每次超过约 1 ms，就按列表对象缓存结果：runner 只在 `_runner.py:471` 和 `:559` 两处构建这个列表。

## 5. 测试

- **摘要：**
  - 参数名、描述或顺序变化时摘要会变；列表相同时摘要相同。
  - 参数改名时 `tools_hash` 不变，以此固定 D3。
- **`agentao.log`：** 工具行的三种状态（unchanged、工具名变化、只有定义变化）。
- **每条线路，用真实 SDK、只替换 socket**（`tests/support/anthropic_wire.py`、`tests/support/openai_responses_wire.py`，以及 Chat Completions 的流式 fixture）：
  - 响应给出模型时 `response_model_reported` 为真，没给出时为假。
  - §1 的四种缓存情况各自得到正确的一对标记，计数仍为 `(0, 0)`。
- **`LLM_CALL_COMPLETED`：** 带上新字段；未上报时 `response_model` 为 `None`。
- **replay 渲染：**
  - 没有新字段的旧 replay 不显示 `Δ` 标记，也不出现"不可比较"的噪音。
  - `tools_schema_hash` 变化的可比较一对显示 `Δtools`。
  - 两次调用之间有压缩时，这一对不可比较。
- Chat Completions 的 golden file（`tests/test_llm_api_extraction_noop.py`）**不重新生成**也能通过。

## 6. 要更新的文档（中英两版）

- `developer-guide/{en,zh}/part-4/2-agent-events.md`：`LLM_CALL_STARTED` / `LLM_CALL_COMPLETED` 的新字段。
- `developer-guide/{en,zh}/part-6/6-observability.md`：replay 行和可比较规则。
- `CHANGELOG.md` 的 `[Unreleased]`。

## 7. 不做的事

- 推断未命中的原因（TTL、淘汰）。
- 修改费用统计或会话累计。
- CLI 里实时的逐轮缓存警告。
