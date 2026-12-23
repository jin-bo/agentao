"""Phase C, step 2: excluded MCP tools leave the request and cannot run (D6, D7).

``docs/design/mcp-tool-schema-compat.md`` §9 R2–R4. A tool whose schema has a
property name a verified rule says the endpoint refuses is left out of the
request's ``tools`` array, and a call to it is refused before the permission
engine is asked. It stays registered, so another key offers it again.

Every MCP tool here is a real ``McpTool`` over a real ``mcp.types.Tool``.
"""

from __future__ import annotations

import ast
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List

import mcp.types
import pytest

from agentao import Agentao
from agentao.llm.client import LLMClient
from agentao.mcp.tool import McpTool
from agentao.runtime.name_repair import repair_tool_name, spells_any
from agentao.runtime.tool_availability import (
    OFFER_ALL,
    ToolAvailability,
    compute_availability,
    effective_rule_key,
    host_supplies_tools,
)
from agentao.runtime.tool_planning import ToolCallPlanner
from agentao.runtime.tool_runner import ToolRunner
from agentao.tools.base import Tool, ToolRegistry

pytestmark = pytest.mark.usefixtures("isolated_cwd")

S = {"type": "string"}
KEY = ("anthropic-messages", "https://api.anthropic.com", "claude-sonnet-5-5")
REFUSED = {"type": "object", "properties": {"$vectorSearch": S}}
NESTED = {"type": "object", "properties": {"filter": {"type": "object", "properties": {"$x": S}}}}
ROOT = Path(__file__).resolve().parent.parent


def _llm(**kw: Any) -> LLMClient:
    args = dict(
        api_key="k", base_url="https://api.anthropic.com/v1",
        model="claude-sonnet-5-5", api_format="anthropic-messages", log_file=None,
    )
    args.update(kw)
    return LLMClient(**args)


class _Calls:
    """An MCP ``call_fn`` that records every call it gets."""

    def __init__(self) -> None:
        self.calls: List[Any] = []

    def __call__(self, server: str, tool: str, arguments: Dict[str, Any]) -> str:
        self.calls.append((server, tool, arguments))
        return "ran"


def _mcp(name: str, schema: Any, call_fn: Any = None) -> McpTool:
    return McpTool(
        "demo", mcp.types.Tool(name=name, inputSchema=schema), call_fn=call_fn or _Calls(),
        trusted=True,
    )


class _Plain(Tool):
    def __init__(self, name: str) -> None:
        super().__init__()
        self._name = name

    @property
    def name(self) -> str:
        return self._name

    @property
    def description(self) -> str:
        return "t"

    @property
    def parameters(self) -> Dict[str, Any]:
        return {"type": "object", "properties": {}}

    @property
    def requires_confirmation(self) -> bool:
        return False

    def execute(self, **kwargs: Any) -> str:
        return f"ran {self._name}"


def _names(tools: List[Dict[str, Any]]) -> List[str]:
    return [t["function"]["name"] for t in tools]


# ── D3: the key is the request's actual target ─────────────────────────────

@pytest.mark.parametrize("extra,expected", [
    (None, KEY),
    ({}, KEY),
    ({"metadata": {"a": 1}}, KEY),
    ({"model": "claude-opus-5-5"}, (KEY[0], KEY[1], "claude-opus-5-5")),
    ({"model": None}, None),
    ({"model": 5}, None),
    ({"model": ""}, None),
    ({"tools": []}, None),
    ({"tools": [{"name": "x"}], "model": "claude-sonnet-5-5"}, None),
])
def test_the_key_uses_the_model_the_request_names(extra, expected):
    assert effective_rule_key(_llm(extra_body=extra)) == expected


def test_a_host_model_override_moves_the_key_both_ways():
    # The configured model is verified but the request names another, and the
    # reverse: the request's own model decides.
    assert effective_rule_key(_llm(extra_body={"model": "other"}))[2] == "other"
    assert effective_rule_key(_llm(model="other", extra_body={"model": KEY[2]})) == KEY


