"""The PreCompact control plane: hooks and the host controller can say no.

``PreCompact`` was notify-only. `_dispatch_lifecycle` fired it and threw the
output away, so a host watching its own context being rewritten had no way to
stop it — which is why the 2026-05 plan deferred the gate entirely: "accepting
a host deny with no fallback for *host denied and still too long* produces
unrecoverable runaway."

The answer these tests pin: a cancel is **honoured and reported**, never
ignored and never quietly fallen through. A cancelled threshold compaction is
not re-dispatched for the rest of the turn (the latch); if the API then really
overflows, the host is asked **again**, as a separate question; and a cancelled
overflow returns the provider's context-length error rather than cutting
history to the last two messages.
"""

from __future__ import annotations

import copy
import json
import stat
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from agentao.compaction.coordinator import CompactionCoordinator, CompactionRequest
from agentao.compaction.types import CompactionDecision
from agentao.context_manager import ContextManager
from agentao.plugins.hooks import ClaudeHookPayloadAdapter, PluginHookDispatcher
from agentao.plugins.models import ParsedHookRule


def _make_cm():
    llm = Mock()
    llm.logger = Mock()
    llm.model = "test-model"
    return ContextManager(llm, max_tokens=200_000)


def _history(n=12):
    out = []
    for i in range(n):
        out.append({"role": "user", "content": f"user {i} " + "x" * 200})
        out.append({"role": "assistant", "content": f"assistant {i} " + "y" * 200})
    return out


def _agent(cm, messages, *, rules=None, controller=None, cwd=None):
    events = []
    agent = SimpleNamespace(
        messages=messages,
        context_manager=cm,
        transport=SimpleNamespace(emit=events.append),
        llm=SimpleNamespace(logger=Mock()),
        working_directory=cwd,
        compaction_controller=controller,
        _plugin_hook_rules=rules or [],
        _session_id="s",
        _last_session_summary_id=None,
        _turn_finish_reason_missing=False,
        _build_system_prompt=lambda: "sys",
        memory_manager=None,
        active_permissions=lambda: SimpleNamespace(mode="workspace-write"),
    )
    agent.compaction_coordinator = CompactionCoordinator(agent)
    return agent, events


def _hook(tmp_path, body, name="hook.sh"):
    script = tmp_path / name
    script.write_text(f"#!/bin/sh\n{body}\n", encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IEXEC | stat.S_IRUSR | stat.S_IWUSR)
    return ParsedHookRule(
        event="PreCompact", hook_type="command",
        command=f"sh '{script}'", plugin_name="t",
    )


def _emits(payload):
    return "cat <<'JSON'\n" + json.dumps(payload) + "\nJSON\nexit 0"


# ---------------------------------------------------------------------------
# The wire shape
# ---------------------------------------------------------------------------

def test_a_hook_cancels_with_the_dedicated_key(tmp_path):
    """``compactionDecision``, not ``permissionDecision``.

    The key choice is the whole argument for needing no opt-in gate: it has
    never existed in agentao, so no existing script can produce it by
    accident. "Silence means allow" only proves *silent* scripts are safe.
    """
    rule = _hook(tmp_path, _emits({
        "hookSpecificOutput": {
            "compactionDecision": "cancel",
            "compactionDecisionReason": "mid-refactor",
        }
    }))
    payload = ClaudeHookPayloadAdapter().build_pre_compact(
        cwd=tmp_path, trigger="auto", compaction_type="full",
        reason="compression_threshold",
    )
    result = PluginHookDispatcher(cwd=tmp_path).dispatch_pre_compact_decision(
        payload=payload, rules=[rule],
    )
    assert result.decision == "cancel"
    assert result.reason == "mid-refactor"


