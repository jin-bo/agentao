"""Project trust: which of a project's executable entries may load.

Design: ``docs/design/project-trust-gate.md``. T1 provides the trust record
(:mod:`.record`), keyed fingerprints (:mod:`.fingerprint`) and the single
decision every entry point asks (:mod:`.decision`). No entry point consults
it yet; wiring it in front of MCP, plugins, ACP and ``.env`` is T2 to T4.
"""

from .decision import (
    EntryVerdict,
    PluginSource,
    ProjectEntry,
    TrustDecision,
    TrustMode,
    approve,
    collect_entries,
    decide,
    gate_project_mcp,
)
from .fingerprint import FingerprintError, TrustKeyError
from .record import KINDS, Approval, ProjectRecord, TrustRecord, TrustRecordError, project_key

__all__ = [
    "KINDS",
    "Approval",
    "EntryVerdict",
    "FingerprintError",
    "PluginSource",
    "ProjectEntry",
    "ProjectRecord",
    "TrustDecision",
    "TrustKeyError",
    "TrustMode",
    "TrustRecord",
    "TrustRecordError",
    "approve",
    "collect_entries",
    "decide",
    "gate_project_mcp",
    "project_key",
]
