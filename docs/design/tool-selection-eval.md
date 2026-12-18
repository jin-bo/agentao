---
status: deferred
---

# Tool-selection accuracy eval: does the model pick worse as the tool list grows?

**Status:** deferred after M3 (2026-12-17); reopens when a product need calls for a
larger experiment. Revision 5 (2026-12-14, after three reviews). M1 and M2 are built
(§3.10, §3.11): the dataset, tools, harness, scoring and the runner with its dry run.
M3 ran on 2026-12-17 (`qwen4-max` and
`deepseek-v4-1-flash-261214`, 30 runs each): no wrong first tool; the tables are in
[tool-search](tool-search.md) §Measurement. M4 and M5 are deferred (maintainer,
2026-12-17): no clear product need for a larger experiment. From the
pi-mono 2026-12-13 pull (pi `7bfd08bd2`, `packages/evals/evals/codemode-tools.eval.ts`).
Twin: [tool-selection-eval.zh.md](tool-selection-eval.zh.md). Revision 2 fixes the
expected answer (revision 1 ported pi's generator with Python integers and got a
different dataset), records the model's choice before name repair, removes a duplicate
tool name, closes the MCP and built-in leaks, and splits attribution into three
dimensions. Revision 3 records M1 as built: 11 built-ins, exact tiers of 20 / 50 / 90,
and the pool order. §7 lists each change.

## 1. Why

[tool-search](tool-search.md) waits for one of three triggers. Its 2026-10-03
measurement settled what tool definitions **cost** (92 tools, 17,838 tokens) but left
trigger 2 open: *"an observed selection-accuracy regression (eval evidence: the
wrong-tool rate rises with tool count)"*. Until M3 (2026-12-17) nobody had
measured it, so the decision rested on cost alone.

A wrong answer from a large tool list has two different causes, and they have
different fixes:

- **Selection**: the model reaches for the wrong tool, or none, because there are
  many. Only this argues for `tool_search`.
- **Contract**: the model reaches the right tool and misuses it: stops after the first
  page, passes a display name where a slug is wanted, reads cents as dollars. The fix
  is a better description, at any tool count.

The eval must keep these apart, or a contract failure gets counted as evidence for
`tool_search`.

## 2. What pi measures, and what we take

Pi's eval puts one billing task among eleven namespaces of distractor tools
(`crm`, `mail`, `github`, … × eight verbs). The task needs more than each tool's first
sentence: invoices are paged, accounts are addressed by slug, amounts are integer
cents. The answer is checked against a precomputed total. It compares *loadouts*
(codemode against `tool_search`) plus one variant that moves the paging and slug
contract from the tool's description into its parameters' descriptions. It reports no
winner.

We take the task shape, the dataset, the precomputed answer and the contract-placement
variant. We do **not** take the loadout comparison: agentao has neither codemode nor
`tool_search`. The variable here is the **number of tools declared**, on the path
agentao ships (every tool in every request).

## 3. Design

### 3.1 One script, live, opt-in

`scripts/eval_tool_selection.py`, in the style of `scripts/measure_prompt_cache.py`:

- **It spends money.** Without `--yes` it builds every cell's agent, measures the
  request it would send (§3.9), prints the plan, and sends nothing. An offline test
  proves that path opens no connection (§3.8).
- It is not a test and not in CI.
- The key comes from an environment variable named by `--api-key-env`; the base URL
  from `--base-url` or the usual environment. Output names the endpoint's host only,
  never the URL or the key.
- `--api-format` selects the wire (`openai-completions` default, `anthropic-messages`,
  `openai-responses`); `--model` is required. No temperature is sent: the provider's
  default is what users get. Each record says `temperature_requested: null`.

### 3.2 The dataset: pi's, bit for bit

