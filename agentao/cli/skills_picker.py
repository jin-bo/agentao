"""``/skills`` checkbox picker — turn skills on or off from one list.

Each row is ``[x] name  description``. Typing filters the list, ↑/↓ move,
Space or Enter toggles the row under the cursor, Esc or Ctrl+C closes.

**Each toggle is saved at once.** It calls ``SkillManager.disable_skill`` /
``enable_skill``, the same calls ``/skills disable|enable`` makes, so the
cross-process lock, the atomic write, and the "a failed write changes
nothing" rule all come from the manager. The picker never writes
``skills_config.json`` itself. When the manager answers ``Error…`` the row
goes back to its old state and shows the message.

No model request runs while the picker is open, so saving per toggle costs
at most one rebuild of the cached prompt prefix, on the next turn.

The list itself (filter, cursor, keys) is ``list_picker.py``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from .list_picker import ListPickerModel, build_list_picker_app, one_line

#: Characters of a description shown on one row.
_DESC_CHARS = 80


@dataclass
class PickerRow:
    name: str
    description: str
    enabled: bool
    active: bool
    #: ``local`` (a discovered skill), ``mcp`` (an ``mcp:`` skill), or
    #: ``missing`` (a disabled name the last scan did not find, #270).
    kind: str
    note: str = ""


class SkillsPickerModel(ListPickerModel):
    """Rows, filter, cursor and toggles of the picker; no terminal I/O."""

    def __init__(self, manager: Any) -> None:
        self.manager = manager
        super().__init__(self._build_rows())
        self.initial: Dict[str, bool] = {r.name: r.enabled for r in self.rows}
        #: Names this picker toggled. The summary counts only these, so a
        #: change another process wrote (adopted on resync) is not reported
        #: as one made here.
        self.touched: set = set()

    # -- construction ---------------------------------------------------

    def _disabled(self) -> set:
        # ``or set()``: a host-injected manager may carry ``None`` here.
        return set(getattr(self.manager, "disabled_skills", None) or ())

    def _active(self) -> dict:
        return dict(getattr(self.manager, "active_skills", None) or {})

    def _build_rows(self) -> List[PickerRow]:
        available = dict(getattr(self.manager, "available_skills", None) or {})
        disabled = self._disabled()
        active = self._active()
        # A skill loaded by URI is active with no catalogue entry, and a
        # stale disabled name has neither — both must still be listed, or
        # the picker hides what ``/skills list`` shows.
        names = set(available) | disabled | {
            n for n in active if str(n).startswith("mcp:")
        }
        rows = []
        for name in sorted(names):
            info = available.get(name) or {}
            if name in available:
                kind = "mcp" if info.get("source_kind") == "mcp" else "local"
            elif name in active:
                kind = "mcp"
            else:
                kind = "missing"
            rows.append(PickerRow(
                name=name,
                description=one_line(info.get("description", "")),
                enabled=name not in disabled,
                active=name in active,
                kind=kind,
            ))
        return rows

    def matches(self, needle: str) -> List[int]:
        name_hits = [i for i, r in enumerate(self.rows) if needle in r.name.lower()]
        desc_hits = [
            i for i, r in enumerate(self.rows)
            if i not in name_hits and needle in r.description.lower()
        ]
        return name_hits + desc_hits

    # -- toggle ---------------------------------------------------------

    def enter(self) -> bool:
        self.toggle()
        return False

    def toggle(self) -> None:
        row = self.current_row()
        if row is None:
            return
        if row.kind == "missing" and row.enabled:
            # Cleared already. The manager refuses to disable a name the
            # scan did not find, with a message that lists every skill.
            row.note = "cleared; not found by the last scan, so it cannot be disabled here"
            return
        try:
            if row.enabled:
                result = self.manager.disable_skill(row.name)
            else:
                result = self.manager.enable_skill(row.name)
        except Exception as exc:  # a host manager may raise; the row stays put
            result = f"Error: {type(exc).__name__}: {exc}"
        result = str(result)
        if result.startswith("Error"):
            row.note = one_line(result)
            return
        row.note = ""
        self.touched.add(row.name)
        self._resync()

    def _resync(self) -> None:
        """Re-read state from the manager after a toggle.

        The manager adopts the whole set the file holds, so a disable
        another process wrote shows up here, and a disable deactivates an
        active skill — every row follows, not only the toggled one.
        """
        disabled = self._disabled()
        active = self._active()
        for r in self.rows:
            r.enabled = r.name not in disabled
            r.active = r.name in active

    # -- summary --------------------------------------------------------

    def changes(self) -> tuple:
        touched = [r for r in self.rows if r.name in self.touched]
        enabled = sum(
            1 for r in touched if r.enabled and not self.initial.get(r.name, True)
        )
        disabled = sum(
            1 for r in touched if not r.enabled and self.initial.get(r.name, True)
        )
        return enabled, disabled

    def summary(self) -> str:
        enabled, disabled = self.changes()

        def n(count: int) -> str:
            return f"{count} skill" + ("" if count == 1 else "s")

        if enabled and disabled:
            return f"Enabled {n(enabled)}, disabled {n(disabled)}."
        if enabled:
            return f"Enabled {n(enabled)}."
        if disabled:
            return f"Disabled {n(disabled)}."
        return ""

    # -- rendering ------------------------------------------------------

    def fragments(self) -> List[tuple]:
        """prompt_toolkit formatted-text fragments for the whole picker."""
        out: List[tuple] = [
            ("bold", "Enable/Disable Skills\n"),
            ("class:dim", "Turn skills on or off. Each change is saved at once.\n"),
        ]
        if self.query:
            out.append(("", f"Search: {self.query}\n"))
        else:
            out.append(("class:dim", "Type to search skills\n"))

        if not self.filtered:
            out.append(("class:dim", "  no matches\n"))
        window = self.window()
        for pos, idx in enumerate(window, start=self.scroll):
            r = self.rows[idx]
            selected = pos == self.cursor
            style = "class:selected" if selected else ""
            prefix = "›" if selected else " "
            mark = "x" if r.enabled else " "
            out.append((style, f"{prefix} [{mark}] {one_line(r.name)}"))
            tags = []
            if r.active:
                tags.append("active")
            if r.kind == "mcp":
                tags.append("mcp")
            if r.kind == "missing":
                tags.append("missing")
            if tags:
                out.append(("class:tag", f" ({', '.join(tags)})"))
            if r.note:
                out.append(("class:error", f"  {r.note}"))
            elif selected and r.active and r.enabled:
                out.append(("class:dim", "  disabling also deactivates it"))
            elif r.description:
                desc = r.description
                if len(desc) > _DESC_CHARS:
                    desc = desc[:_DESC_CHARS - 1] + "…"
                out.append(("class:dim", f"  {desc}"))
            out.append(("", "\n"))
        hidden = len(self.filtered) - len(window)
        if hidden > 0:
            out.append(("class:dim", f"  … {hidden} more\n"))
        out.append(("class:dim", "↑/↓ move · Space/Enter toggle · Esc close"))
        return out


def build_skills_picker_app(model: SkillsPickerModel, **app_kwargs: Any):
    return build_list_picker_app(model, space_enters=True, **app_kwargs)


def run_skills_picker(manager: Any) -> SkillsPickerModel:
    """Show the picker until closed; return the model for the summary.

    With no rows nothing is shown, and the caller says so.
    """
    model = SkillsPickerModel(manager)
    if model.rows:
        build_skills_picker_app(model).run()
    return model
