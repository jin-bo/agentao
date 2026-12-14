"""Pi's billing dataset, reproduced bit for bit, and the answers derived from it.

Pi (``packages/evals/evals/codemode-tools.eval.ts`` at ``7bfd08bd2``) draws its
invoices from a linear congruential generator written in JavaScript:
``seed = (seed * 1_103_515_245 + 12_345) % 2 ** 31``. JavaScript computes that
in doubles, and the product passes 2**53, so it rounds. Python integers do not
round, and give a different sequence from the second draw. So the generator
here computes in floats, as JavaScript does, and rounds amounts the way
``Math.round`` does (half up), not with Python's ``round`` (half to even).
Checked against pi's TypeScript under Node on 2026-12-14: all 192 invoices match.
"""

from __future__ import annotations

import hashlib
import json
import math
from typing import Dict, List, Optional, Tuple

ACCOUNTS: Tuple[str, ...] = ("northwind-robotics", "acme-corp", "globex", "initech")
YEARS: Tuple[int, ...] = (2025, 2026)
PAGE = 10

#: The task: what the target account paid in the target year.
TARGET_ACCOUNT = "northwind-robotics"
TARGET_YEAR = 2026

Invoice = Dict[str, object]


def generate_invoices() -> List[Invoice]:
    """Twice-monthly invoices for 2025 and 2026, newest first, as pi builds them."""
    seed = 77.0

    def random() -> float:
        nonlocal seed
        seed = math.fmod(seed * 1_103_515_245.0 + 12_345.0, 2.0**31)
        return seed / 2.0**31

    invoices: List[Invoice] = []
    for account in ACCOUNTS:
        for year in YEARS:
            for month in range(1, 13):
                for day in (1, 15):
                    issued = f"{year}-{month:02d}-{day:02d}"
                    # The order of the two draws is pi's: status, then amount.
                    if random() < 0.08:
                        status = "void"
                    elif year == 2026 and month == 12 and day == 15:
                        status = "open"
                    else:
                        status = "paid"
                    amount = math.floor(400_000 * (0.8 + random() * 0.4) + 0.5)
                    invoices.append({
                        "id": f"inv_{len(invoices) + 1}",
                        "account": account,
                        "issued": issued,
                        "amount": amount,
                        "status": status,
                    })
    # ``sorted`` is stable, as JavaScript's ``Array.prototype.sort`` is.
    return sorted(invoices, key=lambda row: str(row["issued"]), reverse=True)


INVOICES: Tuple[Invoice, ...] = tuple(generate_invoices())


def dataset_hash(invoices: Tuple[Invoice, ...] = INVOICES) -> str:
    """SHA-256 of the dataset as canonical JSON: written into every record."""
    text = json.dumps(list(invoices), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _of(account: str, year: Optional[int]) -> List[Invoice]:
    return [
        row for row in INVOICES
        if row["account"] == account
        and (year is None or str(row["issued"]).startswith(f"{year}-"))
    ]


def paid_cents(rows: List[Invoice]) -> int:
    return sum(int(row["amount"]) for row in rows if row["status"] == "paid")


def expected_cents(account: str = TARGET_ACCOUNT, year: int = TARGET_YEAR) -> int:
    """The answer, from the whole dataset: paid invoices only, in cents."""
    return paid_cents(_of(account, year))


def reference_cents() -> Dict[str, int]:
    """The answer and the wrong totals a contract mistake produces.

    Matching a wrong answer against these is a hint to its cause, never proof
    (design §3.6). All values are distinct.
    """
    target = _of(TARGET_ACCOUNT, TARGET_YEAR)
    prior = _of(TARGET_ACCOUNT, TARGET_YEAR - 1)
    answer = paid_cents(target)
    return {
        "answer": answer,
        "first_page": paid_cents(target[:PAGE]),
        "two_pages": paid_cents(target[: 2 * PAGE]),
        "every_status": sum(int(row["amount"]) for row in target),
        "year_2025": paid_cents(prior),
        "both_years": answer + paid_cents(prior),
    }


class UnknownAccount(ValueError):
    pass


class BadCursor(ValueError):
    pass


def list_invoices_page(
    account: object, year: object = None, cursor: object = None,
) -> Dict[str, object]:
    """One page of ``billing_list_invoices``: newest first, ``PAGE`` at a time.

    ``next_cursor`` is ``c<offset>`` while more exist and absent on the last
    page, as in pi. Pi turns a malformed cursor into ``NaN`` and returns an
    empty page; here any cursor this listing did not issue is an error, so a
    model that invents one learns so.
    """
    if account not in ACCOUNTS:
        raise UnknownAccount(f'Unknown account "{account}".')
    if year is not None and (isinstance(year, bool) or not isinstance(year, int)):
        raise ValueError(f'"year" must be an integer, not "{year}".')
    rows = _of(str(account), year)
    # Only cursors this listing can issue are accepted: no ``c0``, no leading
    # zeros, no other digits than ASCII, no offset past the end.
    issued = {f"c{offset}": offset for offset in range(PAGE, len(rows), PAGE)}
    start = 0
    if cursor is not None:
        if not isinstance(cursor, str) or cursor not in issued:
            raise BadCursor(f'Unknown cursor "{cursor}".')
        start = issued[cursor]
    page: Dict[str, object] = {"invoices": rows[start:start + PAGE]}
    if start + PAGE < len(rows):
        page["next_cursor"] = f"c{start + PAGE}"
    return page


def get_invoice(invoice_id: object) -> Invoice:
    for row in INVOICES:
        if row["id"] == invoice_id:
            return row
    raise LookupError(f'Unknown invoice "{invoice_id}".')
