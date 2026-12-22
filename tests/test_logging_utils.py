import logging

from agentao import logging_utils
from agentao.logging_utils import info_once


class _Collect(logging.Handler):
    def __init__(self):
        super().__init__()
        self.seen: list[str] = []

    def emit(self, record):
        self.seen.append(record.getMessage())


def _isolated_logger(monkeypatch, name: str) -> logging.Logger:
    """A named logger cut off from the root, restored after the test."""
    log = logging.getLogger(name)
    monkeypatch.setattr(log, "propagate", False)
    monkeypatch.setattr(log, "level", logging.INFO)
    # Assigning ``level`` skips the logger's ``isEnabledFor`` cache; reset it.
    log.setLevel(logging.INFO)
    return log


def test_info_once_logs_each_key_once(monkeypatch):
    log = _isolated_logger(monkeypatch, "agentao.test.info_once")
    handler = _Collect()
    log.addHandler(handler)
    try:
        info_once(log, "test:a", "note %s", "a")
        info_once(log, "test:a", "note %s", "a")
        info_once(log, "test:b", "note %s", "b")
    finally:
        log.removeHandler(handler)
    assert handler.seen == ["note a", "note b"]


def test_info_once_with_no_handler_to_reach_is_not_spent(monkeypatch):
    """A note emitted before any handler exists is not counted as logged:
    the first emit that a handler can receive is the one that counts."""
    log = _isolated_logger(monkeypatch, "agentao.test.info_once_unattached")
    info_once(log, "test:unattached", "note")
    assert "test:unattached" not in logging_utils._INFO_ONCE_KEYS

    handler = _Collect()
    log.addHandler(handler)
    try:
        info_once(log, "test:unattached", "note")
        info_once(log, "test:unattached", "note")
    finally:
        log.removeHandler(handler)
    assert handler.seen == ["note"]
