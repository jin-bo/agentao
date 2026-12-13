"""Ask an endpoint whether it accepts tool property names outside ``[A-Za-z0-9_.-]{1,64}``.

Phase A of ``docs/design/mcp-tool-schema-compat.md`` (§5). pi-mono saw
Anthropic refuse a whole request over one property named ``$vectorSearch``;
agentao reports such names (phase B) but excludes nothing until an endpoint is
shown to refuse them. This script is how it is shown, one endpoint, one model,
one kind of name at a time. Its table goes into §6 of the design doc.

**It spends money.** Without ``--yes`` it prints the plan and sends nothing.
Each group costs two to four tiny requests (``max_tokens`` 16).

Usage::

    # Endpoints come from the usual provider blocks ({P}_API_KEY, {P}_BASE_URL,
    # {P}_MODEL, {P}_API_FORMAT), read from the environment:
    set -a; . ./.env; set +a
    uv run python scripts/probe_tool_schema_compat.py --provider ANTHROPIC
    uv run python scripts/probe_tool_schema_compat.py --yes \\
        --provider ANTHROPIC --provider OPENAI:gpt-5.6 --provider OPENAI_RESPONSES

``--provider NAME[:MODEL]`` may repeat; ``:MODEL`` overrides ``{NAME}_MODEL``.
Nothing else from the environment is used: no ``LLM_EXTRA_BODY``, no
temperature, no prompt-cache marks, so the requests differ only in the name
under test.

**Paired groups.** Each group sends a control and a test request of the same
shape; only the property name differs. ``$`` and ``<`` are tried at the top
level and nested, so a rule can say whether depth matters; ``non_ascii``,
``too_long`` and ``empty`` are tried at the top level only, so they can never
back a rule (design §5, *Adopting a rule*).

**Request path.** Each request is built by the wire adapter (the real
translation) and sent with one ``adapter.send``: no ``LLMClient`` retry loop,
no ``repair_request``, and the SDKs' own retries are off (``max_retries=0``).
A retry or a repair would change what is measured.

**Outcomes**, in this order, first match wins:

1. ``inconclusive`` — the control failed, or a request hit a 429, a 5xx, a
   timeout or a network error, or an error that does not name the tested
   property and reads as a rate limit, quota, billing, credentials or a model
   that is not there (specific phrases, never single words: a schema refusal
   may say "not supported" too).
2. ``accepted`` — the control and the test request both succeeded.
3. ``rejected`` — the test request failed twice with the same 400 or 422, and
   both error texts name the tested property (for ``empty``: say a property
   name is empty). A substring test for the empty string would match anything.
4. ``inconclusive`` — anything else, including a schema-shaped error that does
   not name the property.

**What is printed.** The endpoint as ``scheme://host[:port]`` only; the full
``base_url`` never leaves the process. Error text: every URL in it cut to
``scheme://host[:port]`` (a gateway can echo ``base_url``, and the credential
scanner does not know arbitrary user info, paths or queries), then
``secret_scan.redact``, control characters dropped, the first 200 characters,
``|`` escaped for the table.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import logging
import os
import re
import sys
from dataclasses import dataclass, field
from importlib import metadata
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlsplit

#: (id, column header, category, test name, control name, nested)
GROUPS: List[Tuple[str, str, str, str, str, bool]] = [
    ("dollar_top", "`$` top", "other_char", "$vectorSearch", "vectorSearch", False),
    ("dollar_nested", "`$` nested", "other_char", "$vectorSearch", "vectorSearch", True),
    ("lt_top", "`<` top", "other_char", "StartTime<", "StartTime", False),
    ("lt_nested", "`<` nested", "other_char", "StartTime<", "StartTime", True),
    ("non_ascii", "non_ascii", "non_ascii", "查询", "query", False),
    ("too_long", "too_long", "too_long", "x" * 65, "x" * 64, False),
    ("empty", "empty", "empty", "", "q", False),
]

PROMPT = "Reply with OK"
MAX_TOKENS = 16
TOOL_NAME = "probe_lookup"
ERROR_CHARS = 200

ACCEPTED = "accepted"
REJECTED = "rejected"
INCONCLUSIVE = "inconclusive"

_LOGGER = logging.getLogger("probe_tool_schema_compat")
_LOGGER.addHandler(logging.NullHandler())
_LOGGER.propagate = False


# ── requests ────────────────────────────────────────────────────────────────


def tool_for(name: str, *, nested: bool) -> Dict[str, Any]:
    """One tool whose only (innermost) property is ``name``.

    Control and test share this shape exactly: a nested group wraps the
    property in an object property ``filter`` on both sides.
    """
    prop: Dict[str, Any] = {"type": "object", "properties": {name: {"type": "string"}}}
    params = {"type": "object", "properties": {"filter": prop}} if nested else prop
    return {"type": "function", "function": {
        "name": TOOL_NAME,
        "description": "Look something up. Not needed for this request.",
        "parameters": params,
    }}


@dataclass
class Attempt:
    """One request's result. ``text`` is the raw error text, never printed as is."""

    ok: bool
    status: Optional[int] = None
    kind: str = "ok"  # ok | http | timeout | network | other
    text: str = ""


