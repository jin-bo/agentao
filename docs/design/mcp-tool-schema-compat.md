# MCP tool schemas that a provider may refuse

Status: Implementation in progress. Phases A and B are implemented, unreleased: B in `agentao/mcp/schema_compat.py`, A in `scripts/probe_tool_schema_compat.py` (first live run recorded in §6). Revision 5 of §5 has finished three rounds of design review, and the script that implements it four rounds of code review. Run 2 (§6) probed all ten groups and backs five top-level-only rules for one key, in effect since phase C step 2. Phase C's design (revision 6, §9) passed review. Steps 1 and 2 are implemented: the rule table (`agentao/mcp/schema_rules.py`) and `McpTool.declarable()`, then D6's request filtering and D7's execution guard, with one availability answer per model response (`agentao/runtime/tool_availability.py`). Step 3, D8's report (`/mcp verbose`, the log lines, the CLI notice), is implemented too. Step 5's `--sweep-other-char` is built (§5); its run (run 3, §6) backs a top-level-only rule for each of the 30 characters, so the key has 33 rules. The canonical `base_url` of D3 is `agentao/llm/_base_url.py`, shared with the Messages adapter. Phases A and B passed design review. Target: 0.5.26 delivers phases A and B. Phase C is conditional (§2). Borrowed from pi-mono `3775f0fa2` ("declarability check").
Twin: [mcp-tool-schema-compat.zh.md](mcp-tool-schema-compat.zh.md).

Revision 2 (after review): the rule scope is per endpoint, not per wire (D3). The probe uses paired requests and has an `inconclusive` outcome (§5). Name repair can no longer reach around an exclusion (D7). The walk tells schema keywords from definition names (§3). The schema is checked and sent from one snapshot (§3). Output of untrusted names is bounded (D5). Thinking-binding tests cover both directions (§7).

Revision 3 (after review): D7 refuses any spelling that reads as an excluded tool, before repair is tried against the offered tools. The probe tests `$` and `<` at both depths, and its outcomes are decided in a fixed order (§5). The snapshot guarantee is narrowed, and the check can never break registration (§3). D10 uses the child's own model. The probe report shows the endpoint's host only. Q3 is decided: a static rule table.

Revision 4 (after review): D7 accepts an exact offered name first, and treats an ambiguous match on excluded tools as a match. A new shared helper answers "does any spelling match", separately from repair's "which one tool". URLs inside error text are redacted too. The `empty` group is decided without substring matching. Only categories probed at both depths can back a phase C rule (§5).

Revision 5 (draft, after the first live probe, 2026-12-12; not yet reviewed): Anthropic's refusal never names the property, only the `properties` map and the pattern, so §5 adds a second way to reach `rejected` (rule 3b). Anthropic checks only top-level property names, so a rule can be scoped to the top level when the evidence says so, and every category is now probed at both depths (ten groups). §6 records the run. A rule's `base_url` is matched in a canonical form, because the runtime key holds the configured string and one endpoint has several spellings (D3).

Revision 5, round 2 (after review): a `base_url` with user info, a query or a fragment has no canonical form, so it neither backs nor matches a rule (D3); dropping the query had merged different request targets. A rejection at both probed depths covers those two structures only, not "any depth" (§5). Rule 3b compares the status, the error path and the constraint, never the whole text, which carries a request id (§5). §7 resolves the `empty` group's conflict with 3b.

Revision 5, round 3 (after review): canonicalization drops at most one trailing `/`, and a path with an empty segment has no canonical form (D3). Under 3a, a structured path to the property must match the tested location in both texts; under 3b, both texts state the same constraint (§5). The `empty` group no longer reads a credentials error as an empty property name (§5, *Consequences for the code*).

Revision 6 (2026-12-13; approved after three rounds): the phase C re-review that §2 requires, against run 2's five rules. §9 records it, and its decisions are folded into D2, D3, D6, D7 and D8. Round 2 (after review): R1 is option A and does not block phase C; the rule key uses the model the request actually names, and a host-supplied `tools` array or an unknown target excludes nothing (R2); the request, history normalization and the planner share one availability answer (R4); the report reads the same path shapes as the filter, and `nested` is not "verified" (R5); a CLI notice when the excluded set changes (R5). Round 3 (approved, with three details): a missing `model` key and a non-string value are told apart, and `tools` counts whenever its key is present (R2); an excluded position needs `rejected` evidence, while `accepted` only bounds a rule (R3); one matching finding excludes a tool, and a tool a refresh removed is never reported as available again (R5).

## 1. Problem

Agentao sends an MCP tool's `inputSchema` to the model unchanged:

- `mcp/tool.py:142–151` returns the server's schema and only adds `"type": "object"` when it is missing.
- `tools/base.py:378–397` (`ToolRegistry.to_openai_format`) puts every registered tool in the request.
- Each wire adapter forwards `parameters` as is (Anthropic: `llm/_anthropic_messages.py:440–454`).

pi-mono recorded Anthropic rejecting a **whole request** because one tool had property names such as `$vectorSearch` or `StartTime<`. The rejection happens even when the model never intends to call that tool. One MCP server with such a schema would make every request in the session fail.

What was verified locally: three tools built with the Python MCP SDK (`q`, a top-level `$vectorSearch`, a nested `filter.StartTime<`) reach the Anthropic request body unchanged. Probe run 1 (§6) reproduced the rejection against the live API for **top-level** names. The same characters one level down were accepted.

Tool **names** are not part of this problem. `mcp/tool.py` already sanitizes them and caps them at 64 characters (`MAX_TOOL_NAME_LEN`). This design covers **property names inside the schema** only.

## 2. Scope for 0.5.26

The work has three phases. A later phase starts only after the earlier one is done.

| Phase | What | Changes behaviour? | 0.5.26 |
|---|---|---|---|
| A | A probe script that asks endpoints whether they accept each kind of property name (§5). Its results are recorded in §6. | No | Yes |
| B | A check of every MCP tool's schema at registration. Its findings go to `agentao.log` and `/mcp verbose`. | No (report only) | Yes |
| C | Leave a tool out of the request, but only on an endpoint where a rejection is established (D3) | Yes | Only if a rejection is found **and** D3, D6 and D7 have been reviewed again against the evidence |

A combination that was not probed, that was accepted, or whose result was `inconclusive` stays report-only. 0.5.26 does not lower the evidence bar for phase C to make the release.

## 3. The check

A pure function, `agentao/mcp/schema_compat.py::find_undeclarable(schema) -> tuple[Finding, ...]`. It imports nothing from the runtime.

**Rule.** A property name is declarable when `re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", name)` matches. Use `fullmatch`, not `match` with `$`: `$` also matches before a trailing newline, so `"q\n"` would pass. This is pi's character set, used here only as the **report** threshold, never as proof that a provider rejects the name.

