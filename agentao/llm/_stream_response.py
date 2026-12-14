"""Duck-type response objects used by ``LLMClient.chat_stream``.

The streaming code path reconstructs a ChatCompletion-shaped response
from accumulated SSE deltas so ``agent.py`` (and tools further
downstream) can consume it identically to the non-streaming path. The
attribute surface here is the union of what those callers touch:

- ``response.choices[0].message.{content,tool_calls,reasoning_content}``
- ``response.usage``
- ``response.model``
- ``tc.id``, ``tc.function.{name,arguments,thought_signature}``
- ``message.anthropic_thinking_blocks`` — only on the ``anthropic-messages``
  wire, and only when the model returned signed thinking (see
  ``_anthropic_messages.py``). Absent, not ``None``, everywhere else.

Nothing in this module talks to a provider or the network; it is pure data
structure plumbing kept separate so the network/retry path in
``client.py`` reads as one concern. Both wire adapters build their response
through :class:`_StreamAccumulator`, so there is one duck-type and not one per
protocol.
"""

from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

#: The attribute on the duck-type message **and** the key on the history dict
#: that carries Anthropic's signed thinking blocks. One spelling for both, so
#: a reader can grep from the wire to the session file. Named for its wire on
#: purpose: a block signed by one protocol is rejected by every other, and an
#: OpenAI-compatible gateway that returns a field of its own called
#: ``thinking_blocks`` must not start being persisted because of this one.
ANTHROPIC_THINKING_BLOCKS = "anthropic_thinking_blocks"

#: The same, for the ``openai-responses`` wire: its ``reasoning`` output items,
#: each whole and carrying ``encrypted_content``. With ``store: false`` the
#: provider keeps nothing, so a reasoning model's earlier reasoning exists only
#: if it is sent back — and the item is opaque, so whole or not at all.
OPENAI_REASONING_ITEMS = "openai_reasoning_items"

#: Every key a wire adapter persists on an assistant dict to get model-minted,
#: model-bound state back to the model that minted it. **A new adapter's
#: carrier goes here**, and only here: recording it onto history
#: (``chat_loop/_serialize.py``) and dropping it on a model or provider switch
#: (``runtime/model.py::purge_thinking_artifacts``) both read this tuple, so a
#: key cannot be persisted without also being purged.
WIRE_CARRIER_KEYS = (ANTHROPIC_THINKING_BLOCKS, OPENAI_REASONING_ITEMS)


