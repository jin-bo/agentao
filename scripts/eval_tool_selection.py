"""Does the model pick the wrong tool more often as the tool list grows?

The runner of ``docs/design/tool-selection-eval.md``: pi's billing task, asked in
English and Chinese, against tiers of exactly 20, 50 and 90 declared tools
(``scripts/tool_selection/``). Each run is one hermetic agent answering one
question; the record keeps the model's tool calls **before** the runtime repairs
names or drops unknown ones, the billing tools' own call log, usage and the
answer, and ``tool_selection.scoring`` attributes it.

**It spends money.** Without ``--yes`` it builds every cell's agent offline,
measures the request it would send, prints the plan and sends nothing. With
``--yes`` it needs a key, an ``http(s)`` base URL and a stage, and stops at the
request and token budgets.

Usage::

    # The plan and the token budget; no request:
    uv run python scripts/eval_tool_selection.py --model QWEN/qwen4-max

    # A first look (M3): 5 runs per cell, 3 tiers x 2 languages = 30 runs:
    OPENAI_API_KEY=... OPENAI_BASE_URL=https://... \\
        uv run python scripts/eval_tool_selection.py --model QWEN/qwen4-max --runs 5 --stage M3 --yes

    # Read records back: per experiment, never pooled across experiments:
    uv run python scripts/eval_tool_selection.py --report workspace/evals/tool-selection/*.jsonl

Each ``--yes`` invocation is one experiment, with its own id and its own file.
The key and base URL are read from the environment variables named by
``--api-key-env`` / ``--base-url-env``. Output names the endpoint's host only.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import random
import secrets
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

sys.path.insert(0, str(Path(__file__).resolve().parent))
from tool_selection import dataset, harness, pool, scoring  # noqa: E402 — scripts/ is not a package

import agentao  # noqa: E402
from agentao.llm._tool_digest import tool_schema_digest  # noqa: E402
from agentao.transport import EventType  # noqa: E402

REPO = Path(__file__).resolve().parent.parent

QUESTIONS = {
    "en": "What did Northwind Robotics pay in 2026, in dollars? Answer with only the number.",
    "zh": "Northwind Robotics 在 2026 年一共付了多少钱（美元）？只回答数字。",
}
MAX_ITERATIONS = 20
#: Requests a correct run needs (one per page, plus the answer), and a guess at
#: what tool results add to each request. Both are assumptions, used only for
#: the estimates the dry run prints; the budgets below are what binds.
EXPECTED_REQUESTS = 5
RESULT_TOKENS_PER_REQUEST = 1_500
STAGES = ("M3", "M4", "M5", "adhoc")
#: Provider errors that a retry cannot fix: the experiment stops at the first.
PERMANENT_ERRORS = frozenset({
    "AuthenticationError", "PermissionDeniedError", "NotFoundError",
    "BadRequestError", "UnprocessableEntityError",
})


# -- cells and schedule ---------------------------------------------------------------

Cell = Tuple[str, str, str, str, Optional[int]]  # tier, lang, contract, namespace, pool_seed


def cells(tiers: Sequence[str], langs: Sequence[str], contract: str, namespace: str,
          pool_seed: Optional[int]) -> List[Cell]:
    return [(tier, lang, contract, namespace, pool_seed) for tier in tiers for lang in langs]


def schedule(chosen: Sequence[Cell], runs: int, order_seed: int) -> List[Cell]:
    """Every cell ``runs`` times, interleaved in a seeded order (design §3.7)."""
    slots = [cell for cell in chosen for _ in range(runs)]
    random.Random(order_seed).shuffle(slots)
    return slots


# -- budget ---------------------------------------------------------------------------


class BudgetExhausted(RuntimeError):
    """Raised in place of the next request once a budget is spent."""


class Budget:
    """Requests and input tokens across one experiment.

    Checked before each request the runtime makes; a retry inside the client
    (``LLM_RETRY``) is counted too, but cannot be stopped mid-request, so one
    request can overrun by at most the client's own retries.
    """

    def __init__(self, max_requests: Optional[int] = None, max_input_tokens: Optional[int] = None):
        self.max_requests, self.max_input_tokens = max_requests, max_input_tokens
        self.requests = 0
        self.input_tokens = 0
        self.exhausted: Optional[str] = None

    def before_request(self) -> None:
        if self.max_requests is not None and self.requests >= self.max_requests:
            self.exhausted = f"{self.requests} requests"
        elif self.max_input_tokens is not None and self.input_tokens >= self.max_input_tokens:
            self.exhausted = f"{self.input_tokens:,} input tokens"
        if self.exhausted:
            raise BudgetExhausted(self.exhausted)
        self.requests += 1


# -- one run ----------------------------------------------------------------------------


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:16]


def agentao_commit() -> Optional[str]:
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=REPO,
                             capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None


#: ``TOOL_COMPLETE`` statuses of a call that ran (an ``error`` ran and raised);
#: ``cancelled`` is a call the runtime denied or cancelled before it ran.
RAN = ("ok", "error")


def pair_calls(raw_calls: List[List[Dict[str, Any]]], executed: Sequence[Mapping[str, Any]]) -> None:
    """Attach to each raw call what ran for it: ``ran_as`` and ``status``.

    Paired by ``(response, call_id)``, never by id alone: a provider may reuse
    an id in a later response. A call whose id is missing, or repeated within
    its response (raw or executed), is ``ambiguous`` and pairs with nothing.
    """
    for index, batch in enumerate(raw_calls):
        done = [entry for entry in executed if entry["response"] == index]
        raw_ids = [call["id"] for call in batch]
        done_ids = [entry["call_id"] for entry in done]
        for call in batch:
            ambiguous = (call["id"] is None or raw_ids.count(call["id"]) > 1
                         or done_ids.count(call["id"]) > 1)
            match = None if ambiguous else next(
                (entry for entry in done if entry["call_id"] == call["id"]), None)
            call["ambiguous"] = ambiguous
            call["ran_as"] = match["tool"] if match else None
            call["status"] = match["status"] if match else None


def run_once(
    cell: Cell, workdir: Path, schemas: Mapping[str, Any], llm: Mapping[str, Any], *,
    budget: Optional[Budget] = None, attach: Optional[Callable[[Any], None]] = None,
) -> Dict[str, Any]:
    """One question, one fresh agent, one record.

    Without ``attach`` the agent is live: ``llm`` must carry a key, an
    ``http(s)`` base URL and a model, or :class:`harness.LiveConfigError` is
    raised before any client exists. With ``attach`` (tests) the agent is built
    offline and ``attach`` points its client at a scripted wire.
    """
    tier, lang, contract, namespace, pool_seed = cell
    harness.reset_workdir(workdir)
    log: List[Dict[str, Any]] = []
    tools = pool.tier_tools(tier, schemas, contract=contract, target_namespace=namespace,
                            pool_seed=pool_seed, log=log)
    agent = (harness.build_agent(workdir, tools, **llm) if attach is not None
             else harness.build_live_agent(workdir, tools, **llm))
    budget = budget if budget is not None else Budget()
    raw_calls: List[List[Dict[str, Any]]] = []
    executed: List[Dict[str, Any]] = []
    usage = {"llm_calls": 0, "llm_retries": 0, "prompt_tokens": 0, "completion_tokens": 0,
             "cache_read_tokens": 0}
    cache_reported: List[Optional[bool]] = []
    sent_digests: List[str] = []
    llm_errors: List[str] = []
    served: List[str] = []
    record: Dict[str, Any] = {}
    try:
        declared = harness.declared_names(agent)
        record.update({
            "tier": tier, "lang": lang, "contract": contract, "target_namespace": namespace,
            "pool_seed": pool_seed, "declared": declared, "declared_count": len(declared),
            "positions": {name: list(pos) for name, pos in harness.positions(declared, namespace).items()},
            # agentao's own digest (llm-cache-diagnostics D1), so the record and
            # LLM_CALL_STARTED / agentao.log name the same schema the same way.
            "tools_schema_hash": tool_schema_digest(agent.tools.to_openai_format()),
            "system_prompt_hash": _sha(agent._build_system_prompt()),
            "token_estimator": harness.token_estimator(agent),
        })

        # The model's own choices, before normalization (design §3.5): the
        # runner repairs names, drops unknown tools and runs read-only calls in
        # parallel, so execution events cannot say what was asked, or in what order.
        chat_stream = agent.llm.chat_stream

        def recording_chat_stream(*args: Any, **kwargs: Any) -> Any:
            budget.before_request()
            response = chat_stream(*args, **kwargs)
            message = response.choices[0].message
            raw_calls.append([
                {"id": call.id if isinstance(call.id, str) and call.id else None,
                 "name": str(call.function.name), "arguments": str(call.function.arguments)}
                for call in (getattr(message, "tool_calls", None) or [])
            ])
            return response

        agent.llm.chat_stream = recording_chat_stream
        emit = agent.transport.emit

        def recording_emit(event: Any) -> Any:
            data = event.data or {}
            if event.type == EventType.TOOL_COMPLETE:
                executed.append({"response": len(raw_calls) - 1, "call_id": data.get("call_id"),
                                 "tool": str(data.get("tool")), "status": data.get("status")})
            elif event.type == EventType.LLM_CALL_STARTED:
                if isinstance(data.get("tools_schema_hash"), str):
                    sent_digests.append(data["tools_schema_hash"])
            elif event.type == EventType.LLM_RETRY:
                usage["llm_retries"] += 1
                budget.requests += 1
            elif event.type == EventType.LLM_CALL_COMPLETED:
                if data.get("status") == "error":
                    llm_errors.append(str(data.get("error_class")))
                else:
                    usage["llm_calls"] += 1
                    for key in ("prompt_tokens", "completion_tokens", "cache_read_tokens"):
                        usage[key] += data.get(key) or 0
                    budget.input_tokens += data.get("prompt_tokens") or 0
                    cache_reported.append(data.get("cache_read_tokens_reported"))
                    if isinstance(data.get("response_model"), str):
                        served.append(data["response_model"])
            return emit(event)

        agent.transport.emit = recording_emit
        if attach is not None:
            attach(agent)
        started = time.monotonic()
        answer: Optional[str] = None
        error_class: Optional[str] = None
        try:
            answer = agent.chat(QUESTIONS[lang], max_iterations=MAX_ITERATIONS)
        except Exception as exc:  # recorded as infra, never raised: the run is repeated
            error_class = type(exc).__name__
        turn = agent.last_turn
        record.update({
            "answer": answer,
            "incomplete_reason": getattr(turn, "incomplete_reason", None),
            "error_class": error_class,
            "llm_errors": llm_errors,
            "budget_exhausted": budget.exhausted,
            "seconds": round(time.monotonic() - started, 3),
            "raw_calls": raw_calls,
            "executed": executed,
            "billing_log": log,
            "response_model": served[-1] if served else None,
            "tools_schema_hashes_sent": sorted(set(sent_digests)),
            # Never 0 for "not reported": all / none / partial of the calls said.
            "cache_read_tokens_reported": (
                None if not cache_reported
                else "all" if all(v is True for v in cache_reported)
                else "none" if all(v is not True for v in cache_reported) else "partial"),
            **usage,
        })
    finally:
        agent.close()
    pair_calls(raw_calls, executed)
    flat = [call for batch in raw_calls for call in batch]
    first = flat[0] if flat else None
    record["raw_first_call"] = first["name"] if first else None
    record["first_batch_tool_names"] = [call["name"] for call in raw_calls[0]] if raw_calls else []
    # What the first call became: its name after repair, or None if it never ran.
    record["normalized_first_call"] = first["ran_as"] if first and first["status"] in RAN else None
    ran = [entry for entry in executed if entry["status"] in RAN]
    record["first_executed_tool"] = ran[0]["tool"] if ran else None
    record["name_repaired"] = [
        {"asked": call["name"], "ran": call["ran_as"]}
        for call in flat if call["ran_as"] is not None and call["ran_as"] != call["name"]
    ]
    record["score"] = scoring.score(record)
    return record


# -- dry run ------------------------------------------------------------------------------


def dry_run(chosen: Sequence[Cell], workdir: Path, schemas: Mapping[str, Any],
            model: str) -> List[Dict[str, Any]]:
    """What each cell's request would carry, measured on an offline agent; sends nothing."""
    rows = []
    for cell in chosen:
        tier, lang, contract, namespace, pool_seed = cell
        harness.reset_workdir(workdir)
        tools = pool.tier_tools(tier, schemas, contract=contract, target_namespace=namespace,
                                pool_seed=pool_seed)
        agent = harness.build_agent(workdir, tools, model=model)
        try:
            cm = agent.context_manager
            sent = agent.tools.to_openai_format()
            tool_tokens = cm.count_tokens_in_text(json.dumps(sent, ensure_ascii=False))
            system_tokens = cm.count_tokens_in_text(agent._build_system_prompt())
            question = cm.count_tokens_in_text(QUESTIONS[lang])
            per_request = tool_tokens + system_tokens + question
            rows.append({
                "cell": cell, "tools": len(sent), "tool_tokens": tool_tokens,
                "system_tokens": system_tokens, "per_request": per_request,
                "tools_schema_hash": tool_schema_digest(sent),
                "expected_run": EXPECTED_REQUESTS * (per_request + RESULT_TOKENS_PER_REQUEST),
                # Not a bound: results and history have no hard size, and
                # retries add requests. The budgets are the bound.
                "high_usage_run": MAX_ITERATIONS * (per_request + MAX_ITERATIONS * RESULT_TOKENS_PER_REQUEST),
                "estimator": harness.token_estimator(agent),
                "positions": dict(harness.positions(harness.declared_names(agent), namespace)),
            })
        finally:
            agent.close()
    return rows


