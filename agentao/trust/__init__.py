"""Project trust: whether a project's executable resources may load.

Design: ``docs/design/project-trust-gate.md``. Trust is per project
directory and covers the project's future updates. T1 provides the record
(:mod:`.record`) and the single decision every entry point asks
(:mod:`.decision`). No entry point consults it yet; wiring it in front of
MCP, plugins, ACP, skills and ``.env`` is T2 onward.
"""

from .decision import (
    GATED,
    TrustDecision,
    TrustMode,
    decide,
    gate_project_mcp,
    gated_resources,
    is_user_home,
    ProjectTrust,
    redecide,
    session_decision,
    find_project_root,
    resolve_project_root,
)
from .record import TrustRecord, TrustRecordError, project_key

__all__ = [
    "GATED",
    "TrustDecision",
    "TrustMode",
    "TrustRecord",
    "TrustRecordError",
    "decide",
    "gate_project_mcp",
    "gated_resources",
    "is_user_home",
    "project_key",
    "ProjectTrust",
    "redecide",
    "session_decision",
    "find_project_root",
    "resolve_project_root",
]
