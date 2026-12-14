---
status: partial
shipped_in: "0.5.25"
---

# 工具结果中的媒体内容

**状态：** P2 已实施（MCP 工具图片，按服务器以 `"images": true` 开启）；P3 未开始。首稿证据引用自 `main` @ `01adb6b1`，第二轮修订的证据引用自 `main` @ `43e993d0`。

**2026-12-06 按评审修订。** 评审找到初稿漏掉的五个接缝（§1.6）和四处可以砍简的地方。评审提出的路线里 P0 与 P2 冲突，用一个内部载体（Q8）解决。

**按第二轮评审修订。** P2 收窄为：**MCP 工具返回一张图片，模型在下一次请求中读取。** 主要改动：
- **图片不进历史。** 历史只保留文字结果，图片只附在实际发出的请求副本上（Q3）。首稿的内联保存、微压缩改动、摘要器改动和混合字节哈希都删掉了。
- **限量放在 MCP 入口，解码前先检查**；每次模型请求最多附一张工具图片（Q4）。
- **内部只传文字结果加一个可选图片**（Q8）。执行器、Hook、formatter 和回放看到的仍是现有文字结果。
- **首轮只探测 Anthropic Messages 一个端点**（Q2）。其他线路首版发送文字说明。
- 评审漏掉的三个接缝也写进了设计：附加的唯一落点、拒图时的重发、token 锚点（Q3、Q7）。
- 首稿用「回放和会话文件会落下图片」作为不进历史的理由。这条理由不成立：用户图片（`chat(images=)`）今天就在历史、会话文件和 `LLM_CALL_DELTA` 里，这样恢复会话才能重发。工具图片不进历史的理由是来源不同，见 Q3。

**2026-12-08 按探测修订。** 对 Anthropic 和 OpenAI 兼容端点做了真实探测（Q2）。主要改动：
- **三条线路首版都附加图片**（Q2）。`openai-completions` 上 DashScope、DeepSeek、xAI 都支持，Gemini 兼容层明确拒绝，纯文本模型会静默丢弃，后两种都有兜底。`openai-responses` 上 DashScope 和 xAI 支持，适配器要改一处（Q2）。
- Gemini 原生线路不在本设计范围内（Q2）。
- **工具图片的拒图重发不再要求错误文案匹配 `_is_image_unsupported`**，并加了本会话锁存（Q7）。
- P1 已完成（§5）。

**按第三轮评审修订（2026-12-08）。** 评审指出降级承诺超出了已验证的行为，五处已改：
- **错误文本去掉内联图片数据后才发出。** 端点可能在错误里回显图片的 `data:` URL，今天它会原样进入 `LLM_CALL_COMPLETED.error_message` 和回放（Q3）。
- **拒图降级挪进 `_send` 内部**，先排除容量错误，不再用 `_is_tool_schema_error` 排除，每次逻辑请求最多降级一次（Q7）。
- **锁存只凭端点级证据**，按 `(api_format, base_url, model)` 记在实例上（Q7）。
- **静默丢弃写成已知限制**，目标和验收改成可验证的承诺（§2、Q2、§6）。

**按第四轮评审修订（2026-12-08）。** 复审又指出四处：
- **脱敏改为按值匹配。** Anthropic 线路的图片在 `source.data` 里，没有 `data:` 前缀，一张 1×1 PNG 的 base64 只有 92 个字符，原规则两条都漏（Q3）。
- **锁存条件收紧。** `_is_image_unsupported` 对 `does not support WebP images` 这类单张图片的限制也返回真，不能当作端点能力的证据（Q7）。
- **上下文超限也先去掉工具图片**，再进入溢出梯级（Q3、Q7）。
- **带工具图片的请求不更新历史锚点。** 端点静默丢图时，`prompt_tokens` 不含图片，按估算扣减会让锚点偏低（Q7）。

**按第五轮评审修订（2026-12-08）。** 容量错误先去图、带图请求不设锚点两项已闭合。又改了五处：
- **带工具图片的发送失败时，对外只给状态码、异常类名和错误代码。** 按值脱敏只处理至少 16 个字符的片段，挡不住更短的回显（Q3）。
- **锁存要求错误文本明确说部件类型不被接受。** 参数路径只用来确认位置，不能单独作为证据（Q7）。
- **`McpTool.execute()` 保持返回 `str`。** 图片经执行器专用的私有入口传递（Q8）。
- **只有首次发送带图。** 删掉 §6 里走不到的"压缩后带图"用例（Q7、§6）。
- **Q6 收窄**：说明行的哈希只说明工具返回了哪张图，不说明它是否发出。

**按第六轮评审修订（2026-12-08）。** 锁存判据、`McpTool.execute()` 的公开契约、压缩后验收和回放说明已闭合。又改了三处：
- **带工具图片的发送失败时，对外只给 HTTP 状态码和本地异常类名。** 供应商的错误代码和类型也不输出：评审用 OpenAI SDK 证实 PNG 开头的 16 个字符可以原样出现在 `error.code`（Q3）。
- **流内错误纳入降级。** Responses 的 `ResponsesStreamError` 和 Anthropic 的流内错误都没有 400 状态码，原规则接不住（Q7）。
- **区分 `_send` 层的发送和 `LLMClient` 内部的 HTTP 尝试。** 后者复用同一个请求，保留图片，也遵守同一套错误输出规则（Q3）。

