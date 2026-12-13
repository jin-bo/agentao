"""Phase C, step 1: the verified rule table and ``declarable`` (design D6, §9 R3).

These tests stop at ``declarable``; what a request offers and what a call
may run are tested in ``tests/test_mcp_schema_exclusion.py``.

The evidence tests read §6 of both design-doc twins and check each rule in
:data:`RULES` against the probe result it names, so that a rule cannot be
widened by hand (a `$` result used for `:`, ``top_level`` written as
``two_structures``, a model nobody probed).
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import mcp.types
import pytest

from agentao.llm._base_url import canonical_base_url
from agentao.mcp.schema_compat import (
    EMPTY,
    NON_ASCII,
    OTHER_CHAR,
    TOO_DEEP,
    TOO_LONG,
    Finding,
    find_undeclarable,
)
from agentao.mcp.schema_rules import (
    RULES,
    TOP_LEVEL_ONLY,
    TWO_STRUCTURES,
    SchemaRule,
    declarable,
    refusing_rule,
)
from agentao.mcp.tool import McpTool

S = {"type": "string"}
KEY = ("anthropic-messages", "https://api.anthropic.com", "claude-sonnet-5-5")
DOCS = Path(__file__).resolve().parent.parent / "docs/design"


def _obj(**props: Any) -> Dict[str, Any]:
    return {"type": "object", "properties": dict(props)}


def _tool(schema: Any, name: str = "search") -> McpTool:
    return McpTool("srv", mcp.types.Tool(name=name, inputSchema=schema), call_fn=None)


def _findings(schema: Any) -> Tuple[Finding, ...]:
    return find_undeclarable(schema)


# ── reading §6 ─────────────────────────────────────────────────────────────

#: The localized words of the zh header, mapped to the en ones.
_HEADER_WORDS = {"日期": "Date", "端点": "Endpoint", "模型": "Model", "顶层": "top", "嵌套": "nested"}


def _cells(line: str) -> List[str]:
    return [c.strip() for c in re.split(r"(?<!\\)\|", line.strip())[1:-1]]


def _normalize_header(cell: str) -> str:
    for zh, en in _HEADER_WORDS.items():
        cell = cell.replace(zh, en)
    return cell


def _results(doc: str) -> List[Dict[str, str]]:
    """Every data row of the §6 per-group result tables, keyed by en header."""
    text = (DOCS / doc).read_text(encoding="utf-8")
    section = text[text.index("\n## 6."):text.index("\n## 7.")]
    rows: List[Dict[str, str]] = []
    header: Optional[List[str]] = None
    for line in section.split("\n"):
        if not line.startswith("|"):
            header = None
            continue
        cells = _cells(line)
        if header is None:
            header = [_normalize_header(c) for c in cells]
            if "`$` top" not in header:  # run 1's long table, or another table
                header = []
            continue
        if not header or set(line) <= set("|- "):
            continue
        # zip() would silently cut a row with a stray or missing cell.
        assert len(cells) == len(header), f"malformed §6 row in {doc}: {line}"
        rows.append(dict(zip(header, cells)))
    return rows


def _column(rule: SchemaRule, depth: str) -> str:
    what = f"`{rule.chars[0]}`" if rule.category == OTHER_CHAR else rule.category
    return f"{what} {depth}"


def _outcome(cell: Optional[str]) -> Optional[str]:
    return cell.split()[0] if cell else None


def _evidence_problems(rule: SchemaRule, rows: List[Dict[str, str]]) -> List[str]:
    """Why ``rule`` is not what its §6 row shows; empty when it is."""
    found = [
        r for r in rows
        if r.get("Date") == rule.evidence
        and (r.get("api_format"), r.get("Endpoint"), r.get("Model")) == rule.key
    ]
    if len(found) != 1:
        return [f"{len(found)} §6 rows for {rule.evidence} on {rule.key}"]
    row = found[0]
    top, nested = _column(rule, "top"), _column(rule, "nested")
    if top not in row or nested not in row:
        return [f"no §6 columns {top!r} / {nested!r}"]
    pair = (_outcome(row[top]), _outcome(row[nested]))
    if "inconclusive" in pair:
        return [f"{top}: {pair}: an inconclusive pair backs no rule"]
    # Every place the rule excludes needs `rejected`; `accepted` only bounds it.
    expected = {
        TOP_LEVEL_ONLY: ("rejected", "accepted"),
        TWO_STRUCTURES: ("rejected", "rejected"),
    }[rule.scope]
    if pair != expected:
        return [f"{top}: §6 shows {pair}, scope {rule.scope} needs {expected}"]
    return []


@pytest.mark.parametrize("doc", ["mcp-tool-schema-compat.md", "mcp-tool-schema-compat.zh.md"])
def test_every_rule_matches_its_evidence(doc):
    rows = _results(doc)
    assert rows, "found no §6 result rows"
    problems = {r: _evidence_problems(r, rows) for r in RULES}
    assert {r: p for r, p in problems.items() if p} == {}


def test_the_table_holds_run_2s_five_rules():
    assert {(r.category, r.chars, r.scope) for r in RULES} == {
        (OTHER_CHAR, ("$",), TOP_LEVEL_ONLY),
        (OTHER_CHAR, ("<",), TOP_LEVEL_ONLY),
        (NON_ASCII, (), TOP_LEVEL_ONLY),
        (TOO_LONG, (), TOP_LEVEL_ONLY),
        (EMPTY, (), TOP_LEVEL_ONLY),
    }
    assert {r.key for r in RULES} == {KEY}
    assert len(set(RULES)) == len(RULES)


def test_every_rule_stores_the_canonical_base_url():
    for rule in RULES:
        assert canonical_base_url(rule.api_format, rule.base_url) == rule.base_url


_RUN_2 = SchemaRule(*KEY, OTHER_CHAR, ("$",), TOP_LEVEL_ONLY, "2026-12-13")


@pytest.mark.parametrize("wrong", [
    # A character nobody probed, on the strength of the `$` result.
    SchemaRule(*KEY, OTHER_CHAR, (":",), TOP_LEVEL_ONLY, "2026-12-13"),
    # Nested was accepted, so two structures has no `rejected` behind it.
    SchemaRule(*KEY, OTHER_CHAR, ("$",), TWO_STRUCTURES, "2026-12-13"),
    SchemaRule(*KEY, NON_ASCII, (), TWO_STRUCTURES, "2026-12-13"),
    # Another key than the row's.
    SchemaRule(KEY[0], KEY[1], "claude-opus-5-5", OTHER_CHAR, ("$",), TOP_LEVEL_ONLY, "2026-12-13"),
    SchemaRule("openai-completions", KEY[1], KEY[2], OTHER_CHAR, ("$",), TOP_LEVEL_ONLY, "2026-12-13"),
    SchemaRule(KEY[0], "https://gateway.example", KEY[2], EMPTY, (), TOP_LEVEL_ONLY, "2026-12-13"),
    # Run 1's table has no per-group columns of this shape.
    SchemaRule(*KEY, OTHER_CHAR, ("$",), TOP_LEVEL_ONLY, "2026-12-12"),
])
def test_the_evidence_check_refuses_a_rule_its_row_does_not_back(wrong):
    rows = _results("mcp-tool-schema-compat.md")
    assert _evidence_problems(_RUN_2, rows) == []
    assert _evidence_problems(wrong, rows) != []


def _row(top: str, nested: str) -> Dict[str, str]:
    return {
        "Date": "2026-12-13", "Endpoint": KEY[1], "api_format": KEY[0], "Model": KEY[2],
        "`$` top": top, "`$` nested": nested,
    }


@pytest.mark.parametrize("top,nested,scope,ok", [
    ("rejected (constraint)", "accepted", TOP_LEVEL_ONLY, True),
    ("rejected (constraint)", "rejected (constraint)", TWO_STRUCTURES, True),
    ("rejected (constraint)", "rejected (constraint)", TOP_LEVEL_ONLY, False),
    ("inconclusive (400 ×2)", "accepted", TOP_LEVEL_ONLY, False),
    ("rejected (constraint)", "inconclusive (400 ×2)", TOP_LEVEL_ONLY, False),
    ("rejected (constraint)", "inconclusive (400 ×2)", TWO_STRUCTURES, False),
    ("accepted", "accepted", TOP_LEVEL_ONLY, False),
    ("accepted", "rejected (constraint)", TWO_STRUCTURES, False),
])
def test_the_depth_table_decides_a_rules_scope(top, nested, scope, ok):
    rule = SchemaRule(*KEY, OTHER_CHAR, ("$",), scope, "2026-12-13")
    assert (_evidence_problems(rule, [_row(top, nested)]) == []) is ok


# ── the rule itself ────────────────────────────────────────────────────────

@pytest.mark.parametrize("kwargs", [
    dict(category=TOO_DEEP, chars=()),
    dict(category="bogus", chars=()),
    dict(category=OTHER_CHAR, chars=()),
    dict(category=OTHER_CHAR, chars=("$", "<")),
    dict(category=OTHER_CHAR, chars=("$<",)),
    dict(category=NON_ASCII, chars=("$",)),
    dict(category=EMPTY, chars=(), scope="nested"),
])
def test_a_malformed_rule_is_refused(kwargs):
    args = dict(category=OTHER_CHAR, chars=("$",), scope=TOP_LEVEL_ONLY, evidence="d")
    args.update(kwargs)
    with pytest.raises(ValueError):
        SchemaRule(*KEY, **args)


# ── declarable, on the real table ──────────────────────────────────────────

@pytest.mark.parametrize("schema", [
    _obj(**{"$vectorSearch": S}),
    _obj(**{"StartTime<": S}),
    _obj(**{"查询": S}),
    _obj(**{"a" * 65: S}),
    _obj(**{"": S}),
    _obj(q=S, **{"$top": S}),
])
def test_a_top_level_name_a_rule_covers_is_not_declarable(schema):
    tool = _tool(schema)
    assert tool.declarable(KEY) is False
    assert refusing_rule(tool.schema_findings, KEY) is not None


@pytest.mark.parametrize("schema", [
    _obj(q=S),
    # Accepted in run 2: one object down.
    _obj(filter=_obj(**{"$vectorSearch": S, "查询": S, "": S, "a" * 65: S})),
    # Nobody probed these places.
    _obj(filter=_obj(range=_obj(**{"$x": S}))),
    {"type": "object", "$defs": {"F": _obj(**{"$x": S})}, "properties": {"f": {"$ref": "#/$defs/F"}}},
    _obj(list={"type": "array", "items": _obj(**{"$x": S})}),
    {"type": "object", "allOf": [_obj(**{"$x": S})]},
    # A character nobody probed, even at the top level (D2).
    _obj(**{"a:b": S}),
    _obj(**{"a b": S}),
])
def test_names_no_rule_covers_leave_the_tool_declarable(schema):
    tool = _tool(schema)
    assert tool.declarable(KEY) is True
    assert refusing_rule(tool.schema_findings, KEY) is None


def test_one_refused_name_excludes_whatever_else_the_name_holds():
    # `:` is unprobed, `$` is refused: the `$` decides.
    tool = _tool(_obj(**{"a:$b": S}))
    finding, rule = refusing_rule(tool.schema_findings, KEY)
    assert rule.chars == ("$",) and finding.chars == ("$", ":")
    assert tool.declarable(KEY) is False


def test_one_matching_finding_among_several_places_excludes_the_tool():
    schema = _obj(
        filter=_obj(**{"$nested": S}),
        **{"a:b": S, "$top": S},
    )
    tool = _tool(schema)
    finding, _ = refusing_rule(tool.schema_findings, KEY)
    assert finding.path == ("properties", "$top")
    assert tool.declarable(KEY) is False


def test_a_name_in_several_categories_matches_any_of_their_rules():
    rules = [SchemaRule(*KEY, NON_ASCII, (), TOP_LEVEL_ONLY, "d")]
    findings = _findings(_obj(**{"$查": S}))
    assert {f.category for f in findings} == {OTHER_CHAR, NON_ASCII}
    _, rule = refusing_rule(findings, KEY, rules)
    assert rule.category == NON_ASCII


@pytest.mark.parametrize("key", [
    ("anthropic-messages", "https://gateway.example", "claude-sonnet-5-5"),
    ("anthropic-messages", "https://api.anthropic.com/v1", "claude-sonnet-5-5"),
    ("anthropic-messages", "https://api.anthropic.com", "claude-sonnet-5-5-20261201"),
    ("anthropic-messages", "https://api.anthropic.com", "claude-opus-5-5"),
    ("openai-completions", "https://api.anthropic.com", "claude-sonnet-5-5"),
])
def test_another_key_is_not_covered(key):
    assert _tool(_obj(**{"$vectorSearch": S})).declarable(key) is True


@pytest.mark.parametrize("key", [
    None,
    list(KEY),
    KEY[:2],
    KEY + ("extra",),
    (KEY[0], KEY[1], None),
    (KEY[0], None, KEY[2]),
    (KEY[0], KEY[1], 5),
])
def test_no_key_or_an_unknown_target_excludes_nothing(key):
    assert _tool(_obj(**{"$vectorSearch": S})).declarable(key) is True


def test_an_unchecked_schema_stays_declarable(monkeypatch):
    def boom(_schema):
        raise ValueError("check broke")

    monkeypatch.setattr("agentao.mcp.tool.find_undeclarable", boom)
    tool = _tool(_obj(**{"$vectorSearch": S}))
    assert tool.schema_findings is None
    assert tool.declarable(KEY) is True


def test_a_schema_too_deep_to_copy_stays_declarable():
    deep: Dict[str, Any] = {}
    for _ in range(525):
        deep = {"properties": {"c": deep}}
    deep["properties"]["$top"] = S
    tool = _tool(deep)
    assert tool.schema_findings is None
    assert tool.declarable(KEY) is True


def test_too_deep_never_matches():
    rules = [SchemaRule(*KEY, EMPTY, (), TWO_STRUCTURES, "d")]
    # The walk's own `too_deep` finding has an empty name, but it is no name.
    findings = (Finding(("properties", ""), "", TOO_DEEP),)
    assert declarable(findings, KEY, rules) is True


def test_a_tool_with_no_findings_is_declarable():
    assert declarable((), KEY) is True


# ── scope, with a rule table the test injects ──────────────────────────────

_TOP = [SchemaRule(*KEY, OTHER_CHAR, ("$",), TOP_LEVEL_ONLY, "d")]
_TWO = [SchemaRule(*KEY, OTHER_CHAR, ("$",), TWO_STRUCTURES, "d")]


@pytest.mark.parametrize("schema,top_only,two", [
    (_obj(**{"$x": S}), False, False),
    (_obj(filter=_obj(**{"$x": S})), True, False),
    # Three `properties` levels down: beyond both shapes the probe sends.
    (_obj(filter=_obj(range=_obj(**{"$x": S}))), True, True),
    ({"type": "object", "$defs": {"F": _obj(**{"$x": S})}}, True, True),
    (_obj(list={"type": "array", "items": _obj(**{"$x": S})}), True, True),
    ({"type": "object", "items": _obj(**{"$x": S})}, True, True),
    ({"type": "object", "allOf": [_obj(**{"$x": S})]}, True, True),
    ({"type": "object", "anyOf": [_obj(filter=_obj(**{"$x": S}))]}, True, True),
    # A property literally named `properties` is still one object down.
    (_obj(properties=_obj(**{"$x": S})), True, False),
])
def test_each_scope_covers_its_shapes_only(schema, top_only, two):
    findings = _findings(schema)
    assert findings
    assert declarable(findings, KEY, _TOP) is top_only
    assert declarable(findings, KEY, _TWO) is two


def test_the_shape_is_read_from_path_segments_not_their_text():
    # Not a schema the walk produces, but a path is data: `$defs` at the
    # root's first segment is never `properties`.
    finding = Finding(("$defs", "x", "properties", "$a"), "$a", OTHER_CHAR, ("$",))
    assert declarable((finding,), KEY, _TWO) is True
    finding = Finding(("properties", "x", "items", "$a"), "$a", OTHER_CHAR, ("$",))
    assert declarable((finding,), KEY, _TWO) is True
