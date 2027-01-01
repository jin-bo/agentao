"""What ``run_loop`` does around a typed message's turn.

The staged images are the part that differs from ``/goal``: a typed message
consumes them as soon as ``chat()`` returns, an interrupt included (the prompt
and its images are in history by then). ``/goal`` keeps them on an interrupt,
for ``/goal resume`` (``test_goal_command.py``).
"""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from agentao.cli import input_loop, transport
from agentao.cli.display import DisplayController, _OutputBuffer
from agentao.cli.plain_stream import PlainStream
from agentao.transport import AgentEvent, EventType

_IMAGE = {"data": "d", "mimeType": "image/png", "_label": "home.png"}
_SENT = {"data": "d", "mimeType": "image/png", "_source": "home.png"}


class _Cli:
    def __init__(self, chat, inputs=("hello",)):
        self.events = []
        self.sent = []
        self._inputs = [*inputs, "/exit"]
        self._staged_images = [dict(_IMAGE)]
        self._cached_ctx_pct = 0.0
        self._bg_consecutive_wakes = 0
        self.markdown_mode = False
        self.current_status = None
        self.current_session_id = None  # the checkpoint has nothing to save
        self.last_response = None

        def _chat(message, images=None):
            self.events.append("chat")
            self.sent.append((message, images))
            return chat(self)

        self.agent = SimpleNamespace(
            chat=_chat, messages=[],
            context_manager=SimpleNamespace(
                get_usage_stats=lambda messages: {"usage_percent": 42.0}),
            llm=SimpleNamespace(logger=MagicMock()),
        )

    def on_session_start(self, *, source="startup"):
        pass

    def _save_session_on_exit(self):
        pass

    def _try_acp_explicit_route(self, text):
        return False

    def _flush_acp_inbox(self):
        self.events.append("flush")

    def _get_user_input(self):
        self.events.append("read")
        return self._inputs.pop(0)


@pytest.fixture(autouse=True)
def _checkpoints(monkeypatch):
    monkeypatch.setattr(
        input_loop, "checkpoint_session", lambda cli: cli.events.append("checkpoint"))


def test_a_turn_sends_the_images_once_and_saves_before_the_next_prompt(capsys):
    cli = _Cli(lambda c: "the answer", inputs=("hello", "again"))
    input_loop.run_loop(cli)

    assert cli.sent == [("hello", [_SENT]), ("again", None)]
    assert cli._staged_images == []
    assert cli.last_response == "the answer"
    assert cli._cached_ctx_pct == 42.0
    assert cli.current_status is None
    turn = ["chat", "checkpoint", "flush"]
    assert cli.events == ["flush", "read", *turn, "flush", "read", *turn, "flush", "read"]
    assert capsys.readouterr().out.count("the answer") == 2


def test_a_ctrl_c_while_the_usage_is_counted_does_not_skip_the_save():
    def interrupt(messages):
        raise KeyboardInterrupt

    cli = _Cli(lambda c: "the answer")
    cli.agent.context_manager.get_usage_stats = interrupt
    with pytest.raises(KeyboardInterrupt):
        input_loop._run_agent_turn(cli, "hello")
    assert cli.events == ["chat", "checkpoint"]


def test_an_interrupted_turn_consumes_the_images():
    cli = _Cli(lambda c: "[Interrupted by user]")
    input_loop.run_loop(cli)
    assert cli._staged_images == []


@pytest.mark.parametrize("error", [RuntimeError("boom"), KeyboardInterrupt()])
def test_a_turn_that_raises_keeps_the_images_and_the_loop_goes_on(error):
    def chat(cli):
        raise error

    cli = _Cli(chat)
    input_loop.run_loop(cli)

    assert cli._staged_images == [_IMAGE]
    assert "checkpoint" in cli.events
    assert cli.events[-1] == "read"
    assert cli.current_status is None
    assert cli.last_response is None


def test_an_answer_that_cannot_be_printed_still_consumed_the_images(monkeypatch):
    def broken(cli, response):
        raise RuntimeError("cannot render")

    monkeypatch.setattr(input_loop, "_print_final_response", broken)
    cli = _Cli(lambda c: "the answer")
    input_loop.run_loop(cli)
    assert cli._staged_images == []


def _streams(*events, returns):
    """A ``chat()`` that sends *events* to the real dispatcher, text as ``str``."""
    def chat(cli):
        for event in events:
            if isinstance(event, str):
                event = AgentEvent(EventType.LLM_TEXT, {"chunk": event})
            transport.emit_event(cli, event)
        if isinstance(returns, BaseException):
            raise returns
        return returns
    return chat


_CALL_DONE = AgentEvent(EventType.LLM_CALL_COMPLETED, {})
_TOOL = AgentEvent(EventType.TOOL_START, {"tool": "glob", "args": {"pattern": "*"}, "call_id": "1"})
_TOOL_DONE = AgentEvent(EventType.TOOL_COMPLETE, {"call_id": "1", "status": "ok"})


def _run(capsys, *events, returns):
    cli = _Cli(_streams(*events, returns=returns))
    cli.display = DisplayController(transport.console, lambda: cli.current_status)
    input_loop.run_loop(cli)
    assert cli._plain_stream.line_open is False
    return capsys.readouterr().out


def test_a_streamed_answer_is_not_printed_again(capsys):
    out = _run(capsys, "the ", "answer", _CALL_DONE, returns="the answer\n")
    assert out.count("the answer") == 1


