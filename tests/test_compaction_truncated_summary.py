"""A summary cut off at the token limit is refused, not committed (codex #53451).

Except on API overflow: the rung after that compaction keeps no summary at all.

The summary replaces history for good. A response that stopped at the token
limit is usually still inside ``<analysis>``, so everything after the cut was
lost and the turn carried on as if it had worked.

The second half tests what counts as a summary body, and where a partial one may
go (docs/design/compaction-recovery-and-continuity.md §3.1).
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from agentao.context_manager import ContextManager


def _cm(finish_reason, content):
    llm = Mock()
    llm.logger = Mock()
    llm.model = "test-model"
    message = SimpleNamespace(content=content)
    llm.chat.return_value = SimpleNamespace(
        choices=[SimpleNamespace(message=message, finish_reason=finish_reason)],
        finish_reason_reported=True,
    )
    return ContextManager(llm, max_tokens=200_000)


def _history(n=12):
    out = []
    for i in range(n):
        out.append({"role": "user", "content": f"user {i} " + "x" * 200})
        out.append({"role": "assistant", "content": f"assistant {i} " + "y" * 200})
    return out


CUT_OFF = "<analysis>\nThe user asked for three things. First, the"


@pytest.mark.parametrize("finish_reason", ["length", "max_tokens", "MAX_TOKENS", "model_length"])
def test_a_truncated_summary_fails_the_compaction(finish_reason):
    cm = _cm(finish_reason, CUT_OFF)
    history = _history()

    outcome = cm._run_compaction(history, is_auto=True, reason="compression_threshold")

    assert outcome.status == "failed"
    assert outcome.messages is history                  # history unchanged
    assert outcome.detail == "summary_truncated"
    assert cm.circuit_breaker_failures == 1             # counts like an empty one
    assert cm.last_compaction_failure == "summary_truncated"
    assert cm.last_summary_truncated is True


def test_a_manual_compact_refuses_it_too():
    cm = _cm("length", CUT_OFF)

    outcome = cm._run_compaction(_history(), is_auto=False, reason="manual_cli")

    assert outcome.status == "failed"
    assert outcome.detail == "summary_truncated"


PARTIAL = "<analysis>x</analysis><summary>## 1. Primary Request\nThe user asked for three"


def _summary_message(messages):
    return next(
        m["content"] for m in messages
        if str(m.get("content")).startswith("[Conversation Summary]")
    )


def test_api_overflow_keeps_a_truncated_summary():
    """The last overflow rung is ``minimal_history``, which keeps no summary.

    Refusing the partial summary there would lose more than keeping it, so the
    overflow path commits it, marked, and logs a warning instead.
    """
    cm = _cm("length", PARTIAL)

    outcome = cm._run_compaction(_history(), is_auto=True, reason="api_overflow")

    assert outcome.status == "success"
    assert cm.circuit_breaker_failures == 0
    assert cm.last_summary_truncated is True
    kept = _summary_message(outcome.messages)
    assert "The user asked for three\n" + cm.SUMMARY_TRUNCATED_NOTE in kept
    assert "<summary>" not in kept
    warned = " ".join(str(c.args[0]) for c in cm.llm_client.logger.warning.call_args_list)
    assert "kept on the API-overflow path" in warned
    # The next summarizer is told as well.
    assert cm.SUMMARY_TRUNCATED_NOTE in cm._format_for_summary(outcome.messages)


def test_api_overflow_refuses_an_analysis_fragment():
    cm = _cm("length", CUT_OFF)
    history = _history()

    outcome = cm._run_compaction(history, is_auto=True, reason="api_overflow")

    assert outcome.status == "failed"
    assert outcome.detail == "summary_truncated"
    assert outcome.messages is history


def test_a_complete_summary_still_commits():
    cm = _cm("stop", "<analysis>x</analysis><summary>## 1. Primary Request\nok</summary>")

    outcome = cm._run_compaction(_history(), is_auto=True, reason="compression_threshold")

    assert outcome.status == "success"
    assert cm.last_summary_truncated is False


def test_the_cli_names_the_truncation():
    from agentao.cli.commands.compact import _FAILURE_HINTS

    assert "cut off" in _FAILURE_HINTS["summary_truncated"]


def test_length_spellings_match_the_chat_loop():
    """One set: the chat loop reads the summarizer's (#53451)."""
    from agentao import context_manager
    from agentao.runtime.chat_loop import _runner

    assert context_manager._LENGTH_FINISH_REASONS == _runner._LENGTH_FINISH_REASONS


