"""HTTP-level retry policy for ``LLMClient``.

Owns the policy end-to-end: a fixed retryable-status allowlist,
``Retry-After`` honored when present, otherwise jittered exponential
backoff with a per-step ceiling. Retries are bounded by **count**, as
codex's are: the worst case is four waits of at most
:data:`MAX_BACKOFF_SECONDS` each, plus the attempts themselves.

There was a 60 s wall-clock budget until 0.5.4, and it was measured from
before the first attempt — so it charged the failed request's own
duration to the retries. A request that hung until the SDK's read timeout
had spent the budget by the time it failed, and was never retried, which
is precisely the network failure a retry is for.

Constants live here but are also re-exported from
:mod:`agentao.llm.client` so that ``monkeypatch.setattr(client_mod,
"MAX_RETRY_ATTEMPTS", 2)`` updates the binding the chat-loop
actually reads (Python ``LOAD_GLOBAL`` resolves free variables against
the function's owning module). Tests patch via ``client_mod``; do not
break that contract by moving the reads into this module.
"""

from __future__ import annotations

import importlib
import random
import re
import time
from typing import Any, Iterable, Optional, Tuple


# OpenAI SDK's built-in retry is disabled (max_retries=0) so this layer owns
# the policy end-to-end. Two layers of retry would otherwise compound (SDK
# default is 2) and ignore Retry-After the way our caller expects.
#
# 520 and 524 are Cloudflare's, sent when a provider sits behind it: an unknown
# error from the origin, and an origin that took too long to answer. Both are
# usually brief. 525 (the TLS handshake with the origin failed) is left out on
# purpose: it can also be a lasting origin TLS misconfiguration, which every
# retry would only wait out (pi-mono retries it, fb62c069b).
RETRYABLE_STATUS_CODES = frozenset({408, 409, 425, 429, 500, 502, 503, 504, 520, 524, 529})
MAX_RETRY_ATTEMPTS = 5            # total attempts including the first (≤ 4 retries)
# 7.5 → 15 → 30 → 60: the fourth and last retry waits the full ceiling, so
# the four waits span ~2 minutes (~112 s before jitter) — long enough to ride
# out a gateway restart or a network switch, at the cost of 7.5 s before even
# the first retry of a momentary blip.
BASE_BACKOFF_SECONDS = 7.5        # 7.5 * 2^attempt
MAX_BACKOFF_SECONDS = 60.0        # per-step ceiling, Retry-After included
JITTER_FRACTION = 0.3             # uniform(0, base * 0.3) added on top of base

# A 429 that waiting cannot clear: the account is out of quota, credit or
# spend allowance, so every retry is one more request that fails the same way.
# These are OpenAI's error codes, matched exactly, as codex does (#44492); a
# provider that says the same thing some other way is still retried. That is
# the safe side to miss on — an unrecognised code costs the backoff it always
# did, while a wrong match would end a turn on a rate limit it could have
# waited out.
QUOTA_EXHAUSTED_CODES = frozenset({
    "insufficient_quota",
    "credit_balance_exhausted",
    "organization_spend_limit_exceeded",
    "project_spend_limit_exceeded",
    "organization_usage_limit_exceeded",
})



class StreamEndedEarlyError(Exception):
    """A stream that closed before the event its protocol ends every stream with.

    Raised by the wires whose terminal event is mandatory — Anthropic's
    ``message_delta`` with a ``stop_reason``, the Responses API's
    ``response.completed`` / ``.incomplete`` — and only when nothing reached
    the host and the turn was not cancelled. The connection was dropped
    (usually a proxy or gateway closing an idle SSE body) cleanly enough that
    no transport exception says so, and what was accumulated is a fragment:
    an empty answer, or a tool call whose arguments stop mid-JSON. codex
    retries the same condition ("stream closed before response.completed").

    Chat Completions does not raise it: there the field is optional in
    practice, and a missing ``finish_reason`` stays a reported flag.
    """


