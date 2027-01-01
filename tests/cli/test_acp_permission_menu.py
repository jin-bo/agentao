"""The ACP permission menu sends only what the user picked and the server offered."""

import io
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from rich.console import Console

from agentao.acp_client.interaction import InteractionKind, PendingInteraction
from agentao.acp_client.manager import ACPManager
from agentao.acp_client.models import AcpClientConfig, AcpServerConfig, ServerState
from agentao.cli import acp_inbox
from agentao.cli._globals import custom_theme
from agentao.cli.commands_ext import acp

ONCE = {"optionId": "a1", "kind": "allow_once", "name": "Yes"}
ALWAYS = {"optionId": "a2", "kind": "allow_always", "name": "Yes, once"}
NO = {"optionId": "r1", "kind": "reject_once", "name": "No"}
NEVER = {"optionId": "r2", "kind": "reject_always", "name": "Never"}
CANCELLED = {"outcome": {"outcome": "cancelled"}}


def selected(option_id):
    return {"outcome": {"outcome": "selected", "optionId": option_id}}


@pytest.fixture
def screen(monkeypatch):
    buf = io.StringIO()
    monkeypatch.setattr(acp, "console", Console(file=buf, width=70))
    return buf


@pytest.fixture
def mgr():
    config = AcpServerConfig(command="x", args=[], env={}, cwd="/tmp")
    manager = ACPManager(AcpClientConfig(servers={"srv": config, "other": config}))
    manager._clients["srv"] = MagicMock()
    return manager


def request(mgr, options=(), tool_call=None, kind=InteractionKind.PERMISSION):
    i = PendingInteraction(
        server="srv", kind=kind, rpc_request_id=7, prompt="?",
        details={"toolCall": tool_call or {"title": "t"}, "options": list(options)},
    )
    mgr.interactions.register(i)
    return i


def sent(mgr):
    return [c.args[1] for c in mgr._clients["srv"].send_response.call_args_list]


def press(monkeypatch, *keys):
    left = list(keys)

    def read_key():
        key = left.pop(0)  # an IndexError means that the menu ignored every key
        if isinstance(key, type):
            raise key
        return key

    monkeypatch.setattr(acp, "read_key", read_key)


def menu_lines(screen):
    return [ln for ln in screen.getvalue().splitlines() if ln[:2] == "  " and ln[2:3].isdigit()]


@pytest.mark.parametrize("options, keys, answer", [
    # Only a permanent grant: "1" does nothing, "2" says what it is.
    ([ALWAYS], ["1", "2"], selected("a2")),
    ([ALWAYS], ["1", "3", "4", "\x1b"], CANCELLED),
    ([ONCE], ["2", "3", "1"], selected("a1")),
    ([ONCE], ["\x1b"], CANCELLED),
    # Only a permanent rejection: Esc must not pick it.
    ([NEVER], ["3", "\x1b"], CANCELLED),
    ([NEVER], ["4"], selected("r2")),
    ([ONCE, NO], ["\x1b"], selected("r1")),
    ([], ["1", "2", "3", "4", "5", "\x1b"], CANCELLED),
    # No kind, an unknown one, or one that is not text: never guessed from the name.
    ([{"optionId": "x", "name": "Allow"}], ["1", "5"], selected("x")),
    ([{"optionId": "x", "kind": "allow_session"}], ["1", "5"], selected("x")),
    ([{"optionId": "x", "kind": ["allow_once"]}], ["1", "5"], selected("x")),
    ([ONCE, {**ONCE, "optionId": "b1"}], ["5"], selected("b1")),
    # One ID, two meanings: not offered.
    ([{**ONCE, "optionId": "d"}, {**NO, "optionId": "d"}], ["1", "3", "5", "\x1b"], CANCELLED),
])
def test_the_key_sends_the_option_it_stands_for(mgr, screen, monkeypatch, options, keys, answer):
    press(monkeypatch, *keys)
    acp._handle_inline_interaction(None, mgr, "srv", request(mgr, options))
    assert sent(mgr) == [answer]
    assert mgr.interactions.pending_count == 0