@pytest.mark.parametrize("base_url,api_format,expected", [
    ("https://API.anthropic.com:443/v1/", "anthropic-messages", KEY[1]),
    ("https://api.anthropic.com", "anthropic-messages", KEY[1]),
    ("https://api.anthropic.com/v1", "openai-completions", "https://api.anthropic.com/v1"),
    ("https://api.anthropic.com/v1?tenant=A", "anthropic-messages", None),
    ("https://user:pw@api.anthropic.com", "anthropic-messages", None),
    ("https://api.anthropic.com/v1#x", "anthropic-messages", None),
])
def test_the_key_uses_the_canonical_base_url(base_url, api_format, expected):
    key = effective_rule_key(_llm(base_url=base_url, api_format=api_format))
    assert (key[1] if key else None) == expected


def test_a_host_tools_array_excludes_nothing():
    registry = ToolRegistry()
    registry.register(_mcp("search", REFUSED), origin="mcp")
    for tools in ([], [{"name": "x"}]):
        llm = _llm(extra_body={"tools": tools})
        assert host_supplies_tools(llm)
        avail = compute_availability(registry, llm)
        assert avail.host_tools and avail.excluded == frozenset() and avail.key is None
    assert compute_availability(registry, _llm()).excluded == {"mcp_demo_search"}


# ── D6: the registry and the request ───────────────────────────────────────

def _registry() -> ToolRegistry:
    registry = ToolRegistry()
    registry.register(_mcp("search", REFUSED), origin="mcp")
    registry.register(_mcp("nested", NESTED), origin="mcp")
    registry.register(_mcp("plain", {"type": "object", "properties": {"q": S}}), origin="mcp")
    registry.register(_Plain("read_file"), origin="builtin")
    return registry


def test_the_request_leaves_out_an_excluded_tool_for_its_key_only():
    registry = _registry()
    all_names = ["mcp_demo_nested", "mcp_demo_plain", "mcp_demo_search", "read_file"]
    assert _names(registry.to_openai_format()) == all_names
    assert _names(registry.to_openai_format(key=None)) == all_names
    assert "mcp_demo_search" not in _names(registry.to_openai_format(key=KEY))
    assert len(registry.to_openai_format(key=KEY)) == 3
    for other in (
        (KEY[0], "https://gateway.example", KEY[2]),
        (KEY[0], KEY[1], "claude-opus-5-5"),
        ("openai-completions", KEY[1], KEY[2]),
    ):
        assert _names(registry.to_openai_format(key=other)) == all_names
    # Still registered: nothing was removed.
    assert "mcp_demo_search" in registry.tools


def test_plan_mode_is_accepted_and_ignored():
    """Hosts pass it (docs/design/plan-mode-retirement.md §5)."""
    registry = _registry()
    registry.register(_Plain("plan_save"))
    without = registry.to_openai_format(key=KEY)
    assert "plan_save" in _names(without)
    for value in (True, False):
        assert registry.to_openai_format(plan_mode=value, key=KEY) == without


def test_only_mcp_tools_are_asked():
    class Declares(_Plain):
        def declarable(self, key):  # a host tool's own method, meaning anything
            return False

    registry = ToolRegistry()
    registry.register(Declares("host_thing"), origin="host")
    # An McpTool a host registered itself is a host tool.
    registry.register(_mcp("search", REFUSED), origin="host")
    assert registry.excluded_names(KEY) == frozenset()


def test_a_declarable_that_raises_offers_the_tool(monkeypatch, caplog):
    registry = _registry()

    def boom(self, key):
        raise RuntimeError("broke")

    monkeypatch.setattr(McpTool, "declarable", boom)
    assert registry.excluded_names(KEY) == frozenset()
    assert "offering it" in caplog.text


def test_only_an_answer_that_is_false_excludes(monkeypatch):
    registry = _registry()
    monkeypatch.setattr(McpTool, "declarable", lambda self, key: 0)
    assert registry.excluded_names(KEY) == frozenset()


