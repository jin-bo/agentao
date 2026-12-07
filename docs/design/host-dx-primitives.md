# Host Embedding DX Primitives (Revised Middle-Ground): Function-to-Tool Adapter + Allowlist Recipe

**Status:** Draft (revised 2026-12-07 after review, middle-ground scope). Not approved. Nothing here is implemented. Evidence is cited at `main` @ `01adb6b1`.
**Audience:** Agentao maintainers deciding whether to land the F9 function-to-tool adapter and embedding-guide allowlist recipe, and reviewers of the follow-up PR.
**Chinese twin:** [host-dx-primitives.zh.md](host-dx-primitives.zh.md).
**Related docs:**
- [host-api-ergonomics-review.md](host-api-ergonomics-review.md) (F9 function-to-tool adapter, F6 keep constructor unchanged, F3 stable import surface)
- [host-tool-allowlist.md](host-tool-allowlist.md) (`enabled_tools` / `disable_tools`)
- [embedded-host-contract.md](embedded-host-contract.md) (`agentao.host` stability boundary and import discipline)
- [tool-result-media.md](tool-result-media.md) (media in tool results — separate design, out of scope here)

> **2026-12-07 review revision:** The initial draft proposed three PRs (built-in tool group constants, type-safe `policy` rule builders, and the F9 function-to-tool adapter). After verifying the runtime against review findings, this revision converges on the **middle-ground scope**:
> - **Dropped `agentao.host.policy` rule builders** (P1): `_matches` ([permissions.py:1216-1236](../../agentao/permissions.py)) skips `args` whenever `domain` is present, and matches either `allowlist` or `blocklist` under the same `action`. A multi-field builder invites hosts into that trap. Keep raw validated rule dicts (and note the `validate_permission_rules` gap separately in §4).
> - **Dropped public tool-group constants** (P2): `READ_ONLY_TOOLS` is a name set, whereas `enabled_tools` keeps `extra_tools` and `mcp_*` ([registry.py:232](../../agentao/tooling/registry.py)) while `permission_mode="read-only"` checks `tool.is_read_only` per call ([tool_planning.py:721](../../agentao/runtime/tool_planning.py)). Exporting a read-only name set risks confusion with a permission boundary. Replace it with a copy-paste recipe of the 4 local file-read tool names in the embedding guide.
> - **Kept and tightened the single code deliverable: F9 `tool_from_function`** (one file, one PR), incorporating review P1 (omit raw input values from validation errors) and P2 (accept only typed plain `def`/`async def`, narrow return coercion to `str` or strictly JSON-serializable `dict`/`list` without `default=str`).

---

## 1. Goals and non-goals

**Goal:** Close the highest-frequency Python host-embedding boilerplate (writing a ~30-line `Tool` subclass + hand-written JSON Schema for every business function) with **one thin factory function and one guide recipe**, without introducing semantic traps or unnecessary public surface:

| # | Deliverable | Form | Est. size |
|---|---|---|---|
| **1** | `tool_from_function` (F9) | `agentao/tools/function.py` + lazy export on `agentao.host` | ~100 LOC + tests |
| **2** | Local read-only allowlist recipe | Embedding-guide recipe `enabled_tools={"read_file", "list_directory", "glob", "search_file_content"}` with explicit note that it is not a permission boundary | Docs only |

**Non-goals (strict anti-overengineering guardrails):**
- **No public tool-group constants** (`FS_READ_TOOLS` / `READ_ONLY_TOOLS`, etc.) — a guide recipe is enough.
- **No `policy` rule builders** — keep `PermissionEngine(rules=[...])` dicts.
- **No changes to `Agentao.__init__`** (F6), **`PermissionEngine`, `ToolExecutor`, or `NullTransport`** (F1).
- **No media tool results** (`tool_from_function` always returns `str`; see [tool-result-media.md](tool-result-media.md)).
- **No `@tool_from_function` decorator overloads, in-process Python hooks, or `ToolContext`**.
- **No changes to replay, `HostEvent`, or ACP JSON schemas**.

### End-to-end host usage (after landing)

