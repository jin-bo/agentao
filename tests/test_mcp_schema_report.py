"""Phase C, step 3: what the report says about excluded tools (design D8, §9 R5).

On a key with verified rules, each reported name says what the rules say about
it (refused, accepted, not verified), read by the same path shapes as the
filter; an excluded tool is reported as not offered there, in ``agentao.log``
at registration and in ``/mcp verbose``; a change of the excluded set gets one
log line, and the CLI prints a short notice only when the set changes.

Registration and ``/mcp verbose`` run against a real stdio MCP server
(``tests/support/changing_tools_mcp_server.py``), over real ``mcp.types``.
"""

from __future__ import annotations

import logging
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List
from unittest.mock import MagicMock

import mcp.types
import pytest

from agentao import Agentao
from agentao.mcp.schema_compat import (
    OTHER_CHAR,
    TOO_DEEP,
    Finding,
    describe,
    find_undeclarable,
)
from agentao.mcp.schema_rules import (
    ACCEPTED,
    REFUSED,
    RULES,
    TOP_LEVEL_ONLY,
    TWO_STRUCTURES,
    UNVERIFIED,
    SchemaRule,
    finding_status,
    rules_for,
)
from agentao.mcp.tool import McpTool
from agentao.runtime.tool_availability import exclusion_change
from tests.support.changing_tools_mcp_server import changing_tools_server

S = {"type": "string"}
KEY = ("anthropic-messages", "https://api.anthropic.com", "claude-sonnet-5-5")
LOGGER = "test.mcp_schema_report"


def _obj(**props: Any) -> Dict[str, Any]:
    return {"type": "object", "properties": dict(props)}


#: Run 2's five rules alone: `$` and `<` the only characters covered.
RUN_2 = tuple(r for r in RULES if r.category != "other_char" or r.chars in (("$",), ("<",)))


def _status(schema: Any, key=KEY, rules=None) -> List[str]:
    kwargs = {} if rules is None else {"rules": rules}
    return [finding_status(f, key, **kwargs) for f in find_undeclarable(schema)]


# ── what a rule says about one finding ─────────────────────────────────────

@pytest.mark.parametrize("schema,expected", [
    # The R5 table.
    (_obj(**{"$vectorSearch": S}), [REFUSED]),
    (_obj(filter=_obj(**{"$vectorSearch": S})), [ACCEPTED]),
    (_obj(filter=_obj(range=_obj(**{"$vectorSearch": S}))), [UNVERIFIED]),
    ({"type": "object", "$defs": {"F": _obj(**{"$x": S})}}, [UNVERIFIED]),
    (_obj(list={"type": "array", "items": _obj(**{"$x": S})}), [UNVERIFIED]),
    ({"type": "object", "allOf": [_obj(**{"$x": S})]}, [UNVERIFIED]),
    # Run 3: each swept character at both depths.
    (_obj(**{"a:b": S}), [REFUSED]),
    (_obj(**{"a b": S}), [REFUSED]),
    (_obj(filter=_obj(**{"a:b": S})), [ACCEPTED]),
    # Every category run 2 probed, one object down.
    (_obj(filter=_obj(**{"查询": S})), [ACCEPTED]),
    (_obj(filter=_obj(**{"a" * 65: S})), [ACCEPTED]),
    (_obj(filter=_obj(**{"": S})), [ACCEPTED]),
    # Both characters accepted one down.
    (_obj(filter=_obj(**{"a:$b": S})), [ACCEPTED]),
    (_obj(**{"a:$b": S}), [REFUSED]),
])
def test_each_finding_reads_as_the_rules_say(schema, expected):
    assert _status(schema) == expected


@pytest.mark.parametrize("schema,expected", [
    (_obj(**{"a:b": S}), [UNVERIFIED]),
    (_obj(**{"a b": S}), [UNVERIFIED]),
    # `$` is accepted one down, `:` was never probed: not verified as a whole.
    (_obj(filter=_obj(**{"a:$b": S})), [UNVERIFIED]),
    # Refused for the `$`, whatever else the name holds.
    (_obj(**{"a:$b": S}), [REFUSED]),
])
def test_on_partial_evidence_an_unprobed_character_is_not_verified(schema, expected):
    """A key whose evidence covers `$` and `<` only: run 2's rules alone."""
    assert _status(schema, rules=RUN_2) == expected


