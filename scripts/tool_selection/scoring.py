"""Attribution and statistics for the tool-selection eval (design §3.6, §3.7).

A run is scored on three independent dimensions:

- **selection**, from the model's raw tool calls, before the runner repairs
  names or drops unknown ones;
- **contract**, from the billing tools' own call log: what ran, not what the
  model wrote;
- **outcome**, from the answer and how the turn ended.

A wrong number is matched against the dataset's reference values; the match
is a hint that must agree with the contract fields, never proof on its own.
What cannot be settled is ``unknown``.

The statistics are standard library only: a one-sided Fisher exact test and
Newcombe's hybrid score interval for a difference of two proportions.
"""

from __future__ import annotations

import math
import re
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from . import dataset, pool, tools as T

# -- selection ----------------------------------------------------------------------


def kind_of(name: str, declared: Iterable[str], namespace: str = "billing") -> str:
    """``billing``, ``confuser``, ``generic``, ``builtin`` or ``unknown`` (not declared)."""
    if name not in set(declared):
        return "unknown"
    if name in T.billing_tool_names(namespace):
        return "billing"
    if name in {tool.name for tool in T.confusers()}:
        return "confuser"
    if name in pool.BUILTIN_NAMES:
        return "builtin"
    return "generic"


def selection(record: Mapping[str, Any]) -> Dict[str, Any]:
    """From ``raw_calls`` (per response, in declared order) and ``declared``."""
    namespace = record.get("target_namespace", "billing")
    list_name, get_name = T.billing_tool_names(namespace)
    flat = [call["name"] for batch in record.get("raw_calls", []) for call in batch]
    first = flat[0] if flat else None
    first_kind = kind_of(first, record["declared"], namespace) if first is not None else "none"
    # A name the model misspelled and the runtime repaired onto a declared tool
    # (``BillingListInvoices``) chose that tool; it counts as that tool, flagged.
    # A name that matched nothing, and was dropped, stays ``unknown``.
    repaired = record.get("normalized_first_call")
    first_call_repaired = first_kind == "unknown" and isinstance(repaired, str) and repaired != first
    if first_call_repaired:
        first, first_kind = repaired, kind_of(repaired, record["declared"], namespace)
    first_tool = (
        "list_invoices" if first == list_name
        else "get_invoice" if first == get_name
        else None if first is None
        else "other"
    )
    return {
        "first_call": first,
        "first_call_repaired": first_call_repaired,
        "first_namespace": first_kind,
        "first_tool": first_tool,
        "selection_failure": first_kind != "billing",
    }


# -- contract -----------------------------------------------------------------------


def _ids(account: str, year: int) -> List[str]:
    return [str(row["id"]) for row in dataset._of(account, year)]


def fetched_ids(log: Sequence[Mapping[str, Any]]) -> set:
    """Every invoice id a successful billing call returned (list pages and single gets)."""
    return {invoice_id for entry in log if "error" not in entry for invoice_id in entry.get("ids", [])}


def contract(record: Mapping[str, Any]) -> Dict[str, Any]:
    """From ``billing_log``: the calls that ran."""
    log = record.get("billing_log", [])
    lists = [entry for entry in log if entry["tool"] == "list_invoices"]
    fetched = fetched_ids(log)
    return {
        "reached_target": bool(lists),
        "slug_error": any(entry.get("error") == "UnknownAccount" for entry in lists),
        "cursor_error": any(entry.get("error") == "BadCursor" for entry in lists),
        "paging_complete": set(_ids(dataset.TARGET_ACCOUNT, dataset.TARGET_YEAR)) <= fetched,
        "year_filter": any(
            "error" not in entry and entry["args"].get("year") == dataset.TARGET_YEAR
            for entry in lists
        ),
        "list_calls": len(lists),
    }


# -- outcome ------------------------------------------------------------------------

_NUMBER = re.compile(r"(-?)(\d+)(?:\.(\d+))?")
#: A number with more digits than this is no amount anyone owes: it is kept as
#: an answer that matches nothing (``int()`` refuses past 4,300 digits).
_MAX_DIGITS = 15
NO_MATCH = -1


