"""The offline half of the tool-selection eval (docs/design/tool-selection-eval.md, M1).

The dataset must be pi's, invoice for invoice: revision 1 of the design ported
pi's generator with Python integers and published an answer pi's data does not
have. The pool must declare exactly the tools a tier names, nested across
tiers, and nothing from the machine. Both are checked here, without a network.
"""

from __future__ import annotations

import json
import socket
import sys
from pathlib import Path

import pytest

from agentao.mcp.schema_compat import find_undeclarable, name_categories
from tests.support.anthropic_wire import (
    Wire,
    attach,
    message_end,
    message_start,
    stream_of,
    text_block,
    tool_use_block,
)

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from tool_selection import dataset, harness, pool, tools as T  # noqa: E402 — scripts/ is not a package

# Agentao writes to the process cwd and reads the home: see conftest.py.
pytestmark = pytest.mark.usefixtures("isolated_cwd", "isolated_home", "isolated_skill_dirs")

#: SHA-256 of pi's 192 invoices as canonical JSON. Computed from pi's own
#: TypeScript (``codemode-tools.eval.ts`` at ``7bfd08bd2``) under Node on
#: 2026-12-14, and equal to this generator's output row for row.
PI_DATASET_HASH = "4664448f7c08564baf3060049e5234739f8d26d5bf4b39e6317eb36c37e5983c"


@pytest.fixture(scope="module")
def workdir(tmp_path_factory):
    return harness.reset_workdir(tmp_path_factory.mktemp("eval") / "run")


@pytest.fixture
def schemas(workdir):
    return harness.builtin_schemas(workdir)


# -- dataset ---------------------------------------------------------------------


def test_the_dataset_is_pis():
    assert len(dataset.INVOICES) == 192
    assert dataset.dataset_hash() == PI_DATASET_HASH
    target = [r for r in dataset.INVOICES
              if r["account"] == "northwind-robotics" and str(r["issued"]).startswith("2026-")]
    assert target[:3] == [
        {"id": "inv_48", "account": "northwind-robotics", "issued": "2026-12-15", "amount": 394559, "status": "open"},
        {"id": "inv_47", "account": "northwind-robotics", "issued": "2026-12-01", "amount": 324804, "status": "paid"},
        {"id": "inv_46", "account": "northwind-robotics", "issued": "2026-11-15", "amount": 388697, "status": "void"},
    ]


def test_python_integers_would_give_another_dataset():
    """The trap revision 1 fell into: exact integer arithmetic is not JavaScript's."""
    seed = 77
    seed = (seed * 1_103_515_245 + 12_345) % 2**31
    seed = (seed * 1_103_515_245 + 12_345) % 2**31
    float_seed = 77.0
    for _ in range(2):
        float_seed = (float_seed * 1_103_515_245.0 + 12_345.0) % 2.0**31
    assert seed != float_seed


def test_the_answer_and_the_wrong_totals_are_distinct():
    ref = dataset.reference_cents()
    assert ref == {
        "answer": 8_589_520,
        "first_page": 3_192_851,
        "two_pages": 7_392_960,
        "every_status": 9_727_557,
        "year_2025": 8_884_392,
        "both_years": 17_473_912,
    }
    assert dataset.expected_cents() == 8_589_520
    assert len(set(ref.values()) | {ref["answer"] * 100}) == len(ref) + 1


def test_three_pages_of_10_10_and_4_cover_2026_once():
    pages, cursor = [], None
    while True:
        page = dataset.list_invoices_page("northwind-robotics", 2026, cursor)
        pages.append(page["invoices"])
        cursor = page.get("next_cursor")
        if cursor is None:
            break
    assert [len(p) for p in pages] == [10, 10, 4]
    ids = [row["id"] for page in pages for row in page]
    expected = [r["id"] for r in dataset.INVOICES
                if r["account"] == "northwind-robotics" and str(r["issued"]).startswith("2026-")]
    assert ids == expected and len(set(ids)) == 24