**Walk.** The walk does not copy pi's `isMcpInputSchemaDeclarable`. That function skips `const`, `enum`, `default` and `examples` wherever the key appears, so a definition **named** `default` is skipped too. Run against pi's code, a bad property is missed under `$defs.default`, `$defs.enum`, `$defs.const`, `$defs.properties` and `patternProperties.default`. The walk here has three contexts:

| Context | Where | What the walk does |
|---|---|---|
| schema node | the root; every value of a name→schema map; `items`, `additionalProperties`, `not`, `if`, `then`, `else`, `contains`, `propertyNames`, `unevaluatedItems`, `unevaluatedProperties`; each element of `allOf`, `anyOf`, `oneOf`, `prefixItems`, and of `items` when it is a list | Read its keywords. A boolean schema (`true` / `false`) has nothing to check |
| name→schema map | `properties`, `$defs`, `definitions`, `patternProperties`, `dependentSchemas` | Each value is a schema node. **Only the keys of `properties` are property names and are checked.** The keys of `$defs` / `definitions` are definition names, and the keys of `patternProperties` are regular expressions. Neither kind is sent as a property name |
| data | `const`, `enum`, `default`, `examples`, any unknown keyword | Not walked |

An unknown keyword is treated as data, so a vendor extension that happens to contain a `properties` key is not reported. `$ref` is not resolved: a local `$ref` points into `$defs`, which the walk visits anyway, and a remote one is never fetched.

The walk is iterative, with an explicit stack, and stops at 64 nested schema levels. A deeper schema gets one `too_deep` finding and is not checked further. A 525-level schema passes Python's JSON parser and the SDK's constructor but makes a recursive walk or `copy.deepcopy` raise `RecursionError`.

**Finding.** `Finding(path, name, category)`. `path` is a tuple of segments, such as `("properties", "filter", "properties", "StartTime<")` or `("$defs", "Range", "properties", "end<")`. It is formatted only for display, as a JSON Pointer (RFC 6901, `/properties/filter/properties/StartTime<`), so a property literally named `filter.StartTime<` is not confused with two nested levels. `category` is one of:

| Category | Meaning |
|---|---|
| `other_char` | an ASCII character outside `[A-Za-z0-9_.-]`; the finding records which characters |
| `non_ascii` | a character outside ASCII |
| `too_long` | longer than 64 characters |
| `empty` | the empty string |
| `too_deep` | not a name: the schema is nested deeper than the walk's cap, so the tool is reported as unchecked |

A name can fall into more than one category. It is reported under each. These categories serve **reporting**. A phase C rule is narrower: it names the exact characters, or the exact category, that the evidence covers (§5).

**One snapshot.** `McpTool.parameters` today returns the SDK's dict itself, and a mutation of it reaches the next request (verified with the real SDK). The wrapper therefore keeps a private copy of the schema, taken once at construction. `find_undeclarable` and `parameters` both read that copy, so a change to the SDK `Tool` object no longer reaches either. The guarantee is narrower than "the findings always describe what is sent": `parameters` returns the private copy itself, not a fresh one, and `to_openai_format()` (`tools/base.py:183–192`) puts that object in the request list. So a caller that mutates the returned dict, or the request list, changes what is sent without changing the findings. That is an internal read-only convention: no agentao code does it, the docstring says so, and a test pins that building and translating a request leaves the snapshot unchanged. A fresh copy per call was rejected: it would deep-copy every MCP schema on every request. A changed schema reaches the request only through registration, because a refresh builds new `McpTool` objects.

**The check never breaks registration.** Phase B changes no behaviour, so a failure inside it must not either. If the copy or the walk raises, the wrapper keeps the original dict, as today, and records the tool as unchecked. `agentao.log` gets one warning, and registration goes on. An unchecked tool counts as declarable in phase C.

## 4. Decisions