**按第七轮评审修订（2026-12-08）。** 错误字段泄露和客户端内部重试两项已闭合。又改了两处流内错误规则（Q7、§6）：
- **输出门槛统一。** 已经向宿主发出正文或推理时，任何图片相关的流内恢复都不做，包括溢出恢复。`progress_made` 只管正文，不管推理。
- **流内请求体超限。** 现有分类器只认 HTTP 状态码，对流内错误永远是假。按字节上限文案做去图重发这一步；现有的请求过大恢复不扩展，写成已知限制。

**来由。** 一份建议把两件事放在一起提：一个把普通函数变成工具的适配器，以及能携带 Image / Audio / Video / Document 部件的工具结果。评审（2026-12-06）把它们拆开：
- 适配器就是 [host-api-ergonomics-review.zh.md](host-api-ergonomics-review.zh.md) 里的 F9，仍然按需做（方案 A）。草案见 [host-dx-primitives.zh.md](host-dx-primitives.zh.md)。
- 工具结果携带媒体是另一项契约改动，本文是它的设计。

英文版：[tool-result-media.md](tool-result-media.md)。

## 1. 现状

### 1.1 公开契约是 `str`

`Tool.execute()` 和 `AsyncToolBase.async_execute()` 都声明 `-> str`（`agentao/tools/base.py:195-245`）。开发者指南也这样教（`developer-guide/{en,zh}/part-5/1-custom-tools.md`）。`McpTool`（`agentao/mcp/tool.py:88`）是 `Tool` 的子类，和宿主工具走同一个执行器和格式化器。

### 1.2 非 `str` 结果已由执行器转成文本（D1，已修复）

撰写首稿时，执行器不检查 `tool.execute()` 的返回类型，非 `str` 结果会跳过落盘、硬上限和 Unicode tag 清洗，原样进入历史，并以 repr 的形式到达 hook 和回放（§7 D1）。#696（`b9761ebc`）在执行器里加了 `ToolExecutor._as_text`（`runtime/tool_executor.py:548, 554, 816`），所有非 `str` 结果都在这里转成文本。所以执行器之后的每个消费方今天都只看到 `str`。

### 1.3 三条线路对工具结果里的列表处理各不相同

| 线路 | 工具结果的翻译 | 对含图片部件的列表的效果 |
|---|---|---|
| `anthropic-messages` | `_tool_result_block` → `_content_blocks`（`llm/_anthropic_messages.py:203-250, 345-366`） | 文本和图片变成 `tool_result` 的内容块。发不出去的图片变成文字说明（#485、#615）。 |
| `openai-responses` | `function_call_output.output = _text_of(content)`（`llm/_openai_responses.py:205-230, 328-333`） | 压平成文本。非文本部件变成一行说明（#615）。首版要改成发送部件列表，见 Q2。 |
| `openai-completions` | 原样透传（`llm/_openai_completions.py:239-276`，只改写 id 和 `image_url` 的形状） | 原样发送。各端点是否接受 `role: "tool"` 消息里的图片部件不一，见 Q2 的探测结果。 |

### 1.4 已经在丢媒体的现有来源：MCP

`render_call_result`（`agentao/mcp/resources.py:359-400`）把 MCP 的 `image` 块渲染成文本 `[image: <mime>, <size>]`，模型看不到图像本身。本设计只服务这一个来源。

同一文件的 `render_blob`（`resources.py:288-315`）已有「先估算大小、再严格解码」的做法：先用 `decoded_size` 比较上限，再 `base64.b64decode(..., validate=True)`。工具图片照此办理。

### 1.5 用户消息里的图片已有规则

`chat(images=...)` 在 **user** 消息里构造带 `data:` URL 的 `image_url` 部件（`runtime/chat_loop/_runner.py:402-430`），并把它们存进历史。这些规则已经生效：
- 供应商拒图时，去掉图片后用同一个 `_send` 重发一次（`_runner.py:1557-1600`，#480，由 #483 修复）。这条路径的判断条件之一是 `_history_has_images()`（`_runner.py:1857`）。
- 真正的上下文溢出从不移除图片（`_runner.py:1806-1830`）。
- `media_limits.py` 集中定义图片上限（`MAX_IMAGE_BYTES` = 20 MiB、`MAX_IMAGES_PER_TURN` = 16、`SUPPORTED_IMAGE_FORMATS`）和 `sniff_image_mime`。`/image`（#478）和 ACP（#481）都在用。
- `agentao.log` 记录请求时，把内联图片概括成 `image_url (<n> chars, inline base64)`，不写 base64（`llm/_logging.py:261-280`）。
- 回放的 `LLM_CALL_DELTA`（默认开启）和 `LLM_CALL_IO`（需显式开启）原样携带消息列表（`runtime/llm_call.py:100-132`），会话保存直接序列化 `agent.messages`（`embedding/sessions.py:296-316`）。所以用户图片会进入回放和会话文件。这是现有设计：恢复会话时要重发这些图片。

## 2. 目标与非目标

