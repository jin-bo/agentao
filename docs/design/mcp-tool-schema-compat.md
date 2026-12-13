# MCP tool schemas that a provider may refuse

Status: Implementation in progress. Phases A and B are implemented, unreleased: B in `agentao/mcp/schema_compat.py`, A in `scripts/probe_tool_schema_compat.py` (first live run recorded in §6; revision 5 of §5, drafted from it, awaits review). Phases A and B passed design review. Target: 0.5.26 delivers phases A and B. Phase C is conditional (§2). Borrowed from pi-mono `3775f0fa2` ("declarability check").
Twin: [mcp-tool-schema-compat.zh.md](mcp-tool-schema-compat.zh.md).

Revision 2 (after review): the rule scope is per endpoint, not per wire (D3). The probe uses paired requests and has an `inconclusive` outcome (§5). Name repair can no longer reach around an exclusion (D7). The walk tells schema keywords from definition names (§3). The schema is checked and sent from one snapshot (§3). Output of untrusted names is bounded (D5). Thinking-binding tests cover both directions (§7).

Revision 3 (after review): D7 refuses any spelling that reads as an excluded tool, before repair is tried against the offered tools. The probe tests `$` and `<` at both depths, and its outcomes are decided in a fixed order (§5). The snapshot guarantee is narrowed, and the check can never break registration (§3). D10 uses the child's own model. The probe report shows the endpoint's host only. Q3 is decided: a static rule table.

Revision 4 (after review): D7 accepts an exact offered name first, and treats an ambiguous match on excluded tools as a match. A new shared helper answers "does any spelling match", separately from repair's "which one tool". URLs inside error text are redacted too. The `empty` group is decided without substring matching. Only categories probed at both depths can back a phase C rule (§5).

Revision 5 (draft, after the first live probe, 2026-12-12; not yet reviewed): Anthropic's refusal never names the property, only the `properties` map and the pattern, so §5 adds a second way to reach `rejected` (rule 3b). Anthropic checks only top-level property names, so a rule can be scoped to the top level when the evidence says so, and every category is now probed at both depths (ten groups). §6 records the run.

## 1. Problem

Agentao sends an MCP tool's `inputSchema` to the model unchanged:

- `mcp/tool.py:142–151` returns the server's schema and only adds `"type": "object"` when it is missing.
- `tools/base.py:378–397` (`ToolRegistry.to_openai_format`) puts every registered tool in the request.
- Each wire adapter forwards `parameters` as is (Anthropic: `llm/_anthropic_messages.py:440–454`).

pi-mono recorded Anthropic rejecting a **whole request** because one tool had property names such as `$vectorSearch` or `StartTime<`. The rejection happens even when the model never intends to call that tool. One MCP server with such a schema would make every request in the session fail.