def test_a_name_in_two_categories_gets_a_status_for_each():
    # `$查` at the top: both its categories are refused there.
    assert _status(_obj(**{"$查": S})) == [REFUSED, REFUSED]
    # One down: both accepted.
    assert _status(_obj(f=_obj(**{"$查": S}))) == [ACCEPTED, ACCEPTED]


@pytest.mark.parametrize("key", [
    None,
    (KEY[0], KEY[1], "claude-opus-5-5"),
    (KEY[0], "https://gateway.example", KEY[2]),
    list(KEY),
])
def test_without_rules_for_the_key_there_is_no_status(key):
    assert rules_for(key) == ()
    assert _status(_obj(**{"$x": S}), key=key) == [None]


def test_too_deep_has_no_status():
    finding = Finding(("properties", "a"), "", TOO_DEEP)
    assert finding_status(finding, KEY) is None


def test_a_two_structures_rule_refuses_one_down_and_verifies_nothing_as_accepted():
    rules = [SchemaRule(*KEY, OTHER_CHAR, ("$",), TWO_STRUCTURES, "d")]
    assert _status(_obj(f=_obj(**{"$x": S})), rules=rules) == [REFUSED]
    assert _status(_obj(f=_obj(g=_obj(**{"$x": S}))), rules=rules) == [UNVERIFIED]


def test_accepted_needs_a_top_level_rule_for_that_character():
    rules = [SchemaRule(*KEY, OTHER_CHAR, ("<",), TOP_LEVEL_ONLY, "d")]
    assert _status(_obj(f=_obj(**{"$x": S})), rules=rules) == [UNVERIFIED]
    assert _status(_obj(f=_obj(**{"<x": S})), rules=rules) == [ACCEPTED]


def test_describe_adds_the_status():
    findings = find_undeclarable(_obj(filter=_obj(**{"$n": S}), **{"$t": S}))
    shown, _ = describe(findings, status=lambda f: finding_status(f, KEY))
    assert shown == [
        f"/properties/$t (other_char '$'; top level; {REFUSED})",
        f"/properties/filter/properties/$n (other_char '$'; nested; {ACCEPTED})",
    ]
    # No status, or a status that answers None: phase B's text.
    assert describe(findings)[0][0] == "/properties/$t (other_char '$'; top level)"
    assert describe(findings, status=lambda f: None)[0][0] == describe(findings)[0][0]


# ── what changed ───────────────────────────────────────────────────────────

def test_exclusion_change_counts_only_registered_tools_as_back():
    left, back = exclusion_change({"a", "b", "gone"}, {"b", "c"}, registered={"a", "b", "c"})
    assert left == {"c"}
    assert back == {"a"}  # `gone` was unregistered by a refresh: not back
    assert exclusion_change({"a"}, {"a"}, {"a"}) == (frozenset(), frozenset())


# ── a real agent ───────────────────────────────────────────────────────────

pytestmark_live = pytest.mark.usefixtures("isolated_home", "isolated_skill_dirs", "isolated_cwd")


def _entry(name: str, schema: Dict[str, Any]) -> Dict[str, Any]:
    return {"name": name, "description": "", "inputSchema": schema}


def _agent(tmp_path: Path, servers=None, **kw: Any) -> Agentao:
    args = dict(
        working_directory=tmp_path, api_key="k",
        base_url="https://api.anthropic.com/v1", model="claude-sonnet-5-5",
        api_format="anthropic-messages", logger=logging.getLogger(LOGGER),
    )
    if servers:
        args["extra_mcp_servers"] = servers
    args.update(kw)
    return Agentao(**args)


@pytest.fixture
def run_2_only(monkeypatch):
    """The rule table as run 2 left it: `$` and `<` the only characters. The
    report paths for a top-level name nobody probed need a key like that."""
    from agentao.mcp import schema_rules

    monkeypatch.setattr(schema_rules, "RULES", RUN_2)


def _schema_logs(caplog) -> List[str]:
    return [
        r.getMessage() for r in caplog.records
        if r.name == LOGGER and "MCP: tool" in r.getMessage()
    ]


ENTRIES = [
    _entry("refused", _obj(**{"$vectorSearch": S})),
    _entry("nested", _obj(filter=_obj(**{"$vectorSearch": S}))),
    _entry("colon", _obj(**{"a:b": S})),
    _entry("plain", _obj(q=S)),
]


