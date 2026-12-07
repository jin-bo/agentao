# Media in tool results

**Status:** Draft, 2026-12-06. Not approved. Nothing here is implemented. Evidence is cited at `main` @ `01adb6b1`.

**Revised 2026-12-06 after review.** The review found five seams the first draft missed (§1.6) and four places to cut (§2 non-goals, Q2, Q4, Q6). It also proposed a route whose P0 conflicted with its P2. §5 resolves that with an internal carrier (Q8).

**Origin.** A proposal asked for two things together: a function-to-tool adapter, and tool results that can carry Image / Audio / Video / Document parts. The review (2026-12-06) split them:
- The adapter is F9 in [host-api-ergonomics-review.md](host-api-ergonomics-review.md). It stays on demand (option A). That review's F9 section records its implementation notes.
- Media in tool results is a separate contract change. This document is its design. It decides the internal representation first, then what each wire can keep. History, replay, sanitizing, size limits and compaction follow from those two answers.

Chinese twin: [tool-result-media.zh.md](tool-result-media.zh.md).

## 1. What is true today

### 1.1 The public contract is `str`

`Tool.execute()` and `AsyncToolBase.async_execute()` both declare `-> str` (`agentao/tools/base.py:195-245`). The developer guide teaches the same (`developer-guide/{en,zh}/part-5/1-custom-tools.md`). `McpTool` (`agentao/mcp/tool.py:88`) is a `Tool` subclass. It runs through the same executor and formatter as a host tool.

### 1.2 The runtime also has a non-`str` path, and it is unguarded

The executor takes whatever `tool.execute()` or `async_outcome.result_text` returns (`runtime/tool_executor.py:540-545`) and does not check its type. `ToolResultFormatter._format_one` (`runtime/tool_result_formatter.py:311-401`) then handles a non-`str` result like this:

| Step | `str` result | non-`str` result |
|---|---|---|
| Replay `TOOL_RESULT.content` (`:324`) | the original | `str(result)`. For a list of parts this is a Python repr, base64 included. |
| `content_hash`, `original_chars` | over the text | over the repr |
| Spill to `.agentao/tool-outputs/` (`:334`) | over `TOOL_OUTPUT_SAVE_THRESHOLD` | **skipped** |
| Hard cap `MAX_TOOL_RESULT_CHARS` (`:350`) | applied | **skipped** |
| Unicode-tag strip (`:385`) | applied | **skipped** |
| History `content` (`:396-401`) | the cleaned text | **the raw object** |

So a host tool that returns a list today puts that list into history with no size bound and no tag strip. The formatter's comment calls this boundary "the one boundary to hold". §1.6 lists the other places the same object reaches. Together they are defect D1 (§6).

### 1.3 The three wires treat list content in a tool result differently