**目标**
- 开启了该功能的 MCP 服务器返回一张图片后，在探测确认支持的端点上，模型在紧接着的那次请求里能读取这张图（首版三条线路都附加，见 Q2）。
- 关闭开关、线路不支持、端点拒图或静默丢弃时，同一个工具调用 ID 对应的文字结果和图片说明行仍在。端点明确拒图时，本轮不因图片失败。
- 图片字节只出现在实际发给模型的请求里。Hook、事件、日志、回放和会话文件都不出现，端点在错误里回显的也不例外（Q3）。

**非目标**
- 宿主工具返回媒体。和 F9 一样按需再做。公开的 `-> str` 契约不变（Q8）。
- 图片跨请求保留。模型需要再看时，再调用一次工具。
- 音频、视频和一般文档。
- ACP 转发工具结果图片。ACP 继续发送文字结果。
- 以媒体作为*参数*的工具。
- 改变 `chat()` / `arun()` / `astream()` 的返回类型。

## 3. 设计问题，按决策顺序

### Q1. 请求副本里的表示（OpenAI 部件）

在每条线路上，历史都是 OpenAI 形状的字典（根 `CLAUDE.md` 的 *LLM wire protocols*）。附加图片时，把请求副本里那条工具消息的 `content` 从字符串换成 `[{"type": "text", "text": <原文字结果>}, {"type": "image_url", "image_url": {"url": "data:<mime>;base64,..."}}]`。这是用户图片已经在用的形状，Messages 适配器已经会把它翻译成 `tool_result` 的内容块。

- 只允许使用 `data:` URL 的 `image_url`。`http(s)` URL 会让供应商去抓取由工具选定的地址，这正是 `url_policy.py` 要防的 SSRF 类问题。
- 否决：在历史里引入 agentao 专有的部件类型。

### Q2. 各线路的支持范围与降级

这一节用探测结果填写，不照抄厂商文档（`review-method-rules.zh.md` 第 7 条：跑代码）。

| 线路 | 首版 | 依据 |
|---|---|---|
| `anthropic-messages` | 附加图片 | 探测通过（下表） |
| `openai-completions` | **附加图片** | 多数探测端点支持。不支持的两种情况都有兜底，见下文 |
| `openai-responses` | **附加图片**，适配器改一处 | API 规范支持（`function_call_output.output` 可以含 `input_image`，见 `openai` SDK 2.24.0 的 `types/responses/response_input_item_param.py`），探测的端点支持（下文）。适配器今天把 tool 消息压平成文本（§1.3），见下文「Responses 适配器的改动」 |

**探测（2026-12-08）。** 方法：模型先真实调用一次工具，它的 assistant 消息原样带回（保留 thought signature 和 `reasoning_content`），工具结果是 `[text, image_url]`，图片用 `data:` URL，是一张随机纯色的 128×128 PNG，要求模型说出颜色。每个目标测两种颜色，都答对才算看得见。另外两项作对照：user 消息带图（模型本身有没有视觉），以及工具结果是纯文本部件列表（端点接不接受列表形式的 `content`）。凡是能连通的目标都接受纯文本部件列表。探测脚本不在仓库里。

| 线路 | 端点 | 模型 | user 消息带图 | 工具结果带图 | 结论 |
|---|---|---|---|---|---|
| `anthropic-messages` | `api.anthropic.com` | `claude-sonnet-4-6` | 看得见 | 2/2 | 支持 |
| `openai-completions` | DashScope `compatible-mode/v1` | `qwen3.5-plus`、`qwen3.8-max`、`qwen4-max`、`qwen3-vl-plus`、`qwen3.8-omni-flash` | 看得见 | 各 2/2 | 支持 |
| `openai-completions` | DashScope `compatible-mode/v1` | `qwen3.7-max` | 400（纯文本模型） | 请求成功，模型答"没有图" | **静默丢弃** |
| `openai-completions` | `api.deepseek.com` | `deepseek-chat` | 看得见 | 2/2 | 支持 |
| `openai-completions` | `api.x.ai` | `grok-4-fast-non-reasoning` | 看得见 | 2/2 | 支持 |
| `openai-completions` | Gemini OpenAI 兼容层（`generativelanguage.googleapis.com/v1beta/openai/`） | `gemini-flash-latest` | 看得见 | 400 `Invalid content part type: image_url` | **明确拒绝** |
| `openai-completions` | `api.openai.com` | — | 未测（key 无效） | 未测 | 规范上 tool 消息只允许 text 部件（`openai` SDK 2.24.0 的 `types/chat/chat_completion_tool_message_param.py`），预计明确拒绝 |