What was verified locally: three tools built with the Python MCP SDK (`q`, a top-level `$vectorSearch`, a nested `filter.StartTime<`) reach the Anthropic request body unchanged. The rejection itself has not been reproduced against a live API.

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
| D2 | Each category, and for `other_char` each character, is decided on its own. A rejection of `$` says nothing about `:` or about `non_ascii`. | Some providers accept non-ASCII names. Excluding on a wider rule than the evidence would cost tools that work. |
| D3 | **Wire selection is unchanged. Compatibility is scoped per endpoint**, by the key `(api_format, base_url, model)`. This is the key the tool-image latch already uses (`runtime/chat_loop/_runner.py:1824`, `_tool_image_latch_key`). A rule never applies to a key on which the rejection was not established. A gateway that speaks `anthropic-messages` but was not probed stays report-only. | `llm/CLAUDE.md` forbids inferring the **wire** from a URL, a provider name or a model name. It does not forbid recording a **verified capability** per endpoint, and the image latch does exactly that. A per-wire rule would also exclude tools on gateways that accept them, or that were never tested. |
| D4 | The check runs where tools are registered: in `tooling/mcp_tools.py::_register_entries`, which serves the first registration and a refresh alike. It never triggers a `tools/list`. | A server is listed again only when it opted in with `"refresh_tools": true` (`mcp-tool-list-changed.md` D1). The check must not turn on dynamic refresh by itself. |
| D5 | Phase B reports in two places, both treating property names as untrusted text. **`agentao.log`**: one warning per affected tool at registration, with control characters escaped so that a warning is one line. **`/mcp verbose`**: one line per affected tool, through the existing `cli/commands/mcp_verbose.py::_clean`, which already strips terminal controls and applies `rich.markup.escape`; nothing escapes it a second time. Both cap a path at 120 characters and a tool at 5 findings, and say how many were left out. Nothing is printed to the console at startup. | A server publishes these names, but they can still hold newlines, terminal control sequences, Rich markup or very long strings. A second `escape` over `_clean`'s output would show the backslashes. Report-only must not add noise to every session. |
| D6 | Phase C: `McpTool.declarable(key) -> bool` answers from `schema_findings` and the rules recorded for `key`. `ToolRegistry.to_openai_format` gains a `key=` argument and leaves out a tool that is not declarable. Every caller passes it: `_runner.py:471`, `_runner.py:559` and `agent.py:2000`. | One predicate, read at the one place that builds the request's tool list. A `/provider` or `/model` switch changes the key, and the next request picks it up. |
| D7 | Phase C: **an exact offered name is always accepted; a name that spells any excluded tool, even ambiguously, is refused; nothing is repaired onto an offered tool past an excluded one.** The order, shared by `ToolRunner.normalize_tool_calls` (`runtime/tool_runner.py:226–247`, before history) and the planner (`runtime/tool_planning.py:577–592`): (1) sanitize the name the model returned. (2) If it exactly names a registered tool, use it when that tool is offered for the current key, and refuse it when it is excluded. (3) Otherwise, if `spells_any(name, excluded_names)` is true, refuse it. (4) Otherwise, repair it against the offered tools only, with `repair_tool_name` as today. A refused call keeps the name as written and gets a result saying the tool is not offered on this endpoint. The "not found" message of `ToolRegistry.get` (`tools/base.py:357–368`) lists only the tools offered for the key. `spells_any` is a new function in `runtime/name_repair.py`. It shares the candidate generation with `repair_tool_name`: the tiers of the asked name, and the variant index of the target names, both extracted into one helper so the two cannot drift. It returns `True` on **any** hit, including a key that two target names share. `repair_tool_name` keeps its behaviour, which its existing tests pin. | Each step closes a verified case (`mcp_demo_` prefix omitted). Step 2 comes first because an exact offered name must work: with `deploy_tool` offered and `deploy` or `deployTool` excluded, a call to `deploy_tool` is what the request offered, yet a repair against the excluded names reads it as `deploy` / `deployTool`. Step 3 cannot use `repair_tool_name(...) is not None`, because `None` means both "no match" and "ambiguous": with `Deploy_tool` and `DEPLOY_TOOL` excluded, it returns `None` for `deploy_tool`, and a repair against the offered `deploy` would then run `deploy`. A check of repair's *result* is not enough either: with `deploy` offered and `deployTool` excluded, the suffix strip (`runtime/name_repair.py:144–166`) outranks the reverse normalisation (`:169–190`), so `repair_tool_name("deploy_tool", …)` returns `deploy` against the full registry or the offered names alike. Step 3 fails closed: a spelling that might also have meant an offered tool is refused, and the model can then call that tool by its exact name, which step 2 accepts. |
| D8 | An excluded tool is **not available at all** on that endpoint. `/mcp verbose` and the `agentao.log` warning say so in those words. | pi can still call such a tool from code mode. Agentao has no code mode, so this is not a degraded mode: the tool is gone. |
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

**Outcomes per group.** Decided in this order. The first rule that applies wins:

1. **`inconclusive`:** the control failed, or either request hit a 429, a 5xx, a timeout or a network error, or an error that does **not** name the tested property and reads as a rate limit, quota, billing, credentials or a missing model. Those are matched by specific phrases, never by single words, because a schema refusal can say "not supported" or "permission" too. A 400 / 422 that names the tested property is about the schema, whatever else it says.
2. **`accepted`:** the control and the test request both succeeded.
3. **`rejected`:** the control succeeded, the test request failed twice with the same 400 or 422, and both error texts satisfy **one** of:
   - **a. They name the tested property**, or its JSON path. For the `empty` group the name is the empty string, which a substring test would find in any text. There, only an error that states the property name is empty, or a structured error path that ends in an empty segment, counts.
   - **b. They point at the tested level's property-name constraint.** Both texts (i) name the error path of the `properties` map **at the tested depth**: for a top-level group, a path that ends in `input_schema.properties` (or the wire's equivalent, such as `parameters.properties`) with no further `properties` segment; for a nested group, one that continues into `properties.filter.properties`. And (ii) they state a constraint on property **names or keys**: the phrase "property key(s)" or "property name(s)" together with "pattern", "match" or "must", or the pattern string itself. The cell shows `rejected (constraint)`, so a reader can tell it from 3a.
