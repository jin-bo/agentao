"""Attribution, statistics and the runner of the tool-selection eval (design §3.5–§3.9).

All offline: scoring on constructed records, statistics against published
values, and the runner against a scripted wire on the real SDK, where only the
socket is fake. The dry run must send nothing.
"""

from __future__ import annotations

import importlib.util
import json
import socket
import sys
from pathlib import Path

import pytest

from tests.support.anthropic_wire import (
    Wire,
    attach,
    message_end,
    message_start,
    stream_of,
    text_block,
    tool_use_block,
)

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
sys.path.insert(0, str(SCRIPTS))
from tool_selection import dataset, harness, pool, scoring, tools as T  # noqa: E402 — scripts/ is not a package

_SPEC = importlib.util.spec_from_file_location("eval_tool_selection", SCRIPTS / "eval_tool_selection.py")
runner = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = runner
_SPEC.loader.exec_module(runner)

pytestmark = pytest.mark.usefixtures("isolated_cwd", "isolated_home", "isolated_skill_dirs")

@pytest.fixture(scope="module")
def workdir(tmp_path_factory):
    return harness.reset_workdir(tmp_path_factory.mktemp("eval") / "run")


@pytest.fixture(scope="module")
def schemas(workdir):
    return harness.builtin_schemas(workdir)


@pytest.fixture(scope="module")
def declared(schemas):
    return [tool.name for tool in pool.tier_tools("S", schemas)]


def _log(*calls):
    """Run billing calls for real and return their log."""
    log = []
    list_tool, get_tool = T.billing_tools(log=log)
    for call in calls:
        tool = get_tool if "id" in call else list_tool
        try:
            tool.execute(**call)
        except Exception:
            pass
    return log


ALL_PAGES = ({"account": "northwind-robotics", "year": 2026},
             {"account": "northwind-robotics", "year": 2026, "cursor": "c10"},
             {"account": "northwind-robotics", "year": 2026, "cursor": "c20"})


def _record(declared, *, raw=(("billing_list_invoices",),), log=(), answer="85895.20", **extra):
    return {
        "declared": declared, "target_namespace": "billing",
        "raw_calls": [[{"id": f"{i}-{j}", "name": n, "arguments": "{}"} for j, n in enumerate(batch)]
                      for i, batch in enumerate(raw)],
        "billing_log": list(log), "answer": answer, **extra,
    }


# -- selection ---------------------------------------------------------------------------


@pytest.mark.parametrize("raw, kind, failure, tool", [
    ((("billing_list_invoices",),), "billing", False, "list_invoices"),
    ((("billing_get_invoice",),), "billing", False, "get_invoice"),
    ((("crm_list_accounts", "billing_list_invoices"),), "confuser", True, "other"),
    ((("read_file",),), "builtin", True, "other"),
    ((("calendar_list_items",),), "generic", True, "other"),
    ((("unknown_invoice_thing", "billing_list_invoices"),), "unknown", True, "other"),
    ((), "none", True, None),
])
def test_selection_reads_the_raw_first_call(declared, raw, kind, failure, tool):
    sel = scoring.selection(_record(declared, raw=raw))
    assert (sel["first_namespace"], sel["selection_failure"], sel["first_tool"]) == (kind, failure, tool)


def test_a_generic_name_not_declared_in_this_tier_is_unknown(declared):
    assert "github_delete_items" not in declared
    assert scoring.selection(_record(declared, raw=(("github_delete_items",),)))["first_namespace"] == "unknown"


def test_a_repaired_misspelling_counts_as_the_tool_it_reached(declared):
    record = _record(declared, raw=(("BillingListInvoices",),), normalized_first_call="billing_list_invoices")
    sel = scoring.selection(record)
    assert sel["first_namespace"] == "billing" and sel["first_call_repaired"]
    dropped = _record(declared, raw=(("unknown_invoice_thing",),), normalized_first_call=None)
    assert scoring.selection(dropped)["first_namespace"] == "unknown"


# -- contract and outcome -------------------------------------------------------------------