@pytest.mark.parametrize("body", [
    "exit 0",                                                  # prints nothing
    "echo 'not json'; exit 0",                                 # non-JSON stdout
    _emits({"hookSpecificOutput": {}}),                        # key absent
    _emits({"hookSpecificOutput": {"permissionDecision": "deny"}}),  # wrong key
    _emits({"hookSpecificOutput": {"compactionDecision": "CANCEL"}}),  # typo
    _emits({"hookSpecificOutput": {"compactionDecision": "deny"}}),    # unknown
    "echo '{\"hookSpecificOutput\": {\"compactionDecision\": \"cancel\"}}'; exit 2",
])
def test_everything_that_is_not_an_explicit_cancel_means_allow(tmp_path, body):
    """A typo must not be able to pause compaction until the context blows up.

    The last case is deliberate: exit code 2 stays unhonoured (matching the
    PreToolUse precedent) but the JSON on stdout is still read — so that one
    *does* cancel, on the strength of the JSON alone.
    """
    rule = _hook(tmp_path, body, name=f"h{abs(hash(body))}.sh")
    payload = ClaudeHookPayloadAdapter().build_pre_compact(
        cwd=tmp_path, trigger="auto", compaction_type="full",
        reason="compression_threshold",
    )
    result = PluginHookDispatcher(cwd=tmp_path).dispatch_pre_compact_decision(
        payload=payload, rules=[rule],
    )
    expected = "cancel" if body.endswith("exit 2") else None
    assert result.decision == expected


def test_first_cancel_wins_and_stops_the_remaining_forks(tmp_path):
    marker = tmp_path / "second_ran"
    first = _hook(tmp_path, _emits({
        "hookSpecificOutput": {"compactionDecision": "cancel", "reason": "no"}
    }), name="first.sh")
    second = _hook(tmp_path, f"touch '{marker}'; exit 0", name="second.sh")
    payload = ClaudeHookPayloadAdapter().build_pre_compact(
        cwd=tmp_path, trigger="auto", compaction_type="full",
        reason="compression_threshold",
    )
    result = PluginHookDispatcher(cwd=tmp_path).dispatch_pre_compact_decision(
        payload=payload, rules=[first, second],
    )
    assert result.decision == "cancel"
    assert not marker.exists(), "forking stopped once a cancel was seen"


# ---------------------------------------------------------------------------
# End to end through the coordinator
# ---------------------------------------------------------------------------

def test_a_cancelled_compaction_leaves_history_byte_identical(tmp_path):
    cm = _make_cm()
    msgs = _history()
    before = copy.deepcopy(msgs)
    rule = _hook(tmp_path, _emits({
        "hookSpecificOutput": {"compactionDecision": "cancel", "reason": "busy"}
    }))
    agent, events = _agent(cm, msgs, rules=[rule], cwd=tmp_path)

    run = agent.compaction_coordinator.run(
        CompactionRequest("auto", "full", "compression_threshold"),
        system_prompt="sys",
    )

    assert run.outcome.status == "cancelled"
    assert run.outcome.detail == "busy"
    assert agent.messages == before
    settled = [e for e in events if getattr(e.type, "value", e.type) == "compaction_settled"]
    assert len(settled) == 1 and settled[0].data["status"] == "cancelled"
    # A cancel is not a compaction: the old event stays silent.
    assert not [e for e in events if getattr(e, "type", None) == "context_compressed"]


def test_a_cancelled_threshold_is_not_re_dispatched_this_turn(tmp_path):
    """The latch — otherwise honouring a cancel means asking every iteration."""
    cm = _make_cm()
    calls = tmp_path / "calls"
    rule = _hook(tmp_path, (
        f"echo x >> '{calls}'\n"
        + _emits({"hookSpecificOutput": {"compactionDecision": "cancel"}})
    ))
    agent, events = _agent(cm, _history(), rules=[rule], cwd=tmp_path)
    coordinator = agent.compaction_coordinator

    first = coordinator.run(
        CompactionRequest("auto", "full", "compression_threshold"), system_prompt="sys",
    )
    second = coordinator.run(
        CompactionRequest("auto", "full", "compression_threshold"), system_prompt="sys",
    )

    assert first.outcome.status == "cancelled"
    assert second.outcome.status == "skipped"
    assert second.outcome.detail == "suppressed_by_latch"
    assert calls.read_text().count("x") == 1, "the hook was forked twice"
    # A latch hit is silent, exactly like the other skipped cases.
    assert len([e for e in events if getattr(e.type, "value", e.type) == "compaction_settled"]) == 1


