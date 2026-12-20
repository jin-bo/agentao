"""Phase 3 of the tool execution pipeline: run a batch of single-tool calls,
in parallel when every tool is read-only, else one at a time in order.

Owns: per-tool-instance locks, sandbox profile injection, output_callback
wiring, exception classification (TaskComplete, SandboxMisconfiguredError,
generic), TOOL_START / TOOL_COMPLETE event emission, and plugin hook
lifecycle (pre / post / post-failure).

The executor itself is stateless w.r.t. plugin hook configuration —
``hook_rules``, ``hook_cwd``, ``hook_session_id`` are passed into
``execute_batch`` by the runner. This keeps mutable per-session state on
the runner (where the cli/agent already manages it) and lets the executor
be reused across batches.

Hook empty-rules guards live inside the dispatch helpers (``_dispatch_*``)
so the hot ``_execute_one`` path is free of ``if rules:`` noise.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextvars
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, TYPE_CHECKING, Tuple

from .._tool_image import _ToolImage
from ..agents import TaskComplete
from ..cancellation import (
    AgentCancelledError,
    bind_cancellation_token,
    cancelled_result_header,
)
from ..permissions_hardline import REASON_HARDLINE
from ..sandbox import SandboxMisconfiguredError, SandboxPolicy
from ..tools.base import AsyncToolBase
from ..transport import AgentEvent, EventType
from ..transport.confirmation import APPROVAL_UNAVAILABLE
from . import identity as _identity
from .tool_planning import (
    ToolCallDecision,
    ToolCallPlan,
    is_foreground_subagent_call,
    is_pre_tool_hook_reason,
    pre_tool_hook_detail,
)

if TYPE_CHECKING:  # pragma: no cover - import-time only
    from ..host.projection import HostToolEmitter


# Bounded ack timeout for AsyncTool cancellation. Long enough for typical
# async cleanup (closing client sessions, rolling back transactions);
# short enough that a stalled host loop cannot hang the worker thread
# indefinitely. Module-level so tests can monkeypatch.
_ASYNC_CANCEL_ACK_TIMEOUT_S = 5.0


# Reason string set on ``CancellationToken`` when ``Agentao.arun()`` forwards
# an ``asyncio.CancelledError``, and the fallback emitted by the dispatcher
# when the token has no reason of its own. Shared so the agent surface, the
# dispatcher, and tests stay in lock-step on the single canonical value.
ASYNC_CANCEL_REASON = "async-cancel"


# Close appended to every deny/cancel result whose block is *unconditional* —
# the model must not reach the same outcome by any route. One constant because
# the sentence had drifted into three verbatim copies in one function, and the
# read-only branch had been missed entirely.
#
# The PreToolUse-hook branch deliberately does NOT use it. A hook reason is
# allowed to be a redirect ("npm is banned here, use pnpm"), and the negation
# in "do not ... or use a different tool" distributes over the list — it would
# forbid exactly the alternative the reason just recommended.
_DO_NOT_RETRY_CLOSE = (
    "Do not retry this call, rephrase its arguments, "
    "or use a different tool to achieve the same outcome."
)

# Added to the read-only block of an MCP tool whose server marks it read-only
# but is not trusted. Fixed text: nothing server-authored goes in it. It
# names trust's cost too, so a model relaying it does not present trust as
# a free fix.
_UNTRUSTED_READ_ONLY_MARK = (
    "Its MCP server marks it read-only, but that mark counts only for a "
    'server with "trust": true in mcp.json, and trust also lets that '
    "server's tools not marked destructive run without confirmation. "
)

def _deny_applies_to_arguments(detail: Any) -> bool:
    """Whether a permission DENY depends on this call's arguments (#745).

    A model told "'run_shell_command' is not permitted" read it as a ban on
    the whole tool and stopped using commands the rules allow (8 of 10 runs
    in the #745 eval). A hardline refusal always matches arguments; a rule
    does when it has a non-empty ``args`` or ``domain``. Anything else, or no
    detail, keeps the tool-wide wording. Only this yes/no reaches the model,
    never the rule: a preset or user rule is a regex the model cannot use,
    and showing it would expose the rules to probing.
    """
    if detail is None:
        return False
    reason = getattr(detail, "reason", None)
    if isinstance(reason, str) and reason.startswith(f"{REASON_HARDLINE}:"):
        return True
    rule = getattr(detail, "matched_rule", None)
    if not isinstance(rule, dict):
        return False
    return bool(rule.get("args")) or bool(rule.get("domain"))


# Close for a call that needed approval when no one could give it (#565). It
# bars the same call and leaves the model the tools the rules already allow.
_APPROVAL_UNAVAILABLE_CLOSE = (
    "Do not retry this call. You may use an alternative permitted by the "
    "current permission rules."
)

# Hook-branch closes. These bar only the identical re-issue and defer to the
# hook for what to do instead. Both are placed *before* the reason so they
# survive ``context_manager._clip_tool_result``'s head cut when a compaction
# summary is built — the reason is attacker-influenced text of unbounded length
# and would otherwise push the instruction past it. (That cut was 200 chars
# when this was written and is now content-tiered and larger, which shortens
# the odds but does not remove them: the ordering is still the only thing
# guaranteeing the instruction survives.)
_HOOK_DENY_CLOSE_WITH_REASON = (
    "Do not re-issue this call unchanged; if the hook's reason below names an "
    "alternative, follow it."
)
_HOOK_DENY_CLOSE_NO_REASON = (
    "Do not re-issue this call unchanged; use a different tool or approach to "
    "achieve the same outcome."
)


def _hook_stop_of(result: Any) -> Optional[str]:
    """The stop a lifecycle result carries — **only when it is a string**.

    Duck-typing matters here: a test that stubs ``PluginHookDispatcher`` with a
    ``Mock`` gets a truthy ``stop_reason`` for free, and a truthy value at this
    seam ends the turn. Reading the field's declared type rather than its
    truthiness keeps a stub from silently rewriting control flow.
    """
    stop = getattr(result, "stop_reason", None)
    return stop if isinstance(stop, str) else None


def _hook_contexts_of(result: Any) -> List[str]:
    contexts = getattr(result, "model_contexts", None)
    if not isinstance(contexts, list):
        return []
    return [c for c in contexts if isinstance(c, str)]


def _hook_notices_of(result: Any) -> List[str]:
    """The user-bound channel — ``systemMessage`` and the one-shot field
    diagnostics. Same duck-typing discipline as :func:`_hook_stop_of`."""
    notices = getattr(result, "user_notices", None)
    if not isinstance(notices, list):
        return []
    return [n for n in notices if isinstance(n, str)]


@dataclass
class ToolExecutionResult:
    """Outcome of a single tool invocation."""

    fn_name: str
    result: str
    status: str  # "ok" | "error" | "cancelled"
    duration_ms: int
    error: Optional[str] = None
    #: ``continue: false`` from this call's ``PostToolUse`` /
    #: ``PostToolUseFailure`` hook. The hooks fire **inside the worker**, three
    #: frames below anything that can act on a stop, so the verdict rides home
    #: on the result rather than being dropped where it was computed.
    hook_stop_reason: Optional[str] = None
    #: True when this call was ``complete_task``: the sub-agent declared itself
    #: done, and ``result`` is its answer. The chat loop ends the turn on it.
    task_complete: bool = False
    #: Hook-authored feedback for the model — exit-2 stderr and
    #: ``additionalContext``. Spliced beside the tool result by the formatter,
    #: which is where the model actually sees it.
    hook_model_contexts: List[str] = field(default_factory=list)
    #: Hook-authored notices for the **user** — ``systemMessage`` and the
    #: one-shot ignored/unknown-field diagnostics. A different reader from
    #: ``hook_model_contexts``, so a different field: the worker that computed
    #: them has no user surface, and ``ToolRunner`` emits them after the batch.
    hook_user_notices: List[str] = field(default_factory=list)
    #: The one image an opted-in MCP server's result carried
    #: (docs/design/tool-result-media.md Q8). Private: it never reaches hooks,
    #: the formatter or replay, which see ``result`` only. ``ToolRunner``
    #: hands the batch's first one (plan order) to the chat loop.
    _tool_image: Optional[_ToolImage] = None


def _runtime_image_entry(tool: Any) -> bool:
    """The tool is an ``McpTool`` whose server opted in to images.

    Checked by type, not ``hasattr``: a host tool with a method of the same
    name must not get a private path. Read from ``sys.modules``, never
    imported: if ``agentao.mcp.tool`` is not loaded no ``McpTool`` exists, and
    the first call of a built-in tool must not load the MCP SDK.
    """
    module = sys.modules.get("agentao.mcp.tool")
    McpTool = getattr(module, "McpTool", None)
    if McpTool is None or not isinstance(tool, McpTool):
        return False
    # A subclass that overrides ``execute`` keeps its override: the private
    # entry would bypass it.
    if getattr(type(tool), "execute", None) is not McpTool.execute:
        return False
    try:
        return tool._sends_images() is True
    except Exception:
        return False


@dataclass
class _AsyncToolOutcome:
    """Internal: shape returned by :meth:`ToolExecutor._run_async_tool`.

    Exactly one field is meaningful per call:

    - ``result_text`` carries the success string (``cancel_result`` is
      None) — propagates back into the existing success/error tail of
      ``_execute_one``.
    - ``cancel_result`` carries the fully-formed cancelled
      :class:`ToolExecutionResult` (``result_text`` is unused) —
      ``TOOL_COMPLETE`` has already been emitted from inside the
      helper, so ``_execute_one`` must short-circuit the success/error
      tail to avoid double-emit.
    """

    result_text: str = ""
    cancel_result: Optional[ToolExecutionResult] = None


def _all_read_only(plans: List[ToolCallPlan], *, readonly_mode: bool = False) -> bool:
    """True only when every plan's tool says, with a real ``True``, that it is read-only.

    Fails closed: a property that raises, or answers anything but ``True``
    (a ``MagicMock``, a truthy non-bool), counts as not read-only, and one
    such plan makes the whole batch run serially. A denied or cancelled plan
    never runs its tool, so it cannot race and does not count.

    A sub-agent call (``AgentToolWrapper``) makes the batch serial too. Its
    ``is_read_only`` is ``True`` so that read-only mode can delegate (the
    child's own runner enforces read-only), but in any other mode the child
    can write files, so it would race a read in the same batch. Under
    ``readonly_mode`` the child cannot write, so the call batches like any
    other read-only tool. Only this decision changes; the permission meaning
    of ``is_read_only`` stays.

    A background launch (``run_in_background`` is ``True``) is exempt from
    that rule. The launch returning does not mean the child has finished,
    so a serial batch would not order its writes before a later read
    anyway; a read that depends on them must wait for the task to complete.
    """
    for plan in plans:
        if plan.decision in (ToolCallDecision.DENY, ToolCallDecision.CANCELLED):
            continue
        if is_foreground_subagent_call(plan.tool, plan.function_args, readonly_mode):
            return False
        try:
            if plan.tool.is_read_only is not True:
                return False
        except Exception:
            return False
    return True


class ToolExecutor:
    """Phase 3: run a batch of confirmed plans, return per-call results."""

    def __init__(
        self,
        transport,
        logger,
        sandbox_policy: Optional[SandboxPolicy] = None,
        *,
        host_tool_emitter: Optional["HostToolEmitter"] = None,
    ):
        self._transport = transport
        self._logger = logger
        self._sandbox_policy = sandbox_policy
        self._host_tool_emitter = host_tool_emitter
        # Adapter is stateless; reuse a single instance across calls.
        from ..plugins.hooks import ClaudeHookPayloadAdapter
        self._hook_adapter = ClaudeHookPayloadAdapter()

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------

    def execute_batch(
        self,
        plans: List[ToolCallPlan],
        *,
        cancellation_token=None,
        readonly_mode: bool = False,
        hook_rules: Optional[list] = None,
        hook_cwd: Optional[Path] = None,
        hook_session_id: Optional[str] = None,
    ) -> Dict[str, ToolExecutionResult]:
        """Execute a batch of plans; preserve fast-path for size 1.

        The batch runs in parallel on a thread pool (max 8 workers) only
        when every plan's tool is read-only (:func:`_all_read_only`).
        Otherwise it runs one call at a time, in the order the model
        returned them: a write and a read of the same file in one batch
        must not race (codex #52245).

        Per-tool-instance locks serialize concurrent calls to the same tool
        within a parallel batch (protects ``output_callback`` state).
        """
        # Build per-batch locks: same tool instance → same lock.
        tool_locks: Dict[int, threading.Lock] = {}
        for plan in plans:
            tid = id(plan.tool)
            if tid not in tool_locks:
                tool_locks[tid] = threading.Lock()

        results: Dict[str, ToolExecutionResult] = {}

        # Fix #6 (preserved): skip ThreadPoolExecutor overhead for the
        # common single-tool case.
        def run_one(plan: ToolCallPlan) -> Tuple[str, ToolExecutionResult]:
            return self._execute_one(
                plan,
                tool_locks,
                cancellation_token=cancellation_token,
                readonly_mode=readonly_mode,
                hook_rules=hook_rules,
                hook_cwd=hook_cwd,
                hook_session_id=hook_session_id,
            )

        if len(plans) == 1:
            call_id, info = run_one(plans[0])
            results[call_id] = info
        elif not _all_read_only(plans, readonly_mode=readonly_mode):
            # One call at a time, in plan order. Each call still gets a fresh
            # ``Context``, so a tool's ContextVar writes stay out of the
            # parent exactly as on the parallel path.
            try:
                for p in plans:
                    call_id, info = contextvars.copy_context().run(run_one, p)
                    results[call_id] = info
            except KeyboardInterrupt:
                if cancellation_token is not None:
                    cancellation_token.cancel("user-cancel")
                raise
        else:
            # Capture contextvars on the parent thread (calling it inside
            # the worker would copy the worker's empty context) and use
            # a fresh ``Context`` per submission — ``Context.run()`` can
            # be invoked at most once per Context object.
            with ThreadPoolExecutor(max_workers=8) as pool:
                try:
                    futures = {}
                    for p in plans:
                        ctx = contextvars.copy_context()
                        futures[pool.submit(ctx.run, run_one, p)] = p
                    for future in as_completed(futures):
                        call_id, info = future.result()
                        results[call_id] = info
                except KeyboardInterrupt:
                    # Cancel the turn *inside* the pool context: leaving it
                    # joins every worker, and a worker polling the token (a
                    # ``check_background_agent`` wait) would otherwise hold
                    # Ctrl+C for its whole wait. ``turn.py`` cancels too, but
                    # only after this exit returns.
                    if cancellation_token is not None:
                        cancellation_token.cancel("user-cancel")
                    raise

        return results

    # ------------------------------------------------------------------
    # Single-tool execution
    # ------------------------------------------------------------------

    def _execute_one(
        self,
        plan: ToolCallPlan,
        tool_locks: Dict[int, threading.Lock],
        *,
        cancellation_token,
        readonly_mode: bool,
        hook_rules: Optional[list],
        hook_cwd: Optional[Path],
        hook_session_id: Optional[str],
    ) -> Tuple[str, ToolExecutionResult]:
        fn = plan.function_name
        args = plan.function_args
        tool = plan.tool
        tc = plan.tool_call
        decision = plan.decision
        # ``plan.tool_call_id`` is the planner's normalized, non-empty id;
        # use it everywhere downstream so providers that omit ``tc.id``
        # still get correlated public lifecycle events.
        call_id = plan.tool_call_id
        t0 = time.monotonic()

        # ``TOOL_START`` is emitted unconditionally — before the deny/cancel
        # guards — so it always pairs with the ``TOOL_COMPLETE`` below for
        # *every* call_id. ACP (``tool_call`` → ``tool_call_update``), replay
        # (``TOOL_STARTED`` → ``TOOL_COMPLETED``), and the CLI run loop all
        # rely on that pairing; a denied call still gets ``TOOL_START`` here
        # and ``TOOL_COMPLETE`` with ``status="cancelled"`` just below. The
        # *host* ``ToolLifecycleEvent(started)`` is the start signal that does
        # NOT fire for denied calls — it's emitted only on the ALLOW path.
        self._transport.emit(AgentEvent(EventType.TOOL_START, {
            "tool": fn, "args": args, "call_id": call_id,
        }))

        if decision == ToolCallDecision.DENY:
            self._logger.info(f"Tool {fn} denied")
            detail = plan.permission_detail
            deny_reason = detail.reason if detail is not None else None
            if readonly_mode and not tool.is_read_only:
                # ``is True``: a duck-typed tool (or a MagicMock) answers any
                # attribute, and only a real McpTool says this.
                untrusted_mark = (
                    getattr(tool, "read_only_hint_ignored", False) is True
                )
                result_text = (
                    f"[Readonly mode] Tool '{fn}' is blocked — "
                    f"only read-only tools are permitted in readonly mode. "
                    + (_UNTRUSTED_READ_ONLY_MARK if untrusted_mark else "")
                    + _DO_NOT_RETRY_CLOSE
                )
                summary = "denied by permission engine"
            elif is_pre_tool_hook_reason(deny_reason):
                # Forward the hook's own explanation. It is already plumbed to
                # the *host* on ``PermissionDecisionEvent.reason``; leaving it
                # off the model-facing copy was an asymmetry, not a policy —
                # without it the model cannot tell a blanket ban from "use the
                # other tool". The reason goes last, untouched: it is the only
                # untrusted span in the message, and appending nothing after it
                # means no punctuation has to be normalized onto text whose
                # script we do not know (a Chinese reason ending in "。" was
                # getting a second, ASCII terminator).
                hook_detail = pre_tool_hook_detail(deny_reason)
                parts = [
                    f"Tool execution blocked by a PreToolUse hook: '{fn}'.",
                    _HOOK_DENY_CLOSE_WITH_REASON if hook_detail
                    else _HOOK_DENY_CLOSE_NO_REASON,
                ]
                if hook_detail:
                    parts.append(f"Hook reason: {hook_detail}")
                result_text = " ".join(parts)
                summary = "denied by pre-tool-use hook"
            elif _deny_applies_to_arguments(detail):
                result_text = (
                    f"Tool execution denied: this call to '{fn}' is not "
                    f"permitted by the current permission rules. The rule "
                    f"applies to the arguments of this call, not to all calls "
                    f"of '{fn}'. " + _DO_NOT_RETRY_CLOSE
                )
                summary = "denied by permission engine"
            else:
                result_text = (
                    f"Tool execution denied: '{fn}' is not permitted "
                    f"by the current permission rules. " + _DO_NOT_RETRY_CLOSE
                )
                summary = "denied by permission engine"
            self._emit_complete(fn, call_id, "cancelled", 0, summary)
            self._emit_host_terminal_cancelled(fn, call_id, summary=summary)
            return call_id, ToolExecutionResult(
                fn_name=fn, result=result_text, status="cancelled",
                duration_ms=0, error=summary,
            )

        if decision == ToolCallDecision.CANCELLED:
            # Says nothing about who declined: a background sub-agent refuses
            # these itself, and "the user declined" there made the model tell
            # the user they had refused something they never saw. The same
            # goes for the event and the result's ``error`` — a host reading
            # either would attribute the refusal to the user just as wrongly,
            # so one summary serves all three (as on the DENY path above).
            if plan.decline_reason == APPROVAL_UNAVAILABLE:
                # Nobody refused this call; nobody could be asked. Another
                # tool the rules already allow is a legitimate route, so this
                # close does not forbid one the way ``_DO_NOT_RETRY_CLOSE``
                # does (#565).
                summary = "approval unavailable"
                result_text = (
                    f"Tool execution declined: '{fn}' needed approval, and "
                    f"approval is unavailable in non-interactive mode, so this "
                    f"call was not executed. " + _APPROVAL_UNAVAILABLE_CLOSE
                )
            else:
                summary = "not approved"
                result_text = (
                    f"Tool execution declined: '{fn}' needed approval and was "
                    f"not approved. " + _DO_NOT_RETRY_CLOSE
                )
            self._emit_complete(fn, call_id, "cancelled", 0, summary)
            self._emit_host_terminal_cancelled(fn, call_id, summary=summary)
            return call_id, ToolExecutionResult(
                fn_name=fn, result=result_text, status="cancelled",
                duration_ms=0, error=summary,
            )

        # ALLOW path
        # Propagate cancellation token so AgentToolWrapper can pass it down
        # to nested sub-agent chat() calls.
        if cancellation_token and hasattr(tool, "_cancellation_token"):
            tool._cancellation_token = cancellation_token

        # Public ``ToolLifecycleEvent(started)`` fires after the
        # permission/cancel guards but before execution. The
        # PermissionDecisionEvent for the same tool_call_id is emitted
        # earlier by the runner so the ordering contract holds.
        host_started_at: Optional[str] = None
        if self._host_tool_emitter is not None:
            try:
                host_started_at = self._host_tool_emitter.started(
                    tool_call_id=call_id, tool_name=fn,
                )
            except Exception:
                host_started_at = None

        # Pre-execution cancellation check (e.g. Ctrl+C fired while other
        # parallel tools were executing).
        if cancellation_token and cancellation_token.is_cancelled:
            return call_id, self._cancelled_result(
                fn, call_id, t0, host_started_at, cancellation_token.reason,
            )

        # Inject macOS sandbox profile for run_shell_command when policy is
        # enabled. Private kwarg — never exposed to LLM or to plugin
        # Pre/Post hooks (which JSON-serialize tool_args). If the policy is
        # enabled but broken, resolve() raises and we fail-closed rather
        # than silently running unsandboxed.
        call_args = args
        sandbox_error: Optional[SandboxMisconfiguredError] = None
        if self._sandbox_policy is not None and fn == "run_shell_command":
            try:
                profile = self._sandbox_policy.resolve(fn, args)
            except SandboxMisconfiguredError as sbe:
                sandbox_error = sbe
            else:
                if profile is not None:
                    call_args = {**args, "_sandbox_profile": profile}
        # The text and the directory the launch uses come from the record the
        # decision froze, never from the arguments a second time. Same private-kwarg channel
        # as the sandbox profile — never exposed to the model, never serialized into a hook.
        if plan.decided is not None:
            call_args = {**call_args, "_decided": plan.decided}

        errored = False
        error_msg: Optional[str] = None
        # ``_emit_complete`` has already fired inside ``_run_async_tool``
        # when this is set; the success/error tail below must short-circuit.
        async_cancel_outcome: Optional[ToolExecutionResult] = None
        cancelled_reason: Optional[str] = None
        task_complete = False
        cancelled_output = ""
        error_type_name: Optional[str] = None
        tool_image: Optional[_ToolImage] = None
        with tool_locks[id(tool)]:
            # Under the lock, unlike the token above: two calls of one agent
            # tool in a batch carry different ids, and the wrapper reads its
            # id at the top of ``execute()``. Read on the class and compared
            # with ``True``, so a mock or a stray attribute does not count.
            takes_call_id = getattr(type(tool), "_takes_parent_tool_call_id", False) is True
            if takes_call_id:
                tool._parent_tool_call_id = call_id
            if hasattr(tool, "output_callback"):
                tool.output_callback = (
                    lambda chunk, _name=fn, _cid=call_id: self._transport.emit(
                        AgentEvent(EventType.TOOL_OUTPUT, {
                            "tool": _name, "chunk": chunk, "call_id": _cid,
                        })
                    )
                )
            try:
                if sandbox_error is not None:
                    raise sandbox_error
                if isinstance(tool, AsyncToolBase):
                    async_outcome = self._run_async_tool(
                        plan=plan,
                        call_args=call_args,
                        t0=t0,
                        cancellation_token=cancellation_token,
                    )
                    if async_outcome.cancel_result is not None:
                        async_cancel_outcome = async_outcome.cancel_result
                        # Fall through to ``finally`` for output_callback
                        # cleanup; ``_execute_one`` short-circuits below.
                    else:
                        result_text = async_outcome.result_text
                elif _runtime_image_entry(tool):
                    with bind_cancellation_token(cancellation_token):
                        result_text, tool_image = tool._execute_for_runtime(**call_args)
                    if not isinstance(tool_image, _ToolImage):
                        tool_image = None
                else:
                    with bind_cancellation_token(cancellation_token):
                        result_text = tool.execute(**call_args)
                # Where the sync and async success branches meet, inside the
                # ``try``: a ``__str__`` that raises is reported like any other
                # tool failure (``status="error"``, ``PostToolUseFailure``).
                if async_cancel_outcome is None:
                    result_text = self._as_text(fn, result_text)
            except TaskComplete as tc_exc:
                # Outside the ``try`` above, so it converts on its own. The
                # answer is the model's ``result`` argument, and nothing checks
                # that it is a string (#695).
                try:
                    result_text = self._as_text(fn, tc_exc.result)
                    task_complete = True
                except Exception as exc:
                    errored, error_msg, error_type_name, result_text = (
                        self._error_fields(fn, exc)
                    )
            except AgentCancelledError as cancel_exc:
                # A blocking call the turn's cancel reached (a shell command,
                # an MCP call): reported like the pre-execution cancel above,
                # not as a tool error. Only when it is *this turn's* cancel: a
                # tool raising one from a token of its own is a failure of that
                # tool, and labelling it "cancelled by user" would say the user
                # stopped something they never touched — that one falls through
                # to the generic error branch below.
                if cancellation_token is None or not cancellation_token.is_cancelled:
                    errored, error_msg, error_type_name, result_text = (
                        self._error_fields(fn, cancel_exc)
                    )
                else:
                    cancelled_reason = cancel_exc.reason
                    cancelled_output = getattr(cancel_exc, "partial_output", "") or ""
            except SandboxMisconfiguredError as sbe:
                errored = True
                error_msg = "sandbox misconfigured"
                error_type_name = type(sbe).__name__
                result_text = (
                    f"[Sandbox error] {sbe}\n\n"
                    f"The command was NOT executed. This is fail-closed "
                    f"behavior: running shell commands without the "
                    f"sandbox the user enabled would be worse than "
                    f"refusing to run them."
                )
            except KeyboardInterrupt:
                # Ctrl+C inside the tool. ``TOOL_START`` (and, on this path,
                # the host ``started``) already fired, so close the pair with
                # ``cancelled`` before the interrupt goes on to ``turn.py``.
                # Once only: the interrupt leaves this method, so no other
                # branch here emits for the call (codex #51556).
                # A failing emit must not replace the interrupt with another
                # exception: ``turn.py`` would then report an error, not a cancel.
                try:
                    self._cancelled_result(fn, call_id, t0, host_started_at, "user-cancel")
                except Exception:
                    self._logger.warning("Tool %s: cancel events after Ctrl+C failed", fn, exc_info=True)
                raise
            except Exception as exc:
                errored, error_msg, error_type_name, result_text = (
                    self._error_fields(fn, exc)
                )
            finally:
                if hasattr(tool, "output_callback"):
                    tool.output_callback = None
                # ``execute()`` clears it once it reads it; this covers a call
                # that never got that far (arguments its signature refuses),
                # so a later call made without the executor reports no id.
                if takes_call_id:
                    tool._parent_tool_call_id = None

        # A sync tool the turn's cancel reached mid-call: reported like the
        # pre-execution cancel, no post-tool hook.
        if cancelled_reason is not None:
            return call_id, self._cancelled_result(
                fn, call_id, t0, host_started_at, cancelled_reason,
                detail=cancelled_output,
            )

        # AsyncTool token-cancel short-circuit: TOOL_COMPLETE already
        # emitted inside _run_async_tool; bypass the success/error tail
        # (no post-tool hook, matches DENY / pre-cancel paths). The
        # public host terminal event is emitted via
        # _emit_host_terminal_cancelled below.
        if async_cancel_outcome is not None:
            self._emit_host_terminal_cancelled(
                fn, call_id,
                started_at=host_started_at,
                summary=async_cancel_outcome.error or "cancelled",
            )
            return call_id, async_cancel_outcome

        status = "error" if errored else "ok"
        duration_ms = round((time.monotonic() - t0) * 1000)
        self._emit_complete(fn, call_id, status, duration_ms, error_msg)
        if self._host_tool_emitter is not None:
            try:
                if errored:
                    # ``error_msg`` is ``str(exc)[:200]`` — exception text
                    # routinely contains argument values, file contents,
                    # or shell stdout. The public envelope already
                    # surfaces ``error_type``; raw exception text would
                    # leak through ``summary`` because the projection's
                    # ``redact_summary`` only collapses whitespace and
                    # truncates. Surface a generic terminal label so
                    # hosts get a stable, non-sensitive line.
                    self._host_tool_emitter.failed(
                        tool_call_id=call_id,
                        tool_name=fn,
                        started_at=host_started_at or _identity.utc_now_rfc3339(),
                        error_type=error_type_name,
                        summary=f"{fn} failed",
                    )
                else:
                    # Same redaction boundary: ``result_text`` is the raw
                    # tool output and may contain tokens, file contents
                    # or shell stdout. Hosts that need the full output
                    # consume the internal ``TOOL_RESULT`` transport
                    # event (with its own redaction policy); the public
                    # host summary stays a non-sensitive status line.
                    self._host_tool_emitter.completed(
                        tool_call_id=call_id,
                        tool_name=fn,
                        started_at=host_started_at or _identity.utc_now_rfc3339(),
                        summary=f"{fn} succeeded",
                    )
            except Exception:
                pass

        if errored:
            hook_stop, hook_contexts, hook_notices = self._dispatch_post_tool_failure_hook(
                fn, args, error_msg,
                rules=hook_rules, cwd=hook_cwd, session_id=hook_session_id,
                tool_use_id=call_id, duration_ms=duration_ms,
            )
        else:
            hook_stop, hook_contexts, hook_notices = self._dispatch_post_tool_hook(
                fn, args, result_text,
                rules=hook_rules, cwd=hook_cwd, session_id=hook_session_id,
                tool_use_id=call_id, duration_ms=duration_ms,
            )

        return call_id, ToolExecutionResult(
            fn_name=fn, result=result_text, status=status,
            duration_ms=duration_ms, error=error_msg,
            hook_stop_reason=hook_stop, hook_model_contexts=hook_contexts,
            hook_user_notices=hook_notices, task_complete=task_complete,
            _tool_image=None if errored else tool_image,
        )

    # ------------------------------------------------------------------
    # AsyncTool dispatch
    # ------------------------------------------------------------------

    def _run_async_tool(
        self,
        *,
        plan: ToolCallPlan,
        call_args: Dict[str, Any],
        t0: float,
        cancellation_token,
    ) -> _AsyncToolOutcome:
        """Bridge an :class:`AsyncToolBase` invocation onto the host loop.

        Two paths:

        1. ``cancellation_token.runtime_loop`` is a running loop (set by
           :meth:`Agentao.arun`): schedule the coroutine via
           :func:`asyncio.run_coroutine_threadsafe` and block on the
           returned future. A token ``add_done_callback`` arms
           ``fut.cancel()`` so token-driven cancel propagates onto the
           host loop. A bridged coroutine signals a ``threading.Event``
           in its ``finally`` so that on cancel we can wait for the user
           coroutine's own cleanup before reporting ``TOOL_COMPLETE``.

        2. No host loop captured (sync :meth:`Agentao.chat` path):
           fallback to :func:`asyncio.run`. Supports only
           loop-independent async tools; tools that hold loop-affine
           state must be invoked via ``arun()``.
        """
        tool = plan.tool
        assert isinstance(tool, AsyncToolBase)
        fn = plan.function_name
        call_id = plan.tool_call_id

        runtime_loop = (
            cancellation_token.runtime_loop
            if cancellation_token is not None
            else None
        )

        # Sync fallback — fresh loop on the worker thread; no token
        # cancellation hookup is possible (asyncio.run owns the loop).
        if runtime_loop is None or not runtime_loop.is_running():
            result_text = asyncio.run(tool.async_execute(**call_args))
            return _AsyncToolOutcome(result_text=result_text)

        ack = threading.Event()

        async def _bridged():
            try:
                return await tool.async_execute(**call_args)
            finally:
                # Runs after the user coroutine's own try/finally cleanup
                # on the host loop. Signals the worker thread that it is
                # safe to surface the cancel to TOOL_COMPLETE.
                ack.set()

        fut = asyncio.run_coroutine_threadsafe(_bridged(), runtime_loop)
        remove: Optional[Callable[[], None]] = None
        if cancellation_token is not None:
            remove = cancellation_token.add_done_callback(lambda: fut.cancel())

        try:
            try:
                result_text = fut.result()
                # Success: _bridged()'s finally has already run, so ack is set.
                return _AsyncToolOutcome(result_text=result_text)
            except concurrent.futures.CancelledError:
                # Token-driven cancel. Wait for _bridged()'s finally to
                # run on the host loop so the user coroutine's cleanup
                # has completed before we report TOOL_COMPLETE. Proceed
                # (with a logged warning) past the bounded timeout so a
                # stalled host loop cannot hang the worker indefinitely.
                if not ack.wait(timeout=_ASYNC_CANCEL_ACK_TIMEOUT_S):
                    self._logger.warning(
                        "AsyncTool %s: cancel ack timeout after %.1fs; "
                        "emitting TOOL_COMPLETE without confirmed "
                        "coroutine cleanup.",
                        fn,
                        _ASYNC_CANCEL_ACK_TIMEOUT_S,
                    )
                duration_ms = round((time.monotonic() - t0) * 1000)
                # Match the existing executor convention of putting a
                # short human-readable reason in the error field. Fall
                # back when the token has no reason (it may be cancelled
                # by something other than arun() forwarding
                # asyncio.CancelledError).
                reason = (
                    cancellation_token.reason
                    if cancellation_token is not None and cancellation_token.reason
                    else ASYNC_CANCEL_REASON
                )
                self._emit_complete(
                    fn, call_id, "cancelled", duration_ms, reason,
                )
                return _AsyncToolOutcome(
                    cancel_result=ToolExecutionResult(
                        fn_name=fn,
                        result="Tool execution cancelled.",
                        status="cancelled",
                        duration_ms=duration_ms,
                        error=reason,
                    ),
                )
            # Other exceptions (TypeError, RuntimeError, user
            # ValueError, TaskComplete, SandboxMisconfiguredError, ...)
            # propagate to the caller — `_execute_one`'s outer
            # try/except classifies them exactly like sync tools.
        finally:
            if remove is not None:
                remove()

    def _emit_complete(
        self,
        fn: str,
        call_id: str,
        status: str,
        duration_ms: int,
        error: Optional[str],
    ) -> None:
        self._transport.emit(AgentEvent(EventType.TOOL_COMPLETE, {
            "tool": fn, "call_id": call_id, "status": status,
            "duration_ms": duration_ms, "error": error,
        }))

    def _as_text(self, fn: str, value: Any) -> str:
        """A tool's successful result as the ``str`` its contract promises (#695).

        ``Tool.execute()`` and ``AsyncToolBase.async_execute()`` return ``str``,
        and every later stage relies on it. The formatter spills, caps and
        strips Unicode tags only from a string, so any other value used to
        reach history as it was. Convert it here, once, before the
        ``PostToolUse`` payload and ``ToolExecutionResult`` see it, and log the
        tool and the type. ``bytes`` keep their ``b'...'`` form: the executor
        cannot know their encoding.

        A ``str()`` that raises propagates to the caller's tool-error handling.

        P2 of ``docs/design/tool-result-media.md`` must admit its planned
        ``_MediaResult`` carrier *before* this conversion, or it turns every
        image back into text.
        """
        if isinstance(value, str):
            return value
        text = str(value)
        self._logger.warning(
            "Tool %s returned %s, not str; converted with str()",
            fn, type(value).__name__,
        )
        return text

    @staticmethod
    def _error_fields(fn: str, exc: BaseException) -> Tuple[bool, str, str, str]:
        """``(errored, error_msg, error_type_name, result_text)`` for a tool that raised."""
        return True, str(exc)[:200], type(exc).__name__, f"Error executing {fn}: {exc}"

    def _cancelled_result(
        self,
        fn: str,
        call_id: str,
        t0: float,
        host_started_at: Optional[str],
        reason: str,
        *,
        detail: str = "",
    ) -> "ToolExecutionResult":
        """Emit both terminal events for a call the turn's cancel reached, and its result.

        Shared by the pre-execution check and a blocking call that raised
        ``AgentCancelledError``: no post-tool hook, like DENY.
        """
        duration_ms = round((time.monotonic() - t0) * 1000)
        self._emit_complete(fn, call_id, "cancelled", duration_ms, "cancelled by user")
        self._emit_host_terminal_cancelled(
            fn, call_id,
            started_at=host_started_at,
            summary="cancelled by user",
        )
        result = cancelled_result_header(reason)
        if detail:
            result += f"\n{detail}"
        return ToolExecutionResult(
            fn_name=fn, result=result, status="cancelled",
            duration_ms=duration_ms, error="cancelled by user",
        )

    def _emit_host_terminal_cancelled(
        self,
        fn: str,
        call_id: str,
        *,
        started_at: Optional[str] = None,
        summary: Optional[str] = None,
    ) -> None:
        """Emit a public ``cancelled`` terminal envelope, best-effort.

        Used by every short-circuit cancel path (DENY, user cancel,
        pre-execution token cancel, AsyncTool token cancel). When the
        ALLOW path never reached the ``started`` emit (e.g. DENY), the
        terminal event still needs an RFC 3339 ``started_at`` — we
        synthesize one from the current time so the wire shape stays
        valid; hosts can detect this case via
        ``started_at == completed_at``.
        """
        if self._host_tool_emitter is None:
            return
        try:
            self._host_tool_emitter.cancelled(
                tool_call_id=call_id,
                tool_name=fn,
                started_at=started_at or _identity.utc_now_rfc3339(),
                summary=summary,
            )
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Plugin hook dispatch (each helper short-circuits on empty rules)
    #
    # PreToolUse is *not* dispatched here. It is decision-capable and
    # runs in ``ToolRunner`` (Phase 1.5) before the PermissionDecisionEvent
    # emit and before any tool ``started`` event, so a hook ``deny`` / ``ask``
    # is reflected in the public event ordering without special-casing.
    # ------------------------------------------------------------------

    def _dispatch_post_tool_hook(
        self,
        tool_name: str,
        tool_args: Dict[str, Any],
        result: str,
        *,
        rules: Optional[list],
        cwd: Optional[Path],
        session_id: Optional[str],
        tool_use_id: str = "",
        duration_ms: Optional[int] = None,
    ) -> tuple[Optional[str], List[str], List[str]]:
        if not rules:
            return None, [], []
        try:
            from ..plugins.hooks import PluginHookDispatcher
            payload = self._hook_adapter.build_post_tool_use(
                tool_name=tool_name, tool_input=tool_args,
                tool_output=result if isinstance(result, str) else str(result),
                session_id=session_id,
                # Both are required or conditional in the input matrix and both
                # already existed here — the id is the normalized call id, the
                # duration is measured a few lines above.
                tool_use_id=tool_use_id, duration_ms=duration_ms, cwd=cwd,
            )
            dispatcher = PluginHookDispatcher(cwd=cwd)
            result = dispatcher.dispatch_post_tool_use(payload=payload, rules=rules)
            return (
                _hook_stop_of(result),
                _hook_contexts_of(result),
                _hook_notices_of(result),
            )
        except Exception as exc:
            self._logger.warning("PostToolUse hook dispatch error: %s", exc)
        return None, [], []

    def _dispatch_post_tool_failure_hook(
        self,
        tool_name: str,
        tool_args: Dict[str, Any],
        error: Optional[str],
        *,
        rules: Optional[list],
        cwd: Optional[Path],
        session_id: Optional[str],
        tool_use_id: str = "",
        duration_ms: Optional[int] = None,
    ) -> tuple[Optional[str], List[str], List[str]]:
        if not rules:
            return None, [], []
        try:
            from ..plugins.hooks import PluginHookDispatcher
            payload = self._hook_adapter.build_post_tool_use_failure(
                tool_name=tool_name, tool_input=tool_args, error=error,
                session_id=session_id,
                tool_use_id=tool_use_id, duration_ms=duration_ms, cwd=cwd,
            )
            dispatcher = PluginHookDispatcher(cwd=cwd)
            result = dispatcher.dispatch_post_tool_use_failure(
                payload=payload, rules=rules,
            )
            return (
                _hook_stop_of(result),
                _hook_contexts_of(result),
                _hook_notices_of(result),
            )
        except Exception as exc:
            self._logger.warning("PostToolUseFailure hook dispatch error: %s", exc)
        return None, [], []