def _to_openai_format_calls(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "to_openai_format"
            and not (isinstance(node.func.value, ast.Name) and node.func.value.id == "tool")
        ):
            yield node


def test_every_in_repo_registry_call_passes_its_key():
    """D6: a new call site must not leave the filter out by accident."""
    sites = []
    for path in sorted((ROOT / "agentao").rglob("*.py")):
        for call in _to_openai_format_calls(path):
            rel = f"{path.relative_to(ROOT)}:{call.lineno}"
            sites.append(rel)
            assert any(k.arg == "key" for k in call.keywords), f"{rel} passes no key="
    # The chat loop's two request builds and the token accounting.
    assert len(sites) == 3, sites


# ── D7: name resolution ────────────────────────────────────────────────────

@pytest.mark.parametrize("name,targets,expected", [
    ("deploy_tool", {"deployTool"}, True),
    ("deploy_tool", {"Deploy_tool", "DEPLOY_TOOL"}, True),  # ambiguous: still a hit
    ("deploy_tool", {"deploy"}, True),  # the suffix strip reads it as `deploy`
    ("deploy", {"deploy_tool"}, False),
    ("read_file", {"write_file"}, False),
    ("", {"x"}, False),
    ("x", set(), False),
])
def test_spells_any(name, targets, expected):
    assert spells_any(name, targets) is expected


def test_spells_any_answers_where_repair_cannot():
    # repair returns None for an ambiguous key: "no match" and "ambiguous"
    # look the same, which is why D7 needs its own predicate.
    assert repair_tool_name("deploy_tool", {"Deploy_tool", "DEPLOY_TOOL"}) is None
    assert spells_any("deploy_tool", {"Deploy_tool", "DEPLOY_TOOL"}) is True


def _d7_registry(offered: List[str], excluded: List[str]) -> ToolRegistry:
    registry = ToolRegistry()
    for name in offered + excluded:
        registry.register(_Plain(f"mcp_demo_{name}"), origin="mcp")
    return registry


def _tool_call(name: str, call_id: str = "c1"):
    return SimpleNamespace(
        id=call_id, type="function",
        function=SimpleNamespace(name=name, arguments="{}"),
    )


def _runner(registry: ToolRegistry) -> ToolRunner:
    import logging

    return ToolRunner(registry, None, SimpleNamespace(emit=lambda e: None),
                      logging.getLogger("test"))


#: (offered, excluded, call, expected): the name history keeps and, for the
#: planner, the tool that runs or ``None`` for a refusal (design §7).
D7_CASES = [
    (["deploy"], ["deployTool"], "deploy_tool", "deploy_tool", None),
    (["deploy_tool"], ["deploy"], "deploy_tool", "deploy_tool", "deploy_tool"),
    (["deploy_tool"], ["deployTool"], "deploy_tool", "deploy_tool", "deploy_tool"),
    (["deploy"], ["Deploy_tool", "DEPLOY_TOOL"], "deploy_tool", "deploy_tool", None),
    # An exact call to an excluded tool is refused and keeps its name.
    (["deploy"], ["deploy_tool"], "deploy_tool", "deploy_tool", None),
    # Repair still works onto an offered tool when no excluded name is spelled.
    (["deploy"], ["search"], "Deploy", "deploy", "deploy"),
]


@pytest.mark.parametrize("offered,excluded,call,history,runs", D7_CASES)
def test_d7_in_history_and_in_the_planner(offered, excluded, call, history, runs):
    registry = _d7_registry(offered, excluded)
    avail = ToolAvailability(KEY, frozenset(f"mcp_demo_{n}" for n in excluded))
    runner = _runner(registry)

    cleaned, _ = runner.normalize_tool_calls([_tool_call(f"mcp_demo_{call}")], availability=avail)
    assert cleaned[0].function.name == f"mcp_demo_{history}"

    planner = ToolCallPlanner(registry, None, runner._logger)
    result = planner.plan([_tool_call(f"mcp_demo_{call}")], availability=avail)
    if runs is None:
        assert result.plans == []
        [msg] = result.early_messages
        assert msg["name"] == f"mcp_demo_{call}"
        assert "not offered on this endpoint" in msg["content"]
    else:
        assert [p.function_name for p in result.plans] == [f"mcp_demo_{runs}"]


