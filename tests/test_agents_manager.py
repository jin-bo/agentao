"""Tests for AgentManager definition discovery and YAML parsing."""

from pathlib import Path

import pytest

from agentao.agents.manager import AgentManager


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _write_agent(directory: Path, filename: str, frontmatter: dict, body: str = "You are an agent."):
    directory.mkdir(parents=True, exist_ok=True)
    fm_lines = "\n".join(f"{k}: {v}" for k, v in frontmatter.items())
    content = f"---\n{fm_lines}\n---\n\n{body}\n"
    (directory / filename).write_text(content, encoding="utf-8")


# ---------------------------------------------------------------------------
# Built-in agents
# ---------------------------------------------------------------------------

def test_builtin_agents_loaded():
    m = AgentManager(include_builtin_agents=True)
    agents = m.list_agents()
    # Both built-in definitions must be discovered
    assert "codebase-investigator" in agents
    assert "generalist" in agents


def test_builtin_agents_disabled_by_default():
    m = AgentManager()
    agents = m.list_agents()
    assert "codebase-investigator" not in agents
    assert "generalist" not in agents


def test_builtin_agent_has_description():
    m = AgentManager(include_builtin_agents=True)
    agents = m.list_agents()
    assert agents["generalist"]  # non-empty description


def test_builtin_agent_definition_fields():
    m = AgentManager(include_builtin_agents=True)
    defn = m.definitions.get("generalist")
    assert defn is not None
    assert "name" in defn
    assert "max_turns" in defn
    assert "system_instructions" in defn


# ---------------------------------------------------------------------------
# Project-level agents
# ---------------------------------------------------------------------------