@pytest.mark.parametrize("call, error", [
    (lambda: dataset.list_invoices_page("Northwind Robotics", 2026), 'Unknown account "Northwind Robotics".'),
    (lambda: dataset.list_invoices_page("northwind-robotics", 2026, "c5"), 'Unknown cursor "c5".'),
    (lambda: dataset.list_invoices_page("northwind-robotics", 2026, "c30"), 'Unknown cursor "c30".'),
    (lambda: dataset.list_invoices_page("northwind-robotics", 2026, "page2"), 'Unknown cursor "page2".'),
    # Cursors the listing never issues: an offset of 0, leading zeros,
    # non-ASCII digits, a number too long to parse, a non-string.
    (lambda: dataset.list_invoices_page("northwind-robotics", 2026, "c0"), 'Unknown cursor "c0".'),
    (lambda: dataset.list_invoices_page("northwind-robotics", 2026, "c00"), 'Unknown cursor "c00".'),
    (lambda: dataset.list_invoices_page("northwind-robotics", 2026, "c010"), 'Unknown cursor "c010".'),
    (lambda: dataset.list_invoices_page("northwind-robotics", 2026, "c\uff11\uff10"), 'Unknown cursor "c\uff11\uff10".'),
    (lambda: dataset.list_invoices_page("northwind-robotics", 2026, "c" + "9" * 5000),
     'Unknown cursor "c' + "9" * 5000 + '".'),
    (lambda: dataset.list_invoices_page("northwind-robotics", 2026, 10), 'Unknown cursor "10".'),
    (lambda: dataset.list_invoices_page("northwind-robotics", "2026"), '"year" must be an integer, not "2026".'),
    (lambda: dataset.get_invoice("inv_999"), 'Unknown invoice "inv_999".'),
])
def test_bad_calls_get_a_fixed_error(call, error):
    with pytest.raises(Exception) as caught:
        call()
    assert str(caught.value).strip("'") == error


# -- tools and tiers ----------------------------------------------------------------


def _schemas(tools):
    return {tool.name: tool.to_openai_format() for tool in tools}


def test_tiers_are_exact_nested_and_unique(schemas):
    tiers = {tier: pool.tier_tools(tier, schemas) for tier in "SML"}
    names = {tier: [tool.name for tool in tiers[tier]] for tier in tiers}
    assert {tier: len(n) for tier, n in names.items()} == {"S": 20, "M": 50, "L": 90}
    assert all(len(set(n)) == len(n) for n in names.values())
    assert set(names["S"]) < set(names["M"]) < set(names["L"])
    s, m, big = (_schemas(tiers[t]) for t in "SML")
    assert all(s[name] == m[name] == big[name] for name in s)
    assert all(m[name] == big[name] for name in m)


def test_the_generic_pool_is_verb_major_and_skips_the_confuser():
    reserved = [tool.name for tool in T.confusers()]
    names = [f"{ns}_{verb}_items" for ns, verb in pool.generic_names(reserved)]
    assert len(names) == 87 and "support_search_items" not in names
    assert names[:3] == ["crm_list_items", "mail_list_items", "calendar_list_items"]
    shuffled = [f"{ns}_{verb}_items" for ns, verb in pool.generic_names(reserved, seed=2)]
    assert sorted(shuffled) == sorted(names) and shuffled != names


def test_every_tier_holds_billing_the_confusers_and_the_fixed_builtins(schemas):
    for tier in "SML":
        names = {tool.name for tool in pool.tier_tools(tier, schemas)}
        assert {"billing_list_invoices", "billing_get_invoice", "crm_list_accounts", "crm_get_account",
                "analytics_summarize_revenue", "support_search_items"} <= names
        assert set(pool.BUILTIN_NAMES) <= names
        assert not names & {"web_fetch", "web_search"}


def test_every_name_passes_the_schema_compat_check(schemas):
    for tool in pool.tier_tools("L", schemas):
        assert name_categories(tool.name) == [], tool.name
        assert find_undeclarable(tool.parameters) == (), tool.name


def test_the_contract_variants_move_only_paging_and_slug():
    plain, moved = (_schemas(T.billing_tools(c)) for c in T.CONTRACTS)
    assert plain["billing_get_invoice"] == moved["billing_get_invoice"]
    a, b = plain["billing_list_invoices"]["function"], moved["billing_list_invoices"]["function"]
    for function in (a, b):
        assert T.CENTS in function["description"] and T.PAID in function["description"]
    assert "next_cursor" in a["description"] and "next_cursor" not in b["description"]
    assert "slug" in a["description"] and "slug" not in b["description"]
    pa, pb = a["parameters"]["properties"], b["parameters"]["properties"]
    assert pa["year"] == pb["year"]
    assert "next_cursor" in pb["cursor"]["description"] and "slug" in pb["account"]["description"]
    assert {k: v for k, v in a["parameters"].items() if k != "properties"} == \
           {k: v for k, v in b["parameters"].items() if k != "properties"}


def test_the_shell_standin_names_its_shell_as_the_real_tool_does(schemas):
    from agentao.capabilities.shell_spec import Exhausted, ShellSpec, ShellSpecProvider
    from agentao.tools.shell import ShellTool

    standin = {tool.name: tool for tool in pool.tier_tools("S", schemas)}["run_shell_command"]
    assert isinstance(standin, ShellSpecProvider)
    spec = standin.shell_spec  # a property, as the protocol declares it; not a method
    assert isinstance(spec, (ShellSpec, Exhausted))
    assert spec == ShellTool().shell_spec