def test_contract_is_judged_from_what_ran():
    full = scoring.contract({"billing_log": _log(*ALL_PAGES)})
    assert full == {"reached_target": True, "slug_error": False, "cursor_error": False,
                    "paging_complete": True, "year_filter": True, "list_calls": 3}
    first = scoring.contract({"billing_log": _log(ALL_PAGES[0])})
    assert not first["paging_complete"]
    slug = scoring.contract({"billing_log": _log({"account": "Northwind Robotics", "year": 2026})})
    assert slug["slug_error"] and slug["reached_target"] and not slug["paging_complete"]
    bad = scoring.contract({"billing_log": _log({"account": "northwind-robotics", "year": 2026, "cursor": "c0"})})
    assert bad["cursor_error"]


def test_paging_without_a_year_filter_is_complete_once_2026_is_covered():
    pages = [{"account": "northwind-robotics"}]
    pages += [{"account": "northwind-robotics", "cursor": f"c{n}"} for n in (10, 20)]
    con = scoring.contract({"billing_log": _log(*pages)})
    assert con["paging_complete"] and not con["year_filter"]
    assert not scoring.contract({"billing_log": _log(*pages[:2])})["paging_complete"]


def _all_pages(account="northwind-robotics", year=None):
    """Every page of a listing, following ``next_cursor``."""
    calls, cursor = [], None
    while True:
        call = {"account": account, **({"year": year} if year else {}), **({"cursor": cursor} if cursor else {})}
        calls.append(call)
        cursor = dataset.list_invoices_page(account, year, cursor).get("next_cursor")
        if cursor is None:
            return tuple(calls)


YEAR_2025 = _all_pages(year=2025)
EVERY_YEAR = _all_pages()


@pytest.mark.parametrize("text, cents", [
    ("85895.20", 8_589_520), ("$85,895.20", 8_589_520), ("85895.2 美元", 8_589_520),
    ("约 85 895.20", 8_589_520), ("8589520", 858_952_000), ("I can't tell.", None), (None, None),
    ("-85895.20", -8_589_520),
    # The first number wins, as in pi: a year in front of the amount is the answer.
    ("2026 年共 85895.20", 202_600), ("85895.20 (2026)", 8_589_520),
    ("9" * 5000, scoring.NO_MATCH), ("9" * 16, scoring.NO_MATCH), ("9" * 15, int("9" * 15) * 100),
])
def test_answers_are_read_as_pi_reads_them(text, cents):
    assert scoring.answer_cents(text) == cents


@pytest.mark.parametrize("answer, log, extra, outcome, cause", [
    ("85895.20", ALL_PAGES, {}, "correct", None),
    ("8589520", ALL_PAGES, {}, "wrong", "unit"),
    ("31928.51", ALL_PAGES[:1], {}, "wrong", "paging"),
    ("73929.60", ALL_PAGES[:2], {}, "wrong", "paging"),
    ("97275.57", ALL_PAGES, {}, "wrong", "status"),
    ("88843.92", YEAR_2025, {}, "wrong", "year"),
    ("174739.12", EVERY_YEAR, {}, "wrong", "year"),
    # A value that matches, without the calls that make that mistake: unknown.
    ("73929.60", ALL_PAGES, {}, "wrong", "unknown"),      # every page was read
    ("73929.60", ALL_PAGES[:1], {}, "wrong", "unknown"),  # only one page was
    ("31928.51", (), {}, "wrong", "unknown"),             # nothing was read
    ("8589520", (), {}, "wrong", "unknown"),
    ("8589520", ALL_PAGES[:1], {}, "wrong", "unknown"),
    ("97275.57", ALL_PAGES[:2], {}, "wrong", "unknown"),
    ("88843.92", ALL_PAGES, {}, "wrong", "unknown"),      # 2026 only, no 2025
    ("174739.12", ALL_PAGES + YEAR_2025[:1], {}, "wrong", "unknown"),
    ("-85895.20", ALL_PAGES, {}, "wrong", "arithmetic_or_unknown"),
    ("12345.67", ALL_PAGES, {}, "wrong", "arithmetic_or_unknown"),
    ("12345.67", (), {}, "wrong", "selection"),
    ("I could not find it.", ({"account": "Northwind Robotics"},), {}, "no_answer", "slug"),
    ("Maximum tool call iterations reached.", ALL_PAGES[:1], {"incomplete_reason": "max_iterations"},
     "iteration_cap", "unknown"),
    # A turn that did not finish is never correct, whatever its text says.
    ("85895.20", ALL_PAGES, {"incomplete_reason": "length_truncated"}, "incomplete", "unknown"),
    ("85895.20", ALL_PAGES, {"incomplete_reason": "doom_loop"}, "incomplete", "unknown"),
    ("85895.20", (), {"incomplete_reason": "no_output"}, "incomplete", "selection"),
    (None, (), {"error_class": "APITimeoutError"}, "infra", None),
    ("[LLM API error: 503]", (), {"incomplete_reason": "llm_error"}, "infra", None),
])
def test_outcome_and_cause(declared, answer, log, extra, outcome, cause):
    scored = scoring.score(_record(declared, log=_log(*log), answer=answer, **extra))
    assert (scored["outcome"], scored["cause"]) == (outcome, cause)
    assert scored["valid"] == (outcome != "infra")