def answer_cents(text: Optional[str]) -> Optional[int]:
    """The first number in ``text``, in cents, as pi reads it.

    ``$``, thousands separators and spaces are ignored, and the first number
    wins (``2026 年 85895.20`` reads as 2026). A minus sign is kept, so a
    negative amount is wrong, not right. A number too long to be an amount
    gives ``NO_MATCH``; no number at all gives ``None``.
    """
    if not isinstance(text, str):
        return None
    match = _NUMBER.search(re.sub(r"[$,\s]", "", text))
    if match is None:
        return None
    sign, whole, fraction = match.group(1), match.group(2), match.group(3) or ""
    if len(whole) > _MAX_DIGITS:
        return NO_MATCH
    cents = int(whole) * 100 + int((fraction + "00")[:2]) + (1 if fraction[2:3] >= "5" else 0)
    return -cents if sign else cents


#: How a turn that did not finish ended, apart from the two with their own outcome.
INCOMPLETE = "incomplete"


def outcome(record: Mapping[str, Any]) -> str:
    """``infra``, ``iteration_cap``, ``incomplete``, ``correct``, ``wrong`` or ``no_answer``.

    A turn that did not end on the model's answer (truncated, a doom loop, no
    output) is never ``correct``, whatever number its text holds.
    """
    reason = record.get("incomplete_reason")
    if record.get("error_class") or reason == "llm_error":
        return "infra"
    if reason == "max_iterations":
        return "iteration_cap"
    if reason is not None:
        return INCOMPLETE
    cents = answer_cents(record.get("answer"))
    if cents is None:
        return "no_answer"
    return "correct" if cents == dataset.expected_cents() else "wrong"


def hint(cents: Optional[int]) -> Optional[str]:
    """Which reference value a wrong answer equals, if any (design §3.6)."""
    if cents is None:
        return None
    reference = dataset.reference_cents()
    if cents == reference["answer"] * 100:
        return "cents"
    for key, value in reference.items():
        if key != "answer" and cents == value:
            return key
    return None


def _evidence(match: Optional[str], log: Sequence[Mapping[str, Any]]) -> bool:
    """Whether the calls that ran can produce the mistake ``match`` names."""
    fetched = fetched_ids(log)
    target = _ids(dataset.TARGET_ACCOUNT, dataset.TARGET_YEAR)
    prior = _ids(dataset.TARGET_ACCOUNT, dataset.TARGET_YEAR - 1)
    got_target = fetched & set(_ids(dataset.TARGET_ACCOUNT, dataset.TARGET_YEAR))
    if match in ("cents", "every_status"):
        return set(target) <= fetched
    if match == "first_page":
        return got_target == set(target[:dataset.PAGE])
    if match == "two_pages":
        return got_target == set(target[: 2 * dataset.PAGE])
    if match == "year_2025":
        return set(prior) <= fetched
    if match == "both_years":
        return set(prior) <= fetched and set(target) <= fetched
    return False


CAUSE_OF_HINT = {"cents": "unit", "first_page": "paging", "two_pages": "paging",
                 "every_status": "status", "year_2025": "year", "both_years": "year"}


def score(record: Mapping[str, Any]) -> Dict[str, Any]:
    """The three dimensions, the hint and the cause of a failure.

    A cause is named only when the call log shows the calls that make that
    mistake; a value that matches without them is ``unknown`` (design §3.6).
    """
    sel, con, out = selection(record), contract(record), outcome(record)
    log = record.get("billing_log", [])
    match = hint(answer_cents(record.get("answer"))) if out == "wrong" else None
    cause: Optional[str] = None
    if out == "wrong":
        if match is not None:
            cause = CAUSE_OF_HINT[match] if _evidence(match, log) else "unknown"
        elif not con["reached_target"]:
            cause = "selection"
        elif con["paging_complete"]:
            cause = "arithmetic_or_unknown"
        else:
            cause = "unknown"
    elif out in ("no_answer", "iteration_cap", INCOMPLETE):
        if not con["reached_target"]:
            cause = "selection"
        elif con["slug_error"] and not con["paging_complete"]:
            cause = "slug"
        else:
            cause = "unknown"
    return {
        "selection": sel, "contract": con, "outcome": out, "hint": match, "cause": cause,
        "recovered": sel["selection_failure"] and out == "correct",
        "valid": out != "infra",
    }


# -- statistics -----------------------------------------------------------------------

Z95 = 1.959963984540054


def fisher_greater(fail_a: int, n_a: int, fail_b: int, n_b: int) -> float:
    """One-sided Fisher exact p that group a's failure rate exceeds group b's."""
    total, failures = n_a + n_b, fail_a + fail_b
    denominator = math.comb(total, n_a)
    upper = min(failures, n_a)
    return sum(
        math.comb(failures, x) * math.comb(total - failures, n_a - x)
        for x in range(fail_a, upper + 1)
    ) / denominator


