"""Ask an endpoint whether it accepts tool property names outside ``[A-Za-z0-9_.-]{1,64}``.

Phase A of ``docs/design/mcp-tool-schema-compat.md`` (§5). pi-mono saw
Anthropic refuse a whole request over one property named ``$vectorSearch``;
agentao reports such names (phase B) but excludes nothing until an endpoint is
shown to refuse them. This script is how it is shown, one endpoint, one model,
one kind of name at a time. Its table goes into §6 of the design doc.

**It spends money.** Without ``--yes`` it prints the plan and sends nothing.
Each group costs two or three tiny requests (``max_tokens`` 16).

Usage::

    # Endpoints come from the usual provider blocks ({P}_API_KEY, {P}_BASE_URL,
    # {P}_MODEL, {P}_API_FORMAT), read from the environment:
    set -a; . ./.env; set +a
    uv run python scripts/probe_tool_schema_compat.py --provider ANTHROPIC
    uv run python scripts/probe_tool_schema_compat.py --yes \\
        --provider ANTHROPIC --provider OPENAI:gpt-5.6 --provider OPENAI_RESPONSES

``--provider NAME[:MODEL]`` may repeat; ``:MODEL`` overrides ``{NAME}_MODEL``.

``--sweep-other-char`` runs a different set of groups (design §9 R1): every
printable ASCII character outside ``[A-Za-z0-9_.-]``, 30 in all, each at both
depths, 60 groups and 120–180 requests per endpoint when every control
succeeds (a failed control skips its test; 180 at most). The test name wraps the
character in a fixed stem, ``probeXname`` with only ``X`` replaced, so no bare
punctuation sits at a name's edge; the control is ``probe_name``, the same
length. Its table has one row per character (:func:`render_sweep`), so a rule
for each character can name its own evidence (D2).
Nothing else from the environment is used: no ``LLM_EXTRA_BODY``, no
temperature, no prompt-cache marks, so the requests differ only in the name
under test.

``--show-base-url`` prints the canonical ``base_url`` (design D3) in place of
the host, for a run that is to back a rule. Turn it on only for an endpoint
whose path is not secret; a ``base_url`` with user info, a query, a fragment or
an empty path segment has no canonical form and still prints the host only,
marked as unable to back a rule.

**Paired groups.** Each group sends a control and a test request of the same
shape; only the property name differs. Every category is tried at the top
level and nested (``properties.filter.properties``), ten groups in all, so a
rule can say where the endpoint checks (design §5, *Adopting a rule*).

**Request path.** Each request is built by the wire adapter (the real
translation) and sent with one ``adapter.send``: no ``LLMClient`` retry loop,
no ``repair_request``, and the SDKs' own retries are off (``max_retries=0``).
A retry or a repair would change what is measured.

**Outcomes**, in this order, first match wins:

1. ``inconclusive`` — the control failed, or a request hit a 429, a 5xx, a
   timeout or a network error, or an error that reads as a rate limit,
   quota, billing, credentials or a model that is not there (specific
   phrases, never single words: a schema refusal may say "not supported"
   too). A 400 / 422 that names the tested property skips that reading,
   except in the ``empty`` groups, where "naming" is too loose to outrank it.
2. ``accepted`` — the control and the test request both succeeded.
3. ``rejected`` — the test request failed twice with the same status, 400 or
   422, and both texts meet the same one of:

   a. they name the tested property (for ``empty``: say a *property* name is
      empty, or give a path ending in an empty segment), and any structured
      path to it, or to the ``properties`` map holding it, is the tested
      location;
   b. they give the ``properties`` map of the tested level as their only
      error path, the same in both, and state the same name constraint (the
      same quoted pattern, else the same sentence after the path). The cell
      reads ``rejected (constraint)``.

   Nothing else in the texts is compared: a request id differs every time.
4. ``inconclusive`` — anything else, including a schema-shaped error that
   neither names the property nor points at the tested level's constraint.

**What is printed.** The endpoint as ``scheme://host[:port]`` only, unless
``--show-base-url`` asks for the canonical form; the configured ``base_url``
never leaves the process. Error text: every URL in it cut to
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

_PAIRS: List[Tuple[str, str, str, str, str]] = [
    # (id stem, header stem, category, test name, control name)
    ("dollar", "`$`", "other_char", "$vectorSearch", "vectorSearch"),
    ("lt", "`<`", "other_char", "StartTime<", "StartTime"),
    ("non_ascii", "non_ascii", "non_ascii", "查询", "query"),
    ("too_long", "too_long", "too_long", "x" * 65, "x" * 64),
    ("empty", "empty", "empty", "", "q"),
]

#: (id, column header, category, test name, control name, nested)
GROUPS: List[Tuple[str, str, str, str, str, bool]] = [
    (f"{stem}_{where}", f"{header} {where}", category, test, control, where == "nested")
    for stem, header, category, test, control in _PAIRS
    for where in ("top", "nested")
]

#: Every printable ASCII character a property name may not hold under
#: ``[A-Za-z0-9_.-]``: the space and 29 punctuation marks (design §9 R1).
SWEEP_CHARS: str = "".join(
    c for c in map(chr, range(0x20, 0x7F))
    if not (c.isascii() and (c.isalnum() or c in "_.-"))
)
SWEEP_STEM = ("probe", "name")
SWEEP_CONTROL = "probe_name"


def sweep_label(char: str) -> str:
    """``U+003A :``, the cell that names a character; ``U+0020 (space)``."""
    shown = "(space)" if char == " " else char.replace("|", "\\|")
    return f"U+{ord(char):04X} {shown}"


#: (id, label, category, test name, control name, nested), one pair per character.
SWEEP_GROUPS: List[Tuple[str, str, str, str, str, bool]] = [
    (f"char_{ord(c):04x}_{where}", sweep_label(c), "other_char",
     f"{SWEEP_STEM[0]}{c}{SWEEP_STEM[1]}", SWEEP_CONTROL, where == "nested")
    for c in SWEEP_CHARS
    for where in ("top", "nested")
]

#: Where the tested property sits below the tool's schema root, and the map
#: that holds it. ``tool_for`` builds exactly these shapes.
_MAP_AT = {False: ("properties",), True: ("properties", "filter", "properties")}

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
    """One request's result. Nothing in it is printed as is.

    ``text`` is the whole error text (``api_error_text``), read by rule 1.
    ``detail`` holds the error body's own ``message`` and ``param`` strings,
    as the server wrote them, field by field. Rule 3 reads paths in each field
    and the constraint in ``message``, so neither the quotes a ``repr`` adds
    nor a request id elsewhere in the body changes what it reads. ``None``
    when the body has neither; rule 3 then reads ``text`` as one field.
    """

    ok: bool
    status: Optional[int] = None
    kind: str = "ok"  # ok | http | timeout | network | other
    text: str = ""
    detail: Optional[Dict[str, str]] = None

    @property
    def fields(self) -> List[str]:
        """The texts rule 3 reads paths in, kept apart."""
        if self.detail is None:
            return [self.text]
        return [v for k, v in self.detail.items() if k in ("message", "param")]

    @property
    def statement(self) -> str:
        """The text rule 3 reads a constraint in: the server's message."""
        if self.detail is None:
            return self.text
        return self.detail.get("message", "")


