"""What the CLI shows of background sub-agents: start, progress, end."""

import io
import re
import threading
from types import SimpleNamespace

import pytest
from rich.cells import cell_len
from rich.console import Console

from agentao.agents.bg_store import BackgroundTaskStore
from agentao.cli import bg_tasks, input_loop, transport
from agentao.cli._globals import custom_theme
from agentao.cli.commands_ext import agents as agents_cmd
from agentao.cli.display import DisplayController
from agentao.cli.status_line import RunningTool, TurnStatus
from agentao.permissions import PermissionMode
from agentao.transport import AgentEvent, EventType


@pytest.fixture
def screen(monkeypatch):
    """Everything printed, on a screen of ``screen.width`` columns."""
    buf = io.StringIO()
    console = Console(file=buf, width=100, theme=custom_theme)
    for module in (bg_tasks, agents_cmd, transport, input_loop):
        monkeypatch.setattr(module, "console", console)
    return SimpleNamespace(console=console, text=buf.getvalue)


@pytest.fixture
def store():
    return BackgroundTaskStore(max_concurrent=None)


@pytest.fixture
def cli(store):
    return SimpleNamespace(
        agent=SimpleNamespace(
            bg_store=store, get_current_model=lambda: "model",
            llm=SimpleNamespace(extra_body=None)),
        current_provider="", current_mode=PermissionMode.WORKSPACE_WRITE, _cached_ctx_pct=18.0,
        _acp_manager=None, _bg_auto_wake=True, _bg_consecutive_wakes=0, _staged_images=[],
        _bg_last_wake_sequence=0,
    )


def start(store, task_id, task="task", name="worker"):
    store.register(task_id, name, task)
    store.mark_running(task_id)


def end(store, task_id, status="completed", **kw):
    store.update(task_id, status=status, **kw)


# ── states ───────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("record, label", [
    ({"status": "pending"}, "starting"),
    ({"status": "running"}, "running"),
    ({"status": "completed"}, "done"),
    ({"status": "cancelled"}, "cancelled"),
    ({"status": "failed"}, "failed"),
    ({"status": "failed", "incomplete_reason": "max_iterations"}, "unfinished"),
    ({"status": "new one"}, "failed"),
])
def test_one_name_for_each_state(record, label):
    assert bg_tasks.task_state(record).label == label


def test_an_unfinished_task_reads_the_same_everywhere(cli, store, screen):
    start(store, "a1")
    end(store, "a1", "failed", incomplete_reason="max_iterations", error="out of turns", result="R")
    for args in ("status", "dashboard", "status a1"):
        agents_cmd.handle_agent_command(cli, args)
    assert screen.text().count("unfinished") == 4  # the dashboard counts it too
    assert "failed" not in screen.text()
    assert "Run record" in screen.text() and "Partial" not in screen.text()


# ── the bottom bar ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("width", [48, 80, 120])
def test_the_bar_keeps_the_count_in_any_width(cli, store, monkeypatch, width):
    monkeypatch.setattr(input_loop, "_terminal_width", lambda: width)
    for i in range(6):
        start(store, f"t{i}", name="codebase-investigator")
    bar = re.sub(r"\x1b\[[0-9;]*m", "", input_loop.get_status_toolbar(cli).value).split("\n")[1]
    assert ("bg 6" if width == 48 else "bg 6 running") in bar
    assert "ctx 18%" in bar and cell_len(bar) <= width


@pytest.mark.parametrize("width, shown", [
    (48, "workspace-write │ ctx 18% │ bg 3 │ ACP 1"),
    (120, "ctx 18% │ agentao │ bg 3 running │ ⏳ 1 ACP interaction(s)"),
])
def test_the_bar_shortens_before_it_drops(cli, store, monkeypatch, tmp_path, width, shown):
    (tmp_path / "agentao").mkdir()
    monkeypatch.chdir(tmp_path / "agentao")
    monkeypatch.setattr(input_loop, "_terminal_width", lambda: width)
    cli._acp_manager = SimpleNamespace(interactions=SimpleNamespace(pending_count=1))
    for i in range(3):
        start(store, f"t{i}")
    bar = re.sub(r"\x1b\[[0-9;]*m", "", input_loop.get_status_toolbar(cli).value).split("\n")[1]
    assert shown in " ".join(bar.split()) and cell_len(bar) <= width