def _is_dropped_connection(exc: BaseException) -> bool:
    """True for a transport failure raised while a response body is read.

    Before the response arrives, both SDKs wrap an ``httpx`` failure as their
    own ``APIConnectionError`` / ``APITimeoutError``. Once they have handed
    back a stream they do not: ``openai`` 2.x (over ``httpx``) and
    ``anthropic`` (over ``httpx2``) let the raw exception out of the
    iterator — ``RemoteProtocolError: peer closed connection without sending
    complete message body`` is the common one. Measured on openai 2.24.0 /
    anthropic with ``MockTransport``; openai 3.x wraps it instead, which the
    SDK branch already reads.

    The same three families either way — timeouts, network errors, and the
    server breaking the protocol. ``LocalProtocolError``, ``ProxyError`` and
    ``UnsupportedProtocol`` are left out: each says the request or the
    configuration is wrong, and sending it again fails the same way.
    """
    for module_name in ("httpx", "httpx2"):
        try:
            module = importlib.import_module(module_name)
        except ImportError:
            continue
        families = tuple(
            cls for cls in (
                getattr(module, "TimeoutException", None),
                getattr(module, "NetworkError", None),
                getattr(module, "RemoteProtocolError", None),
            ) if isinstance(cls, type)
        )
        if families and isinstance(exc, families):
            return True
    return False


# Phrases providers actually use when they reject ``stream=True``. We match
# against full phrases (not bare "stream"/"streaming") so that proxy errors
# whose messages contain words like "upstream" — common in 502/503 — don't
# accidentally trigger the non-streaming fallback and bypass the retry
# policy that would have honored ``Retry-After``.
_STREAMING_UNSUPPORTED_PHRASES = (
    "does not support streaming",
    "does not support stream",
    "streaming is not supported",
    "stream is not supported",
    "streaming not supported",
    "stream not supported",
    "stream=true is not supported",
    "stream=true not supported",
    "streaming mode is not supported",
)


def _classify_retry(exc: BaseException) -> Tuple[bool, Optional[int], Optional[str]]:
    """Decide whether ``exc`` is worth retrying.

    Returns ``(retryable, status_code, retry_after_header)``. Network-level
    failures (``APIConnectionError`` / ``APITimeoutError``, and a raw
    transport error or a truncated stream while the body is read —
    :func:`_is_dropped_connection`, :class:`StreamEndedEarlyError`) are
    retryable with no status. ``APIStatusError`` is retryable only when its status is
    in :data:`RETRYABLE_STATUS_CODES`, and a 429 only when it is not a
    quota error (:func:`_is_quota_exhausted`). Anything else (auth,
    validation, non-OpenAI exceptions) is not retryable so the caller
    raises it.
    """
    try:
        from openai import (
            APIConnectionError,
            APIStatusError,
            APITimeoutError,
            RateLimitError,
        )
    except ImportError:
        return (False, None, None)

    if isinstance(exc, RateLimitError):
        if _is_quota_exhausted(exc):
            return (False, 429, None)
        retry_after = None
        if getattr(exc, "response", None) is not None:
            retry_after = exc.response.headers.get("retry-after")
        return (True, 429, retry_after)

    if isinstance(exc, APIStatusError):
        status = getattr(exc, "status_code", None)
        if status in RETRYABLE_STATUS_CODES:
            retry_after = None
            if getattr(exc, "response", None) is not None:
                retry_after = exc.response.headers.get("retry-after")
            return (True, status, retry_after)
        return (False, status, None)

    if isinstance(exc, (APITimeoutError, APIConnectionError)):
        return (True, None, None)

    if isinstance(exc, StreamEndedEarlyError) or _is_dropped_connection(exc):
        return (True, None, None)

    return (False, None, None)