Sender = Callable[[Dict[str, Any]], Attempt]


def attempt_from_exception(exc: BaseException) -> Attempt:
    """Map an SDK exception to an :class:`Attempt` without reading its class tree."""
    from agentao.llm._retry import api_error_text

    name = type(exc).__name__
    status = getattr(exc, "status_code", None)
    if not isinstance(status, int) or isinstance(status, bool):
        status = None
    if "Timeout" in name:
        kind = "timeout"
    elif "Connection" in name:
        kind = "network"
    elif status is not None:
        kind = "http"
    else:
        kind = "other"
    return Attempt(ok=False, status=status, kind=kind, text=api_error_text(exc))


def real_sender(*, api_key: str, base_url: str, model: str, api_format: str) -> Sender:
    """Send through the wire adapter once: no retry loop, no request repair."""
    from agentao.llm.client import LLMClient

    return sender_for(LLMClient(
        api_key=api_key, base_url=base_url, model=model, api_format=api_format,
        max_tokens=MAX_TOKENS, log_file=None, logger=_LOGGER,
    ))


def sender_for(client: Any) -> Sender:
    """A :data:`Sender` over an ``LLMClient``'s adapter (tests script its socket)."""
    messages = [{"role": "user", "content": PROMPT}]

    def send(tool: Dict[str, Any]) -> Attempt:
        try:
            client._adapter.prepare()
            kwargs = client._build_request_kwargs(
                messages, [tool], MAX_TOKENS, stream=False,
            )
            client._adapter.send(kwargs, client._adapter.new_accumulator(), None)
        except Exception as exc:  # every failure is data here
            return attempt_from_exception(exc)
        return Attempt(ok=True)

    return send


# ── classification ──────────────────────────────────────────────────────────

#: Phrases of errors that say nothing about the schema: rate limits, quota and
#: billing, credentials, a model that is not there. Specific phrases, not single
#: words: a schema refusal can say "not supported", "permission" or "credit" too
#: ("property '$x' is not supported for model 'gpt-x'"). Read only for an error
#: that does not name the tested property (:func:`_not_about_the_schema`).
_NOT_ABOUT_THE_SCHEMA = re.compile(
    r"rate.?limit|too many requests|quota|billing|credit balance"
    r"|insufficient[ _](funds|balance|credits?|quota)"
    r"|(invalid|incorrect|missing)[ _](x-)?api[ _-]?key|authentication[ _](error|failed)"
    r"|unauthori[sz]ed"
    r"|model_not_found|(model|deployment)\s+['\"`]?[\w./:@-]+['\"`]?\s+(was\s+)?"
    r"(not found|does not exist)"
    r"|(no such|unknown) model",
    re.IGNORECASE,
)
_EMPTY_NAME = re.compile(
    r"\b(empty|zero.length|non.empty|blank)\b.{0,40}\b(property|key|name|field)s?\b"
    r"|\b(property|key|name|field)s?\b.{0,40}\b(empty|zero.length|non.empty|blank)\b",
    re.IGNORECASE | re.DOTALL,
)
#: A structured path that ends in an empty segment: ``properties.`` at the end
#: of a dotted path, ``properties/`` before a quote or the end, ``['']``, ``[""]``.
_EMPTY_SEGMENT = re.compile(
    r"properties\.(?=['\"\s,:)\]}]|$)|properties/(?=['\"\s,:)\]}]|$)|\[''\]|\[\"\"\]",
)


