"""``/context`` names where the project instructions came from.

Only the first of ``AGENTAO.md`` / ``AGENTS.md`` is read, once, at construction.
A user asking "why did the model do that" needs to know which file it got and
whether a second one was passed over; the line is built from what was recorded
at construction, not from a fresh look at the disk.
"""

from pathlib import Path
from types import SimpleNamespace

import pytest

from agentao import Agentao
from agentao.cli.commands import context as context_cmd

# Agentao here writes to the process cwd: see ``isolated_cwd`` in conftest.py.
pytestmark = pytest.mark.usefixtures("isolated_cwd")


def _context(monkeypatch, before=None, **kwargs) -> str:
    lines: list[str] = []
    monkeypatch.setattr(
        context_cmd.console, "print", lambda *a, **k: lines.append(str(a[0]) if a else "")
    )
    agent = Agentao(
        api_key="test-key", base_url="https://api.example.test", model="m",
        working_directory=Path.cwd(), **kwargs,
    )
    try:
        if before is not None:
            before(agent)
        context_cmd.handle_context_command(SimpleNamespace(agent=agent), "")
    finally:
        agent.close()
    (line,) = [line for line in lines if "Instructions:" in line]
    return line


def test_names_the_file_it_read_and_the_one_it_passed_over(monkeypatch):
    Path("AGENTAO.md").write_text("agentao rules", encoding="utf-8")
    Path("AGENTS.md").write_text("generic rules", encoding="utf-8")
    line = _context(monkeypatch)
    assert "AGENTAO.md" in line and "tokens" in line
    assert "AGENTS.md also present, not read" in line
    assert "read at session start" in line


def test_names_agents_md_when_it_is_the_only_file(monkeypatch):
    Path("AGENTS.md").write_text("use tabs", encoding="utf-8")
    line = _context(monkeypatch)
    assert "AGENTS.md" in line and "AGENTAO.md" not in line and "not read" not in line


def test_says_none_when_there_is_no_file(monkeypatch):
    line = _context(monkeypatch)
    assert line.split("Instructions:")[1].strip().startswith("none")
    assert "no AGENTAO.md or AGENTS.md" in line


def test_an_unreadable_file_is_named_and_not_swapped(monkeypatch):
    Path("AGENTAO.md").mkdir()  # exists, cannot be read as text
    Path("AGENTS.md").write_text("generic rules", encoding="utf-8")
    line = _context(monkeypatch)
    assert "AGENTAO.md" in line and "could not be read" in line
    assert "AGENTS.md also present, not read" in line
    assert "read at session start" not in line


def test_a_host_override_is_not_attributed_to_a_file(monkeypatch):
    Path("AGENTAO.md").write_text("on disk", encoding="utf-8")
    line = _context(monkeypatch, project_instructions="from the host")
    assert "set by the host" in line and "AGENTAO.md" not in line


def test_an_edit_after_start_does_not_change_the_answer(monkeypatch):
    """The file is read once; the line describes what the model got."""
    Path("AGENTS.md").write_text("use tabs", encoding="utf-8")

    def write_agentao_md(_agent):
        Path("AGENTAO.md").write_text("new rules", encoding="utf-8")

    line = _context(monkeypatch, before=write_agentao_md)
    assert "AGENTS.md" in line and "AGENTAO.md" not in line


def test_a_value_set_after_start_is_not_attributed_to_the_file(monkeypatch):
    Path("AGENTAO.md").write_text("agentao rules", encoding="utf-8")

    def replace(agent):
        agent.project_instructions = "something else"

    line = _context(monkeypatch, before=replace)
    assert "changed since the session started" in line and "AGENTAO.md" not in line