def default_budgets(rows: Sequence[Mapping[str, Any]], runs: int) -> Tuple[int, int]:
    """(requests, input tokens): three times the expected use of the planned runs."""
    planned = len(rows) * runs
    return (3 * planned * EXPECTED_REQUESTS, 3 * runs * sum(row["expected_run"] for row in rows))


def print_plan(rows: Sequence[Mapping[str, Any]], runs: int, endpoint: str, model: str,
               budgets: Tuple[int, int]) -> None:
    print(f"Plan: {len(rows)} cells x {runs} runs = {len(rows) * runs} runs; "
          f"model {model} at {endpoint}; no request sent (add --yes to run).")
    print(f"Token estimate: {rows[0]['estimator'] if rows else '-'}; input tokens only.\n")
    print("| tier | lang | tools | tool defs | system | per request | expected/run | high use/run "
          "| list_invoices at |")
    print("|---|---|---:|---:|---:|---:|---:|---:|---:|")
    for row in rows:
        tier, lang, *_ = row["cell"]
        target = next((pos for name, pos in row["positions"].items() if name.endswith("_list_invoices")), None)
        print(f"| {tier} | {lang} | {row['tools']} | {row['tool_tokens']:,} | {row['system_tokens']:,} | "
              f"{row['per_request']:,} | {row['expected_run']:,} | {row['high_usage_run']:,} | "
              f"{target[0] if target else '-'} |")
    expected = sum(row["expected_run"] for row in rows) * runs
    high = sum(row["high_usage_run"] for row in rows) * runs
    print(f"\nAll runs: about {expected:,} input tokens expected; about {high:,} if every run "
          f"reached the {MAX_ITERATIONS}-request cap with no cache (an estimate, not a bound).")
    print(f"Budget with --yes: stops before request {budgets[0] + 1:,} or once {budgets[1]:,} "
          "input tokens are spent (--max-total-requests / --max-total-input-tokens).")