def test_the_bar_says_when_an_update_waits(cli, store):
    assert bg_tasks.toolbar_text(cli) == ""
    start(store, "a1")
    start(store, "a2")
    end(store, "a1", result="R")
    assert bg_tasks.toolbar_text(cli) == "bg 1 running · update"
    end(store, "a2", result="R")
    assert bg_tasks.toolbar_text(cli) == "bg update"
    store.drain_notifications()
    assert bg_tasks.toolbar_text(cli) == ""


def test_a_store_that_cannot_answer_shows_nothing():
    def broken():
        raise RuntimeError
    for bad in (None, SimpleNamespace(list_current=broken, _notification_snapshot=broken),
                SimpleNamespace(list_current=lambda: 3, _notification_snapshot=lambda: (1, 2))):
        assert bg_tasks.toolbar_text(SimpleNamespace(agent=SimpleNamespace(bg_store=bad))) == ""


# ── the spinner ──────────────────────────────────────────────────────────────


def test_the_spinner_counts_background_agents():
    tools: list = []
    line = TurnStatus(lambda: tools, lambda: 3)
    assert line.line(80).plain == "Thinking… 0s · Ctrl+C to interrupt · bg 3"
    tools += [RunningTool("$ " + "x" * 90, line.started), RunningTool("b", line.started)]
    text = line.line(60).plain
    assert text.endswith("· 0s · +1 more · bg 3") and cell_len(text) <= 60
    assert "bg" not in TurnStatus().line(80).plain


# ── /agents ──────────────────────────────────────────────────────────────────


def rows(store, width):
    buf = io.StringIO()
    Console(file=buf, width=width, theme=custom_theme).print(agents_cmd._dashboard(store.list(), width))
    return buf.getvalue().splitlines()


@pytest.mark.parametrize("width", [48, 60, 80, 120])
def test_the_task_is_visible_in_any_width(store, width):
    start(store, "37cf5090", "核对入口路由", "codebase-investigator")
    start(store, "249de63c", "检查通知隔离", "codebase-investigator")
    end(store, "249de63c", "failed", incomplete_reason="max_iterations")
    out = rows(store, width)
    assert out[0].strip() == "Background agents · 1 running · 1 unfinished"
    assert "Ctrl+C back" in out[1]
    first, second = out[3:]
    assert first.startswith("37cf5090  ○ running") and "核对入口路由" in first
    assert second.startswith("249de63c  ◑ unfinished") and "检查通知" in second
    assert ("codebase-investigator" in first) is (width >= 80)
    assert ("max_iterations" in second) is (width >= 110)
    assert max(map(cell_len, out)) <= width


def test_the_active_task_is_first_however_old(store):
    start(store, "old")
    for i in range(24):
        start(store, f"n{i}")
        end(store, f"n{i}")
        store._tasks[f"n{i}"]["finished_at"] = 1000.0 + i
    store.register("new", "worker", "task")
    order = [t["id"] for t in bg_tasks.in_display_order(store.list())]
    assert order[:4] == ["old", "new", "n23", "n22"]


def test_the_dashboard_refreshes_until_nothing_runs(cli, store, screen, monkeypatch):
    store.register("a1", "worker", "task")  # only pending
    naps = []

    def nap(seconds):
        naps.append(seconds)
        if len(naps) == 2:
            end(store, "a1")
    monkeypatch.setattr("time.sleep", nap)
    agents_cmd.handle_agent_command(cli, "dashboard")
    assert len(naps) == 2 and "✓ done" in screen.text()


# ── text from outside ────────────────────────────────────────────────────────

HOSTILE = "a [/x] [abc]\x1b[2J\nb"


@pytest.mark.parametrize("args", [
    "status [/x]", "cancel [/x]", "delete [/x]", "bg [/x] task", "[/x] task", "[/x]",
])
def test_what_the_user_typed_is_shown_as_it_is(cli, screen, args):
    def get(name):
        raise KeyError(name)
    cli.agent.tools = SimpleNamespace(get=get)
    cli.agent.agent_manager = None
    agents_cmd.handle_agent_command(cli, args)
    assert "[/x]" in screen.text()


@pytest.mark.parametrize("status, extra", [
    ("completed", {}), ("cancelled", {}), ("failed", {}), ("failed", {"incomplete_reason": "x"}),
])
def test_a_record_is_shown_as_plain_text(cli, store, screen, status, extra):
    start(store, "a1", HOSTILE, name="[/n]")
    end(store, "a1", status, result=HOSTILE, error=HOSTILE, **extra)
    for args in ("status", "dashboard", "status a1"):
        agents_cmd.handle_agent_command(cli, args)
    bg_tasks.print_line(bg_tasks.finished_line(cli))
    assert "\x1b" not in screen.text()
    assert screen.text().count("a [/x] [abc][2J b") >= 4


