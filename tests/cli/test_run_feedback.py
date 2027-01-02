"""The status line, the turn summary, the task list and the toolbar's width."""

import io
import re
from types import SimpleNamespace

import pytest
from rich.cells import cell_len
from rich.console import Console

from agentao.cli import input_loop, status_line, transport
from agentao.cli.commands import planning
from agentao.cli.display import DisplayController, _OutputBuffer
from agentao.cli.status_line import RunningTool, TurnStatus
from agentao.outcome import TurnOutcome
from agentao.permissions import PermissionMode
from agentao.transport import AgentEvent, EventType


@pytest.fixture
def clock(monkeypatch):
    now = SimpleNamespace(t=100.0)
    for module in (status_line, input_loop):
        monkeypatch.setattr(module, "monotonic", lambda: now.t)
    return now


@pytest.fixture
def screen(monkeypatch):
    buf = io.StringIO()
    console = Console(file=buf, width=100)
    for module in (input_loop, transport, planning):
        monkeypatch.setattr(module, "console", console)
    return buf


# ── status line ──────────────────────────────────────────────────────────────


def test_the_line_says_what_runs_and_for_how_long(clock):
    tools = []
    status = TurnStatus(lambda: tools)
    clock.t += 12
    assert status.line(80).plain == "Thinking… 12s · Ctrl+C to interrupt"
    status.writing = True
    assert status.line(80).plain == "Writing… 12s · Ctrl+C to interrupt"

    tools.append(RunningTool("$ pytest tests/", 104.0, "12 passed"))
    assert status.line(80).plain == "$ pytest tests/ · 8s · 12 passed"
    tools.append(RunningTool("→ read a.py", 110.0))
    assert status.line(80).plain == "$ pytest tests/ · 8s · +1 more · 12 passed"


def test_a_tool_left_by_an_earlier_turn_is_not_shown(clock):
    status = TurnStatus(lambda: [RunningTool("$ old", 50.0)])
    assert status.line(80).plain.startswith("Thinking…")


@pytest.mark.parametrize("width", [1, 8, 20, 40, 79])
@pytest.mark.parametrize("title, output", [
    ("$ echo " + "x" * 90, "y" * 200), ("$ 构建 " + "中" * 60, "文" * 90), ("$ a\n  b", ""),
], ids=["ascii", "wide", "two-lines"])
def test_the_line_fits_the_width_and_keeps_the_time(clock, width, title, output):
    status = TurnStatus(lambda: [RunningTool(title, 100.0, output)])
    clock.t += 8
    line = status.line(width).plain
    assert cell_len(line) <= width and "\n" not in line
    if width >= 20:
        assert " · 8s" in line
    if width >= 40 and output:
        assert output[:3] in line


def test_rich_draws_it_on_one_line(clock):
    buf = io.StringIO()
    console = Console(file=buf, width=40, force_terminal=True)
    status = TurnStatus(lambda: [RunningTool("$ " + "x" * 90, 100.0, "out")])
    with console.status(status):
        pass
    out = buf.getvalue()
    assert "$ xx" in out and "· out" in out
    # Rich ends the line once, when it stops, and then erases that one line.
    assert out.count("\n") == 1 and out.count("\x1b[1A") == 1


@pytest.mark.parametrize("chunks, last", [
    (["one\ntwo\n\n"], "two"),
    (["one\n", "tw", "o"], "two"),
    (["10%\r", "50%\r"], "50%"),
    (["ok\n", "\x1b[0m\n"], "ok"),
    (["\x1b]0;title\x07\x1b[32mgreen\x1b[0m\n"], "green"),
    ([""], ""),
])
def test_the_buffer_remembers_the_last_line(chunks, last):
    buffer = _OutputBuffer()
    for chunk in chunks:
        buffer.feed(chunk)
    assert buffer.last_line == last


def _cli(**more):
    cli = SimpleNamespace(
        markdown_mode=True, _pending_text=[], _plain_stream=None, _turn_status=TurnStatus(),
        current_status=SimpleNamespace(update=lambda _: None, start=lambda: None, stop=lambda: None),
        **more)
    cli.display = DisplayController(Console(file=io.StringIO()), lambda: None)
    return cli


def _send(cli, kind, **data):
    transport.emit_event(cli, AgentEvent(kind, data))


def test_text_means_writing_until_the_next_call_or_tool(screen):
    cli = _cli()
    line = cli._turn_status
    _send(cli, EventType.LLM_TEXT, chunk="\n")
    assert line.writing is False, "a blank piece is not an answer"
    for kind, data in (
        (EventType.TURN_START, {}),
        (EventType.TOOL_START, {"tool": "glob", "args": {}, "call_id": "1"}),
        (EventType.LLM_RETRY, {}),
    ):
        _send(cli, EventType.LLM_TEXT, chunk="text")
        assert line.writing is True
        _send(cli, kind, **data)
        assert line.writing is False


def test_the_display_lists_the_running_tools(screen):
    cli = _cli()
    for n in "12":
        _send(cli, EventType.TOOL_START, tool="run_shell_command",
              args={"command": f"run[{n}]\x1b[2J"}, call_id=n)
    _send(cli, EventType.TOOL_OUTPUT, chunk="going\n", call_id="2")
    assert [(t.title, t.last_line) for t in cli.display.running_tools()] == [
        ("$ run[1][2J", ""), ("$ run[2][2J", "going")]
    _send(cli, EventType.TOOL_COMPLETE, call_id="1", status="ok")
    assert len(cli.display.running_tools()) == 1