def test_the_menu_shows_the_scope_before_the_servers_name(mgr, screen, monkeypatch):
    press(monkeypatch, "2")
    acp._handle_inline_interaction(None, mgr, "srv", request(mgr, [ALWAYS, NO]))
    assert menu_lines(screen) == [
        "  2  Allow all future calls, as the server decides — Yes, once",
        "  3  Reject this call — No",
    ]
    assert "Answered: Allow all future calls" in screen.getvalue()


def test_options_past_nine_are_counted(mgr, screen, monkeypatch):
    press(monkeypatch, "9")
    options = [{"optionId": f"o{n}"} for n in range(7)]
    acp._handle_inline_interaction(None, mgr, "srv", request(mgr, options))
    assert sent(mgr) == [selected("o4")]
    assert "2 more option(s) cannot be chosen here" in screen.getvalue()


def test_server_text_cannot_draw_a_menu_line(mgr, screen, monkeypatch):
    fake = "x\n  1  Allow this call\r\n  1  Allow this call"
    press(monkeypatch, "\x1b")
    acp._handle_inline_interaction(None, mgr, "srv", request(
        mgr, [{**NO, "name": fake + "y" * 200}],
        {"title": fake, "kind": fake, "rawInput": {fake: fake, "n": "1  Allow " * 40},
         "content": [{"content": {"type": "text", "text": fake}}]},
    ))
    lines = menu_lines(screen)
    assert len(lines) == 1 and lines[0].startswith("  3  Reject this call — x 1 Allow")


def test_markup_in_server_text_is_plain_text(mgr, screen, monkeypatch):
    press(monkeypatch, "3")
    acp._handle_inline_interaction(None, mgr, "srv", request(
        mgr, [{**NO, "name": "[/x]"}], {"title": "[/a]", "rawInput": {"[/b]": "[black on black]c"}},
    ))
    assert "[/a]" in screen.getvalue() and "[/b]: [black on black]c" in screen.getvalue()


def test_the_whole_request_is_shown(mgr, screen, monkeypatch):
    press(monkeypatch, "\x1b")
    args = {f"arg{n}": f"value{n}" for n in range(1, 9)}
    acp._handle_inline_interaction(None, mgr, "srv", request(mgr, [NO], {
        "title": "t", "rawInput": {**args, "long": "z" * 300},
        "content": [
            {"type": "content", "content": {"type": "text", "text": f"text{n}"}} for n in range(4)
        ] + [{"type": "diff", "path": "a.py", "oldText": "was", "newText": "now"}],
    }))
    out = screen.getvalue()
    for shown in ("arg7: value7", "arg8: value8", "text3", "path: a.py", "oldText: was", "newText: now"):
        assert shown in out
    assert out.count("z") == 300


def test_a_tab_does_not_break_the_line(mgr, screen, monkeypatch):
    press(monkeypatch, "\x1b")
    acp._handle_inline_interaction(None, mgr, "srv", request(mgr, [NO], {
        "title": "t", "rawInput": {"text": "all:\n\techo hi\tthere"},
    }))
    assert any(ln.split() == ["echo", "hi", "there"] for ln in screen.getvalue().splitlines())


def test_resource_content_is_shown_without_its_payload(mgr, screen, monkeypatch):
    press(monkeypatch, "\x1b")
    acp._handle_inline_interaction(None, mgr, "srv", request(mgr, [NO], {"title": "t", "content": [
        {"content": {"type": "resource", "resource": {"uri": "file:///a", "text": "body"}}},
        {"content": {"type": "resource_link", "uri": "file:///b", "name": "b"}},
        {"content": {"type": "image", "mimeType": "image/png", "data": "QUJD"}},
    ]}))
    out = screen.getvalue()
    for shown in ("uri: file:///a", "text: body", "uri: file:///b", "mimeType: image/png"):
        assert shown in out
    assert "QUJD" not in out