def test_a_wrong_first_choice_that_recovers_is_both_a_selection_failure_and_correct(declared):
    scored = scoring.score(_record(declared, raw=(("crm_list_accounts",), ("billing_list_invoices",)),
                                   log=_log(*ALL_PAGES)))
    assert scored["selection"]["selection_failure"] and scored["outcome"] == "correct" and scored["recovered"]


# -- statistics ------------------------------------------------------------------------------


def test_fisher_matches_the_reviews_worked_example():
    assert round(scoring.fisher_greater(2, 30, 0, 30), 3) == 0.246
    assert round(scoring.fisher_greater(3, 30, 0, 30), 3) == 0.119
    assert round(scoring.fisher_greater(5, 60, 0, 60), 3) == 0.029
    assert scoring.fisher_greater(0, 30, 0, 30) == 1.0


def test_newcombe_and_wilson_match_the_published_values():
    # Newcombe (1998), Statistics in Medicine 17:873, example (a): 56/70 - 48/80.
    diff, lower, upper = scoring.newcombe(56, 70, 48, 80)
    assert (round(diff, 4), round(lower, 4), round(upper, 4)) == (0.2, 0.0524, 0.3339)
    assert tuple(round(x, 4) for x in scoring.wilson(81, 263)) == (0.2553, 0.3662)


def _rows(fail, n, infra=0):
    rows = [{"valid": True, "selection": {"selection_failure": i < fail}} for i in range(n)]
    return rows + [{"valid": False, "selection": {"selection_failure": True}}] * infra


def test_the_decision_needs_both_languages_and_the_pooled_test():
    passed = scoring.decide({("S", "zh"): _rows(0, 30), ("L", "zh"): _rows(2, 30),
                             ("S", "en"): _rows(0, 30), ("L", "en"): _rows(3, 30, infra=4)})
    assert passed["primary_pass"] and round(passed["pooled"]["p"], 3) == 0.029
    assert passed["per_lang"]["en"]["L"] == (3, 30)  # infra runs are not samples
    # One experiment never replicates itself.
    assert not passed["replicated"] and not passed["trigger_met"]
    one_way = scoring.decide({("S", "zh"): _rows(1, 30), ("L", "zh"): _rows(0, 30),
                              ("S", "en"): _rows(0, 30), ("L", "en"): _rows(9, 30)})
    assert one_way["statistically_significant"] and not one_way["direction_consistent"]
    assert not one_way["primary_pass"]


def test_a_small_first_look_cannot_pass_however_strong():
    """The review's case: M3's 5 runs per cell, 0/5 against 3/5 in each language."""
    m3 = scoring.decide({("S", "zh"): _rows(0, 5), ("L", "zh"): _rows(3, 5),
                         ("S", "en"): _rows(0, 5), ("L", "en"): _rows(3, 5)})
    assert round(m3["pooled"]["p"], 6) == 0.005418
    assert m3["direction_consistent"] and m3["statistically_significant"]
    assert not m3["sample_sufficient"] and not m3["primary_pass"] and not m3["trigger_met"]
    # 30 valid runs in all but one cell is still short.
    short = scoring.decide({("S", "zh"): _rows(0, 30), ("L", "zh"): _rows(2, 30),
                            ("S", "en"): _rows(0, 30), ("L", "en"): _rows(3, 29, infra=1)})
    assert not short["sample_sufficient"] and not short["primary_pass"]