| Wire | Tool-result translation | Effect on a list with an image part |
|---|---|---|
| `anthropic-messages` | `_tool_result_block` → `_content_blocks` (`llm/_anthropic_messages.py:203-250, 345-366`) | Text and image become `tool_result` content blocks. An image it cannot send becomes a text note (#485, #615). |
| `openai-responses` | `function_call_output.output = _text_of(content)` (`llm/_openai_responses.py:205-230, 328-333`) | Flattened to text. A non-text part becomes a note line (#615). |
| `openai-completions` | passed through (`llm/_openai_completions.py:239-276`, only id and `image_url` shape rewrites) | Sent as is. **Whether a given endpoint accepts image parts in a `role: "tool"` message has not been probed.** |

The note mechanism (`llm/_image_parts.py`) is the model to follow. A part that is in history but that a wire cannot express becomes a note in the outbound copy. History keeps the part, and a later switch back to a capable wire sends it again.

### 1.4 The existing producer that loses media: MCP

`render_call_result` (`agentao/mcp/resources.py:359-400`) turns an MCP `image` block into the text `[image: <mime>, <size>]`. The model never sees the pixels. MCP is the producer this design serves first.

### 1.5 User-message images already have rules

`chat(images=...)` builds `image_url` parts with a `data:` URL in a **user** message (`runtime/chat_loop/_runner.py:402-430`). These rules already apply:
- A provider image rejection removes every image from history and ends the turn (#480, fixed by #483, `bca5b2fe`). `_remove_history_images` (`_runner.py:1858-1890`) walks every message whatever its role, so tool messages are already covered.
- A genuine context overflow never removes images (`_runner.py:1806-1830`).
- `image_token_estimator` is opt-in. By default an image costs zero tokens (`context_manager.py:374-380, 623-632`).
- `media_limits.py` holds the shared image bounds (`MAX_IMAGE_BYTES` = 20 MiB, `MAX_IMAGES_PER_TURN` = 16, `SUPPORTED_IMAGE_FORMATS`) and `sniff_image_mime`. `/image` (#478) and ACP (#481) both use it.

A tool-result image must fit these rules. It must not get a second set.

### 1.6 Seams that assume a `str` result

Each of these has to handle a list before a list may be returned. Items 1 and 4 are reachable today through D1.

| # | Seam | What it does with a list today |
|---|---|---|
| 1 | `format_batch` appends hook context (`tool_result_formatter.py:292-303`) | `f"{message.get('content', '')}\n\n{extra}"` turns the list into its repr, base64 included, and puts that into history. |
| 2 | Microcompaction (`context_manager.py:823-868, 940-952`) | `_microcompactable_indices` keeps only `str` content, and `_head_tail_clip` takes only `str`. A media result is never clipped, not even on `api_overflow` (entry point 6). Full compaction still summarizes it away with the older half. |
| 3 | Summarizer input (`_format_for_summary`, `context_manager.py:2516-2521`) | Keeps only `text` parts. An image-only tool result renders as an empty `[Tool Result - <name>]: `. That is a silent drop. User-message images get the same treatment today. |
| 4 | `PostToolUse` hook (`tool_executor.py:664-668` → `_dispatch_post_tool_hook`, `:895`) | Runs before the formatter. It passes `str(result)`, so the hook process gets the repr with all the base64 on stdin. |
| 5 | Replay sanitize (`replay/sanitize.py:131-146`) | `ScanTruncate` runs the secret scan over the repr, base64 included. With `capture_tool_result_full`, the whole base64 goes into the replay file. |

## 2. Goals and non-goals

**Goals**
- An MCP server can return an image that a capable wire delivers to the model as an image.
- Every wire that cannot carry it gets a note. It never raises and never drops the image silently.
- Every boundary that holds for text results today also holds for media results: size bound, tag strip on text parts, replay record, compaction, hook payload.

**Non-goals**
- Host tools returning media. It is gated on demand, like F9. The public `-> str` contract does not change (Q8).
- Audio, video and generic documents. The representation leaves room for them.
- ACP forwarding tool-result images. ACP keeps sending text plus image notes. `acp/_tool_call_content.py` buffers and elides by character count, so image blocks there would be their own design.
- Tools that *receive* media as arguments.
- Changing `chat()` / `arun()` / `astream()` return types.

## 3. Design questions, in decision order

Each later question depends on the answers before it.

### Q1. The internal representation (recommended: OpenAI parts)

History is OpenAI-shaped dicts on every wire (root `CLAUDE.md`, *LLM wire protocols*). A media tool message's `content` is a list of OpenAI content parts: `[{"type": "text", ...}, {"type": "image_url", "image_url": {"url": "data:<mime>;base64,..."}}]`. It is the shape user-message images already use. The Messages adapter already translates it, and the Responses adapter already turns it into a note.

- Only `text` and `image_url` parts with a `data:` URL are allowed. An `http(s)` URL would make the provider fetch an address the tool chose. That is the SSRF class of problem `url_policy.py` exists for.
- Rejected: an agentao-specific part type in history. Every wire, session file and replay reader would need to learn it.
- Deferred: a typed `ToolResult` object for hosts. It belongs to host media support (Q8), which is a non-goal.

### Q2. Per-wire support and fallback

Fill this in from probes, not from vendor docs (`review-method-rules.md` rule 7: run the code).

| Wire | Image in tool result | Otherwise |
|---|---|---|
| `anthropic-messages` | Expected to work, because the blocks are already built. **Probe needed.** | existing note |
| `openai-responses` | Flattened today. Whether `function_call_output` accepts image input is a **probe needed**. | existing note line |
| `openai-completions` | Unknown per endpoint. **Probe needed**, against OpenAI and at least one compatible endpoint (DeepSeek, DashScope). | note |

A wire that the probe does not confirm gets the `_image_parts.py` note. **No adapter puts the image into a synthetic `user` message.** The model would read text the user never wrote as a user turn. That is the risk the "kept request" rule in `CLAUDE.md` guards against.

### Q3. Where history keeps the bytes

Inline, like user images. Once the model has read the result, microcompaction replaces the image parts with a note (Q7). That gives the benefit of an "evict after read" scheme without a second mechanism.

### Q4. Size limits

The formatter enforces these, not each tool:
- Each image's decoded size is capped. An image over the cap is replaced by `[image omitted: <mime>, <size> exceeds <limit>]`. **It is not saved to disk:** `read_file` cannot return an image, so the model could not use a saved copy.
- The number of images in one tool result is capped.
- Both constants live in `media_limits.py`, beside `MAX_IMAGE_BYTES`. The per-result count is a new constant. `MAX_IMAGES_PER_TURN` counts user-turn attachments, which is a different quantity.
- The text parts of a media result, joined, go through the existing text bounds.

### Q5. Sanitizing and the text projection

- Text parts: `strip_unicode_tags`, after the replay emit, as today.
- Image parts: `media_limits.sniff_image_mime` on the decoded bytes. The declared type is not trusted. A part whose bytes do not sniff as a supported image becomes a note.
- **One pure function makes the text projection of a media result:** the text parts, plus `[image: <mime>, <size>, sha256=<hash>]` for each image. Every consumer that needs text uses it: replay, the `PostToolUse` payload (seam 4), the summarizer (seam 3) and `ToolLifecycleEvent` summaries. No base64 reaches any of them.

### Q6. Replay

- `TOOL_RESULT.content` stays a `str`, namely the Q5 projection. **There is no replay schema change** (`SCHEMA_VERSION` stays `1.6`). The secret scan and `ScanTruncate` (seam 5) see text only.
- `content_hash` is over the **original** content (the text parts and the decoded image bytes, in order), not over the projection. A hash over the projection could not verify the bytes the model saw.

### Q7. Compaction and hook context

- **Hook context (seam 1).** When `content` is a list, `format_batch` appends `{"type": "text", "text": extra}`. It never builds a string from the list.
- **Microcompaction (seam 2).** `_microcompactable_indices` also accepts a tool result that holds an image part, under the same read and preserve rules (`_unread_tool_results`, `MICROCOMPACT_PRESERVE_RECENT`, pointer targets). The clip replaces the whole `content` with the Q5 projection and `[image omitted by microcompact]`. Predicate and transform keep sharing the one index set.
- **Summarizer (seam 3).** `_format_for_summary` renders a non-text part as its projection line. That fixes user-message images too.
- `image_token_estimator` sees tool-result images exactly like user images.
- A test pins `_remove_history_images` on a `role: "tool"` message.

### Q8. How MCP returns media without changing the public contract

P0 (§5) makes the executor turn any non-`str` result into text. `McpTool` is a `Tool`, so without an exception its image list would be turned into text as well. The exception is an **internal carrier**:
- a private result type (for example `agentao/runtime/_media_result.py::_MediaResult`) that holds the Q1 parts.
- The executor lets exactly that type through. Everything else that is not a `str` is turned into text, with a warning.
- Only in-repo code constructs it (`McpTool`, when its server opts in). It is not exported. The `-> str` annotation of `Tool` does not change.

Host media support, when a host asks for it, would make this type public or wrap it. That is a later decision.

## 4. Rules that must hold whatever is decided above

1. A part that is in history and that a wire cannot express becomes a note in the outbound copy. It never raises and is never dropped silently (#485, #615).
2. History stays OpenAI-shaped. No adapter writes a wire shape back into history. No adapter makes a message that the history does not hold.
3. A genuine context overflow never removes images. A provider image rejection removes all of them, from user and tool messages alike (already so, §1.5).
4. Every consumer outside history (replay, hooks, events, summarizer) gets the Q5 text projection, never base64.
5. MCP skill content keeps its rules (`mcp-skills.md`). A skill result is text and is not in scope.

## 5. Phasing (each its own PR, none authorized)

- **P0, independent of this design: fix D1.** Right after `tool.execute()` / `async_outcome.result_text` (`tool_executor.py:540-545`), turn a non-`str` result into `str` and log a warning. This single point protects `PostToolUse`, `hook_contexts`, replay and history together, which the formatter could not do. It matches the declared contract. It is a fix, not a feature.
- **P1.** Probes for Q2 across the three wires, recorded here with dates and endpoints.
- **P2. MCP `image` blocks, opt-in per MCP server** (like `"skills": true`):
  - the internal carrier (Q8) and its executor exception.
  - Q1 parts in history, Q4 limits in `media_limits.py`, Q5 sniff and projection.
  - the seams: hook-context append, microcompaction, summarizer, `PostToolUse` projection (Q5, Q7).
  - replay as a `str` projection with the hash over the original (Q6).
- **P3. Host tools returning media.** On demand only. Decide then whether `_MediaResult` becomes public.

## 6. Defects found while writing this

- **D1.** A non-`str` tool result skips spill, the hard cap and the Unicode-tag strip, and enters history raw (§1.2). The same object reaches the hook-context append as a repr (§1.6 seam 1), the `PostToolUse` hook as a repr (seam 4) and replay as a repr (seam 5). Any host tool that ignores the `-> str` annotation can trigger it. Filed as #695 and fixed by P0 (`ToolExecutor._as_text`), which also covers a `complete_task` answer that is not a string.
