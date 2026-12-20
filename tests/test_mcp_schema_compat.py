"""Property names some model APIs refuse: phase B of the schema-compat design.

``docs/design/mcp-tool-schema-compat.md`` §3, §7. The check is a report: every
test that registers a tool also checks that the tool is still offered as is
(no rule here applies to the test endpoint; phase C's exclusion is tested in
``tests/test_mcp_schema_exclusion.py``).
Tools are real ``mcp.types.Tool`` models; registration and ``/mcp verbose``
run against a real stdio server (``tests/support/changing_tools_mcp_server.py``).
"""

from __future__ import annotations

import logging
import time
from types import SimpleNamespace
from typing import Any, Dict

import mcp.types
import pytest

from agentao.mcp import schema_compat
from agentao.mcp._compat import field
from agentao.mcp.schema_compat import (
    EMPTY,
    MAX_DEPTH,
    NON_ASCII,
    OTHER_CHAR,
    TOO_DEEP,
    TOO_LONG,
    describe,
    find_undeclarable,
    format_path,
    one_line,
)
from agentao.mcp.tool import McpTool
from agentao.tooling.mcp_tools import refresh_mcp_tools

from tests.support.changing_tools_mcp_server import changing_tools_server
from tests.support.tools import make_dummy_agent

LOGGER = "test.mcp_schema_compat"


def _obj(**props: Any) -> Dict[str, Any]:
    return {"type": "object", "properties": props}


S = {"type": "string"}


def _names(schema: Any):
    return [(f.path, f.category) for f in find_undeclarable(schema)]


# ── the walk ────────────────────────────────────────────────────────────────


def test_a_clean_schema_has_no_findings():
    assert find_undeclarable(_obj(q=S, **{"a.b-c_1": S})) == ()


def test_top_level_nested_and_defs_names_are_found():
    schema = {
        "type": "object",
        "properties": {
            "$vectorSearch": S,
            "filter": _obj(**{"StartTime<": S}),
        },
        "$defs": {"Range": _obj(**{"end<": S})},
    }
    assert _names(schema) == [
        (("properties", "$vectorSearch"), OTHER_CHAR),
        (("properties", "filter", "properties", "StartTime<"), OTHER_CHAR),
        (("$defs", "Range", "properties", "end<"), OTHER_CHAR),
    ]


@pytest.mark.parametrize("keyword", ["allOf", "anyOf", "oneOf", "prefixItems"])
def test_each_schema_list_is_walked(keyword):
    schema = {keyword: [_obj(ok=S), _obj(**{"bad$": S})]}
    assert _names(schema) == [((keyword, "1", "properties", "bad$"), OTHER_CHAR)]


def test_items_in_both_forms_and_additional_properties_are_walked():
    schema = _obj(
        rows={"type": "array", "items": _obj(**{"a$": S})},
        pair={"type": "array", "items": [S, _obj(**{"b$": S})]},
        extra={"type": "object", "additionalProperties": _obj(**{"c$": S})},
    )
    assert [f.name for f in find_undeclarable(schema)] == ["a$", "b$", "c$"]


@pytest.mark.parametrize("definition", ["default", "enum", "const", "properties", "examples"])
def test_a_definition_named_like_a_data_keyword_is_still_walked(definition):
    # pi's walk skips these keys wherever they appear, so it misses all of these.
    schema = {
        "$defs": {definition: _obj(**{"$vectorSearch": S})},
        "properties": {"q": {"$ref": f"#/$defs/{definition}"}},
    }
    assert _names(schema) == [(("$defs", definition, "properties", "$vectorSearch"), OTHER_CHAR)]


def test_a_pattern_properties_value_named_default_is_walked_but_its_key_is_not_a_name():
    schema = {"patternProperties": {"default": _obj(**{"x<": S}), "^[$]+$": S}}
    assert _names(schema) == [(("patternProperties", "default", "properties", "x<"), OTHER_CHAR)]