def api_error_text(exc: BaseException) -> str:
    """An API error's text for the classifiers: ``str(exc)`` and its error body.

    openai 3.38 shortened ``str()`` of an ``APIStatusError`` from
    ``Error code: 400 - {<the whole error JSON>}`` to the message alone.
    The JSON is where a gateway names the field it refused (``'param':
    'include'``, a pydantic ``'loc'``) or puts the only overflow signal
    (``'code': 'context_length_exceeded'``), so a classifier that read
    ``str(exc)`` went blind to them. The SDK still keeps the body on
    ``exc.body``. Its ``repr`` is appended unless the text already holds it
    (openai before 3.38, the anthropic SDK), in the same Python-literal
    spelling the old text had, so one pattern reads both.

    Only a ``dict`` or ``list`` body counts: an object that merely answers
    ``body`` (a ``MagicMock``) adds nothing. For display, keep ``str(exc)``.
    """
    text = str(exc)
    body = getattr(exc, "body", None)
    if isinstance(body, (dict, list)):
        shown = repr(body)
        if shown not in text:
            text = f"{text} {shown}"
    return text


def _is_quota_exhausted(exc: BaseException) -> bool:
    """True when a 429 says the account is out of quota, not rate-limited.

    The SDK lifts ``code`` and ``type`` off the response's ``error`` object
    (both 2.x and 3.x). Each is checked to be a string before it is
    compared, so an error object that merely answers the attribute is not
    read as a quota error.
    """
    code = getattr(exc, "code", None)
    if isinstance(code, str) and code in QUOTA_EXHAUSTED_CODES:
        return True
    error_type = getattr(exc, "type", None)
    return isinstance(error_type, str) and error_type == "insufficient_quota"