@pytestmark_live
def test_registration_logs_what_the_endpoint_does_with_each_tool(tmp_path, caplog, run_2_only):
    config, _ = changing_tools_server(tmp_path, ENTRIES)
    with caplog.at_level(logging.INFO, logger=LOGGER):
        agent = _agent(tmp_path, {"srv": config})
    try:
        logs = {m.split()[2]: m for m in _schema_logs(caplog)}
        refused = logs["mcp_srv_refused"]
        assert "is not offered on this endpoint" in refused
        assert "other_char '$', by a rule verified 2026-12-13" in refused
        assert f"(other_char '$'; top level; {REFUSED})" in refused
        nested = logs["mcp_srv_nested"]
        assert "It is offered." in nested and ACCEPTED in nested
        colon = logs["mcp_srv_colon"]
        assert "not verified on this endpoint" in colon and "likely cause" in colon
        assert "mcp_srv_plain" not in logs
        levels = {r.getMessage().split()[2]: r.levelno for r in caplog.records
                  if r.name == LOGGER and "MCP: tool" in r.getMessage()}
        assert levels["mcp_srv_nested"] == logging.INFO
        assert levels["mcp_srv_refused"] == levels["mcp_srv_colon"] == logging.WARNING
    finally:
        agent.close()


@pytestmark_live
def test_on_a_key_without_rules_the_report_is_phase_bs(tmp_path, caplog):
    config, _ = changing_tools_server(tmp_path, ENTRIES)
    with caplog.at_level(logging.INFO, logger=LOGGER):
        agent = _agent(tmp_path, {"srv": config}, model="claude-opus-5-5")
    try:
        logs = {m.split()[2]: m for m in _schema_logs(caplog)}
        assert "likely cause" in logs["mcp_srv_refused"]
        assert "not offered on this endpoint" not in logs["mcp_srv_refused"]
        assert "(other_char '$'; top level)" in logs["mcp_srv_refused"]
        assert "none in its top-level properties" in logs["mcp_srv_nested"]
    finally:
        agent.close()


def _verbose(agent: Agentao, capsys) -> str:
    from agentao.cli.commands.mcp import handle_mcp_command

    handle_mcp_command(SimpleNamespace(agent=agent), "verbose")
    return " ".join(capsys.readouterr().out.split())


@pytestmark_live
def test_mcp_verbose_names_the_excluded_tool_and_each_names_status(tmp_path, capsys, run_2_only):
    config, _ = changing_tools_server(tmp_path, ENTRIES)
    agent = _agent(tmp_path, {"srv": config})
    try:
        out = _verbose(agent, capsys)
        assert (
            "Not offered on this endpoint: mcp_srv_refused (a rule verified "
            "2026-12-13 refuses other_char '$' here):"
        ) in out
        assert f"/properties/$vectorSearch (other_char '$'; top level; {REFUSED})" in out
        assert "Property names in mcp_srv_nested:" in out and ACCEPTED in out
        assert "Top-level property names not verified on this endpoint in mcp_srv_colon:" in out
        tools_line = next(
            part for part in out.split("•") if part.strip().startswith("Tools")
        )
        assert "refused" not in tools_line
        assert "nested" in tools_line and "plain" in tools_line
        # Another model: phase B's lines, and the tool is listed as offered.
        agent.llm.model = "claude-opus-5-5"
        out = _verbose(agent, capsys)
        assert "Not offered on this endpoint" not in out
        assert "Property names some model APIs refuse in mcp_srv_refused" in out
        tools_line = next(
            part for part in out.split("•") if part.strip().startswith("Tools")
        )
        assert "refused" in tools_line
    finally:
        agent.close()


# ── a change of the excluded set: the log line and the CLI notice ──────────

def _mcp(name: str, schema: Any) -> McpTool:
    return McpTool(
        "demo", mcp.types.Tool(name=name, inputSchema=schema), call_fn=lambda *a: "", trusted=True,
    )


def _notices(monkeypatch) -> List[str]:
    from agentao.cli import input_loop

    printed: List[str] = []
    monkeypatch.setattr(
        input_loop.console, "print",
        lambda *a, **k: printed.append(" ".join(str(a[0]).split()) if a else ""),
    )
    return printed