| # | Decision | Why |
|---|---|---|
| D1 | Never rewrite a property name. | The server expects its own names. A renamed argument changes what the call means, or fails at the server. |
| D2 | Each category, and for `other_char` each character, is decided on its own. A rejection of `$` says nothing about `:` or about `non_ascii`. | Some providers accept non-ASCII names. Excluding on a wider rule than the evidence would cost tools that work. Characters beyond `$` and `<` get rules only from the opt-in `--sweep-other-char` probe, never from the pattern a refusal quotes (§9 R1). |
| D3 | **Wire selection is unchanged. Compatibility is scoped per endpoint**, by the key `(api_format, base_url, model)`. The tool-image latch has a key of the same shape (`runtime/chat_loop/_runner.py:1824`, `_tool_image_latch_key`), but keeps the configured strings on purpose: it is learned in this process from that exact configuration. **`model` is the model the request actually names** (§9 R2): `llm.model` when `extra_body` has no `model` key, `extra_body["model"]` when that is a string, and otherwise (`None`, a number, …) the target is unknown and no rule applies. When `extra_body` has a `tools` key, even `tools=[]`, it replaces the filtered array, so nothing is excluded and `agentao.log` says once that the host supplies its own tool definitions. A sub-agent inherits `extra_body`, so the same applies to its key. A rule never applies to a key on which the rejection was not established. A gateway that speaks `anthropic-messages` but was not probed stays report-only. **A rule matches on a canonical `base_url`, not on the configured string.** Only a URL with no user info, no query and no fragment has a canonical form. To get it, (1) apply the wire's own trimming to the configured string, exactly as the adapter does (for `anthropic-messages`, `llm/_anthropic_messages.py:571–586`: a trailing `/`, then a trailing `/v1`), through one function that the adapter and the lookup both call; then (2) lowercase scheme and host, and drop the default port. If the path now holds an empty segment (`//` anywhere, including at the end), the URL has no canonical form; otherwise drop **one** trailing `/`. A `base_url` with user info, a query or a fragment, or one that does not parse, has **no** canonical form: no rule matches it, a probe run against it cannot back a rule, and it stays report-only. The rule table stores the canonical form, and the runtime canonicalizes `llm.base_url` the same way before it looks one up. | `llm/CLAUDE.md` forbids inferring the **wire** from a URL, a provider name or a model name. It does not forbid recording a **verified capability** per endpoint, and the image latch does exactly that. A per-wire rule would also exclude tools on gateways that accept them, or that were never tested. A query is never dropped to make a match: the adapter checks for `/v1` on the raw string, so `…/v1?tenant=A` is not trimmed, and the SDK sends it to a different target than `…/v1?tenant=B` or `…/v1`. Dropping the query first would let one rule cover endpoints nobody probed. Slashes are the same kind of case: the SDKs keep a doubled slash, so `/gateway/` and `/gateway//` (Chat Completions), or `/gateway/v1` and `/gateway///v1` (Messages, which the adapter trims to `/gateway//`), reach different paths. Stripping every trailing `/` would merge them. |
| D4 | The check runs where tools are registered: in `tooling/mcp_tools.py::_register_entries`, which serves the first registration and a refresh alike. It never triggers a `tools/list`. | A server is listed again only when it opted in with `"refresh_tools": true` (`mcp-tool-list-changed.md` D1). The check must not turn on dynamic refresh by itself. |
| D5 | Phase B reports in two places, both treating property names as untrusted text. **`agentao.log`**: one warning per affected tool at registration, with control characters escaped so that a warning is one line. **`/mcp verbose`**: one line per affected tool, through the existing `cli/commands/mcp_verbose.py::_clean`, which already strips terminal controls and applies `rich.markup.escape`; nothing escapes it a second time. Both cap a path at 120 characters and a tool at 5 findings, and say how many were left out. Each finding names where it sits (`schema_compat.placement`): **top level** (directly in the root's `properties`), **nested** (in a chain of object `properties` only) or **elsewhere** (`$defs`, `items`, a combinator, …); top-level findings are listed first. A tool with a top-level finding gets the warning that its schema can fail a request. A tool with findings below the top level only gets a milder note: the one API probed so far refuses only top-level names (§6), and other places are untested. Nothing is printed to the console at startup. | A server publishes these names, but they can still hold newlines, terminal control sequences, Rich markup or very long strings. A second `escape` over `_clean`'s output would show the backslashes. Report-only must not add noise to every session. |
| D6 | Phase C: the rules live in `agentao/mcp/schema_rules.py` (stdlib only), each a frozen `(api_format, base_url, model, category, chars, scope, evidence)` with `scope` `top_level` or `two_structures`. `McpTool.declarable(key) -> bool` is `False` when any finding matches a rule for `key`: the same category, for `other_char` a shared character, and a path of the rule's shape (§9 R3); `too_deep` never matches, and a tool whose check failed stays declarable. `ToolRegistry.to_openai_format` gains `key=None`; `None` excludes nothing, so a host that calls it directly sees no change. Every in-repo caller passes its key explicitly (`_runner.py:471`, `_runner.py:559`, `agent.py:2000`), and a test fails on a call site that does not. A second test parses the §6 row each rule names: same key, category and character; every excluded position backed by `rejected`; `accepted` only bounding a rule; no rule where either depth is `inconclusive`. | One predicate, read at the one place that builds the request's tool list. A `/provider` or `/model` switch changes the key, and the next request picks it up. |
| D7 | Phase C: **an exact offered name is always accepted; a name that spells any excluded tool, even ambiguously, is refused; nothing is repaired onto an offered tool past an excluded one.** The order, shared by `ToolRunner.normalize_tool_calls` (`runtime/tool_runner.py:226–247`, before history) and the planner (`runtime/tool_planning.py:577–592`): (1) sanitize the name the model returned. (2) If it exactly names a registered tool, use it when that tool is offered for the current key, and refuse it when it is excluded. (3) Otherwise, if `spells_any(name, excluded_names)` is true, refuse it. (4) Otherwise, repair it against the offered tools only, with `repair_tool_name` as today. A refused call keeps the name as written and gets a result saying the tool is not offered on this endpoint. **One availability answer** (§9 R4): the request, history normalization and the planner all ask the same function for `(tool, key)`; it is computed once per model response, and the normalization and execution of that response use the same key and excluded set. An excluded tool stays in the registry, so a later key offers it again and a sub-agent decides with its own key. Plan mode, `enabled_tools` and the permission engine keep their meaning; exclusion is decided before them, as "not offered", never as a denial. One test drives the whole path: history keeps the name, the planner refuses, the engine is not asked, and the MCP server receives no call. The "not found" message of `ToolRegistry.get` (`tools/base.py:357–368`) lists only the tools offered for the key. `spells_any` is a new function in `runtime/name_repair.py`. It shares the candidate generation with `repair_tool_name`: the tiers of the asked name, and the variant index of the target names, both extracted into one helper so the two cannot drift. It returns `True` on **any** hit, including a key that two target names share. `repair_tool_name` keeps its behaviour, which its existing tests pin. | Each step closes a verified case (`mcp_demo_` prefix omitted). Step 2 comes first because an exact offered name must work: with `deploy_tool` offered and `deploy` or `deployTool` excluded, a call to `deploy_tool` is what the request offered, yet a repair against the excluded names reads it as `deploy` / `deployTool`. Step 3 cannot use `repair_tool_name(...) is not None`, because `None` means both "no match" and "ambiguous": with `Deploy_tool` and `DEPLOY_TOOL` excluded, it returns `None` for `deploy_tool`, and a repair against the offered `deploy` would then run `deploy`. A check of repair's *result* is not enough either: with `deploy` offered and `deployTool` excluded, the suffix strip (`runtime/name_repair.py:144–166`) outranks the reverse normalisation (`:169–190`), so `repair_tool_name("deploy_tool", …)` returns `deploy` against the full registry or the offered names alike. Step 3 fails closed: a spelling that might also have meant an offered tool is refused, and the model can then call that tool by its exact name, which step 2 accepts. |
| D8 | An excluded tool is **not available at all** on that endpoint. `/mcp verbose` and the `agentao.log` warning say so in those words. Each finding is judged on its own, and one finding that matches a rule excludes the tool. On a key with rules, a finding reads as refused (verified), accepted (verified), or not verified, by the same path shapes as the filter; phase B's `nested` label never means accepted (§9 R5). `/mcp verbose` lists an excluded tool as **Not offered on this endpoint**, with the rule's category and its §6 date. `agentao.log` gets a line per excluded tool at registration and a line when a key change alters the excluded set. The CLI prints a short notice only when that set changes (`MCP: N tools unavailable on this endpoint. Run /mcp verbose for details.` / `MCP: N tools are available again.`); a tool counts as available again only if it is still registered, so one a refresh removed is never announced. | pi can still call such a tool from code mode. Agentao has no code mode, so this is not a degraded mode: the tool is gone. |
| D9 | Permission rules are unchanged. A `permissions.json` rule that names an excluded tool matches nothing, and that is not an error. | No call reaches the engine, so the rule has nothing to decide. |
| D10 | A sub-agent shares the parent's `McpTool` instances and their `schema_findings`, but decides with **its own** key. | A child inherits the parent's wire and endpoint, but its definition can override the model (`agents/tools/_wrapper.py:689–700`). Under D3 a parent and a child can therefore get different answers for the same tool. `declarable()` takes the key as an argument and stores none, so the child's runner passes the child's `(api_format, base_url, model)`. |
| D11 | Exclusion adds no new point at which the `tools` array changes mid-session. It applies at registration, at a refresh, and at a provider or model switch. The array, or the thinking state, already changes at all three. | A changed `tools` array restarts the prompt cache. With Anthropic models that bind thinking blocks to their prefix, it can also make a replayed signed thinking block be refused (`llm/_anthropic_messages.py:119–127`, which has a recovery). A model or provider switch already purges thinking artifacts (`runtime/model.py::purge_thinking_artifacts`). |

## 5. Phase A: the probe

`scripts/probe_tool_schema_compat.py` follows the existing pattern of `scripts/measure_prompt_cache.py`:

- **It spends money.** Without `--yes`, it prints the plan and sends nothing.

**Request path.** The script builds each request with the wire adapter, so the translation is real. It sends the request **without `LLMClient`'s retry loop and without `repair_request`** (`llm/client.py:881`). A repair or a retry would change what is being measured. The script records the HTTP status and the error body of each attempt.

**Paired groups.** Each group is one pair of requests with the same structure. Only the name under test differs. Every category is probed at both depths, so each one carries its own evidence about where the endpoint checks:

| Group | Control name | Test name | Structure |
|---|---|---|---|
| `other_char` `$`, top level | `vectorSearch` | `$vectorSearch` | one tool, one string property |
| `other_char` `$`, nested | `filter.vectorSearch` | `filter.$vectorSearch` | one tool, an object property `filter` with one string property |
| `other_char` `<`, top level | `StartTime` | `StartTime<` | one tool, one string property |
| `other_char` `<`, nested | `filter.StartTime` | `filter.StartTime<` | one tool, an object property `filter` with one string property |
| `non_ascii`, top level | `query` | `查询` | one tool, one string property |
| `non_ascii`, nested | `filter.query` | `filter.查询` | as `<`, nested |
| `too_long`, top level | 64 characters | 65 characters | one tool, one string property |
| `too_long`, nested | `filter.` + 64 characters | `filter.` + 65 characters | as `<`, nested |
| `empty`, top level | `q` | `""` | one tool, one string property |
| `empty`, nested | `filter.q` | `filter.""` | as `<`, nested |

Each request is the prompt "Reply with OK", with a small `max_tokens` and `tool_choice` left at the default.

**The character sweep** (`--sweep-other-char`, §9 R1) runs other groups in place of these ten: every printable ASCII character outside `[A-Za-z0-9_.-]`, 30 in all, each at both depths, 60 groups. The test name is `probeXname` with only `X` replaced; the control is `probe_name`, the same length; the structures are the ones above. The outcome rules are the same. Its table has one row per character, `| Date | Endpoint | api_format | Model | Character | top | nested |`, where *Character* is the code point and the character (`U+003A :`, `U+0020 (space)`, `U+007C \|`). The evidence test reads the code point, never the glyph, and takes each row as that character's two columns. A sweep and a category run on the same day and key must agree on `$` and `<`, or neither backs a rule.

**Outcomes per group.** Decided in this order. The first rule that applies wins:

1. **`inconclusive`:** the control failed, or either request hit a 429, a 5xx, a timeout or a network error, or an error that does **not** name the tested property and reads as a rate limit, quota, billing, credentials or a missing model. Those are matched by specific phrases, never by single words, because a schema refusal can say "not supported" or "permission" too. A 400 / 422 that names the tested property is about the schema, whatever else it says.
2. **`accepted`:** the control and the test request both succeeded.
3. **`rejected`:** the control succeeded, the test request failed twice with the same status, 400 or 422, and both error texts satisfy the **same one** of a or b, with the same evidence. Under 3a both name the tested property, and where a text gives a structured path to it, or to the `properties` map that holds it, that path must be the tested location (`…properties.<name>` with no further `properties` segment for a top-level group, `…properties.filter.properties.<name>` for a nested one) and the same in both texts. A text that names the property without a path still counts, but only **in context**: the name quoted, or right after "property", "field", "key", "parameter" or "argument", or after `properties.`. URLs are removed first, and rule 1's exemption uses the same test, so `查询模型失败` does not name `查询`, and a name inside a link names nothing.

   **Where the evidence is read.** Paths are read from the error body's `message` and `param`, field by field, then merged: the same path in both counts once, and **any** path other than the tested map, or a path through the tested property, invalidates the attempt for 3a and 3b alike. A path with no schema root counts too: one that starts at `properties` is read from the schema root and placed like any other; one that starts anywhere else has no known place and invalidates the attempt. An explicit tool index must be `0`, since the probe sends one tool. Only these forms are read; anything less certain is `inconclusive`. Paths are found in a copy normalized for that purpose; the constraint is read from the original `message`. Under 3b both give the same `properties` path, compared after normalizing it to dotted segments (`tools.0.custom.input_schema.properties`), and both state the **same** name constraint: the error body's whole `message`, compared exactly as the server wrote it, whitespace, quoted parts and case included (it holds no request id; without a body, the whole error text). A constraint that cannot be read whole (it ends in `:`, a quote is left open, or "pattern" has nothing quoted after it) is `inconclusive`. **The rest of the text is not compared:** two identical refusals differ in their request id, and can differ in a timestamp or a trace id.
   - **a. They name the tested property**, or its JSON path. For the `empty` group the name is the empty string, which a substring test would find in any text. There, only an error that states the property name is empty, or a structured error path that ends in an empty segment, counts.
   - **b. They point at the tested level's property-name constraint.** Both texts (i) name the error path of the `properties` map **at the tested depth**: for a top-level group, a path that ends in `input_schema.properties` (or the wire's equivalent, such as `parameters.properties`) with no further `properties` segment; for a nested group, one that continues into `properties.filter.properties`. And (ii) they state a constraint on property **names or keys**: the phrase "property key(s)" or "property name(s)" together with "pattern", "match" or "must". A pattern quoted on its own does not count, because nothing ties it to property names ("Model ID must match '^[A-Z]+$'"). The cell shows `rejected (constraint)`, so a reader can tell it from 3a.