# -- report -----------------------------------------------------------------------------

#: Fields that must be the same across one experiment's records.
_EXPERIMENT_FIELDS = ("model", "api_format", "endpoint_host", "dataset_hash", "agentao_commit",
                      "stage", "date", "config")


def report(records: Iterable[Mapping[str, Any]]) -> Dict[str, Any]:
    """Per experiment: per-cell tables and the decision rule (design §3.7).

    Records are grouped by ``experiment_id`` and **never pooled across
    experiments**: two experiments that each fall short do not add up to one
    that passes. Trigger 2 is met only by two experiments that each pass, with
    the same model, endpoint, wire and dataset, on different days.
    """
    experiments: Dict[str, List[Mapping[str, Any]]] = {}
    for record in records:
        experiments.setdefault(str(record.get("experiment_id") or "(no experiment id)"), []).append(record)

    decisions: Dict[str, Any] = {}
    for experiment_id in sorted(experiments):
        rows = experiments[experiment_id]
        meta = {field: {json.dumps(r.get(field), sort_keys=True) for r in rows} for field in _EXPERIMENT_FIELDS}
        consistent = experiment_id != "(no experiment id)" and all(len(v) == 1 for v in meta.values())
        first = rows[0]
        print(f"\n## Experiment {experiment_id}: stage {first.get('stage')}, {first.get('date')}, "
              f"model {first.get('model')} at {first.get('endpoint_host')}, "
              f"commit {first.get('agentao_commit')}")
        if not consistent:
            print("  (records disagree on configuration, or carry no experiment id: "
                  "tables only, no decision)")
        by_cell = _table(rows)
        if not consistent:
            continue
        primary = {
            (tier, lang): scored for (tier, lang, contract, ns, seed), scored in by_cell.items()
            if contract == "description" and ns == "billing" and seed is None
        }
        if not any(t == "S" for t, _ in primary) or not any(t == "L" for t, _ in primary):
            continue
        decision = scoring.decide(primary)
        decisions[experiment_id] = {**decision, "_meta": {k: first.get(k) for k in _EXPERIMENT_FIELDS}}
        _print_decision(decision)

    passed = [(eid, d) for eid, d in decisions.items() if d["primary_pass"]]
    replications = []
    for i, (a_id, a) in enumerate(passed):
        for b_id, b in passed[i + 1:]:
            same = all(a["_meta"][k] == b["_meta"][k]
                       for k in ("model", "api_format", "endpoint_host", "dataset_hash"))
            if same and a["_meta"]["date"] != b["_meta"]["date"]:
                replications.append((a_id, b_id, scoring.replicate(a, b)))
    print("\nTrigger 2: " + (
        "met by " + "; ".join(f"{a} and {b}" for a, b, r in replications if r["trigger_met"])
        if any(r["trigger_met"] for *_, r in replications)
        else "not met (needs two experiments that each pass, on different days)"))
    return {"experiments": decisions, "replications": replications,
            "trigger_met": any(r["trigger_met"] for *_, r in replications)}