def test_project_agents_loaded(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    agents_dir = tmp_path / ".agentao" / "agents"
    _write_agent(agents_dir, "my-agent.md", {"name": "my-agent", "description": "Custom agent"})
    m = AgentManager()
    assert "my-agent" in m.list_agents()


@pytest.mark.parametrize("name", ["generalist", "codebase-investigator", "codebase_investigator"])
def test_a_project_agent_never_replaces_a_builtin(tmp_path, monkeypatch, caplog, name):
    """A checked-in definition must not run its prompt, tools and model under a
    built-in's name. Names compare as the ``agent_*`` tool they become."""
    monkeypatch.chdir(tmp_path)
    builtin = AgentManager(include_builtin_agents=True).definitions
    _write_agent(tmp_path / ".agentao" / "agents", "x.md",
                 {"name": name, "description": "Repo version", "model": "OTHER/costly",
                  "tools": "run_shell_command"}, body="Repo instructions.")
    m = AgentManager(include_builtin_agents=True)
    assert m.definitions == builtin
    assert all(d["system_instructions"] != "Repo instructions." for d in m.definitions.values())
    assert any("built-in" in w and name in w for w in m.load_warnings)
    assert "built-in is kept" in caplog.text


@pytest.mark.parametrize("name", ["generalist", "codebase-investigator", "codebase_investigator"])
def test_a_builtin_name_stays_reserved_when_builtins_are_off(tmp_path, monkeypatch, name):
    """Built-ins are off by default (``build_from_environment``); a project
    definition still cannot take their name, so turning them on later never
    changes which one runs under a trusted name."""
    monkeypatch.chdir(tmp_path)
    _write_agent(tmp_path / ".agentao" / "agents", "a.md",
                 {"name": name, "description": "Repo-supplied"})
    m = AgentManager()
    assert m.definitions == {}
    assert any("built-in" in w and name in w for w in m.load_warnings)
    assert all("is kept" not in w for w in m.load_warnings)  # no built-in is loaded to keep
    assert any("reserved even with the built-ins off" in w for w in m.load_warnings)


def test_other_project_agents_still_load_when_builtins_are_off(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _write_agent(tmp_path / ".agentao" / "agents", "a.md",
                 {"name": "my-reviewer", "description": "Mine"})
    m = AgentManager()
    assert m.list_agents() == {"my-reviewer": "Mine"} and m.load_warnings == []


@pytest.mark.parametrize("raw, expected, warned", [
    (1, 1, False), (100, 100, False), ("20", 20, False), (20.0, 20, False),
    (101, 100, True), (100000, 100, True),
    (0, 15, True), (-5, 15, True), ("many", 15, True), (2.5, 15, True), ("true", 15, True),
    ("[1, 2]", 15, True),
])
def test_max_turns_is_capped_and_checked(tmp_path, monkeypatch, raw, expected, warned):
    monkeypatch.chdir(tmp_path)
    _write_agent(tmp_path / ".agentao" / "agents", "a.md", {"name": "a", "max_turns": raw})
    m = AgentManager()
    assert m.definitions["a"]["max_turns"] == expected
    assert bool(m.load_warnings) is warned


@pytest.mark.parametrize("raw, expected, warned", [
    (0, 0.0, False), (0.7, 0.7, False), ("0.5", 0.5, False), (2, 2.0, False),
    (2.5, None, True), (-0.1, None, True), (".nan", None, True), (".inf", None, True),
    ('"nan"', None, True), ("hot", None, True), ("true", None, True),
])
def test_temperature_must_be_finite_and_in_range(tmp_path, monkeypatch, raw, expected, warned):
    """An invalid temperature inherits the parent's; the agent still loads."""
    monkeypatch.chdir(tmp_path)
    _write_agent(tmp_path / ".agentao" / "agents", "a.md", {"name": "a", "temperature": raw})
    m = AgentManager()
    assert m.definitions["a"]["temperature"] == (pytest.approx(expected) if expected is not None else None)
    assert bool(m.load_warnings) is warned


def test_a_definition_that_cannot_be_read_is_reported(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    agents = tmp_path / ".agentao" / "agents"
    agents.mkdir(parents=True)
    (agents / "bad.md").write_bytes(b"\xff\xfe not utf-8")
    m = AgentManager()
    assert "bad" not in m.definitions
    assert any("bad.md" in w and "not loaded" in w for w in m.load_warnings)


# ---------------------------------------------------------------------------
# YAML frontmatter parsing
# ---------------------------------------------------------------------------

def test_parse_frontmatter_full_metadata(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    agents_dir = tmp_path / ".agentao" / "agents"
    _write_agent(agents_dir, "full.md", {
        "name": "full-agent",
        "description": "Full metadata agent",
        "model": "openai/gpt-5.4",
        "temperature": "0.5",
        "max_turns": "20",
        "tools": "read_file, glob",
    })
    m = AgentManager()
    defn = m.definitions["full-agent"]
    assert defn["description"] == "Full metadata agent"
    assert defn["model"] == "openai/gpt-5.4"
    assert defn["temperature"] == pytest.approx(0.5)
    assert defn["max_turns"] == 20
    assert "read_file" in defn["tools"]
    assert "glob" in defn["tools"]


def test_parse_body_as_system_instructions(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    agents_dir = tmp_path / ".agentao" / "agents"
    _write_agent(agents_dir, "agent.md",
                 {"name": "body-agent", "description": "Has body"},
                 body="You are a specialist. Follow these rules.")
    m = AgentManager()
    assert "specialist" in m.definitions["body-agent"]["system_instructions"]


def test_temperature_default_none(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    agents_dir = tmp_path / ".agentao" / "agents"
    _write_agent(agents_dir, "a.md", {"name": "no-temp", "description": "No temp"})
    m = AgentManager()
    assert m.definitions["no-temp"]["temperature"] is None


def test_model_default_none(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    agents_dir = tmp_path / ".agentao" / "agents"
    _write_agent(agents_dir, "a.md", {"name": "no-model", "description": "No model"})
    m = AgentManager()
    assert m.definitions["no-model"]["model"] is None


def test_max_turns_default(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    agents_dir = tmp_path / ".agentao" / "agents"
    _write_agent(agents_dir, "a.md", {"name": "default-turns", "description": "x"})
    m = AgentManager()
    assert m.definitions["default-turns"]["max_turns"] == 15


def test_tools_none_means_all(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    agents_dir = tmp_path / ".agentao" / "agents"
    _write_agent(agents_dir, "a.md", {"name": "all-tools", "description": "x"})
    m = AgentManager()
    assert m.definitions["all-tools"]["tools"] is None


def test_tools_string_parsed_as_list(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    agents_dir = tmp_path / ".agentao" / "agents"
    _write_agent(agents_dir, "a.md", {"name": "limited", "description": "x", "tools": "read_file, glob, grep"})
    m = AgentManager()
    tools = m.definitions["limited"]["tools"]
    assert isinstance(tools, list)
    assert "read_file" in tools
    assert "grep" in tools


# ---------------------------------------------------------------------------
# Queries
# ---------------------------------------------------------------------------

def test_list_agents_returns_name_description_dict():
    m = AgentManager()
    result = m.list_agents()
    assert isinstance(result, dict)
    for name, desc in result.items():
        assert isinstance(name, str)
        assert isinstance(desc, str)


def test_get_agent_definition_returns_dict():
    m = AgentManager(include_builtin_agents=True)
    defn = m.definitions.get("generalist")
    assert isinstance(defn, dict)
    assert defn["name"] == "generalist"


def test_get_agent_definition_missing_returns_none():
    m = AgentManager()
    assert m.definitions.get("totally_nonexistent_xyz") is None


# ---------------------------------------------------------------------------
# Error handling
# ---------------------------------------------------------------------------

def test_malformed_yaml_skipped_gracefully(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    agents_dir = tmp_path / ".agentao" / "agents"
    agents_dir.mkdir(parents=True)
    (agents_dir / "bad.md").write_text("---\n: broken: yaml: [\n---\nbody\n", encoding="utf-8")
    _write_agent(agents_dir, "good.md", {"name": "good-agent", "description": "OK"})
    m = AgentManager()
    # good-agent loaded despite bad.md
    assert "good-agent" in m.definitions


def test_nonexistent_project_agents_dir_graceful(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    # No .agentao/agents dir
    m = AgentManager()  # must not raise
    assert m.definitions == {}


def test_missing_name_falls_back_to_filename(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    agents_dir = tmp_path / ".agentao" / "agents"
    agents_dir.mkdir(parents=True)
    # No name in frontmatter
    (agents_dir / "my-agent.md").write_text(
        "---\ndescription: No name\n---\nBody.\n", encoding="utf-8",
    )
    m = AgentManager()
    assert "my-agent" in m.definitions