4. **`inconclusive`:** everything else. That includes a schema-shaped error that neither names the tested property nor points at the tested level's name constraint.

Why rule 3b is enough evidence. The control and the test differ in one property name and nothing else. The control succeeded, and the test failed twice with the identical status and text. The text places the fault at the `properties` map of exactly that level, as a constraint on names. An endpoint that does not repeat the offending name is under-reporting, not unclear about the cause. Rule 3b still refuses two weaker cases: an error that points at another level, and a generic "invalid tool schema" that states no name constraint. Both stay `inconclusive`.

The script outputs one Markdown table to paste into §6. It records the date, the SDK versions, and for a rejection the status and the first 200 characters of the error. The report shows the endpoint as scheme and host only. User info, path and query are dropped, since a compatible gateway can carry a credential or a tenant in them. The full `base_url` is used only inside the rule key (D3), never printed. Error text goes through four steps, in this order: (1) every URL in it is reduced to scheme and host, the same as the endpoint column, because a gateway can echo the full `base_url`, and `security/secret_scan.py::redact` matches known credential shapes, not arbitrary user info, paths or queries; (2) `redact`; (3) control characters stripped; (4) `|` escaped for the table cell.

**Adopting a rule.** Only a `rejected` outcome, by 3a or 3b, can back a rule. The rule's scope is exactly what the evidence covers:

- the key `(api_format, base_url, model)` that was probed (D3);
- the category, or for `other_char` the exact character, that was tested (D2);
- **the depth, per category, from that category's own pair of results:**

| Top level | Nested | Rule |
|---|---|---|
| rejected | rejected | any depth |
| rejected | accepted | **top level only** |
| accepted | rejected | none (report only): no evidence for how such an endpoint walks the schema |
| any `inconclusive` | | none (report only) |

  A **top-level-only** rule excludes a tool only when one of its findings for that category sits directly in the input schema's `properties` map (`Finding.path == ("properties", name)`). A name deeper down, under `$defs`, `items` or a combinator, stays report-only, because only `properties.filter.properties` was shown to be accepted, not every other place.

A PR that adopts a rule adds the row to §6 and the rule entry in the same change.

**Consequences for the code (not part of this draft's change):**
- `scripts/probe_tool_schema_compat.py`: three more nested groups (ten in all), rule 3b in `classify`, the `rejected (constraint)` cell, and a table header with one column per group.
- Phase B's report: say at which depth each finding sits. Where a verified rule exists for the current key, say whether that endpoint is known to accept the name there. For Anthropic, today's warnings about nested names describe something that endpoint accepts.

## 6. Results

The table the script prints. `tests/test_probe_tool_schema_compat.py` pins its header to the first `| Date |` line of this doc, so it stays first in §6 until the script changes.

| Date | Endpoint | api_format | Model | `$` top | `$` nested | `<` top | `<` nested | non_ascii | too_long | empty |
|---|---|---|---|---|---|---|---|---|---|---|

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

**Rules this run would back under revision 5**, once this draft is reviewed. Key: `(anthropic-messages, https://api.anthropic.com, claude-sonnet-5-5)`.
- `other_char` `$`: top level only.
- `other_char` `<`: top level only.
- `non_ascii`, `too_long`, `empty`: none yet. They are rejected at the top level, but their nested pair has not been probed (run 2).

Verified rules: none. Adoption waits for the review of revision 5, then a second run with all ten groups.

## 7. Tests

- **Probe script, offline:**
  - without `--yes` it sends no request (a transport that fails on any call).
  - each row of the outcome order in §5 is decided right, including the overlaps: the test succeeds while the control fails (`inconclusive`), and two 429s whose text names `parameters` (`inconclusive`).
  - the report drops user info, path and query from the endpoint, and escapes `|` and control characters in error text.
  - an error text that echoes the full `base_url` (user info, a tenant path, a query) comes out with scheme and host only.
  - an `empty`-group error that does not state an empty name is `inconclusive`, though the empty string is a substring of it.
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
- Not built: rewriting names (D1), routing excluded tools through code mode, and checking schema features other than property names.