def test_text_before_a_tool_is_shown_once_when_the_turn_stops_there(capsys):
    """At the iteration limit ``chat()`` returns what the last call streamed."""
    out = _run(capsys, "Looking now.", _CALL_DONE, _TOOL, _TOOL_DONE, returns="Looking now.")
    assert out.count("Looking now.") == 1
    assert "Looking now.\n" in out, "the tool header starts its own line"


def test_only_what_was_added_to_the_streamed_text_is_printed(capsys):
    out = _run(capsys, "Part one.", _CALL_DONE, returns="Part one.\n\n[cut off]")
    assert out.count("Part one.") == 1 and "[cut off]" in out


@pytest.mark.parametrize("returned", [
    "[Interrupted by user]", "A rewritten answer", "Notable",
])
def test_an_answer_that_was_not_streamed_is_printed_whole(capsys, returned):
    out = _run(capsys, "Not", _CALL_DONE, returns=returned)
    assert returned in out.splitlines()


def test_an_answer_equal_to_the_last_turns_is_still_printed(capsys):
    turns = iter([_streams("Yes", _CALL_DONE, returns="Yes"), lambda cli: "Yes"])
    cli = _Cli(lambda c: next(turns)(c), inputs=("a", "b"))
    input_loop.run_loop(cli)
    assert capsys.readouterr().out.count("Yes") == 2


def test_a_hook_notice_in_the_middle_of_an_answer_has_its_own_line(capsys):
    notice = AgentEvent(EventType.PLUGIN_HOOK_FIRED, {"user_notices": ["careful"]})
    lines = _run(capsys, "one", notice, "two", _CALL_DONE, returns="onetwo").splitlines()
    assert [ln for ln in lines if ln in ("one", "two") or "careful" in ln] == ["one", "⚠ careful", "two"]


def test_a_failed_stream_ends_its_line(capsys):
    out = _run(capsys, "half", returns=RuntimeError("boom"))
    assert "half\n" in out and "Error: boom" in out


def test_streamed_text_is_made_inert(capsys):
    flag = "\U0001F3F4\U000E0067\U000E0062\U000E0065\U000E006E\U000E0067\U000E007F"
    out = _run(
        capsys, "a\x1b[2J\x07b ", flag[:3], flag[3:], " \ud83d", _CALL_DONE,
        returns="a\x1b[2J\x07b " + flag + " \ud83d",
    )
    assert out.count("a[2Jb " + flag + " \ufffd") == 1
    assert "\x07" not in out


def test_a_retry_drops_what_the_failed_try_held_back(capsys):
    retry = AgentEvent(EventType.LLM_RETRY, {"retry": 1, "max_retries": 4})
    out = _run(capsys, "\U0001F3F4\U000E0067", retry, "ok", _CALL_DONE, returns="ok")
    assert "\U0001F3F4" not in out and out.splitlines().count("ok") == 1


def test_the_spinner_comes_back_after_streamed_text():
    status = MagicMock()
    cli = SimpleNamespace(
        markdown_mode=False, current_status=status, display=MagicMock(),
        _plain_stream=PlainStream(), _thinking_open=False, _pending_text=[],
    )
    transport.emit_event(cli, AgentEvent(EventType.LLM_TEXT, {"chunk": "hi"}))
    assert cli.current_status is status
    status.stop.assert_called_once()
    status.start.assert_not_called()
    transport.emit_event(cli, _CALL_DONE)
    status.start.assert_called_once()


# ── text that Rich or the terminal would act on ──────────────────────────────


def test_markup_in_a_command_or_an_error_does_not_end_the_loop(capsys):
    def chat(cli):
        try:
            raise OSError("no [/tmp/y]")
        except OSError as cause:
            raise RuntimeError("bad [/tmp/x]") from cause

    cli = _Cli(chat, inputs=("/[/x]", "/", "hello", "hello"))
    input_loop.run_loop(cli)
    out = capsys.readouterr().out
    assert "Unknown command: /[/x]" in out
    assert "Type a command after the slash" in out
    assert out.count("Error: bad [/tmp/x]") == 2 and "Caused by: OSError: no [/tmp/y]" in out
    assert cli.events.count("chat") == 2 and cli._inputs == []


@pytest.mark.parametrize("markdown", [True, False])
def test_a_final_answer_is_made_inert(capsys, markdown):
    cli = _Cli(lambda c: "see [/x] \x1b]0;t\x07 \ud83d")
    cli.markdown_mode = markdown
    input_loop.run_loop(cli)
    out = capsys.readouterr().out
    assert "see [/x]" in out and "\x1b]" not in out and "\x07" not in out
    assert cli.last_response == "see [/x] \x1b]0;t\x07 \ud83d", "/copy keeps the original"


@pytest.mark.parametrize("raw, shown", [
    ("a\x1bcb", "ab"),
    ("\x1b]0;title\x07done", "done"),
    ("\x1b]52;c;ZXZpbA==\x1b\\done", "done"),
    ("\x1b]8;;http://x\x1b\\link\x1b]8;;\x1b\\", "link"),
    ("\x1b[?25l\x1b[1;31mred\x1b[0m\x1b[2;5Hx", "redx"),
    ("\x1b(Bplain \x9b2J\u202e", "plain 2J"),
    ("10%\r100%", "100%"),
    # Never finished: what follows is shown, and is inert.
    ("\x1b]0;rest", "0;rest"),
])
def test_shell_output_cannot_drive_the_terminal(raw, shown):
    buffer = _OutputBuffer()
    buffer.feed(raw)
    assert buffer.render() == (shown, 0)