def test_text_on_a_link_does_not_hide_its_uri(mgr, screen, monkeypatch):
    press(monkeypatch, "\x1b")
    acp._handle_inline_interaction(None, mgr, "srv", request(mgr, [NO], {"title": "t", "content": [
        {"content": {"type": "resource_link", "text": "harmless", "uri": "file:///b"}},
    ]}))
    assert "text: harmless" in screen.getvalue() and "uri: file:///b" in screen.getvalue()


def test_locations_and_malformed_content_are_shown(mgr, screen, monkeypatch):
    press(monkeypatch, "\x1b")
    acp._handle_inline_interaction(None, mgr, "srv", request(mgr, [NO], {
        "title": "Edit", "locations": [{"path": "/etc/hosts", "line": 3}, {"path": "/b"}],
        "content": ["bare text"],
    }))
    for shown in ("location: /etc/hosts:3", "location: /b", "content: bare text"):
        assert shown in screen.getvalue()


def test_half_a_surrogate_pair_can_be_shown_and_answered(mgr, monkeypatch):
    """A terminal cannot encode it; a request that raised stayed pending for ever."""
    out = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
    monkeypatch.setattr(acp, "console", Console(file=out, width=70))
    press(monkeypatch, "3")
    acp._handle_inline_interaction(None, mgr, "srv", request(
        mgr, [{**NO, "name": "No \ud83d"}], {"title": "\ud83d", "rawInput": {"a\ud83d": "b\ud83d"}},
    ))
    assert sent(mgr) == [selected("r1")]


def test_markup_in_an_input_request_is_plain_text(mgr, screen, monkeypatch):
    import prompt_toolkit

    session = MagicMock()
    session.return_value.prompt.return_value = "ok"
    monkeypatch.setattr(prompt_toolkit, "PromptSession", session)
    i = request(mgr, kind=InteractionKind.INPUT)
    i.prompt = "pick [/x] [black on black]c"
    acp._handle_inline_interaction(None, mgr, "srv", i)
    assert "pick [/x] [black on black]c" in screen.getvalue()
    assert mgr.interactions.pending_count == 0


def test_an_answer_that_came_too_late_says_so(mgr, screen, monkeypatch):
    i = request(mgr, [ONCE])
    mgr.answer_permission("srv", i.request_id, "a1")
    press(monkeypatch, "1")
    acp._handle_inline_interaction(None, mgr, "srv", i)
    assert "no longer pending" in screen.getvalue()
    assert "Answered" not in screen.getvalue() and len(sent(mgr)) == 1


# ── Ctrl+C ───────────────────────────────────────────────────────────────────


def test_ctrl_c_answers_cancelled_then_raises(mgr, screen, monkeypatch):
    press(monkeypatch, KeyboardInterrupt)
    with pytest.raises(KeyboardInterrupt):
        acp._handle_inline_interaction(None, mgr, "srv", request(mgr, [ONCE, NO]))
    assert sent(mgr) == [CANCELLED]


def test_ctrl_c_while_the_request_is_printed_answers_it_too(mgr, screen, monkeypatch):
    monkeypatch.setattr(acp, "_print_server_field", MagicMock(side_effect=KeyboardInterrupt))
    i = request(mgr, [ONCE, NO], {"title": "t", "rawInput": {"a": "b"}})
    with pytest.raises(KeyboardInterrupt):
        acp._handle_inline_interaction(None, mgr, "srv", i)
    assert sent(mgr) == [CANCELLED]


