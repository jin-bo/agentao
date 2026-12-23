"""Plan drafts: save, finalize, reject, archive."""

from datetime import datetime
from pathlib import Path
from typing import List, Optional

from .session import PlanPhase, PlanSession


class PlanController:
    """The draft and approval of a ``/plan`` session.

    It holds no permissions: whether the session is planning is the engine's
    to say, and ``agentao/cli/plan_mode.py`` switches it.
    """

    def __init__(self, session: PlanSession):
        self._session = session

    @property
    def session(self) -> PlanSession:
        return self._session

    def enter(self) -> None:
        """Start a draft session."""
        self._session.phase = PlanPhase.ACTIVE

    # ------------------------------------------------------------------
    # Draft management
    # ------------------------------------------------------------------

    def save_draft(self, content: str) -> str:
        """Archive existing plan file, write new draft, return ``draft_id``."""
        self._archive_plan()
        draft_id = datetime.now().strftime("%Y%m%d%H%M%S")
        self._session.draft = content
        self._session.draft_id = draft_id
        # Persist to disk
        self._session.current_plan_path.parent.mkdir(parents=True, exist_ok=True)
        file_content = self._build_plan_file_content(content)
        self._session.current_plan_path.write_text(file_content, encoding="utf-8")
        return draft_id

    def auto_save_response(self, response: str) -> bool:
        """Save response text as draft if it looks like a plan document.

        Called by CLI after each plan-mode turn where the model did NOT call
        plan_save itself.  Returns True if auto-save occurred.
        """
        if not response or not response.strip():
            return False
        # Heuristic: treat as a plan if the response contains at least one
        # Markdown heading that looks like a plan section.
        import re
        plan_headings = {"context", "objective", "approach", "verification",
                         "critical files", "assumptions", "risks", "open questions"}
        found = {h.lower() for h in re.findall(r"^##\s+(.+)$", response, re.MULTILINE)}
        if found & plan_headings:
            self.save_draft(response)
            return True
        return False

    def show_draft(self) -> Optional[str]:
        """Return current plan text (from session or disk)."""
        if self._session.draft is not None:
            return self._session.draft
        if self._session.current_plan_path.exists():
            return self._session.current_plan_path.read_text(encoding="utf-8")
        return None

    # ------------------------------------------------------------------
    # Finalize / Approval
    # ------------------------------------------------------------------

    def finalize(self, draft_id: str) -> None:
        """Mark the current draft as ready for user approval.

        Raises ``ValueError`` if *draft_id* does not match the current draft
        (stale finalize attempt).
        """
        if self._session.draft_id is None:
            raise ValueError("No draft has been saved yet.  Call plan_save first.")
        if draft_id != self._session.draft_id:
            raise ValueError(
                f"Stale draft_id '{draft_id}' — current draft is '{self._session.draft_id}'.  "
                "Save a new draft with plan_save and retry."
            )
        # Re-write plan file with "Awaiting Approval" status header
        if self._session.draft and self._session.current_plan_path.exists():
            try:
                self._session.current_plan_path.write_text(
                    self._build_plan_file_content(self._session.draft, status="Awaiting Approval"),
                    encoding="utf-8",
                )
            except OSError:
                pass  # best-effort; approval flow still proceeds
        self._session.phase = PlanPhase.APPROVAL_PENDING
        self._session._approval_requested = True

    def reject_approval(self) -> None:
        """User rejected the plan.  Return to ACTIVE so the model can continue."""
        # Revert plan file status header from "Awaiting Approval" back to "Draft"
        if self._session.draft and self._session.current_plan_path.exists():
            try:
                self._session.current_plan_path.write_text(
                    self._build_plan_file_content(self._session.draft, status="Draft"),
                    encoding="utf-8",
                )
            except OSError:
                pass
        self._session.phase = PlanPhase.ACTIVE
        self._session._approval_requested = False

    # ------------------------------------------------------------------
    # Archive / Clear
    # ------------------------------------------------------------------

    def archive_and_clear(self) -> None:
        """Archive the plan file and end the draft session."""
        self._archive_plan()
        if self._session.current_plan_path.exists():
            self._session.current_plan_path.unlink()
        self._session.reset()

    # ------------------------------------------------------------------
    # History
    # ------------------------------------------------------------------

    def list_history(self, limit: int = 10) -> List[Path]:
        """Return archived plan files, most recent first."""
        hist = self._session.history_dir
        if not hist.exists():
            return []
        return sorted(hist.glob("*.md"), reverse=True)[:limit]

    # ------------------------------------------------------------------
    # Private helpers (migrated from cli.py)
    # ------------------------------------------------------------------

    @staticmethod
    def _build_plan_file_content(response_text: str, status: str = "Draft") -> str:
        """Wrap plan text in a file header with timestamp and status."""
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        return (
            f"# Agentao Plan\n\n"
            f"_Saved: {now} · Status: {status}_\n\n"
            f"---\n\n{response_text.strip()}\n"
        )

    def _archive_plan(self) -> Optional[Path]:
        """Copy plan file into plan-history/ before it is overwritten.

        Returns the archive path, or None if the file did not exist.
        """
        plan_file = self._session.current_plan_path
        if not plan_file.exists():
            return None
        try:
            self._session.history_dir.mkdir(parents=True, exist_ok=True)
            ts = datetime.now().strftime("%Y%m%d-%H%M%S")
            dest = self._session.history_dir / f"{ts}.md"
            dest.write_text(plan_file.read_text(encoding="utf-8"), encoding="utf-8")
            return dest
        except Exception:
            return None