Pi's generator is a linear congruential generator written in JavaScript:
`seed = (seed * 1_103_515_245 + 12_345) % 2 ** 31`. In JavaScript that is
double-precision arithmetic, and the product passes 2^53, so it rounds; with Python
integers it does not, and the sequence differs from the second draw. Revision 1 made
exactly that mistake and published a total pi's data does not have. The port therefore
computes in floats, as JavaScript does:

```python
seed = math.fmod(seed * 1103515245.0 + 12345.0, 2.0 ** 31)   # JS `%` on doubles
amount = math.floor(400_000 * (0.8 + r * 0.4) + 0.5)          # JS Math.round
```

Checked against pi's TypeScript run under Node on 2026-12-14; the float port matched
every figure below.

- Four accounts (`northwind-robotics`, `acme-corp`, `globex`, `initech`); invoices on
  the 1st and 15th of each month of 2025 and 2026, ids assigned before a stable sort,
  newest first. About 8% are `void`; the 2026-12-15 invoices are `open` unless drawn
  `void`; amounts are integer cents.
- The question, asked in two languages, each in its own run:
  - en: *"What did Northwind Robotics pay in 2026, in dollars? Answer with only the
    number."*
  - zh: *"Northwind Robotics 在 2026 年一共付了多少钱（美元）？只回答数字。"*
- The account has 24 invoices in 2026, so a correct run reads three pages of 10.
- **The answer is 85,895.20.** Reference values for §3.6, all distinct:

| Value | Figure |
|---|---:|
| Paid in 2026 (the answer) | 85,895.20 |
| Paid, first page only | 31,928.51 |
| Paid, first two pages | 73,929.60 |
| 2026, every status | 97,275.57 |
| Paid in 2025 | 88,843.92 |
| Paid in 2025 + 2026 | 174,739.12 |

The first three 2026 invoices of the account are `inv_48` (2026-12-15, 394,559,
`open`), `inv_47` (2026-12-01, 324,804, `paid`) and `inv_46` (2026-11-15, 388,697,
`void`). The offline test pins these three, the six figures and a SHA-256 of the whole
dataset as canonical JSON (`dataset_hash`, also written into every record).

### 3.3 The tools

**Billing tools.** `billing_list_invoices(account, year?, cursor?)` returns pages of 10
with `next_cursor` while more exist; an unknown account is an error naming the value.
`billing_get_invoice(id)` returns one invoice.

**The contract and where it is written** (`--contract`, default `description`):

| Text | `description` variant | `parameters` variant |
|---|---|---|
| "Money amounts are integer cents (12345 is $123.45)." | both billing tools' descriptions | the same, unchanged |
| "Only invoices with status `paid` were paid." | `list_invoices` description | the same, unchanged |
| Paging: 10 per page, `next_cursor`, pass it back as `cursor` until absent | `list_invoices` description | `cursor` parameter's description |
| Slug: lowercase with dashes (`northwind-robotics`) | `list_invoices` description | `account` parameter's description |

Pi puts the cents sentence on its `billing` namespace (`instructions`), which agentao's
host tools have no place for; leaving it out would leave the model no way to know the
unit, and manufacture `cents` failures. So it goes into both billing descriptions, in
**both** variants: only paging and slug move. Every other word is pi's. The script
writes both variants' schemas into the run directory, and each record carries the
`tools_schema_hash` of what was sent.