4. **`inconclusive`:** everything else. That includes a schema-shaped error that neither names the tested property nor points at the tested level's name constraint.

Why rule 3b is enough evidence. The control and the test differ in one property name and nothing else. The control succeeded, and the test failed twice with the same status, the same error path and the same constraint. The text places the fault at the `properties` map of exactly that level, as a constraint on names. An endpoint that does not repeat the offending name is under-reporting, not unclear about the cause. Rule 3b still refuses two weaker cases: an error that points at another level, and a generic "invalid tool schema" that states no name constraint. Both stay `inconclusive`.

The script outputs one Markdown table to paste into §6. It records the date, the SDK versions, and for a rejection the status and the first 200 characters of the error. The report shows the endpoint as scheme and host only. User info, path and query are dropped, since a compatible gateway can carry a credential or a tenant in them. The configured `base_url` is never printed. The one exception is `--show-base-url`, which prints its canonical form (D3), without user info, query or fragment, and only for a `base_url` that has one. Error text goes through four steps, in this order: (1) every URL in it is reduced to scheme and host, the same as the endpoint column, because a gateway can echo the full `base_url`, and `security/secret_scan.py::redact` matches known credential shapes, not arbitrary user info, paths or queries; (2) `redact`; (3) control characters stripped; (4) `|` escaped for the table cell.