def error_detail(body: Any) -> Optional[Dict[str, str]]:
    """The body's ``message`` and ``param`` strings: Anthropic nests them under
    ``error``, OpenAI's SDK hands over the ``error`` object itself."""
    if not isinstance(body, dict):
        return None
    inner = body.get("error")
    where = inner if isinstance(inner, dict) else body
    found = {k: where[k] for k in ("message", "param") if isinstance(where.get(k), str) and where[k]}
    return found or None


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
    return Attempt(ok=False, status=status, kind=kind, text=api_error_text(exc),
                   detail=error_detail(getattr(exc, "body", None)))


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
#: A statement that a *property* name or key is empty. A bare "key", "name" or
#: "field" does not count: ``Invalid API key: empty value`` is about
#: credentials, and reading it as an empty property name made it a rejection.
_EMPTY_NAME = re.compile(
    r"\b(empty|zero.length|non.empty|blank)\b.{0,40}\bproperty[ _](name|key)s?\b"
    r"|\bproperty[ _](name|key)s?\b.{0,40}\b(empty|zero.length|non.empty|blank)\b",
    re.IGNORECASE | re.DOTALL,
)
#: The segment a tool's schema hangs from in an error path, per wire:
#: ``tools.0.custom.input_schema`` (Messages), ``tools[0].function.parameters``
#: (Chat Completions), ``tools[0].parameters`` (Responses).
_SCHEMA_ROOTS = ("input_schema", "parameters")
_EMPTY_SEG = "\x00"
_BRACKET_SEG = re.compile(r"\[\s*(?:'([^']*)'|\"([^\"]*)\"|(\d+))\s*\]")
_PATH_TOKEN = re.compile(r"[^\s'\"`:,()]+")
_ENTITY_END = re.compile(r"&(?:[A-Za-z]+|#\d+);$")
_CONSTRAINT_PHRASE = re.compile(
    r"\bproperty[ _](?:key|name)s?\b[^.'\"\n]{0,80}?\b(?:pattern|match(?:es)?|must)\b[^.'\"\n]{0,80}",
    re.IGNORECASE,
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
        test_name  # not for the empty name: its "naming" is too loose
        and a.status in (400, 422)
        and names_property(a.text, test_name)
    ):
        return False
    return bool(_NOT_ABOUT_THE_SCHEMA.search(a.text))