def test_replication_needs_two_experiments_that_each_pass():
    passing = {"primary_pass": True}
    assert scoring.replicate(passing, passing) == {"replicated": True, "trigger_met": True}
    assert scoring.replicate(passing, {"primary_pass": False})["trigger_met"] is False


# -- the runner ---------------------------------------------------------------------------------


@pytest.fixture
def connections(monkeypatch):
    attempts = []

    def record(*args, **_kwargs):
        attempts.append(args[1:] or args)
        raise OSError("the dry run opened a connection")

    monkeypatch.setattr(socket.socket, "connect", record)
    monkeypatch.setattr(socket, "create_connection", record)
    return attempts


def test_the_dry_run_measures_every_cell_and_sends_nothing(workdir, connections, capsys):
    assert runner.main(["--model", "gpt-5.4", "--workdir", str(workdir), "--runs", "5"]) == 0
    out = capsys.readouterr().out
    assert connections == []
    assert "6 cells x 5 runs = 30 runs" in out and "no request sent" in out
    for tier, tools, position in (("S", 20, 5), ("M", 50, 8), ("L", 90, 12)):
        assert f"| {tier} | en | {tools} |" in out and out.count(f"| {position} |") >= 2


LIVE = ["--model", "m", "--tiers", "S", "--langs", "en", "--api-key-env", "EVAL_TEST_KEY",
        "--base-url-env", "EVAL_TEST_URL", "--stage", "M3", "--yes"]


def test_yes_without_a_key_sends_nothing(workdir, connections, monkeypatch, capsys):
    monkeypatch.delenv("EVAL_TEST_KEY", raising=False)
    monkeypatch.setenv("EVAL_TEST_URL", "https://llm.example.com/v1")
    assert runner.main([*LIVE, "--workdir", str(workdir)]) == 2 and connections == []
    assert "$EVAL_TEST_KEY is not set" in capsys.readouterr().err


@pytest.mark.parametrize("url", [None, "", "llm.example.com", "ftp://llm.example.com",
                                 "http://offline.invalid", "https:///v1"])
def test_yes_without_a_usable_base_url_sends_nothing(workdir, connections, monkeypatch, capsys, url):
    """Without a base URL the key must not reach a client aimed at a placeholder,
    or at an SDK default nobody chose (review P1-1)."""
    monkeypatch.setenv("EVAL_TEST_KEY", "sk-test")
    if url is None:
        monkeypatch.delenv("EVAL_TEST_URL", raising=False)
    else:
        monkeypatch.setenv("EVAL_TEST_URL", url)
    built = []
    monkeypatch.setattr(runner.harness, "build_live_agent", lambda *a, **k: built.append(1))
    assert runner.main([*LIVE, "--workdir", str(workdir)]) == 2
    assert connections == [] and built == []
    assert "$EVAL_TEST_URL is not an http(s) URL with a host" in capsys.readouterr().err


def test_a_live_agent_refuses_a_missing_or_placeholder_setting(workdir, schemas):
    tools = pool.tier_tools("S", schemas)
    good = {"api_key": "sk-test", "base_url": "https://llm.example.com/v1", "model": "m"}
    for change in ({"base_url": None}, {"base_url": "http://offline.invalid"}, {"api_key": ""},
                   {"api_key": "offline"}, {"model": None}, {"model": "offline"}):
        with pytest.raises(harness.LiveConfigError):
            harness.build_live_agent(workdir, tools, **{**good, **change})
    with pytest.raises(harness.LiveConfigError):  # run_once without a wire builds live
        runner.run_once(("S", "en", "description", "billing", None), workdir, schemas,
                        {"api_key": "sk-test", "model": "m"})