def test_half_of_an_emoji_does_not_break_the_terminal(cli, store, screen, monkeypatch):
    """Rich keeps text it cannot encode, so every later print would fail too."""
    out = io.TextIOWrapper(io.BytesIO(), encoding="utf-8")
    monkeypatch.setattr(screen.console, "file", out)
    start(store, "a1", "bad \ud83d text")
    end(store, "a1", "failed", error="x \ud83d")
    for args in ("status", "dashboard", "status a1"):
        agents_cmd.handle_agent_command(cli, args)
    bg_tasks.print_line(bg_tasks.finished_line(cli))
    out.flush()
    assert out.buffer.getvalue().decode().count("bad ? text") == 4


# ── start and end ────────────────────────────────────────────────────────────


@pytest.fixture
def launched(tmp_path, monkeypatch, screen):
    """A real agent whose sub-agents wait, with the CLI's receipt attached."""
    from agentao.agents.tools._wrapper import AgentToolWrapper
    from agentao.embedding import build_from_environment

    gate = threading.Event()

    def build(self, **kw):
        gate.wait(10)
        raise RuntimeError("stub")
    monkeypatch.setattr(AgentToolWrapper, "_build_sub_agent", build)
    for key, value in (("API_KEY", "x"), ("BASE_URL", "http://127.0.0.1:9/v1"), ("MODEL", "m")):
        monkeypatch.setenv(f"OPENAI_{key}", value)
    agent = build_from_environment(working_directory=tmp_path, enable_builtin_agents=True)
    cli = SimpleNamespace(agent=agent)
    bg_tasks.watch_launches(cli)
    yield cli
    gate.set()
    agent.close()


def test_each_launch_prints_one_receipt_with_its_id(launched, screen):
    for task in ("核对入口路由", "检查 [/x] 隔离"):
        agents_cmd.handle_agent_command(launched, f"bg codebase-investigator {task}")
    ids = [t["id"] for t in launched.agent.bg_store.list_current()]
    assert len(ids) == 2
    assert screen.text().splitlines() == [
        f"↗ Started bg {ids[0]}  codebase-investigator  核对入口路由",
        f"↗ Started bg {ids[1]}  codebase-investigator  检查 [/x] 隔离",
    ]


def test_a_host_runtime_without_observers_still_starts():
    """The method is not in the ``agent_factory`` contract."""
    bg_tasks.watch_launches(SimpleNamespace(agent=SimpleNamespace()))


def event(kind, **data):
    return AgentEvent(kind, {"tool": "agent_worker", "call_id": "c", **data})


@pytest.mark.parametrize("background", [True, False])
def test_a_background_call_has_no_header_but_its_failure_shows(screen, background):
    display = DisplayController(screen.console, lambda: None)
    args = {"task": "look", "run_in_background": background}
    display.on_event(event(EventType.TOOL_START, args=args))
    assert ("▶ worker" in screen.text()) is not background
    display.on_event(event(EventType.TOOL_COMPLETE, status="ok", duration_ms=1))
    assert "✓" not in screen.text()
    display.on_event(event(EventType.TOOL_START, args=args))
    display.on_event(event(EventType.TOOL_COMPLETE, status="error", duration_ms=1, error="full"))
    assert "✗ ▶ worker  look" in screen.text() and "full" in screen.text()


def test_the_end_of_a_task_is_told_once(cli, store, screen):
    start(store, "a1", "first")
    assert bg_tasks.finished_line(cli) is None
    end(store, "a1")
    injected = AgentEvent(EventType.BACKGROUND_NOTIFICATION_INJECTED, {"note_count": 1})
    transport.emit_event(cli, injected)
    transport.emit_event(cli, injected)
    assert screen.text() == "⟳ a1 done · first\n"
    for task_id in ("a2", "a3"):
        start(store, task_id, task_id)
        end(store, task_id, "failed", incomplete_reason="x")
    store._tasks["a3"]["finished_at"] += 1
    assert bg_tasks.finished_line(cli).plain == "⟳ a3 unfinished · +1 more · a3"


def test_a_task_of_an_earlier_conversation_is_not_told(cli, store):
    start(store, "a1")
    store.start_new_conversation()
    end(store, "a1")
    assert bg_tasks.finished_line(cli) is None