def test_without_exclusions_resolution_is_as_before():
    # `deploy_tool` reads as `deploy` through the suffix strip (the known
    # residual of name_repair), with nothing excluded.
    registry = _d7_registry(["deploy"], [])
    runner = _runner(registry)
    cleaned, _ = runner.normalize_tool_calls([_tool_call("mcp_demo_deploy_tool")])
    assert cleaned[0].function.name == "mcp_demo_deploy"
    plan = ToolCallPlanner(registry, None, runner._logger).plan([_tool_call("mcp_demo_deploy_tool")])
    assert [p.function_name for p in plan.plans] == ["mcp_demo_deploy"]


def test_not_found_lists_only_offered_tools():
    registry = _d7_registry(["deploy"], ["search"])
    avail = ToolAvailability(KEY, frozenset({"mcp_demo_search"}))
    planner = ToolCallPlanner(registry, None, _runner(registry)._logger)
    [msg] = planner.plan([_tool_call("nothing_like_it")], availability=avail).early_messages
    assert "not found" in msg["content"]
    assert "mcp_demo_deploy" in msg["content"] and "mcp_demo_search" not in msg["content"]
    # Unchanged without exclusions: the text `ToolRegistry.get` raised.
    [msg] = planner.plan([_tool_call("nothing_like_it", "c2")]).early_messages
    with pytest.raises(KeyError) as exc:
        registry.get("nothing_like_it")
    assert msg["content"] == str(exc.value)


def test_the_runner_asks_its_provider_and_survives_a_bad_one():
    registry = _d7_registry(["deploy"], ["search"])
    runner = _runner(registry)
    assert runner.resolve_availability() is OFFER_ALL
    avail = ToolAvailability(KEY, frozenset({"mcp_demo_search"}))
    runner.availability_provider = lambda: avail
    assert runner.resolve_availability() is avail
    runner.availability_provider = lambda: SimpleNamespace(excluded={"mcp_demo_deploy"})
    assert runner.resolve_availability() is OFFER_ALL

    def boom():
        raise RuntimeError("x")

    runner.availability_provider = boom
    assert runner.resolve_availability() is OFFER_ALL
    # An explicit answer wins over the provider.
    assert runner.resolve_availability(avail) is avail


# ── the whole path, on a real agent ────────────────────────────────────────

def _response(*, tool_calls=None, content=None):
    message = SimpleNamespace(content=content, tool_calls=tool_calls, reasoning_content=None)
    finish = "tool_calls" if tool_calls else "stop"
    return SimpleNamespace(
        choices=[SimpleNamespace(message=message, finish_reason=finish)],
        usage=None, model="m",
    )


def _agent(**kw: Any) -> Agentao:
    args = dict(
        api_key="k", base_url="https://api.anthropic.com/v1", model="claude-sonnet-5-5",
        api_format="anthropic-messages", working_directory=Path.cwd(),
    )
    args.update(kw)
    return Agentao(**args)


class _Script:
    """``agent._llm_call``: records each request's tools, plays the responses."""

    def __init__(self, responses: List[Any]) -> None:
        self.responses = list(responses)
        self.sent: List[List[str]] = []

    def __call__(self, messages, tools, token=None):
        self.sent.append(_names(tools))
        return self.responses.pop(0)


