"""Tests for SkillCrystallizer."""

from pathlib import Path

import pytest

from agentao.memory.crystallizer import (
    NOOP_GATE_IDS,
    SkillCrystallizer,
    SUGGEST_SYSTEM_PROMPT,
    parse_noop_skip,
    suggest_prompt,
    REFINE_SYSTEM_PROMPT,
    refine_prompt,
    _extract_text,
)

_SAMPLE_SKILL_MD = """\
---
name: python-testing
description: Use when writing or debugging Python test suites with pytest.
---

# Python Testing Workflow

## When to use
- User asks to write tests for a Python module
- Tests are failing and need debugging
- Setting up a new test suite

## Steps
1. Identify the module under test
2. Create test file in tests/ directory
3. Write test cases using pytest fixtures
"""


# ---------------------------------------------------------------------------
# suggest_prompt
# ---------------------------------------------------------------------------

def test_suggest_prompt_includes_session_content():
    content = "user asked to refactor the auth module"
    result = suggest_prompt(content)
    assert content in result


def test_suggest_prompt_truncates_long_content():
    long_content = "x" * 5000
    result = suggest_prompt(long_content)
    # Truncated to last 3000 chars of the content
    assert len(result) < 4000


def test_suggest_prompt_short_content_unchanged():
    content = "short session"
    result = suggest_prompt(content)
    assert content in result


def test_suggest_system_prompt_contains_format():
    assert "---" in SUGGEST_SYSTEM_PROMPT
    assert "name:" in SUGGEST_SYSTEM_PROMPT
    assert "description:" in SUGGEST_SYSTEM_PROMPT
    assert "NO_PATTERN_FOUND" in SUGGEST_SYSTEM_PROMPT


def test_suggest_system_prompt_contains_all_gate_ids():
    """All 4 canonical gate IDs must appear in the system prompt so the
    model knows which strings are valid in the NO_PATTERN_FOUND:<id>
    contract."""
    for gate_id in NOOP_GATE_IDS:
        assert gate_id in SUGGEST_SYSTEM_PROMPT, gate_id
    # And the 4 gates are exactly what we documented — guards against a
    # silent expansion to a 5th gate without updating the parser.
    assert NOOP_GATE_IDS == (
        "covered_by_existing_skill",
        "not_concrete_steps",
        "ordinary_agent_knowledge",
        "too_session_specific",
    )


def test_suggest_prompt_renders_available_skills_block():
    skills_text = "- pdf-merge — Combine PDF files\n- xlsx — Read spreadsheets"
    result = suggest_prompt("session", "evidence", skills_text)
    assert "Available skills (do not duplicate)" in result
    assert "pdf-merge" in result
    assert "xlsx" in result
    # Skill block must come before the structured-evidence block so the
    # model sees the duplication gate input first.
    assert result.index("Available skills") < result.index("Structured evidence")


def test_suggest_prompt_omits_skills_block_when_empty():
    result = suggest_prompt("session", "evidence")
    assert "Available skills" not in result
    # And the gate-priming sentence is skipped too.
    assert "covered_by_existing_skill" not in result


# ---------------------------------------------------------------------------
# parse_noop_skip
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("text, parsed", [
    pytest.param("NO_PATTERN_FOUND", (None, ""), id="legacy-bare-form"),
    pytest.param("NO_PATTERN_FOUND:covered_by_existing_skill Already covered by pdf-merge.",
                 ("covered_by_existing_skill", "Already covered by pdf-merge."),
                 id="known-gate-and-reason"),
    pytest.param("NO_PATTERN_FOUND:not_concrete_steps", ("not_concrete_steps", ""),
                 id="known-gate-no-reason"),
    # Forward-compat: a model that emits a gate id we don't know about must
    # not crash the CLI — fall back to the legacy bare form.
    pytest.param("NO_PATTERN_FOUND:not_a_real_gate some reason", (None, ""),
                 id="unknown-gate-falls-back-to-legacy"),
    pytest.param("  NO_PATTERN_FOUND:ordinary_agent_knowledge boring  ",
                 ("ordinary_agent_knowledge", "boring"), id="tolerates-whitespace"),
    # Defense against models that paste the bare token plus a follow-up
    # paragraph — only the first line is the signal.
    pytest.param("NO_PATTERN_FOUND:too_session_specific one-off cleanup\n\n"
                 "(extra commentary the model added)",
                 ("too_session_specific", "one-off cleanup"), id="uses-only-first-line"),
])
def test_parse_noop_skip(text, parsed):
    assert parse_noop_skip(text) == parsed


def test_parse_noop_skip_real_draft_returns_none():
    """A real SKILL.md draft is NOT a NO-OP signal."""
    draft = "---\nname: foo\n---\n# Foo\n\n## Steps\n1. Do thing"
    assert parse_noop_skip(draft) is None


def test_parse_noop_skip_empty_returns_none():
    assert parse_noop_skip("") is None
    assert parse_noop_skip("   \n  ") is None


# ---------------------------------------------------------------------------
# _extract_text
# ---------------------------------------------------------------------------

def test_extract_text_from_mock_response():
    class MockChoice:
        class message:
            content = "hello skill"
    class MockResponse:
        choices = [MockChoice()]
    assert _extract_text(MockResponse()) == "hello skill"