# ---------------------------------------------------------------------------
# What counts as a summary body
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("raw, body", [
    ("<analysis>use <summary> tags</analysis><summary>REAL</summary>", "REAL"),
    ("<summary>quote </summary> here</summary>", "quote </summary> here"),
    ("Discuss <analysis> next", "Discuss <analysis> next"),
    ("<analysis>never closed\n<summary>\nREAL\n</summary>", "REAL"),
    ("<summary>\ncut off he", "cut off he"),
    ("plain text", "plain text"),
    ("## 1. Fix the parser\nIt unwraps `<summary>` tags.\n## 9. Test",
     "## 1. Fix the parser\nIt unwraps `<summary>` tags.\n## 9. Test"),
    ("Strip `<summary>` and `</summary>`, then test", "Strip `<summary>` and `</summary>`, then test"),
    ("Here it is: <summary>REAL</summary>", "REAL"),
    ("Here it is, in <summary> tags:\n<summary>\nREAL\n</summary>", "REAL"),
    ("  <analysis>never closed", ""),
    ("<analysis>the prompt wants <summary> tags, so I wi", ""),
    ("<analysis>wants <summary> tags\n<summary>\nREAL\n</summary>", "REAL"),
    ("<analysis>only</analysis>", ""),
    ("<summary>  </summary>", ""),
    ("", ""),
])
def test_the_body_of_a_response(raw, body):
    assert ContextManager._format_summary(raw) == body


@pytest.mark.parametrize("reason", ["compression_threshold", "manual_cli", "api_overflow"])
def test_an_unfinished_analysis_alone_is_no_summary(reason):
    """Some providers report ``stop`` for a cut-off response."""
    cm = _cm("stop", CUT_OFF)

    outcome = cm._run_compaction(_history(), is_auto=True, reason=reason)

    assert outcome.status == "failed"
    assert outcome.detail == "summary_empty"


@pytest.mark.parametrize("calls, status", [
    ([SimpleNamespace(id="c")], "failed"), ([], "success"), (None, "success"), (Mock(), "success"),
], ids=["calls", "empty", "none", "stand-in"])
def test_a_response_with_tool_calls_is_no_summary(calls, status):
    cm = _cm("stop", "<summary>text beside the call</summary>")
    cm.llm_client.chat.return_value.choices[0].message.tool_calls = calls

    outcome = cm._run_compaction(_history(), is_auto=True, reason="compression_threshold")

    assert outcome.status == status
    assert cm.circuit_breaker_failures == (status == "failed")


def test_a_quoted_end_marker_does_not_cut_the_next_carry():
    """A summary of work on this file quotes the marker."""
    cm = _cm("stop", f'<summary>MARKER = "{ContextManager.SUMMARY_END_MARKER}"\n## 9. RUN TESTS</summary>')

    outcome = cm._run_compaction(_history(), is_auto=True, reason="compression_threshold")
    carried = cm._format_for_summary(outcome.messages).split("</previous-summary>")[0]

    assert outcome.status == "success"
    assert "## 9. RUN TESTS" in carried
    assert "historical context" not in carried, "the framing is still stripped"
    assert carried.count(cm.SUMMARY_END_MARKER) == 1


# ---------------------------------------------------------------------------
# What reaches later sessions
# ---------------------------------------------------------------------------


def _saved(cm):
    return [c.kwargs["summary"] for c in cm.memory_manager.save_session_summary.call_args_list]


def test_a_truncated_summary_is_not_saved_and_does_not_mark_the_next_one():
    from agentao.compaction.types import CompactionDecision

    cm = _cm("length", PARTIAL)
    cm.memory_manager = Mock()

    first = cm._run_compaction(_history(), is_auto=True, reason="api_overflow")
    assert first.status == "success"
    assert _saved(cm) == []

    # The host's summary is complete, though the flag still says truncated.
    assert cm.last_summary_truncated is True
    second = cm._run_compaction(
        first.messages + _history(), is_auto=True, reason="compression_threshold",
        decide=lambda ctx: CompactionDecision("provide_summary", summary="the host's summary"),
    )
    assert second.status == "success"
    assert _saved(cm) == ["the host's summary"]
    assert cm.SUMMARY_TRUNCATED_NOTE not in _summary_message(second.messages)


@pytest.mark.parametrize("finish_reason, content", [("length", PARTIAL), ("stop", CUT_OFF)])
def test_a_refused_summary_is_not_saved(finish_reason, content):
    cm = _cm(finish_reason, content)
    cm.memory_manager = Mock()

    cm._run_compaction(_history(), is_auto=True, reason="compression_threshold")

    assert _saved(cm) == []
