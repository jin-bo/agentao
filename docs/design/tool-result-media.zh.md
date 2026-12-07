# 工具结果中的媒体内容

**状态：** 草案，2026-12-06。未批准，尚未实施任何内容。证据引用自 `main` @ `01adb6b1`。

**2026-12-06 按评审修订。** 评审找到初稿漏掉的五个接缝（§1.6）和四处可以砍简的地方（§2 非目标、Q2、Q4、Q6）。评审提出的路线里 P0 与 P2 冲突，§5 用一个内部载体（Q8）解决。

**来由。** 一份建议把两件事放在一起提：一个把普通函数变成工具的适配器，以及能携带 Image / Audio / Video / Document 部件的工具结果。评审（2026-12-06）把它们拆开：
- 适配器就是 [host-api-ergonomics-review.zh.md](host-api-ergonomics-review.zh.md) 里的 F9，仍然按需做（方案 A）。实现要点记在那份评审的 F9 一节。
- 工具结果携带媒体是另一项契约改动，本文是它的设计。先定内部表示，再定每条线路能保留什么。历史、回放、清洗、大小上限和压缩的规则都由这两个答案推出。

英文版：[tool-result-media.md](tool-result-media.md)。

## 1. 现状

### 1.1 公开契约是 `str`

`Tool.execute()` 和 `AsyncToolBase.async_execute()` 都声明 `-> str`（`agentao/tools/base.py:195-245`）。开发者指南也这样教（`developer-guide/{en,zh}/part-5/1-custom-tools.md`）。`McpTool`（`agentao/mcp/tool.py:88`）是 `Tool` 的子类，和宿主工具走同一个执行器和格式化器。

### 1.2 运行时还有一条非 `str` 路径，而且没有防护

执行器直接接收 `tool.execute()` 或 `async_outcome.result_text` 的返回值（`runtime/tool_executor.py:540-545`），不检查类型。随后 `ToolResultFormatter._format_one`（`runtime/tool_result_formatter.py:311-401`）这样处理非 `str` 结果：

| 步骤 | `str` 结果 | 非 `str` 结果 |
|---|---|---|
| 回放 `TOOL_RESULT.content`（`:324`） | 原文 | `str(result)`。部件列表得到的是 Python repr，含 base64。 |
| `content_hash`、`original_chars` | 按文本计算 | 按 repr 计算 |
| 落盘到 `.agentao/tool-outputs/`（`:334`） | 超过 `TOOL_OUTPUT_SAVE_THRESHOLD` 时落盘 | **跳过** |
| 硬上限 `MAX_TOOL_RESULT_CHARS`（`:350`） | 生效 | **跳过** |
| Unicode tag 清洗（`:385`） | 生效 | **跳过** |
| 历史中的 `content`（`:396-401`） | 清洗后的文本 | **原始对象** |

所以今天宿主工具只要返回一个列表，这个列表就会原样进入历史，没有大小上限，也不做 tag 清洗。格式化器的注释把这里称为"唯一要守住的边界"。同一个对象还会流到的其他地方见 §1.6。它们合起来就是缺陷 D1（§6）。

### 1.3 三条线路对工具结果里的列表处理各不相同

| 线路 | 工具结果的翻译 | 对含图片部件的列表的效果 |
|---|---|---|
| `anthropic-messages` | `_tool_result_block` → `_content_blocks`（`llm/_anthropic_messages.py:203-250, 345-366`） | 文本和图片变成 `tool_result` 的内容块。发不出去的图片变成文字说明（#485、#615）。 |
| `openai-responses` | `function_call_output.output = _text_of(content)`（`llm/_openai_responses.py:205-230, 328-333`） | 压平成文本。非文本部件变成一行说明（#615）。 |
| `openai-completions` | 原样透传（`llm/_openai_completions.py:239-276`，只改写 id 和 `image_url` 的形状） | 原样发送。**某个端点是否接受 `role: "tool"` 消息里的图片部件，尚未探测。** |