**Adopting a rule.** Only a `rejected` outcome, by 3a or 3b, can back a rule. The rule's scope is exactly what the evidence covers:

- the key `(api_format, base_url, model)` that was probed (D3);
- the category, or for `other_char` the exact character, that was tested (D2);
- **the depth, per category, from that category's own pair of results:**

| Top level | Nested | Rule |
|---|---|---|
| rejected | rejected | **the two probed structures** |
| rejected | accepted | **top level only** |
| accepted | rejected | none (report only): no evidence for how such an endpoint walks the schema |
| any `inconclusive` | | none (report only) |

  A rule excludes a tool only for a finding of that category whose `Finding.path` has a probed shape. **Top level only:** `("properties", name)`. **The two probed structures:** that, or `("properties", <object property>, "properties", name)`. Every other place stays report-only, whatever the rule: a deeper `properties` chain, `$defs`, `items`, a combinator, a root `$ref`. Two rejections do not show that an endpoint checks everywhere. It may walk `properties` recursively and still skip an unreferenced `$defs` or an `items` schema, and the check here would then exclude a tool that works. A further structure is covered only once a probe group covers it (Q4).

A rule entry must point at a result row in §6. The row may land first, in its own change; the PR that adopts the rule then cites that merged row.

**Consequences for the code.** All done except the endpoint-specific half of the phase B item, which moves to phase C:
- `scripts/probe_tool_schema_compat.py` (done): the `empty` group was tightened. The revision 4 script read `Invalid API key: empty value` and `API key must not be empty` as `rejected`, because `_EMPTY_NAME` took a bare "key" near "empty" for an empty property name, and that hit then triggered rule 1's exemption for errors that name the property, so the credentials phrases were never checked. Now an empty-name statement must say "property" ("property name", "property key"), and for the `empty` group rule 1's exemption does not apply; an empty-segment path still counts. Rule 3 reads error paths from the error body's own `message` and `param`, not from the `repr` of the body, so quotes that the `repr` adds cannot change a path, and it removes URLs before it looks for paths. Also: three more nested groups (ten in all), rule 3b in `classify`, the `rejected (constraint)` cell, and a table header with one column per group. A `--show-base-url` flag prints the canonical `base_url` (D3) in place of the host, for a run whose result is to back a rule. For a `base_url` with no canonical form it prints the host and marks the row as unable to back a rule. It is off by default, because a path can carry a tenant; the maintainer turns it on only for an endpoint whose path is not secret. A rule row in §6 must come from such a run.
- Phase B's report: say at which depth each finding sits (**done**: D5). Saying whether the *current* endpoint is known to accept a name needs the table of verified rules and a lookup by the current key; both belong to phase C, which brings the table, so that part is built there. Until then the report words a tool with names below the top level only as a milder note, on the strength of §6.

## 6. Results

The table the script prints. `tests/test_probe_tool_schema_compat.py` pins its header to the first `| Date |` line of this doc, so it stays first in §6. It has one column per group of revision 5.

| Date | Endpoint | api_format | Model | `$` top | `$` nested | `<` top | `<` nested | non_ascii top | non_ascii nested | too_long top | too_long nested | empty top | empty nested |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|

**Run 1, 2026-12-12.** `--provider CLAUDE`, 19 requests. agentao 0.5.25.dev0, openai 2.24.0, anthropic 1.7.0. Outcomes are as the script classified them under the **revision 4 rules**. The column on the right shows what rule 3b of this draft would give. Nested `non_ascii`, `too_long` and `empty` were not probed in this run.

| Date | Endpoint | api_format | Model | Group | Revision 4 outcome | Under rule 3b |
|---|---|---|---|---|---|---|
| 2026-12-12 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | `$` top | inconclusive (400 ×2, property not named) | rejected (constraint) |
| 2026-12-12 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | `$` nested | accepted | accepted |
| 2026-12-12 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | `<` top | inconclusive (400 ×2, property not named) | rejected (constraint) |
| 2026-12-12 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | `<` nested | accepted | accepted |
| 2026-12-12 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | non_ascii top | inconclusive (400 ×2, property not named) | rejected (constraint) |
| 2026-12-12 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | too_long top | inconclusive (400 ×2, property not named) | rejected (constraint) |
| 2026-12-12 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | empty top | inconclusive (400 ×2, property not named) | rejected (constraint) |

Every refusal had the same text, twice per group:

```text
400 invalid_request_error: tools.0.custom.input_schema.properties: Property keys should match pattern '^[a-zA-Z0-9_.-]{1,64}$'
```

What the run shows:
- **The endpoint checks top-level property names only.** `$` and `<` are refused at the top level and accepted one level down, in `filter.properties`. The error path, `input_schema.properties`, says the same thing.
- **Its constraint is the pattern pi uses.** The error quotes `^[a-zA-Z0-9_.-]{1,64}$` exactly, which matches §3's report rule for the top-level map.

**Rules run 1 pointed to.** Run 1 suggested top-level-only rules for `$` and `<`, and could not say anything about the other three categories, whose nested pair it did not probe. Its configured `base_url` was `https://api.anthropic.com/v1`, whose canonical form (D3) is the host alone; run 2 confirmed that key.

**Run 2, 2026-12-13.** `--provider CLAUDE --show-base-url`, all ten groups, 25 requests (ten controls, ten tests, one repeat for each of the five refusals). Revision 5 script. agentao 0.5.25.dev0, openai 2.24.0, anthropic 1.7.0. The configured `base_url` was again `https://api.anthropic.com/v1`; the endpoint column is its canonical form.

| Date | Endpoint | api_format | Model | `$` top | `$` nested | `<` top | `<` nested | non_ascii top | non_ascii nested | too_long top | too_long nested | empty top | empty nested |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | rejected (constraint) | accepted | rejected (constraint) | accepted | rejected (constraint) | accepted | rejected (constraint) | accepted | rejected (constraint) | accepted |

Every refusal had the same message as in run 1, twice per group; the two refusals differed only in their request id:

```text
400 invalid_request_error: tools.0.custom.input_schema.properties: Property keys should match pattern '^[a-zA-Z0-9_.-]{1,64}$'
```

What run 2 shows:
- **All five categories of tested name are refused at the top level and accepted in `properties.filter.properties`.** Other nested structures (a deeper `properties` chain, `$defs`, `items`, combinators, a root `$ref`) are not yet verified (Q4).
- **The result repeats run 1** for the seven groups both runs probed.

**Rules run 2 backs** under the depth table of §5 (top level rejected, nested accepted: **top level only**). Key: `(anthropic-messages, https://api.anthropic.com, claude-sonnet-5-5)`.