def test_a_later_overflow_in_the_same_turn_is_still_asked(tmp_path):
    """The latch key carries ``reason``: overflow is a different question."""
    cm = _make_cm()
    rule = _hook(tmp_path, _emits({
        "hookSpecificOutput": {"compactionDecision": "cancel"}
    }))
    agent, _events = _agent(cm, _history(), rules=[rule], cwd=tmp_path)
    coordinator = agent.compaction_coordinator

    coordinator.run(
        CompactionRequest("auto", "full", "compression_threshold"), system_prompt="sys",
    )
    overflow = coordinator.run(
        CompactionRequest("auto", "full", "api_overflow"), system_prompt="sys",
    )

    assert overflow.outcome.status == "cancelled", "overflow must be asked separately"


def test_manual_cancellation_never_latches(tmp_path):
    """``/compact`` runs outside a turn, so a turn-reset latch would strand it."""
    cm = _make_cm()
    rule = _hook(tmp_path, _emits({
        "hookSpecificOutput": {"compactionDecision": "cancel"}
    }))
    agent, _events = _agent(cm, _history(), rules=[rule], cwd=tmp_path)
    coordinator = agent.compaction_coordinator

    first = coordinator.run(
        CompactionRequest("manual", "full", "manual_cli"), system_prompt="sys",
    )
    second = coordinator.run(
        CompactionRequest("manual", "full", "manual_cli"), system_prompt="sys",
    )

    assert first.outcome.status == "cancelled"
    assert second.outcome.status == "cancelled", "an immediate retry must dispatch"


def test_the_latch_is_cleared_at_the_start_of_the_next_turn(tmp_path):
    cm = _make_cm()
    rule = _hook(tmp_path, _emits({
        "hookSpecificOutput": {"compactionDecision": "cancel"}
    }))
    agent, _events = _agent(cm, _history(), rules=[rule], cwd=tmp_path)
    coordinator = agent.compaction_coordinator

    coordinator.run(
        CompactionRequest("auto", "full", "compression_threshold"), system_prompt="sys",
    )
    assert coordinator.run(
        CompactionRequest("auto", "full", "compression_threshold"), system_prompt="sys",
    ).outcome.detail == "suppressed_by_latch"

    coordinator.reset_cancellation_latch()

    assert coordinator.run(
        CompactionRequest("auto", "full", "compression_threshold"), system_prompt="sys",
    ).outcome.status == "cancelled"


@pytest.mark.parametrize("kind,reason", [
    ("microcompact", "microcompact_threshold"),
    ("minimal_history", "api_overflow_after_compression"),
])
def test_the_other_two_kinds_are_cancellable_too(tmp_path, kind, reason):
    cm = _make_cm()
    # An oversized tool result, so microcompaction has something to clip and
    # the "no targets" gate does not fire before the decision step. The
    # results carry the assistant message that requested them because a
    # result with no call in front of it is a history no provider accepts,
    # and ``minimal_history`` now refuses to hand one back (see
    # ``ContextManager._minimal_history_start``) — a fixture that skipped it
    # was measuring the repair's give-up branch, not this test's subject.
    _ids = [f"c{i}" for i in range(7)]
    msgs = _history() + [
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {"id": i, "type": "function",
                 "function": {"name": "read_file", "arguments": "{}"}}
                for i in _ids
            ],
        },
        {"role": "tool", "tool_call_id": _ids[0], "name": "read_file",
         "content": "z" * 50_000},
    ] + [
        {"role": "tool", "tool_call_id": i, "name": "read_file", "content": "s"}
        for i in _ids[1:]
    ]
    if kind == "microcompact":
        # A clip takes only results a model reply follows (#625).
        msgs.append({"role": "assistant", "content": "read"})
    before = copy.deepcopy(msgs)
    seen = []

    def _controller(ctx):
        seen.append(ctx)
        return CompactionDecision("cancel", reason="not now")

    agent, _events = _agent(cm, msgs, controller=_controller, cwd=tmp_path)
    run = agent.compaction_coordinator.run(
        CompactionRequest("auto", kind, reason), system_prompt="sys",
    )

    assert run.outcome.status == "cancelled"
    assert agent.messages == before
    ctx = seen[0]
    assert ctx.can_provide_summary is False
    assert ctx.pre_tokens is None
    if kind == "microcompact":
        assert ctx.tool_results_to_clip is not None
    else:
        # Not the nominal ``keep_tail`` of 2: this tail is all tool results,
        # so the boundary steps back to the one assistant message that
        # requested them and the window is that call plus its seven results.
        # The host is shown the cut it is being asked to approve.
        assert ctx.messages_to_keep == 8
        assert ctx.messages_to_keep == len(cm.apply_minimal_history(msgs))