def error_paths(text: str) -> List[Tuple[str, ...]]:
    """Every error path in ``text``, as the segments below the tool's schema root.

    ``tools.0.custom.input_schema.properties: …`` gives ``("properties",)``;
    ``['tools'][0]['input_schema']['properties']['']`` gives
    ``("properties", "")``. Dots, slashes and brackets all separate segments.

    This normalizes a copy for finding paths only; a constraint is read from
    the original text (:func:`_constraint`). URLs are removed first:
    ``https://gw:8443/input_schema/properties`` is a link, not a path. A token
    loses trailing sentence punctuation (``,;!?)``, but not the ``;`` of an
    HTML entity such as ``&lt;``). A ``.`` that ends a token is a full stop,
    unless a ``:`` follows it (``properties.: …``, a path to the empty name).
    """
    marked = _BRACKET_SEG.sub(
        lambda m: "." + (next((g for g in m.groups() if g is not None), "") or _EMPTY_SEG),
        _URL.sub(" ", text),
    )
    found: List[Tuple[str, ...]] = []
    for m in _PATH_TOKEN.finditer(marked):
        token = m.group(0).rstrip("]}")
        while token and token[-1] in ",;!?)" and not _ENTITY_END.search(token):
            token = token[:-1]
        if token.endswith(".") and marked[m.end():m.end() + 1] != ":":
            token = token.rstrip(".")
        segments = [seg for seg in re.split(r"[./]", token)]
        root = next((i for i, seg in enumerate(segments) if seg in _SCHEMA_ROOTS), None)
        if root is None:
            if "properties" not in segments:
                continue
            # A path with no schema root: relative to the root only when it
            # starts at ``properties``; anywhere else its place is unknown.
            below = tuple(segments) if segments[0] == "properties" else _UNPLACED
        elif _other_tool(segments[:root]):
            below = _UNPLACED  # the probe sends one tool: another index is not it
        else:
            below = tuple(segments[root + 1:])
        below = tuple("" if seg == _EMPTY_SEG else seg for seg in below)
        if below and below not in found:
            found.append(below)
    return found


#: A path whose place in the tested tool cannot be established. It equals no
#: tested location, so it refuses the attempt for 3a and 3b alike.
_UNPLACED: Tuple[str, ...] = ("\x00unplaced",)


def _other_tool(prefix: List[str]) -> bool:
    """Whether the segments before the schema root name a tool other than the first."""
    for i, seg in enumerate(prefix[:-1]):
        if seg == "tools" and prefix[i + 1].isdigit():
            return prefix[i + 1] != "0"
    return False