def _not_about_the_schema(a: Attempt, test_name: Optional[str] = None) -> bool:
    """Whether a failure says nothing about the schema (outcome rule 1).

    A timeout, a network error, a 429 and a 5xx always count, whatever their
    text. For anything else the text decides, but only when the error does
    not name the tested property: a 400 / 422 that names it is about the
    schema, whatever else its wording says.
    """
    if a.ok:
        return False
    if a.kind in ("timeout", "network"):
        return True
    if a.status is not None and (a.status == 429 or a.status >= 500):
        return True
    if (
        test_name is not None
        and a.status in (400, 422)
        and names_property(a.text, test_name)
    ):
        return False
    return bool(_NOT_ABOUT_THE_SCHEMA.search(a.text))


def names_property(text: str, name: str) -> bool:
    """Whether ``text`` names the property ``name``.

    The name as written, as JSON escapes it (``\\u67e5``, ``\\u003c``) or as
    HTML escapes it (``&lt;``). For the empty name, only an error that says a
    name is empty, or a path ending in an empty segment, counts: the empty
    string is a substring of everything.
    """
    if name == "":
        return bool(_EMPTY_NAME.search(text) or _EMPTY_SEGMENT.search(text))
    spellings = {
        name,
        json.dumps(name)[1:-1],
        json.dumps(name, ensure_ascii=False)[1:-1],
        name.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026"),
        name.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"),
    }
    return any(s in text for s in spellings)


@dataclass
class GroupResult:
    group: str
    outcome: str
    reason: str
    status: Optional[int] = None
    error: str = ""  # redacted, clipped; only for rejected / inconclusive
    attempts: List[Attempt] = field(default_factory=list, repr=False)


def classify(control: Attempt, tests: List[Attempt], test_name: str) -> Tuple[str, str]:
    """``(outcome, reason)`` by the fixed order in the module docstring."""
    every = [control, *tests]
    if not control.ok:
        return INCONCLUSIVE, "control failed"
    if _not_about_the_schema(control) or any(
        _not_about_the_schema(t, test_name) for t in tests
    ):
        return INCONCLUSIVE, "a failure not about the schema (rate limit, server, network, quota, auth or model)"
    if tests and tests[0].ok:
        return ACCEPTED, "control and test both succeeded"
    if len(tests) < 2 or any(t.ok for t in tests):
        return INCONCLUSIVE, "the test request did not fail twice"
    first, second = tests[0], tests[1]
    if first.status != second.status or first.status not in (400, 422):
        return INCONCLUSIVE, "the two failures differ, or are not a 400 / 422"
    if not (names_property(first.text, test_name) and names_property(second.text, test_name)):
        return INCONCLUSIVE, "the error does not name the tested property"
    return REJECTED, f"{first.status} naming the property, twice"


def run_group(send: Sender, group: Tuple[str, str, str, str, str, bool]) -> GroupResult:
    """Control once; the test once, and again only if it failed with a 400 / 422."""
    gid, _header, _category, test_name, control_name, nested = group
    control = send(tool_for(control_name, nested=nested))
    tests: List[Attempt] = []
    if control.ok:
        first = send(tool_for(test_name, nested=nested))
        tests.append(first)
        if (
            not first.ok and first.status in (400, 422)
            and not _not_about_the_schema(first, test_name)
        ):
            tests.append(send(tool_for(test_name, nested=nested)))
    outcome, reason = classify(control, tests, test_name)
    failed = next((a for a in [*tests, control] if not a.ok), None)
    return GroupResult(
        group=gid, outcome=outcome, reason=reason,
        status=failed.status if failed and outcome != ACCEPTED else None,
        error=clean_error(failed.text) if failed and outcome != ACCEPTED else "",
        attempts=[control, *tests],
    )


# ── what may be printed ─────────────────────────────────────────────────────

#: Up to whitespace, a quote or an angle bracket only: ``,``, ``(``, ``[``,
#: ``|`` and the like are legal in a path or query, and stopping at one would
#: print the rest of the URL (a tenant, a token) after the cut.
_URL = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://[^\s'\"`<>]+")


def show_endpoint(url: str) -> str:
    """``scheme://host[:port]``: no user info, path, query or fragment."""
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        port = parts.port
    except ValueError:
        return "(unparseable URL)"
    if not parts.scheme or not host:
        return "(unparseable URL)"
    if ":" in host:
        host = f"[{host}]"
    return f"{parts.scheme}://{host}" + (f":{port}" if port else "")


