# 工具结果中的媒体内容

**状态：** 草案。未批准，尚未实施任何内容。首稿证据引用自 `main` @ `01adb6b1`，第二轮修订的证据引用自 `main` @ `43e993d0`。

**2026-12-06 按评审修订。** 评审找到初稿漏掉的五个接缝（§1.6）和四处可以砍简的地方。评审提出的路线里 P0 与 P2 冲突，用一个内部载体（Q8）解决。

**按第二轮评审修订。** P2 收窄为：**MCP 工具返回一张图片，模型在下一次请求中读取。** 主要改动：
- **图片不进历史。** 历史只保留文字结果，图片只附在实际发出的请求副本上（Q3）。首稿的内联保存、微压缩改动、摘要器改动和混合字节哈希都删掉了。
- **限量放在 MCP 入口，解码前先检查**；每次模型请求最多附一张工具图片（Q4）。
- **内部只传文字结果加一个可选图片**（Q8）。执行器、Hook、formatter 和回放看到的仍是现有文字结果。
- **首轮只探测 Anthropic Messages 一个端点**（Q2）。其他线路首版发送文字说明。
- 评审漏掉的三个接缝也写进了设计：附加的唯一落点、拒图时的重发、token 锚点（Q3、Q7）。
- 首稿用「回放和会话文件会落下图片」作为不进历史的理由。这条理由不成立：用户图片（`chat(images=)`）今天就在历史、会话文件和 `LLM_CALL_DELTA` 里，这样恢复会话才能重发。工具图片不进历史的理由是来源不同，见 Q3。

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
| `openai-responses` | `function_call_output.output = _text_of(content)`（`llm/_openai_responses.py:205-230, 328-333`） | 压平成文本。非文本部件变成一行说明（#615）。 |
| `openai-completions` | 原样透传（`llm/_openai_completions.py:239-276`，只改写 id 和 `image_url` 的形状） | 原样发送。某个端点是否接受 `role: "tool"` 消息里的图片部件，尚未探测。 |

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
- 开启了该功能的 MCP 服务器返回一张图片后，模型在紧接着的那次请求里能看到这张图（首版只在探测通过的线路上）。
- 关闭开关、线路不支持或端点拒图时，同一个工具调用 ID 对应的文字结果仍然可用。绝不抛错，也绝不静默丢弃。
- 图片字节只出现在实际发给模型的请求里。Hook、日志、回放和会话文件都不出现。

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

| 线路 | 首版 | 条件 |
|---|---|---|
| `anthropic-messages` | 附加图片 | **先对一个目标端点做真实探测**：模型能基于工具结果里的图片回答。探测结果连同日期和端点记进本节。 |
| `openai-responses` | 不附加，发文字结果 | 以后另做探测 |
| `openai-completions` | 不附加，发文字结果 | 以后另做探测 |

不附加的线路不需要任何改动：历史本来就是文字结果，文字结果里已有图片说明行（Q5）。**任何适配器都不把图片挪进合成的 `user` 消息。** 模型会把用户没写过的文字当成用户的一轮，`CLAUDE.md` 里 "kept request" 的规则防的正是这种风险。

### Q3. 图片的生命周期：只活到下一次模型请求

**不进历史。** 用户图片存进历史，是因为它是用户自己的附件，恢复会话时要重发。工具图片来自第三方 MCP 服务器，每次调用都可能返回，模型通常只需看一次。所以历史、会话文件和回放只保留文字结果，图片只附在请求副本上。这样首稿 §1.6 的微压缩和摘要器接缝不再需要改动。

**唯一落点。** 附加由 `_send`（`_runner.py:1535`）决定，它也是追加 volatile tail 的唯一位置。规则：
- **写时复制。** 只改请求副本里那条工具消息，与缓存标记的 copy-on-mark 同理（`llm/_cache_control.py`）。`agent.messages` 不变。
- **观测事件用文字版。** 附加发生在 `run_llm_call` 发出 `LLM_CALL_DELTA` / `LLM_CALL_IO` 之后、交给 `LLMClient` 之前。所以回放记录的是文字结果。`agentao.log` 本来就把内联图片概括成一行（§1.5）。
- **同一次逻辑请求的重试都保留图片**：LLM 重试、溢出梯级、413 重试。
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
- 说明行里有图片的 `sha256`，文字哈希因此间接覆盖了图片。回放仍能分辨发出的是哪张图，不需要混合字节哈希。