def _paths_of(attempt: Attempt) -> List[Tuple[str, ...]]:
    """The paths in every field of the attempt, read field by field, merged."""
    merged: List[Tuple[str, ...]] = []
    for text in attempt.fields:
        merged += [p for p in error_paths(text) if p not in merged]
    return merged


def _evidence_3a(attempt: Attempt, name: str, nested: bool) -> Optional[Tuple[Any, ...]]:
    """3a's evidence in one attempt, or ``None``: names the property, at the right place.

    Every path any field gives must be the tested map, or a path through the
    tested property itself; any other path (another level, a segment that
    only contains the name, an unrelated field) refuses the attempt. A path
    through the property is evidence by itself. Otherwise the property must be
    named in context (:func:`names_property`).
    """
    tested = _MAP_AT[nested]
    spellings = {""} if name == "" else _spellings(name)
    through_name = False
    for p in _paths_of(attempt):
        if p == tested:
            continue
        if len(p) > len(tested) and p[:len(tested)] == tested and p[len(tested)] in spellings:
            through_name = True
            continue
        return None
    if through_name or any(names_property(text, name) for text in attempt.fields):
        return ("3a", tested)
    return None


#: A constraint that stops before what it states: ``…match pattern:``, or
#: "pattern" with no quoted value after it.
_DANGLING = re.compile(r":\s*$")
_QUOTED_AFTER_PATTERN = re.compile(r"\bpattern\b[^'\"`]*['\"`][^'\"`]+['\"`]", re.IGNORECASE)


def _constraint(statement: str) -> Optional[str]:
    """The name constraint ``statement`` states, whole, or ``None``.

    Read from the original text, never from the copy normalized for paths:
    ``'^[0]$'`` and ``'^.0$'`` differ. The whole statement is compared, with
    case, whitespace and quoted parts kept, so a constraint on a second line is
    compared too. It counts only if it states a constraint on property names or
    keys: a pattern quoted alone could constrain anything ("Model ID must match
    '^[A-Z]+$'"). One that is visibly cut off (ends in ``:``, unbalanced
    quotes, "pattern" with nothing quoted after it) does not count either.
    """
    # Checks read a whitespace-folded copy; what is compared is the statement
    # exactly as written: whitespace inside a quoted pattern is meaningful.
    stated = " ".join(statement.split())
    if not stated or not _CONSTRAINT_PHRASE.search(stated):
        return None
    if _DANGLING.search(stated) or any(stated.count(q) % 2 for q in "\"`"):
        return None
    if re.search(r"\bpattern\b", stated, re.IGNORECASE) and not _QUOTED_AFTER_PATTERN.search(stated):
        return None
    single = stated.count("'") - len(re.findall(r"\w'\w", stated))
    if single % 2:
        return None
    return statement


def _evidence_3b(attempt: Attempt, nested: bool) -> Optional[Tuple[Any, ...]]:
    """3b's evidence: the tested level's map as the only path any field gives,
    and the whole constraint the message states."""
    tested = _MAP_AT[nested]
    if _paths_of(attempt) != [tested]:
        return None
    stated = _constraint(attempt.statement)
    return ("3b", tested, stated) if stated else None


def names_property(text: str, name: str) -> bool:
    """Whether ``text`` names the property ``name``, in context.

    URLs are removed first. A spelling counts (as written, JSON-escaped such
    as ``\\u67e5``, or HTML-escaped such as ``&lt;``) only where it reads as a
    field name: quoted, right after ``property`` / ``field`` / ``key`` /
    ``parameter`` / ``argument``, or after ``properties.``, and not running on
    into more of a word. ``查询模型失败`` does not name ``查询``. For the empty
    name, only a statement that a property name is empty, or a path to an
    empty segment, counts.
    """
    if name == "":
        return bool(_EMPTY_NAME.search(text)) or any(
            len(p) >= 2 and p[-2] == "properties" and p[-1] == "" for p in error_paths(text)
        )
    plain = _URL.sub(" ", text)
    for spelling in _spellings(name):
        sp = re.escape(spelling)
        quoted = rf"(['\"`]){sp}\1"
        after_word = (rf"(?:\b(?:property|field|key|parameter|argument)s?(?:\s+name)?\s*[:=]?\s*"
                      rf"|properties[./]){sp}(?![\w$<>&;\\])")
        if re.search(quoted, plain) or re.search(after_word, plain, re.IGNORECASE):
            return True
    return False