def clean_error(text: str) -> str:
    """URLs cut to their host, credentials redacted, controls dropped, clipped, ``|`` escaped."""
    from agentao.security.secret_scan import redact

    text = _URL.sub(lambda m: show_endpoint(m.group(0)), text)
    text = redact(text)
    text = "".join(c if c.isprintable() else " " for c in text)
    text = " ".join(text.split())
    if len(text) > ERROR_CHARS:
        text = text[:ERROR_CHARS] + "…"
    return text.replace("|", "\\|")


# ── a cell: one endpoint and model ──────────────────────────────────────────


@dataclass
class Target:
    provider: str
    api_key: str
    base_url: str
    model: str
    api_format: str


def resolve_target(spec: str, env: Dict[str, str]) -> Target:
    """``NAME[:MODEL]`` → the provider block's settings, the agentao way."""
    from agentao.embedding.factory import discover_llm_kwargs
    from agentao.llm._api_format import resolve_api_format

    name, _, model = spec.partition(":")
    name = name.strip().upper()
    found = discover_llm_kwargs({**env, "LLM_PROVIDER": name})
    missing = [k for k in ("api_key", "base_url") if not found.get(k)]
    model = model.strip() or found.get("model", "")
    if not model:
        missing.append("model")
    if missing:
        raise SystemExit(
            f"--provider {spec}: {', '.join(f'{name}_{m.upper()}' for m in missing)} not set"
        )
    return Target(
        provider=name, api_key=found["api_key"], base_url=found["base_url"],
        model=model, api_format=resolve_api_format(found.get("api_format")),
    )


def run_target(target: Target, send: Sender) -> List[GroupResult]:
    return [run_group(send, group) for group in GROUPS]


def _cell(r: GroupResult) -> str:
    if r.outcome == REJECTED:
        return f"rejected ({r.status})"
    return r.outcome


def _versions() -> str:
    out = []
    for dist in ("agentao", "openai", "anthropic"):
        try:
            out.append(f"{dist} {metadata.version(dist)}")
        except metadata.PackageNotFoundError:
            pass
    return ", ".join(out)


def render(rows: List[Tuple[Target, List[GroupResult]]], *, date: str) -> str:
    """The §6 table, then one line per group that was not accepted."""
    header = ["Date", "Endpoint", "api_format", "Model", *(g[1] for g in GROUPS)]
    lines = [
        "| " + " | ".join(header) + " |",
        "|" + "---|" * len(header),
    ]
    for target, results in rows:
        cells = [date, show_endpoint(target.base_url), target.api_format,
                 target.model.replace("|", "\\|"), *(_cell(r) for r in results)]
        lines.append("| " + " | ".join(cells) + " |")
    lines += ["", f"SDK versions: {_versions()}."]
    notes = [
        f"- {show_endpoint(t.base_url)} {t.model.replace('|', '/')} · {r.group}: "
        f"{r.outcome} — {r.reason}"
        + (f"; {r.status}" if r.status else "")
        + (f": {r.error}" if r.error else "")
        for t, results in rows for r in results if r.outcome != ACCEPTED
    ]
    if notes:
        lines += ["", "Not accepted:", *notes]
    return "\n".join(lines)


# ── command line ────────────────────────────────────────────────────────────


def _parse(argv: Optional[List[str]]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--provider", action="append", required=True, metavar="NAME[:MODEL]",
        help="a provider block ({NAME}_API_KEY etc.); repeat for more cells",
    )
    parser.add_argument("--yes", action="store_true", help="actually send requests (spends money)")
    return parser.parse_args(argv)


def main(
    argv: Optional[List[str]] = None,
    *,
    env: Optional[Dict[str, str]] = None,
    make_sender: Callable[..., Sender] = real_sender,
) -> int:
    args = _parse(argv)
    targets = [resolve_target(spec, dict(os.environ if env is None else env))
               for spec in args.provider]
    if not args.yes:
        print(f"Plan: {len(GROUPS)} paired groups × {len(targets)} endpoint(s), "
              f"2–4 requests per group (max_tokens {MAX_TOKENS}):")
        for t in targets:
            print(f"  {t.provider}: {show_endpoint(t.base_url)} {t.api_format} {t.model}")
        print("This spends money; re-run with --yes to send.")
        return 0
    rows = []
    for t in targets:
        print(f"{t.provider}: {show_endpoint(t.base_url)} {t.model} …", file=sys.stderr)
        send = make_sender(api_key=t.api_key, base_url=t.base_url,
                           model=t.model, api_format=t.api_format)
        rows.append((t, run_target(t, send)))
    print(render(rows, date=_dt.date.today().isoformat()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
