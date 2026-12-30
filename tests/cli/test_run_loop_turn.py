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

from agentao.cli import input_loop

_IMAGE = {"data": "d", "mimeType": "image/png", "_label": "home.png"}
_SENT = {"data": "d", "mimeType": "image/png", "_source": "home.png"}


class _Cli:
    def __init__(self, chat, inputs=("hello",)):
        self.events = []
        self.sent = []
        self._inputs = [*inputs, "/exit"]
        self._staged_images = [dict(_IMAGE)]
        self._streaming_started = False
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


def test_a_streamed_answer_is_not_printed_again(capsys):
    def chat(cli):
        cli._streaming_started = True
        return "the answer"

    cli = _Cli(chat)
    input_loop.run_loop(cli)
    assert "the answer" not in capsys.readouterr().out
    assert cli._streaming_started is False


def test_a_failed_stream_resets_the_streaming_flag():
    def chat(cli):
        cli._streaming_started = True
        raise RuntimeError("boom")

    cli = _Cli(chat)
    input_loop.run_loop(cli)
    assert cli._streaming_started is False