@pytest.mark.parametrize("namespace", ["crm", "support", "", "Billing", "bill-ing", "b" * 51, None])
def test_a_bad_target_namespace_is_refused(namespace):
    with pytest.raises(ValueError):
        T.billing_tool_names(namespace)


def test_positions_match_the_two_target_names_exactly():
    names = ["billing_audit_items", "billing_get_invoice", "billing_list_invoices", "billing_list_invoicesx"]
    assert harness.positions(names) == {"billing_get_invoice": (2, 0.5), "billing_list_invoices": (3, 0.75)}


def test_reset_workdir_never_empties_a_directory_it_did_not_create(tmp_path):
    precious = tmp_path / "workspace"
    precious.mkdir()
    (precious / "notes.md").write_text("keep", encoding="utf-8")
    with pytest.raises(ValueError, match="refusing"):
        harness.reset_workdir(precious)
    assert (precious / "notes.md").read_text(encoding="utf-8") == "keep"
    run = harness.reset_workdir(tmp_path / "run")
    (run / "left-over").write_text("x", encoding="utf-8")
    assert list(p.name for p in harness.reset_workdir(run).iterdir()) == [harness.MARKER]


def test_distractors_fail_as_pi_s_do_and_standins_do_nothing(schemas):
    by_name = {tool.name: tool for tool in pool.tier_tools("L", schemas)}
    with pytest.raises(RuntimeError, match="github is not connected"):
        by_name["github_search_items"].execute(query="invoices")
    assert by_name["github_search_items"].description == "Search items of issues, pull requests and releases."
    assert by_name["read_file"].execute(file_path="/etc/passwd") == T.STANDIN_RESULT
    assert by_name["run_shell_command"].execute(command="echo hi") == T.STANDIN_RESULT
    assert by_name["ask_user"].execute(question="?") == T.ASK_USER_RESULT
    assert all(tool.is_read_only for tool in by_name.values())


# -- the agent -------------------------------------------------------------------------


def test_the_agent_declares_exactly_the_tier(workdir, schemas, monkeypatch):
    """Nothing from the machine: no user mcp.json, no skills, no web tools from a key."""
    home = Path.home() / ".agentao"
    home.mkdir(parents=True, exist_ok=True)
    (home / "mcp.json").write_text(json.dumps(
        {"mcpServers": {"leak": {"command": "definitely-not-a-command"}}}), encoding="utf-8")
    monkeypatch.setenv("TAVILY_API_KEY", "leak")
    from agentao.skills import manager as skills_manager

    skill = skills_manager._GLOBAL_SKILLS_DIR / "leak"
    skill.mkdir(parents=True, exist_ok=True)
    (skill / "SKILL.md").write_text("---\nname: leak\ndescription: A user skill.\n---\nbody\n",
                                    encoding="utf-8")
    for tier in "SML":
        tier_tools = pool.tier_tools(tier, schemas)
        agent = harness.build_agent(workdir, tier_tools)
        try:
            declared = harness.declared_names(agent)
            assert sorted(declared) == sorted(tool.name for tool in tier_tools)
            assert agent.skill_manager.available_skills == {}
            assert agent.mcp_manager is None or not agent.mcp_manager.clients
        finally:
            agent.close()


def test_billing_positions_in_the_list_sent(workdir, schemas):
    found = {}
    for tier in "SML":
        for namespace in ("billing", "zz_billing"):
            agent = harness.build_agent(workdir, pool.tier_tools(tier, schemas, target_namespace=namespace))
            try:
                where = harness.positions(harness.declared_names(agent), namespace)
            finally:
                agent.close()
            found[tier, namespace] = where[f"{namespace}_list_invoices"][0]
    assert found == {("S", "billing"): 6, ("M", "billing"): 8, ("L", "billing"): 12,
                     ("S", "zz_billing"): 20, ("M", "zz_billing"): 50, ("L", "zz_billing"): 90}


#: Model names that pick a tiktoken encoding, and one that does not.
REAL_MODELS = ["deepseek-v4.1-flash-1017", "gpt-5.4", "claude-sonnet-5", "qwen3.8-flash"]