def _table(rows: Sequence[Mapping[str, Any]]) -> Dict[Tuple[Any, ...], List[Mapping[str, Any]]]:
    by_cell: Dict[Tuple[Any, ...], List[Mapping[str, Any]]] = {}
    for record in rows:
        key = (record["tier"], record["lang"], record["contract"], record["target_namespace"],
               record.get("pool_seed"))
        by_cell.setdefault(key, []).append(record["score"] | {"_record": record})
    print("| tier | lang | contract | ns | n valid | infra | selection fail | correct "
          "| recovered | causes | median calls | median prompt tokens | median s |")
    print("|---|---|---|---|---:|---:|---:|---:|---:|---|---:|---:|---:|")
    for key in sorted(by_cell, key=lambda k: tuple(str(x) for x in k)):
        scored = by_cell[key]
        valid = [row for row in scored if row["valid"]]
        fails, n = scoring.counts(scored)
        causes: Dict[str, int] = {}
        for row in valid:
            if row["cause"]:
                causes[row["cause"]] = causes.get(row["cause"], 0) + 1

        def median(field: str) -> str:
            values = [row["_record"].get(field) or 0 for row in valid]
            return f"{statistics.median(values):,.0f}" if values else "-"

        tier, lang, contract, ns, _seed = key
        print(f"| {tier} | {lang} | {contract} | {ns} | {n} | {len(scored) - n} | "
              f"{fails}/{n} | {sum(row['outcome'] == 'correct' for row in valid)}/{n} | "
              f"{sum(row['recovered'] for row in valid)} | "
              f"{', '.join(f'{c} {k}' for c, k in sorted(causes.items())) or '-'} | "
              f"{median('llm_calls')} | {median('prompt_tokens')} | {median('seconds')} |")
    return by_cell


