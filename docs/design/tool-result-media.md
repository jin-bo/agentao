# Media in tool results

**Status:** Draft. Not approved. Nothing here is implemented. First-draft evidence is cited at `main` @ `01adb6b1`, second-revision evidence at `main` @ `43e993d0`.

**Revised 2026-12-06 after review.** The review found five seams the first draft missed (§1.6 of that draft) and four places to cut. It also proposed a route whose P0 conflicted with its P2, resolved with an internal carrier (Q8).

**Revised after a second review.** P2 is narrowed to: **an MCP tool returns one image, which the model reads in the next request.** Main changes:
- **The image does not enter history.** History keeps only the text result. The image is attached only to the request copy actually sent (Q3). The first draft's inline storage, microcompaction change, summarizer change and mixed-bytes hash are removed.
- **Limits apply at the MCP entry, checked before decoding**; at most one tool image per model request (Q4).
- **Internally, only the text result plus one optional image travel** (Q8). The executor, hooks, formatter and replay still see the existing text result.
- **The first probe covers one Anthropic Messages endpoint only** (Q2). Other wires send a text note in v1.
- Three seams the review did not specify are now in the design: the single attach point, the resend on image rejection, and the token anchor (Q3, Q7).
- The first draft gave "replay and session files would keep the image" as the reason to keep images out of history. That reason does not hold: user images (`chat(images=)`) are in history, session files and `LLM_CALL_DELTA` today, so a resumed session can send them again. The reason tool images stay out is their source; see Q3.

**Origin.** A proposal asked for two things together: a function-to-tool adapter, and tool results that can carry Image / Audio / Video / Document parts. The review (2026-12-06) split them:
- The adapter is F9 in [host-api-ergonomics-review.md](host-api-ergonomics-review.md). It stays on demand (option A). Its draft is [host-dx-primitives.md](host-dx-primitives.md).
- Media in tool results is a separate contract change. This document is its design.

Chinese twin: [tool-result-media.zh.md](tool-result-media.zh.md).

## 1. What is true today

### 1.1 The public contract is `str`

`Tool.execute()` and `AsyncToolBase.async_execute()` both declare `-> str` (`agentao/tools/base.py:195-245`). The developer guide teaches the same (`developer-guide/{en,zh}/part-5/1-custom-tools.md`). `McpTool` (`agentao/mcp/tool.py:88`) is a `Tool` subclass. It runs through the same executor and formatter as a host tool.

### 1.2 The executor converts non-`str` results to text (D1, fixed)

When the first draft was written, the executor did not check the type `tool.execute()` returned. A non-`str` result skipped the spill, the hard cap and the Unicode-tag strip, entered history raw, and reached hooks and replay as a repr (§7 D1). #696 (`b9761ebc`) added `ToolExecutor._as_text` (`runtime/tool_executor.py:548, 554, 816`), which converts every non-`str` result to text. So every consumer after the executor sees only `str` today.

### 1.3 The three wires treat list content in a tool result differently