class _StreamAccumulator:
    """Mutable per-attempt state for one streaming chat completion.

    Holds the partial content / reasoning / tool-call data accumulated as
    stream chunks arrive, plus ``progress_made`` (set once ``on_text_chunk``
    has fired with non-empty text). ``chat_stream`` creates a fresh
    accumulator per retry attempt; ``_consume_stream`` fills it and
    ``build()`` materialises the duck-type response.
    """

    def __init__(self, model: str) -> None:
        self.content_parts: List[str] = []
        self.reasoning_parts: List[str] = []
        # Anthropic's signed ``thinking`` / ``redacted_thinking`` blocks, whole
        # and in order. Never filled on the Chat Completions wire.
        self.thinking_blocks: List[Dict[str, Any]] = []
        # The ``openai-responses`` wire's reasoning items, whole and in order.
        self.reasoning_items: List[Dict[str, Any]] = []
        self.tool_calls_data: Dict[int, Dict[str, str]] = {}
        # Streaming tool-call keying state. The OpenAI streaming spec tags
        # every tool_call delta with an ``index`` so fragments reassemble
        # across chunks; some OpenAI-compatible providers (local / self-hosted
        # inference servers, gateways) omit it. We assign each call a synthetic,
        # monotonically-increasing key — never the provider's raw index nor a
        # chunk-local position — so indexed and indexless calls can coexist
        # without colliding and ``sorted()`` at build time preserves arrival
        # order. ``tool_calls_data`` persists across chunks, so a per-chunk
        # ``enumerate`` position cannot identify a call. See goose #10023.
        self._tc_key_by_index: Dict[int, int] = {}
        self._tc_last_key: Optional[int] = None
        self._tc_next_key: int = 0
        self.finish_reason: str = "stop"
        # Whether the provider ever sent a ``finish_reason``. The default
        # above is a *fallback*, not an observation: a stream that ends
        # without one (a gateway closing the SSE body after its own upstream
        # timeout, a partially-compatible local server) is otherwise
        # indistinguishable from a clean completion, and the turn is reported
        # as a finished answer. Kept separate from ``finish_reason`` so the
        # fallback stays "stop" on the wire — flipping it to ``None`` would
        # change LLM_CALL_COMPLETED payloads and replay renders for every
        # provider that omits the field. Surfaced on the built response and
        # folded into ``TurnOutcome.finish_reason_missing``; it never changes
        # control flow here.
        self.finish_reason_reported: bool = False
        self.response_model: str = model
        # Whether the provider ever named a model. ``response_model`` above
        # starts as the configured model, a fallback, like ``finish_reason``.
        # Set only through :meth:`note_model`.
        self.response_model_reported: bool = False
        self.usage_data: Any = None
        # True only after on_text_chunk has fired with non-empty text — i.e.,
        # an LLM_TEXT event has reached the host. Role-only first chunks,
        # usage-only chunks, and tool-call/reasoning-only chunks all consume
        # iterations without exposing anything to the host, so they must NOT
        # block the pre-output retry path.
        self.progress_made: bool = False
        # Told each piece of reasoning as it arrives (``chat_stream``'s
        # ``on_reasoning_chunk``), raw: ``run_llm_call`` sanitizes the stream.
        # Reasoning never sets ``progress_made``: a stream that drops while
        # the model is still thinking stays retryable, and a host that saw the
        # failed attempt's reasoning sees the next attempt's after it.
        self.on_reasoning_chunk: Optional[Callable[[str], None]] = None
        # True once a piece has gone to ``on_reasoning_chunk``. A request that
        # is sent again then needs the ``on_retry`` reset, even on the paths
        # that do not otherwise report one.
        self.reasoning_shown: bool = False

    def note_model(self, model: Any) -> None:
        """Record a model the provider named. The last non-empty string wins.

        Every adapter reads the model here, at each place its wire states one
        (docs/design/llm-cache-diagnostics.md D5): a stream may name one
        model when it starts and another when it ends, and the end is what
        served the request.
        """
        if isinstance(model, str) and model:
            self.response_model = model
            self.response_model_reported = True

    def add_reasoning(self, text: str) -> None:
        """Record a piece of reasoning and pass it on.

        Every adapter appends reasoning here and nowhere else.
        """
        self.reasoning_parts.append(text)
        if self.on_reasoning_chunk is not None:
            self.reasoning_shown = True
            self.on_reasoning_chunk(text)

    def tool_call_key(self, tc_delta: Any) -> int:
        """Stream-stable accumulation key for one streaming tool_call delta.

        Honours the provider's ``index`` when present: continuation deltas of
        the same call carry the same index and merge onto one key. When index
        is absent, a delta that carries an ``id`` starts a new call (fresh
        key); an arguments-only delta continues the call most recently opened.
        Keys are synthetic and assigned in arrival order, so indexed and
        indexless calls never share a key and ``sorted()`` preserves call
        order. ``index`` is read via ``getattr`` because a provider that truly
        omits the field may yield a delta without the attribute at all.
        """
        index = getattr(tc_delta, "index", None)
        if index is not None:
            key = self._tc_key_by_index.get(index)
            if key is None:
                key = self._tc_next_key
                self._tc_next_key += 1
                self._tc_key_by_index[index] = key
            self._tc_last_key = key
            return key
        # Indexless: an id announces a new call; an arguments-only continuation
        # appends to the call we last opened (or starts one if none is open).
        if getattr(tc_delta, "id", None) or self._tc_last_key is None:
            self._tc_last_key = self._tc_next_key
            self._tc_next_key += 1
        return self._tc_last_key

    def build(self) -> "_StreamResponse":
        """Materialise the accumulated deltas into a duck-type response."""
        return _StreamResponse(
            model=self.response_model,
            content="".join(self.content_parts) if self.content_parts else None,
            tool_calls_data=self.tool_calls_data,
            finish_reason=self.finish_reason,
            finish_reason_reported=self.finish_reason_reported,
            response_model_reported=self.response_model_reported,
            usage=self.usage_data,
            reasoning_content="".join(self.reasoning_parts) if self.reasoning_parts else None,
            thinking_blocks=self.thinking_blocks or None,
            reasoning_items=self.reasoning_items or None,
        )