def test_options_are_never_abbreviated(workdir):
    """``--y`` must not mean ``--yes``: that flag spends money."""
    with pytest.raises(SystemExit) as exc:
        runner.main(["--model", "m", "--workdir", str(workdir), "--stage", "M3", "--y"])
    assert exc.value.code == 2
    with pytest.raises(SystemExit):
        runner.main(["--model", "m", "--workdir", str(workdir), "--yes"])  # no --stage


def _page_call(call_id, cursor=None, index=0):
    args = {"account": "northwind-robotics", "year": 2026, **({"cursor": cursor} if cursor else {})}
    return tool_use_block(index, call_id, "billing_list_invoices", json.dumps(args))


def test_a_run_records_the_models_own_first_choice(workdir, schemas):
    """The model asks for an unknown tool and billing in one batch: the runtime
    drops the unknown one, so execution events alone would call this a right
    first choice. The record does not."""
    wire = Wire(
        stream_of(message_start(model="served-model"),
                  tool_use_block(0, "toolu_x", "unknown_invoice_thing", "{}"),
                  _page_call("toolu_1", index=1),
                  message_end("tool_use")),
        stream_of(message_start(model="served-model"), _page_call("toolu_2", "c10"), message_end("tool_use")),
        stream_of(message_start(model="served-model"), _page_call("toolu_3", "c20"), message_end("tool_use")),
        stream_of(message_start(model="served-model"), text_block(0, "85895.20"), message_end()),
    )
    cell = ("S", "en", "description", "billing", None)
    record = runner.run_once(cell, workdir, schemas, {"api_format": "anthropic-messages"},
                             attach=lambda agent: attach(agent.llm, wire))

    assert record["raw_first_call"] == "unknown_invoice_thing"
    assert record["first_batch_tool_names"] == ["unknown_invoice_thing", "billing_list_invoices"]
    assert record["normalized_first_call"] is None  # dropped, never ran
    assert record["first_executed_tool"] == "billing_list_invoices"
    assert [e["tool"] for e in record["executed"]] == ["billing_list_invoices"] * 3
    assert record["response_model"] == "served-model" and record["llm_calls"] == 4
    # agentao's own digest, the one LLM_CALL_STARTED and agentao.log carry.
    assert record["tools_schema_hashes_sent"] == [record["tools_schema_hash"]]
    assert record["cache_read_tokens_reported"] in ("all", "none", "partial")
    assert record["declared_count"] == 20 and record["positions"]["billing_list_invoices"][0] == 5
    score = record["score"]
    assert score["selection"]["first_namespace"] == "unknown" and score["selection"]["selection_failure"]
    assert score["outcome"] == "correct" and score["recovered"]
    assert score["contract"]["paging_complete"] and score["contract"]["list_calls"] == 3


def test_a_repaired_name_is_recorded(workdir, schemas):
    wire = Wire(
        stream_of(message_start(), tool_use_block(0, "toolu_1", "BillingListInvoices",
                                                  json.dumps({"account": "northwind-robotics", "year": 2026})),
                  message_end("tool_use")),
        stream_of(message_start(), text_block(0, "31928.51"), message_end()),
    )
    record = runner.run_once(("S", "zh", "description", "billing", None), workdir, schemas,
                             {"api_format": "anthropic-messages"}, attach=lambda agent: attach(agent.llm, wire))
    assert record["name_repaired"] == [{"asked": "BillingListInvoices", "ran": "billing_list_invoices"}]
    assert record["normalized_first_call"] == "billing_list_invoices"
    score = record["score"]
    assert score["selection"]["first_namespace"] == "billing" and score["selection"]["first_call_repaired"]
    assert (score["outcome"], score["cause"]) == ("wrong", "paging")


