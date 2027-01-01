"""A list in the terminal: type to filter, ↑/↓ to move, Esc to close.

Shared by ``/skills`` (``skills_picker.py``, rows that toggle) and
``/sessions`` (``session_picker.py``, one row to choose). The model has no
prompt_toolkit import, so tests drive it without a terminal.
"""

from __future__ import annotations

from typing import Any, List, Optional

from ..security.terminal_text import sanitize_terminal_text

#: Rows shown at once; the window scrolls to keep the cursor in view.
MAX_VISIBLE_ROWS = 12


def one_line(text: Any) -> str:
    """Untrusted text (SKILL.md, a session file) as one clean display line."""
    return " ".join(sanitize_terminal_text(str(text or "")).split())


class ListPickerModel:
    """Filter, cursor and scroll over ``rows``; no terminal I/O."""

    def __init__(self, rows: List[Any]) -> None:
        self.rows = rows
        self.query = ""
        self.cursor = 0
        self.scroll = 0
        self.filtered: List[int] = list(range(len(rows)))

    def matches(self, needle: str) -> List[int]:
        """Indexes of the rows that hold ``needle`` (lowercase), best first."""
        raise NotImplementedError

    def enter(self) -> bool:
        """Act on the current row. Return whether the list closes."""
        raise NotImplementedError

    def fragments(self) -> List[tuple]:
        """prompt_toolkit formatted-text fragments for the whole list."""
        raise NotImplementedError

    def set_query(self, query: str) -> None:
        current = self.filtered[self.cursor] if self.filtered else None
        self.query = query
        needle = query.strip().lower()
        self.filtered = self.matches(needle) if needle else list(range(len(self.rows)))
        # Keep the cursor on the same row when it survives the filter.
        self.cursor = self.filtered.index(current) if current in self.filtered else 0
        self._clamp()

    def type_char(self, ch: str) -> None:
        self.set_query(self.query + ch)

    def backspace(self) -> None:
        if self.query:
            self.set_query(self.query[:-1])

    def move(self, delta: int) -> None:
        if not self.filtered:
            return
        self.cursor = (self.cursor + delta) % len(self.filtered)
        self._clamp()

    def _clamp(self) -> None:
        n = len(self.filtered)
        self.cursor = max(0, min(self.cursor, n - 1)) if n else 0
        if self.cursor < self.scroll:
            self.scroll = self.cursor
        elif self.cursor >= self.scroll + MAX_VISIBLE_ROWS:
            self.scroll = self.cursor - MAX_VISIBLE_ROWS + 1
        self.scroll = max(0, min(self.scroll, max(0, n - MAX_VISIBLE_ROWS)))

    def current_row(self) -> Optional[Any]:
        if not self.filtered:
            return None
        return self.rows[self.filtered[self.cursor]]

    def window(self) -> List[int]:
        return self.filtered[self.scroll:self.scroll + MAX_VISIBLE_ROWS]


def build_list_picker_app(
    model: ListPickerModel, *, space_enters: bool = False, **app_kwargs: Any,
):
    """The inline prompt_toolkit ``Application`` around ``model``.

    ``space_enters`` makes Space act like Enter; else it is a character of
    the search. ``app_kwargs`` passes ``input=`` / ``output=`` through, for
    tests.
    """
    from prompt_toolkit.application import Application
    from prompt_toolkit.data_structures import Point
    from prompt_toolkit.key_binding import KeyBindings
    from prompt_toolkit.keys import Keys
    from prompt_toolkit.layout import Layout
    from prompt_toolkit.layout.containers import Window
    from prompt_toolkit.layout.controls import FormattedTextControl
    from prompt_toolkit.styles import Style

    kb = KeyBindings()

    @kb.add("up")
    @kb.add("c-p")
    def _up(event):
        model.move(-1)

    @kb.add("down")
    @kb.add("c-n")
    def _down(event):
        model.move(1)

    @kb.add("enter")
    def _enter(event):
        if model.enter():
            event.app.exit()

    @kb.add("space")
    def _space(event):
        if not space_enters:
            model.type_char(" ")
        elif model.enter():
            event.app.exit()

    @kb.add("backspace")
    def _back(event):
        model.backspace()

    @kb.add("escape", eager=True)
    @kb.add("c-c")
    def _close(event):
        event.app.exit()

    @kb.add(Keys.Any)
    def _type(event):
        ch = event.data
        if ch and ch.isprintable() and not ch.isspace():
            model.type_char(ch)

    style = Style.from_dict({
        "dim": "#888888",
        "selected": "bold #00afff",
        "tag": "#5f87af",
        "error": "#ff5f5f",
    })

    def _selected_line() -> Point:
        """Where the current row is, so a short terminal scrolls to it."""
        y = 0
        for fragment_style, text in model.fragments():
            if fragment_style == "class:selected":
                return Point(x=0, y=y)
            y += text.count("\n")
        return Point(x=0, y=0)

    control = FormattedTextControl(
        model.fragments, show_cursor=False, get_cursor_position=_selected_line)
    return Application(
        layout=Layout(Window(content=control, dont_extend_height=True)),
        key_bindings=kb,
        style=style,
        full_screen=False,
        erase_when_done=True,
        **app_kwargs,
    )