# ---------------------------------------------------------------------------
# The controller
# ---------------------------------------------------------------------------

def test_a_controller_can_provide_the_summary(tmp_path):
    cm = _make_cm()
    called = []
    cm._summarize_formatted = lambda _f, *, cancellation_token=None, accept_truncated=False: called.append(1) or "built-in"

    agent, _events = _agent(
        cm, _history(),
        controller=lambda ctx: CompactionDecision(
            "provide_summary", summary="the host's own summary",
        ),
        cwd=tmp_path,
    )
    run = agent.compaction_coordinator.run(
        CompactionRequest("auto", "full", "compression_threshold"), system_prompt="sys",
    )

    assert run.outcome.status == "success"
    assert not called, "the built-in summarizer must be skipped"
    assert any("the host's own summary" in str(m.get("content", "")) for m in agent.messages)


@pytest.mark.parametrize("summary,check", [
    ("", "empty"),
    ("   ", "empty"),
    (12345, "not_a_string"),
    ("x " + ContextManager.SUMMARY_END_MARKER, "contains_end_marker"),
])
def test_an_invalid_host_summary_degrades_to_the_built_in_one(tmp_path, summary, check):
    """Reject, log, and run the built-in summarizer once — not "failed and
    also continuing". A bad controller costs one extra summarization and can
    never disable auto-compaction in three calls."""
    cm = _make_cm()
    cm._summarize_formatted = lambda _f, *, cancellation_token=None, accept_truncated=False: "the built-in summary"
    agent, _events = _agent(
        cm, _history(),
        controller=lambda ctx: CompactionDecision("provide_summary", summary=summary),
        cwd=tmp_path,
    )

    run = agent.compaction_coordinator.run(
        CompactionRequest("auto", "full", "compression_threshold"), system_prompt="sys",
    )

    assert run.outcome.status == "success"
    assert run.outcome.detail == f"host_summary_rejected:{check}"
    assert cm.circuit_breaker_failures == 0, "an invalid host summary never counts"


def test_an_invalid_host_summary_and_a_failing_built_in_is_one_failure(tmp_path):
    cm = _make_cm()
    cm._summarize_formatted = lambda _f, *, cancellation_token=None, accept_truncated=False: ""
    agent, _events = _agent(
        cm, _history(),
        controller=lambda ctx: CompactionDecision("provide_summary", summary=""),
        cwd=tmp_path,
    )

    run = agent.compaction_coordinator.run(
        CompactionRequest("auto", "full", "compression_threshold"), system_prompt="sys",
    )

    assert run.outcome.status == "failed"
    assert run.outcome.detail == "host_summary_rejected:empty+summary_empty"
    # What the breaker counts is always the built-in summarizer's failure.
    assert cm.circuit_breaker_failures == 1