def test_data_is_not_walked():
    schema = _obj(
        mode={"enum": [{"properties": {"$bad": 1}}]},
        when={"const": {"properties": {"$bad": 1}}},
        q={"default": {"properties": {"$bad": 1}}, "examples": [{"properties": {"$x": 1}}]},
    )
    schema["x-vendor"] = {"properties": {"$bad": S}}
    assert find_undeclarable(schema) == ()


def test_definition_names_are_not_property_names():
    assert find_undeclarable({"$defs": {"$weird name<": S}, "definitions": {"查询": S}}) == ()


@pytest.mark.parametrize("schema", [True, False, None, [1, 2], "string", 3])
def test_a_schema_that_is_not_a_dict_has_no_findings(schema):
    assert find_undeclarable(schema) == ()


def test_a_boolean_subschema_is_fine():
    assert find_undeclarable(_obj(anything=True, nothing=False)) == ()


@pytest.mark.parametrize(
    "name, expected",
    [
        ("$vectorSearch", [(OTHER_CHAR, ("$",))]),
        ("a b:c", [(OTHER_CHAR, (" ", ":"))]),
        ("查询", [(NON_ASCII, ())]),
        ("x" * 64, []),
        ("x" * 65, [(TOO_LONG, ())]),
        ("", [(EMPTY, ())]),
        # ``$`` in a pattern also matches before a trailing newline; fullmatch does not.
        ("q\n", [(OTHER_CHAR, ("\n",))]),
        ("$" + "查" * 70, [(OTHER_CHAR, ("$",)), (NON_ASCII, ()), (TOO_LONG, ())]),
    ],
)
def test_each_category_is_reported_on_its_own(name, expected):
    found = find_undeclarable(_obj(**{name: S}))
    assert [(f.category, f.chars) for f in found] == expected


def test_a_dotted_name_stays_one_segment():
    (found,) = find_undeclarable(_obj(**{"filter.StartTime<": S}))
    assert found.path == ("properties", "filter.StartTime<")
    assert format_path(found.path) == "/properties/filter.StartTime<"
    assert format_path(("properties", "a/b~c")) == "/properties/a~1b~0c"


def _nested(depth: int, leaf: str) -> Dict[str, Any]:
    schema: Dict[str, Any] = _obj(**{leaf: S})
    for _ in range(depth):
        schema = _obj(child=schema)
    return schema


def test_a_deep_schema_is_reported_once_and_does_not_recurse():
    found = find_undeclarable(_nested(600, "$deep"))
    assert [f.category for f in found] == [TOO_DEEP]


def test_a_bad_name_just_inside_the_cap_is_found():
    found = find_undeclarable(_nested(MAX_DEPTH - 1, "$deep"))
    assert [f.name for f in found] == ["$deep"]


# ── display ─────────────────────────────────────────────────────────────────


def test_one_line_escapes_controls_and_keeps_readable_text():
    assert one_line("a\nb\x1b[31m查询\U000E0041") == "a\\u000ab\\u001b[31m查询\\U000e0041"


def test_describe_caps_the_list_and_the_path():
    schema = _obj(**{f"bad{i}$": S for i in range(8)}, **{"x" * 300 + "$": S})
    shown, left_out = describe(find_undeclarable(schema))
    # Eight names, the last long one in two categories: ten findings.
    assert len(shown) == 5 and left_out == 5
    long_shown, _ = describe(find_undeclarable(_obj(**{"y" * 300 + "$": S})))
    assert len(long_shown[0].split(" (")[0]) == 120


def test_describe_never_returns_a_line_break():
    shown, _ = describe(find_undeclarable(_obj(**{"a\nb": S})))
    assert "\n" not in shown[0] and "\\u000a" in shown[0]


@pytest.mark.parametrize(
    "path, where",
    [
        (("properties", "$x"), schema_compat.TOP_LEVEL),
        (("properties", "filter", "properties", "$x"), schema_compat.NESTED),
        (("properties", "a", "properties", "b", "properties", "$x"), schema_compat.NESTED),
        (("$defs", "Range", "properties", "$x"), schema_compat.ELSEWHERE),
        (("properties", "list", "items", "properties", "$x"), schema_compat.ELSEWHERE),
        (("allOf", "0", "properties", "$x"), schema_compat.ELSEWHERE),
        # A property literally named "properties" is still one level down.
        (("properties", "properties", "properties", "$x"), schema_compat.NESTED),
    ],
)
def test_placement(path, where):
    assert schema_compat.placement(path) == where