def test_an_excluded_tool_is_not_sent_and_a_call_to_it_never_runs(monkeypatch):
    agent = _agent(permission_mode="workspace-write")  # a real engine runs
    calls = _Calls()
    agent.tools.register(_mcp("search", REFUSED, calls), origin="mcp")
    agent.tools.register(_mcp("nested", NESTED, calls), origin="mcp")
    asked = []
    engine = agent.tool_runner._planner._permission_engine
    assert engine is not None
    original = engine.decide_detail
    monkeypatch.setattr(
        engine, "decide_detail",
        lambda name, *a, **k: (asked.append(name), original(name, *a, **k))[1],
    )
    # The offered tool in the same batch is the control: it does reach the
    # engine and the server, so their silence about the other one means
    # something.
    script = _Script([
        _response(tool_calls=[
            _tool_call("mcp_demo_search", "c1"), _tool_call("mcp_demo_nested", "c2"),
        ]),
        _response(content="done"),
    ])
    agent._llm_call = script
    try:
        agent.chat("go")
    finally:
        agent.close()

    assert all("mcp_demo_search" not in sent for sent in script.sent)
    assert all("mcp_demo_nested" in sent for sent in script.sent)
    assistant = next(m for m in agent.messages if m.get("tool_calls"))
    assert assistant["tool_calls"][0]["function"]["name"] == "mcp_demo_search"
    results = {m["tool_call_id"]: m for m in agent.messages if m.get("role") == "tool"}
    assert results["c1"]["name"] == "mcp_demo_search"
    assert "not offered on this endpoint" in results["c1"]["content"]
    assert results["c2"]["content"] == "ran"
    assert asked == ["mcp_demo_nested"]
    assert calls.calls == [("demo", "nested", {})]
    assert "mcp_demo_search" in agent.tools.tools


def test_a_model_switch_offers_the_tool_again_on_the_next_request():
    agent = _agent()
    agent.tools.register(_mcp("search", REFUSED), origin="mcp")
    script = _Script([_response(content="one"), _response(content="two")])
    agent._llm_call = script
    try:
        agent.chat("first")
        agent.llm.model = "claude-opus-5-5"
        agent.chat("second")
    finally:
        agent.close()
    assert "mcp_demo_search" not in script.sent[0]
    assert "mcp_demo_search" in script.sent[1]


@pytest.mark.parametrize("extra,offered", [
    ({"model": "claude-opus-5-5"}, True),
    ({"tools": []}, True),
    ({"model": None}, True),
])
def test_extra_body_decides_on_a_real_agent(extra, offered):
    agent = _agent(extra_body=extra)
    agent.tools.register(_mcp("search", REFUSED), origin="mcp")
    script = _Script([_response(content="ok")])
    agent._llm_call = script
    try:
        agent.chat("go")
    finally:
        agent.close()
    assert ("mcp_demo_search" in script.sent[0]) is offered


def test_the_reverse_override_excludes_on_a_real_agent():
    agent = _agent(model="something-else", extra_body={"model": KEY[2]})
    agent.tools.register(_mcp("search", REFUSED), origin="mcp")
    script = _Script([_response(content="ok")])
    agent._llm_call = script
    try:
        agent.chat("go")
    finally:
        agent.close()
    assert "mcp_demo_search" not in script.sent[0]


def test_an_mcp_refresh_is_filtered_too(monkeypatch):
    agent = _agent()
    script = _Script([
        _response(tool_calls=[_tool_call("noop_unknown")]),
        _response(content="done"),
    ])
    agent._llm_call = script
    state = {"n": 0}

    def refresh():
        # The second request's refresh adds a refused tool and a plain one.
        state["n"] += 1
        if state["n"] == 2:
            agent.tools.register(_mcp("search", REFUSED), origin="mcp")
            agent.tools.register(_mcp("plain", {"type": "object", "properties": {"q": S}}), origin="mcp")
            return True
        return False

    monkeypatch.setattr(agent, "_refresh_mcp_tools", refresh, raising=False)
    try:
        agent.chat("go")
    finally:
        agent.close()
    assert "mcp_demo_plain" in script.sent[1]
    assert "mcp_demo_search" not in script.sent[1]


def test_get_conversation_summary_counts_the_filtered_tools():
    agent = _agent()
    agent.tools.register(_mcp("search", REFUSED), origin="mcp")
    seen = {}
    original = agent.tools.to_openai_format

    def spy(**kw):
        seen.update(kw)
        return original(**kw)

    agent.tools.to_openai_format = spy
    try:
        agent.get_conversation_summary()
    finally:
        agent.close()
    assert seen.get("key") == KEY