def _spellings(name: str) -> set:
    """``name`` as written, JSON-escaped (``\\u67e5``, ``\\u003c``) and HTML-escaped."""
    return {
        name,
        json.dumps(name)[1:-1],
        json.dumps(name, ensure_ascii=False)[1:-1],
        name.replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026"),
        name.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"),
    }


@dataclass
class GroupResult:
    group: str
    outcome: str
    reason: str
    status: Optional[int] = None
    basis: str = ""  # "named" (3a) or "constraint" (3b), for a rejection
    error: str = ""  # redacted, clipped; only for rejected / inconclusive
    attempts: List[Attempt] = field(default_factory=list, repr=False)


def classify(
    control: Attempt, tests: List[Attempt], test_name: str, nested: bool = False,
) -> Tuple[str, str]:
    """``(outcome, reason)`` by the fixed order in the module docstring.

    A rejection's reason starts with ``named`` (3a) or ``constraint`` (3b).
    """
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
    a1, a2 = (_evidence_3a(t, test_name, nested) for t in (first, second))
    if a1 is not None and a1 == a2:
        return REJECTED, f"named: {first.status} naming the property at the tested place, twice"
    b1, b2 = (_evidence_3b(t, nested) for t in (first, second))
    if b1 is not None and b1 == b2:
        return REJECTED, (f"constraint: {first.status} stating the same name constraint "
                          "on the tested level's properties, twice")
    if a1 is not None or a2 is not None or b1 is not None or b2 is not None:
        return INCONCLUSIVE, "the two errors do not give the same evidence at the tested place"
    return INCONCLUSIVE, "the error neither names the tested property nor states the tested level's constraint"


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
    outcome, reason = classify(control, tests, test_name, nested)
    failed = next((a for a in [*tests, control] if not a.ok), None)
    basis = reason.split(":", 1)[0] if outcome == REJECTED else ""
    return GroupResult(
        group=gid, outcome=outcome, reason=reason, basis=basis,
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


def run_target(
    target: Target, send: Sender,
    groups: Optional[List[Tuple[str, str, str, str, str, bool]]] = None,
) -> List[GroupResult]:
    return [run_group(send, group) for group in (GROUPS if groups is None else groups)]


def _cell(r: GroupResult) -> str:
    if r.outcome == REJECTED:
        return "rejected (constraint)" if r.basis == "constraint" else f"rejected ({r.status})"
    return r.outcome


def endpoint_label(target: Target, show_base_url: bool) -> str:
    """The host, or with ``show_base_url`` the canonical ``base_url`` (design D3)."""
    if not show_base_url:
        return show_endpoint(target.base_url)
    from agentao.llm._base_url import canonical_base_url

    canonical = canonical_base_url(target.api_format, target.base_url)
    if canonical is None:
        return f"{show_endpoint(target.base_url)} (no canonical form: cannot back a rule)"
    return canonical


def _versions() -> str:
    out = []
    for dist in ("agentao", "openai", "anthropic"):
        try:
            out.append(f"{dist} {metadata.version(dist)}")
        except metadata.PackageNotFoundError:
            pass
    return ", ".join(out)


def render(
    rows: List[Tuple[Target, List[GroupResult]]], *, date: str, show_base_url: bool = False,
) -> str:
    """The §6 table, then one line per group that was not accepted."""
    header = ["Date", "Endpoint", "api_format", "Model", *(g[1] for g in GROUPS)]
    lines = [
        "| " + " | ".join(header) + " |",
        "|" + "---|" * len(header),
    ]
    for target, results in rows:
        cells = [date, endpoint_label(target, show_base_url).replace("|", "\\|"), target.api_format,
                 target.model.replace("|", "\\|"), *(_cell(r) for r in results)]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines + _footer(rows, show_base_url))