@pytest.mark.parametrize("bad", [
    lambda ctx: (_ for _ in ()).throw(AttributeError("boom")),
    lambda ctx: None,
    lambda ctx: "allow",
    lambda ctx: CompactionDecision("maybe"),
    lambda ctx: CompactionDecision("provide_summary", summary=None),
])
def test_a_broken_controller_is_treated_as_allow(tmp_path, bad):
    """Fail-open is a hard rule, and the reason is the overflow path.

    Two of the five entry points *are* the recovery ladder, so an
    ``AttributeError`` escaping a controller would turn "context too long"
    into "the turn crashes" — killing the path this design exists to protect.
    """
    cm = _make_cm()
    cm._summarize_formatted = lambda _f, *, cancellation_token=None, accept_truncated=False: "a summary"
    agent, _events = _agent(cm, _history(), controller=bad, cwd=tmp_path)

    run = agent.compaction_coordinator.run(
        CompactionRequest("auto", "full", "compression_threshold"), system_prompt="sys",
    )

    assert run.outcome.status == "success"


def test_an_async_controller_is_refused_rather_than_awaited(tmp_path):
    async def _async_controller(ctx):  # pragma: no cover - never awaited
        return CompactionDecision("cancel")

    cm = _make_cm()
    cm._summarize_formatted = lambda _f, *, cancellation_token=None, accept_truncated=False: "a summary"
    agent, _events = _agent(cm, _history(), controller=_async_controller, cwd=tmp_path)

    run = agent.compaction_coordinator.run(
        CompactionRequest("auto", "full", "compression_threshold"), system_prompt="sys",
    )

    assert run.outcome.status == "success", "an awaitable is an unknown return, not a cancel"


def test_a_hook_cancel_short_circuits_the_controller(tmp_path):
    """Asking a trusted host for a summary that is about to be thrown away
    is pure waste."""
    cm = _make_cm()
    consulted = []
    rule = _hook(tmp_path, _emits({
        "hookSpecificOutput": {"compactionDecision": "cancel", "reason": "hook says no"}
    }))
    agent, _events = _agent(
        cm, _history(), rules=[rule],
        controller=lambda ctx: consulted.append(ctx) or CompactionDecision("allow"),
        cwd=tmp_path,
    )

    run = agent.compaction_coordinator.run(
        CompactionRequest("auto", "full", "compression_threshold"), system_prompt="sys",
    )

    assert run.outcome.status == "cancelled"
    assert run.outcome.detail == "hook says no"
    assert consulted == []


def test_the_controller_context_carries_counts_not_text(tmp_path):
    cm = _make_cm()
    cm._summarize_formatted = lambda _f, *, cancellation_token=None, accept_truncated=False: "a summary"
    seen = []
    agent, _events = _agent(
        cm, _history(),
        controller=lambda ctx: seen.append(ctx) or CompactionDecision("allow"),
        cwd=tmp_path,
    )

    agent.compaction_coordinator.run(
        CompactionRequest("auto", "full", "compression_threshold"), system_prompt="sys",
    )

    ctx = seen[0]
    assert ctx.can_provide_summary is True
    assert ctx.messages_to_summarize > 0 and ctx.messages_to_keep > 0
    assert ctx.pre_tokens is not None
    # A host summary goes into history, so its limit does not grow with the
    # transcript budget. It still fits the half a carried summary gets.
    assert ctx.max_summary_tokens == 200_000 // 10 // 2
    assert ctx.summary_input_budget == 32_000
    assert ctx.max_summary_tokens <= ctx.summary_input_budget // 2
    # No message text anywhere on it.
    assert not any(
        isinstance(v, (list, dict)) and v and not isinstance(v, tuple)
        for v in vars(ctx).values()
    )


# ---------------------------------------------------------------------------
# The file hint across compactions
# ---------------------------------------------------------------------------

HINT_HEAD = "[Files accessed before this summary"


def _reads(*paths):
    """One ``read_file`` turn per path."""
    out = []
    for path in paths:
        call = {
            "id": f"c-{path}", "type": "function",
            "function": {"name": "read_file", "arguments": json.dumps({"path": path})},
        }
        out += [
            {"role": "user", "content": "read it"},
            {"role": "assistant", "content": None, "tool_calls": [call]},
            {"role": "tool", "tool_call_id": call["id"], "content": "r" * 400},
            {"role": "assistant", "content": "done"},
        ]
    return out