`llm/_image_parts.py` 的说明机制是要遵循的模型：部件已经在历史里，线路表达不了时，在发出的副本里换成说明。历史保留原部件，之后切回有能力的线路时会重新发送。

### 1.4 已经在丢媒体的现有来源：MCP

`render_call_result`（`agentao/mcp/resources.py:359-400`）把 MCP 的 `image` 块渲染成文本 `[image: <mime>, <size>]`，模型看不到图像本身。本设计首先服务的来源是 MCP。

### 1.5 用户消息里的图片已有规则

`chat(images=...)` 在 **user** 消息里构造带 `data:` URL 的 `image_url` 部件（`runtime/chat_loop/_runner.py:402-430`）。这些规则已经生效：
- 供应商拒图时，从历史中移除所有图片并结束本轮（#480，由 #483 修复，`bca5b2fe`）。`_remove_history_images`（`_runner.py:1858-1890`）不分角色遍历每条消息，所以工具消息已经覆盖在内。
- 真正的上下文溢出从不移除图片（`_runner.py:1806-1830`）。
- `image_token_estimator` 需要显式开启，默认每张图记 0 个 token（`context_manager.py:374-380, 623-632`）。
- `media_limits.py` 集中定义图片上限（`MAX_IMAGE_BYTES` = 20 MiB、`MAX_IMAGES_PER_TURN` = 16、`SUPPORTED_IMAGE_FORMATS`）和 `sniff_image_mime`。`/image`（#478）和 ACP（#481）都在用。

工具结果里的图片必须套用这些规则，不能另起一套。

### 1.6 假定结果是 `str` 的接缝

允许返回列表之前，这些地方都要能处理列表。第 1、4 项今天就能通过 D1 触发。

| # | 接缝 | 今天遇到列表时的行为 |
|---|---|---|
| 1 | `format_batch` 追加 hook 上下文（`tool_result_formatter.py:292-303`） | `f"{message.get('content', '')}\n\n{extra}"` 把列表变成含 base64 的 repr，写进历史。 |
| 2 | 微压缩（`context_manager.py:823-868, 940-952`） | `_microcompactable_indices` 只收 `str` 内容，`_head_tail_clip` 也只接受 `str`。媒体结果永远不会被裁剪，连 `api_overflow`（入口 6）也不会。全量压缩仍会把它随旧的一半总结掉。 |
| 3 | 摘要器输入（`_format_for_summary`，`context_manager.py:2516-2521`） | 只保留 `text` 部件。纯图片的工具结果渲染成空的 `[Tool Result - <name>]: `，属于静默丢弃。用户消息里的图片今天也是这样。 |
| 4 | `PostToolUse` hook（`tool_executor.py:664-668` → `_dispatch_post_tool_hook`，`:895`） | 在格式化器之前执行，传的是 `str(result)`，hook 进程的 stdin 会收到含整段 base64 的 repr。 |
| 5 | 回放清洗（`replay/sanitize.py:131-146`） | `ScanTruncate` 对含 base64 的 repr 跑密钥扫描。开了 `capture_tool_result_full` 时，整段 base64 会写进回放文件。 |

## 2. 目标与非目标

**目标**
- MCP 服务器可以返回一张图片，有能力的线路把它作为图片交给模型。
- 无法承载的线路一律得到说明，绝不抛错，也绝不静默丢弃。
- 今天对文本结果成立的每条边界，对媒体结果同样成立：大小上限、文本部件的 tag 清洗、回放记录、压缩、hook 负载。

**非目标**
- 宿主工具返回媒体。和 F9 一样按需再做。公开的 `-> str` 契约不变（Q8）。
- 音频、视频和一般文档。表示形式给它们留出空间。
- ACP 转发工具结果图片。ACP 继续发送文本加图片说明。`acp/_tool_call_content.py` 按字符数缓冲和省略，在那里加图片块需要单独设计。
- 以媒体作为*参数*的工具。
- 改变 `chat()` / `arun()` / `astream()` 的返回类型。

