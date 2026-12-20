"""Session id binding and plugin loading for ACP sessions (#748).

Design: ``docs/design/acp-plugins.md`` §3.2–§3.3. Both helpers run once per
session, after the factory returns the agent and before history is restored,
skills are re-activated or ``SessionStart`` fires: ``session/new``, and
``session_load.py::_instantiate_loaded_session`` (``session/load`` and the
startup ``--resume``).
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Optional

if TYPE_CHECKING:
    from agentao.embedding.plugins.register import PluginLoadReport
    from .server import AcpServer

logger = logging.getLogger(__name__)

__all__ = ["bind_session_id", "load_session_plugins"]


def bind_session_id(agent: Any, session_id: str, *, context: str) -> None:
    """Make *session_id* the agent's session id, for events and hook payloads.

    An agent with ``_adopt_session_id`` (an ``Agentao``) gets it through
    that method, which sets the id the tool hooks read too. Its
    ``RuntimeError`` (an id already adopted, or a turn already started) is a
    real bug for an agent the factory just returned, so it propagates and the
    session fails. A host factory must therefore not adopt the id itself.

    Any other agent is duck-typed (a host's own class, or a test double). It
    keeps the old best effort: set ``_session_id``, and the tool runner's
    copy when there is one; a failure is logged.
    """
    adopt = getattr(agent, "_adopt_session_id", None)
    if callable(adopt):
        adopt(session_id)
        return
    try:
        agent._session_id = session_id
        runner = getattr(agent, "tool_runner", None)
        if runner is not None:
            runner._session_id = session_id
    except Exception:
        logger.exception("acp: %s could not bind session id %s to agent", context, session_id)


def load_session_plugins(
    server: "AcpServer", agent: Any, *, default_factory: bool, context: str,
) -> Optional["PluginLoadReport"]:
    """Load plugins onto a session's agent; the report, or ``None`` when none
    were loaded.

    Only for an agent the default factory built: a host-injected factory
    decides for itself, and calls ``register_plugins`` if it wants plugins.
    ``agentao --acp --no-plugins`` turns it off, and ``--plugin-dir`` adds
    inline plugin directories. Project plugins follow the session's trust
    decision (``agent.project_trust``).

    A failure of one plugin that cannot cost a hook (discovery, an MCP name
    clash, a skill or agent that does not load in a plugin without hooks) is
    recorded in the report; the session starts. A hooks file that fails as a
    whole (#760), or a skill or agent that does not load in a plugin with
    hooks (#761), raises ``PluginFailClosedError``: going on would run the
    plugin without its hooks, a guard among them. That error, and any other
    exception that escapes the loader, propagates and fails the session,
    which closes the agent, as the interactive CLI fails to start.
    """
    if not default_factory or not getattr(server, "load_plugins", True):
        return None
    from agentao.embedding.plugins.register import register_plugins

    report = register_plugins(agent, inline_dirs=getattr(server, "plugin_dirs", ()))
    # Withheld project plugins are a discovery warning. Under ACP they are
    # only logged: no ``session/update`` notice (design §7).
    for w in report.discovery_warnings:
        logger.info("acp: %s plugin discovery: %s", context, w)
    for e in report.discovery_errors:
        logger.warning("acp: %s plugin discovery error: %s", context, e)
    if report.plugins:
        logger.info(
            "acp: %s loaded %d plugin(s), %d hook rule(s)",
            context,
            sum(1 for _n, _r, ok in report.plugins if ok),
            len(report.hook_rules),
        )
    return report
