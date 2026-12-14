---
status: partial
shipped_in: "0.5.25"
---

# Media in tool results

**Status:** P2 implemented (MCP tool images, opt-in per server with `"images": true`); P3 not started. First-draft evidence is cited at `main` @ `01adb6b1`, second-revision evidence at `main` @ `43e993d0`.

**Revised 2026-12-06 after review.** The review found five seams the first draft missed (§1.6 of that draft) and four places to cut. It also proposed a route whose P0 conflicted with its P2, resolved with an internal carrier (Q8).

**Revised after a second review.** P2 is narrowed to: **an MCP tool returns one image, which the model reads in the next request.** Main changes:
- **The image does not enter history.** History keeps only the text result. The image is attached only to the request copy actually sent (Q3). The first draft's inline storage, microcompaction change, summarizer change and mixed-bytes hash are removed.
- **Limits apply at the MCP entry, checked before decoding**; at most one tool image per model request (Q4).
- **Internally, only the text result plus one optional image travel** (Q8). The executor, hooks, formatter and replay still see the existing text result.
- **The first probe covers one Anthropic Messages endpoint only** (Q2). Other wires send a text note in v1.
- Three seams the review did not specify are now in the design: the single attach point, the resend on image rejection, and the token anchor (Q3, Q7).
- The first draft gave "replay and session files would keep the image" as the reason to keep images out of history. That reason does not hold: user images (`chat(images=)`) are in history, session files and `LLM_CALL_DELTA` today, so a resumed session can send them again. The reason tool images stay out is their source; see Q3.

**Revised 2026-12-08 after probes.** Anthropic and OpenAI-compatible endpoints were probed for real (Q2). Main changes:
- **All three wires attach the image in v1** (Q2). On `openai-completions`, DashScope, DeepSeek and xAI support it; the Gemini compatibility layer rejects it, and a text-only model drops it silently. Both of those have a fallback. On `openai-responses`, DashScope and xAI support it; the adapter needs one change (Q2).
- A native Gemini wire is out of scope (Q2).
- **The tool-image resend on rejection no longer requires the error wording to match `_is_image_unsupported`**, and gains a session latch (Q7).
- P1 is done (§5).

**Revised after a third review (2026-12-08).** The review found that the fallback promises went beyond verified behaviour. Five changes:
- **Error text is cleared of inline image data before it leaves.** An endpoint can echo the image's `data:` URL in an error, which today goes as is into `LLM_CALL_COMPLETED.error_message` and replay (Q3).
- **The rejection fallback moves inside `_send`.** Capacity errors are ruled out first, `_is_tool_schema_error` no longer excludes anything, and each logical request falls back at most once (Q7).
- **The latch needs endpoint-level evidence**, and is kept on the instance under `(api_format, base_url, model)` (Q7).
- **A silent drop is a known limitation.** Goals and acceptance are now promises that can be verified (§2, Q2, §6).

**Revised after a fourth review (2026-12-08).** The re-review found four more:
- **Scrubbing matches by value.** On the Anthropic wire the image sits in `source.data` with no `data:` prefix, and a 1×1 PNG is 92 base64 characters, so both old rules missed it (Q3).
- **A stricter latch.** `_is_image_unsupported` also holds for single-image limits such as `does not support WebP images`, which are no evidence of an endpoint's capability (Q7).
- **A context overflow drops the tool image first too**, before the overflow ladder (Q3, Q7).
- **A request with a tool image sets no history anchor.** When an endpoint drops the image silently, `prompt_tokens` excludes it, and subtracting an estimate leaves the anchor too low (Q7).

**Revised after a fifth review (2026-12-08).** Dropping the image first on capacity errors and setting no anchor after a request with an image are closed. Five more changes:
- **When a send with a tool image fails, only the status code, exception class and error code leave the runtime.** By-value scrubbing handles fragments of at least 16 characters and cannot stop shorter echoes (Q3).
- **The latch requires the error text to say the part type is not accepted.** A parameter path only confirms the position and is not evidence on its own (Q7).
- **`McpTool.execute()` keeps returning `str`.** The image travels through an executor-only private entry (Q8).
- **Only the first send carries the image.** The unreachable "image after compaction" case is removed from §6 (Q7, §6).
- **Q6 is narrowed**: the note line's hash says which image the tool returned, not whether it was sent.