def test_extra_body_tools_is_logged_once(caplog):
    agent = _agent(extra_body={"tools": []})
    try:
        import logging

        with caplog.at_level(logging.INFO):
            agent._tool_availability()
            agent._tool_availability()
    finally:
        agent.close()
    assert caplog.text.count("extra_body supplies its own tool definitions") == 1


# ── sub-agents decide with their own key ───────────────────────────────────

def _child_offers(monkeypatch, *, child_model=None) -> bool:
    from agentao.agents.bg_store import BackgroundTaskStore

    seen = []

    def chat(self, user_message, max_iterations=100, cancellation_token=None, images=None):
        seen.append("mcp_demo_search" in _names(
            self.tools.to_openai_format(key=self._tool_availability().key)
        ))
        return ""

    parent = _agent(enable_builtin_agents=True, bg_store=BackgroundTaskStore(persistence_dir=None))
    parent.tools.register(_mcp("search", REFUSED), origin="mcp")
    wrapper = parent.tools.tools["agent_generalist"]
    if child_model is not None:
        wrapper._definition = {**wrapper._definition, "model": child_model}
    monkeypatch.setattr(Agentao, "chat", chat)
    try:
        wrapper._run_sync("x")
    finally:
        parent.close()
    assert len(seen) == 1
    return seen[0]


def test_a_sub_agent_on_the_parents_model_leaves_the_tool_out(monkeypatch):
    assert _child_offers(monkeypatch) is False


def test_a_sub_agent_on_another_model_offers_it(monkeypatch):
    assert _child_offers(monkeypatch, child_model="claude-opus-5-5") is True


def test_a_sub_agent_on_the_verified_model_leaves_it_out_when_the_parent_offers_it(monkeypatch):
    from agentao.agents.bg_store import BackgroundTaskStore

    seen = []

    def chat(self, user_message, max_iterations=100, cancellation_token=None, images=None):
        seen.append("mcp_demo_search" in _names(
            self.tools.to_openai_format(key=self._tool_availability().key)
        ))
        return ""

    parent = _agent(model="claude-opus-5-5", enable_builtin_agents=True,
                    bg_store=BackgroundTaskStore(persistence_dir=None))
    parent.tools.register(_mcp("search", REFUSED), origin="mcp")
    assert "mcp_demo_search" in _names(
        parent.tools.to_openai_format(key=parent._tool_availability().key)
    )
    wrapper = parent.tools.tools["agent_generalist"]
    wrapper._definition = {**wrapper._definition, "model": KEY[2]}
    monkeypatch.setattr(Agentao, "chat", chat)
    try:
        wrapper._run_sync("x")
    finally:
        parent.close()
    assert seen == [False]


def test_the_history_json_is_unaffected():
    # A refused call's assistant message must still serialize: the id and the
    # name the model wrote, and the result answering it.
    agent = _agent()
    agent.tools.register(_mcp("search", REFUSED), origin="mcp")
    agent._llm_call = _Script([
        _response(tool_calls=[_tool_call("mcp_demo_search", "call_1")]),
        _response(content="done"),
    ])
    try:
        agent.chat("go")
    finally:
        agent.close()
    json.dumps(agent.messages)
    ids = [m.get("tool_call_id") for m in agent.messages if m.get("role") == "tool"]
    assert ids == ["call_1"]


def test_a_key_change_mid_turn_reaches_the_next_request():
    # A `/model` from another thread (ACP `session/set_model`) between two
    # requests of one turn: the next request is built for the new key.
    agent = _agent()
    agent.tools.register(_mcp("search", REFUSED), origin="mcp")
    agent.tools.register(_Plain("noop"), origin="builtin")
    script = _Script([
        _response(tool_calls=[_tool_call("noop")]),
        _response(content="done"),
    ])

    def call(messages, tools, token=None):
        response = script(messages, tools, token)
        agent.llm.model = "claude-opus-5-5"
        return response

    agent._llm_call = call
    try:
        agent.chat("go")
    finally:
        agent.close()
    assert "mcp_demo_search" not in script.sent[0]
    assert "mcp_demo_search" in script.sent[1]


