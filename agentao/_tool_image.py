"""The internal carrier for an image an MCP tool returned (docs/design/tool-result-media.md).

Private on purpose: only in-repo code builds a :class:`_ToolImage`, and nothing
here is exported. The public ``Tool.execute() -> str`` contract is unchanged
(Q8).

The image never enters history. It rides from the executor to the chat loop's
``_send`` and is attached to the **request copy** of exactly one send (Q3):
:func:`attach_tool_image` copies on write, so ``agent.messages`` keeps the text
result only.

This module also holds the error-text rules for a send that carried a tool
image (Q3, Q7): such a failure lets only the HTTP status and the local exception
class leave the runtime (:func:`safe_error_label`), and the wording tests the
fallback and the latch read.

Stdlib-only: ``agentao.llm`` imports it.
"""

from __future__ import annotations

import base64
import contextvars
import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional


@dataclass(frozen=True)
class _ToolImage:
    """One image that passed the MCP entry checks (Q4): sniffed MIME, bytes, hash."""

    mime: str
    data: bytes = field(repr=False)
    sha256: str

    def data_url(self) -> str:
        return f"data:{self.mime};base64,{base64.b64encode(self.data).decode('ascii')}"


@dataclass
class _PendingToolImage:
    """The image waiting for the next model request, and where it goes.

    ``attached`` is written back by ``run_llm_call``: whether the send really
    carried it (a compaction may have removed the target tool message).
    """

    tool_call_id: str
    image: _ToolImage
    attached: bool = False


def attach_tool_image(
    messages: List[Dict[str, Any]], tool_call_id: str, image: _ToolImage,
) -> Optional[List[Dict[str, Any]]]:
    """A copy of ``messages`` whose tool result for ``tool_call_id`` carries ``image``.

    Copy on write: only the list and that one message are new objects. Returns
    ``None`` when no ``role: "tool"`` message with a text result answers the
    call (a compaction removed it): no target, no image (Q3).
    """
    for index in range(len(messages) - 1, -1, -1):
        message = messages[index]
        if not isinstance(message, dict) or message.get("role") != "tool":
            continue
        if message.get("tool_call_id") != tool_call_id:
            continue
        text = message.get("content")
        if not isinstance(text, str):
            return None
        copy = dict(message)
        copy["content"] = [
            {"type": "text", "text": text},
            {"type": "image_url", "image_url": {"url": image.data_url()}},
        ]
        out = list(messages)
        out[index] = copy
        return out
    return None


#: Set while ``LLMClient`` serves a request that carries a tool image, so its
#: logs of every attempt of that request hold only the status and exception
#: class (Q3, "two levels of sending"). A ``ContextVar``, not an argument: a
#: host's ``llm_client=`` with a closed ``chat_stream`` signature must keep
#: working, and the client logs on the caller's thread.
REQUEST_CARRIES_TOOL_IMAGE: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "agentao_request_carries_tool_image", default=False,
)


def status_of(exc: BaseException) -> Optional[int]:
    status = getattr(exc, "status_code", None)
    if isinstance(status, int) and not isinstance(status, bool):
        return status
    return None


_PROVIDER_PACKAGES = ("openai", "anthropic", "httpx", "httpcore")
_WIRE_MODULES = ("agentao.llm._openai_responses", "agentao.llm._anthropic_messages",
                 "agentao.llm._retry",  # StreamEndedEarlyError, raised by the wire adapters
                 "agentao.llm._openai_completions")


def _from_provider(module: str) -> bool:
    return module in _WIRE_MODULES or any(
        module == pkg or module.startswith(pkg + ".") for pkg in _PROVIDER_PACKAGES
    )


