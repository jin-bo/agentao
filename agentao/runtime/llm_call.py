"""LLM-call attempt helper extracted from ``agentao/agent.py``.

One call = one LLM HTTP attempt with streaming + the v1.1 replay-
observability event set (``LLM_CALL_STARTED`` / ``LLM_CALL_DELTA`` /
``LLM_CALL_IO`` / ``LLM_CALL_COMPLETED``). The function mutates
per-turn counters on the agent (``_llm_call_seq`` and
``_llm_call_last_msg_count``) the same way the inline version did, so
the ``attempt`` numbers and ``delta_start_index`` semantics stay
identical to the prior behavior.

The ``Agentao._llm_call`` method is kept as a thin facade so
``ChatLoopRunner`` (which invokes it as ``agent._llm_call(...)``) and
any test patches continue to work unchanged.
"""

from __future__ import annotations

import hashlib
import json
import time
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from .._tool_image import (
    REQUEST_CARRIES_TOOL_IMAGE,
    _PendingToolImage,
    attach_tool_image,
    inline_image_b64,
    safe_error_label,
    scrub_by_value,
)
from ..cancellation import CancellationToken
from ..llm._stream_response import served_model
from ..llm._tool_digest import tool_schema_digest
from ..llm._usage import cache_token_counts, cache_token_reports, reasoning_token_count
from ..security.stream_text import StreamTextSanitizer
from ..transport import AgentEvent, EventType

if TYPE_CHECKING:  # pragma: no cover - import-time only
    from ..agent import Agentao