@pytestmark_live
def test_the_cli_says_when_the_excluded_set_changes_and_only_then(tmp_path, monkeypatch, caplog):
    from agentao.cli.input_loop import _report_tool_exclusions

    printed = _notices(monkeypatch)
    agent = _agent(tmp_path)
    cli = SimpleNamespace(agent=agent)
    try:
        agent.tools.register(_mcp("search", _obj(**{"$v": S})), origin="mcp")
        agent.tools.register(_mcp("lookup", _obj(**{"<v": S})), origin="mcp")
        _report_tool_exclusions(cli)
        assert printed == [
            "[warning]MCP: 2 tools unavailable on this endpoint. Run /mcp verbose for details.[/warning]"
        ]
        _report_tool_exclusions(cli)  # nothing changed: nothing printed
        assert len(printed) == 1

        with caplog.at_level(logging.WARNING, logger=LOGGER):
            agent.llm.model = "claude-opus-5-5"
            _report_tool_exclusions(cli)
        assert printed[-1] == "[cyan]MCP: 2 tools are available again.[/cyan]"
        line = [r.getMessage() for r in caplog.records if "changed" in r.getMessage()][-1]
        assert "Left out: none" in line
        assert "Offered again: mcp_demo_lookup, mcp_demo_search" in line

        agent.llm.model = "claude-sonnet-5-5"
        _report_tool_exclusions(cli)
        assert printed[-1].startswith("[warning]MCP: 2 tools unavailable")
        # A refresh removes one excluded tool: it is not "available again".
        agent.tools.unregister("mcp_demo_lookup")
        _report_tool_exclusions(cli)
        assert len(printed) == 3
        agent.llm.model = "claude-opus-5-5"
        _report_tool_exclusions(cli)
        assert printed[-1] == "[cyan]MCP: 1 tool is available again.[/cyan]"
    finally:
        agent.close()


def _changed(caplog) -> List[str]:
    return [
        r.getMessage() for r in caplog.records
        if r.name == LOGGER and "tools not offered on this endpoint changed" in r.getMessage()
    ]


@pytestmark_live
def test_registration_is_the_baseline_of_the_change_log(tmp_path, caplog):
    config, _ = changing_tools_server(tmp_path, [_entry("refused", _obj(**{"$v": S}))])
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        agent = _agent(tmp_path, {"srv": config})
        try:
            agent._tool_availability()
            agent._tool_availability()
        finally:
            agent.close()
    # Registration logged it as not offered; nothing changed since.
    assert _changed(caplog) == []


@pytestmark_live
@pytest.mark.parametrize("registered_on,first_request_on,left,back", [
    ("claude-opus-5-5", "claude-sonnet-5-5", "mcp_srv_refused", "none"),
    ("claude-sonnet-5-5", "claude-opus-5-5", "none", "mcp_srv_refused"),
])
def test_a_switch_before_the_first_request_is_logged(
    tmp_path, caplog, registered_on, first_request_on, left, back,
):
    config, _ = changing_tools_server(tmp_path, [_entry("refused", _obj(**{"$v": S}))])
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        agent = _agent(tmp_path, {"srv": config}, model=registered_on)
        try:
            agent.set_model(first_request_on)
            agent._tool_availability()
        finally:
            agent.close()
    [line] = _changed(caplog)
    assert f"Left out: {left}." in line and f"Offered again: {back} " in line


@pytestmark_live
def test_a_host_takeover_announces_nothing_and_its_end_compares_with_before(
    tmp_path, monkeypatch, caplog,
):
    from agentao.cli.input_loop import _report_tool_exclusions

    printed = _notices(monkeypatch)
    config, _ = changing_tools_server(tmp_path, [_entry("refused", _obj(**{"$v": S}))])
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        agent = _agent(tmp_path, {"srv": config})
        cli = SimpleNamespace(agent=agent)
        try:
            _report_tool_exclusions(cli)
            assert printed == [
                "[warning]MCP: 1 tool unavailable on this endpoint. Run /mcp verbose for details.[/warning]"
            ]
            for tools in ([], [{"name": "x"}]):
                agent.llm.extra_body = {"tools": tools}
                _report_tool_exclusions(cli)
                agent._tool_availability()
            assert len(printed) == 1  # nothing "available again"
            # The takeover ends on the same key: nothing changed.
            agent.llm.extra_body = {}
            _report_tool_exclusions(cli)
            agent._tool_availability()
            assert len(printed) == 1
            # It ends on another model: that is a change, against the set before.
            agent.llm.extra_body = {"tools": []}
            _report_tool_exclusions(cli)
            agent.llm.extra_body = {"model": "claude-opus-5-5"}
            _report_tool_exclusions(cli)
            agent._tool_availability()
        finally:
            agent.close()
    assert printed[-1] == "[cyan]MCP: 1 tool is available again.[/cyan]"
    [line] = _changed(caplog)
    assert "Offered again: mcp_srv_refused" in line