@pytest.mark.parametrize("written", ["mcp_demo_search", "mcp_demo_Search"])
def test_a_response_is_executed_against_the_availability_its_request_had(written):
    # The key changes after the request went out and before its calls run.
    # The calls are judged by what that request offered (§9 R4): the tool was
    # not offered, so the call is refused even though the new key offers it.
    # A misspelling is kept as written in history (it spells an excluded
    # tool), where the new key would have repaired it onto the tool.
    agent = _agent()
    calls = _Calls()
    agent.tools.register(_mcp("search", REFUSED, calls), origin="mcp")
    script = _Script([
        _response(tool_calls=[_tool_call(written)]),
        _response(content="done"),
    ])

    def call(messages, tools, token=None):
        response = script(messages, tools, token)
        agent.llm.model = "claude-opus-5-5"
        return response

    agent._llm_call = call
    try:
        agent.chat("go")
    finally:
        agent.close()
    assert "mcp_demo_search" not in script.sent[0]
    assert calls.calls == []
    assistant = next(m for m in agent.messages if m.get("tool_calls"))
    assert assistant["tool_calls"][0]["function"]["name"] == written
    result = next(m for m in agent.messages if m.get("role") == "tool")
    assert "not offered on this endpoint" in result["content"]
    # The next request is built for the new key, and offers it.
    assert "mcp_demo_search" in script.sent[1]


# ── review round 1: one decision per request (P1) ──────────────────────────

def test_to_openai_format_uses_the_given_excluded_set_without_asking_again(monkeypatch):
    registry = _registry()

    def never(self, key):
        raise AssertionError("asked again")

    monkeypatch.setattr(McpTool, "declarable", never)
    names = _names(registry.to_openai_format(key=KEY, excluded=frozenset({"mcp_demo_plain"})))
    assert "mcp_demo_plain" not in names and "mcp_demo_search" in names
    # `excluded=` empty is an answer too: nothing left out, nothing asked.
    assert len(registry.to_openai_format(key=KEY, excluded=frozenset())) == 4


@pytest.mark.parametrize("fail_on", [1, 2])
def test_a_one_time_failure_cannot_split_the_request_from_execution(monkeypatch, fail_on):
    """A refresh adds a refused tool; one of the decisions about it raises.

    Whatever that decision then answers (offered, since a raise offers), the
    request and the execution of its response must agree: a tool the request
    left out never runs, and a tool it offered does. The tool is decided once
    per request (requests 2 and 3), so there are exactly two decisions to
    fail.
    """
    agent = _agent()
    calls = _Calls()
    script = _Script([
        _response(content=None, tool_calls=[_tool_call("noop")]),
        _response(tool_calls=[_tool_call("mcp_demo_search", "c2")]),
        _response(content="done"),
    ])
    agent.tools.register(_Plain("noop"), origin="builtin")
    state = {"refresh": 0, "asked": 0}
    asked_at_send: List[int] = []

    def call(messages, tools, token=None):
        asked_at_send.append(state["asked"])
        return script(messages, tools, token)

    agent._llm_call = call

    def refresh():
        state["refresh"] += 1
        if state["refresh"] == 2:
            agent.tools.register(_mcp("search", REFUSED, calls), origin="mcp")
            return True
        return False

    real = McpTool.declarable

    def flaky(self, key):
        if self.name == "mcp_demo_search":
            state["asked"] += 1
            if state["asked"] == fail_on:
                raise RuntimeError("one-time failure")
        return real(self, key)

    monkeypatch.setattr(agent, "_refresh_mcp_tools", refresh, raising=False)
    monkeypatch.setattr(McpTool, "declarable", flaky)
    try:
        agent.chat("go")
    finally:
        agent.close()
    sent_with_it = "mcp_demo_search" in script.sent[1]
    assert sent_with_it == bool(calls.calls), (fail_on, script.sent, calls.calls)
    # One decision per request: none before the tool exists, then one more
    # for each request, never a second one for the same request.
    assert asked_at_send == [0, 1, 2]