| Wire | Tool-result translation | Effect on a list with an image part |
|---|---|---|
| `anthropic-messages` | `_tool_result_block` → `_content_blocks` (`llm/_anthropic_messages.py:203-250, 345-366`) | Text and image become `tool_result` content blocks. An image it cannot send becomes a text note (#485, #615). |
| `openai-responses` | `function_call_output.output = _text_of(content)` (`llm/_openai_responses.py:205-230, 328-333`) | Flattened to text. A non-text part becomes a note line (#615). |
| `openai-completions` | passed through (`llm/_openai_completions.py:239-276`, only id and `image_url` shape rewrites) | Sent as is. Whether a given endpoint accepts image parts in a `role: "tool"` message has not been probed. |

### 1.4 The existing producer that loses media: MCP

`render_call_result` (`agentao/mcp/resources.py:359-400`) turns an MCP `image` block into the text `[image: <mime>, <size>]`. The model never sees the pixels. This design serves only this producer.

`render_blob` in the same file (`resources.py:288-315`) already checks the size before decoding: it compares `decoded_size` with the limit first, then calls `base64.b64decode(..., validate=True)`. Tool images follow the same pattern.

### 1.5 User-message images already have rules

`chat(images=...)` builds `image_url` parts with a `data:` URL in a **user** message (`runtime/chat_loop/_runner.py:402-430`) and keeps them in history. These rules already apply:
- On a provider image rejection, the images are removed and the request is sent again once through the same `_send` (`_runner.py:1557-1600`, #480, fixed by #483). One condition of this path is `_history_has_images()` (`_runner.py:1857`).
- A genuine context overflow never removes images (`_runner.py:1806-1830`).
- `media_limits.py` holds the shared image bounds (`MAX_IMAGE_BYTES` = 20 MiB, `MAX_IMAGES_PER_TURN` = 16, `SUPPORTED_IMAGE_FORMATS`) and `sniff_image_mime`. `/image` (#478) and ACP (#481) both use it.
- When `agentao.log` records a request, it summarizes an inline image as `image_url (<n> chars, inline base64)` and writes no base64 (`llm/_logging.py:261-280`).
- Replay's `LLM_CALL_DELTA` (on by default) and `LLM_CALL_IO` (opt-in) carry the message list as is (`runtime/llm_call.py:100-132`), and a session save serializes `agent.messages` (`embedding/sessions.py:296-316`). So user images reach replay and session files. That is the existing design: a resumed session must send them again.

## 2. Goals and non-goals

**Goals**
- When an opted-in MCP server returns an image, the model sees it in the request that comes right after (in v1, only on wires a probe confirmed).
- When the switch is off, the wire cannot carry it, or the endpoint rejects it, the text result for the same tool call ID is still there. It never raises and never drops anything silently.
- The image bytes appear only in the request actually sent to the model. Hooks, logs, replay and session files never hold them.

**Non-goals**
- Host tools returning media. It is gated on demand, like F9. The public `-> str` contract does not change (Q8).
- Keeping an image across requests. If the model needs it again, it calls the tool again.
- Audio, video and generic documents.
- ACP forwarding tool-result images. ACP keeps sending the text result.
- Tools that *receive* media as arguments.
- Changing `chat()` / `arun()` / `astream()` return types.

## 3. Design questions, in decision order

### Q1. The representation in the request copy (OpenAI parts)

History is OpenAI-shaped dicts on every wire (root `CLAUDE.md`, *LLM wire protocols*). To attach an image, the tool message's `content` in the request copy changes from a string to `[{"type": "text", "text": <the text result>}, {"type": "image_url", "image_url": {"url": "data:<mime>;base64,..."}}]`. User images already use this shape, and the Messages adapter already turns it into `tool_result` content blocks.

- Only `image_url` with a `data:` URL is allowed. An `http(s)` URL would make the provider fetch an address the tool chose. That is the SSRF class of problem `url_policy.py` exists for.
- Rejected: an agentao-specific part type in history.

### Q2. Per-wire support and fallback

Fill this in from probes, not from vendor docs (`review-method-rules.md` rule 7: run the code).

| Wire | v1 | Condition |
|---|---|---|
| `anthropic-messages` | attach the image | **First probe one target endpoint for real**: the model answers from the image in the tool result. Record the result here with its date and endpoint. |
| `openai-responses` | no attach; send the text result | a later probe |
| `openai-completions` | no attach; send the text result | a later probe |

A wire that does not attach needs no change: history is the text result already, and the text result already holds the image's note line (Q5). **No adapter puts the image into a synthetic `user` message.** The model would read text the user never wrote as a user turn. That is the risk the "kept request" rule in `CLAUDE.md` guards against.

### Q3. The image's lifetime: the next model request only

**Not in history.** User images are kept in history because they are the user's own attachments and a resumed session must send them again. A tool image comes from a third-party MCP server, can come back on every call, and the model usually needs to see it only once. So history, session files and replay keep only the text result, and the image is attached only to the request copy. The microcompaction and summarizer seams of the first draft then need no change.

**One attach point.** `_send` (`_runner.py:1535`) decides the attachment. It is also the only place that appends the volatile tail. Rules:
- **Copy-on-write.** Only the tool message in the request copy changes, as with copy-on-mark cache markers (`llm/_cache_control.py`). `agent.messages` does not change.
- **Observability events use the text version.** The attachment happens after `run_llm_call` emits `LLM_CALL_DELTA` / `LLM_CALL_IO` and before `LLMClient` gets the request. So replay records the text result. `agentao.log` already summarizes inline images in one line (§1.5).
- **Every retry of the same logical request keeps the image**: an LLM retry, an overflow rung, a 413 retry.
- **No target, no image.** When a compaction has removed that tool message, the image has nowhere to go and is dropped. The note line in the text result stays.
- **Release.** The image is released after the model request returns successfully. It is also released when the turn ends early (cancel, error, iteration cap, hook stop).

**Sub-agents.** A sub-agent has its own runner. The image is attached to the next request of the runner that executed the tool.

### Q4. Limits: at the MCP entry, checked before decoding

- **Opt-in per server** (like `"skills": true`; only `True` counts). A server that has not opted in keeps today's `[image: <mime>, <size>]`.
- **Estimate, then decode.** As `render_blob` does: when `decoded_size(data) > MAX_IMAGE_BYTES`, do not decode; give a note. Else `b64decode(validate=True)`; a failure gives a note.
- **Sniff the bytes.** Use `media_limits.sniff_image_mime`. The server's declared type is not trusted. Bytes that do not sniff as a supported format give a note.
- **At most one tool image per model request** (new constant `MAX_TOOL_IMAGES_PER_REQUEST = 1` in `media_limits.py`). A per-request limit also covers several tool calls in one batch, which a per-result limit cannot. When a batch has several, the first in **plan order** wins, not completion order. The others keep only their text result.
- When one MCP result holds several `image` blocks, only the first is a candidate. The others keep only their note line.

### Q5. The text result and the note line

`render_call_result` still makes the text result. For an opted-in server, each image's note line carries a hash: `[image: <mime>, <size>, sha256=<hash>]`, over the decoded bytes. An image that is over the limit, invalid or of an unsupported format gets a note line that states the reason, with no hash.

This line is the image's only trace in history, replay and hooks. No base64 reaches any consumer.

### Q6. Replay

- `TOOL_RESULT.content` and `content_hash` do not change. They are still over the existing text result (`tool_result_formatter.py:320-326`). **There is no replay schema change** (`SCHEMA_VERSION` stays `1.6`).
- The note line holds the image's `sha256`, so the text hash covers the image indirectly. Replay can still tell which image was sent, with no mixed-bytes hash.

### Q7. Three seams with the existing request machinery

1. **Resend on rejection.** The existing rejection path (`_runner.py:1557-1600`) requires `_history_has_images()` to be true. An attached image is not in history, so without a change a rejection would count as an ordinary error and fail the turn. Instead: when a tool image is attached and the endpoint rejects it, drop the image and send once more, text only, through the same `_send`. The test keeps the existing gates `_is_image_unsupported` and `_is_input_rejection_status`.
2. **Token anchor.** `record_api_usage` computes `prefix = prompt_tokens - tail_tokens` (`context_manager.py:503`). The attached image's tokens must count in `tail_tokens` (that is, `_sent_tail_tokens`). Else they count as history, and the threshold check before the next request overestimates.
3. **Prompt cache.** The request after the one with the image differs from it at that tool message, so the cache is rewritten once from there. This cost is accepted on purpose. Hosts with prompt caching on need to know it.

### Q8. The internal carrier

P0 (#696) makes the executor turn any non-`str` result into text. `McpTool` is a `Tool`, so the image needs one exception:
- a private type (for example `agentao/runtime/_tool_image.py::_ToolImage`) that holds exactly one image that passed Q4: MIME, decoded bytes, `sha256`.
- `McpTool` returns a private result `(text, Optional[_ToolImage])`. The executor's `_as_text` recognizes only this type: the text goes to hooks, the formatter and replay as usual, and the image goes into a private field of `ToolExecutionResult`, which carries it with this call's result to `_send`.
- Every other non-`str` value is still turned into text with a warning, as in P0.
- Only in-repo code constructs it. It is not exported. The `-> str` annotation of `Tool` does not change.

## 4. Rules that must hold whatever is decided above

1. History keeps OpenAI-shaped text results. No adapter writes a wire shape back into history. No adapter makes a message that history does not hold.
2. The image bytes appear only in the request actually sent. Replay, hooks, events, logs and session files get the Q5 note line.
3. When the image cannot be sent (switch off, unsupported wire, over the limit, rejected, no target), the text result is still there. It never raises and is never dropped silently.
4. A genuine context overflow does not remove user images (existing rule, §1.5).
5. MCP skill content keeps its rules (`mcp-skills.md`). A skill result is text and is not in scope.

## 5. Phasing (each its own PR, none authorized)

- **P0: fix D1.** Done by #696 (`b9761ebc`).
- **P1: probe one Anthropic Messages endpoint** and confirm that the model answers from an image in a `tool_result`. Record the result in Q2 with its date and endpoint.
- **P2: MCP tool images, opt-in per server.** The internal carrier (Q8), the entry checks and limits (Q4), the note line with its hash (Q5), attach and release at `_send` (Q3), the resend on rejection and the token anchor (Q7). Attach only on wires P1 confirmed.
- **P3: host tools returning media.** On demand only. Decide then whether `_ToolImage` becomes public.

## 6. v1 acceptance

1. The verified endpoint answers from the image a tool returned.
2. With the switch off, an unsupported wire, or an endpoint that rejects the image, the text result for the original tool call ID is still there. On a rejection, the turn resends as text only and does not fail.
3. Tested with image bytes that hold a recognizable marker: the marker appears only in the request actually sent to the model, and in none of the hook payloads, `agentao.log`, replay or session files.
4. When two tools in one batch both return an image, only the first in plan order is attached. The attachment appears only in the request right after; the request after that has no image.
5. After a request with an image, the history prefix that `record_api_usage` records excludes the image's tokens.

## 7. Defects found while writing this

- **D1.** A non-`str` tool result skipped spill, the hard cap and the Unicode-tag strip, and entered history raw. The same object reached the hook-context append, the `PostToolUse` hook and replay as a repr. Any host tool that ignored the `-> str` annotation could trigger it. Filed as #695 and fixed by #696 (`ToolExecutor._as_text`), which also covers a `complete_task` answer that is not a string.