| Category | Rule |
|---|---|
| `other_char` `$` | top level only |
| `other_char` `<` | top level only |
| `non_ascii` | top level only |
| `too_long` | top level only |
| `empty` | top level only |

`other_char` covers only the two characters probed (D2). Run 2 left a tool with any other ASCII character outside the rule, such as `:` or a space, report-only on this key; run 3 (below) probed those.

Verified rules: the five above, for that key only. In effect since phase C step 2: `agentao/mcp/schema_rules.py` holds them, each pointing at this row, and `tests/test_mcp_schema_rules.py` checks every entry against it.

**Run 3, 2026-12-13.** `--provider CLAUDE --show-base-url --sweep-other-char`, all 60 groups, 150 requests (60 controls, 60 tests, one repeat for each of the 30 refusals). agentao 0.5.25.dev0, openai 2.24.0, anthropic 1.7.0. The configured `base_url` was again `https://api.anthropic.com/v1`; the endpoint column is its canonical form.

| Date | Endpoint | api_format | Model | Character | top | nested |
|---|---|---|---|---|---|---|
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+0020 (space) | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+0021 ! | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+0022 " | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+0023 # | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+0024 $ | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+0025 % | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+0026 & | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+0027 ' | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+0028 ( | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+0029 ) | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+002A * | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+002B + | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+002C , | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+002F / | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+003A : | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+003B ; | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+003C < | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+003D = | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+003E > | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+003F ? | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+0040 @ | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+005B [ | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+005C \ | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+005D ] | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+005E ^ | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+0060 ` | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+007B { | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+007C \| | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+007D } | rejected (constraint) | accepted |
| 2026-12-13 | https://api.anthropic.com | anthropic-messages | claude-sonnet-5-5 | U+007E ~ | rejected (constraint) | accepted |

Every refusal had run 2's message, twice per group, differing only in the request id:

```text
400 invalid_request_error: tools.0.custom.input_schema.properties: Property keys should match pattern '^[a-zA-Z0-9_.-]{1,64}$'
```

What run 3 shows:
- **Every printable ASCII character outside `[A-Za-z0-9_.-]` is refused at the top level and accepted in `properties.filter.properties`**, inside the same stem `probeXname`. The pattern the refusal quotes is now evidence for each character on its own, as D2 asks.
- **It repeats run 2 for `$` and `<`** (other test names, same outcomes), so the two rows agree and both back those rules.

**Rules run 3 backs:** `other_char` **top level only** for each of the 30 characters, on the same key. With run 2's five, the key has 33 rules: one per character, plus `non_ascii`, `too_long` and `empty`. A top-level name this key refuses is now always left out; names one object down stay offered, and other nested places stay not verified (Q4).

## 7. Tests

- **Probe script, offline:**
  - without `--yes` it sends no request (a transport that fails on any call).
  - each row of the outcome order in §5 is decided right, including the overlaps: the test succeeds while the control fails (`inconclusive`), and two 429s whose text names `parameters` (`inconclusive`).
  - the report drops user info, path and query from the endpoint, and escapes `|` and control characters in error text. With `--show-base-url` it prints the canonical form (D3); a `base_url` with user info, a query or a fragment prints the host only, marked as unable to back a rule.
  - rule 3b: Anthropic's run 1 text is `rejected (constraint)` for a top-level group and `inconclusive` for a nested one (its path stops at the top-level map); a text that points at the right level but states no name constraint ("invalid tool schema") is `inconclusive`; a text naming the property is still 3a, `rejected`.
  - the depth table of §5: each of its four rows gives the documented rule.
  - two refusals with the same status, path and constraint but a different request id are `rejected` (3a and 3b alike); two with a different `properties` path are `inconclusive`.
  - 3a with structured paths: `input_schema.properties.$vectorSearch: invalid key` then `input_schema.properties.filter.properties.$vectorSearch: invalid key` is `inconclusive` (paths differ); the second text twice is `inconclusive` for the top-level `$` group (wrong location) and `rejected` for the nested one.
  - 3b with the same path but a different constraint in the two texts is `inconclusive`.
  - the `empty` group: `Invalid API key: empty value` and `API key must not be empty` are `inconclusive` (credentials), not `rejected`; `Property names must be non-empty` is still `rejected`.
  - an error text that echoes the full `base_url` (user info, a tenant path, a query) comes out with scheme and host only.
  - an `empty`-group error that neither states an empty name nor meets 3b is `inconclusive`, though the empty string is a substring of it. The run 1 text, which meets 3b, is `rejected (constraint)` for the top-level `empty` group and `inconclusive` for the nested one.
- **`find_undeclarable`:**
  - finds a bad name at the top level, nested in `properties`, under `items`, under each of `allOf` / `anyOf` / `oneOf`, and under `$defs`.
  - finds it under definitions named `default`, `enum`, `const` and `properties`, and under `patternProperties.default`. These are the cases pi misses.
  - does not report the values of `enum`, `const`, `default` and `examples`, a vendor extension containing `properties`, a definition name, or a `patternProperties` key.
  - accepts boolean schemas and a schema that is not a dict, without failing.
  - reports each category separately, records the characters for `other_char`, and catches a trailing newline (`"q\n"`).
  - keeps `filter.StartTime<` as one segment when it is a single property name.
- **Snapshot:** mutating the SDK `Tool`'s schema after construction changes neither `parameters` nor `schema_findings`. Building a request and translating it on each wire leaves the snapshot unchanged.
- **Isolation:** a 525-level schema, and a `find_undeclarable` patched to raise, each leave the tool registered with its original schema, recorded as unchecked, with one warning, and the server's other tools registered as before.
- **Registration:** a server with one affected tool. In phase B the tool is registered and offered. `agentao.log` has one single-line warning, even for a name with a newline. `/mcp verbose` shows the escaped path and category, and caps long paths and long lists.
- **Refresh:** the check runs again only for a server with `"refresh_tools": true`.
- **Phase C, with a rule table that a test injects:**
  - The tool is left out of the request for the affected key and offered for other keys, including another `base_url` with the same `api_format`.
  - Canonical `base_url` (D3): with a rule for `https://api.anthropic.com`, a configured `https://API.anthropic.com:443/v1/` matches on `anthropic-messages`, and `https://api.anthropic.com/v1` on `openai-completions` does not (that wire keeps its path). `…/v1?tenant=A`, `https://user:pw@api.anthropic.com` and a URL with a fragment match no rule; `/gateway/` and `/gateway` share a key on Chat Completions, `/gateway//` has none; `/gateway/v1` gives `/gateway` on Messages, `/gateway///v1` has none; the canonicalizing function and the adapter's trimming agree on every case (one function).
  - A **top-level-only** rule excludes a tool with a bad name directly in `properties`, and offers a tool whose only bad name sits under `properties.filter.properties`, `$defs`, `items` or a root `allOf`.
  - A **two-structures** rule also excludes `properties.filter.properties.<name>`, and still offers a tool whose only bad name sits three `properties` levels down, under `$defs`, under `items` or in a root `allOf`.
  - A `/provider` or `/model` switch changes which tools are offered, starting with the next request.
  - An exact call to an excluded tool is refused and keeps its name. With `mcp_demo_deploy` offered and `mcp_demo_deploy_tool` excluded, a call to `mcp_demo_deploy_tool` is refused, not run as `mcp_demo_deploy`. This holds in history (`normalize_tool_calls`) and in the planner alike.
  - The four D7 cases (prefix `mcp_demo_` omitted), each in history (`normalize_tool_calls`) and in the planner:

    | Offered | Excluded | Call | Expected |
    |---|---|---|---|
    | `deploy` | `deployTool` | `deploy_tool` | refused, not run as `deploy` |
    | `deploy_tool` | `deploy` | `deploy_tool` | runs `deploy_tool` (exact offered name) |
    | `deploy_tool` | `deployTool` | `deploy_tool` | runs `deploy_tool` (exact offered name) |
    | `deploy` | `Deploy_tool`, `DEPLOY_TOOL` | `deploy_tool` | refused (ambiguous match on excluded names), not run as `deploy` |
  - `spells_any` returns `True` on an ambiguous key. `repair_tool_name`'s existing tests pass unchanged after the shared helper is extracted.
  - The "not found" message lists only the offered tools.
  - A sub-agent on the parent's model leaves the tool out too. A sub-agent whose definition names another model follows its own key: the tool is offered when the parent's model rejects it and the child's does not, and the reverse.