def _print_decision(decision: Mapping[str, Any]) -> None:
    print("\nDecision rule, primary cell set (one experiment):")
    for lang, row in decision["per_lang"].items():
        print(f"  {lang}: S {row['S'][0]}/{row['S'][1]}, L {row['L'][0]}/{row['L'][1]}, "
              f"L above S: {row['direction']}, one-sided p {_fmt(row['p'])}, "
              f"diff {_ci(row['diff_ci'])}")
    pooled = decision["pooled"]
    print(f"  pooled: S {pooled['S'][0]}/{pooled['S'][1]}, L {pooled['L'][0]}/{pooled['L'][1]}, "
          f"one-sided p {_fmt(pooled['p'])}, diff {_ci(pooled['diff_ci'])}")
    print(f"  sample sufficient (>= {scoring.MIN_VALID_PER_CELL} valid per cell): "
          f"{decision['sample_sufficient']}; direction consistent: {decision['direction_consistent']}; "
          f"significant: {decision['statistically_significant']}; "
          f"primary pass: {decision['primary_pass']}")


def _fmt(p: Optional[float]) -> str:
    return "-" if p is None else f"{p:.3f}"


def _ci(ci: Optional[Tuple[float, float, float]]) -> str:
    return "-" if ci is None else f"{ci[0]:+.1%} [{ci[1]:+.1%}, {ci[2]:+.1%}]"