## 3. 设计问题，按决策顺序

后面的问题依赖前面的答案。

### Q1. 内部表示（推荐：OpenAI 部件）

在每条线路上，历史都是 OpenAI 形状的字典（根 `CLAUDE.md` 的 *LLM wire protocols*）。媒体工具消息的 `content` 是 OpenAI 内容部件的列表：`[{"type": "text", ...}, {"type": "image_url", "image_url": {"url": "data:<mime>;base64,..."}}]`。用户消息图片已经用这种形状。Messages 适配器已经会翻译它，Responses 适配器已经会把它变成说明。

- 只允许 `text`，以及使用 `data:` URL 的 `image_url`。`http(s)` URL 会让供应商去抓取由工具选定的地址，这正是 `url_policy.py` 要防的 SSRF 类问题。
- 否决：在历史里引入 agentao 专有的部件类型。那样每条线路、每个会话文件和每个回放读取方都得学会它。
- 延后：面向宿主的 `ToolResult` 类型对象。它属于宿主媒体支持（Q8），不在本设计范围内。

### Q2. 各线路的支持范围与降级

这一节用探测结果填写，不照抄厂商文档（`review-method-rules.zh.md` 第 7 条：跑代码）。

| 线路 | 工具结果中的图片 | 否则 |
|---|---|---|
| `anthropic-messages` | 预计可行，因为内容块已经在构造。**需要探测。** | 现有说明 |
| `openai-responses` | 目前被压平。`function_call_output` 是否接受图片输入，**需要探测**。 | 现有说明行 |
| `openai-completions` | 因端点而异，未知。**需要探测**：OpenAI，加至少一个兼容端点（DeepSeek、DashScope）。 | 说明 |

探测没有确认的线路一律用 `_image_parts.py` 的说明。**任何适配器都不把图片挪进合成的 `user` 消息。** 模型会把用户没写过的文字当成用户的一轮。`CLAUDE.md` 里 "kept request" 的规则防的正是这种风险。

### Q3. 历史在哪里保存字节

像用户图片一样内联保存。模型读过结果之后，由微压缩把图片部件换成说明（Q7）。这样不用第二套机制，也能得到"读后清除"的效果。

### Q4. 大小上限

上限由格式化器执行，不由各个工具执行：
- 每张图解码后的大小有上限。超限的图片换成 `[image omitted: <mime>, <size> exceeds <limit>]`。**不落盘**：`read_file` 返回不了图片，存下来模型也用不上。
- 单个工具结果里的图片数量有上限。
- 两个常量都放在 `media_limits.py`，与 `MAX_IMAGE_BYTES` 并列。单结果数量上限是新常量。`MAX_IMAGES_PER_TURN` 计的是用户轮次的附件，不是同一个量。
- 媒体结果的文本部件拼接后，走现有的文本上限。

### Q5. 清洗与文本投影

- 文本部件：`strip_unicode_tags`，在回放事件之后执行，与现在一样。
- 图片部件：对解码后的字节用 `media_limits.sniff_image_mime`，不信声明的类型。字节嗅探不出受支持图片格式的部件，换成说明。
- **由一个纯函数生成媒体结果的文本投影：** 文本部件，加上每张图一行 `[image: <mime>, <size>, sha256=<hash>]`。凡是需要文本的消费方都用它：回放、`PostToolUse` 负载（接缝 4）、摘要器（接缝 3）、`ToolLifecycleEvent` 摘要。base64 一律不会到达这些地方。

### Q6. 回放

- `TOOL_RESULT.content` 仍然是 `str`，即 Q5 的投影。**回放 schema 不变**（`SCHEMA_VERSION` 保持 `1.6`）。密钥扫描和 `ScanTruncate`（接缝 5）只看到文本。
- `content_hash` 按**原始**内容计算（文本部件和解码后的图片字节，按顺序），不按投影计算。按投影计算的哈希无法校验模型实际看到的字节。

### Q7. 压缩与 hook 上下文