def test_extract_text_falls_back_to_str_on_error():
    result = _extract_text("raw string response")
    assert isinstance(result, str)


# ---------------------------------------------------------------------------
# SkillCrystallizer.create — project scope
# ---------------------------------------------------------------------------

def test_create_writes_project_skill(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    crystallizer = SkillCrystallizer()
    target = crystallizer.create("my-skill", "project", _SAMPLE_SKILL_MD)
    assert target.exists()
    assert target.name == "SKILL.md"
    assert target.read_text(encoding="utf-8") == _SAMPLE_SKILL_MD


def test_create_project_skill_path(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    crystallizer = SkillCrystallizer()
    target = crystallizer.create("test-skill", "project", _SAMPLE_SKILL_MD)
    expected = tmp_path / ".agentao" / "skills" / "test-skill" / "SKILL.md"
    assert target == expected


def test_create_creates_parent_directories(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    crystallizer = SkillCrystallizer()
    target = crystallizer.create("nested-skill", "project", "content")
    assert target.parent.is_dir()


def test_create_overwrites_existing(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    crystallizer = SkillCrystallizer()
    crystallizer.create("my-skill", "project", "original")
    crystallizer.create("my-skill", "project", "updated")
    target = tmp_path / ".agentao" / "skills" / "my-skill" / "SKILL.md"
    assert target.read_text(encoding="utf-8") == "updated"


def test_create_uses_project_root_over_cwd(tmp_path, monkeypatch):
    """Project-scope writes must follow the explicit ``project_root`` —
    not the process cwd — so ACP / background sessions save skills under
    the agent's working directory instead of the launcher's shell cwd.
    """
    repo = tmp_path / "repo"
    repo.mkdir()
    elsewhere = tmp_path / "launcher_cwd"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)

    crystallizer = SkillCrystallizer()
    target = crystallizer.create(
        "my-skill", "project", _SAMPLE_SKILL_MD, project_root=repo,
    )
    expected = repo / ".agentao" / "skills" / "my-skill" / "SKILL.md"
    assert target == expected
    assert target.exists()
    # And must NOT have leaked into the process cwd.
    assert not (elsewhere / ".agentao").exists()


def test_create_project_root_none_falls_back_to_cwd(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    crystallizer = SkillCrystallizer()
    target = crystallizer.create(
        "my-skill", "project", _SAMPLE_SKILL_MD, project_root=None,
    )
    assert target == tmp_path / ".agentao" / "skills" / "my-skill" / "SKILL.md"


# ---------------------------------------------------------------------------
# REFINE prompt
# ---------------------------------------------------------------------------

def test_refine_system_prompt_constrains_output():
    p = REFINE_SYSTEM_PROMPT
    assert "SKILL.md" in p
    # Must instruct output to be frontmatter-valid and only the skill content
    assert "ONLY" in p or "only" in p
    assert "frontmatter" in p.lower() or "---" in p


def test_refine_prompt_includes_draft_and_transcript():
    draft = "---\nname: foo\ndescription: test\n---\nbody"
    transcript = "Recent discussion about foo"
    guidance = "Write triggering descriptions"
    out = refine_prompt(draft, transcript, guidance)
    assert draft in out
    assert transcript in out
    assert guidance in out


def test_refine_prompt_truncates_long_transcript():
    draft = "---\nname: foo\ndescription: d\n---\nbody"
    transcript = "y" * 5000
    out = refine_prompt(draft, transcript, "g")
    # transcript truncated to last 3000 chars — the full 5000 cannot be present
    assert transcript not in out
    assert "y" * 3000 in out


# ---------------------------------------------------------------------------
# SkillCrystallizer.create — global scope
# ---------------------------------------------------------------------------

def test_create_global_skill_path(tmp_path, monkeypatch):
    """Global scope uses ~/.agentao/skills/; patch home dir to avoid real writes."""
    monkeypatch.setenv("HOME", str(tmp_path))
    # Patch Path.home() to return tmp_path
    import agentao.memory.crystallizer as crys_mod
    original_home = Path.home
    try:
        monkeypatch.setattr(crys_mod, "_GLOBAL_SKILLS_DIR", tmp_path / ".agentao" / "skills")
        crystallizer = SkillCrystallizer()
        target = crystallizer.create("global-skill", "global", _SAMPLE_SKILL_MD)
        assert target.exists()
        assert "global-skill" in str(target)
    finally:
        pass  # monkeypatch cleanup is automatic


def test_create_global_skill_writes_content(tmp_path, monkeypatch):
    import agentao.memory.crystallizer as crys_mod
    monkeypatch.setattr(crys_mod, "_GLOBAL_SKILLS_DIR", tmp_path / "global_skills")
    crystallizer = SkillCrystallizer()
    target = crystallizer.create("my-global", "global", _SAMPLE_SKILL_MD)
    assert target.read_text(encoding="utf-8") == _SAMPLE_SKILL_MD


# ---------------------------------------------------------------------------
# Integration: create + verify SKILL.md is valid
# ---------------------------------------------------------------------------

def test_create_skill_md_has_frontmatter(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    crystallizer = SkillCrystallizer()
    target = crystallizer.create("python-testing", "project", _SAMPLE_SKILL_MD)
    content = target.read_text(encoding="utf-8")
    assert content.startswith("---")
    assert "name:" in content
    assert "description:" in content
