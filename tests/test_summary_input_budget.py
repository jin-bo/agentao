"""What the summarizer sees of a history that is mostly tool results.

On a 40K window the summary input was 4,000 tokens and each tool result 1,000
characters. A task that read a guide and 32 short reports lost the guide and
the end of every report in the first compaction. The summary also recorded the
cut as a limit of ``read_file``, so the model read the files again in parts.
"""

import json
from unittest.mock import Mock

import pytest

from agentao.context_manager import ContextManager


def _cm(max_tokens):
    llm = Mock()
    llm.logger = Mock()
    llm.model = "test-model"
    llm.model_input_limit = None
    return ContextManager(llm, max_tokens=max_tokens)


def _read(path, content):
    call = {
        "id": path, "type": "function",
        "function": {"name": "read_file", "arguments": json.dumps({"file_path": path})},
    }
    return [
        {"role": "assistant", "content": "", "tool_calls": [call]},
        {"role": "tool", "tool_call_id": path, "name": "read_file", "content": content},
    ]


def _padded(head, end, size):
    return head + "." * (size - len(head) - len(end)) + end


def _reading_task():
    msgs = [{"role": "user", "content": "Build the register that GUIDE.md describes."}]
    msgs += _read("GUIDE.md", _padded("GUIDE-START", "GUIDE-END", 1_400))
    for i in range(32):
        msgs += _read(f"r{i:02d}.md", _padded(f"R{i:02d}-START", f"R{i:02d}-END", 1_950))
    return msgs


def test_a_40k_window_carries_every_file_whole():
    cm = _cm(40_000)
    out = cm._format_for_summary(_reading_task())

    assert "GUIDE-START" in out and "GUIDE-END" in out
    assert [i for i in range(32) if f"R{i:02d}-END" not in out] == []
    assert "omitted" not in out
    assert cm.count_tokens_in_text(out) <= cm._summary_input_budget()


@pytest.mark.parametrize("window, transcript, body", [
    (4_000, 2_000, 2_000),            # the floor
    (40_000, 20_000, 4_000),          # half of the window
    (128_000, 32_000, 12_800),        # the cap
    (256_000, 32_000, 25_600),
    (1_000_000, 100_000, 100_000),    # a tenth, above the cap
])
def test_the_budget_of_each_window(window, transcript, body):
    cm = _cm(window)
    assert cm._summary_input_budget("compression_threshold") == transcript
    assert cm._summary_body_allowance() == body
    # The provider refused a request, so its window can be the smaller one.
    assert cm._summary_input_budget("api_overflow") == body


@pytest.mark.parametrize("reason, limit", [
    ("compression_threshold", 20_000), ("manual_cli", 20_000), ("api_overflow", 4_000),
])
def test_each_compaction_uses_the_budget_of_its_reason(reason, limit):
    cm = _cm(40_000)
    seen = []
    cm._summarize_formatted = lambda text, **_: seen.append(text) or "summary"
    # The kept window is the last 20 messages; the reports before it are summarized.
    outcome = cm._run_compaction(_reading_task() * 2, is_auto=reason != "manual_cli", reason=reason)

    assert outcome.status == "success"
    used = cm.count_tokens_in_text(seen[0])
    assert limit * 0.7 < used <= limit + 100


def test_the_kept_request_does_not_grow_with_the_transcript_budget():
    from agentao.compaction.request import KEPT_REQUEST_NOTE
    cm = _cm(40_000)
    kept = cm._render_kept_request({"role": "user", "content": "q" * 100_000})["content"]
    assert cm.count_tokens_in_text(kept) <= 4_000 + cm.count_tokens_in_text(KEPT_REQUEST_NOTE)


def test_a_clip_says_that_only_the_copy_is_shorter():
    cm = _cm(40_000)
    note = cm._SUMMARY_CLIP_NOTE
    assert note in cm._clip_tool_result("x" * 5_000)
    assert note in cm._clip_tool_result("Traceback (most recent call last):\n" + "x" * 5_000)


@pytest.mark.parametrize("head", ["", "Traceback (most recent call last):\n"])
def test_an_earlier_clip_is_not_called_complete(head):
    """The model may not have the text that microcompaction removed."""
    cm = _cm(40_000)
    once = cm._head_tail_clip(head + "y" * 200_000, 6_000, note="omitted by microcompact")
    twice = cm._clip_tool_result(once)
    assert twice != once
    assert cm._SUMMARY_CLIP_NOTE not in twice


def test_the_new_notice_is_counted_by_a_later_clip():
    cm = _cm(40_000)
    clipped = cm._clip_tool_result("x" * 5_000)
    assert cm._prior_omissions(clipped) == 3_000


def test_the_prompt_explains_the_cuts():
    prompt = ContextManager._SUMMARIZE_SYSTEM_PROMPT
    assert "omitted from this copy for the summary" in prompt
    assert "Do not record such a cut as a tool limit" in prompt


def test_chinese_results_are_limited_by_tokens():
    cm = _cm(40_000)
    msgs = [m for i in range(60) for m in _read(f"{i}.md", "事故报告" * 500)]
    out = cm._format_for_summary(msgs)
    assert "earlier message(s) omitted" in out
    assert cm.count_tokens_in_text(out) <= cm._summary_input_budget() + 100