def test_the_walk_places_each_finding():
    schema = _obj(**{"$top": S, "filter": _obj(**{"$nested": S})})
    schema["$defs"] = {"R": _obj(**{"$def": S})}
    by_name = {f.name: f.placement for f in find_undeclarable(schema)}
    assert by_name == {"$top": "top level", "$nested": "nested", "$def": "elsewhere"}


def test_describe_shows_top_level_findings_first():
    schema = _obj(filter=_obj(**{f"n{i}$": S for i in range(6)}), **{"$top": S})
    shown, left_out = describe(find_undeclarable(schema))
    assert shown[0] == "/properties/$top (other_char '$'; top level)"
    assert left_out == 2


def test_has_top_level():
    assert schema_compat.has_top_level(find_undeclarable(_obj(**{"$x": S})))
    assert not schema_compat.has_top_level(find_undeclarable(_obj(f=_obj(**{"$x": S}))))
    assert not schema_compat.has_top_level(None)


# ── the wrapper's snapshot ──────────────────────────────────────────────────


def _tool(schema: Any, name: str = "search") -> McpTool:
    return McpTool("srv", mcp.types.Tool(name=name, inputSchema=schema), call_fn=None)


def test_the_sdk_object_changing_later_reaches_neither_parameters_nor_findings():
    sdk = mcp.types.Tool(name="search", inputSchema=_obj(q=S))
    tool = McpTool("srv", sdk, call_fn=None)
    # mcp 2.x names the attribute ``input_schema``.
    field(sdk, "inputSchema", "input_schema")["properties"]["$late"] = S
    assert "$late" not in tool.parameters["properties"]
    assert tool.schema_findings == ()


def test_findings_describe_the_parameters_sent():
    tool = _tool(_obj(**{"$vectorSearch": S}))
    assert [f.name for f in tool.schema_findings] == ["$vectorSearch"]
    assert tool.to_openai_format()["function"]["parameters"]["properties"] == {"$vectorSearch": S}
    assert tool.schema_check_error is None


def test_parameters_still_fills_in_a_missing_type():
    tool = _tool({"properties": {"q": S}})
    assert tool.parameters["type"] == "object"


def test_a_schema_too_deep_to_copy_is_registered_unchecked():
    # Builds as an SDK model, but ``copy.deepcopy`` exhausts the stack. (No
    # ``json.dumps`` check: whether the C encoder manages 1050 levels depends
    # on the Python version — 3.10 and 3.11 raise, 3.12 does not.)
    deep: Dict[str, Any] = {}
    for _ in range(525):
        deep = {"properties": {"c": deep}}
    tool = _tool(deep)
    assert tool.schema_findings is None
    assert tool.schema_check_error == "RecursionError"
    assert tool.parameters["type"] == "object"


def test_a_failing_check_leaves_the_tool_usable(monkeypatch):
    def boom(_schema):
        raise ValueError("check broke")

    monkeypatch.setattr("agentao.mcp.tool.find_undeclarable", boom)
    tool = _tool(_obj(q=S))
    assert tool.schema_findings is None
    assert tool.schema_check_error == "ValueError"
    assert tool.parameters["properties"] == {"q": S}


# ── registration and /mcp verbose, against a real server ───────────────────


pytestmark_live = pytest.mark.usefixtures("isolated_home", "isolated_skill_dirs")


def _entry(name: str, schema: Dict[str, Any]) -> Dict[str, Any]:
    return {"name": name, "description": "", "inputSchema": schema}


def _agent(tmp_path, servers):
    return make_dummy_agent(
        tmp_path, extra_mcp_servers=servers, logger=logging.getLogger(LOGGER),
    )


def _warnings(caplog):
    return [
        r.getMessage() for r in caplog.records
        if r.name == LOGGER and r.levelno == logging.WARNING
        and "property names" in r.getMessage()
    ]


