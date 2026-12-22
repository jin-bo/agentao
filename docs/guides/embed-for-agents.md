# Embedding Agentao — Guide for Coding Agents

**Audience:** a coding agent (Claude Code, Codex, Cursor, …) tasked with
embedding the Agentao runtime into *another* project. You are reading
this because someone asked you to "add Agentao" / "embed the agent" /
"drive Agentao from our app."

**This is a distilled playbook, not the full reference.** The
authoritative sources are linked inline; open them only when a step
below points you there.

- Full embedding reference: [developer guide Part 2 · Constructor Reference](../../developer-guide/en/part-2/2-constructor-reference.md)
- Stable host API: [`docs/reference/host-api.md`](../reference/host-api.md)
- Design / stability boundary: [`docs/design/embedded-host-contract.md`](../design/embedded-host-contract.md)
- Non-Python hosts (stdio): [developer guide 3.2 · Agentao as an ACP Server](../../developer-guide/en/part-3/2-agentao-as-server.md)
- Working examples: [`examples/`](../../examples/)

> ⚠️ This doc is for embedding Agentao **into other projects**. It is
> NOT the same as the repo's `CLAUDE.md` (which guides agents editing
> *this* repo) or `AGENTAO.md` (instructions the running agent reads).

---

## 0. First decide: do you even want in-process embedding?

Pick the surface before writing any code.

| Host situation | Use | Doc |
|---|---|---|
| Host is a **Python** process (webapp, worker, notebook, plugin) | In-process embedding (`Agentao(...)`) | this doc |
| Host is **not Python** (editor, IDE extension, Electron, non-Python sandbox) | ACP stdio server: `agentao --acp --stdio` | [`ACP.md`](acp.md) |
| You only need **non-interactive automation** (run a prompt, get exit code) | `agentao run --prompt "..."` | [`docs/reference/configuration.md`](../reference/configuration.md), `agentao/cli/run.py` |
| You want Agentao to **drive other agents** (Claude Code, Codex) as backends | ACP client | [`features/acp-client.md`](acp-client.md) |

If the answer is not "in-process Python," stop reading this file and go
to the linked doc. The rest of this guide assumes in-process embedding.

---

## 1. Then decide: factory vs. pure injection

There are exactly two supported construction paths. Do not invent a
third (no module-level singletons, no `Agentao()` with no args — that
raises `TypeError` since 0.3.0).

| You want… | Use | Reads env/disk/cwd? |
|---|---|---|
| Drop-in CLI parity — read `.env`, `~/.agentao/`, `<wd>/.agentao/` | `build_from_environment(...)` | **Yes** |
| Deterministic, side-effect-free, host owns every input (multi-tenant, containers, tests) | `Agentao(...)` (pure injection) | **No** |

**Default recommendation for embedding into a host app: pure
injection.** It is the only form that gives the host full control and
no surprise disk reads. Use the factory only for scripts/notebooks that
genuinely want to inherit local config.

### Factory skeleton

```python
from pathlib import Path
from agentao.embedding import build_from_environment

with build_from_environment(working_directory=Path("/srv/myapp/run-1")) as agent:
    reply = agent.chat("Summarize today's logs.")
```

### Pure-injection skeleton (copy this for host integration)

```python
from pathlib import Path
from agentao import Agentao
from agentao.llm import LLMClient
from agentao.transport import NullTransport

with Agentao(
    working_directory=Path("/srv/myapp/run-1"),   # REQUIRED, frozen at construction
    llm_client=LLMClient(
        api_key="sk-...",
        base_url="https://api.openai.com/v1",
        model="gpt-5.4",
    ),
    transport=NullTransport(),
) as agent:                                       # ALWAYS close: `with` does it
    reply = agent.chat("Summarize today's logs.")
```

An agent that outlives one block (a per-session cache) is closed with
`agent.close()` (`await agent.aclose()` in async code) when it is evicted,
after its turn has ended, or in a `try/finally`.

Required args (pure injection):

- `working_directory` — absolute path; frozen at construction. A later
  `os.chdir` in the host has no effect.
- `llm_client` **or** the trio `api_key` + `base_url` + `model`.
  Missing both → `ValueError`.

Everything else has a default. Two of them decide what the agent may do
without asking, so read this before you ship the skeleton:

> **Headless, "ask" means "allow".** `NullTransport` — the default when
> you pass no `transport=`, and what the skeleton passes — answers yes to
> every confirmation except one the MCP Skills gate raises. So every call
> the permission layer would *ask* about runs: shell commands outside the
> read-only allowlist, `web_fetch` to an unlisted domain, `web_search`,
> writes into `.git/`, `.agentao/` or credential-shaped paths. What still
> stops a call: read-only mode, an engine `deny` rule (including the
> `workspace-write` preset's own — only when there *is* an engine), the
> hardline command floor, the MCP Skills gate, and `web_fetch`'s URL
> policy.
>
> **No engine by default.** The skeleton passes neither `permission_mode=`
> nor `permission_engine=`, so no rule is evaluated and
> `agent.set_permission_mode(...)` raises `ValueError` (§5).

For an unattended host that should refuse anything that would ask, pick a
mode and pass a transport that says no:

```python
from agentao.transport import SdkTransport

agent = Agentao(
    working_directory=Path("/srv/myapp/run-1"),
    llm_client=LLMClient(...),
    permission_mode="workspace-write",                      # builds an engine; reads no rule file
    transport=SdkTransport(confirm_tool=lambda *_: False),  # ASK → refused
)
```

The other defaults (`memory_manager`, `mcp_registry`) are in the table in
[developer guide 2.2 · Constructor Reference](../../developer-guide/en/part-2/2-constructor-reference.md) (Tier 3, and "What reads the environment" under the factory path).

> **MCP transports.** The default `mcp_registry` reads `.agentao/mcp.json` and
> speaks all three MCP transports with no embedding-side work: **stdio**,
> **Streamable HTTP** (the default for a bare `url`), and legacy **SSE**
> (`"type": "sse"`). A bare `url` defaults to Streamable HTTP — this is a
> breaking change from the old SSE default. Schema + migration note:
> [Configuration → `mcp.json`](../reference/configuration.md#5-mcpjson--mcp-server-registry).

> **Project trust.** A project's `.agentao/mcp.json`, plugins, `acp.json` and
> skills load only when the project is trusted. A bare `Agentao(...)` defaults
> to `project_trust="untrusted"` (it logs what it skipped);
> `build_from_environment()` defaults to `"record"`, the user's saved decision.
> Pass `project_trust="trusted"` for a workdir you control. Your injected
> `mcp_registry=` / `skill_manager=` are not gated.
> [Configuration §12](../reference/configuration.md#12-project-trust--trusted_projectsjson).

Need a request param the closed build does not expose — `reasoning_effort`,
`top_p`, `seed`, `response_format`, a provider-specific field? Pass the
**keyword-only** `extra_body=` (forwarded verbatim to the SDK's
`.create(extra_body=...)`; mutually exclusive with `llm_client=`, so a host
with its own client passes it to that `LLMClient(...)` instead):

```python
agent = Agentao(
    working_directory=Path("/srv/myapp/run-1"),
    api_key="sk-...", base_url="https://api.openai.com/v1", model="gpt-5.4",
    extra_body={"reasoning_effort": "high"},   # keyword-only; sub-agents inherit it
)
```

The endpoint is assumed to speak OpenAI Chat Completions. For Anthropic's own
API pass the **keyword-only** `api_format="anthropic-messages"` with
`base_url="https://api.anthropic.com"` (the API root, no `/v1`) — named, never
inferred from the URL or the model, inherited by sub-agents, and mutually
exclusive with `llm_client=` like the rest of the raw config. `extra_body` keys
are per-protocol: on that wire it is `{"output_config": {"effort": "high"}}`, and
`reasoning_effort` is rejected. Runnable, with an offline smoke over the real
SDK: [`examples/anthropic-wire/`](../../examples/anthropic-wire/).

---

## 2. Async hosts

If the host already runs an event loop (FastAPI, aiohttp, a bot, an IDE
plugin), use `arun()` — never call the sync `chat()` on the loop thread.

```python
async def handle(req):
    async with build_from_environment(working_directory=Path(req.workdir)) as agent:
        return await agent.arun(req.prompt)
```

`async with` closes with `await agent.aclose()`, which runs `close()` on a
worker thread so the loop is not blocked. End the agent's turns first:
closing does not wait for or cancel one in progress.

`arun()` runs the sync loop in a worker thread. To cancel, pass a
`CancellationToken` into the call and trip it from elsewhere; the
worker checks it at every tool boundary and LLM chunk. Cancelling the
awaiting `asyncio` task (timeout / client disconnect) also forwards.

The worker comes from agentao's own pool (`agentao-arun-*`), not the loop's
default executor — a turn would otherwise hold a default-executor worker
while blocking on a tool coroutine on your loop, starving anything else
that needs one (`loop.getaddrinfo`, and so every `httpx.AsyncClient`
hostname connect). So `loop.set_default_executor(...)` does not size
agentao's turn concurrency.

```python
from agentao.host import CancellationToken

token = CancellationToken()
task = asyncio.create_task(agent.arun(req.prompt, cancellation_token=token))
# elsewhere: token.cancel("client-disconnect")
```

### Images (`images=`)

Both `chat()` and `arun()` take
`images=[{"data": <base64>, "mimeType": "image/*", "_source": <path-or-url>}]`
(0.4.8+). `data`/`mimeType` are required non-empty strings (`ValueError`
otherwise); `_source` is optional. The engine enforces **no** size/count
caps — cap untrusted input in the host (the CLI/ACP boundaries use
`agentao.media_limits`: 20 MB/image, 16/turn).

Degradation convention: if the model rejects image input, the turn retries
once with the user message rewritten to plain text, each image becoming a
tag appended at the end — `<attachment uri="..." mimetype="..."/>` (`uri` =
`_source`, else `inline-image-N`). Expect this rewrite if you inspect or
persist `agent.messages`. Since 0.5.12, an image the *provider* refuses
(400/413/422 mentioning an image) gets every image part in history replaced
with a text note and ends the turn with an error; both rewrites emit
`IMAGES_REMOVED`. Full contract: `developer-guide/en/appendix/a-api-reference.md`, "Image input and vision degradation".

---

## 3. The import rules (get these wrong and you couple to internals)

These are the lines most likely to drift. Follow them exactly.

✅ **DO import from these stable surfaces:**

```python
from agentao import Agentao
from agentao.embedding import build_from_environment
from agentao.llm import LLMClient
from agentao.transport import NullTransport, SdkTransport   # SdkTransport(confirm_tool=...): §1, §5
from agentao.host import (                      # observability contract
    ActivePermissions, HostEvent,
    ToolLifecycleEvent, SubagentLifecycleEvent, PermissionDecisionEvent,
    CancellationToken,                          # cancellation_token= for chat()/arun()/astream()
    TextDelta, TurnOutcome,                     # astream() items; TurnOutcome = agent.last_turn
)
from agentao.host.protocols import (            # capability injection
    FileSystem, ShellExecutor, MemoryStore, MCPRegistry,
)
```

The block above is what a typical integration needs. `agentao.host`
has more names, all equally stable; reach for them only when the task
does:

- **A host tool:** `Tool` (sync) or `AsyncToolBase` (async), from
  `agentao.host`; subclass one and pass an instance in the
  `extra_tools=[...]` list.
  `RegistrableTool` is only for annotations (e.g. that list).
- **A second `agent.events()` iterator** on the same filter can raise
  `StreamSubscribeError` (exact rule: `docs/reference/host-api.md` →
  *Event subscription semantics*); for several consumers, fan out with
  `agent.add_host_event_observer`.
- **Sub-agent cost:** `SubagentUsage` is the type of a terminal
  `SubagentLifecycleEvent.usage`; import it only to annotate.
- **Reference only, not for integration code:** `EventStream` (the
  runtime builds it and keeps it private; use `agent.events()` or
  `agent.add_host_event_observer()`), `RFC3339UTCString`, and
  the two `export_host_*_json_schema` helpers. See
  `docs/reference/host-api.md` → *Public exports*.

❌ **DO NOT import these from a host** (internal; may move any release):

- `agentao.capabilities.*` for the *protocol types* — import the
  Protocols from `agentao.host.protocols`. (The reference *impls* like
  `LocalFileSystem` do live in `agentao.capabilities` and are fine to
  use as defaults to wrap.)
- `agentao.transport.AgentEvent`, `Transport.emit(...)` — internal
  event shape; use `agent.events()` instead.
- `agentao.runtime.*`, `agentao.host.projection.*` — runtime-private.

⚠️ **Rename trail (don't use the old names):**

- `agentao.harness` → **`agentao.host`**. The alias warned from 0.4.2 and
  was **removed in 0.5.0** — `import agentao.harness` fails. Import from
  `agentao.host`.
- `Agentao(confirmation_callback=..., step_callback=..., …)` — the eight
  legacy callback kwargs were **removed in 0.5.0** (`TypeError`). Pass
  `transport=`; and pass everything after `max_tokens` by keyword, since
  only the first five parameters are positional.
- `agentao.session` → **`agentao.embedding.sessions`**, removed in 0.5.0.
  `project_root` is required there — `None` no longer means the cwd.
- `allow_all_tools` flag is **gone**. Use permission modes / the
  permission engine instead (see §5).

---

## 4. Capability injection (redirect IO without subclassing)

To route filesystem / shell / memory / MCP through your own backend
(Docker exec, remote sandbox, audit proxy, Postgres, …), pass a
duck-typed object matching the Protocol. No inheritance — PEP 544.

```python
from agentao.host.protocols import FileSystem      # the contract
from agentao.capabilities import LocalFileSystem    # default impl to wrap

class AuditedFileSystem:                            # duck-types FileSystem
    def __init__(self, inner): self.inner = inner
    def read_bytes(self, p): log("read", p); return self.inner.read_bytes(p)
    # ... implement the remaining methods, each delegating to self.inner

agent = build_from_environment(
    working_directory=workdir,
    filesystem=AuditedFileSystem(LocalFileSystem()),
    shell=my_remote_shell_executor,
)
```

The four protocols: `FileSystem`, `ShellExecutor`, `MemoryStore`,
`MCPRegistry`. Full method signatures: `agentao/host/protocols.py` and
[developer guide 2.2, Tier 3](../../developer-guide/en/part-2/2-constructor-reference.md).

### 4.1 Path-domain write boundary (declare some subpaths read-only)

A common host need: the agent's `working_directory` is writable, but
some subpaths must be **deterministically read-only** (e.g. `raw/`,
config files). A `FileSystem` wrapper enforces that on the same
`filesystem=` injection point — no tool code changes. This is the
`PolicyFileSystem` interim recipe; the full version + rationale is in
[`docs/design/host-fs-policy.md`](../design/host-fs-policy.md).

```python
from pathlib import Path
# wrap any FileSystem impl (LocalFileSystem, your AuditedFileSystem, …)

def _effective_target(raw: str) -> Path:
    p = Path(raw).expanduser()
    if not p.is_absolute():                 # FileSystem is absolute-only (see below)
        raise PermissionError(f"non-absolute path reached FS: {raw}")
    t = p.parent.resolve(strict=False) / p.name      # parent chain (..-safe)
    if t.is_symlink():                               # open() follows a leaf symlink
        t = t.resolve(strict=False)
    return t

def _under(root: Path, target: Path) -> bool:
    root = root.resolve()
    return target == root or root in target.parents

class PolicyFileSystem:                     # duck-types FileSystem
    def __init__(self, inner, working_directory: Path, immutable=()):
        self._fs = inner
        self._wd = working_directory.resolve()        # cwd is implicitly writable
        self._immutable = tuple(Path(m).resolve() for m in immutable)
    def write_text(self, path, data, *, append=False):
        t = _effective_target(str(path))
        if not _under(self._wd, t):
            raise PermissionError(f"outside working_directory: {t}")
        if any(_under(m, t) for m in self._immutable):   # immutable wins, leaf-safe
            raise PermissionError(f"immutable: {t}")
        return self._fs.write_text(path, data, append=append)
    def __getattr__(self, name): return getattr(self._fs, name)   # reads pass through

from agentao.capabilities import LocalFileSystem
agent = build_from_environment(
    working_directory=kb,
    filesystem=PolicyFileSystem(LocalFileSystem(), kb,
                                immutable=[kb / "raw", kb / "AGENTAO.md"]),
)
```

**Constraints you must respect (each one is a real footgun):**

- **Restrict only, never expand.** Built-in `write_file` / `replace` run
  a single-root `PathPolicy` check *before* the capability
  (`file_ops.py:197,368`), so the wrapper sits downstream. It can carve
  **read-only subpaths out of cwd** (works, zero change), but it
  **cannot** authorize writes to roots *outside* cwd — those are rejected
  upstream. Multi-root-outside-cwd needs a host `extra_tool` or an
  agentao change (see the design doc).
- **Absolute paths only.** The `FileSystem` protocol accepts absolute
  paths; relative resolution is the *tool's* job (`Tool._resolve_path`).
  Built-ins already hand `write_text` an absolute path. A custom
  `extra_tool` must call `self._resolve_path(file_path)` *before*
  `self.filesystem.write_text(...)` — the `is_absolute()` guard turns a
  miss into a loud refusal instead of a silent process-cwd write.
- **Replace existing files atomically.** `write_text` must not leave a
  truncated file if the process dies mid-write — agentao runs inside a
  host it does not control, so that window has to be closed. A
  delegating wrapper inherits this from `LocalFileSystem`, which stages
  a sibling temp file (`.{name}.*.tmp`, visible to audit/watcher
  wrappers) and `os.replace`s it. A from-scratch implementation owes the
  same guarantee: a reader must see either the old content or the new
  one, never a torn file. `append=True` and not-yet-existing targets are
  exempt — neither can destroy existing content.
- **Test the leaf-dereferenced target, not the literal path.** A symlink
  `scratch/link → raw/secret` must be denied; resolving the leaf
  (`_effective_target`) is what makes "immutable wins" hold. Do **not**
  reuse `PathPolicy.contain_file` per root as a membership test — it
  short-circuits on the parent and is fail-open for this case.
- **Hot-swap by mutating the instance, not replacing it.** Tools capture
  `agent.filesystem` at registration, so reassigning it is invisible;
  mutate a field on the live wrapper instead.

Status: proposal-stage / demand-gated. Covers the within-cwd read-only
facet today; shell writes are out of scope (shell uses the `ShellExecutor`
capability, not `FileSystem`).

---

## 5. Permissions (do not bypass — gate instead)

Every tool call is decided in order: read-only mode first, then the
engine's rules (`allow` / `deny` are final), then — for an engine `ask` or
no match — the tool's own `requires_confirmation`, and an ask goes to
`transport.confirm_tool`. **Your transport answers every ask.**
`NullTransport` answers yes (§1), so a headless host that wants asks
refused passes `SdkTransport(confirm_tool=lambda *_: False)`. From a host
you set the posture; you do not disable the engine.

- Modes are strings: `"read-only"`, `"workspace-write"`, `"full-access"`,
  `"plan"` — the vocabulary of `ActivePermissions.mode`. **Modes live on the
  engine, so they need one.** `build_from_environment` always builds one
  (starting in `workspace-write` unless `permission_mode=` says otherwise). A
  bare `Agentao(...)` — the §1 skeleton — has none: no rule is evaluated,
  and `set_permission_mode` raises `ValueError`. Get one with
  `Agentao(permission_mode="workspace-write")` — `"read-only"` and
  `"full-access"` work too, `"plan"` is refused — which builds
  `PermissionEngine(project_root=working_directory, rules=[])`, reads no
  rule file, and starts the agent in that mode without emitting an event.
  Or pass your own `permission_engine=` when you need `rules=` — not both,
  which raises `ValueError`. (`build_from_environment(permission_mode=)`
  applies the mode to the engine it loads from the permission files, so the
  user's rules stay.) Switch with
  `agent.set_permission_mode("read-only")` — **not**
  `agent.permission_engine.set_mode(...)`, which is half the switch:
  read-only has two (the engine's preset and `ToolRunner.readonly_mode`),
  and the engine holds no transport, so a bare `set_mode` also emits
  neither `READONLY_MODE_CHANGED` nor `PERMISSION_MODE_CHANGED` and a
  replay file ends up with the denials and no record of the switch.
  `set_permission_mode` moves both, emits both (`cause="host"`), and
  returns the previously active mode — **as the internal `PermissionMode`
  enum**, not a string (`.value` gives the string).
- **`read-only` is not a rule set — it is a gate, and it covers your tools
  too.** Its preset rule list is empty; enforcement is
  `ToolRunner.readonly_active()`, which denies **every** tool whose
  `is_read_only` is `False` *before* the engine is consulted, so a `rules=`
  `allow`, a custom engine's `decide_detail`, and an ASK your transport
  would approve cannot reach one. It applies whether the mode came from
  `set_mode` alone (embedded host, ACP `session/set_mode`, a sub-agent's
  engine snapshot) or from `ToolRunner.set_readonly_mode` as well. So a host
  that wants "no writes, no shell, but my own business tools still run"
  should use `workspace-write` plus `deny` rules for `write_file`,
  `replace` and `run_shell_command` — user rules are
  evaluated ahead of that preset — rather than `read-only`. Declare
  `is_read_only = True` only on a tool with no effect outside the session.
  Only a real `True` counts (since 0.6.1): forget `@property` and the tool
  is denied, as is one whose property raises.
  (`examples/ticket-automation` and `examples/saas-assistant` are the two
  worked versions.)
- Rules come from `~/.agentao/permissions.json` (user scope only — a
  project-scope file is ignored with a warning, because a checked-in
  `{"tool": "*", "action": "allow"}` would defeat the user's policy on
  the first match). The engine does no file I/O when it is given
  `rules=` (which is what `permission_mode=` does); built with `rules=None`
  it calls `agentao.embedding.permission_loader.load_permission_rules()`,
  which reads them.
- **That loader fails closed.** A policy file that exists but cannot be
  honored — unreadable, not valid UTF-8, malformed JSON, or carrying a
  rule that fails validation — raises `PermissionConfigError` instead of
  degrading to an empty rule list. Let it propagate when constructing a
  session; catch it only in a diagnostics path that must still finish.
- **Rules you pass yourself are validated too.** `PermissionEngine(rules=...)`
  and `add_run_rules()` raise `PermissionRuleError` on an unknown field or
  a wrong type. The legal key set is closed: `tool`, `args`, `domain`,
  `action` — and `tool` / `action` must be present, since the engine's
  fallbacks (`"*"` / `"ask"`) rewrite an incomplete rule rather than
  refuse it. Pass `{"tool": "*"}` for a deliberate wildcard. Before this
  existed, a `pattern`-for-`args` typo silently dropped the rule's
  condition and widened it to the whole tool.
- Inspect what *will* apply: `agent.active_permissions()` →
  `{mode, rules, loaded_sources}` (JSON-safe snapshot). With no engine it
  reports `mode="workspace-write"`, empty `rules` and
  `loaded_sources=["default:no-engine"]`: that label means **no rule is
  evaluated**, not that the `workspace-write` preset applies.
- Layering host policy? Tag provenance with
  `agent.permission_engine.add_loaded_source("injected:<name>")`.

For untrusted prompts / multi-tenant, also wire `sandbox_policy`
(see §7).

---

## 6. Observability (watch the agent without touching internals)

Stream lifecycle events with the async iterator `agent.events()`:

```python
async for ev in agent.events():                 # session_id=None → all sessions
    if isinstance(ev, ToolLifecycleEvent):
        print(ev.tool_name, ev.phase, ev.outcome)
    elif isinstance(ev, PermissionDecisionEvent):
        print("perm", ev.tool_name, ev.outcome, ev.matched_rule)
    elif isinstance(ev, SubagentLifecycleEvent):
        print("subagent", ev.child_session_id, ev.phase)
```

Delivery contract (full version in [`api/host.md`](../reference/host-api.md)):

- Same-session ordering guaranteed; cross-session global ordering not.
- Within a `tool_call_id`: `PermissionDecisionEvent` precedes
  `ToolLifecycleEvent(phase="started")`.
- **No replay** — events before your first subscription are dropped.
- Host-pulled backpressure (bounded queue; producer blocks, never grows
  unbounded). One async-iterator consumer per `session_id` filter (MVP);
  for several consumers, use `agent.add_host_event_observer`.

For streaming assistant text, use `agent.astream(prompt)` (stable). It
yields `TextDelta` items, then the turn's `TurnOutcome`, and it must be
closed when you leave early:

```python
from contextlib import aclosing
from agentao.host import TextDelta

async with aclosing(agent.astream(prompt)) as stream:
    async for item in stream:
        if isinstance(item, TextDelta):
            send(item.text)               # display only
        else:
            outcome = item                # TurnOutcome, the last item
```

- Show the deltas; store `outcome.text`, checked with `outcome.is_answer`.
  Joined deltas are not the answer: narration before a tool call streams
  too, and a placeholder or error text never streams.
- After a `break` without `aclosing`, the turn is not closed until the generator is garbage-collected or the event loop shuts down; once its queue is full it waits there, still holding the agent. Closing the
  stream, or cancelling its task, cancels the turn.
- Never replace `agent.transport` per request to capture text: the tool
  runner keeps its own reference, so tool events and confirmations still
  go to the old one, and replay loses its adapter. `astream()` subscribes
  instead, and raises `TypeError` for a transport that cannot.

Reasoning text and raw tool I/O are still only on the internal
`Transport` — accept that it may change between releases.

### 6.1 `chat()` returning a string is not proof the model answered

`chat()` / `arun()` hand back a `str`. On a turn where the model
produced nothing, that string is the placeholder `[No response]` (or
`[No text response]` for reasoning-without-answer); when the harness
halts a turn that will not converge — tool calls repeatedly cut off at
the token limit, or the same call looping — it is a canned abort
string; and when the LLM call itself fails, it is a `[LLM API error: …]`
notice. **All of these arrive as an ordinary return value.** A host that
logs, stores, or returns the reply to a user will serve them as if the
model had answered.

Read `agent.last_turn` — the structured companion to the string return —
before treating the reply as the model's:

```python
from agentao.host import TurnOutcome  # for the type hint; optional

reply = agent.chat(prompt)
outcome: TurnOutcome = agent.last_turn
if not outcome.is_answer:
    ...  # do not present `reply` as the model's answer;
         # outcome.incomplete_reason says why (or outcome.status
         # for a cancelled / errored turn)
```

`agent.last_turn` mirrors the `TURN_END` payload — `text`, `status`,
`incomplete_reason` (a single closed vocabulary: `no_output` /
`reasoning_only` / `length_truncated` / `doom_loop` / `max_iterations` /
`hook_stop` / `llm_error`, or
`None` for a real answer), `tool_count`, `error`, `finish_reason_missing`
— as a synchronous read-after, no subscription required.
`outcome.is_answer` is the one check that folds all of it together:
`True` only when the turn ended `"ok"` with nothing classifying it
incomplete.

`finish_reason_missing` is deliberately outside that fold. It is `True`
when at least one LLM call in the turn ended without the provider saying
*why* generation stopped, so agentao's `"stop"` fallback is what claims
the answer is complete. It does not affect `is_answer`, because a server
that omits the field omits it on every call and every turn would
otherwise become a failure. Write `outcome.is_answer and not
outcome.finish_reason_missing` if you want the strict reading.

This is a pull surface: it answers "how did the turn I just awaited
end?". With `astream()` the same `TurnOutcome` is the stream's last item,
and it is bound to that call even when several callers share the agent.
If instead you need the outcome *pushed* to an async observer
that does not drive the turn, that is not projected onto the stable
event contract yet — see the known gap in
[`host-api.md`](../reference/host-api.md#known-gaps-neither-channel-covers-these-today).

---

## 7. Opt-in subsystems

Default `None` on bare construction; the factory wires them from disk
unless overridden. Enable deliberately:

| Subsystem | Enable when | Reads |
|---|---|---|
| `sandbox_policy` | untrusted prompts, multi-tenant, CI eval | `~/.agentao/sandbox.json` (a `<wd>/.agentao/sandbox.json` is ignored) |
| `replay_config` | reproducing flake, A/B prompt diffs (records only when the config is enabled and you call `agent.start_replay()`); pass `None` to the factory to disable it | `~/.agentao/project_settings.json`, this project's `replay` (a `<wd>/.agentao/settings.json` is never read) |
| `bg_store` | background sub-agents in a long-lived host (not one-shot: workers die at exit); continuing after one finishes is the host's job | `<wd>/.agentao/background_tasks.json` |
| `enable_builtin_agents=True` | want `codebase-investigator` / `generalist` delegation tools | `~/.agentao/project_settings.json`, this project's `agents.enable_builtin` |
| `relay_subagent_events=True` (0.5.17) | a host that shows a sub-agent's own tool calls and permission decisions from `agent.events()` (they arrive in the run's `child_session_id`; subscribe with `session_id=None`) | nothing; constructor only |

---

## 7b. Long-running goals / continuation — your job, not the harness's

If your host needs "keep working until the task is done" (a long-task **goal**
with a budget), build it as a **host-owned loop** — the harness ships no goal
feature, and shouldn't. You already have every primitive:

- **drive a turn** — `agent.chat(msg)` / `await agent.arun(...)`;
- **inject per-turn context** — the message you pass each turn (objective first,
  a "keep going / wrap up" continuation after);
- **inject a tool** — `agent.add_tool(tool)` before the loop, `remove_tool(name)`
  in `finally`, so the agent can signal *complete* / *blocked*.

Time/turn budgets are pure host bookkeeping (wall-clock between `chat()` calls; a
counter). Token budgets are **out of scope** — no usage primitive is owed.

```python
agent.add_tool(update_goal_tool, replace=True)
try:
    while goal["status"] == "active":
        if over_budget(goal):                 # one wrap-up turn, then stop
            goal["status"] = "limit_reached"; agent.chat(wrap_up); break
        agent.chat(objective if goal["turns"] == 0 else continuation)
        goal["turns"] += 1
        if goal["status"] in ("complete", "blocked"): break
finally:
    agent.remove_tool("update_goal")
```

Do **not** build this on the plugin `Stop` / `force_continue` path (hard-capped
at 3, injects a visible message) — that's for one extra nudge inside a single
turn, not sustained pursuit. Full pattern + invariants:
[developer-guide 4.8 Orchestration Continuation](../../developer-guide/en/part-4/8-orchestration-continuation.md).
Agentao's own CLI `/goal` is the worked reference
([CLI 13 · Long-task goals](../../developer-guide/en/cli/13-goal.md), `agentao/cli/input_loop.py::run_goal_continuation`).

---

## 8. Logging — silence it from the host

By default `Agentao(...)` writes `<wd>/agentao.log` and raises the
`"agentao"` package logger to DEBUG. To stop both, inject a logger:

```python
import logging
quiet = logging.getLogger("myhost.agentao")
quiet.addHandler(logging.NullHandler())
quiet.propagate = False
agent = Agentao(api_key=..., base_url=..., model=...,
                working_directory=workdir, logger=quiet)
```

⚠️ Passing only `log_file=None` skips the file but **still** elevates
the package logger to DEBUG. To leave the host's logging untouched you
must pass `logger=`. ([developer guide 6.6 · Observability](../../developer-guide/en/part-6/6-observability.md), "Take over Agentao's logger")

---

## 9. Integration checklist (run through this before you call it done)

- [ ] Picked the right surface (§0) — in-process Python, else go to ACP/run.
- [ ] Construction uses `build_from_environment` **or** pure `Agentao(...)`; no no-arg `Agentao()`.
- [ ] `working_directory` is an explicit absolute path.
- [ ] LLM creds supplied (`llm_client` or `api_key`+`base_url`+`model`).
- [ ] Every code path closes the agent: `with` / `async with`, or `agent.close()` / `await agent.aclose()` in `try/finally`.
- [ ] Async host uses `arun()`, not `chat()` on the loop thread.
- [ ] A turn that produced no answer is not presented as one (§6.1) — the reply string alone does not tell you.
- [ ] If the host forwards images: `data`/`mimeType` validated, size/count capped host-side, and consumers of `agent.messages` tolerate the `<attachment …/>` degradation rewrite (§2).
- [ ] Imports come from the §3 list (plus `agentao.permissions` only if you build your own `PermissionEngine`) — no `agentao.runtime.*` / `AgentEvent` / `agentao.harness`.
- [ ] Permission posture set explicitly: an engine exists (`permission_mode=` built one, `permission_engine=` was passed, or the factory built one), and the transport answers asks the way you intend — `NullTransport` approves every ask (§1). Untrusted input → `sandbox_policy`.
- [ ] Secrets come from the host (env/secret manager), not hard-coded.
- [ ] Logging handled (`logger=` if the host owns logging).
- [ ] Pin/declare dependency on a compatible Agentao version; note `pydantic>=2` is required.

---

## 10. Verify

Minimal smoke test the integration should pass:

```python
with Agentao(working_directory=Path("/tmp/agentao-smoke"),
             api_key=..., base_url=..., model=..., transport=NullTransport()) as agent:
    out = agent.chat("Reply with the single word: ok")
    assert "ok" in out.lower()     # also rejects the §6.1 placeholders
```

Assert on *content*, not truthiness. `assert out` or `assert len(out)`
would pass on the `[No response]` placeholder — the string is
non-empty, it just isn't an answer (§6.1). Matching expected content is
what makes this smoke test able to fail.

For the host-facing API and event contract specifics, the canonical
reference is [`docs/reference/host-api.md`](../reference/host-api.md); for everything not
covered here, [developer guide Part 2](../../developer-guide/en/part-2/2-constructor-reference.md) and [4.7 · Host Contract](../../developer-guide/en/part-4/7-host-contract.md).
