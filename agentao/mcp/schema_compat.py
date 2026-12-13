"""Find property names in an MCP tool's input schema that a model API may refuse.

Phase B of ``docs/design/mcp-tool-schema-compat.md``: a **report**, never a
change to what is sent. pi-mono saw Anthropic refuse a whole request because
one tool's schema had a property named ``$vectorSearch`` (pi ``3775f0fa2``).
Whether a given endpoint refuses a given kind of name is phase A's question
(``scripts/probe_tool_schema_compat.py``); this module only says which names
fall outside the conservative set ``[A-Za-z0-9_.-]{1,64}``.

The walk is not pi's ``isMcpInputSchemaDeclarable``. That one skips
``default`` / ``enum`` / ``const`` / ``examples`` wherever the key appears, so a
*definition named* ``default`` hides a bad property under it. Here every value
is read in one of three contexts (design §3):

* a **schema node** — its keywords are read;
* a **name→schema map** (``properties``, ``$defs``, …) — each value is a schema
  node; only the keys of ``properties`` are property names;
* **data** (``const``, ``enum``, ``default``, ``examples``, any unknown keyword)
  — not walked, so a vendor extension holding a ``properties`` key is not
  reported.

The walk is iterative and stops at :data:`MAX_DEPTH` schema levels: a schema
deep enough to make a recursive walk (or ``copy.deepcopy``) raise
``RecursionError`` still parses as JSON and builds an SDK ``Tool``.

Stdlib only; nothing here imports the runtime.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Callable, Iterable, List, Optional, Tuple

#: Schema levels the walk descends before it reports ``too_deep``.
MAX_DEPTH = 64

#: The conservative property-name rule. ``fullmatch``, never ``match`` with
#: ``$``: ``$`` also matches before a trailing newline, so ``"q\n"`` would pass.
_DECLARABLE = re.compile(r"[A-Za-z0-9_.-]{1,64}")
_ALLOWED_ASCII = frozenset(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-"
)
MAX_NAME_LEN = 64

#: Keywords whose value is one schema (``items`` may also be a list of them).
_SCHEMA_VALUED = frozenset({
    "items", "additionalItems", "additionalProperties", "not", "if", "then",
    "else", "contains", "propertyNames", "unevaluatedItems",
    "unevaluatedProperties",
})
#: Keywords whose value is a list of schemas.
_SCHEMA_LISTS = frozenset({"allOf", "anyOf", "oneOf", "prefixItems"})
#: Keywords whose value maps a name (or a pattern) to a schema.
_SCHEMA_MAPS = frozenset({
    "properties", "$defs", "definitions", "patternProperties",
    "dependentSchemas",
})

OTHER_CHAR = "other_char"
NON_ASCII = "non_ascii"
TOO_LONG = "too_long"
EMPTY = "empty"
TOO_DEEP = "too_deep"

#: Where a name sits (:func:`placement`). Probe run 2 (design §6) found
#: Anthropic refuses such names at the top level and accepts them in a nested
#: object's ``properties``; nothing is known yet about the other places.
TOP_LEVEL = "top level"
NESTED = "nested"
ELSEWHERE = "elsewhere"
_PLACEMENT_ORDER = {TOP_LEVEL: 0, NESTED: 1, ELSEWHERE: 2}


@dataclass(frozen=True)
class Finding:
    """One property name outside the rule, or a schema too deep to check.

    ``path`` is the route from the root as JSON keys, e.g.
    ``("properties", "filter", "properties", "StartTime<")``. It stays in
    segments so a property literally named ``filter.StartTime<`` is not read
    as two levels; :func:`format_path` renders it for display. ``chars`` lists
    the offending characters for :data:`OTHER_CHAR`, else it is empty.
    """

    path: Tuple[str, ...]
    name: str
    category: str
    chars: Tuple[str, ...] = ()

    @property
    def placement(self) -> str:
        """:data:`TOP_LEVEL`, :data:`NESTED` or :data:`ELSEWHERE` (:func:`placement`)."""
        return placement(self.path)


def placement(path: Tuple[str, ...]) -> str:
    """Where a property name sits in the input schema.

    * :data:`TOP_LEVEL` — directly in the root's ``properties``:
      ``("properties", name)``. The place a provider was seen to refuse.
    * :data:`NESTED` — in a chain of object properties only:
      ``("properties", "filter", "properties", name)`` and deeper.
    * :data:`ELSEWHERE` — anything else: under ``$defs``, ``items``, a
      combinator, ``patternProperties``, or a path no name ends.
    """
    if len(path) == 2 and path[0] == "properties":
        return TOP_LEVEL
    if len(path) >= 4 and len(path) % 2 == 0 and all(
        path[i] == "properties" for i in range(0, len(path), 2)
    ):
        return NESTED
    return ELSEWHERE


def has_top_level(findings: Optional[Iterable["Finding"]]) -> bool:
    """Whether any finding about a name sits at the top level."""
    return any(
        f.category != TOO_DEEP and f.placement == TOP_LEVEL for f in findings or ()
    )


def name_categories(name: str) -> List[Tuple[str, Tuple[str, ...]]]:
    """Every category ``name`` falls into, with the offending characters.

    Empty for a declarable name. A name can fall into several categories.
    """
    if _DECLARABLE.fullmatch(name):
        return []
    found: List[Tuple[str, Tuple[str, ...]]] = []
    if name == "":
        found.append((EMPTY, ()))
        return found
    bad_ascii = sorted({c for c in name if c.isascii() and c not in _ALLOWED_ASCII})
    if bad_ascii:
        found.append((OTHER_CHAR, tuple(bad_ascii)))
    if not name.isascii():
        found.append((NON_ASCII, ()))
    if len(name) > MAX_NAME_LEN:
        found.append((TOO_LONG, ()))
    return found


def find_undeclarable(schema: Any) -> Tuple[Finding, ...]:
    """Every property name in ``schema`` outside the rule, in walk order.

    A schema that is not a dict (``True``, ``None``, a list) has no property
    names. ``$ref`` is not resolved: a local one points into ``$defs``, which
    the walk visits anyway; a remote one is never fetched.
    """
    findings: List[Finding] = []
    # (node, path, depth); a stack, so a deep schema cannot exhaust Python's.
    stack: List[Tuple[Any, Tuple[str, ...], int]] = [(schema, (), 0)]
    too_deep_reported = False
    while stack:
        node, path, depth = stack.pop()
        if not isinstance(node, dict):
            continue  # a boolean schema, or a malformed value: nothing to read
        if depth > MAX_DEPTH:
            if not too_deep_reported:
                findings.append(Finding(path, "", TOO_DEEP))
                too_deep_reported = True
            continue
        children: List[Tuple[Any, Tuple[str, ...], int]] = []
        for key, value in node.items():
            if not isinstance(key, str):
                continue
            if key in _SCHEMA_MAPS:
                if not isinstance(value, dict):
                    continue
                for name, sub in value.items():
                    if not isinstance(name, str):
                        continue
                    sub_path = path + (key, name)
                    if key == "properties":
                        for category, chars in name_categories(name):
                            findings.append(Finding(sub_path, name, category, chars))
                    children.append((sub, sub_path, depth + 1))
            elif key in _SCHEMA_LISTS:
                if isinstance(value, list):
                    for i, sub in enumerate(value):
                        children.append((sub, path + (key, str(i)), depth + 1))
            elif key in _SCHEMA_VALUED:
                if isinstance(value, list):  # draft-04 tuple ``items``
                    for i, sub in enumerate(value):
                        children.append((sub, path + (key, str(i)), depth + 1))
                else:
                    children.append((value, path + (key,), depth + 1))
            # Anything else is data: not walked.
        # Reversed onto the stack, so findings come out in document order.
        stack.extend(reversed(children))
    return tuple(findings)


def format_path(path: Iterable[str]) -> str:
    """``path`` as a JSON Pointer (RFC 6901): unambiguous, ``~`` and ``/`` escaped."""
    return "".join(
        "/" + seg.replace("~", "~0").replace("/", "~1") for seg in path
    ) or "/"


def one_line(text: str) -> str:
    """``text`` with every non-printable character escaped, so it stays one line.

    Newlines, terminal controls and invisible format characters (Unicode tags
    included) become ``\\uXXXX``; printable non-ASCII, such as ``查询``, stays
    readable.
    """
    return "".join(
        c if c.isprintable() else f"\\u{ord(c):04x}" if ord(c) <= 0xFFFF
        else f"\\U{ord(c):08x}"
        for c in text
    )


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def describe(
    findings: Iterable[Finding], *, max_items: int = 5, max_path: int = 120,
    status: Optional[Callable[[Finding], Optional[str]]] = None,
    pin: Optional[Finding] = None,
) -> Tuple[List[str], int]:
    """Display strings for ``findings``: ``(shown, left_out)``.

    Each string is one line of plain text (control characters escaped), with
    the path clipped to ``max_path`` characters, and where the name sits
    (:func:`placement`); at most ``max_items`` are shown, top-level ones first.
    ``status``, when given, adds what the current endpoint's verified rules
    say about the finding (``schema_rules.finding_status``), unless it
    answers ``None``. ``pin``, when given, is shown first whatever the cap:
    the finding that excludes the tool must not fold into "… N more". A
    caller that renders Rich markup still has to escape them.
    """
    items = sorted(
        findings,
        key=lambda f: (
            f != pin, f.category == TOO_DEEP, _PLACEMENT_ORDER[f.placement],
        ),
    )
    shown: List[str] = []
    for f in items[:max_items]:
        if f.category == TOO_DEEP:
            shown.append(
                f"{_clip(one_line(format_path(f.path)), max_path)} "
                f"(nested deeper than {MAX_DEPTH} levels; not checked below)"
            )
            continue
        what = f.category
        if f.chars:
            what += " " + " ".join(repr(c) for c in f.chars)
        said = status(f) if status is not None else None
        suffix = f"; {said}" if isinstance(said, str) else ""
        shown.append(
            f"{_clip(one_line(format_path(f.path)), max_path)} "
            f"({one_line(what)}; {f.placement}{suffix})"
        )
    return shown, max(0, len(items) - max_items)


def summary(
    findings: Optional[Tuple[Finding, ...]],
    status: Optional[Callable[[Finding], Optional[str]]] = None,
    pin: Optional[Finding] = None,
) -> Optional[str]:
    """One line for a log or a CLI, or ``None`` when there is nothing to say."""
    if not findings:
        return None
    shown, left_out = describe(findings, status=status, pin=pin)
    text = "; ".join(shown)
    if left_out:
        text += f"; … {left_out} more"
    return text
