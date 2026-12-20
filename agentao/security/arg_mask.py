"""Hiding secrets in a command line someone else wrote: the masking rules
of ``/mcp verbose`` and the project-trust preview, kept in one place.

A heuristic, not a guarantee: a bare token as a positional arg is still
shown. Stdlib-only, so the light CLI (``agentao trust``) can import it.
"""

from __future__ import annotations

import re
from typing import List
from urllib.parse import urlsplit, urlunsplit

MASK = "*****"

#: A flag whose next arg is a secret: ``--token X``, ``--api-key X``, ``-H X``.
_SECRET_FLAG_RE = re.compile(
    r"^-{1,2}(?:[\w-]*(?:token|key|secret|passw(?:or)?d|auth|credential|bearer|"
    r"cookie|session|header)[\w-]*|(?-i:H))$",
    re.IGNORECASE,
)
#: A value that only names a variable, which the file shows anyway.
_VAR_ONLY_RE = re.compile(r"^\$(?:\{\w+\}|\w+)$")
#: Any ``scheme://`` arg: ``https://…`` and a DSN such as
#: ``postgresql://user:pass@host/db`` alike, redacted like a server URL.
_URL_ARG_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://")
#: ``Bearer <token>`` / ``Basic <token>`` inside an arg.
_AUTH_SCHEME_RE = re.compile(r"(?i)\b(bearer|basic)(\s+)(?!\$(?:\{\w+\}|\w+)(?:\s|$))\S+")


def redact_url(url: str) -> str:
    """``scheme://host[:port]`` of ``url``, saying which other parts were hidden.

    The path is hidden too, not only userinfo, query and fragment: some
    services put the key in the path (``/mcp/sk-…/sse``).
    """
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return "(unparsable URL)"
    host = parts.hostname or ""
    if ":" in host:  # IPv6 literal
        host = f"[{host}]"
    netloc = f"{host}:{port}" if port else host
    redacted = urlunsplit((parts.scheme, netloc, "", "", ""))
    hidden = []
    if parts.path not in ("", "/"):
        redacted += "/…"
        hidden.append("path")
    if parts.query:
        hidden.append("query")
    if parts.fragment:
        hidden.append("fragment")
    if parts.username or parts.password:
        hidden.append("credentials")
    if hidden:
        redacted += f" ({', '.join(hidden)} hidden)"
    return redacted


def mask_args(args: List[str]) -> List[str]:
    """``args`` with the values that look like secrets replaced by ``*****``.

    A heuristic: see the module docstring for what it covers and what it
    does not.
    """
    out: List[str] = []
    mask_next = False
    for arg in args:
        if mask_next:
            mask_next = False
            out.append(arg if _VAR_ONLY_RE.match(arg) else MASK)
            continue
        if _URL_ARG_RE.match(arg):
            out.append(redact_url(arg))
            continue
        if _AUTH_SCHEME_RE.search(arg):
            # Before the ``=`` split: a base64 credential ends in ``=``
            # padding, and the split would show it as the key.
            out.append(_AUTH_SCHEME_RE.sub(lambda m: f"{m.group(1)}{m.group(2)}{MASK}", arg))
            continue
        if "=" in arg:
            key, value = arg.split("=", 1)
            out.append(arg if _VAR_ONLY_RE.match(value) else f"{key}={MASK}")
            continue
        if _SECRET_FLAG_RE.match(arg):
            mask_next = True
        out.append(arg)
    return out


__all__ = ["MASK", "mask_args", "redact_url"]