```python
from pathlib import Path
from agentao import Agentao
from agentao.host import tool_from_function
from agentao.transport import SdkTransport

def get_ticket(ticket_id: str) -> dict[str, str]:
    """Fetch a support ticket by ID."""
    return {"id": ticket_id, "status": "open"}

# Keep only the 4 local file-read built-ins (tool visibility);
# permission enforcement stays on permission_mode + transport.
LOCAL_READ_RECIPE = {"read_file", "list_directory", "glob", "search_file_content"}

with Agentao(
    working_directory=Path("/srv/app"),
    api_key="...", base_url="...", model="...",
    enabled_tools=LOCAL_READ_RECIPE,
    extra_tools=[tool_from_function(get_ticket, is_read_only=True)],
    permission_mode="read-only",
    transport=SdkTransport(confirm_tool=lambda *_: False),
) as agent:
    reply = agent.chat("Check ticket T-42 and inspect README.md.")
```

> Note: `enabled_tools` filters built-in and agent tools only — it never strips `extra_tools` or `mcp_*`. Marking `get_ticket` with `is_read_only=True` alongside `permission_mode="read-only"` keeps tool visibility and call-time read-only enforcement cleanly separated without dead permission rules.

---

## 2. Minimal design: F9 `tool_from_function`

### 2.1 Placement and import layering

* Implementation in `agentao/tools/function.py`.
* Re-exported **lazily** from [agentao/host/__init__.py](../../agentao/host/__init__.py) via `_LAZY_TOOL_EXPORTS` (same PEP 562 `__getattr__` + `if TYPE_CHECKING:` + `__dir__` + `__all__` pattern as `Tool` / `AsyncToolBase` / `RegistrableTool`), keeping `import agentao.host` off `agentao.tools` and the runtime stack (`tests/test_import_layering.py` and `mypy --strict --package agentao.host`).

### 2.2 Public signature

```python
def tool_from_function(
    fn: Callable[..., Any],
    *,
    name: str | None = None,
    description: str | None = None,
    is_read_only: bool = False,
    requires_confirmation: bool = False,
    copies_to_subagents: bool = False,
) -> RegistrableTool: ...
```

**Deliberately no decorator overload:** Passing `extra_tools=[tool_from_function(fn, ...)]` leaves `fn` as a plain, directly unit-testable Python function and avoids `@overload` boilerplate under `mypy --strict`.

### 2.3 Tightened rules and boundaries

1. **Accept only ordinary `def` / `async def` (narrow v1)**
   * `inspect.iscoroutinefunction(fn)` → returns an `AsyncToolBase` subclass instance; plain `inspect.isfunction(fn)` → returns a `Tool` subclass instance.
   * Non-function callables (callable class instances, C builtins) raise `TypeError` in v1; tools needing state, resources, or lifecycle still subclass `Tool` / `AsyncToolBase`.

2. **Name and description fail-fast**
   * `name` defaults to `fn.__name__`; `<lambda>` or blank name without explicit `name=` raises `ValueError`;
   * rejects reserved names: `name.startswith("mcp_")`, `name in ToolRegistry._PLAN_ONLY_TOOLS`, and `name == "run_shell_command"` (TOOL-01 requires `ShellSpecProvider`, which a plain function cannot supply);
   * `description` defaults to `inspect.getdoc(fn)`; empty when neither is present raises `ValueError`.

3. **Signature and schema generation (every parameter must be annotated)**
   * Uses `inspect.signature(fn)` + `typing.get_type_hints(fn, include_extras=True)`;
   * rejects positional-only (`/`), `*args`, `**kwargs`, and **unannotated parameters** with `TypeError` at construction time, preventing untyped `{}` schemas from reaching the model;
   * builds the parameter model with core dep Pydantic v2 `create_model(..., __config__=ConfigDict(extra="forbid"))`;
   * `model_json_schema()` strips only low-risk top-level and property `title` keys and **preserves `$defs` / `$ref`** (inline only if a wire or provider is probed to reject them).

4. **Validation failure raises without echoing raw input (review P1)**
   * Validates incoming `kwargs` with the same Pydantic model before invoking `fn`;
   * catches `ValidationError`, extracts only field paths (`loc`) and error types/messages via `exc.errors(include_input=False, include_url=False)`, and raises a compact `ValueError` (e.g., `"Invalid arguments: ticket_id: string_type"`);
   * requires zero changes to `ToolExecutor`: [tool_executor.py:586-588, 657-662, 804-806](../../agentao/runtime/tool_executor.py) records `status="error"` and fires `PostToolUseFailure` without leaking raw/sensitive `input_value` payloads or Pydantic docs URLs into error text, logs, or hook payloads.