### Q7. 与现有请求机制的三个接缝

1. **拒图重发。** 现有的拒图路径（`_runner.py:1557-1600`）要求 `_history_has_images()` 为真。附加的图片不在历史里，不改的话拒图会被当作普通错误，本轮失败。改为：附有工具图片时如果端点拒图，丢弃这张图，用同一个 `_send` 以纯文字重发一次。判断仍沿用 `_is_image_unsupported` 和 `_is_input_rejection_status` 的现有门槛。
2. **token 锚点。** `record_api_usage` 按 `prefix = prompt_tokens - tail_tokens` 计算（`context_manager.py:503`）。附加图片的 token 要计入 `tail_tokens`（即 `_sent_tail_tokens`），否则会被算进历史，下一次请求前的阈值检查会高估。
3. **提示缓存。** 带图请求的下一次请求在那条工具消息处与上一次不同，缓存会从那里起重写一次。这是有意接受的代价，开启了提示缓存的宿主需要知道。

### Q8. 内部载体

P0（#696）让执行器把所有非 `str` 结果转成文本。`McpTool` 也是 `Tool`，所以图片需要一个例外：
- 一个私有类型（例如 `agentao/runtime/_tool_image.py::_ToolImage`），只装 Q4 检查过的一张图：MIME、解码后的字节、`sha256`。
- `McpTool` 返回私有结果 `(text, Optional[_ToolImage])`。执行器的 `_as_text` 只认这一个类型：文字照常交给 Hook、formatter 和回放，图片放进 `ToolExecutionResult` 的一个私有字段，随本次调用结果交给 `_send`。
- 其余非 `str` 一律照 P0 转成文本并记警告。
- 只有仓库内的代码构造它。它不导出，`Tool` 的 `-> str` 注解不变。

## 4. 无论上面怎么定都必须成立的规则

1. 历史保持 OpenAI 形状的文字结果。任何适配器都不把线路形状写回历史，也不制造历史里没有的消息。
2. 图片字节只出现在实际发出的请求里。回放、Hook、事件、日志和会话文件拿到的都是 Q5 的说明行。
3. 发不出图片时（关闭开关、线路不支持、超限、拒图、找不到落点），文字结果仍然可用。绝不抛错，绝不静默丢弃。
4. 真正的上下文溢出不移除用户图片（现有规则，§1.5）。
5. MCP 技能内容保持原有规则（`mcp-skills.md`）。技能结果是文本，不在范围内。

## 5. 分期（每期一个 PR，都未获授权）

- **P0：修 D1。** 已由 #696 完成（`b9761ebc`）。
- **P1：探测一个 Anthropic Messages 端点**，确认模型能基于 `tool_result` 里的图片回答。结果连同日期和端点记进 Q2。
- **P2：MCP 工具图片，按服务器显式开启。** 内部载体（Q8）、入口检查和限量（Q4）、带哈希的说明行（Q5）、`_send` 处的附加与释放（Q3）、拒图重发和 token 锚点（Q7）。只在 P1 确认的线路上附加。
- **P3：宿主工具返回媒体。** 只在有需求时做，届时再决定 `_ToolImage` 是否公开。

## 6. 首版验收

1. 已验证的端点能基于工具返回的图片回答。
2. 关闭开关、线路不支持或端点拒图时，原工具调用 ID 对应的文字结果仍然可用。拒图时本轮以纯文字重发，不失败。
3. 用带可识别标记的图片字节测试：标记只出现在实际发给模型的请求里，Hook 载荷、`agentao.log`、回放和会话文件中都没有。
4. 同批两个工具都返回图片时，只有计划顺序中的第一张被附加。附加只发生在紧接着的那次请求里，下一次请求不再带图。
5. 带图请求之后，`record_api_usage` 记录的历史前缀不包含图片的 token。

## 7. 撰写本文时发现的缺陷

- **D1。** 非 `str` 的工具结果跳过落盘、硬上限和 Unicode tag 清洗，原样进入历史，并以 repr 的形式到达 hook 上下文追加、`PostToolUse` hook 和回放。任何无视 `-> str` 注解的宿主工具都能触发。已提为 #695，由 #696（`ToolExecutor._as_text`）修复，同时覆盖 `complete_task` 收到非字符串答案的情况。
