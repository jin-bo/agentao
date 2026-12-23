"""The state of the draft workflow that 0.6.1 removed. Nothing reads it.

Whether an agent is planning is the permission engine's ``active_mode`` to say
(``docs/design/plan-mode-retirement.md`` §4.1).
"""

import warnings
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Optional


def warn_plan_session_ignored(*, stacklevel: int) -> None:
    """Say that ``plan_session=`` does nothing. ``stacklevel`` as from the caller."""
    warnings.warn(
        "plan_session= is ignored since 0.6.1 and will be removed in 0.7.0. To "
        'enter plan mode, call agent.set_permission_mode("plan").',
        DeprecationWarning,
        stacklevel=stacklevel + 1,
    )


class PlanPhase(Enum):
    """Host-side plan mode phases (3-state FSM).

    RESEARCH / CLARIFY / FINALIZE live in the system prompt as model
    collaboration guidance — they are NOT tracked here.
    """
    INACTIVE = "inactive"
    ACTIVE = "active"
    APPROVAL_PENDING = "approval_pending"


@dataclass
class PlanSession:
    """A plan draft and where its approval stood. No effect on the runtime."""

    phase: PlanPhase = PlanPhase.INACTIVE
    draft: Optional[str] = None
    draft_id: Optional[str] = None
    current_plan_path: Path = field(default_factory=lambda: Path(".agentao/plan.md"))
    history_dir: Path = field(default_factory=lambda: Path(".agentao/plan-history"))
    pre_plan_mode: Optional[object] = None
    pre_plan_allow_all: bool = False
    _approval_requested: bool = field(default=False, repr=False)

    # ------------------------------------------------------------------
    # Queries
    # ------------------------------------------------------------------

    @property
    def is_active(self) -> bool:
        return self.phase != PlanPhase.INACTIVE

    # ------------------------------------------------------------------
    # One-shot approval flag
    # ------------------------------------------------------------------

    def consume_approval_request(self) -> bool:
        """Return *True* exactly once after ``plan_finalize`` fires.

        The CLI calls this after each agent turn.  Prevents repeated
        "Execute?" prompts when the phase is APPROVAL_PENDING but the
        approval was already presented.
        """
        if self._approval_requested:
            self._approval_requested = False
            return True
        return False

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def reset(self) -> None:
        """Clear all state back to INACTIVE."""
        self.phase = PlanPhase.INACTIVE
        self.draft = None
        self.draft_id = None
        self.pre_plan_mode = None
        self.pre_plan_allow_all = False
        self._approval_requested = False
