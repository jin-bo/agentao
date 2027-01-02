"""What the CLI says about background sub-agents, in one place.

The bottom bar, the spinner, ``/agent status``, ``/agents`` and the notices
all name a task and its state the same way. Only the display: the records of
``BackgroundTaskStore`` and the model's ``check_background_agent`` keep their
own words.
"""

from __future__ import annotations

from time import time
from typing import TYPE_CHECKING, Any, Dict, List, NamedTuple, Optional, Tuple

from rich.text import Text

from ._globals import console
from .list_picker import one_line
from .status_line import fmt_elapsed

if TYPE_CHECKING:
    from .app import AgentaoCLI

ACTIVE = ("pending", "running")


class TaskState(NamedTuple):
    mark: str
    label: str
    style: str


_STATES = {
    "pending": TaskState("◌", "starting", "dim"),
    "running": TaskState("○", "running", "yellow"),
    "completed": TaskState("✓", "done", "green"),
    "cancelled": TaskState("⊘", "cancelled", "dim"),
    "failed": TaskState("✗", "failed", "red"),
}
#: A ``failed`` record that has a reason: it ran and stopped short, which is
#: not a crash.
UNFINISHED = TaskState("◑", "unfinished", "yellow")


def task_state(task: Dict[str, Any]) -> TaskState:
    status = task.get("status")
    if status == "failed" and task.get("incomplete_reason"):
        return UNFINISHED
    return _STATES.get(status, _STATES["failed"])


def task_time(task: Dict[str, Any]) -> str:
    """How long it ran, or has run; empty when it did not start."""
    started = task.get("started_at")
    if not started:
        return ""
    return fmt_elapsed(max((task.get("finished_at") or time()) - started, 0))


def in_display_order(tasks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Active tasks first, as they were started; then the last finished first."""
    active = [t for t in tasks if t.get("status") in ACTIVE]
    ended = [t for t in tasks if t.get("status") not in ACTIVE]
    active.sort(key=lambda t: t.get("created_at") or 0)
    ended.sort(key=lambda t: t.get("finished_at") or 0, reverse=True)
    return active + ended


def count_states(tasks: List[Dict[str, Any]]) -> Text:
    """``1 running · 2 done``: only the states that occur."""
    found = [task_state(t) for t in tasks]
    parts = [
        Text(f"{found.count(state)} {state.label}", style=state.style)
        for state in (*_STATES.values(), UNFINISHED) if state in found
    ]
    return Text(" · ").join(parts)


def _current_tasks(cli: AgentaoCLI) -> List[Dict[str, Any]]:
    """This conversation's tasks, and any still running. Never raises."""
    try:
        tasks = cli.agent.bg_store.list_current()
    except Exception:
        return []
    return tasks if isinstance(tasks, list) else []


def active_count(cli: AgentaoCLI) -> int:
    return sum(t.get("status") in ACTIVE for t in _current_tasks(cli))


def notice_snapshot(cli: AgentaoCLI) -> Optional[Tuple[bool, int]]:
    """``(a notice waits, push sequence)``, or ``None`` if it cannot be read."""
    snapshot = getattr(getattr(cli.agent, "bg_store", None), "_notification_snapshot", None)
    if snapshot is None:
        return None
    try:
        answer = snapshot()
    except Exception:
        return None
    # Check the answer, not the attribute: a store that merely *has* the
    # method must also return the documented shape.
    if not (isinstance(answer, tuple) and len(answer) == 2):
        return None
    pending, sequence = answer
    if type(pending) is not bool or type(sequence) is not int:
        return None
    return pending, sequence


def toolbar_text(cli: AgentaoCLI) -> str:
    """``bg 3 running``, ``bg 3 running · update``, ``bg update`` or nothing.

    ``update``: a task ended and the agent has not read the notice yet.
    """
    parts = []
    running = active_count(cli)
    if running:
        parts.append(f"{running} running")
    notices = notice_snapshot(cli)
    if notices is not None and notices[0]:
        parts.append("update")
    return "bg " + " · ".join(parts) if parts else ""


def print_line(line: Text) -> None:
    """Print ``line`` on one row."""
    console.print(line, no_wrap=True, overflow="ellipsis")


def finished_line(cli: AgentaoCLI) -> Optional[Text]:
    """Name the tasks that ended since the last call; ``None`` if none did."""
    told = getattr(cli, "_bg_told", None)
    if told is None:
        told = cli._bg_told = set()
    ended = [
        t for t in in_display_order(_current_tasks(cli))
        if t.get("status") not in ACTIVE and t["id"] not in told
    ]
    if not ended:
        return None
    told.update(t["id"] for t in ended)
    state = task_state(ended[0])
    line = Text("⟳ ", style="dim").append(f"{one_line(ended[0]['id'])} ")
    line.append(state.label, style=state.style)
    if len(ended) > 1:
        line.append(f" · +{len(ended) - 1} more")
    return line.append(f" · {one_line(ended[0].get('task'))}")


def watch_launches(cli: AgentaoCLI) -> None:
    """Print a receipt with the id for each background sub-agent that starts.

    The event comes on the launching thread, after the record is made, so the
    id leads to the record. It covers ``/agent bg`` and the model's calls.

    A host's runtime may have no observer method: it is not in the
    ``agent_factory`` contract (``app.py::_REQUIRED_AGENT_ATTRS``). The CLI
    then starts without receipts.
    """
    observe = getattr(cli.agent, "add_host_event_observer", None)
    if not callable(observe):
        return

    def on_host_event(event: Any) -> None:
        if getattr(event, "event_type", None) != "subagent_lifecycle" or event.phase != "spawned":
            return
        task_id = event.parent_task_id  # a foreground run has none
        task = cli.agent.bg_store.get(task_id) if task_id else None
        if task is not None:
            print_line(Text.assemble(
                ("↗ Started bg ", "dim"), (one_line(task_id), "cyan"),
                f"  {one_line(task.get('agent_name'))}",
                (f"  {one_line(task.get('task'))}", "dim"),
            ))

    observe(on_host_event)