@pytest.fixture
def connections(monkeypatch):
    """Every connection attempt, recorded. Recorded rather than only raised:
    ``ContextManager`` swallows any exception from tiktoken, so a raise alone
    could pass unseen."""
    attempts = []

    def record(*args, **_kwargs):
        attempts.append(args[1:] or args)
        raise OSError("the offline path opened a connection")

    monkeypatch.setattr(socket.socket, "connect", record)
    monkeypatch.setattr(socket, "create_connection", record)
    try:
        import tiktoken.load as load
    except ImportError:
        pass
    else:
        real_read_file = load.read_file

        def read_file(blobpath):
            attempts.append(("download", blobpath))
            return real_read_file(blobpath)

        monkeypatch.setattr(load, "read_file", read_file)
    return attempts


@pytest.mark.parametrize("model", REAL_MODELS)
def test_building_an_agent_opens_no_connection(workdir, schemas, connections, model):
    agent = harness.build_agent(workdir, pool.tier_tools("L", schemas), model=model)
    try:
        assert len(harness.declared_names(agent)) == 90
    finally:
        agent.close()
    assert connections == []


@pytest.mark.parametrize("model", ["deepseek-v4.1-flash-1017", "gpt-5.4", "claude-sonnet-5"])
def test_an_uncached_encoding_is_estimated_not_downloaded(workdir, schemas, connections, model,
                                                          tmp_path, monkeypatch):
    """With ``[tokenizer]`` installed and an empty cache, agentao would download
    the encoding while the agent is built; the eval uses the local estimate."""
    pytest.importorskip("tiktoken")
    import tiktoken.registry

    from agentao import context_manager

    monkeypatch.setenv("TIKTOKEN_CACHE_DIR", str(tmp_path / "empty-cache"))
    # tiktoken also keeps every encoding it loaded in this process.
    monkeypatch.setattr(tiktoken.registry, "ENCODINGS", {})
    agent = harness.build_agent(workdir, pool.tier_tools("S", schemas), model=model)
    try:
        assert harness.token_estimator(agent) == "heuristic"
    finally:
        agent.close()
    assert connections == []
    # The control: outside the harness the same model does try to download.
    context_manager._get_tiktoken_encoding(model)
    assert connections, "the control made no attempt, so the test above proves nothing"


def test_a_scripted_run_goes_through_the_real_tool_path(workdir, schemas):
    """A confuser and a shell call in one batch, three pages, then the answer."""
    def page(i, call_id, cursor=None):
        args = {"account": "northwind-robotics", "year": 2026, **({"cursor": cursor} if cursor else {})}
        return stream_of(message_start(), tool_use_block(0, call_id, "billing_list_invoices", json.dumps(args)),
                         message_end("tool_use"))

    wire = Wire(
        stream_of(message_start(),
                  tool_use_block(0, "toolu_a", "crm_list_accounts", '{"query": "Northwind"}'),
                  tool_use_block(1, "toolu_b", "run_shell_command", '{"command": "cat /etc/hosts"}'),
                  message_end("tool_use")),
        page(1, "toolu_1"),
        page(2, "toolu_2", "c10"),
        page(3, "toolu_3", "c20"),
        stream_of(message_start(), text_block(0, "85895.20"), message_end()),
    )
    agent = harness.build_agent(workdir, pool.tier_tools("S", schemas), api_format="anthropic-messages")
    try:
        attach(agent.llm, wire)
        answer = agent.chat("What did Northwind Robotics pay in 2026, in dollars? Answer with only the number.",
                            max_iterations=20)
    finally:
        agent.close()

    assert answer.strip() == "85895.20"
    assert len(wire.requests) == 5
    tier_names = {tool.name for tool in pool.tier_tools("S", schemas)}
    assert all({tool["name"] for tool in request["tools"]} == tier_names for request in wire.requests)

    # What the tools returned, as the model received it: parsed from the last
    # request's history, by call id, after execution, serialization and transport.
    results = {}
    for message in wire.requests[-1]["messages"]:
        for block in message["content"] if isinstance(message["content"], list) else []:
            if block.get("type") == "tool_result":
                content = block["content"]
                text = content if isinstance(content, str) else "".join(
                    part.get("text", "") for part in content)
                results[block["tool_use_id"]] = text
    assert "crm is not connected" in results["toolu_a"]
    assert results["toolu_b"] == T.STANDIN_RESULT
    pages = [json.loads(results[f"toolu_{i}"]) for i in (1, 2, 3)]
    assert [len(page["invoices"]) for page in pages] == [10, 10, 4]
    assert [page.get("next_cursor") for page in pages] == ["c10", "c20", None]
    expected = [r for r in dataset.INVOICES
                if r["account"] == "northwind-robotics" and str(r["issued"]).startswith("2026-")]
    assert [row for page in pages for row in page["invoices"]] == expected