def run_llm_call(
    agent: "Agentao",
    messages: List[Dict[str, Any]],
    tools: List[Dict[str, Any]],
    cancellation_token: Optional[CancellationToken] = None,
) -> Any:
    """Run one LLM attempt with replay observability events."""
    agent._llm_call_seq = getattr(agent, "_llm_call_seq", 0) + 1
    attempt = agent._llm_call_seq

    system_text = ""
    for msg in messages:
        if isinstance(msg, dict) and msg.get("role") == "system":
            content = msg.get("content", "")
            if isinstance(content, str):
                system_text = content
            break
    system_prompt_hash = hashlib.sha256(
        system_text.encode("utf-8", errors="replace"),
    ).hexdigest()[:16]

    tool_schemas = tools or []
    tool_names = sorted(
        t.get("function", {}).get("name", "") for t in tool_schemas
    )
    tools_hash = hashlib.sha256(
        json.dumps(tool_names).encode("utf-8"),
    ).hexdigest()[:16]
    # ``tools_hash`` covers the names only; this covers the whole definitions,
    # the part of the prompt a provider caches (llm-cache-diagnostics.md D1).
    # ``agentao.log`` digests the same list (D2). ``None`` when the list cannot
    # be serialized; the request goes on regardless.
    tools_schema_hash = tool_schema_digest(tool_schemas)
    # A host's ``llm_client=`` may have no wire; ``None`` then, not a guess.
    api_format = getattr(agent.llm, "api_format", None)
    if not isinstance(api_format, str):
        api_format = None

    capture_flags = (
        agent.replay_manager.config.capture_flags
        if agent.replay_manager is not None
        else {}
    )

    # How many trailing messages of this request are request-only (stage 0a's
    # volatile tail: 0 or 1). Read here, above both consumers — the replay
    # delta baseline and the cache boundary — because delta capture is a
    # capture flag and the cache boundary is not.
    tail_count = getattr(agent, "_llm_request_tail_count", 0)
    if not isinstance(tail_count, int) or isinstance(tail_count, bool):
        tail_count = 0

    started_payload: Dict[str, Any] = {
        "attempt": attempt,
        "model": agent.llm.model,
        "temperature": agent.llm.temperature,
        "max_tokens": agent.llm.max_tokens,
        "n_messages": len(messages),
        "n_tool_messages": sum(
            1 for m in messages if isinstance(m, dict) and m.get("role") == "tool"
        ),
        # Counted over **history**, not the request: stage 0a's volatile tail
        # is a ``user`` message that always opens with ``<system-reminder>``,
        # so counting the request would add one to every entry and leave no way
        # to tell a real injected reminder from the tail.
        "n_system_reminder_blocks": sum(
            1 for m in messages[:len(messages) - tail_count]
            if isinstance(m, dict)
            and m.get("role") == "user"
            and "<system-reminder>" in str(m.get("content", ""))
        ),
        "system_prompt_hash": system_prompt_hash,
        "tools_hash": tools_hash,
        "tools_schema_hash": tools_schema_hash,
        "api_format": api_format,
        "tool_count": len(tool_names),
    }
    agent.transport.emit(AgentEvent(EventType.LLM_CALL_STARTED, started_payload))

    # Delta capture (default on): just-added messages since the last
    # _llm_call in this turn. The first call of the turn reports the
    # full message list (delta_start_index == 0).
    if capture_flags.get("capture_llm_delta", True):
        delta_start = getattr(agent, "_llm_call_last_msg_count", 0)
        if delta_start > len(messages):
            # Caller shrank history (compression / retry with fewer
            # messages). Treat it as a reset so the reader sees the
            # post-shrink list rather than negative slicing.
            delta_start = 0
        added = messages[delta_start:]
        agent.transport.emit(AgentEvent(EventType.LLM_CALL_DELTA, {
            "attempt": attempt,
            "delta_start_index": delta_start,
            "total_messages": len(messages),
            "added_messages": added,
        }))
        # Baseline for the *next* call's delta, counted in **history**
        # messages. ``messages`` may carry a trailing request-only volatile
        # tail (stage 0a) that never enters ``agent.messages``; counting it
        # here would start the next delta one message late and drop a real
        # history message from the replay record. The tail itself still shows
        # up in ``added_messages`` above — it was sent, so the audit says so.
        agent._llm_call_last_msg_count = max(0, len(messages) - tail_count)

    # Full IO capture (opt-in). Cost is large: every call writes the
    # entire messages array. Scanner still runs inside the recorder.
    if capture_flags.get("capture_full_llm_io", False):
        agent.transport.emit(AgentEvent(EventType.LLM_CALL_IO, {
            "attempt": attempt,
            "messages": messages,
            "tools": tool_schemas,
        }))

    # The tool image (docs/design/tool-result-media.md Q3) is attached here,
    # **after** the replay events above, so replay records the text result,
    # and before the client gets the request. Copy on write: ``messages`` and
    # history keep the text. ``attached`` tells ``_send`` whether it went out.
    request = messages
    pending = getattr(agent, "_llm_request_tool_image", None)
    if isinstance(pending, _PendingToolImage):
        with_image = attach_tool_image(messages, pending.tool_call_id, pending.image)
        if with_image is not None:
            request = with_image
            pending.attached = True
    carries_tool_image = request is not messages

    t0 = time.monotonic()
    # Time-to-first-token: monotonic stamp of the first streamed text
    # chunk reaching ``on_text_chunk``. Stays ``None`` for calls that
    # produce only tool_calls (no text deltas) or that fail before any
    # delta. ``model_latency_ms`` on LLM_CALL_COMPLETED is the same
    # value as ``duration_ms`` — a stable, intent-named alias for host
    # telemetry consumers.
    first_token_at: Optional[float] = None
    # The same stamp for the first streamed reasoning piece (``None`` when the
    # reasoning only came whole, after the call). A thinking model sends
    # its reasoning first, so ``first_token_ms`` there is the wait for the
    # answer, not for the first output (#550). Not reset on a retry: like
    # ``first_token_ms``, it is measured from the start of the call.
    first_reasoning_at: Optional[float] = None
    # The text this call has shown the host, kept only so a Ctrl+C mid-stream
    # can hand it to ``runtime/turn.py`` — see the ``KeyboardInterrupt``
    # handler below. Retries happen only while no text has been shown, so this
    # is one attempt's text, never two.
    shown_text: list[str] = []

    def _on_text_chunk(chunk: str) -> None:
        nonlocal first_token_at
        # Text ends a stretch of reasoning: no reasoning may arrive after it.
        _flush_reasoning()
        if first_token_at is None:
            first_token_at = time.monotonic()
        shown_text.append(chunk)
        agent.transport.emit(AgentEvent(EventType.LLM_TEXT, {"chunk": chunk}))

    # Whether any reasoning reached the host through ``on_reasoning_chunk``.
    # A client that accepts it but never calls it (a host's ``llm_client=``
    # whose ``chat_stream`` takes ``**kwargs``) still gets its reasoning shown,
    # whole, after the call. A ``chat_stream`` with a closed signature raises
    # ``TypeError`` on the new keyword, as it did when ``on_retry`` came.
    reasoning_streamed = False

    # The one place streamed reasoning is sanitized (``LLMClient`` and a
    # host's ``llm_client=`` both send raw pieces). One stream sanitizer per
    # attempt, not ``sanitize_text_field`` per piece: a per-piece strip would
    # reset the ``_MAX_TAG_SEQUENCES`` budget on every piece and mangle a
    # flag split across two.
    reasoning_sanitizer = StreamTextSanitizer()

    def _emit_reasoning(clean: str) -> None:
        if clean:
            agent.transport.emit(AgentEvent(EventType.THINKING, {"text": clean}))

    def _flush_reasoning() -> None:
        _emit_reasoning(reasoning_sanitizer.flush())

    def _on_reasoning_chunk(chunk: str) -> None:
        # A lone surrogate would make replay drop the event. The whole text
        # is never sent again afterwards; this is the only ``THINKING`` for
        # the model's reasoning.
        nonlocal reasoning_streamed, first_reasoning_at
        if not isinstance(chunk, str):
            return
        reasoning_streamed = True
        # Stamped on arrival, not on emit: the sanitizer may hold a piece
        # back until a later one or the flush, and the whole-text fallback
        # after the call is not a streamed first piece at all.
        if chunk and first_reasoning_at is None:
            first_reasoning_at = time.monotonic()
        _emit_reasoning(reasoning_sanitizer.feed(chunk))

    def _on_retry(info: Dict[str, Any]) -> None:
        # Before the backoff sleep: the only moment a UI can say why the
        # screen went still. Retries happen only while no text has been
        # shown, so this never interleaves with ``LLM_TEXT``. Reasoning may
        # have been shown: the next attempt's ``THINKING`` follows the failed
        # one's, and a UI that wants a clean panel may reset here.
        # The failed attempt's held-back tail is dropped with it, and the
        # next attempt starts a fresh budget.
        nonlocal reasoning_sanitizer
        reasoning_sanitizer = StreamTextSanitizer()
        agent.transport.emit(AgentEvent(EventType.LLM_RETRY, dict(info)))

    def _first_token_ms() -> Optional[int]:
        if first_token_at is None:
            return None
        return round((first_token_at - t0) * 1000)

    def _first_reasoning_ms() -> Optional[int]:
        if first_reasoning_at is None:
            return None
        return round((first_reasoning_at - t0) * 1000)

    image_scope = REQUEST_CARRIES_TOOL_IMAGE.set(carries_tool_image)
    try:
        response = agent.llm.chat_stream(
            messages=request,
            tools=tools,
            max_tokens=agent.llm.max_tokens,
            on_text_chunk=_on_text_chunk,
            cancellation_token=cancellation_token,
            # Opts the agent turn into explicit prompt-cache breakpoints when
            # the endpoint is configured for them (stage 0b; a no-op
            # otherwise), and tells the marker where stable history ends. The
            # summarizer's own ``llm_client.chat(...)`` deliberately does not
            # pass this: a one-shot prompt would pay the cache-write premium
            # for a prefix nothing reads back.
            cache_boundary=tail_count,
            on_retry=_on_retry,
            on_reasoning_chunk=_on_reasoning_chunk,
        )
    except KeyboardInterrupt:
        # The interactive CLI's Ctrl+C: a ``KeyboardInterrupt`` raised inside
        # the stream read, which no adapter catches (it is not an
        # ``Exception``), so the half-built response is lost with the frame.
        # Leave this call's shown text where the turn's interrupt handler
        # records it. Set only here — a Ctrl+C in the tool phase or in the
        # summarizer (which calls ``chat()``, not this) leaves it ``None``, so
        # text already recorded in history is never written a second time.
        agent._interrupted_stream_text = "".join(shown_text)
        raise
    except Exception as exc:
        # `streamed` is attached by LLMClient.chat_stream before raising:
        # True iff at least one delta reached on_text_chunk (and therefore
        # an LLM_TEXT event reached the host). Hosts use it to choose
        # between regenerate-from-scratch and resume-style retry without
        # having to count emitted LLM_TEXT events themselves.
        streamed = bool(getattr(exc, "streamed", False))
        elapsed_ms = round((time.monotonic() - t0) * 1000)
        if carries_tool_image:
            # Only the status and the class leave the runtime: the provider's
            # text, code and type can all echo the image's bytes (Q3).
            error_message = safe_error_label(exc)
        else:
            # Best effort for user images: cut echoed runs by value.
            # Only a bounded prefix is searched: the result is cut to 500
            # anyway, and each run is looked up in every image's base64.
            error_message = scrub_by_value(
                str(exc)[:4000], inline_image_b64(messages),
            )[:500]
        agent.transport.emit(AgentEvent(EventType.LLM_CALL_COMPLETED, {
            "attempt": attempt,
            "status": "error",
            "duration_ms": elapsed_ms,
            "model_latency_ms": elapsed_ms,
            "first_token_ms": _first_token_ms(),
            "first_reasoning_ms": _first_reasoning_ms(),
            "error_class": type(exc).__name__,
            "error_message": error_message,
            "streamed": streamed,
            "finish_reason": None,
            "prompt_tokens": None,
            "completion_tokens": None,
            "cache_read_tokens": None,
            "cache_creation_tokens": None,
            "cache_read_tokens_reported": None,
            "cache_creation_tokens_reported": None,
            "reasoning_tokens": None,
            "response_model": None,
        }))
        raise
    finally:
        REQUEST_CARRIES_TOOL_IMAGE.reset(image_scope)

    _flush_reasoning()
    if not reasoning_streamed:
        try:
            whole = getattr(response.choices[0].message, "reasoning_content", None)
        except Exception:
            whole = None
        if isinstance(whole, str) and whole:
            from .sanitize import sanitize_text_field

            _emit_reasoning(sanitize_text_field(whole))

    finish_reason: Optional[str] = None
    # False when the value above is agentao's "stop" fallback rather than
    # something the provider sent. Additive key on LLM_CALL_COMPLETED so a
    # per-call consumer can tell the two apart; ``finish_reason`` itself keeps
    # its existing value so payloads and replay renders do not shift.
    finish_reason_reported: bool = True
    prompt_tokens: Optional[int] = None
    completion_tokens: Optional[int] = None
    # Additive keys: the parts of ``prompt_tokens`` billed at cache rates.
    # ``None`` when the response carried no usage at all, else an int (0 when
    # the provider did not state it).
    cache_read_tokens: Optional[int] = None
    cache_creation_tokens: Optional[int] = None
    # Whether the provider stated each count: the counts read 0 either way.
    # ``None`` with no usage at all, like the counts.
    cache_read_tokens_reported: Optional[bool] = None
    cache_creation_tokens_reported: Optional[bool] = None
    reasoning_tokens: Optional[int] = None
    # The model the provider named, ``None`` when it named none: never the
    # configured model standing in (llm-cache-diagnostics.md D5).
    response_model: Optional[str] = None
    try:
        choices = getattr(response, "choices", None)
        if choices:
            finish_reason = getattr(choices[0], "finish_reason", None)
        finish_reason_reported = bool(
            finish_reason
        ) and getattr(response, "finish_reason_reported", True)
        usage = getattr(response, "usage", None)
        if usage is not None:
            prompt_tokens = getattr(usage, "prompt_tokens", None)
            completion_tokens = getattr(usage, "completion_tokens", None)
            cache_read_tokens, cache_creation_tokens = cache_token_counts(usage)
            cache_read_tokens_reported, cache_creation_tokens_reported = (
                cache_token_reports(usage)
            )
            reasoning_tokens = reasoning_token_count(usage)
    except Exception:
        pass
    try:
        response_model = served_model(response)
    except Exception:
        response_model = None

    elapsed_ms = round((time.monotonic() - t0) * 1000)
    agent.transport.emit(AgentEvent(EventType.LLM_CALL_COMPLETED, {
        "attempt": attempt,
        "status": "ok",
        "duration_ms": elapsed_ms,
        "model_latency_ms": elapsed_ms,
        "first_token_ms": _first_token_ms(),
        "first_reasoning_ms": _first_reasoning_ms(),
        "error_class": None,
        "error_message": None,
        "finish_reason": finish_reason,
        "finish_reason_reported": finish_reason_reported,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "cache_read_tokens": cache_read_tokens,
        "cache_creation_tokens": cache_creation_tokens,
        "cache_read_tokens_reported": cache_read_tokens_reported,
        "cache_creation_tokens_reported": cache_creation_tokens_reported,
        "reasoning_tokens": reasoning_tokens,
        "response_model": response_model,
    }))
    return response