def _parse_retry_after(header: Optional[str]) -> Optional[float]:
    """Parse a ``Retry-After`` header (seconds or HTTP-date) into seconds."""
    if not header:
        return None
    try:
        return max(0.0, float(header))
    except (TypeError, ValueError):
        pass
    try:
        from datetime import datetime, timezone
        from email.utils import parsedate_to_datetime
        target = parsedate_to_datetime(header)
        if target.tzinfo is None:
            target = target.replace(tzinfo=timezone.utc)
        # A date already past means "retry now", the same as ``0``; dropping
        # it fell back to the ~9.5 s local backoff instead.
        return max(0.0, (target - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError):
        pass
    return None


def _is_streaming_unsupported(err_str: str) -> bool:
    """True when an error message explicitly says streaming is unsupported."""
    return any(phrase in err_str for phrase in _STREAMING_UNSUPPORTED_PHRASES)


def _is_temperature_unsupported(err_str: str) -> bool:
    """True when an error says the model rejects the ``temperature`` param.

    Reasoning models (o1/o3/gpt-5, …) return messages like
    ``Unsupported value: 'temperature' does not support 0.2 with this model``,
    ``'temperature' is not supported with this model``, or
    ``temperature is deprecated for this model``. Require the param name *and*
    a rejection indicator so a generic 400 that merely mentions temperature
    does not trip the fix-up.
    """
    s = err_str.lower()
    if "temperature" not in s:
        return False
    return (
        "does not support" in s
        or "not supported" in s
        or "unsupported" in s
        or "deprecated" in s
    )


def _is_image_unsupported(err_str: str) -> bool:
    """True when an error says the model rejects image / vision input."""
    s = err_str.lower()
    provider_multimodal_rejections = (
        "unexpected item type in content" in s
        or ("unknown variant image_url" in s and "expected text" in s)
    )
    if provider_multimodal_rejections:
        return True
    image_mentioned = (
        "image_url" in s
        or "image input" in s
        or "image inputs" in s
        or "images" in s
        or "vision" in s
        or "multimodal" in s
    )
    if not image_mentioned:
        return False
    return (
        "does not support" in s
        or "do not support" in s
        or "not supported" in s
        or "unsupported" in s
        or "only supported" in s
        or "invalid content type" in s
    )


#: "image" / "images" as a word of its own. Not inside an identifier, so an
#: unrelated 400 that echoes a tool named ``mcp_figma_get_image`` or a field
#: ``image_url`` does not read as a refused image. Every one of the 17
#: measured rejections says "image" as a standalone word. Nor the ``image``
#: of a ``data:image/...`` URL a validating proxy echoes back in an
#: unrelated 400: that names the request's payload, not a refusal of it.
_IMAGE_WORD = re.compile(r"(?<![\w:-])images?(?![\w-])", re.IGNORECASE)

#: Wording of a tool-definition error. A 400 about a tool whose schema has a
#: parameter called ``image`` ("…input_schema.properties.image…", "'image' is
#: a required property") says "image" as a word but is not about the user's
#: picture. None of the 17 measured image rejections uses any of these words.
_TOOL_SCHEMA_WORDS = re.compile(
    r"input_schema|\btools?\b|\bfunction\b|\bproperties\b|\bparameters\b",
    re.IGNORECASE,
)

#: Statuses a provider answers a bad *input* with. Never 401/403 (auth),
#: 404 (model), 429 (rate) or 5xx: an image is not why those failed, and
#: :func:`_is_image_rejection` must not rewrite history over them.
IMAGE_REJECTION_STATUS_CODES = frozenset({400, 413, 422})


def _is_input_rejection_status(exc: BaseException) -> bool:
    """True when ``exc`` carries a 400/413/422 status, as a real ``int``."""
    status = getattr(exc, "status_code", None)
    return (
        isinstance(status, int)
        and not isinstance(status, bool)
        and status in IMAGE_REJECTION_STATUS_CODES
    )


def _is_tool_schema_error(text: str) -> bool:
    """True when error text reads as a tool-definition error, not an image one."""
    return _TOOL_SCHEMA_WORDS.search(text) is not None


#: One word of text, for the echo check: letters and digits, so an
#: ``_IMAGE_WORD`` match is always exactly one of these.
_ECHO_TOKEN = re.compile(r"[^\W_]+")

#: The fewest words an echo run may have. A run that also covers a whole
#: line of the sent text may be this short ("describe this image"); otherwise it must
#: reach :data:`_ECHO_LONG_RUN`. A three-word overlap alone is not an echo:
#: a user asking "why did it say could not process image?" carries every
#: word of Anthropic's own refusal, and reading the next real refusal as an
#: echo of it would leave the image in history for good.
_ECHO_MIN_RUN = 3
_ECHO_LONG_RUN = 5


def _tokens(text: str) -> list:
    return [m.group().lower() for m in _ECHO_TOKEN.finditer(text)]


def _echo_run(error: list, index: int, sent: list) -> bool:
    """True when a run of ``error`` words around ``index`` is an echo of ``sent``.

    The run is the longest stretch of words, through ``error[index]``, that
    ``sent`` carries in the same order. It counts when it is at least
    :data:`_ECHO_MIN_RUN` words and either covers all of ``sent`` (one line of
    a sent text, so a prepended ``<system-reminder>`` line does not lengthen
    it) or reaches :data:`_ECHO_LONG_RUN`.
    """
    for j, word in enumerate(sent):
        if word != error[index]:
            continue
        left = 0
        while (index - left - 1 >= 0 and j - left - 1 >= 0
               and error[index - left - 1] == sent[j - left - 1]):
            left += 1
        right = 0
        while (index + right + 1 < len(error) and j + right + 1 < len(sent)
               and error[index + right + 1] == sent[j + right + 1]):
            right += 1
        run = left + right + 1
        if run >= _ECHO_MIN_RUN and (run == len(sent) or run >= _ECHO_LONG_RUN):
            return True
    return False


def _echoes_sent_text(text: str, sent_texts: Iterable[str]) -> bool:
    """True when every "image" in ``text`` sits in words the request sent.

    A gateway or validating proxy may echo part of the request in an
    unrelated 400, the user's own words included ("…{content: 'please
    describe this image'}", #486). Such an "image" is explained when the run
    of words around it is an echo of a text the request carried
    (:func:`_echo_run`). One unexplained "image" (the provider's own "could
    not process image") keeps the error an image rejection.
    """
    sent = [
        _tokens(line)
        for t in sent_texts if isinstance(t, str)
        for line in t.splitlines()
    ]
    sent = [s for s in sent if s]
    if not sent:
        return False
    starts = {m.start(): i for i, m in enumerate(_ECHO_TOKEN.finditer(text))}
    error = _tokens(text)
    for match in _IMAGE_WORD.finditer(text):
        index = starts.get(match.start())
        if index is None:  # not on a word boundary: nothing explains it
            return False
        if not any(_echo_run(error, index, s) for s in sent):
            return False
    return True


def _is_image_rejection(exc: BaseException, sent_texts: Iterable[str] = ()) -> bool:
    """True when a provider refused a request because of an image in it.

    A heuristic, measured against real rejections (#480): of 17 image
    failures across Anthropic, OpenAI (both wires), Gemini and Qwen, all were
    400s and every body mentions "image"; only OpenAI Chat Completions also
    sends an image-specific ``code``, so the body is what carries the signal.
    An unrelated 400 from the same probe (``max_tokens``) does not mention
    one. The caller also requires the request to have carried an image.

    The status is read off the SDK exception and type-checked: an object that
    merely answers ``status_code`` (a ``MagicMock``) is not a 400.

    ``sent_texts`` is the text the request carried. An error whose every
    "image" is an echo of it is not a rejection (:func:`_echoes_sent_text`).
    """
    if not _is_input_rejection_status(exc):
        return False
    text = api_error_text(exc)
    return (
        _IMAGE_WORD.search(text) is not None
        and not _is_tool_schema_error(text)
        and not _echoes_sent_text(text, sent_texts)
    )


def _compute_backoff_delay(attempt: int, retry_after_header: Optional[str] = None) -> float:
    """Compute the next sleep duration. Honors ``Retry-After`` when present."""
    parsed = _parse_retry_after(retry_after_header)
    if parsed is not None:
        return min(parsed, MAX_BACKOFF_SECONDS)
    base = min(BASE_BACKOFF_SECONDS * (2 ** attempt), MAX_BACKOFF_SECONDS)
    jitter = base * JITTER_FRACTION * random.random()
    return min(base + jitter, MAX_BACKOFF_SECONDS)


def _interruptible_sleep(delay: float, cancellation_token: Optional[Any] = None) -> bool:
    """Sleep up to ``delay`` seconds; return False if cancelled mid-sleep.

    Polls ``cancellation_token.is_cancelled`` every 100ms so that a Ctrl+C
    or ACP cancel during a long ``Retry-After`` window doesn't strand the
    user. With no token this is a plain ``time.sleep``.

    The token is read **before** the deadline on every pass, including the
    first: a ``False`` here is what stops the caller sending another request,
    so a zero delay (``Retry-After: 0``) and a cancel landing in the last
    slice must both still report it. Checking the deadline first let either
    one through as ``True``, and the retry loop went on to re-send a request
    the user had already cancelled.
    """
    if cancellation_token is None:
        if delay > 0:
            time.sleep(delay)
        return True
    deadline = time.monotonic() + delay
    while True:
        if getattr(cancellation_token, "is_cancelled", False):
            return False
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return True
        time.sleep(min(0.1, remaining))


def _mark_streamed(exc: BaseException, value: bool) -> None:
    """Tag ``exc`` with ``.streamed`` for ``runtime/llm_call.py`` to read.

    Best-effort: SDK exception classes that pin ``__slots__`` will raise on
    assignment, in which case the host falls back to counting ``LLM_TEXT``
    events. Mirrors the same defensive pattern used in
    ``runtime/tool_planning.py`` for foreign-object mutation.
    """
    try:
        exc.streamed = value  # type: ignore[attr-defined]
    except (AttributeError, TypeError):
        pass