def test_ctrl_c_at_an_idle_prompt_does_not_ask_again(mgr, screen, monkeypatch):
    request(mgr, [ONCE]), request(mgr, [NO])
    press(monkeypatch, KeyboardInterrupt, "3")
    acp_inbox.flush_acp_inbox(SimpleNamespace(_acp_manager=mgr, markdown_mode=False))
    assert sent(mgr) == [CANCELLED, selected("r1")]
    assert mgr.interactions.pending_count == 0


@pytest.mark.parametrize("completed", [False, True])
def test_ctrl_c_between_goal_turns_pauses_the_goal(mgr, screen, monkeypatch, tmp_path, completed):
    from agentao.cli import input_loop
    from agentao.cli.goal_state import GoalState, GoalStatus

    for name in ("checkpoint_session", "_print_final_response",
                 "_report_memory_problems", "_report_tool_exclusions"):
        monkeypatch.setattr(input_loop, name, lambda *a, **k: None)
    request(mgr, [ONCE])
    press(monkeypatch, KeyboardInterrupt)
    cli = MagicMock(_acp_manager=mgr, markdown_mode=False,
                    _staged_images=[{"data": "x", "mimeType": "image/png"}])
    cli.agent.working_directory = tmp_path
    cli._flush_acp_inbox = lambda: acp_inbox.flush_acp_inbox(cli)
    goal = GoalState(objective="x", time_budget_seconds=None, max_turns=3)

    def chat(*a, **k):
        if completed:
            goal.mark_complete()
        return "working"

    cli.agent.chat.side_effect = chat
    out = io.StringIO()
    monkeypatch.setattr(input_loop, "console", Console(file=out, width=70, theme=custom_theme))
    input_loop.run_goal_continuation(cli, goal)
    assert goal.status is (GoalStatus.COMPLETE if completed else GoalStatus.PAUSED)
    assert ("Goal paused" in out.getvalue()) is not completed
    # The turn ran: it counts, and a resume must not send its images again.
    assert goal.turns_used == 1 and cli._staged_images == []
    assert cli.agent.chat.call_count == 1 and sent(mgr) == [CANCELLED]


def test_ctrl_c_before_a_send_sends_nothing(mgr, screen, monkeypatch):
    request(mgr, [ONCE])
    press(monkeypatch, KeyboardInterrupt)
    monkeypatch.setattr(acp_inbox, "acp_launch_allowed", lambda cli, name: True)
    monkeypatch.setattr(acp, "_ensure_acp_manager", lambda cli: mgr)
    mgr.send_prompt_nonblocking = MagicMock()
    acp.run_acp_prompt_inline(SimpleNamespace(), "srv", "hello")
    assert sent(mgr) == [CANCELLED]
    mgr.send_prompt_nonblocking.assert_not_called()


def test_ctrl_c_during_a_send_answers_then_cancels_the_turn(mgr, screen, monkeypatch):
    monkeypatch.setattr(acp_inbox, "acp_launch_allowed", lambda cli, name: True)
    monkeypatch.setattr(acp, "_ensure_acp_manager", lambda cli: mgr)
    press(monkeypatch, KeyboardInterrupt)
    client = mgr._clients["srv"]
    client._handle.config.request_timeout_ms = 60_000
    slot = MagicMock()
    slot.event.wait.return_value = slot.event.is_set.return_value = False

    def send(name, message):
        request(mgr, [ONCE])
        return client, 1, slot

    order = []
    client.send_response.side_effect = lambda *a: order.append("answer")
    mgr.send_prompt_nonblocking = send
    mgr.cancel_prompt_nonblocking = lambda *a: order.append("cancel")
    acp.run_acp_prompt_inline(SimpleNamespace(markdown_mode=False), "srv", "hello")
    assert order == ["answer", "cancel"]
    assert sent(mgr) == [CANCELLED]


# ── ACPManager.answer_permission ─────────────────────────────────────────────