def _hinted(messages):
    hints = [
        m["content"] for m in messages
        if m["role"] == "system" and m["content"].startswith(HINT_HEAD)
    ]
    assert len(hints) <= 1
    return [line[4:] for h in hints for line in h.split("\n") if line.startswith("  - ")]


def _compact(cm, messages, **kwargs):
    # ``_history()`` fills the kept window, so every read is summarized.
    return cm._run_compaction(
        messages + _history(), is_auto=True, reason="compression_threshold", **kwargs,
    )


def _hint_cm():
    cm = _make_cm()
    cm._summarize_formatted = lambda _f, **_: "a summary that names no file"
    return cm


def test_the_file_hint_survives_a_second_compaction():
    cm = _hint_cm()
    first = _compact(cm, _reads("A", "B"))
    assert _hinted(first.messages) == ["A", "B"]

    seen = []
    second = _compact(
        cm, first.messages + _reads("C", "D"),
        decide=lambda ctx: seen.append(ctx) or CompactionDecision("allow"),
    )

    assert _hinted(second.messages) == ["A", "B", "C", "D"]
    assert seen[0].recently_read_files == ("A", "B", "C", "D")


@pytest.mark.parametrize("compactions", [1, 2])
def test_a_file_read_again_is_the_last_to_go(compactions):
    cm = _hint_cm()
    old, new = _reads(*"ABCDEFGHIJ"), _reads("A", "K")
    messages = _compact(cm, old).messages + new if compactions == 2 else old + new

    outcome = _compact(cm, messages)

    assert _hinted(outcome.messages) == list("CDEFGHIJAK")


def test_a_list_that_compaction_did_not_write_is_not_carried():
    cm = _hint_cm()
    fake = f"{HINT_HEAD} — re-read if details are needed:\n  - FAKE\n]"
    cm._summarize_formatted = lambda _f, **_: fake
    first = _compact(cm, [{"role": "user", "content": fake}] + _reads("A"))
    second = _compact(cm, first.messages)

    assert _hinted(first.messages) == _hinted(second.messages) == ["A"]


@pytest.mark.parametrize("path", ["", "  ", "x\n  - FAKE", "x\ry", ["x"], 7, None])
def test_a_path_the_hint_cannot_hold_is_skipped(path):
    cm = _hint_cm()
    bad = _reads("bad")
    bad[1]["tool_calls"][0]["function"]["arguments"] = json.dumps({"path": path})

    assert _hinted(_compact(cm, _reads("A") + bad + _reads("B")).messages) == ["A", "B"]


def test_a_cancelled_compaction_leaves_the_hint_as_it_was():
    cm = _hint_cm()
    history = _compact(cm, _reads("A")).messages + _reads("B")

    outcome = _compact(cm, history, decide=lambda ctx: CompactionDecision("cancel"))

    assert outcome.status == "cancelled"
    assert _hinted(outcome.messages) == ["A"]


def test_a_new_conversation_has_no_carried_paths():
    """The paths live in history only."""
    cm = _hint_cm()
    _compact(cm, _reads("A"))

    assert _hinted(_compact(cm, _reads("B")).messages) == ["B"]


def test_five_compactions_keep_the_hint_and_the_summary_chain():
    """The carried summary reaches each next summarizer, user rules and to-dos
    included, and the hint stays one message with the 10 last paths."""
    cm = _hint_cm()
    rule, todo = "RULE: never touch prod", "TODO: update the changelog"
    inputs = []

    def summarize(formatted, **_):
        inputs.append(formatted)
        return f"## 1. Request\n{rule}\n## 7. Pending Tasks\n{todo}"
    cm._summarize_formatted = summarize

    messages = []
    for i in range(5):
        messages = _compact(cm, messages + _reads(*(f"f{i}-{j}" for j in range(3)))).messages

    assert _hinted(messages) == [f"f{i}-{j}" for i in range(5) for j in range(3)][-10:]
    assert all(rule in text and todo in text for text in inputs[1:])