#: The sweep table's header. One row per character; ``top`` and ``nested``
#: are its two groups (``tests/test_mcp_schema_rules.py`` reads it).
SWEEP_HEADER = ["Date", "Endpoint", "api_format", "Model", "Character", "top", "nested"]


def render_sweep(
    rows: List[Tuple[Target, List[GroupResult]]], *, date: str, show_base_url: bool = False,
) -> str:
    """``--sweep-other-char``'s table: one row per endpoint and character."""
    labels = {g[0]: g[1] for g in SWEEP_GROUPS}
    lines = [
        "| " + " | ".join(SWEEP_HEADER) + " |",
        "|" + "---|" * len(SWEEP_HEADER),
    ]
    for target, results in rows:
        by_id = {r.group: r for r in results}
        for char in SWEEP_CHARS:
            top = by_id[f"char_{ord(char):04x}_top"]
            nested = by_id[f"char_{ord(char):04x}_nested"]
            cells = [date, endpoint_label(target, show_base_url).replace("|", "\\|"),
                     target.api_format, target.model.replace("|", "\\|"),
                     labels[top.group], _cell(top), _cell(nested)]
            lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines + _footer(rows, show_base_url))


def _footer(rows: List[Tuple[Target, List[GroupResult]]], show_base_url: bool) -> List[str]:
    """The SDK versions, then one line per group that was not accepted."""
    lines = ["", f"SDK versions: {_versions()}."]
    notes = [
        f"- {endpoint_label(t, show_base_url)} {t.model.replace('|', '/')} · {r.group}: "
        f"{r.outcome} — {r.reason}"
        + (f"; {r.status}" if r.status else "")
        + (f": {r.error}" if r.error else "")
        for t, results in rows for r in results if r.outcome != ACCEPTED
    ]
    if notes:
        lines += ["", "Not accepted:", *notes]
    return lines


# ── command line ────────────────────────────────────────────────────────────


def _parse(argv: Optional[List[str]]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--provider", action="append", required=True, metavar="NAME[:MODEL]",
        help="a provider block ({NAME}_API_KEY etc.); repeat for more cells",
    )
    parser.add_argument("--yes", action="store_true", help="actually send requests (spends money)")
    parser.add_argument(
        "--show-base-url", action="store_true",
        help="print the canonical base_url (design D3) instead of the host; only for an "
             "endpoint whose path is not secret",
    )
    parser.add_argument(
        "--sweep-other-char", action="store_true",
        help="probe every printable ASCII character outside [A-Za-z0-9_.-] at both depths "
             "(60 groups) instead of the ten category groups",
    )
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
    groups = SWEEP_GROUPS if args.sweep_other_char else GROUPS
    if not args.yes:
        what = (f"{len(SWEEP_CHARS)} characters × 2 depths = " if args.sweep_other_char else "")
        print(f"Plan: {what}{len(groups)} paired groups × {len(targets)} endpoint(s), "
              f"2–3 requests per group, {2 * len(groups) * len(targets)}–"
              f"{3 * len(groups) * len(targets)} in all if every control succeeds "
              f"(a failed control skips its test), {3 * len(groups) * len(targets)} "
              f"at most (max_tokens {MAX_TOKENS}):")
        for t in targets:
            print(f"  {t.provider}: {endpoint_label(t, args.show_base_url)} {t.api_format} {t.model}")
        print("This spends money; re-run with --yes to send.")
        return 0
    rows = []
    for t in targets:
        print(f"{t.provider}: {endpoint_label(t, args.show_base_url)} {t.model} …", file=sys.stderr)
        send = make_sender(api_key=t.api_key, base_url=t.base_url,
                           model=t.model, api_format=t.api_format)
        rows.append((t, run_target(t, send, groups)))
    show = render_sweep if args.sweep_other_char else render
    print(show(rows, date=_dt.date.today().isoformat(), show_base_url=args.show_base_url))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