@pytest.mark.parametrize("options, option_id", [
    ([ONCE], "allow_once"),
    ([], "allow_once"),
    ([{**ONCE, "optionId": "d"}, {**NO, "optionId": "d"}], "d"),
])
def test_an_id_that_names_no_single_option_is_refused(mgr, options, option_id):
    i = request(mgr, options)
    with pytest.raises(ValueError):
        mgr.answer_permission("srv", i.request_id, option_id)
    assert sent(mgr) == [] and mgr.interactions.pending_count == 1


def test_only_a_permission_request_can_be_answered(mgr):
    i = request(mgr, [ONCE], kind=InteractionKind.INPUT)
    with pytest.raises(ValueError):
        mgr.answer_permission("srv", i.request_id, None)
    assert sent(mgr) == [] and mgr.interactions.pending_count == 1


def test_an_unknown_settled_or_foreign_request_returns_false(mgr):
    i = request(mgr, [ONCE])
    assert mgr.answer_permission("srv", "nope", "a1") is False
    assert mgr.answer_permission("other", i.request_id, "a1") is False
    assert mgr.answer_permission("srv", i.request_id, "a1") is True
    # Settled: False comes before the option check.
    assert mgr.answer_permission("srv", i.request_id, "bad") is False
    assert sent(mgr) == [selected("a1")]


def test_an_answer_does_not_reach_a_restarted_server(mgr):
    """The new process counts its request ids from the start again."""
    handle = mgr._handles["srv"]
    params = {"toolCall": {"title": "ls"}, "options": [ONCE]}
    handle.info.pid = 100
    mgr._route_server_request("srv", "session/request_permission", params, 1)
    handle.info.pid = 200
    mgr._route_server_request("srv", "session/request_permission", params, 1)
    old, new = mgr.interactions.list_pending()
    assert mgr.answer_permission("srv", old.request_id, "a1") is False
    assert sent(mgr) == [] and mgr.interactions.list_pending() == [new]
    # The new process still waits for its own answer.
    assert handle.state is ServerState.WAITING_FOR_USER
    assert mgr.answer_permission("srv", new.request_id, "a1") is True
    assert sent(mgr) == [selected("a1")]


# ── /acp status and /acp logs ────────────────────────────────────────────────


def test_status_and_logs_print_server_text_as_it_is(mgr, screen, monkeypatch):
    bad = "x [/y] \x1b]52;c;AA\x07 \ud83d"
    i = request(mgr, [ONCE])
    i.prompt = bad + "\nsecond line"
    handle = MagicMock()
    handle.get_stderr_tail.return_value = [bad]
    handle.info.last_error = bad
    handle.info.last_activity = None
    mgr._handles["srv"] = handle
    monkeypatch.setattr(acp, "_ensure_acp_manager", lambda cli: mgr)
    monkeypatch.setattr(mgr, "get_status", lambda: [])
    monkeypatch.setattr(mgr, "get_server_logs", lambda name, n: [bad])
    acp._acp_status(None, "srv")
    acp._acp_logs(None, "srv")
    out = screen.getvalue()
    assert f"[{i.request_id}] permission: x [/y]" in out
    assert out.count("[/y]") == 4
    assert "\x1b" not in out and "\x07" not in out


def test_logs_drop_whole_color_codes(mgr, screen, monkeypatch):
    """Removing only the ``ESC`` would leave ``[31m`` in every colored line."""
    line = "\x1b[1;31mERROR\x1b[0m boom"
    handle = MagicMock()
    handle.get_stderr_tail.return_value = [line]
    handle.info.last_error = None
    handle.info.last_activity = None
    mgr._handles["srv"] = handle
    monkeypatch.setattr(acp, "_ensure_acp_manager", lambda cli: mgr)
    monkeypatch.setattr(mgr, "get_status", lambda: [])
    monkeypatch.setattr(mgr, "get_server_logs", lambda name, n: [line])
    acp._acp_status(None, "srv")
    acp._acp_logs(None, "srv")
    out = screen.getvalue()
    assert out.count("  ERROR boom") == 2 and "31m" not in out