@pytestmark_live
def test_a_tool_with_a_bad_name_is_registered_offered_and_reported_once(tmp_path, caplog):
    bad = _entry("vector", _obj(**{"$vectorSearch": S, "a\nb": S}))
    config, _marks = changing_tools_server(tmp_path, [bad, _entry("plain", _obj(q=S))])
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        agent = _agent(tmp_path, {"srv": config})
    try:
        offered = {
            t["function"]["name"]: t["function"]["parameters"]
            for t in agent.tools.to_openai_format()
        }
        assert "$vectorSearch" in offered["mcp_srv_vector"]["properties"]
        assert "mcp_srv_plain" in offered
        (warning,) = _warnings(caplog)
        assert "mcp_srv_vector" in warning and "'srv'" in warning
        assert "/properties/$vectorSearch (other_char '$'; top level)" in warning
        assert "likely cause" in warning
        assert "\n" not in warning and "a\\u000ab" in warning
    finally:
        agent.close()


@pytestmark_live
def test_a_tool_with_nested_names_only_gets_the_milder_report(tmp_path, caplog, capsys):
    from agentao.cli.commands.mcp import handle_mcp_command

    nested = _entry("nested", _obj(filter=_obj(**{"StartTime<": S})))
    config, _marks = changing_tools_server(tmp_path, [nested])
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        agent = _agent(tmp_path, {"srv": config})
    try:
        (warning,) = _warnings(caplog)
        assert "none in its top-level properties" in warning
        assert "/properties/filter/properties/StartTime< (other_char '<'; nested)" in warning
        assert "likely cause" not in warning
        handle_mcp_command(SimpleNamespace(agent=agent), "verbose")
        out = " ".join(capsys.readouterr().out.split())
        assert "Property names below the top level in mcp_srv_nested:" in out
        assert "Property names some model APIs refuse" not in out
    finally:
        agent.close()


@pytestmark_live
def test_a_refresh_checks_the_new_list(tmp_path, caplog):
    config, _marks = changing_tools_server(
        tmp_path, [_entry("plain", _obj(q=S))], refresh_tools=True,
    )
    agent = _agent(tmp_path, {"srv": config})
    try:
        with caplog.at_level(logging.WARNING, logger=LOGGER):
            agent.mcp_manager.call_tool(
                "srv", "change", {"tools": [_entry("late", _obj(**{"查询": S}))]},
            )
            client = agent.mcp_manager.get_client("srv")
            deadline = time.monotonic() + 5.0
            while not client.tools_stale and time.monotonic() < deadline:
                time.sleep(0.01)
            assert refresh_mcp_tools(agent) is True
        (warning,) = _warnings(caplog)
        assert "mcp_srv_late" in warning and "non_ascii" in warning
        assert "mcp_srv_late" in agent.tools.tools
    finally:
        agent.close()


@pytestmark_live
def test_mcp_verbose_lists_the_names_escaped_once(tmp_path, capsys):
    from agentao.cli.commands.mcp import handle_mcp_command

    bad = _entry("vector", _obj(**{"$vectorSearch": S, "[bold]x[/bold]": S}))
    config, _marks = changing_tools_server(tmp_path, [bad, _entry("plain", _obj(q=S))])
    agent = _agent(tmp_path, {"srv": config})
    try:
        handle_mcp_command(SimpleNamespace(agent=agent), "verbose")
        out = " ".join(capsys.readouterr().out.split())
        assert "Property names some model APIs refuse in mcp_srv_vector:" in out
        assert "/properties/$vectorSearch (other_char '$'; top level)" in out
        # Shown literally: escaped once, so neither styled nor backslashed.
        # The ``/`` is JSON-Pointer escaped as ``~1``.
        assert "/properties/[bold]x[~1bold]" in out
        assert "\\[bold]" not in out
        assert "mcp_srv_plain:" not in out
    finally:
        agent.close()


def test_the_module_imports_only_the_standard_library():
    import ast
    import sys

    tree = ast.parse(open(schema_compat.__file__, encoding="utf-8").read())
    roots = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            roots.add(node.module.split(".")[0])
    assert roots <= set(sys.stdlib_module_names) | {"__future__"}
