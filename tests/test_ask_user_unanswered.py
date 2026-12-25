"""An ``ask_user`` without an answer tells the model not to guess (#754).

The markers come from the real transports, so a marker that a transport
changes, and the tool no longer recognises, fails here.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import MagicMock

import pytest

from agentao.acp.protocol import ASK_USER_UNAVAILABLE_SENTINEL
from agentao.acp.transport import ACPTransport
from agentao.cli import transport as cli_transport
from agentao.tools.ask_user import UNANSWERED_NOTE, AskUserTool
from agentao.transport.non_interactive import NonInteractiveTransport
from agentao.transport.null import NullTransport
from agentao.transport.sdk import SdkTransport, build_compat_transport


def _acp(**wait: Any) -> ACPTransport:
    server = MagicMock()
    server.call.return_value.wait.configure_mock(**wait)
    return ACPTransport(server=server, session_id="s")


def _run_transport() -> NonInteractiveTransport:
    return NonInteractiveTransport.__new__(NonInteractiveTransport)


@pytest.mark.parametrize("ask, marker", [
    (NullTransport().ask_user, "[ask_user: not available in non-interactive mode]"),
    (SdkTransport().ask_user, "[ask_user: not available in non-interactive mode]"),
    (build_compat_transport().ask_user, "[ask_user: not available in non-interactive mode]"),
    (_acp(return_value={"outcome": "cancelled"}).ask_user, ASK_USER_UNAVAILABLE_SENTINEL),
    (_acp(return_value={"outcome": "answered", "text": ""}).ask_user, ASK_USER_UNAVAILABLE_SENTINEL),
    (_acp(side_effect=RuntimeError("no such method")).ask_user, ASK_USER_UNAVAILABLE_SENTINEL),
    (None, "[ask_user: not available in non-interactive mode]"),
])
def test_marker_is_kept_and_explained(ask: Any, marker: str) -> None:
    assert AskUserTool(ask).execute("Delete old_notes.txt?") == f"{marker}\n{UNANSWERED_NOTE}"


@pytest.mark.parametrize("typed, marker", [
    ({"return_value": ""}, "(no response)"),
    ({"side_effect": EOFError}, "(user interrupted)"),
    ({"side_effect": KeyboardInterrupt}, "(user interrupted)"),
])
def test_cli_markers(monkeypatch: pytest.MonkeyPatch, typed: dict, marker: str) -> None:
    console = MagicMock()
    console.input.configure_mock(**typed)
    monkeypatch.setattr(cli_transport, "console", console)
    cli = MagicMock(current_status=None)
    result = AskUserTool(lambda q, **kw: cli_transport.ask_user(cli, q, **kw)).execute("Q?")
    assert result == f"{marker}\n{UNANSWERED_NOTE}"


def test_run_marker(monkeypatch: pytest.MonkeyPatch) -> None:
    transport = _run_transport()
    monkeypatch.setattr(transport, "record_rejection", lambda r: None)
    monkeypatch.setattr(transport, "_cancel", lambda r: None)
    result = AskUserTool(transport.ask_user).execute("Q?")
    assert result == f"[interaction_required]\n{UNANSWERED_NOTE}"


@pytest.mark.parametrize("answer", ["Red", "no", "the user is (user unavailable) today"])
def test_a_real_answer_is_unchanged(answer: str) -> None:
    assert AskUserTool(lambda q: answer).execute("Q?") == answer
    acp = _acp(return_value={"outcome": "answered", "text": answer})
    assert AskUserTool(acp.ask_user).execute("Q?") == answer


@pytest.mark.parametrize("blank", ["", "  \n"])
def test_a_blank_host_answer_is_no_answer(blank: str) -> None:
    transport = SdkTransport(ask_user=lambda q: blank)
    assert AskUserTool(transport.ask_user).execute("Q?") == f"(no response)\n{UNANSWERED_NOTE}"


def test_a_non_string_answer_passes_through() -> None:
    assert AskUserTool(lambda q: ["a", "b"]).execute("Q?") == ["a", "b"]