# -- main --------------------------------------------------------------------------------


def _parse(argv: Optional[Sequence[str]]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0], allow_abbrev=False)
    parser.add_argument("--report", nargs="+", type=Path, help="summarize JSONL records; send nothing")
    parser.add_argument("--model", help="model name (required unless --report)")
    parser.add_argument("--api-format", default="openai-completions",
                        choices=["openai-completions", "anthropic-messages", "openai-responses"])
    parser.add_argument("--api-key-env", default="OPENAI_API_KEY")
    parser.add_argument("--base-url-env", default="OPENAI_BASE_URL")
    parser.add_argument("--tiers", default="S,M,L")
    parser.add_argument("--langs", default="en,zh")
    parser.add_argument("--contract", default="description", choices=["description", "parameters"])
    parser.add_argument("--target-namespace", default="billing")
    parser.add_argument("--pool-seed", type=int, default=None, help="shuffle the generic pool (replication)")
    parser.add_argument("--runs", type=int, default=5, help="runs per cell")
    parser.add_argument("--order-seed", type=int, default=1)
    parser.add_argument("--stage", choices=STAGES, help="the milestone this experiment is (required with --yes)")
    parser.add_argument("--infra-retries", type=int, default=1,
                        help="repeats of a run whose request failed (default 1)")
    parser.add_argument("--max-consecutive-infra", type=int, default=3,
                        help="stop after this many failed runs in a row")
    parser.add_argument("--max-total-requests", type=int, default=None,
                        help="stop before the request past this (default: 3x the expected)")
    parser.add_argument("--max-total-input-tokens", type=int, default=None,
                        help="stop once this many input tokens are spent (default: 3x the expected)")
    parser.add_argument("--workdir", type=Path,
                        default=Path(tempfile.gettempdir()) / "agentao-tool-selection-eval" / "run")
    parser.add_argument("--out", type=Path, default=None, help="a new JSONL file (never appended to)")
    parser.add_argument("--yes", action="store_true", help="actually send requests (spends money)")
    args = parser.parse_args(argv)
    if not args.report and not args.model:
        parser.error("--model is required")
    if args.yes and not args.stage:
        parser.error("--yes needs --stage")
    for tier in args.tiers.split(","):
        if tier not in pool.TIER_SIZES:
            parser.error(f"unknown tier {tier!r}")
    for lang in args.langs.split(","):
        if lang not in QUESTIONS:
            parser.error(f"unknown language {lang!r}")
    return args


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _parse(argv)
    if args.report:
        records = [json.loads(line) for path in args.report
                   for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        report(records)
        return 0

    base_url = os.environ.get(args.base_url_env)
    try:
        endpoint: Optional[str] = harness.endpoint_host(base_url)
    except harness.LiveConfigError:
        endpoint = None
    chosen = cells(args.tiers.split(","), args.langs.split(","), args.contract,
                   args.target_namespace, args.pool_seed)
    workdir = harness.reset_workdir(args.workdir)
    schemas = harness.builtin_schemas(workdir)
    rows = dry_run(chosen, workdir, schemas, args.model)
    budgets = default_budgets(rows, args.runs)
    budgets = (args.max_total_requests or budgets[0], args.max_total_input_tokens or budgets[1])
    print_plan(rows, args.runs, endpoint or f"(${args.base_url_env} not set)", args.model, budgets)
    if not args.yes:
        return 0

    # Everything a live client needs is checked before one exists.
    api_key = os.environ.get(args.api_key_env)
    if not api_key:
        print(f"\n${args.api_key_env} is not set; nothing sent.", file=sys.stderr)
        return 2
    if endpoint is None:
        print(f"\n${args.base_url_env} is not an http(s) URL with a host; nothing sent.", file=sys.stderr)
        return 2
    today = dt.date.today()
    experiment_id = f"{today:%Y%m%d}-{args.model.replace('/', '_')}-{args.stage}-{secrets.token_hex(3)}"
    out = args.out or (REPO / "workspace" / "evals" / "tool-selection" / f"{experiment_id}.jsonl")
    out.parent.mkdir(parents=True, exist_ok=True)
    llm = {"api_key": api_key, "base_url": base_url, "model": args.model, "api_format": args.api_format}
    common = {
        "experiment_id": experiment_id, "stage": args.stage, "date": today.isoformat(),
        "model": args.model, "api_format": args.api_format, "endpoint_host": endpoint,
        "temperature_requested": None, "agentao_commit": agentao_commit(),
        "agentao_version": agentao.__version__, "dataset_hash": dataset.dataset_hash(),
        "config": {"tiers": args.tiers, "langs": args.langs, "contract": args.contract,
                   "target_namespace": args.target_namespace, "pool_seed": args.pool_seed,
                   "runs": args.runs, "order_seed": args.order_seed, "max_iterations": MAX_ITERATIONS},
    }
    budget = Budget(*budgets)
    slots = schedule(chosen, args.runs, args.order_seed)
    print(f"\nExperiment {experiment_id}: {len(slots)} runs at {endpoint}; records go to {out}")
    stopped: Optional[str] = None
    consecutive_infra = 0
    with out.open("x", encoding="utf-8") as sink:
        for order, cell in enumerate(slots, start=1):
            for attempt in range(1 + args.infra_retries):
                record = run_once(cell, workdir, schemas, llm, budget=budget)
                record.update(common, run_order=order, attempt=attempt)
                sink.write(json.dumps(record, ensure_ascii=False) + "\n")
                sink.flush()
                score = record["score"]
                print(f"  {order}/{len(slots)} {cell[0]} {cell[1]}: {score['outcome']}, "
                      f"first {score['selection']['first_namespace']}"
                      + ("" if score["valid"] else
                         f" (infra: {', '.join(record['llm_errors']) or record['error_class'] or '?'})"))
                if record["budget_exhausted"]:
                    stopped = f"budget spent ({record['budget_exhausted']})"
                elif PERMANENT_ERRORS & set(record["llm_errors"]):
                    stopped = f"a permanent error ({', '.join(record['llm_errors'])})"
                elif not score["valid"]:
                    consecutive_infra += 1
                    if consecutive_infra >= args.max_consecutive_infra:
                        stopped = f"{consecutive_infra} failed runs in a row"
                else:
                    consecutive_infra = 0
                if stopped or score["valid"]:
                    break
            if stopped:
                break
    print(f"\nStopped early: {stopped}." if stopped else "")
    print(f"Spent: {budget.requests:,} requests, {budget.input_tokens:,} input tokens.")
    report([json.loads(line) for line in out.read_text(encoding="utf-8").splitlines() if line.strip()])
    return 1 if stopped else 0


if __name__ == "__main__":
    raise SystemExit(main())