@pytestmark_live
def test_verbose_never_says_both_offered_and_not(tmp_path, capsys, monkeypatch):
    """A decision that raises keeps the tool (``excluded_names``); the report
    says the same as the request: listed in Tools, and not "not offered"."""
    config, _ = changing_tools_server(tmp_path, [_entry("refused", _obj(**{"$v": S}))])
    agent = _agent(tmp_path, {"srv": config})
    try:
        def boom(self, key):
            raise RuntimeError("broke")

        monkeypatch.setattr(McpTool, "declarable", boom)
        out = _verbose(agent, capsys)
        sent = [t["function"]["name"] for t in agent.tools.to_openai_format(
            key=agent._tool_availability().key,
        )]
        assert "mcp_srv_refused" in sent
        assert "Not offered on this endpoint" not in out
        assert "Could not decide whether mcp_srv_refused is offered on this endpoint; it is offered" in out
        tools_line = next(p for p in out.split("•") if p.strip().startswith("Tools"))
        assert "refused" in tools_line
    finally:
        agent.close()


@pytestmark_live
def test_a_registration_decision_that_raises_is_logged_as_offered(tmp_path, caplog, monkeypatch):
    def boom(self, key):
        raise RuntimeError("broke")

    monkeypatch.setattr(McpTool, "declarable", boom)
    config, _ = changing_tools_server(tmp_path, [_entry("refused", _obj(**{"$v": S}))])
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        agent = _agent(tmp_path, {"srv": config})
    try:
        [log] = _schema_logs(caplog)
        assert "could not decide whether it is offered on this endpoint; it is offered" in log
        assert "not offered on this endpoint" not in log.replace("whether it is offered", "")
    finally:
        agent.close()


def test_the_refusing_finding_is_never_folded_away():
    from agentao.mcp.schema_rules import refusing_rule

    schema = _obj(**{f"a:{i}": S for i in range(5)}, **{"$blocked": S})
    findings = find_undeclarable(schema)
    refused, _rule = refusing_rule(findings, KEY, RUN_2)
    shown, left_out = describe(findings, status=lambda f: finding_status(f, KEY, RUN_2), pin=refused)
    assert len(shown) == 5 and left_out == 1
    assert shown[0] == f"/properties/$blocked (other_char '$'; top level; {REFUSED})"
    # Without a pin, document order decides and the refused one folds away.
    assert all("$blocked" not in line for line in describe(findings)[0])


@pytestmark_live
def test_the_report_shows_the_refusing_name_first(tmp_path, caplog, capsys, run_2_only):
    props = {f"a:{i}": S for i in range(5)}
    props["$blocked"] = S
    config, _ = changing_tools_server(tmp_path, [_entry("many", {"type": "object", "properties": props})])
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        agent = _agent(tmp_path, {"srv": config})
    try:
        [log] = _schema_logs(caplog)
        assert "Names: /properties/$blocked (other_char '$'; top level; refused" in log
        out = _verbose(agent, capsys)
        assert "here): /properties/$blocked (other_char '$'; top level; refused" in out
    finally:
        agent.close()


def test_a_stand_in_agent_prints_nothing(monkeypatch):
    from agentao.cli.input_loop import _report_tool_exclusions

    printed = _notices(monkeypatch)
    _report_tool_exclusions(SimpleNamespace(agent=MagicMock()))
    _report_tool_exclusions(SimpleNamespace(agent=None))
    assert printed == []


@pytestmark_live
def test_a_tool_a_refresh_adds_is_logged_once(tmp_path, caplog):
    import time

    from agentao.tooling.mcp_tools import refresh_mcp_tools

    config, _ = changing_tools_server(tmp_path, [_entry("plain", _obj(q=S))], refresh_tools=True)
    agent = _agent(tmp_path, {"srv": config})
    try:
        with caplog.at_level(logging.WARNING, logger=LOGGER):
            agent.mcp_manager.call_tool(
                "srv", "change", {"tools": [_entry("late", _obj(**{"$v": S}))]},
            )
            client = agent.mcp_manager.get_client("srv")
            deadline = time.monotonic() + 5.0
            while not client.tools_stale and time.monotonic() < deadline:
                time.sleep(0.01)
            assert refresh_mcp_tools(agent) is True
            agent._tool_availability()
        [log] = [m for m in _schema_logs(caplog) if "mcp_srv_late" in m]
        assert "is not offered on this endpoint" in log
        # Registration said so; the next request's change line does not repeat it.
        assert _changed(caplog) == []
        assert "mcp_srv_late" in agent._tool_availability().excluded
    finally:
        agent.close()


