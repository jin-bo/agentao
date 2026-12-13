"""What each wire hands its SDK as ``base_url``, and the canonical form of a ``base_url``.

Stdlib only. Two readers must agree on how a wire treats its configured
``base_url``: the adapter that builds the SDK client, and anything that keys
state on the endpoint (``docs/design/mcp-tool-schema-compat.md`` D3). Both
call :func:`sdk_base_url`, so they cannot drift.

:func:`canonical_base_url` gives one spelling per request target, and none
when the configured string cannot be reduced to one safely: user info, a query,
a fragment, or an empty path segment. It never drops anything the SDK would
still send, because two configurations that differ there reach different
targets (``…/v1?tenant=A`` is not trimmed by the adapter; the SDKs keep a
doubled slash).
"""

from __future__ import annotations

from typing import Optional, Tuple
from urllib.parse import urlsplit

from ._api_format import ANTHROPIC_MESSAGES

_DEFAULT_PORTS = {"http": 80, "https": 443}


def anthropic_sdk_base_url(base_url: Optional[str]) -> Tuple[Optional[str], bool]:
    """``(the base URL the Anthropic SDK gets, whether a trailing /v1 was dropped)``.

    The SDK posts to ``<base_url>/v1/messages``. A base URL carried over from
    an OpenAI-compatible endpoint ends in ``/v1`` and would 404 as
    ``/v1/v1/messages``. ``None`` stays ``None``: the SDK takes it to mean its
    default.
    """
    if not isinstance(base_url, str):
        return None, False
    trimmed = base_url.rstrip("/")
    if trimmed.endswith("/v1"):
        return trimmed[: -len("/v1")], True
    return trimmed, False


def sdk_base_url(api_format: str, base_url: Optional[str]) -> Optional[str]:
    """The base URL the wire's SDK client is built with. Only Messages trims it."""
    if api_format == ANTHROPIC_MESSAGES:
        return anthropic_sdk_base_url(base_url)[0]
    return base_url


def canonical_base_url(api_format: str, base_url: Optional[str]) -> Optional[str]:
    """One spelling per request target, or ``None`` when there is no safe one.

    The wire's own trimming first (:func:`sdk_base_url`), on the configured
    string as is; then scheme and host in lowercase, the default port dropped,
    and **one** trailing ``/`` dropped. ``None`` for user info, a query or a
    fragment (even an empty ``?`` or ``#``), an empty path segment, or a URL
    that does not parse.
    """
    if not isinstance(base_url, str) or "?" in base_url or "#" in base_url:
        return None
    try:
        if urlsplit(base_url).netloc.count("@"):
            return None
        sent = sdk_base_url(api_format, base_url)
        if sent is None:
            return None
        parts = urlsplit(sent)
        scheme = parts.scheme.lower()
        host = parts.hostname or ""
        port = parts.port
    except ValueError:
        return None
    if not scheme or not host:
        return None
    path = parts.path
    if "//" in path:
        return None
    if path.endswith("/"):
        path = path[:-1]
    if ":" in host:
        host = f"[{host}]"
    shown_port = f":{port}" if port is not None and port != _DEFAULT_PORTS.get(scheme) else ""
    return f"{scheme}://{host}{shown_port}{path}"