def test_a_sub_agents_tool_is_shown_in_place_of_the_agent(screen):
    cli = _cli()
    _send(cli, EventType.TOOL_START, tool="agent_code_reviewer", args={"task": "look"}, call_id="p")
    assert [t.title for t in cli.display.running_tools()] == ["▶ code-reviewer  look"]
    _send(cli, EventType.TOOL_START, tool="[code-reviewer 1/9] run_shell_command",
          args={"command": "pytest"}, call_id="c", child_task_id="x")
    assert [t.title for t in cli.display.running_tools()] == ["[code-reviewer 1/9] $ pytest"]
    _send(cli, EventType.TOOL_COMPLETE, call_id="c", status="ok", child_task_id="x")
    assert [t.title for t in cli.display.running_tools()] == ["▶ code-reviewer  look"]


# ── turn summary ─────────────────────────────────────────────────────────────


def outcome(status="ok", reason=None, tools=0):
    return TurnOutcome("text", status, reason, tools)


@pytest.mark.parametrize("last, line", [
    (outcome(tools=4), "Done · 26s · 4 tool calls"),
    (outcome(tools=1), "Done · 26s · 1 tool call"),
    (outcome(), "Done · 26s"),
    (outcome(reason="max_iterations", tools=4), "Stopped · 26s · max_iterations"),
    (outcome(status="cancelled"), "Stopped · 26s · cancelled"),
    (None, "26s"),
    (SimpleNamespace(status="ok"), "26s"),
])
def test_a_long_turn_ends_with_a_summary(screen, last, line):
    cli = SimpleNamespace(agent=SimpleNamespace(last_turn=last))
    input_loop._print_turn_summary(cli, 26.4, outcome())
    assert screen.getvalue() == line + "\n"


def test_an_outcome_from_before_the_turn_says_nothing_about_it(screen):
    old = outcome(tools=4)
    input_loop._print_turn_summary(SimpleNamespace(agent=SimpleNamespace(last_turn=old)), 26, old)
    assert screen.getvalue() == "26s\n"


def test_a_short_turn_or_an_agent_without_outcomes(screen):
    cli = SimpleNamespace(agent=SimpleNamespace())
    input_loop._print_turn_summary(cli, 10, None)
    assert screen.getvalue() == ""
    input_loop._print_turn_summary(cli, 11, None)
    assert screen.getvalue() == "11s\n"


# ── task list ────────────────────────────────────────────────────────────────


def _todos(n, running=1):
    return [{"content": f"task{i}.", "status": "in_progress" if i < running else "completed"}
            for i in range(n)]


def _todo_cli():
    return _cli(agent=SimpleNamespace(todo_tool=SimpleNamespace(get_todos=lambda: _todos(3))))


@pytest.mark.parametrize("tool, status, shown", [
    ("todo_write", "ok", True),
    ("todo_write", "error", False),
    ("glob", "ok", False),
])
def test_the_list_is_shown_after_a_todo_write(screen, tool, status, shown):
    _send(_todo_cli(), EventType.TOOL_COMPLETE, tool=tool, call_id="1", status=status)
    assert ("Task List (2/3 completed)" in screen.getvalue()) is shown


def test_a_sub_agents_todo_write_does_not_show_the_sessions_list(screen):
    """Through the real forwarder: its completion has the tool name without a label."""
    from agentao.agents.tools._wrapper import AgentToolWrapper

    cli = _todo_cli()
    wrapper = SimpleNamespace(
        _event_sink=lambda event: transport.emit_event(cli, event), _definition={"name": "coder"})
    forward = AgentToolWrapper._make_forwarder(wrapper, 9, child_task_id="child-1")
    data = {"tool": "todo_write", "call_id": "1"}
    forward(AgentEvent(EventType.TOOL_START, {**data, "args": {}}))
    forward(AgentEvent(EventType.TOOL_COMPLETE, {**data, "status": "ok"}))
    assert "Task List" not in screen.getvalue()


def test_a_long_list_shows_the_work_in_progress(screen):
    planning.print_todos(_todos(11), brief=True)
    out = screen.getvalue()
    assert "(10/11 completed)" in out and "task0." in out and "task5." not in out
    assert "/todos shows the whole list" in out

    planning.print_todos(_todos(11))
    assert "task5." in screen.getvalue()


# ── toolbar width ────────────────────────────────────────────────────────────


@pytest.fixture
def bar(monkeypatch, tmp_path):
    folder = tmp_path / "目录目录"
    folder.mkdir()
    monkeypatch.chdir(folder)
    task = {"agent_name": "worker", "status": "pending"}
    cli = SimpleNamespace(
        agent=SimpleNamespace(
            bg_store=SimpleNamespace(list_current=lambda: [task]),
            get_current_model=lambda: "model", llm=SimpleNamespace(extra_body=None)),
        current_provider="", current_mode=PermissionMode.READ_ONLY, _cached_ctx_pct=12.0,
        _acp_manager=SimpleNamespace(interactions=SimpleNamespace(pending_count=1)),
    )

    def draw(width):
        monkeypatch.setattr(input_loop, "_terminal_width", lambda: width)
        return re.sub(r"\x1b\[[0-9;]*m", "", input_loop.get_status_toolbar(cli).value).split("\n")
    return draw


def test_the_bar_drops_parts_in_order(bar):
    order = ["目录目录", "model", "bg 1", "ctx", "ACP"]  # first to go, first
    full = cell_len(bar(300)[1])
    dropped = []
    for width in range(full, 0, -1):
        rule, status = bar(width)
        assert cell_len(rule) == width
        assert "read-only" in status
        gone = [name for name in order if name not in status]
        assert gone == order[:len(gone)]
        assert cell_len(status) <= width or gone == order
        dropped.append(len(gone))
    assert dropped[0] == 0 and dropped[1] == 0 and dropped[-1] == 5  # it shortens first