# ── review round 2: one decision behind each report ────────────────────────

def _flaky_declarable(monkeypatch, fail_on: int, name: str = "mcp_srv_refused") -> Dict[str, int]:
    """Raise once, on the ``fail_on``-th decision about ``name`` only.

    The test server also registers its own ``change`` tool; counting every
    tool's decisions would put the failure on that one.
    """
    real = McpTool.declarable
    state = {"n": 0}

    def flaky(self, key):
        if self.name == name:
            state["n"] += 1
            if state["n"] == fail_on:
                raise RuntimeError("one-time failure")
        return real(self, key)

    monkeypatch.setattr(McpTool, "declarable", flaky)
    return state


@pytestmark_live
@pytest.mark.parametrize("fail_on,switch_to,registered_as,left,back", [
    # Registration's decision raises: logged as offered, so a request that
    # excludes it is a change.
    (1, None, "offered", "mcp_srv_refused", "none"),
    # The first request's decision raises after a switch to a model without
    # rules: registration logged it as not offered, now it is offered.
    (2, "claude-opus-5-5", "not offered", "none", "mcp_srv_refused"),
])
def test_the_baseline_is_what_registration_logged(
    tmp_path, caplog, monkeypatch, fail_on, switch_to, registered_as, left, back,
):
    _flaky_declarable(monkeypatch, fail_on)
    config, _ = changing_tools_server(tmp_path, [_entry("refused", _obj(**{"$v": S}))])
    with caplog.at_level(logging.WARNING, logger=LOGGER):
        agent = _agent(tmp_path, {"srv": config})
        try:
            [reg] = _schema_logs(caplog)
            if registered_as == "offered":
                assert "it is offered" in reg
                assert agent._logged_excluded == frozenset()
            else:
                assert "is not offered on this endpoint" in reg
                assert agent._logged_excluded == {"mcp_srv_refused"}
            if switch_to:
                agent.set_model(switch_to)
            avail = agent._tool_availability()
        finally:
            agent.close()
    assert ("mcp_srv_refused" in avail.excluded) is (left != "none")
    [line] = _changed(caplog)
    assert f"Left out: {left}." in line and f"Offered again: {back} " in line


@pytestmark_live
def test_one_verbose_report_decides_once_for_every_server(tmp_path, capsys, monkeypatch):
    from agentao.cli.commands import mcp_verbose
    from agentao.runtime import tool_availability

    a, _ = changing_tools_server(tmp_path / "a", [_entry("refused", _obj(**{"$v": S}))])
    b, _ = changing_tools_server(tmp_path / "b", [_entry("refused", _obj(**{"$v": S}))])
    agent = _agent(tmp_path, {"aaa": a, "bbb": b})
    try:
        real_compute = tool_availability.compute_availability
        computed = []

        def counting(registry, llm):
            computed.append(1)
            return real_compute(registry, llm)

        monkeypatch.setattr(tool_availability, "compute_availability", counting)
        # The model changes after the first server's lines: one report must
        # still say the same about both.
        real_detail = mcp_verbose.server_detail_lines
        seen = []

        def detail(cli, client, raw, avail=mcp_verbose._UNSET):
            lines = real_detail(cli, client, raw, avail)
            seen.append(client.name)
            agent.llm.model = "claude-opus-5-5"
            return lines

        monkeypatch.setattr(mcp_verbose, "server_detail_lines", detail)
        out = _verbose(agent, capsys)
    finally:
        agent.close()
    assert seen == ["aaa", "bbb"]
    assert len(computed) == 1
    assert "Not offered on this endpoint: mcp_aaa_refused" in out
    assert "Not offered on this endpoint: mcp_bbb_refused" in out


@pytestmark_live
def test_server_detail_lines_alone_takes_its_own_answer(tmp_path):
    from agentao.cli.commands.mcp_verbose import server_detail_lines

    config, _ = changing_tools_server(tmp_path, [_entry("refused", _obj(**{"$v": S}))])
    agent = _agent(tmp_path, {"srv": config})
    try:
        client = agent.mcp_manager.get_client("srv")
        lines = " ".join(server_detail_lines(SimpleNamespace(agent=agent), client, None))
    finally:
        agent.close()
    assert "Not offered on this endpoint" in lines