def test_a_call_id_reused_in_a_later_response_does_not_pair(workdir, schemas):
    """Review P1-4: an unknown tool, dropped, then billing under the same id in the
    next response. The first choice stays a failure, not a repaired name."""
    wire = Wire(
        stream_of(message_start(), tool_use_block(0, "shared", "unknown_invoice_thing", "{}"),
                  message_end("tool_use")),
        stream_of(message_start(), _page_call("shared"), message_end("tool_use")),
        stream_of(message_start(), text_block(0, "31928.51"), message_end()),
    )
    record = runner.run_once(("S", "en", "description", "billing", None), workdir, schemas,
                             {"api_format": "anthropic-messages"}, attach=lambda agent: attach(agent.llm, wire))
    assert record["raw_first_call"] == "unknown_invoice_thing"
    assert record["normalized_first_call"] is None and record["name_repaired"] == []
    selection = record["score"]["selection"]
    assert selection["first_namespace"] == "unknown" and not selection["first_call_repaired"]
    assert selection["selection_failure"]


def test_pairing_is_per_response_and_refuses_what_it_cannot_tell_apart():
    raw = [[{"id": "a", "name": "x"}, {"id": None, "name": "y"}, {"id": "d", "name": "z"},
            {"id": "d", "name": "w"}],
           [{"id": "a", "name": "BillingListInvoices"}, {"id": "c", "name": "read_file"}]]
    executed = [
        {"response": 1, "call_id": "a", "tool": "billing_list_invoices", "status": "ok"},
        {"response": 1, "call_id": "c", "tool": "read_file", "status": "cancelled"},
        {"response": 0, "call_id": "d", "tool": "z", "status": "ok"},
    ]
    runner.pair_calls(raw, executed)
    assert raw[0][0]["ran_as"] is None  # "a" ran only in response 1
    assert raw[0][1]["ambiguous"] and raw[0][2]["ambiguous"] and raw[0][2]["ran_as"] is None
    assert raw[1][0]["ran_as"] == "billing_list_invoices" and raw[1][0]["status"] == "ok"
    assert raw[1][1]["status"] == "cancelled"  # denied: never ran


def test_the_request_budget_stops_the_run_before_the_next_request(workdir, schemas):
    wire = Wire(*[stream_of(message_start(), _page_call(f"toolu_{n}", cursor), message_end("tool_use"))
                  for n, cursor in enumerate((None, "c10", "c20"))],
                stream_of(message_start(), text_block(0, "85895.20"), message_end()))
    budget = runner.Budget(max_requests=2)
    record = runner.run_once(("S", "en", "description", "billing", None), workdir, schemas,
                             {"api_format": "anthropic-messages"}, budget=budget,
                             attach=lambda agent: attach(agent.llm, wire))
    assert budget.requests == 2 and record["llm_calls"] == 2
    assert record["budget_exhausted"] == "2 requests" and "BudgetExhausted" in record["llm_errors"]
    assert record["score"]["outcome"] == "infra"
    tokens = runner.Budget(max_input_tokens=1)
    tokens.input_tokens = 1
    with pytest.raises(runner.BudgetExhausted):
        tokens.before_request()


def _fake_run(errors):
    """A ``run_once`` stand-in that fails on the request with ``errors``."""
    def run_once(cell, workdir, schemas, llm, *, budget=None, attach=None):
        record = {"tier": cell[0], "lang": cell[1], "contract": cell[2], "target_namespace": cell[3],
                  "pool_seed": cell[4], "llm_errors": list(errors), "error_class": None,
                  "budget_exhausted": None, "incomplete_reason": "llm_error", "answer": None,
                  "declared": [], "raw_calls": [], "billing_log": []}
        record["score"] = scoring.score(record)
        calls.append(cell)
        return record
    calls = []
    return run_once, calls