class _StreamFunction:
    def __init__(self, name: str, arguments: str, thought_signature: Optional[str] = None):
        self.name = name
        self.arguments = arguments
        if thought_signature is not None:
            self.thought_signature = thought_signature


class _StreamToolCall:
    def __init__(self, id: str, function: _StreamFunction):
        self.id = id
        self.type = "function"
        self.function = function


class _StreamMessage:
    def __init__(
        self,
        content,
        tool_calls,
        reasoning_content: Optional[str] = None,
        thinking_blocks: Optional[List[Dict[str, Any]]] = None,
        reasoning_items: Optional[List[Dict[str, Any]]] = None,
    ):
        self.content = content
        self.tool_calls = tool_calls
        self.role = "assistant"
        # Mirrors the non-streaming `message.reasoning_content` attribute so
        # chat_loop / context_manager / sanitize all see thinking-model output
        # the same way regardless of streaming mode.
        self.reasoning_content = reasoning_content
        # Set only when there is something to carry, like ``thought_signature``
        # above: a Chat Completions response must not grow an attribute.
        if thinking_blocks:
            self.anthropic_thinking_blocks = thinking_blocks
        if reasoning_items:
            self.openai_reasoning_items = reasoning_items


class _StreamChoice:
    def __init__(self, message: _StreamMessage, finish_reason: str):
        self.message = message
        self.finish_reason = finish_reason


class _StreamResponse:
    """Duck-type replacement for ChatCompletion returned by the streaming path."""

    def __init__(
        self,
        model: str,
        content: Optional[str],
        tool_calls_data: Dict[int, Dict[str, str]],
        finish_reason: str,
        finish_reason_reported: bool,
        response_model_reported: bool,
        usage: Any = None,
        reasoning_content: Optional[str] = None,
        thinking_blocks: Optional[List[Dict[str, Any]]] = None,
        reasoning_items: Optional[List[Dict[str, Any]]] = None,
    ):
        self.model = model
        self.usage = usage  # populated when provider supports stream_options include_usage
        # False when the stream ended without the provider ever sending a
        # ``finish_reason`` — ``choices[0].finish_reason`` is then the "stop"
        # fallback rather than something the provider said. A real
        # ``ChatCompletion`` has no such attribute, so readers use
        # ``getattr(response, "finish_reason_reported", True)``; on that path
        # the same condition shows up as a falsy ``finish_reason``.
        #
        # Required, deliberately: a default would have to be ``True`` to match
        # the getattr fallback, and a second construction site that forgot the
        # kwarg would then assert the provider reported a stop reason for a
        # stream that never did — failing open, silently, with no test able to
        # catch it. ``build()`` is the only caller today; keep it that way or
        # pass the value.
        self.finish_reason_reported = finish_reason_reported
        # False when ``model`` is the configured model, because the provider
        # named none. Required for the reason given above. Read it with
        # :func:`served_model`, which also handles a real ``ChatCompletion``.
        self.response_model_reported = response_model_reported

        tool_calls = None
        if tool_calls_data:
            tool_calls = [
                _StreamToolCall(
                    id=tool_calls_data[idx]["id"],
                    function=_StreamFunction(
                        name=tool_calls_data[idx]["name"],
                        arguments=tool_calls_data[idx]["arguments"],
                        thought_signature=tool_calls_data[idx].get("thought_signature"),
                    ),
                )
                for idx in sorted(tool_calls_data)
            ]

        message = _StreamMessage(
            content=content,
            tool_calls=tool_calls,
            reasoning_content=reasoning_content,
            thinking_blocks=thinking_blocks,
            reasoning_items=reasoning_items,
        )
        self.choices = [_StreamChoice(message=message, finish_reason=finish_reason)]


def served_model(response: Any) -> Optional[str]:
    """The model the provider named for ``response``, or ``None`` if it named none.

    A built response says so in ``response_model_reported``, since its
    ``model`` falls back to the configured one. A response without that flag
    (a real ``ChatCompletion``, or a host's ``llm_client=``) counts its
    ``model`` only when it is a non-empty string. The flag must be a real
    ``bool``: a mock answers any attribute.
    """
    model = getattr(response, "model", None)
    reported = getattr(response, "response_model_reported", None)
    if isinstance(reported, bool) and not reported:
        return None
    return model if isinstance(model, str) and model else None
