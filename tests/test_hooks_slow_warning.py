"""A hook that succeeds slowly gets one warning (failures were already logged)."""

from __future__ import annotations

import logging
import sys

from agentao.plugins.hooks import PluginHookDispatcher
from agentao.plugins.hooks import _dispatcher as dispatcher_mod
from agentao.plugins.models import ParsedHookRule

_LOGGER = dispatcher_mod.logger.name


def _rule() -> ParsedHookRule:
    return ParsedHookRule(
        event="UserPromptSubmit",
        hook_type="command",
        command=sys.executable,
        args=["-c", "pass"],
        timeout=30,
    )


def _slow_warnings(caplog) -> list[str]:
    return [
        r.getMessage() for r in caplog.records
        if r.name == _LOGGER and "hook took" in r.getMessage()
    ]


def test_a_slow_success_is_logged(monkeypatch, caplog, tmp_path):
    monkeypatch.setattr(dispatcher_mod, "_SLOW_HOOK_SECONDS", 0.0)
    caplog.set_level(logging.WARNING, logger=_LOGGER)

    proc, failure = PluginHookDispatcher(cwd=tmp_path)._run_subprocess(_rule(), {})

    assert proc is not None and proc.returncode == 0 and failure is None
    [message] = _slow_warnings(caplog)
    assert message.startswith("UserPromptSubmit hook took ")
    assert "(timeout 30s)" in message and sys.executable in message


def test_a_fast_success_is_not_logged(caplog, tmp_path):
    caplog.set_level(logging.WARNING, logger=_LOGGER)

    proc, failure = PluginHookDispatcher(cwd=tmp_path)._run_subprocess(_rule(), {})

    assert proc is not None and failure is None
    assert _slow_warnings(caplog) == []