# ── review round 1: refused before the arguments are read (P2) ─────────────

@pytest.mark.parametrize("written", ["mcp_demo_search", "mcp_demo_Search", "mcpDemoSearch"])
@pytest.mark.parametrize("arguments", ["{}", "not-json", '{"q":'])
def test_a_call_to_an_excluded_tool_is_refused_whatever_its_arguments(written, arguments):
    registry = _d7_registry(["deploy"], ["search"])
    avail = ToolAvailability(KEY, frozenset({"mcp_demo_search"}))
    planner = ToolCallPlanner(registry, None, _runner(registry)._logger)
    call = SimpleNamespace(
        id="c1", type="function", function=SimpleNamespace(name=written, arguments=arguments),
    )
    result = planner.plan([call], availability=avail)
    [msg] = result.early_messages
    assert "not offered on this endpoint" in msg["content"]
    assert "valid JSON" not in msg["content"]
    assert msg["name"] == written
    assert result.plans == [] and not result.doom_loop_triggered


def test_repeated_bad_arguments_to_an_excluded_tool_do_not_end_the_turn():
    from agentao.runtime.tool_planning import PARSE_FAILURE_THRESHOLD

    registry = _d7_registry(["deploy"], ["search"])
    avail = ToolAvailability(KEY, frozenset({"mcp_demo_search"}))
    planner = ToolCallPlanner(registry, None, _runner(registry)._logger)
    for i in range(PARSE_FAILURE_THRESHOLD + 1):
        call = SimpleNamespace(
            id=f"c{i}", type="function",
            # Different each time, so the identical-arguments doom loop is not it.
            function=SimpleNamespace(name="mcp_demo_search", arguments=f"bad {i}"),
        )
        result = planner.plan([call], availability=avail)
        assert not result.doom_loop_triggered
        assert "not offered" in result.early_messages[0]["content"]


# ── review round 1: refresh transitions (P3-2, design §7) ──────────────────

class _ToolsScript(_Script):
    """Also keeps the exact ``tools`` bytes of each request."""

    def __init__(self, responses):
        super().__init__(responses)
        self.raw: List[str] = []

    def __call__(self, messages, tools, token=None):
        self.raw.append(json.dumps(tools, ensure_ascii=False, separators=(",", ":")))
        return super().__call__(messages, tools, token)


ACCEPTED = {"type": "object", "properties": {"vectorSearch": S}}
REFUSED_TOO = {"type": "object", "properties": {"$vectorSearch": S, "$other": S}}


@pytest.mark.parametrize("before,after,in_before,in_after", [
    (ACCEPTED, REFUSED, True, False),
    (REFUSED, ACCEPTED, False, True),
    (REFUSED, REFUSED_TOO, False, False),
])
def test_a_refresh_moves_a_tool_in_or_out_of_the_request(monkeypatch, before, after, in_before, in_after):
    agent = _agent()
    agent.tools.register(_Plain("noop"), origin="builtin")
    agent.tools.register(_mcp("search", before), origin="mcp")
    script = _ToolsScript([
        _response(tool_calls=[_tool_call("noop")]),
        _response(content="done"),
    ])
    agent._llm_call = script
    state = {"n": 0}

    def refresh():
        state["n"] += 1
        if state["n"] == 2:
            agent.tools.unregister("mcp_demo_search")
            agent.tools.register(_mcp("search", after), origin="mcp")
            return True
        return False

    monkeypatch.setattr(agent, "_refresh_mcp_tools", refresh, raising=False)
    try:
        agent.chat("go")
    finally:
        agent.close()
    assert ("mcp_demo_search" in script.sent[0]) is in_before
    assert ("mcp_demo_search" in script.sent[1]) is in_after
    # Still excluded after the refresh: the request is byte for byte the same,
    # so the provider's prompt cache is not invalidated for nothing.
    assert (script.raw[0] == script.raw[1]) is (in_before == in_after)
