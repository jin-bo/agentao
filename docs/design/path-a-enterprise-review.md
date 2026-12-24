---
status: reference
---

# Path A Review: Enterprise Deployments as the Adoption Signal

**Status:** Accepted 2026-12-25. In force; it takes precedence over the roadmap as described in §4.
**Audience:** Agentao maintainers.
**Companion:** `path-a-enterprise-review.zh.md`.
**Related:** [path-a-roadmap.md](path-a-roadmap.md). The §7.2 guardrail fired at the 2026-10-31 checkpoint, and §15.3 asks for a separate review document instead of an edit to the roadmap. This is that document.

## 1. The question

The roadmap measures Path A by public signals: PyPI downloads, GitHub dependents and other people's `pyproject.toml` files. The maintainer mainly promotes Agentao in enterprise settings, where deployments are usually in private repositories and networks. Those signals cannot show them.

| Source | What it says |
|---|---|
| Public data, 2026-12-24 | No verified external Python host |
| Maintainer's report, 2026-12-25 | Enterprise teams use Agentao both embedded in Python and over ACP. At least one project is in regular use as §3 defines it |

So enterprise use exists, and Python embedding is part of it. The 2027-01-31 checkpoint confirms regular use for each surface.

## 2. Decision

Keep the embed-first direction. Change how it is measured.

| Roadmap section | Before | Now |
|---|---|---|
| §2.1 success metrics | Downloads, dependents, `pyproject.toml` hits | Enterprise projects in trial and in regular use, each counted once and listed by integration surface (Python, ACP, `agentao run`). The API-break and mypy targets stay |
| §4 P1 gate | At least 3 lighthouse adopters | A named need from an enterprise project. The triggers in the P1 table stay. An item that is not in the table needs the same need from two projects |
| §7.2 guardrail | Three flat months of downloads and dependents | See §3 |
| §14 outreach | Pull requests to open-source projects | Enterprise trials, with a governance demo that needs no API key |

A project in regular use is not by itself a request for a feature. A need counts only when the team states it.

Public numbers are still collected each month, as background only. The §2.3 non-goals stay. An enterprise need can reopen one of them, with its own design record.

### Which claim is tested

Path A's core claim is that Python projects depend on Agentao. Enterprise use through ACP or `agentao run` shows that Agentao is useful. It does not test that claim. The two results are reported separately:

- **Enterprise use:** met by a project in regular use on any surface.
- **Python embedding:** met only by a project in regular use that embeds Agentao in Python.

## 3. New guardrail

**Regular use** means that, on the checkpoint date:

- a team other than the maintainer used Agentao for real work in each of the last 4 weeks, and
- the team plans to continue.

A project that has stopped does not count, and an earlier record is not evidence for a later checkpoint. A project whose state is unknown is listed as unknown.

| Date | Check |
|---|---|
| 2027-01-31 | Complete the private record. Check the last 4 weeks and the reported blockers |
| 2027-04-30 | Check the last 4 weeks again, then use the table below |

| Result on 2027-04-30 | Decision |
|---|---|
| Regular use, with at least one Python embedding | Path A continues. Write its successor document |
| Regular use, but only through ACP or `agentao run` | Enterprise use is met; the embedding claim stays untested. The successor document must either widen the positioning to those surfaces or say how the claim will be tested |
| No regular use | Choose between Path B, Path C and stepping back. Do not change the metrics a second time to avoid that choice |
| Only unknown states | Find out before deciding. Do not count them as use |

Whether a second team can reuse the same integration is worth tracking, because it shows whether adoption repeats. It is not a condition for April.

**Private record.** Keep it outside this repository: an anonymous project and team label, integration surface, version, use in the last 4 weeks, intent to continue, blockers and the date last confirmed. Public documents carry no customer names, topology or contract details.

## 4. Which rules apply

This document takes precedence wherever it conflicts with the roadmap. Besides the four sections in §2, that covers:

| Roadmap rule | Now |
|---|---|
| §7.1 Mode 2: no adopter at month 6 stops all P1 work | Replaced by the P1 gate in §2 |
| §14.5 and §14.6: lighthouse tracking, and flat dependents trigger a review | Replaced by §3 |
| §15.3: flat downloads or dependents fire the guardrail | Background only; they fire nothing |
| §16.1: the January and April checkpoint questions | Replaced by the tables in §3 |
| §16.4: retirement when §7.2 fires | Follows the guardrail in §3. The roadmap still retires at the 2027-04-30 review, whatever the result |

All other roadmap rules stay, and so does its text.

## 5. Work order

A real blocker that an enterprise project reports goes first.

1. 0.6.2, `ask_user`: when a batch also has calls with side effects, only the question runs. The other calls are skipped, and the model issues them again after it has read the answer, with a new permission check. "Cancelled" and "interaction not available" each get their own defined behaviour.
2. `check-claims` notices an edit after the last passing test. Add deterministic regression tasks from user reports.
3. In parallel: the governance demo. Also list the private interfaces that the maintainer's own hosts call, and decide for each one whether to make it public, replace it or leave it. This is maintenance, not evidence of enterprise demand.
4. Before the 0.7.0 release: add an SDK version matrix to CI, and rehearse the upgrade on guanlan and chahua.
5. In 0.7.0: remove the interfaces that the changelog says are removed there.

## 6. Left open

If only ACP or `agentao run` is in regular use in April, the maintainer decides then whether to widen the positioning (§3).