**Revised after a sixth review (2026-12-08).** The latch evidence, the public contract of `McpTool.execute()`, the post-compaction acceptance and the replay note are closed. Three more changes:
- **When a send with a tool image fails, only the HTTP status code and the local exception class go out.** The provider's error code and type are withheld too: the review showed with the OpenAI SDK that the first 16 characters of a PNG can appear verbatim in `error.code` (Q3).
- **In-stream errors join the fallback.** Responses' `ResponsesStreamError` and Anthropic's in-stream error carry no 400 status, so the old rule could not catch them (Q7).
- **`_send`-level sends and `LLMClient`'s internal HTTP attempts are told apart.** The latter reuse the same request, keep the image, and follow the same error-output rule (Q3).

**Revised after a seventh review (2026-12-08).** The error-field leak and the client-internal retries are closed. Two in-stream rules changed (Q7, §6):
- **One output gate.** Once any text or reasoning has reached the host, no image-related in-stream recovery runs, overflow recovery included. `progress_made` covers text, not reasoning.
- **In-stream request-body overflow.** The existing classifier reads only HTTP statuses and is always false for an in-stream error. Byte-limit wording now drives the image-free resend step; the existing request-too-large recovery is not extended, a known limitation.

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
| `openai-responses` | `function_call_output.output = _text_of(content)` (`llm/_openai_responses.py:205-230, 328-333`) | Flattened to text. A non-text part becomes a note line (#615). v1 changes it to send a part list; see Q2. |
| `openai-completions` | passed through (`llm/_openai_completions.py:239-276`, only id and `image_url` shape rewrites) | Sent as is. Endpoints differ on whether they accept image parts in a `role: "tool"` message; see the probe results in Q2. |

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
- When an opted-in MCP server returns an image, the model can read it in the request that comes right after, on endpoints a probe confirmed (v1 attaches on all three wires; see Q2).
- When the switch is off, the wire cannot carry it, the endpoint rejects it, or the endpoint drops it silently, the text result and the image's note line for the same tool call ID are still there. When the endpoint rejects the image, the turn does not fail because of it.
- The image bytes appear only in the request actually sent to the model. Hooks, events, logs, replay and session files never hold them, including when an endpoint echoes them in an error (Q3).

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

| Wire | v1 | Basis |
|---|---|---|
| `anthropic-messages` | attach the image | probe passed (table below) |
| `openai-completions` | **attach the image** | most probed endpoints support it. The two cases that do not both have a fallback, below |
| `openai-responses` | **attach the image**, one adapter change | the API spec allows it (`function_call_output.output` can hold `input_image`; see `types/responses/response_input_item_param.py` in `openai` SDK 2.24.0), and the probed endpoints support it (below). The adapter flattens tool messages to text today (§1.3); see *The Responses adapter change* below |

**Probe (2026-12-08).** Method: the model first really calls the tool, and its assistant message is sent back verbatim (thought signatures and `reasoning_content` kept). The tool result is `[text, image_url]` with a `data:` URL holding a random solid-colour 128×128 PNG, and the model is asked for the colour. Each target is tried with two colours, and counts as seeing only if both answers are right. Two controls: an image in a user message (does the model have vision at all), and a tool result that is a list of text parts only (does the endpoint accept list `content`). Every reachable target accepted the text-only list. The probe script is not in the repo.

| Wire | Endpoint | Model | Image in user message | Image in tool result | Result |
|---|---|---|---|---|---|
| `anthropic-messages` | `api.anthropic.com` | `claude-sonnet-4-6` | sees it | 2/2 | supported |
| `openai-completions` | DashScope `compatible-mode/v1` | `qwen3.5-plus`, `qwen3.8-max`, `qwen4-max`, `qwen3-vl-plus`, `qwen3.8-omni-flash` | sees it | 2/2 each | supported |
| `openai-completions` | DashScope `compatible-mode/v1` | `qwen3.7-max` | 400 (text-only model) | request succeeds; model answers "no image" | **silently dropped** |
| `openai-completions` | `api.deepseek.com` | `deepseek-chat` | sees it | 2/2 | supported |
| `openai-completions` | `api.x.ai` | `grok-4-fast-non-reasoning` | sees it | 2/2 | supported |
| `openai-completions` | Gemini OpenAI compatibility layer (`generativelanguage.googleapis.com/v1beta/openai/`) | `gemini-flash-latest` | sees it | 400 `Invalid content part type: image_url` | **rejected** |
| `openai-completions` | `api.openai.com` | — | not tested (invalid key) | not tested | by the spec a tool message allows only text parts (`types/chat/chat_completion_tool_message_param.py` in `openai` SDK 2.24.0); a rejection is expected |

DashScope's docs also state that a tool message's `content` can be an array with an `image_url` part ([Function Calling](https://help.aliyun.com/zh/model-studio/qwen-function-calling)). `qwen3-max` returned `model_not_found` under the key used, so it was not tested.

**Why `openai-completions` attaches in v1 too.**
- The adapter passes the parts through unchanged, so it needs no change (§1.3).
- Of the probed endpoints, DashScope, DeepSeek and xAI support it. That covers the OpenAI-compatible endpoints agentao is commonly used with.
- Both cases that do not support it have a fallback, and neither fallback depends on a list of endpoints:
  - **Explicit rejection** (the Gemini compatibility layer, and presumably the official OpenAI endpoint): the Q7 rejection fallback. The turn does not fail because of the image. Gemini's wording counts as endpoint-level evidence, so later requests stop attaching. `_is_image_unsupported` does not recognize Gemini's wording (it matches `invalid content type`; Gemini says `invalid content part type`), so the tool-image resend cannot rely on wording alone; see Q7 item 1.
  - **Silent drop** (a text-only model such as `qwen3.7-max`): the request succeeds, the model does not see the image, and agentao cannot tell. **This is a known limitation.** The note line (Q5) only guarantees that the text result still holds the image's metadata; it does not guarantee that the model admits it cannot see the image. The runtime cannot detect the drop, so later requests still attach, each paying one image's input tokens for nothing. In the probe `qwen3.7-max` answered "no image"; that is one observation, not a guarantee.
- A per-endpoint allowlist is rejected: there are too many compatible endpoints, any list goes stale, and the fallbacks already guarantee the turn does not fail.

**`openai-responses` probe (2026-12-08).** Same method; the tool result is `function_call_output.output: [input_text, input_image]` with a `data:` URL.

| Endpoint | Model | Image in user message | Image in tool result | Result |
|---|---|---|---|---|
| DashScope `api/v2/apps/protocols/compatible-mode/v1` | `qwen3.8-max`, `qwen4-max`, `qwen3.5-plus` | sees it | 2/2 each | supported |
| DashScope `api/v2/apps/protocols/compatible-mode/v1` | `qwen3.7-max` | 400 `only supports text` (text-only model) | request succeeds; model answers "no image" | **silently dropped** |
| DashScope `compatible-mode/v1` | `qwen3.8-max` | sees it | 2/2 | supported |
| `api.x.ai/v1` | `grok-4-fast-non-reasoning` | sees it | 2/2 | supported |
| `api.openai.com` | — | not tested (invalid key) | not tested | the spec allows it (table above); expected to work |

agentao's Responses wire is stateless (`store: false`), so DashScope `qwen3.8-max` and xAI were probed again with `store: false`, with the same result. `qwen3-vl-plus` returned `Unsupported model` on the Responses endpoint, so it was not tested.

**The Responses adapter change.** When a tool message's `content` is a list with an image part, `function_call_output.output` is the part list that `_input_parts` builds (user-message images are already translated to `input_image` this way); otherwise it stays `_text_of` (`llm/_openai_responses.py:329-333`). A tool message in history is always a string (Q3), so only a request copy with an attached image takes the new branch. Per `agentao/llm/CLAUDE.md`, test it against the real SDK over a scripted socket (`tests/support/openai_responses_wire.py`). The two fallbacks are the same as on `openai-completions`.

**A native Gemini wire is out of scope.** On the Gemini compatibility layer, tool images take the rejection fallback above. A native wire is the unapproved `gemini-api` proposal in `llm-api-adapters.md`; whether the native API supports images in tool results is to be checked in its wire comparison (§3).

**No adapter puts the image into a synthetic `user` message.** The model would read text the user never wrote as a user turn. That is the risk the "kept request" rule in `CLAUDE.md` guards against.

### Q3. The image's lifetime: the next model request only

**Not in history.** User images are kept in history because they are the user's own attachments and a resumed session must send them again. A tool image comes from a third-party MCP server, can come back on every call, and the model usually needs to see it only once. So history, session files and replay keep only the text result, and the image is attached only to the request copy. The microcompaction and summarizer seams of the first draft then need no change.

**One attach point.** `_send` (`_runner.py:1535`) decides the attachment. It is also the only place that appends the volatile tail. Rules:
- **Copy-on-write.** Only the tool message in the request copy changes, as with copy-on-mark cache markers (`llm/_cache_control.py`). `agent.messages` does not change.
- **Observability events use the text version.** The attachment happens after `run_llm_call` emits `LLM_CALL_DELTA` / `LLM_CALL_IO` and before `LLMClient` gets the request. So replay records the text result. `agentao.log` already summarizes inline images in one line (§1.5).
- **Two levels of sending.** Within one `_send`-level send, `LLMClient` may make several HTTP attempts that reuse the same request, so all of them **keep the image**: a transient-error retry, a parameter repair (`repair_request`), the Chat Completions non-streaming fallback, and the Gemini non-streaming bypass (around `client.py:985-1040`). The "first send" of Q7 is that `_send`-level send, these internal attempts included.
  - Only after `_send` receives the failure do Q7's rules drop the image: on capacity errors (context too long, request too large) and on rejection.
  - The internal attempts follow the error-output rule below too: `_send` marks the request as carrying a tool image, and `LLMClient` writes only the status code and exception class in this request's retry, fallback and error logs.
- **Error text carries no image data.** When a request with an image fails, the endpoint can echo the request in its error, image data included. Today `LLM_CALL_COMPLETED.error_message` is `str(exc)[:500]` as is (`runtime/llm_call.py:264`), and the replay secret scan does not remove base64. The review confirmed with mock endpoints that echo the image that the marker reaches the event and replay. Echoes come in more than one shape: an OpenAI-shaped `data:` URL; Anthropic's `source.data` (`llm/_anthropic_messages.py:240-245`), bare base64 with no prefix; and truncated fragments of any length. Matching by shape or by length always lets some fragment through: the review verified one with a 15-character fragment with no prefix. So there are two cases:
  - **When the send that carries a tool image fails, the provider's error text does not leave the runtime.** Only the HTTP status code and the local exception class go out (for example `400 BadRequestError`, `ResponsesStreamError`). The provider's error code and type are withheld too: they are provider-controlled strings as well, and the review built a 400 with the OpenAI SDK that showed the first 16 characters of a PNG can appear verbatim in `error.code` and pass an identifier-format check. Where: `LLM_CALL_COMPLETED.error_message`, `LLMClient`'s logs for every attempt of that request, the runner's log lines, and the error text the turn returns to hosts and users. The raw text (`code` and `type` included) stays in memory for Q7 to classify; it is not logged, emitted, replayed or returned.
    - Little diagnosis is lost: such a failure is almost always followed by an image-free resend (Q7 item 1), and the turn reports the resend's error, from a request with no tool image.
  - **A request without a tool image** (user images in history): the error text goes out as today, scrubbed by value first. The base64 of every image in the request is known; in the error text, any base64 run of at least 16 characters that is a substring of a sent image's base64 becomes `[inline image data omitted]`. User-image echoes are unprotected today; this rule is best effort, and shorter fragments can remain. This design's promise covers tool images only.
  - **Safety net.** `agentao.log`'s `_RedactingFormatter` has no request in scope, so it matches by pattern only: `data:<mime>;base64,` and the run after it, a `"data": "<base64>"`-shaped field whose value opens with an image's magic bytes, and any base64 run of at least 200 characters that opens with an image's magic bytes (PNG, JPEG, GIF, WebP), so a long path or token is not cut.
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
- The note line holds the image's `sha256`, so the text hash covers the image indirectly. **It identifies which image the tool returned, not which image was sent.** A candidate not chosen in the batch (Q4), an image skipped by the latch, and an image dropped by a fallback leave the same note line as an image that was sent. So replay can tell from it only what the tool returned.
- v1 does not record which image was actually sent. A replay field can be added when needed; that is a schema change.

### Q7. Three seams with the existing request machinery

1. **Rejection fallback.** The existing rejection path (`_runner.py:1557-1600`) requires `_history_has_images()` to be true. An attached image is not in history, so without a change a rejection would count as an ordinary error and fail the turn. Instead the rules below apply.
   - **Only the first send carries the image.** A tool image is attached only to the first send of a logical request. When that send fails, the rules below apply; whichever one does, every later send (the text-only resend, the overflow ladder, request-too-large recovery) carries no image. So sends after a compaction need no rejection branch, and the existing terminal branches from `_runner.py:1605` and at `:1790` stay as they are.
   - The rules live inside `_send`, because that is where the attachment happens. **Each logical request falls back at most once.**
   - **In-stream errors.** Some rejections come not as an HTTP error but inside a 200 stream: Responses' `response.failed` and `error` events become `ResponsesStreamError` (`llm/_openai_responses.py:719-728`), with no `status_code`; Anthropic's in-stream error is `APIStatusError(status_code=200)`. Neither reaches the status-based 400 / 422 branch below. Rules:
     - **The output gate comes first and covers every in-stream recovery branch.** If the attempt has already sent the host any text **or reasoning**, no image-related recovery runs: no rejection resend, no capacity resend without the image, no overflow recovery. The turn fails as an ordinary error, with only the status and class per Q3. This is a known limitation.
       - Text alone is not enough: `progress_made` turns true only once text has gone out, while reasoning (`THINKING`) sets `reasoning_shown` (`llm/_stream_response.py:97-113`). `LLMClient`'s internal retries tell the host to reset (`on_retry`) after shown reasoning; a `_send`-level resend has no such notice, and the host would see two runs of reasoning joined.
       - So `LLMClient` marks two states on the exception: today's `streamed` (text) and a new reasoning mark. The runner checks both.
     - Once the gate passes:
       - Context too long: `is_context_too_long_error` reads the text already and applies as usual; the image is dropped and the request resent first (the capacity rule).
       - Request body too large: `is_request_too_large_error` requires a real HTTP 413, or an HTTP 400 with byte-limit wording (`context_manager.py:3137`), so it is always false for an in-stream error. For an in-stream error on a send with a tool image, wording that matches the byte limit (`decoded body exceeds … bytes`) counts as a request-body overflow **for the image-free resend step only**. If that resend fails too, it is an ordinary error: the existing request-too-large recovery is not extended to in-stream errors, a v1 known limitation.
       - Rejection: when the error text shows the image is the problem (the type wording of latch condition 2, or the image-property wording of condition 3), drop the image and resend. The latch still needs all three conditions.
   - **Capacity errors: drop the tool image first.** These are not rejections and set no latch:
     - `is_context_too_long_error` or `is_request_too_large_error` (context too long, a 413, or a 400 that states a request-body byte limit): drop the tool image and resend once as text. The tool image may be exactly what does not fit, and dropping it changes no history and costs less than a compaction.
     - On a context overflow, `observe_overflow_error` is still called first, to learn the window the endpoint stated.
     - This resend comes before any compaction and goes through neither the pre-compact hooks nor `compaction_controller`. User images are untouched (§4 rule 4). The cancellation token is checked before the resend as usual.
     - If it still fails, hand over to the existing overflow ladder or request-too-large recovery, now without the image. So no rung of the ladder (the last one included, from `_runner.py:1695`) fails because of a tool image. Cost: when history is the real cause, this image is lost too; the model can call the tool again if it needs it.
   - **Any other 400 / 422 falls back**: drop the image and resend once, text only.
     - `_is_image_unsupported` is not required: the Gemini compatibility layer's wording does not match it (Q2).
     - `_is_tool_schema_error` excludes nothing: it looks only for standalone words such as `tool` and `function` (`llm/_retry.py:315-317`), so it would also block a real rejection like `image_url is not supported for the tool role`.
     - So tool-definition errors and tool-result content errors need not be told apart. A real tool-definition error comes back on the text-only resend; that costs one extra request, and the turn fails on that error as it would today.
     - Reason: only the image in the request copy goes, history does not change. The user-image path removes images from history for good, so it keeps its wording gate.
   - If the text-only resend fails too, it is an ordinary error, and the resend's error is the one reported.
   - **The latch needs all three conditions**; otherwise only the current request falls back, and the next image is attached as usual:
     1. The text-only resend without the image succeeds.
     2. **The error text says plainly that this position does not accept an `image_url` / `image` part type**, for example the Gemini compatibility layer's `Invalid content part type: image_url`, `image_url is not supported for the tool role`, `Unexpected item type in content`. The error's parameter path (such as `messages[i].content[j]`) only confirms that the failing part is the attached one and **is not evidence on its own**: an `Invalid image data` error points at the same position but is about this one image.
     3. The error names nothing about the image itself: a format (`webp`, `gif`, `png`, `jpeg`), `alpha`, dimensions, pixels, bytes, `too large`, `invalid image data`, a decode failure. `This model does not support WebP images` and `images with alpha channel are not supported` are single-image limits and set no latch.
     - `_is_image_unsupported` is not used: it holds for both property errors above and does not hold for Gemini's type error.
     - Cost: an endpoint-level rejection that is not recognized sets no latch, so each image pays for one failed request. That beats a wrong latch, which stops images that could have been sent.
   - **The latch's scope.** The latch lives in memory on the `Agentao` instance, keyed by `(api_format, base_url, model)`, and is not written to settings. It describes the endpoint's capability, not the conversation, so `/clear`, `/new` and `/sessions resume` do not clear it (those paths reuse the same agent; see `cli/commands/reset.py` and `cli/commands/sessions.py:342`). After a model or endpoint change the key differs, so attaching resumes.
2. **Token anchor.** `record_api_usage` computes `prefix = prompt_tokens - tail_tokens` (`context_manager.py:494-509`). For a request with a tool image, "the image was sent" and "the image is in `prompt_tokens`" are two conditions: a supporting endpoint counts it, an endpoint that drops it silently does not, and the runtime cannot tell which. Subtracting a local image estimate leaves the anchor too low on a silent drop, which delays the next compaction. So:
   - **After a request with a tool image succeeds, record only the total usage and set no history anchor** (cleared, as the existing `prefix <= 0` case does). The next threshold check falls back to the local estimate, which is only slower.
   - A text-only resend that succeeds carries no image and sets the anchor as usual.
   - The image's tokens no longer count in `tail_tokens`.
3. **Prompt cache.** The request after the one with the image differs from it at that tool message, so the cache is rewritten once from there. This cost is accepted on purpose. Hosts with prompt caching on need to know it.

### Q8. The internal carrier

P0 (#696) makes the executor turn any non-`str` result into text. `McpTool` is a `Tool`, so the image needs an executor-only path:
- a private type (for example `agentao/runtime/_tool_image.py::_ToolImage`) that holds exactly one image that passed Q4: MIME, decoded bytes, `sha256`.
- **The public behaviour of `McpTool.execute()` does not change: it still returns `str`.** `McpTool` is a public export of `agentao.mcp` (`mcp/__init__.py:17`), and `tests/test_mcp_tool.py:156` asserts that it returns `str`. A direct caller gets neither the image nor a tuple.
- **An executor-only private entry**, for example `McpTool._execute_for_runtime(**kwargs)`, returns a private result `(text, Optional[_ToolImage])`. `execute()` calls this entry and returns only its text. Both paths share one MCP call and one rendering function (`render_call_result`), so the tool is never called twice.
- The executor calls the private entry only when the tool is a `McpTool` (checked by type, not `hasattr`) and its server has opted in; otherwise it calls `execute()` as usual. The text goes to hooks, the formatter and replay as usual, and the image goes into a private field of `ToolExecutionResult`, which carries it with this call's result to `_send`.
- Every other non-`str` value is still turned into text with a warning, as in P0.
- Only in-repo code constructs `_ToolImage`. It is not exported. The `-> str` annotation of `Tool` does not change.

## 4. Rules that must hold whatever is decided above

1. History keeps OpenAI-shaped text results. No adapter writes a wire shape back into history. No adapter makes a message that history does not hold.
2. The image bytes appear only in the request actually sent. Replay, hooks, events, logs and session files get the Q5 note line, error text included (Q3).
3. When the image cannot be sent (switch off, unsupported wire, over the limit, rejected, no target), the text result is still there, and the turn does not fail because of the image. When an endpoint drops it silently, the text result and note line are still there (the Q2 known limitation).
4. A genuine context overflow does not remove user images (existing rule, §1.5).
5. MCP skill content keeps its rules (`mcp-skills.md`). A skill result is text and is not in scope.

## 5. Phasing (each its own PR, none authorized)

- **P0: fix D1.** Done by #696 (`b9761ebc`).
- **P1: probes.** Done (2026-12-08; results in Q2). Anthropic Messages passed; `openai-completions` and `openai-responses` depend on the endpoint, and both attach in v1.
- **P2: MCP tool images, opt-in per server.** Done. The opt-in key is `"images": true`; the carrier is `agentao/_tool_image.py`. Live check (2026-12-08): on the Gemini compatibility layer the first send was rejected with 400, the error left the runtime as `400 BadRequestError`, the text-only resend succeeded, and the next turn attached nothing (latched).
  - **§6 item 1, live (2026-12-08).** The full stack (opted-in `McpTool`, private entry, attach at `_send`, `LLMClient`, wire adapter) with a solid-colour 128×128 PNG, two colours per target: `anthropic-messages` `api.anthropic.com` `claude-sonnet-4-6`; `openai-completions` and `openai-responses` on DashScope `qwen3.8-max`; `openai-completions` and `openai-responses` on `api.x.ai` `grok-4-fast-non-reasoning`. Every target answered both colours right (2/2), and each turn attached the image to the request after the tool call only (images per send `[0, 1]`). The internal carrier and the executor-only private entry (Q8), the entry checks and limits (Q4), the note line with its hash (Q5), attach and release at `_send` (Q3), structured-only error fields when a send with a tool image fails (Q3), the capacity and rejection fallbacks and latch inside `_send`, and no anchor for a request with an image (Q7). Attach on all three wires (Q2), including the Responses adapter's translation of a tool message's part list.
- **P3: host tools returning media.** On demand only. Decide then whether `_ToolImage` becomes public.

## 6. v1 acceptance

1. **Supported endpoints read the image.** On at least one probe-confirmed endpoint per wire, the model answers from the image a tool returned.
2. **No attach.** With the switch off or an unsupported wire, nothing is attached, and the text result and note line for the original tool call ID are still there.
3. **No image bytes leak.** Tested with image bytes that hold a recognizable marker: the marker appears only in the request actually sent to the model, and in none of the hook payloads, events, `agentao.log`, replay or session files.
4. When two tools in one batch both return an image, only the first in plan order is attached. The attachment appears only in the request right after; the request after that has no image.
5. **Token anchor.** After a request with a tool image succeeds, the history anchor is empty and the next threshold check uses the local estimate. Tested once against a mock endpoint that reads the image and once against one that drops it silently. After a text-only resend succeeds, the anchor is set as usual.
6. **Rejection classes** (mock endpoint, one case each):
   - The Gemini compatibility wording `Invalid content part type: image_url` (400): the text-only resend succeeds, and the latch is set.
   - `image_url is not supported for the tool role` (400): the text-only resend succeeds, and the latch is set. `_is_tool_schema_error` matches this wording, which makes no difference.
   - `This model does not support WebP images` and `images with alpha channel are not supported` (400): the text-only resend succeeds, **no latch**, and the next PNG is attached as usual.
   - `Invalid image data` with a parameter path pointing at the attached part (400): the text-only resend succeeds, **no latch**.
   - A 400 without evidence (for example `image too large`): the text-only resend succeeds, no latch.
   - A type error whose text-only resend fails too: no latch.
   - A real tool-definition error (400, pointing at `tools[0].function.parameters`): one text-only resend fails again, the turn reports that error, no latch.
7. **Capacity errors drop the image first.**
   - A context-length 400 caused only by the tool image: the image-free resend succeeds, with no compaction and no latch, and the stated window is recorded as usual.
   - A context-length 400 that still overflows without the image: the existing overflow ladder; the last rung does not fail because of a tool image. User images are untouched, and the host's cancel semantics for overflow compaction do not change.
   - A 400 stating a request-body byte limit, and a 413: drop the image and resend first, no latch. If still too large, the existing request-too-large recovery.
   - **No send after a compaction carries a tool image** (every overflow rung, request-too-large recovery).
   - Each logical request falls back at most once.
8. **Error echo.**
   - A send with a tool image fails, and a mock endpoint echoes the image in its error, in three places: the error message, `error.code` and `error.type`. Shapes: a `data:` URL, Anthropic `source.data` (no prefix), a 15-character fragment with no prefix, the first 16 characters of a PNG, a 1×1 PNG (92 base64 characters), and a normal-size image. Statuses: 400, one that triggers no resend (for example 500), and an in-stream error. `LLM_CALL_COMPLETED.error_message`, replay, `agentao.log` and the error text returned to the host hold only the HTTP status code and the local exception class.
   - When the same request's internal attempts in `LLMClient` (parameter repair, non-streaming fallback, transient retry) also fail with the echo, their logs likewise hold only the status code and exception class, and all of those attempts carry the image.
   - **In-stream errors** (Responses `response.failed`, Anthropic's in-stream error):
     - Type-rejection wording, before any text or reasoning reached the host: the image-free resend succeeds.
     - **Only reasoning** (`THINKING`) shown, then a rejection: no resend, the turn fails, and the error holds only the status and class.
     - **Text shown, then a context overflow**: no image-free resend and no overflow recovery; the turn fails, and the error holds only the status and class.
     - `decoded body exceeds … bytes` before anything was shown: the image-free resend succeeds. If it fails too: an ordinary error, with no request-too-large recovery.
   - A request without a tool image but with user images in history: a full `data:` URL echo and a `source.data` echo are scrubbed by value. Nothing is promised for shorter fragments.
9. **Private entry.** A direct call to `McpTool.execute()` returns `str` with no image bytes, also for an opted-in server. The executor gets the text and the image of the same call through the private entry, and the tool is called once.
10. **Latch scope.** After a latch, requests after `/new` and `/sessions resume` still do not attach. After a model or endpoint change, attaching resumes.
11. **Silent drop.** When a mock endpoint returns success and ignores the image, the text result and note line for the original tool call ID are still in history. Only this is verified, not how the model answers.

## 7. Defects found while writing this

- **D1.** A non-`str` tool result skipped spill, the hard cap and the Unicode-tag strip, and entered history raw. The same object reached the hook-context append, the `PostToolUse` hook and replay as a repr. Any host tool that ignored the `-> str` annotation could trigger it. Filed as #695 and fixed by #696 (`ToolExecutor._as_text`), which also covers a `complete_task` answer that is not a string.