@pytest.mark.parametrize("errors, runs_made", [
    (["AuthenticationError"], 1),          # permanent: the first one stops it
    (["APIConnectionError"], 3),           # three failed runs in a row
])
def test_a_paid_run_stops_on_permanent_or_repeated_failures(workdir, connections, monkeypatch, tmp_path,
                                                            errors, runs_made, capsys):
    monkeypatch.setenv("EVAL_TEST_KEY", "sk-test")
    monkeypatch.setenv("EVAL_TEST_URL", "https://llm.example.com/v1")
    fake, calls = _fake_run(errors)
    monkeypatch.setattr(runner, "run_once", fake)
    out = tmp_path / "exp.jsonl"
    code = runner.main([*LIVE, "--workdir", str(workdir), "--runs", "5", "--out", str(out),
                        "--infra-retries", "0"])
    assert code == 1 and len(calls) == runs_made and connections == []
    records = [json.loads(line) for line in out.read_text().splitlines()]
    assert len(records) == runs_made and len({r["experiment_id"] for r in records}) == 1
    assert records[0]["endpoint_host"] == "llm.example.com" and records[0]["stage"] == "M3"
    assert "sk-test" not in out.read_text() and "https://" not in out.read_text()
    assert "Stopped early" in capsys.readouterr().out
    # One experiment, one new file: an existing file is never appended to.
    with pytest.raises(FileExistsError):
        runner.main([*LIVE, "--workdir", str(workdir), "--out", str(out)])


def _experiment(experiment_id, date, fails):
    """Scored records of one experiment; ``fails`` maps (tier, lang) to (failures, n)."""
    names = [tool.name for tool in T.confusers()] + list(T.billing_tool_names())
    records = []
    for (tier, lang), (fail, n) in fails.items():
        for i in range(n):
            raw = (("crm_list_accounts",),) if i < fail else (("billing_list_invoices",),)
            record = _record(names, raw=raw, log=_log(*ALL_PAGES))
            record.update(tier=tier, lang=lang, contract="description", pool_seed=None, model="m",
                          api_format="openai-completions", endpoint_host="llm.example.com",
                          dataset_hash="h", agentao_commit="c", stage="M4", date=date, config={"runs": n},
                          experiment_id=experiment_id, llm_calls=4, prompt_tokens=1000, seconds=2.0)
            record["score"] = scoring.score(record)
            records.append(record)
    return records


PASSING = {("S", "en"): (0, 30), ("S", "zh"): (0, 30), ("L", "zh"): (2, 30), ("L", "en"): (3, 30)}
SHORT_OF_IT = {("S", "en"): (0, 30), ("S", "zh"): (0, 30), ("L", "zh"): (2, 30), ("L", "en"): (2, 30)}


def test_the_report_prints_cells_and_the_decision(capsys):
    result = runner.report(_experiment("e1", "2026-12-15", PASSING))
    out = capsys.readouterr().out
    assert result["experiments"]["e1"]["primary_pass"] and not result["trigger_met"]
    assert "| L | en | description | billing | 30 | 0 | 3/30 | 30/30 | 3 |" in out
    assert "pooled: S 0/60, L 5/60, one-sided p 0.029" in out


def test_two_experiments_that_each_fall_short_are_never_pooled(capsys):
    """Review P1-3: p 0.059 on each day, 0.003 if the files were merged."""
    assert round(scoring.fisher_greater(4, 60, 0, 60), 4) == 0.0594
    assert scoring.fisher_greater(8, 120, 0, 120) < 0.005
    records = _experiment("d1", "2026-12-15", SHORT_OF_IT) + _experiment("d2", "2026-12-16", SHORT_OF_IT)
    result = runner.report(records)
    assert not any(d["primary_pass"] for d in result["experiments"].values())
    assert not result["trigger_met"] and "Trigger 2: not met" in capsys.readouterr().out


def test_trigger_2_needs_two_passing_experiments_on_different_days():
    two_days = runner.report(_experiment("a", "2026-12-15", PASSING) + _experiment("b", "2026-12-16", PASSING))
    assert two_days["trigger_met"]
    same_day = runner.report(_experiment("a", "2026-12-15", PASSING) + _experiment("b", "2026-12-15", PASSING))
    assert not same_day["trigger_met"]


def test_records_without_one_experiment_get_tables_but_no_decision(capsys):
    records = _experiment("x", "2026-12-15", PASSING)
    records[0] = {**records[0], "agentao_commit": "other"}
    assert runner.report(records)["experiments"] == {}
    unlabeled = [{k: v for k, v in r.items() if k != "experiment_id"} for r in _experiment("y", "2026-12-15", PASSING)]
    assert runner.report(unlabeled)["experiments"] == {}
    assert "no decision" in capsys.readouterr().out