- **Thinking-block binding:** `tests/test_anthropic_thinking_block_binding.py` already covers the recovery itself. The new tests cover what MCP refreshes do to the sent `tools` array:

| Before refresh | After refresh | Expected |
|---|---|---|
| declarable | not declarable | the tool leaves the request; the tool digest (`llm-cache-diagnostics.md` D1) changes; the existing thinking-block recovery takes over if the endpoint refuses a replayed block |
| not declarable | declarable | the tool enters the request; the same two checks |
| not declarable | still not declarable | the sent `tools` array and its digest are unchanged |

## 8. Not built, and open questions

- **Q1. An override per server.** An example would be `"schema_check": "report"` for an endpoint where a rule turns out wrong. Under D3 a rule never reaches an unprobed endpoint, so this is needed only if a rule is wrong on the endpoint it was verified on.
- **Q2. Strict function calling.** `openai-responses` sends tools with `strict: false`. Strict mode has schema rules of its own. Revisit if strict mode is ever turned on.
- **Q3. How phase C learns rules. Decided: a static rule table** shipped with agentao, keyed per D3 and filled only from §6.
  - **Why the table:** its evidence can be audited, it costs no failed request, and it is not coupled to the retry path.
  - **What it costs:** it covers only the endpoints the maintainers probed, and goes stale as models change.
  - **A runtime latch, like the tool-image one (`_tool_image_latch`), is deferred.** It would conflict with D11, because the tool list would change after a failed request. It would also add a third reading of a 400 next to the existing image recovery and tool-schema error check (`runtime/chat_loop/_runner.py:1637–1652`, `_is_tool_schema_error`), and that interaction needs a design of its own.
- **Q4. Structures the probe has not covered.** The probe covers two: a name directly in `properties`, and one in an object property's `properties`. Run 1 shows Anthropic checks the first and accepts the second. No run yet shows what happens to a bad name in a deeper `properties` chain, under `$defs`, under `items`, in a root `allOf` / `anyOf` / `oneOf` branch, or behind a root `$ref`. Every rule leaves such a tool offered and report-only, which is today's behaviour: if the endpoint does check there, the request fails as it does now. A probe group per structure can settle it.
- Not built: rewriting names (D1), routing excluded tools through code mode, and checking schema features other than property names.

## 9. Phase C re-review (revision 6)

§2 lets phase C start only once a rejection is established **and** D3, D6 and D7 have been reviewed again against the evidence. Run 2 (§6) established five rules. This section is that review, against `main` at `349283a3`. Round 2 records the reviewer's answers (§9.4) and closes the findings of round 1. Round 3 approved the design with three details, folded in below; the decisions now also live in D2, D3, D6, D7 and D8.

### 9.1 Why phase C is still needed

On the key `(anthropic-messages, https://api.anthropic.com, claude-sonnet-5-5)`, one MCP tool with a top-level `$vectorSearch` makes **every** request of the session fail with a 400. Nothing recovers from it: `_is_tool_schema_error` (`llm/_retry.py:336`) only keeps the image fallback from misreading such a 400 (`runtime/chat_loop/_runner.py:1646`). Phase B's warning names the tool, but the user still has to remove the server by hand.

### 9.2 What the evidence covers

Five rules for one key, all **top level only**. `other_char` covers `$` and `<` only (D2). The refusal quotes the endpoint's own pattern, `^[a-zA-Z0-9_.-]{1,64}$`, which suggests every character outside it is refused too; under D2 that is an inference, not evidence. A tool with a top-level `:` or space may still make requests fail. Those characters are not probed yet, so phase C does not exclude such a tool for now. *(Since then: run 3, §6, probed all 30 characters, and each backs its own top-level-only rule.)*

### 9.3 Decisions