def is_provider_error(exc: BaseException) -> bool:
    """``exc`` came from the endpoint or the wire, not from a local bug.

    A status code, or a class from the SDKs, the HTTP stack or agentao's own
    wire adapters (``ResponsesStreamError``). Only these go through the
    tool-image fallback. A local error (a ``KeyError``) gets no fallback; on a
    send that carried a tool image it still leaves only as its class, because
    its text may echo the request (Q3).
    """
    if status_of(exc) is not None:
        return True
    return any(
        _from_provider(getattr(cls, "__module__", "") or "")
        for cls in type(exc).__mro__
        if cls not in (BaseException, Exception)
    )


def safe_error_label(exc: BaseException) -> str:
    """The only error text a failed send with a tool image may let out (Q3).

    The HTTP status and the local exception class, e.g. ``400 BadRequestError``
    or ``ResponsesStreamError``. Never the provider's message, code or type:
    each can echo the image's bytes.
    """
    status = status_of(exc)
    name = type(exc).__name__
    return f"{status} {name}" if status is not None else name


class ToolImageSendError(Exception):
    """A failed send that carried a tool image, as far as it may be told.

    Replaces the provider's exception wherever the runtime would log, emit,
    return or store its text. Keeps ``status_code`` and the progress marks so
    the classifiers downstream read the same numbers.
    """

    def __init__(self, original: BaseException) -> None:
        super().__init__(safe_error_label(original))
        status = status_of(original)
        if status is not None:
            self.status_code = status
        self.streamed = bool(getattr(original, "streamed", False))
        self.reasoning_shown = bool(getattr(original, "reasoning_shown", False))


# --- wording the fallback and the latch read (Q7) ---------------------------

#: The error says this position does not take an image *part type* — evidence
#: about the endpoint, not about one image (latch condition 2).
_TYPE_REJECTION = re.compile(
    r"invalid content (?:part )?type"
    r"|unexpected (?:item|content|part) type"
    r"|unsupported content (?:part )?type"
    r"|\b(?:image_url|input_image|image)\b[^.\n]{0,40}?\bnot (?:supported|allowed|accepted|permitted)\b"
    r"|\b(?:does not|doesn't|cannot|can't) (?:support|accept)\b[^.\n]{0,30}?"
    r"\b(?:image_url|input_image|image (?:parts?|content|inputs?)|images in tool)"
    r"|\bonly supports? text\b"
    # OpenAI Chat Completions, for an image outside a user message.
    r"|\bonly allowed for messages with role\b",
    re.IGNORECASE,
)

#: The error names something about the image itself — a single-image limit,
#: never evidence that the endpoint refuses images (latch condition 3).
_IMAGE_PROPERTY = re.compile(
    r"\b(?:webp|gif|png|jpe?g|alpha|transparen\w*|dimensions?|pixels?|bytes?|"
    r"resolution|too (?:large|big|small)|exceeds?|invalid image|image data|"
    r"decod\w*|corrupt\w*|malformed|size)\b",
    re.IGNORECASE,
)

#: A request-body byte limit, as ``context_manager`` reads it in an HTTP 400.
#: For an in-stream error it drives only the image-free resend (Q7).
_BYTE_LIMIT = re.compile(r"decoded body exceeds \d+ bytes", re.IGNORECASE)


def says_type_rejected(text: str) -> bool:
    # The echoed request (our note line, ``data:`` URLs) is stripped first, as
    # in :func:`names_image_property`: it is not the endpoint speaking, and
    # this reading can set the latch.
    return _TYPE_REJECTION.search(_without_echo(text)) is not None


#: Agentao's own note line, which an endpoint may echo back with the request:
#: its ``512 bytes`` is not the provider saying anything about the image.
_OWN_NOTE_LINE = re.compile(r"\[image: [^\]\n]*\]")


def _without_echo(text: str) -> str:
    """``text`` less what echoes the request: our note line and ``data:`` URLs."""
    return _DATA_URL.sub(" ", _OWN_NOTE_LINE.sub(" ", text or ""))


def names_image_property(text: str) -> bool:
    # An echoed ``data:image/png;base64,…`` URL is the request, not the
    # provider naming a format: strip it with the note line, or a proxy that
    # quotes the refused part would never let the latch set.
    return _IMAGE_PROPERTY.search(_without_echo(text)) is not None


