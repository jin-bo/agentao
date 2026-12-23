"""Unused since 0.6.1, removed in 0.7.0: kept so that old imports still work.

Enter plan mode with ``Agentao.set_permission_mode("plan")``
(``docs/design/plan-mode-retirement.md`` §5).
"""

from .session import PlanPhase, PlanSession

__all__ = ["PlanPhase", "PlanSession"]