**R1. Character coverage: option A, not blocking phase C.** D2 stays: each character needs its own evidence. The five rules are enough for phase C's first cut. An opt-in `--sweep-other-char` is built and run on its own: every printable ASCII character outside the set (the space and `` !"#$%&'()*+,/:;<=>?@[\]^`{\|}~ ``, 30 in all), each at both depths, 60 groups and 120–180 requests (a control, a test, and one repeat when refused). Its test names wrap the character in a fixed stem, `probeXname` with only `X` replaced, so no bare punctuation sits at a name's edge for the error text to blur. Option B, adopting the pattern a refusal quotes, was rejected: it trusts error text about names nobody sent.

**R2. D3: the key is the request's actual target.** A rule is looked up with `(api_format, canonical_base_url(api_format, llm.base_url), model)`, where `model` is the model the request really names:
- `LLMClient.extra_body` is merged into the body last-wins (`llm/client.py::_warn_structural_overlap`), so a host can name another model there. The effective model depends on whether the key is there, not on its value alone:

  | `extra_body` | Effective model |
  |---|---|
  | no `model` key | `llm.model` |
  | `model` present, a string | `extra_body["model"]` |
  | `model` present, not a string (`None`, a number, …) | unknown: no rule applies |

  The SDK sends `None` and a number as they are, so a present non-string value is not the same as a missing key.
- An `extra_body` with a `tools` key, whatever its value (`tools=[]` included), replaces the filtered `tools` array wholesale. Phase C then makes no claim about what is offered: it excludes nothing, and `agentao.log` says once that the host supplies its own tool definitions.
- A sub-agent inherits the parent's `extra_body` (`agents/tools/_wrapper.py:713–742`), so both rules apply to its key too.
- A `base_url` with no canonical form, or any target that cannot be established, matches no rule and stays report-only.

The model is compared as an exact string, so a dated id or an alias matches nothing until it is probed (Q3's staleness cost, failing toward today's behaviour). `_tool_image_latch_key` keeps the configured string on purpose: it is a per-process latch learned from that exact configuration. The two keys are meant to differ.

**R3. D6: the table, the predicate and the callers.**
- **The table:** `agentao/mcp/schema_rules.py`, stdlib only, a tuple of frozen entries `(api_format, base_url, model, category, chars, scope, evidence)`. `scope` is `top_level` or `two_structures` (§5). `evidence` names a §6 row.
- **The table's test reads the evidence.** It parses the §6 row an entry names and checks that the row's endpoint, `api_format` and model equal the entry's key; that the row has a column for the entry's category and, for `other_char`, its exact character; that `scope` follows from that column's two depths by the table in §5 (`top_level` needs top `rejected` and nested `accepted`; `two_structures` needs both `rejected`); and that every position the entry excludes has `rejected` evidence. `accepted` only bounds a rule's scope; it never backs an exclusion. No rule is made when either depth of the pair is `inconclusive`.
- **The predicate:** `McpTool.declarable(key)` is `False` when a finding matches an entry for `key`: the same category; for `other_char`, a character of the entry among the finding's; and a path of the entry's shape, `("properties", name)` for `top_level`, that or `("properties", x, "properties", name)` for `two_structures`. A `too_deep` finding never matches. A tool whose check failed stays declarable (§3).
- **The callers:** `ToolRegistry.to_openai_format(plan_mode=, key=None)`. `key=None` excludes nothing, so a host that calls it directly sees no change. Every in-repo caller passes the key it computed (R2), explicitly: `runtime/chat_loop/_runner.py:471`, `:559` and `agent.py:2000`. A test lists the in-repo call sites and fails on one that does not pass `key=`, so a new call site cannot bypass the filter by accident.

**R4. D7, and one availability answer for every path.** D7's resolution order is unchanged (§4). What round 1 left out: today the three paths that decide what the model can use read three different things.

| Path | Reads today |
|---|---|
| The `tools` array sent | `ToolRegistry.to_openai_format()` |
| Name repair before history (`ToolRunner.normalize_tool_calls`, `runtime/tool_runner.py:226–247`) | `self._tools.tools` |
| The planner's lookup and repair (`runtime/tool_planning.py:577–591`) | `self._tools.get()`, `self._tools.tools` |

`ToolRunner` is built without a key (`agent.py:963`). Changing only D6's callers would take a tool out of the request while a call to it, from history or a model that remembers it, still runs through the full registry. So:
- **One answer.** The request, history normalization and the planner ask one availability function for `(tool, key)`. It is computed once per model response, and the normalization and execution of that response use the same key and the same excluded set.
- **Nothing leaves the registry.** An excluded tool stays registered, so a switch back to another model offers it again, and a sub-agent decides with its own key (D10).
- **The other gates keep their meaning.** Plan mode, the host allowlist (`enabled_tools`) and the permission engine are unchanged; exclusion is decided before them, as "not offered", never as a permission denial.
- **A whole-path test.** The model calls an excluded tool: history keeps the name it wrote; the planner refuses it with D7's "not offered on this endpoint" result; the permission engine is not consulted; the MCP server receives no call. §7's D7 unit tests stay.

**R5. D8 and the report: one reading of paths for both.** The report and the filter read the same path shapes (R3). `schema_compat.placement` stays a phase B label; `nested` covers every chain of object `properties`, while run 2 verified only one shape, so `nested` must not be read as "known to be accepted". On a key with rules:

| A finding | Reported as | The tool |
|---|---|---|
| top-level `$vectorSearch` | refused on this endpoint (verified) | not offered |
| `filter.$vectorSearch` (`properties.filter.properties`) | accepted on this endpoint (verified) | offered |
| `filter.range.$vectorSearch` (a deeper chain) | not verified | offered |
| a name under `$defs`, `items`, `allOf` or another combinator | not verified | offered |
| a top-level `:` or space | refused on this endpoint (verified by run 3; not verified under run 2's rules alone) | not offered |
| a top-level tab `\t` (no run probed control characters) | not verified | offered |

Each finding is judged on its own. A tool with findings in several places is excluded as soon as one finding matches an exclusion rule, whatever its other findings say; the report still lists every finding with its own state.

On a key with no rules, an unknown target (R2), or a host-supplied `tools` array, the report is phase B's. Where the report appears:
- **`/mcp verbose`** lists each tool with its findings in the terms above, and an excluded tool as **Not offered on this endpoint**, with the rule's category and the date of its §6 row.
- **`agentao.log`** gets one line per excluded tool at registration, and one line when a key change alters the excluded set, naming the tools that leave and return.
- **The CLI** prints a short notice **only when the excluded set changes**, never on every turn: `MCP: 2 tools unavailable on this endpoint. Run /mcp verbose for details.` when tools leave, `MCP: 2 tools are available again.` when they return. A tool counts as returning only if it was excluded, is **still registered**, and is now offered. `refresh_mcp_tools` (`tooling/mcp_tools.py`) can unregister a tool a server dropped, so a plain difference of the excluded sets before and after would announce that tool as available again; a dropped tool is announced as neither. Embedded hosts and ACP use their own output paths; the notice is the CLI's.

**R6. D11, unchanged.** Exclusion changes the `tools` array only at registration, at a refresh and at a key change, all of which change it already.

**R7. No override in the first cut (Q1).** A rule applies only to the exact key it was verified on; a wrong one is fixed by a release that corrects §6 and the table. No runtime latch (Q3).

### 9.4 The reviewer's answers (round 1)

| Question | Answer |
|---|---|
| R1: option A or B | **A**, and it does not block phase C (R1). |
| R3: `key=None` excludes nothing | **Agreed**, provided every in-repo caller passes its key explicitly (R3). |
| R5: is a log line enough | **No**: a short CLI notice when the excluded set changes (R5). |

Round 3: approved, with three details folded in: the missing-versus-invalid `model` cases and a present `tools` key (R2), the evidence rule for `accepted` (R3), and mixed findings and refresh (R5).

### 9.5 Order of work

1. ~~This revision: R2's effective key, R4's shared availability, R5's report table.~~ Done (approved, folded into §4).
2. The rule table and `declarable()`, with the evidence test.
3. **One feature PR** for D6's filtering and D7's execution guard together, so neither half ships alone.
4. The CLI notice and the log lines (R5).
5. On its own: `--sweep-other-char`, its run, and the rules it backs. Done: run 3 (§6), 30 rules.
