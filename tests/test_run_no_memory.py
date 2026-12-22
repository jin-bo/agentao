"""``agentao run --no-memory`` / ``memory: false`` (#800).

The real CLI parser, pipeline and factory; only ``Agentao.chat`` is replaced.
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest

from agentao.agent import Agentao
from agentao.cli import run
from agentao.embedding import build_from_environment
from agentao.permissions import PermissionDecision

pytestmark = pytest.mark.usefixtures("isolated_cwd")


def _memory_root() -> Path:
    return Path.home() / ".agentao" / "memory"


def _tree() -> dict:
    root = _memory_root()
    return {p: p.read_bytes() if p.is_file() else None for p in root.rglob("*")}


def _run(monkeypatch, *flags: str, **spec) -> dict:
    """Run once; what the turn saw, taken inside ``chat``."""
    seen: dict = {}

    def chat(self, prompt, *args, **kwargs):
        user_md = str(_memory_root() / "user.md")
        seen["prompt"] = self._build_system_prompt()
        seen["decision"] = self.permission_engine.decide(
            "write_file", {"file_path": user_md, "content": "x", "append": True},
        )
        # What a successful compaction does.
        self._memory_manager.save_session_summary("NEW-SUMMARY", 100, 5)
        return "done"

    monkeypatch.setattr(Agentao, "chat", chat)
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps({"prompt": "hi", **spec})))
    assert run.execute(["--format", "json", *flags]) == 0
    return seen


@pytest.fixture
def saved_memory():
    """A user memory file, and a summary that an earlier session saved."""
    _memory_root().mkdir(parents=True)
    (_memory_root() / "user.md").write_text("- USER-FACT\n", encoding="utf-8")
    agent = build_from_environment()
    agent._memory_manager.save_session_summary("OLD-SUMMARY", 100, 5)
    agent.close()


@pytest.mark.parametrize("flags, spec", [
    (["--no-memory"], {}),
    ([], {"memory": False}),
    (["--no-memory"], {"memory": True}),  # the flag wins
])
def test_memory_off(monkeypatch, saved_memory, flags, spec):
    before = _tree()
    seen = _run(monkeypatch, *flags, **spec)
    for text in ("USER-FACT", "OLD-SUMMARY", str(_memory_root()), "Long-term Memory"):
        assert text not in seen["prompt"]
    assert seen["decision"] is not PermissionDecision.ALLOW
    assert _tree() == before


@pytest.mark.parametrize("spec", [{}, {"memory": True}])
def test_memory_stays_on_by_default(monkeypatch, saved_memory, spec):
    before = _tree()
    seen = _run(monkeypatch, **spec)
    for text in ("USER-FACT", "OLD-SUMMARY", str(_memory_root()), "Long-term Memory"):
        assert text in seen["prompt"]
    assert seen["decision"] is PermissionDecision.ALLOW
    assert _tree() != before


def test_memory_off_creates_nothing(monkeypatch):
    _run(monkeypatch, "--no-memory")
    assert not _memory_root().exists()