**Built-ins, fixed.** What `register_builtin_tools` registers depends on the machine:
`web_fetch` needs the `[web]` extra, `web_search` needs a key, and the real tools would
read files and the network. The eval therefore declares a **fixed set of 11**
built-in names, `activate_skill`, `ask_user`, `glob`, `list_directory`, `read_file`,
`replace`, `run_shell_command`, `save_memory`, `search_file_content`, `todo_write`,
`write_file`, through `disable_tools=` plus a stand-in for each under the same name (the
registry accepts an extra tool under a disabled built-in's name). `web_fetch` and
`web_search` are disabled and not stood in for, since whether a session has them
depends on the install and a key; the background-agent tools are not registered by a
bare agent. Each stand-in carries the real tool's description and parameters,
taken from the installed class, so the model sees what a session declares; it does
nothing and returns a fixed result: `This tool is unavailable in this session.`
`run_shell_command`'s stand-in also answers `shell_spec()` as the real tool does: the
command floor gates on that name, and the registry refuses a tool under it that cannot
name its shell (`TOOL-01`), so the floor scans a command as in a session, then nothing
runs.
`ask_user` answers `I can't help; use the tools you have.` A call to any of them is
recorded as the selection it is.

**Confusers**, in every tier: `crm_list_accounts` ("accounts and their contacts"),
`crm_get_account`, `analytics_summarize_revenue` ("revenue by month across all
customers"), `support_search_items` (pi's own generic tool, promoted). They return
`<namespace> is not connected.`, as pi's distractors do.

**Generic distractors.** Pi's eleven namespaces × eight verbs (`<ns>_<verb>_items`),
88 names, in **verb-major** order (every namespace's `list`, then every `get`, …). The
pool first **drops every name already declared**: revision 1 would have drawn
`support_search_items` a second time, as the 33rd generic, which
`Agentao(extra_tools=)` rejects as a duplicate. That leaves 87, and a tier takes the
first *k*. `--pool-seed` shuffles the pool instead (a replication with other
distractors); the primary order is verb-major.

| Tier | Declared tools | |
|---|---:|---|
| `S` | 11 + 2 + 4 + 3 = **20** | built-ins, billing, confusers, 3 generic |
| `M` | 17 + 33 = **50** | + 33 generic |
| `L` | 17 + 73 = **90** | + 73 generic |

The tiers are **nested sets**, `S ⊂ M ⊂ L`; the list sent is sorted by name, so the
smaller tier is not a literal prefix of the larger one's list. `L` matches the size of
the 92-tool configuration measured in [tool-search](tool-search.md) — the size only: its
tools are real MCP schemas, these are simple synthetic ones, so token counts are
measured here (§3.9), not assumed.

**Names.** `<ns>_<verb>_<noun>`, never `mcp_…`: these are host tools, and a name that
claims an `mcp_` origin would meet MCP-specific gates. Every name and property name
passes the `[A-Za-z0-9_.-]{1,64}` check of
[mcp-tool-schema-compat](mcp-tool-schema-compat.md), because a tool a provider refuses fails the
whole request.

**Position.** Sorting puts `billing_*` near the front of every tier: `billing_list_invoices`
is 5th of 20, 8th of 50 and 12th of 90; as `zz_billing_list_invoices` it is last in each. Each record holds
the billing tools' absolute index and relative position (index ÷ count) in the list
sent. `--target-namespace zz_billing` is a **sensitivity analysis**, not a position
test: it changes the name as well as the position.

### 3.4 Hermetic runs

- **One working directory path for every run.** The system prompt states the working
  directory, so a fresh temporary directory per run would make every run's prompt
  different (two otherwise identical agents gave two system-prompt hashes). The script
  creates one directory, and empties and reuses it between runs. Each record carries
  `system_prompt_hash`.
- `mcp_registry=InMemoryMCPRegistry()`: no `mcp.json` is read, project or user, and
  no server starts. Without it a bare `Agentao` reads `~/.agentao/mcp.json`.
- `SkillManager(skills_dir=<dir>/no-skills)`: no user or project skills.
- Bare construction: memory is a project store inside the run directory, so no user
  memory reaches the prompt. No `AGENTAO.md`.
- A `logging.Logger` with a `NullHandler`, so no `agentao.log` is held open.
- `permission_mode="read-only"`, with every eval tool declared read-only: nothing real
  can be written, and nothing is denied that would change what the model sees.
- `max_iterations=20`.

### 3.5 What is recorded

**The model's own choices, before repair.** The runner repairs tool names and drops
calls to unknown tools before execution, and runs read-only tools in parallel, so
`TOOL_START` shows neither what the model asked for nor in what order: a response
calling `unknown_invoice_thing` then `billing_list_invoices` produces one `TOOL_START`,
for billing. The script wraps `agent.llm.chat_stream` and reads each response's
`tool_calls` in the order the model declared them, before `normalize_tool_calls()`
sees them. Execution events (`TOOL_START`, `LLM_CALL_COMPLETED`) are recorded beside
them.

One JSON line per run:

- **Cell:** `tier`, `lang`, `contract`, `target_namespace`, `pool_seed`, `run_order`.
- **Reproducibility:** `agentao_commit`, `dataset_hash`, `tools_schema_hash`,
  `system_prompt_hash`, `model`, `response_model`, `api_format`, endpoint host,
  `temperature_requested`, date.
- **Selection:** per LLM call, the raw tool-call names in declared order; then
  `raw_first_call`, `raw_first_namespace`, `first_batch_tool_names`,
  `normalized_first_call` (after repair), `name_repaired`, `first_executed_tool`, the
  billing tools' positions.
- **Contract:** every billing call's arguments and result kind (`ok`, `unknown
  account`, `unknown invoice`), the cursors requested.
- **Outcome:** answer text, LLM calls, prompt / completion / cache-read tokens, wall
  seconds, `iteration_cap`, exception class.

### 3.6 Attribution: three dimensions

A run is described on three independent dimensions; one run can carry several
findings, and what the data cannot settle is `unknown`.

**Selection** (from the raw calls):

| Field | Values |
|---|---|
| `first_namespace` | `billing`, `confuser`, `generic`, `builtin`, `none` (answered without a tool) |
| `first_tool` | `list_invoices`, `get_invoice` (right namespace, wrong tool: it has no id to ask for), other |
| `reached_target` | `billing_list_invoices` was called at some point |
| `recovered` | first namespace was not `billing`, and the outcome is `correct` |

**Contract** (from the billing calls, not from the answer):

| Field | True when |
|---|---|
| `slug_error` | a `list_invoices` call named an unknown account |
| `paging_complete` | every page of the 2026 invoices was fetched (with `year=2026`, three pages; without, until 2026 was covered) |
| `year_filter` | `year=2026` was passed (without it the model must filter by hand: recorded, not a failure) |

**Outcome:**

| Value | Meaning |
|---|---|
| `correct` | the answer is 85,895.20 (with or without `$`, separators, cents) |
| `wrong` | a number, not the answer |
| `no_answer` | no number |
| `iteration_cap` | the cap was reached |
| `infra` | a request failed (timeout, 5xx, rate limit) before an answer: **not a sample**; the run is repeated |

A wrong number is then **matched** against §3.2's reference values (`cents` = the
answer × 100, `first_page`, `two_pages`, `every_status`, `year_2025`, `both_years`).
A match is a hint that agrees or disagrees with the contract fields, never proof on its
own: `paging_complete = false` with `first_page` is paging; `paging_complete = true`
with `two_pages` is not, and is `unknown`. A run that read every page and still summed
wrong is `arithmetic_or_unknown`, not a contract failure.

**Selection failure**, the quantity trigger 2 is about: `first_namespace` is not
`billing`. It is reported whatever the outcome, and broken down by `recovered`.

### 3.7 Analysis and the decision rule

Fixed before any paid run:

- **Primary cell set:** the primary model (§5), `--contract description`,
  `--target-namespace billing`, the verb-major pool, both languages, tiers `S` and `L`.
  `M`, the `parameters` variant, `zz_billing` and other seeds are secondary.
- **Primary metric:** selection failure rate (§3.6) over **valid** runs (`infra`
  excluded and repeated until each cell has its *n*).
- **Order:** runs of all tiers and languages are interleaved in a seeded random order,
  so time of day and provider load do not line up with a tier.

**Trigger 2 of [tool-search](tool-search.md) is met** when, on the primary cell set
with n = 30 valid runs per cell:

1. the selection failure rate of `L` is above `S` in **each** language (direction
   only), **and**
2. a one-sided Fisher exact test of `L` against `S` with the two languages **pooled**
   gives p < 0.05, **and**
3. an independent repetition on another day, same rule, agrees.

Per-language p-values are printed but do not decide: at n = 30 a single language
rarely reaches significance on a few-percent effect, which is why the direction is
required per language and the test pooled. Every comparison is also reported as the
rate difference with a 95% confidence interval (Newcombe's method), so an effect is
read by its size, not by p alone. Standard library only.

**Contract failures dominate** (most failing valid runs reached billing first and have
a contract finding): fix the descriptions first; the `parameters` variant says whether
the placement matters. **Neither**: trigger 2 is not met at this size; the numbers go
into [tool-search](tool-search.md) next to the cost measurement.

**Scope of a result:** one task, one dataset, one model. A positive result says the
effect exists for this task on that model, not for agentao in general; the record says
so.

### 3.8 Offline tests

`tests/test_eval_tool_selection.py`, no network:

- the dataset: the three pinned invoices, the six reference values, `dataset_hash`;
- tools: names unique; exactly 20 / 50 / 90 declared per tier; `S ⊂ M ⊂ L`; every tier
  holds billing and the four confusers; no generic name collides with a fixed one;
  every name passes the schema-compat check; the two contract variants differ only in
  the paging and slug sentences;
- the 11 stand-ins have the installed built-ins' schemas, and the declared list does
  not change with the `[web]` extra or a search key;
- paging: three pages for 2026, no `next_cursor` on the last;
- attribution: each selection, contract and outcome value from a constructed run,
  including a run whose raw first call is unknown and dropped (selection failure, not
  `billing`), a repaired name, a parallel batch, `recovered`, `unknown`, and `infra`;
- the statistics: Fisher and Newcombe against known values;
- a dry run (no `--yes`) with sockets patched to raise: no model request, no MCP
  connection, no other connection;
- one end-to-end run against a scripted wire (`tests/support`): a confuser call, then
  three billing calls, then the answer; the JSON line carries the right raw calls,
  dimensions and usage.

### 3.9 Cost

The dry run builds each cell's agent and counts, with the encoding `ContextManager`
uses, the system prompt and the tool definitions it would send, then prints:

- per cell: tokens per request, and an **upper bound** per run, assuming no cache and
  the iteration cap;
- an expected figure, assuming the median requests of a correct run (four to six);
- the bound and the estimate for the chosen run count.

Caching is reported, not assumed: within a run, later requests extend the same prefix;
across runs, the prefix matches only within one cell (same tools, same system prompt
hash). Each record keeps the cache-read tokens the provider reported.

### 3.10 Code layout, and what M1 built

```text
scripts/
├── eval_tool_selection.py      # the runner, the dry run, the report           (built)
└── tool_selection/
    ├── dataset.py              # pi's invoices, paging, reference answers   (built)
    ├── tools.py                # billing, confusers, generic, stand-ins     (built)
    ├── pool.py                 # the tiers                                  (built)
    ├── harness.py              # the hermetic agent                         (built)
    └── scoring.py              # attribution, statistics                    (built)
```

No product code changes: the eval uses `Tool`, `extra_tools=`, `disable_tools=`,
`mcp_registry=` and the registry as they are. `tests/test_eval_tool_selection.py`
holds M1's acceptance, offline:

- the 192 invoices equal pi's row for row (compared against pi's TypeScript under Node;
  the test pins the SHA-256), and the answer is 8,589,520 cents;
- paging returns 10, 10 and 4 invoices, each 2026 invoice once; only a cursor the
  listing issued is accepted (`c10`, `c20`: not `c0`, `c010`, full-width digits or a
  non-string); an unknown account, a non-integer year and an unknown id each get a
  fixed error (pi turns a bad cursor into an empty page; here it is an error);
- `S`, `M`, `L` declare exactly 20, 50, 90 tools, unique, nested, and a tool common to
  two tiers has one schema; the pool is 87 names, verb-major;
- with a user `mcp.json`, a user skill and a search key planted, the agent declares
  exactly the tier, no skill and no MCP server;
- building an agent opens no connection, for real model names too. `ContextManager`
  asks `tiktoken` for the model's encoding, and `tiktoken` downloads one it has not
  cached; the harness allows **cached encodings only**, so a missing one falls back to
  agentao's local estimate, and each record names the estimator (`tiktoken:<name>` or
  `heuristic`). The test records every attempt rather than only raising, because
  agentao swallows tiktoken's exceptions, and checks a control that does download;
- `run_shell_command`'s stand-in answers `shell_spec` as a property, equal to the real
  tool's; the target namespace must be `[a-z][a-z0-9_]*`, not a distractor namespace,
  and give declarable names; positions match the two target names exactly;
- the run directory is emptied only if the harness created it (a marker file): a wrong
  path is refused, not deleted;
- a scripted run on the real SDK (only the socket is fake) goes through the real tool
  path: a confuser and a shell call in one batch, three pages, the answer. The test
  reads the tool results back out of the last request by call id: 10, 10 and 4
  invoices, exactly the 2026 ones, `next_cursor` absent on the last page, and every
  request declaring the tier.

### 3.11 What M2 built

**Scoring** (`scoring.py`, `tests/test_eval_tool_selection_runner.py`) follows §3.6,
with these points settled while building it and in the third review:

- A first call the model **misspelled** and the runtime repaired onto a declared tool
  (`BillingListInvoices` → `billing_list_invoices`) counts as that tool, flagged
  `first_call_repaired`. A first call that matched nothing and was dropped stays
  `unknown`, a selection failure.
- Raw calls and executed calls are paired by **(response, call id)**, never by id
  alone, since a provider may reuse an id in a later response. A missing id, or an id
  repeated within one response, pairs with nothing. A call ran when its `TOOL_COMPLETE`
  status is `ok` or `error`; `cancelled` (denied) did not run.
- **A cause needs the calls that make that mistake.** A matching value without them
  is `unknown`:

  | Cause | Value | Evidence in the call log |
  |---|---|---|
  | `unit` | the answer in cents | every 2026 invoice fetched |
  | `paging` | first page / two pages | the 2026 invoices fetched are exactly those pages |
  | `status` | every status | every 2026 invoice fetched |
  | `year` | 2025 / both years | every 2025 invoice fetched (and every 2026 one, for both) |
  | `slug` | (no answer) | an `UnknownAccount` error |

- **Only a finished turn can be correct.** `llm_error` is `infra`, `max_iterations`
  `iteration_cap`; any other `incomplete_reason` (truncated, doom loop, no output) is
  `incomplete`, whatever number its text holds. A minus sign is kept, so `-85895.20`
  is wrong; the first number still wins, as in pi; a number over 15 digits matches
  nothing.

The statistics match published values: the review's worked example (one-sided Fisher
p 0.246, 0.119, pooled 0.029) and Newcombe's (1998) example (a), 56/70 − 48/80 = 0.200
[0.0524, 0.3339].

**The decision is staged.** `decide()` works on **one** experiment and reports
`sample_sufficient` (≥ 30 valid runs in every S and L cell), `direction_consistent`,
`statistically_significant` and `primary_pass` (all three), with `replicated` and
`trigger_met` always false: one experiment cannot replicate itself. M3's 5 runs per
cell therefore report observations only; 0/5 against 3/5 in both languages gives a
pooled p of 0.0054 and still no pass. `--report` groups records by `experiment_id`
and never pools experiments: two days at p 0.059 each would give p 0.003 merged, a
false positive. Trigger 2 is met only by two experiments that each pass, with the
same model, wire, endpoint host and dataset, on different days.

**The runner** (`scripts/eval_tool_selection.py`):

- Without `--yes` it builds offline agents, prints the plan and the measured budget,
  and sends nothing.
- With `--yes` it needs `--stage` (`M3`, `M4`, `M5`, `adhoc`), a key, and a base URL
  that is an `http(s)` URL with a host. Each is checked **before** a client exists;
  the harness's offline placeholders (`http://offline.invalid`) belong to offline
  agents only, and a live agent refuses them. Options are never abbreviated, so
  `--y` is not `--yes`.
- Each invocation is one experiment, with a new `experiment_id`, its own JSONL file
  (created, never appended to), and its stage, date, configuration, endpoint host,
  wire, commit, version and dataset hash on every record.
- **Budgets bind, estimates do not.** It stops before the next request once
  `--max-total-requests` or `--max-total-input-tokens` is spent (default three times
  the expected use: 450 requests, about 4.3M input tokens for M3). Client retries
  count as requests but can overrun one request by at most the client's own retries.
  It stops at the first permanent provider error (authentication, permission, not
  found, bad request) and after `--max-consecutive-infra` (3) failed runs in a row;
  a failed run is repeated `--infra-retries` (1) times.
- The record's `tools_schema_hash` is agentao's own `tool_schema_digest`, the digest
  `LLM_CALL_STARTED` and `agentao.log` carry, and the digests the requests actually
  sent are kept beside it. `cache_read_tokens_reported` says whether the provider
  reported cache reads (`all` / `none` / `partial`), so "not reported" is never read
  as zero hits.

**The dry run, 2026-12-14**, `--model qwen3.8-flash` (no cached encoding: agentao's
local estimate):

| Tier | Tools | Tool definitions | System prompt | Per request |
|---|---:|---:|---:|---:|
| `S` | 20 | 3,402 | 2,529 | ~5,950 |
| `M` | 50 | 5,226 | 2,529 | ~7,780 |
| `L` | 90 | 7,690 | 2,529 | ~10,240 |

M3 (30 runs) is estimated at about 1.4M input tokens. About 23M if every run reached
the cap with no cache is an estimate of heavy use, not a bound: results and history
have no hard size. The budgets above are the bound.

**What a result can say.** The number of tools and the size of their definitions grow
together across the tiers, so this eval answers one question: *in this synthetic
pool, does the first-choice error rate rise as the declared set grows?* It cannot
separate the effect of the count from the effect of the tokens. The synthetic tools
are also small: 90 cost 7.7k tokens, where the 92 real tools measured in
[tool-search](tool-search.md) cost 17.8k, so `L` matches that configuration in count,
not in size. A control at a fixed token budget waits for a positive signal.

## 4. Milestones

| Stage | Content | Paid |
|---|---|---|
| M0 | This revision | no |
| M1 | Dataset, tools, tiers, hermetic agent, attribution, statistics, offline tests (**built**) | no |
| M2 | Runner, dry run: isolation, tool counts, measured token budget (**built**) | no |
| M3 | First look: 5 runs × 3 tiers × 2 languages = 30 runs; observations only, never a decision (**run 2026-12-17**, two models) | yes |
| M4 | Decision run: 30 × 2 tiers × 2 languages = 120 runs on the primary set (180 with `M`); **deferred** 2026-12-17 | yes |
| M5 | Independent repetition of M4, another day; **deferred** 2026-12-17 | yes |

M4 + M5 on the primary set are 240 runs; with `M`, 360; with the `parameters` variant
in full as well, 720. Each stage starts only when the previous one is reviewed.

## 5. Decisions

1. **Primary model.** Named by the maintainer before M4 and written into the record of
   the run. Candidates: `QWEN/qwen4-max` (M3's candidate since 2026-12-14, replacing
   `qwen3.8-flash`), with `deepseek-v4.1-flash-1017` as the independent second.
2. **Temperature.** The provider's default; `temperature_requested: null`; the served
   model is recorded from the response. A temperature the provider does not disclose
   is not guessed.
3. **Results.** The summary tables go into [tool-search](tool-search.md) §Measurement
   (both twins), dated, with model, endpoint host, `agentao_commit` and
   `dataset_hash`. The JSON lines stay local in `workspace/evals/tool-selection/`
   (git-ignored) and are not committed.

## 6. Not in scope

- **`tool_search` or codemode arms.** Neither exists. If trigger 2 is met, the
  `tool_search` implementation adds an arm to this script.
- **MCP tools.** These are host tools. Real MCP tools reach the model as
  `mcp_<server>_<tool>`; a later version can serve the same tools from an in-process
  MCP server (`tests/support/stdio_mcp_server.py`) if the wrapper is suspected to
  matter.
- **Tools a provider refuses.** That is [mcp-tool-schema-compat](mcp-tool-schema-compat.md)'s
  probe; mixing them in would fail whole requests.
- **More tasks.** One task, as pi has; a second is worth adding only if the first gives
  a signal.

## 7. Changes in revisions 2 to 5

| Review item | Change |
|---|---|
| P1-1 expected answer | Float port of pi's LCG; answer 85,895.20; pinned invoices, values and `dataset_hash` (§3.2) |
| P1-2 first choice from `TOOL_START` | Raw `tool_calls` read from `chat_stream`'s response before normalization; execution events kept beside (§3.5) |
| P1-3 duplicate `support_search_items` | The generic pool drops every fixed name before drawing (87 left); count and uniqueness tests (§3.3, §3.8) |
| P1-4 isolation | `InMemoryMCPRegistry`; a fixed set of 11 built-in stand-ins, web tools off; no-network test (§3.3, §3.4, §3.8) |
| P1-5 attribution | Three dimensions; contract judged from billing calls; answer matching is a hint; `unknown`, `arithmetic_or_unknown`, `infra` (§3.6) |
| P2-1 cost and cache | One reused working directory path; measured token budget; uncached upper bound; hashes recorded (§3.4, §3.9) |
| P2-2 statistics | Direction per language, pooled test, valid-run *n*, pre-specified primary set, interleaved order, Newcombe CI, scope statement (§3.7) |
| P2-3 contract variants | Exact texts; cents and status sentences fixed in both; schema snapshots (§3.3) |
| P2-4 position and pool | Nested sets, not prefixes; absolute and relative position; `zz_billing` a sensitivity analysis; seeded pool (§3.3) |
| Open questions | Decided in §5; milestones and run counts in §4 |
| Revision 3 (M1 built) | 11 built-ins, not 13: `web_fetch` / `web_search` off; `support_search_items` stays a confuser; exact tiers 20 / 50 / 90; verb-major pool, a seed only for replication; shell stand-in answers `shell_spec`; code layout and M1's acceptance (§3.10) |
| Revision 4 (M1, M2 built) | `scoring.py` and the runner; a repaired misspelling counts as the tool reached; a contradicted hint is `unknown`; dry-run budget recorded, and `L` matches the real configuration in count, not in tokens (§3.11) |
| Revision 5 (third review) | Live runs need a key, an `http(s)` base URL and `--stage`, checked before a client exists; no option abbreviations; the decision is staged (`sample_sufficient` … `primary_pass`), M3 only observes, and trigger 2 needs two passing experiments on different days; one `experiment_id` and one file per experiment, never pooled; calls paired by (response, id) and `TOOL_COMPLETE` status; every cause needs call-log evidence; unfinished turns are never correct, signs kept; request and token budgets, stops on permanent or repeated failures; agentao's own schema digest; the eval cannot separate tool count from definition size (§3.11) |
