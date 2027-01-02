"""The spinner's text during a turn, computed on every refresh.

One renderable for the whole turn, so no tool needs a timer thread: Rich asks
for the line, and the line reads the clock and the running tools.
"""

from __future__ import annotations

from dataclasses import dataclass
from time import monotonic
from typing import TYPE_CHECKING, Callable, Sequence

from rich.cells import cell_len
from rich.text import Text

if TYPE_CHECKING:
    from rich.console import Console, ConsoleOptions, RenderResult
    from rich.status import Status

    from .app import AgentaoCLI


def fmt_elapsed(seconds: float) -> str:
    """``0s``, ``59s``, ``1m 05s``, ``1h 02m 03s`` — codex's status-line form."""
    secs = int(seconds)
    if secs < 60:
        return f"{secs}s"
    if secs < 3600:
        return f"{secs // 60}m {secs % 60:02d}s"
    return f"{secs // 3600}h {secs % 3600 // 60:02d}m {secs % 60:02d}s"


@dataclass(frozen=True)
class RunningTool:
    """What the line shows of a tool. Both texts have no control characters."""

    title: str
    started: float
    last_line: str = ""


def _cut(text: str, width: int) -> str:
    """``text`` on one line, cut to ``width`` display columns."""
    line = Text(" ".join(text.split()))
    line.truncate(max(width, 1), overflow="ellipsis")
    return line.plain


class TurnStatus:
    """``Thinking… 12s``, ``Writing… 14s`` or the tool that runs."""

    def __init__(
        self,
        running: Callable[[], Sequence[RunningTool]] = list,
        background: Callable[[], int] = int,
    ) -> None:
        self.started = monotonic()
        self.writing = False
        self._running = running
        self._background = background

    def __rich_console__(self, console: Console, options: ConsoleOptions) -> RenderResult:
        yield self.line(options.max_width)

    def line(self, width: int) -> Text:
        # Oldest first. One left by an earlier turn that was cut off is not ours.
        tools = [t for t in self._running() if t.started >= self.started]
        background = self._background()
        bg = f" · bg {background}" if background else ""
        if not tools:
            line = Text.assemble(
                ("Writing…" if self.writing else "Thinking…", "bold yellow"),
                (f" {fmt_elapsed(monotonic() - self.started)} · Ctrl+C to interrupt{bg}", "dim"),
            )
        else:
            first = tools[0]
            clock = f" · {fmt_elapsed(monotonic() - first.started)}"
            if len(tools) > 1:
                clock += f" · +{len(tools) - 1} more"
            clock += bg
            # The clock always fits; a long command leaves the output half.
            room = width - cell_len(clock)
            output = " ".join(first.last_line.split())
            title = _cut(first.title, room - min(cell_len(output) + 3, room // 2) if output else room)
            line = Text(title + clock, style="dim")
            room -= cell_len(title) + 3
            if output and room > 0:
                line.append(" · " + _cut(output, room))
        line.truncate(width, overflow="ellipsis")
        line.no_wrap = True
        return line


def start_turn_status(cli: AgentaoCLI) -> TurnStatus:
    """Start the spinner of a new turn."""
    from ._globals import console
    from .bg_tasks import active_count

    display = getattr(cli, "display", None)
    line = TurnStatus(
        list if display is None else display.running_tools, lambda: active_count(cli),
    )
    cli._turn_status = line
    cli.current_status = console.status(line, spinner="dots")
    cli.current_status.start()
    return line


def show_turn_status(cli: AgentaoCLI, status: Status | None = None) -> None:
    """Back to ``Thinking…``, also from the text of a compaction."""
    line = getattr(cli, "_turn_status", None)
    status = status or cli.current_status
    if isinstance(line, TurnStatus) and status is not None:
        line.writing = False
        status.update(line)