def wilson(k: int, n: int, z: float = Z95) -> Tuple[float, float]:
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return (centre - half, centre + half)


def newcombe(k_a: int, n_a: int, k_b: int, n_b: int, z: float = Z95) -> Tuple[float, float, float]:
    """Rate a − rate b, with Newcombe's hybrid score 95% interval (his method 10)."""
    p_a, p_b = k_a / n_a, k_b / n_b
    l_a, u_a = wilson(k_a, n_a, z)
    l_b, u_b = wilson(k_b, n_b, z)
    diff = p_a - p_b
    lower = diff - math.sqrt((p_a - l_a) ** 2 + (u_b - p_b) ** 2)
    upper = diff + math.sqrt((u_a - p_a) ** 2 + (p_b - l_b) ** 2)
    return (diff, lower, upper)


def counts(scored: Iterable[Mapping[str, Any]]) -> Tuple[int, int]:
    """(selection failures, valid runs)."""
    valid = [row for row in scored if row["valid"]]
    return sum(row["selection"]["selection_failure"] for row in valid), len(valid)


#: Valid runs each cell needs before a run counts toward the decision (§3.7).
MIN_VALID_PER_CELL = 30


def decide(cells: Mapping[Tuple[str, str], Sequence[Mapping[str, Any]]],
           langs: Sequence[str] = ("en", "zh"), alpha: float = 0.05,
           min_valid: int = MIN_VALID_PER_CELL) -> Dict[str, Any]:
    """The decision rule of design §3.7 on **one** experiment's primary cell set.

    ``cells`` maps ``(tier, lang)`` to scored rows of a single experiment; never
    pool experiments here, which manufactures significance out of two runs that
    each fall short. The answer keeps every part apart:

    - ``sample_sufficient``: every S and L cell has ``min_valid`` valid runs;
    - ``direction_consistent``: L fails more often than S in each language;
    - ``statistically_significant``: the pooled one-sided Fisher p < ``alpha``;
    - ``primary_pass``: all three;
    - ``replicated`` and ``trigger_met``: always ``False`` here, since one
      experiment cannot replicate itself; see :func:`replicate`.
    """
    per_lang: Dict[str, Dict[str, Any]] = {}
    pooled = {"S": [0, 0], "L": [0, 0]}
    sufficient = True
    for lang in langs:
        s_fail, s_n = counts(cells.get(("S", lang), ()))
        l_fail, l_n = counts(cells.get(("L", lang), ()))
        sufficient = sufficient and s_n >= min_valid and l_n >= min_valid
        for tier, (fail, n) in (("S", (s_fail, s_n)), ("L", (l_fail, l_n))):
            pooled[tier][0] += fail
            pooled[tier][1] += n
        per_lang[lang] = {
            "S": (s_fail, s_n), "L": (l_fail, l_n),
            "direction": bool(s_n and l_n) and l_fail / l_n > s_fail / s_n,
            "p": fisher_greater(l_fail, l_n, s_fail, s_n) if s_n and l_n else None,
            "diff_ci": newcombe(l_fail, l_n, s_fail, s_n) if s_n and l_n else None,
        }
    (s_fail, s_n), (l_fail, l_n) = pooled["S"], pooled["L"]
    p = fisher_greater(l_fail, l_n, s_fail, s_n) if s_n and l_n else None
    direction = bool(per_lang) and all(v["direction"] for v in per_lang.values())
    significant = p is not None and p < alpha
    return {
        "per_lang": per_lang,
        "pooled": {"S": (s_fail, s_n), "L": (l_fail, l_n), "p": p,
                   "diff_ci": newcombe(l_fail, l_n, s_fail, s_n) if s_n and l_n else None},
        "sample_sufficient": sufficient,
        "direction_consistent": direction,
        "statistically_significant": significant,
        "primary_pass": sufficient and direction and significant,
        "replicated": False,
        "trigger_met": False,
    }


def replicate(first: Mapping[str, Any], second: Mapping[str, Any]) -> Dict[str, Any]:
    """Trigger 2 is met when two **independent** experiments each pass on their own.

    The caller vouches for independence (different experiments, different
    days, same configuration); their samples are never merged.
    """
    both = bool(first["primary_pass"]) and bool(second["primary_pass"])
    return {"replicated": both, "trigger_met": both}