5. **Strict return-value coercion to `str` (review P2 — never `default=str`)**
   * `isinstance(val, str)` → pass through verbatim;
   * `isinstance(val, (dict, list))` → `json.dumps(val, ensure_ascii=False)` (**no `default=str`**; non-JSON-serializable nested values raise `TypeError`);
   * any other return type (`None`, an unawaited coroutine, handle/custom object) → raises `TypeError` so the executor takes the normal `status="error"` path instead of silently turning `"<...>"` into an `ok` tool result.

6. **Fail-closed safety and sub-agent flags**
   * `is_read_only`, `requires_confirmation`, and `copies_to_subagents` are keyword-only and default to `False`; never inferred from function name or signature;
   * when `copies_to_subagents=True`, `copy.copy(tool)` yields a distinct wrapper instance (satisfies SUB-03, never returns `self`); docs must explicitly warn that **shallow copy isolates only the wrapper instance, not mutable state captured in closures**.

---

## 3. Implementation plan (one small PR)

The design reduces to **a single self-contained PR** (ready to approve or remain on demand):

### Files
1. **Add `agentao/tools/function.py`** (~100 LOC): `tool_from_function` plus internal `_SyncFunctionTool(Tool)` and `_AsyncFunctionTool(AsyncToolBase)`.
2. **Update `agentao/host/__init__.py`**: add `tool_from_function` to `_LAZY_TOOL_EXPORTS`, `if TYPE_CHECKING:`, and `__all__`.
3. **Add `tests/test_function_tool.py`**, covering:
   * plain `def` → `Tool`, `async def` → `AsyncToolBase`;
   * schema generation: primitives, defaults, `Literal`, nested `BaseModel` preserving `$defs`, `title` stripped;
   * construction-time rejection: non-functions, unannotated params, `*args`/`**kwargs`/positional-only, unnamed `<lambda>`, missing description, reserved names (`run_shell_command`, `mcp_*`, `plan_save`);
   * validation error through `ToolExecutor`: `status="error"`, `PostToolUseFailure` fired, and **neither the model-facing error nor `TOOL_COMPLETE.error` contains the invalid raw input value**;
   * return coercion: `str` passthrough, JSON-native `dict`/`list` encoded; non-JSON nested values, `None`, coroutines, and custom objects raise `TypeError` → `status="error"`;
   * sub-agent isolation: omitted by default; `copies_to_subagents=True` passes SUB-03 with a distinct instance.
4. **Update `tests/test_host_typing.py`**: exercise `from agentao.host import tool_from_function` in the downstream `--strict` consumer.
5. **Docs & changelog** (en/zh twins):
   * `docs/reference/host-api.md` (add `tool_from_function` export);
   * `docs/guides/embed-for-agents.md` (`tool_from_function` usage + 4-tool local-read allowlist recipe with explicit "not a permission boundary" note);
   * `developer-guide/{en,zh}/part-5/1-custom-tools.md` (function-tool section + closure mutable-state warning);
   * `docs/design/host-api-ergonomics-review{,.zh}.md` (mark F9 implemented);
   * `CHANGELOG.md` `[Unreleased]`.

### Acceptance gates
* `uv run python -m pytest tests/test_function_tool.py tests/test_import_layering.py tests/test_host_typing.py tests/test_subagent_host_tool_declaration.py`
* `uv run python -m pytest tests/`
* `uv run mypy --strict --package agentao.host`
* `uv run ruff check .`
* `(cd developer-guide && npm run docs:build) && python3 scripts/check_guide_anchors.py developer-guide`

---

## 4. Separate defect surfaced during review (out of scope for this PR)

* **`permissions.py` silent rule-field short-circuit**: `validate_permission_rules` currently accepts a rule carrying both `domain` and `args` (or both `allowlist` and `blocklist`), while `_matches` ([permissions.py:1221-1236](../../agentao/permissions.py)) short-circuits on `domain` (ignoring `args`) and applies the same `action` if either domain list matches. Tightening `validate_permission_rules` is a separate permission-engine topic and intentionally kept out of this PR.