- **hook 上下文（接缝 1）。** `content` 是列表时，`format_batch` 追加 `{"type": "text", "text": extra}`，绝不把列表拼成字符串。
- **微压缩（接缝 2）。** `_microcompactable_indices` 也接收含图片部件的工具结果，遵守同样的已读和保留规则（`_unread_tool_results`、`MICROCOMPACT_PRESERVE_RECENT`、指针目标）。裁剪时把整个 `content` 换成 Q5 投影加 `[image omitted by microcompact]`。判定和变换仍然共用同一个下标集合。
- **摘要器（接缝 3）。** `_format_for_summary` 把非文本部件渲染成它的投影行。用户消息图片也因此修好。
- `image_token_estimator` 对待工具结果图片与用户图片完全一样。
- 加一个测试，把 `_remove_history_images` 对 `role: "tool"` 消息的行为钉住。

### Q8. MCP 怎样在不改公开契约的前提下返回媒体

P0（§5）让执行器把所有非 `str` 结果转成文本。`McpTool` 也是 `Tool`，如果没有例外，它的图片列表也会被转成文本。这个例外就是一个**内部载体**：
- 一个私有结果类型（例如 `agentao/runtime/_media_result.py::_MediaResult`），装着 Q1 的部件。
- 执行器只放行这一个类型，其余非 `str` 一律转成文本并记一条警告。
- 只有仓库内的代码构造它（`McpTool`，且其服务器已开启）。它不导出，`Tool` 的 `-> str` 注解不变。

等有宿主提出需要时，宿主媒体支持再决定是公开这个类型，还是包一层。那是以后的决定。

## 4. 无论上面怎么定都必须成立的规则

1. 部件已经在历史里，而线路表达不了它时，在发出的副本里换成说明。绝不抛错，绝不静默丢弃（#485、#615）。
2. 历史保持 OpenAI 形状。任何适配器都不把线路形状写回历史，也不制造历史里没有的消息。
3. 真正的上下文溢出从不移除图片。供应商拒图时移除全部图片，用户消息和工具消息一样（现在已经如此，§1.5）。
4. 历史以外的每个消费方（回放、hook、事件、摘要器）拿到的都是 Q5 的文本投影，绝不是 base64。
5. MCP 技能内容保持原有规则（`mcp-skills.md`）。技能结果是文本，不在范围内。

## 5. 分期（每期一个 PR，都未获授权）

- **P0，与本设计无关：修 D1。** 在 `tool.execute()` / `async_outcome.result_text` 之后（`tool_executor.py:540-545`），把非 `str` 结果转成 `str` 并记一条警告。这一处同时护住 `PostToolUse`、`hook_contexts`、回放和历史，放在格式化器里做不到这一点。这与声明的契约一致，是修复，不是新功能。
- **P1：** 对三条线路做 Q2 的探测，连同日期和端点记进本文。
- **P2：MCP `image` 块，按 MCP 服务器显式开启**（类似 `"skills": true`）：
  - 内部载体（Q8）及执行器里对它的放行。
  - 历史存 Q1 部件，Q4 上限放在 `media_limits.py`，Q5 的嗅探和投影。
  - 各接缝：hook 上下文追加、微压缩、摘要器、`PostToolUse` 投影（Q5、Q7）。
  - 回放存 `str` 投影，哈希按原始内容计算（Q6）。
- **P3：宿主工具返回媒体。** 只在有需求时做，届时再决定 `_MediaResult` 是否公开。

## 6. 撰写本文时发现的缺陷

- **D1。** 非 `str` 的工具结果跳过落盘、硬上限和 Unicode tag 清洗，原样进入历史（§1.2）。同一个对象以 repr 的形式到达 hook 上下文追加（§1.6 接缝 1）、`PostToolUse` hook（接缝 4）和回放（接缝 5）。任何无视 `-> str` 注解的宿主工具都能触发。已提为 #695，由 P0（`ToolExecutor._as_text`）修复，同时覆盖 `complete_task` 收到非字符串答案的情况。
