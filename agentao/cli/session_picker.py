"""``/sessions`` list — choose a saved session to resume.

Typing filters by title or id, Enter chooses, Esc or Ctrl+C closes and
changes nothing. Resuming is the caller's job.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .list_picker import ListPickerModel, build_list_picker_app, one_line


class SessionPickerModel(ListPickerModel):
    """``list_sessions`` entries, newest first."""

    def __init__(self, sessions: List[Dict[str, Any]], current: Optional[str] = None) -> None:
        super().__init__(sessions)
        self.current = current
        self.chosen: Optional[Dict[str, Any]] = None

    def matches(self, needle: str) -> List[int]:
        return [
            i for i, s in enumerate(self.rows)
            if any(needle in one_line(s.get(key)).lower()
                   for key in ("title", "session_id", "id"))
        ]

    def enter(self) -> bool:
        self.chosen = self.current_row()
        return self.chosen is not None

    def fragments(self) -> List[tuple]:
        from ..embedding.sessions import format_session_time_local
        from .commands._session_match import session_key

        out: List[tuple] = [("bold", "Resume a saved session\n")]
        if self.query:
            out.append(("", f"Search: {self.query}\n"))
        else:
            out.append(("class:dim", "Type to search by title or id\n"))
        if not self.filtered:
            out.append(("class:dim", "  no matches\n"))
        window = self.window()
        for pos, idx in enumerate(window, start=self.scroll):
            s = self.rows[idx]
            key = session_key(s)
            selected = pos == self.cursor
            saved = one_line(format_session_time_local(s.get("timestamp")))
            # A legacy file has no session id, and its whole name is needed.
            short = one_line(key if key == s["id"] else key[:8])
            out.append((
                "class:selected" if selected else "",
                f"{'›' if selected else ' '} {short}  {one_line(s.get('title')) or '(no title)'}",
            ))
            if self.current and key == self.current:
                out.append(("class:tag", " (current)"))
            out.append(("class:dim", f"  {saved} · {s.get('message_count', 0)} messages\n"))
        hidden = len(self.filtered) - len(window)
        if hidden > 0:
            out.append(("class:dim", f"  … {hidden} more\n"))
        out.append(("class:dim", "↑/↓ move · Enter resume · Esc close"))
        return out


def pick_session(
    sessions: List[Dict[str, Any]], current: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Show the list until closed; return the chosen entry, or ``None``."""
    model = SessionPickerModel(sessions, current)
    build_list_picker_app(model).run()
    return model.chosen