DashScope 的文档也写明 tool 消息的 `content` 可以是含 `image_url` 的数组（[Function Calling](https://help.aliyun.com/zh/model-studio/qwen-function-calling)）。`qwen3-max` 在所用的 key 下返回 `model_not_found`，没有测成。

**为什么 `openai-completions` 首版也开启。**
- 适配器原样透传，不用改（§1.3）。
- 探测过的端点里，DashScope、DeepSeek、xAI 都支持，覆盖了 agentao 常用的 OpenAI 兼容端点。
- 不支持的两种情况都有兜底，而且兜底不依赖端点名单：
  - **明确拒绝**（Gemini 兼容层，预计还有 OpenAI 官方端点）：走 Q7 的拒图降级，本轮不因图片失败。Gemini 的这条文案算端点级证据，之后的请求不再附加。Gemini 的拒绝文案 `_is_image_unsupported` 认不出（它认 `invalid content type`，Gemini 写的是 `invalid content part type`），所以工具图片的重发不能只靠文案匹配，见 Q7 第 1 条。
  - **静默丢弃**（纯文本模型，如 `qwen3.7-max`）：请求成功，模型看不到图，agentao 也无从得知。**这是已知限制。** 说明行（Q5）只保证文字结果里仍有图片的元数据，不保证模型会承认看不到。运行时察觉不到丢弃，所以之后的请求仍会附加，每次白付一张图的输入 token。探测里 `qwen3.7-max` 答了"没有图"，那是一次观察，不是保证。
- 不采用按端点名单开关：兼容端点太多，名单必然过期，而兜底已经保证不失败。

**`openai-responses` 的探测（2026-12-08）。** 方法同上，工具结果写成 `function_call_output.output: [input_text, input_image]`，图片用 `data:` URL。

| 端点 | 模型 | user 消息带图 | 工具结果带图 | 结论 |
|---|---|---|---|---|
| DashScope `api/v2/apps/protocols/compatible-mode/v1` | `qwen3.8-max`、`qwen4-max`、`qwen3.5-plus` | 看得见 | 各 2/2 | 支持 |
| DashScope `api/v2/apps/protocols/compatible-mode/v1` | `qwen3.7-max` | 400 `only supports text`（纯文本模型） | 请求成功，模型答"没有图" | **静默丢弃** |
| DashScope `compatible-mode/v1` | `qwen3.8-max` | 看得见 | 2/2 | 支持 |
| `api.x.ai/v1` | `grok-4-fast-non-reasoning` | 看得见 | 2/2 | 支持 |
| `api.openai.com` | — | 未测（key 无效） | 未测 | 规范支持（见上表），预计支持 |

agentao 的 Responses 线路是无状态的（`store: false`），所以 DashScope `qwen3.8-max` 和 xAI 又以 `store: false` 复测了一次，结果相同。`qwen3-vl-plus` 在 Responses 端点上返回 `Unsupported model`，没有测成。

**Responses 适配器的改动。** tool 消息的 `content` 是含图片部件的列表时，`function_call_output.output` 用 `_input_parts` 生成的部件列表（user 消息的图片今天已经这样翻译成 `input_image`），其余情况仍用 `_text_of`（`llm/_openai_responses.py:329-333`）。历史里的 tool 消息始终是字符串（Q3），所以只有附加了图片的请求副本会走新分支。按 `agentao/llm/CLAUDE.md`，用真实 SDK 加脚本化 socket 测试（`tests/support/openai_responses_wire.py`）。两类兜底与 `openai-completions` 相同。

**Gemini 原生线路不在本设计范围内。** Gemini 兼容层上，工具图片走上面的拒图兜底。原生线路是 `llm-api-adapters.zh.md` 里尚未授权的 `gemini-api` 提案，原生 API 对工具结果中图片的支持留到那里的线路比较（§3）中验证。

**任何适配器都不把图片挪进合成的 `user` 消息。** 模型会把用户没写过的文字当成用户的一轮，`CLAUDE.md` 里 "kept request" 的规则防的正是这种风险。

### Q3. 图片的生命周期：只活到下一次模型请求

**不进历史。** 用户图片存进历史，是因为它是用户自己的附件，恢复会话时要重发。工具图片来自第三方 MCP 服务器，每次调用都可能返回，模型通常只需看一次。所以历史、会话文件和回放只保留文字结果，图片只附在请求副本上。这样首稿 §1.6 的微压缩和摘要器接缝不再需要改动。

**唯一落点。** 附加由 `_send`（`_runner.py:1535`）决定，它也是追加 volatile tail 的唯一位置。规则：
- **写时复制。** 只改请求副本里那条工具消息，与缓存标记的 copy-on-mark 同理（`llm/_cache_control.py`）。`agent.messages` 不变。
- **观测事件用文字版。** 附加发生在 `run_llm_call` 发出 `LLM_CALL_DELTA` / `LLM_CALL_IO` 之后、交给 `LLMClient` 之前。所以回放记录的是文字结果。`agentao.log` 本来就把内联图片概括成一行（§1.5）。
- **两层发送。** `_send` 层的一次发送里，`LLMClient` 内部可能有多次 HTTP 尝试，它们复用同一个请求，所以都**保留图片**：瞬时错误重试、参数修复（`repair_request`）、Chat Completions 的非流式回退、Gemini 的非流式绕行（`client.py:985-1040` 一带）。Q7 说的"首次发送"指 `_send` 层的那一次，包括它内部的这些尝试。
  - 只有在 `_send` 层收到失败之后，Q7 的规则才去掉图片：容量错误（上下文超限、请求过大）和拒图。
  - 内部尝试同样遵守下一条的错误输出规则：`_send` 给请求打一个"带工具图片"的标记，`LLMClient` 在这次请求的重试日志、回退日志和错误日志里只写状态码和异常类名。
- **错误文本不带图片数据。** 附图的请求失败时，端点可能在错误里回显请求内容，包括图片数据。今天 `LLM_CALL_COMPLETED.error_message` 直接取 `str(exc)[:500]`（`runtime/llm_call.py:264`），回放的密钥扫描也不去 base64。评审用回显图片的模拟端点证实了标记会进入事件和回放。回显的形状不止一种：OpenAI 形状的 `data:` URL；Anthropic 的 `source.data`（`llm/_anthropic_messages.py:240-245`），它只有 base64，没有前缀；还有任意长度的截断片段。按形状或按长度匹配都有漏网的片段：评审用一段 15 个字符、没有前缀的片段验证过。所以分两种情况：
  - **带工具图片的那次发送失败时，供应商的错误原文不出运行时。** 对外只给 HTTP 状态码和本地异常类名（例如 `400 BadRequestError`、`ResponsesStreamError`）。供应商的错误代码和类型也不输出：它们同样是供应商控制的字符串，评审用 OpenAI SDK 构造的 400 证实，PNG 开头的 16 个字符可以原样出现在 `error.code`，并通过标识符格式检查。落点：`LLM_CALL_COMPLETED.error_message`、`LLMClient` 对该请求的各次尝试的日志、runner 的日志行、本轮返回给宿主和用户的错误文本。原文（含 `code`、`type`）只在内存里交给 Q7 做分类，不写日志、事件、回放，也不返回。
    - 诊断损失很小：这次失败后几乎总会去图重发（Q7 第 1 条），本轮最终报告的是重发的错误，那次请求不带工具图片。
  - **不带工具图片的请求**（历史里有用户图片）：错误原文照常输出，先按值脱敏。请求里每张图片的 base64 都已知，错误文本中凡是长度不少于 16、且是某张已发送图片 base64 子串的连续 base64 串，都换成 `[inline image data omitted]`。用户图片的回显今天完全没有防护，这条规则是尽力而为，更短的片段可能留下。本设计的承诺只覆盖工具图片。
  - **兜底。** `agentao.log` 的 `_RedactingFormatter` 拿不到请求内容，只按模式兜底：`data:<mime>;base64,` 及其后的串，`"data": "<base64>"` 形状、值以图片魔数开头的字段，以及长度不少于 200、以图片魔数（PNG、JPEG、GIF、WebP）开头的连续 base64 串，因此长路径或长 token 不会被剪掉。
- **找不到落点就丢弃。** 某次压缩删掉了那条工具消息时，图片无处可附，直接丢弃。文字结果的说明行仍在。
- **释放时机。** 模型请求成功返回后释放。本轮提前结束时也释放（取消、错误、迭代上限、hook 停止）。

**子代理。** 子代理有自己的 runner，图片附在执行该工具的那个 runner 的下一次请求上。

### Q4. 限量：在 MCP 入口，解码前先检查

- **按服务器显式开启**（类似 `"skills": true`，只认 `True`）。未开启的服务器保持现状：`[image: <mime>, <size>]`。
- **先估算再解码。** 照 `render_blob` 的做法：`decoded_size(data) > MAX_IMAGE_BYTES` 时不解码，直接给说明；否则 `b64decode(validate=True)`，失败给说明。
- **按字节嗅探。** 用 `media_limits.sniff_image_mime`，不信服务器声明的类型。嗅探不出受支持格式的给说明。
- **每次模型请求最多附一张工具图片**（新常量 `MAX_TOOL_IMAGES_PER_REQUEST = 1`，放在 `media_limits.py`）。按请求限量，同批多个工具调用也受约束，单结果限量做不到这一点。同批有多张时，按**计划顺序**取第一张，不按完成顺序。其余的只留文字结果。
- 一个 MCP 结果里有多个 `image` 块时，只取第一张作为候选，其余只留说明行。

### Q5. 文字结果与说明行

文字结果仍由 `render_call_result` 生成。开启了该功能的服务器，每张图的说明行带上哈希：`[image: <mime>, <size>, sha256=<hash>]`，哈希按解码后的字节计算。超限、无效或格式不受支持的图片，说明行写明原因，不带哈希。

这一行是图片在历史、回放和 Hook 里的唯一痕迹。base64 不会到达任何消费方。

### Q6. 回放

- `TOOL_RESULT.content` 和 `content_hash` 都不变，仍按现有文字结果计算（`tool_result_formatter.py:320-326`）。**回放 schema 不变**（`SCHEMA_VERSION` 保持 `1.6`）。
- 说明行里有图片的 `sha256`，文字哈希因此间接覆盖了图片。**它标识的是工具返回了哪张图，不是哪张图发出了。** 同批里没被选中的候选图（Q4）、被锁存跳过的图、被降级去掉的图，留下的说明行和实际发出的图一样。所以回放只能据此知道工具返回了什么。
- 哪张图实际发出，首版不记录。以后需要时再加一个回放字段，那是一次 schema 变更。

### Q7. 与现有请求机制的三个接缝

1. **拒图降级。** 现有的拒图路径（`_runner.py:1557-1600`）要求 `_history_has_images()` 为真。附加的图片不在历史里，不改的话拒图会被当作普通错误，本轮失败。改为下面的规则。
   - **只有首次发送带图。** 工具图片只附在每次逻辑请求的首次发送上。首次发送失败时按下面的规则处理；无论走哪一条，之后的发送（纯文字重发、溢出梯级、请求过大恢复）都不带图。所以压缩之后的发送不需要拒图分支，`_runner.py:1605` 起和 `:1790` 的现有终止分支保持不变。
   - 规则写在 `_send` 内部，因为附加本来就在那里。**每次逻辑请求最多降级一次。**
   - **流内错误。** 有的拒绝不以 HTTP 错误返回，而是在 200 的流里报出：Responses 的 `response.failed` 和 `error` 事件变成 `ResponsesStreamError`（`llm/_openai_responses.py:719-728`），没有 `status_code`；Anthropic 的流内错误是 `APIStatusError(status_code=200)`。它们进不了下面按状态码判断的 400 / 422 分支。规则：
     - **先看输出门槛，对所有流内恢复分支统一适用。** 如果这次尝试已经向宿主发出了正文**或推理**，就不做任何图片相关的恢复：不拒图重发，不做容量去图重发，也不进溢出恢复。本轮按普通错误失败，错误输出照 Q3 只给状态和类名。这是已知限制。
       - 只看正文不够：`progress_made` 只在正文发出后置真，推理（`THINKING`）走的是 `reasoning_shown`（`llm/_stream_response.py:97-113`）。`LLMClient` 内部的重试遇到"已发推理"时会通知宿主重置（`on_retry`），`_send` 层的重发没有这个通知，宿主会看到两段推理接在一起。
       - 为此 `LLMClient` 在异常上标出两个状态：今天已有的 `streamed`（正文），加上新的推理标记。runner 两个都看。
     - 门槛通过后：
       - 上下文超限：`is_context_too_long_error` 本来就读文本，照常适用，先去图重发（容量规则）。
       - 请求体超限：`is_request_too_large_error` 要求真正的 HTTP 413，或带字节上限文案的 HTTP 400（`context_manager.py:3137`），流内错误永远是假。所以对带工具图片的流内错误，文案匹配字节上限（`decoded body exceeds … bytes`）时，按请求体超限做**去图重发这一步**。去图后仍然失败，按普通错误处理：现有的请求过大恢复不扩展到流内错误，这是 v1 的已知限制。
       - 拒图：错误文本能确认是图片的问题时（锁存条件 2 的类型文案，或条件 3 的图片属性文案），去图重发。锁存仍按三个条件判断。
   - **容量错误：先去掉工具图片。** 这类错误不算拒图，也不设锁存：
     - `is_context_too_long_error` 或 `is_request_too_large_error` 为真（上下文超限，413，或写明请求体字节上限的 400）：先去掉工具图片，以纯文字重发一次。工具图片可能正是超出的那部分，去掉它不改历史，比压缩便宜。
     - 上下文超限时，先照常调用 `observe_overflow_error`，记下端点报出的窗口。
     - 这次重发在压缩之前，不经过 pre-compact hook 和 `compaction_controller`。用户图片不动（§4 规则 4）。取消令牌在重发前照常检查。
     - 仍然失败时，交给现有的溢出梯级或请求过大恢复，这时请求已经不带图。这样梯级的每一级（包括最后一级，`_runner.py:1695` 起）都不会再因工具图片失败。代价：真正的原因在历史时，这张图也丢了；模型需要时可以再调用一次工具。
   - **其余 400 / 422 一律降级**：去掉图片，以纯文字重发一次。
     - 不要求 `_is_image_unsupported`：Gemini 兼容层的拒绝文案就匹配不上它（Q2）。
     - 不用 `_is_tool_schema_error` 排除：它只看独立的 `tool`、`function` 等词（`llm/_retry.py:315-317`），`image_url is not supported for the tool role` 这样的真拒图也会被它挡掉。
     - 这样不需要区分工具定义错误和工具结果内容错误。真正的工具定义错误在纯文字重发时会再报一次，代价是多一次请求，本轮照常因该错误失败。
     - 理由：去掉的只是请求副本里的图，历史不变。用户图片的路径会永久移除历史里的图，所以那里仍保留文案门槛。
   - 纯文字重发仍然失败时，按普通错误处理，报告重发的那个错误。
   - **锁存要同时满足三个条件**，否则只降级当前请求，下一张图照常附加：
     1. 去掉图片后的纯文字重发成功。
     2. **错误文本明确说这个位置不接受 `image_url` / `image` 这种部件类型**，例如 Gemini 兼容层的 `Invalid content part type: image_url`、`image_url is not supported for the tool role`、`Unexpected item type in content`。错误的参数路径（如 `messages[i].content[j]`）只用来确认出错的是附图的那个部件，**不能单独作为证据**：`Invalid image data` 这类错误也指向同一位置，但它说的是这一张图。
     3. 错误没有提到图片本身：格式（`webp`、`gif`、`png`、`jpeg`）、`alpha`、尺寸、像素、字节数、`too large`、`invalid image data`、无法解码。`This model does not support WebP images`、`images with alpha channel are not supported` 都是单张图片的限制，不锁存。
     - 不用 `_is_image_unsupported` 判断：它对上面两条属性错误都返回真，对 Gemini 的类型错误反而返回假。
     - 代价：认不出的端点级拒绝不会锁存，每张图都多一次失败请求。这比错误锁存（之后能发的图都不发了）好。
   - **锁存的作用域。** 锁存记在 `Agentao` 实例的内存里，键是 `(api_format, base_url, model)`，不写设置文件。它描述的是端点能力，不是对话，所以 `/clear`、`/new`、`/sessions resume` 不清除它（这些路径复用同一个 Agent，见 `cli/commands/reset.py`、`cli/commands/sessions.py:342`）。换模型或端点后键不同，自然恢复附加。
2. **token 锚点。** `record_api_usage` 按 `prefix = prompt_tokens - tail_tokens` 计算（`context_manager.py:494-509`）。附了工具图片的请求，"图片已发送"和"图片已计入 `prompt_tokens`"是两回事：支持的端点计入，静默丢图的端点不计入，而运行时分不清。扣掉本地估算的图片 token，在静默丢图时会让锚点偏低，推迟下一次压缩。所以：
   - **带工具图片的请求成功后，只记总用量，不设历史锚点**（置空，与现有 `prefix <= 0` 的处理相同）。下一次阈值检查回退到本地估算，只是慢一些。
   - 去图重发成功的请求不带图，照常设锚点。
   - 图片的 token 不再计入 `tail_tokens`。
3. **提示缓存。** 带图请求的下一次请求在那条工具消息处与上一次不同，缓存会从那里起重写一次。这是有意接受的代价，开启了提示缓存的宿主需要知道。

### Q8. 内部载体

P0（#696）让执行器把所有非 `str` 结果转成文本。`McpTool` 也是 `Tool`，所以图片需要一条执行器专用的路径：
- 一个私有类型（例如 `agentao/runtime/_tool_image.py::_ToolImage`），只装 Q4 检查过的一张图：MIME、解码后的字节、`sha256`。
- **`McpTool.execute()` 的公开行为不变，仍返回 `str`。** `McpTool` 是 `agentao.mcp` 的公开导出（`mcp/__init__.py:17`），`tests/test_mcp_tool.py:156` 断言它返回 `str`。直接调用者拿不到图片，也拿不到元组。
- **执行器专用的私有入口**，例如 `McpTool._execute_for_runtime(**kwargs)`，返回私有结果 `(text, Optional[_ToolImage])`。`execute()` 调用这个入口，只返回其中的文字。两条路径共用同一次 MCP 调用和同一个渲染函数（`render_call_result`），不会把工具调用两次。
- 执行器只在工具是 `McpTool`（按类型判断，不用 `hasattr`）且服务器开启了该功能时调用私有入口，其余照常调用 `execute()`。文字照常交给 Hook、formatter 和回放，图片放进 `ToolExecutionResult` 的一个私有字段，随本次调用结果交给 `_send`。
- 其余非 `str` 一律照 P0 转成文本并记警告。
- 只有仓库内的代码构造 `_ToolImage`。它不导出，`Tool` 的 `-> str` 注解不变。

## 4. 无论上面怎么定都必须成立的规则

1. 历史保持 OpenAI 形状的文字结果。任何适配器都不把线路形状写回历史，也不制造历史里没有的消息。
2. 图片字节只出现在实际发出的请求里。回放、Hook、事件、日志和会话文件拿到的都是 Q5 的说明行，错误文本也不例外（Q3）。
3. 发不出图片时（关闭开关、线路不支持、超限、拒图、找不到落点），文字结果仍然可用，本轮不因图片失败。端点静默丢弃时，文字结果和说明行仍在（Q2 的已知限制）。
4. 真正的上下文溢出不移除用户图片（现有规则，§1.5）。
5. MCP 技能内容保持原有规则（`mcp-skills.md`）。技能结果是文本，不在范围内。

## 5. 分期（每期一个 PR，都未获授权）

- **P0：修 D1。** 已由 #696 完成（`b9761ebc`）。
- **P1：探测。** 已完成（2026-12-08，结果见 Q2）。Anthropic Messages 通过；`openai-completions` 和 `openai-responses` 因端点而异，首版都开启。
- **P2：MCP 工具图片，按服务器显式开启。** 已完成。开启键是 `"images": true`；载体在 `agentao/_tool_image.py`。实测（2026-12-08）：在 Gemini 兼容层上，第一次发送被 400 拒绝，离开运行时的错误只有 `400 BadRequestError`，不带图片的重发成功，下一轮不再附图片（已锁存）。
  - **§6 第 1 条实测（2026-12-08）。** 走完整链路（开启的 `McpTool`、私有入口、`_send` 处附加、`LLMClient`、线路适配器），用 128×128 纯色 PNG，每个目标两种颜色：`anthropic-messages` `api.anthropic.com` `claude-sonnet-4-6`；DashScope `qwen3.8-max` 上的 `openai-completions` 和 `openai-responses`；`api.x.ai` `grok-4-fast-non-reasoning` 上的 `openai-completions` 和 `openai-responses`。每个目标两种颜色都答对（2/2），每轮只在工具调用之后的那次请求附了图片（每次发送的图片数 `[0, 1]`）。 内部载体和执行器专用的私有入口（Q8）、入口检查和限量（Q4）、带哈希的说明行（Q5）、`_send` 处的附加与释放（Q3）、带工具图片的发送失败时只输出结构化错误字段（Q3）、`_send` 内的容量和拒图降级与锁存、带图请求不设锚点（Q7）。三条线路都附加（Q2），包括 Responses 适配器对 tool 消息部件列表的翻译。
- **P3：宿主工具返回媒体。** 只在有需求时做，届时再决定 `_ToolImage` 是否公开。

## 6. 首版验收

1. **支持的端点能读图。** 三条线路各至少一个探测确认的端点，模型能基于工具返回的图片回答。
2. **不附加的情况。** 关闭开关或线路不支持时不附加，原工具调用 ID 对应的文字结果和说明行仍在。
3. **图片字节不外泄。** 用带可识别标记的图片字节测试：标记只出现在实际发给模型的请求里，Hook 载荷、事件、`agentao.log`、回放和会话文件中都没有。
4. 同批两个工具都返回图片时，只有计划顺序中的第一张被附加。附加只发生在紧接着的那次请求里，下一次请求不再带图。
5. **token 锚点。** 带工具图片的请求成功后，历史锚点为空，下一次阈值检查用本地估算。分别用支持读图的模拟端点和静默丢图的模拟端点各测一次。去图重发成功后，锚点照常设置。
6. **拒图分类**（模拟端点，每种一个用例）：
   - Gemini 兼容层的 `Invalid content part type: image_url`（400）：纯文字重发成功，设锁存。
   - `image_url is not supported for the tool role`（400）：纯文字重发成功，设锁存。`_is_tool_schema_error` 会命中这条文案，但不影响结果。
   - `This model does not support WebP images`、`images with alpha channel are not supported`（400）：纯文字重发成功，**不设锁存**，下一张 PNG 照常附加。
   - 参数路径指向附图位置的 `Invalid image data`（400）：纯文字重发成功，**不设锁存**。
   - 没有证据的 400（例如 `image too large`）：纯文字重发成功，不设锁存。
   - 类型错误，但纯文字重发也失败：不设锁存。
   - 真正的工具定义错误（400，指向 `tools[0].function.parameters`）：纯文字重发一次后仍失败，本轮报告该错误，不设锁存。
7. **容量错误先去图。**
   - 上下文超限的 400，且只因工具图片超限：去图重发成功，不压缩，不设锁存，端点报出的窗口照常记录。
   - 上下文超限，去图后仍超限：进入现有溢出梯级；最后一级不会因工具图片失败。用户图片不动；宿主对溢出压缩的取消语义不变。
   - 写明请求体字节上限的 400 和 413：先去图重发，不设锁存。仍然过大时走现有的请求过大恢复。
   - **压缩之后的所有发送都不带工具图片**（溢出梯级的每一级、请求过大恢复）。
   - 每次逻辑请求最多降级一次。
8. **错误回显。**
   - 带工具图片的发送失败，模拟端点在错误里回显图片，回显出现在三个位置：错误消息、`error.code`、`error.type`。形状覆盖：`data:` URL、Anthropic `source.data`（无前缀）、15 个字符的无前缀片段、PNG 开头的 16 个字符、1×1 PNG（base64 92 个字符）、普通大小的图。状态码覆盖 400、一个不触发重发的状态（例如 500）和流内错误。`LLM_CALL_COMPLETED.error_message`、回放、`agentao.log` 和返回给宿主的错误文本只含 HTTP 状态码和本地异常类名。
   - 同一请求在 `LLMClient` 内部的尝试（参数修复、非流式回退、瞬时错误重试）也带着回显失败时，它们的日志同样只含状态码和异常类名，并且这些尝试都带着图片。
   - **流内错误**（Responses 的 `response.failed`、Anthropic 的流内错误）：
     - 文案为类型拒绝，尚未向宿主发出正文或推理：去图重发成功。
     - **只发出了推理**（`THINKING`）就遇到拒图：不重发，本轮失败，错误只含状态和类名。
     - **发出正文后遇到上下文超限**：不去图重发，也不进溢出恢复，本轮失败，错误只含状态和类名。
     - 尚未发出任何内容时遇到 `decoded body exceeds … bytes`：去图重发成功。去图后仍然失败：按普通错误处理，不进请求过大恢复。
   - 不带工具图片、历史里有用户图片的请求：完整的 `data:` URL 和 `source.data` 回显被按值脱敏。不对更短的片段作承诺。
9. **私有入口。** 直接调用 `McpTool.execute()` 返回 `str`，不含图片字节，开启了该功能的服务器也一样。执行器经私有入口拿到同一次调用的文字和图片，工具只被调用一次。
10. **锁存作用域。** 锁存之后，`/new` 和 `/sessions resume` 之后的请求仍不附加。换模型或端点后恢复附加。
11. **静默丢弃。** 模拟端点返回成功但忽略图片时，历史里原工具调用 ID 的文字结果和说明行仍在。只验证这一点，不验证模型怎样回答。

## 7. 撰写本文时发现的缺陷

- **D1。** 非 `str` 的工具结果跳过落盘、硬上限和 Unicode tag 清洗，原样进入历史，并以 repr 的形式到达 hook 上下文追加、`PostToolUse` hook 和回放。任何无视 `-> str` 注解的宿主工具都能触发。已提为 #695，由 #696（`ToolExecutor._as_text`）修复，同时覆盖 `complete_task` 收到非字符串答案的情况。