_MENTIONS_IMAGE = re.compile(r"\bimages?\b|image_url|input_image", re.IGNORECASE)


def mentions_image(text: str) -> bool:
    """The text is about an image at all: property wording alone (``bytes``,
    ``size``) also turns up in a dropped connection's message.

    The echoed request (our note line, a ``data:image/…`` URL) is stripped
    first, as in :func:`names_image_property`: an echo alone always says
    "image", and would let property wording alone count again.
    """
    return _MENTIONS_IMAGE.search(_without_echo(text)) is not None


def states_byte_limit(text: str) -> bool:
    return _BYTE_LIMIT.search(text or "") is not None


# --- echoed image data in error text and logs (Q3) --------------------------

OMITTED = "[inline image data omitted]"

_B64_RUN = re.compile(r"[A-Za-z0-9+/]{16,}={0,2}")
#: One base64 character, or a ``/`` that a JSON encoder escaped as ``\/``: an
#: echo in escaped JSON (a JPEG's base64 opens ``\/9j\/``) must not slip past
#: the shapes below.
_B64_CHAR = r"(?:[A-Za-z0-9+/]|\\/)"
_SLASH = r"\\?/"
_IMAGE_MAGIC = rf"(?:iVBORw0KGgo|{_SLASH}9j{_SLASH}|R0lGOD|UklGR)"
_DATA_URL = re.compile(
    rf"data:[\w.+-]+{_SLASH}[\w.+-]+;base64,(?:{_B64_CHAR}|=)*", re.IGNORECASE,
)
#: A quoted ``data`` field whose value starts like an image (Anthropic's
#: ``source.data``). Other values, a long hex digest included, are kept.
_DATA_FIELD = re.compile(
    r"""(["']data["']\s*:\s*["'])"""
    rf"""{_IMAGE_MAGIC}{_B64_CHAR}*={{0,2}}"""
    r"""(["'])"""
)
#: A long base64 run that starts like an image (PNG, JPEG, GIF, WebP): a long
#: path or token of the same alphabet is not cut, so the log keeps it whole.
_LONG_B64_RUN = re.compile(rf"{_IMAGE_MAGIC}{_B64_CHAR}{{189,}}={{0,2}}")


def inline_image_b64(messages: Iterable[Any]) -> List[str]:
    """The base64 of every inline ``data:`` image in ``messages``."""
    found: List[str] = []
    for message in messages:
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, list):
            continue
        for part in content:
            if not isinstance(part, dict) or part.get("type") != "image_url":
                continue
            image_url = part.get("image_url")
            url = image_url.get("url") if isinstance(image_url, dict) else image_url
            if isinstance(url, str) and url.startswith("data:") and ";base64," in url:
                found.append(url.split(";base64,", 1)[1])
    return found


def scrub_by_value(text: str, b64s: List[str]) -> str:
    """Replace each base64 run of 16+ chars that is part of a sent image.

    Best effort, for requests **without** a tool image (user images): shorter
    fragments can remain (Q3).
    """
    if not text or not b64s:
        return text

    def _sub(match: "re.Match[str]") -> str:
        run = match.group(0).rstrip("=")
        if any(run in b64 for b64 in b64s):
            return OMITTED
        return match.group(0)

    return _B64_RUN.sub(_sub, text)


def scrub_by_pattern(text: str) -> str:
    """The log's safety net, with no request in scope: shapes only (Q3).

    Cut: a ``data:`` URL, a quoted ``data`` field whose value opens like an image, and a
    run of 200+ base64 characters that opens with an image's magic bytes.
    """
    if not text:
        return text
    text = _DATA_URL.sub(OMITTED, text)
    text = _DATA_FIELD.sub(lambda m: f"{m.group(1)}{OMITTED}{m.group(2)}", text)
    return _LONG_B64_RUN.sub(OMITTED, text)
