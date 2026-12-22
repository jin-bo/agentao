"""Generate SKILL.md from session patterns (``/crystallize``)."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from ..paths import user_root

# Mirror SkillManager path conventions
_GLOBAL_SKILLS_DIR = user_root() / "skills"

SUGGEST_SYSTEM_PROMPT = """\
You are a skill extraction assistant for Agentao, an AI coding agent.
Analyze the provided session transcript and suggest ONE reusable skill that captures a useful, repeatable workflow.

# NO-OP gates — evaluate IN ORDER, stop at the first that fires

Each gate is an advisory filter. They are listed cheap-deterministic-first; do not skip ahead.

1. covered_by_existing_skill
   If the workflow is already substantially covered by one of the
   "Available skills" listed in the user message, fire this gate.
   Name the existing skill in the reason.
2. not_concrete_steps
   If you cannot express the workflow as an ordered, imperative step
   list (3+ concrete steps), fire this gate.
3. ordinary_agent_knowledge
   If the workflow is ordinary coding knowledge a competent agent should
   already know without this session's project-specific evidence (e.g.
   "use git status to see changes"), fire this gate.
4. too_session_specific
   If the workflow is only useful for this one artifact / file /
   incident, with little chance of future reuse on similar tasks, fire
   this gate.

When ANY gate fires, output exactly one of these forms — nothing else:

NO_PATTERN_FOUND:<gate_id> <one-line reason>

where <gate_id> is one of (exact spelling, lowercase, no other values):
covered_by_existing_skill | not_concrete_steps | ordinary_agent_knowledge | too_session_specific

Bare "NO_PATTERN_FOUND" (no gate id) is also accepted as a fallback but is
discouraged — prefer the gated form so the user sees why you stopped.

# When NO gate fires

Output ONLY a valid SKILL.md in this exact format — nothing before or after:

---
name: <snake_case_identifier>
description: <1-2 sentences: when to activate this skill and what it helps with>
---

# <Human-Readable Skill Title>

## When to use
- <trigger condition 1>
- <trigger condition 2>
- <trigger condition 3>

## Steps
1. <step 1>
2. <step 2>
3. <step 3>

Keep it concise and actionable. Use concrete, imperative language."""

# Canonical NO-OP gate identifiers. Kept in the same order as the gates
# in SUGGEST_SYSTEM_PROMPT. Used by the CLI parser as a whitelist —
# unknown ids fall back to the legacy bare-`NO_PATTERN_FOUND` branch.
NOOP_GATE_IDS: Tuple[str, ...] = (
    "covered_by_existing_skill",
    "not_concrete_steps",
    "ordinary_agent_knowledge",
    "too_session_specific",
)


def parse_noop_skip(text: str) -> Optional[Tuple[Optional[str], str]]:
    """Parse a model response for the NO-OP skip contract.

    Returns:
        ``None`` if the text is not a NO-OP signal (i.e. it is a real draft).
        ``(None, "")`` for the legacy bare ``NO_PATTERN_FOUND`` form.
        ``(gate_id, reason)`` for the gated form when ``gate_id`` is in the
        :data:`NOOP_GATE_IDS` whitelist. Unknown gate ids fall back to the
        legacy form ``(None, "")`` so older models that emit unrecognized
        ids do not crash the CLI.
    """
    if not text:
        return None
    head = text.strip().split("\n", 1)[0].strip()
    if head == "NO_PATTERN_FOUND":
        return (None, "")
    if not head.startswith("NO_PATTERN_FOUND:"):
        return None
    payload = head[len("NO_PATTERN_FOUND:"):].strip()
    if not payload:
        return (None, "")
    gate_id, _, reason = payload.partition(" ")
    gate_id = gate_id.strip()
    reason = reason.strip()
    if gate_id not in NOOP_GATE_IDS:
        return (None, "")
    return (gate_id, reason)


def suggest_prompt(
    session_content: str,
    evidence_text: str = "",
    available_skills_text: str = "",
) -> str:
    """Build the user message for LLM skill suggestion.

    ``evidence_text`` is a pre-rendered structured-evidence block (tool
    calls, workflow, key files, etc.). When present, it is shown first so
    the model grounds the draft in actual tool activity rather than in
    narrated chat text.

    ``available_skills_text`` is a pre-rendered ``name — description``
    block (one skill per line) covering the skills already installed in
    this workspace. Shown first so the model can apply the
    ``covered_by_existing_skill`` NO-OP gate without hallucinating
    skills it has never seen. Caller is responsible for sort order and
    truncation; this function just lays the block down verbatim.
    """
    truncated = session_content[-3000:] if len(session_content) > 3000 else session_content
    evidence_block = evidence_text[-4000:] if evidence_text else ""
    parts = []
    if available_skills_text:
        parts.append(
            "Apply the `covered_by_existing_skill` gate against this list "
            "before drafting anything new.\n"
        )
        parts.append("# Available skills (do not duplicate)\n")
        parts.append(available_skills_text)
        parts.append("")
    parts.append(
        "Suggest a reusable skill based on this session. "
        "Ground the draft in the structured evidence (tool calls, files, outcomes); "
        "the raw transcript is secondary context only.\n",
    )
    if evidence_block:
        parts.append("# Structured evidence\n")
        parts.append(evidence_block)
        parts.append("")
    parts.append("# Recent transcript excerpt\n")
    parts.append(truncated)
    return "\n".join(parts)


FEEDBACK_SYSTEM_PROMPT = """\
You are rewriting an Agentao SKILL.md draft to incorporate user feedback.

Rules:
- The user's latest feedback takes priority; earlier feedback is context.
- Stay grounded in the structured evidence. Do NOT invent tools, files, or
  outcomes that do not appear in the evidence.
- Keep the YAML frontmatter (---/name/description/---) valid.
- Preserve the draft's useful structure (When to use / Steps) unless the
  feedback explicitly asks to restructure it.
- Output ONLY the complete rewritten SKILL.md. No preamble, no commentary,
  no code fences.
"""


def feedback_prompt(
    draft_content: str,
    evidence_text: str,
    latest_feedback: str,
    feedback_history_text: str = "",
) -> str:
    """Build the user message for feedback-driven draft rewrite."""
    evidence_block = evidence_text[-4000:] if evidence_text else ""
    history_block = feedback_history_text.strip()
    parts = [
        "# Current draft",
        draft_content.strip(),
        "",
        "# Structured evidence",
        evidence_block or "(none)",
        "",
    ]
    if history_block:
        parts.extend(["# Prior feedback", history_block, ""])
    parts.extend([
        "# Latest user feedback (apply this)",
        latest_feedback.strip(),
        "",
        "Return the rewritten complete SKILL.md now.",
    ])
    return "\n".join(parts)


REFINE_SYSTEM_PROMPT = """\
You are refining an existing Agentao SKILL.md draft using skill-authoring best practices.

Rules:
- Preserve the draft's original intent and scope. Do NOT introduce new capabilities that the transcript does not support.
- If the draft is already solid, make only minimal improvements.
- Improve where appropriate:
  - description: make it triggering (concrete when-to-use cues), covering BOTH what it does AND when to activate it.
  - "When to use": concrete user phrases / contexts.
  - "Steps": clear, imperative, minimal, ordered.
  - Writing style: concise and actionable.
- Keep the YAML frontmatter (---/name/description/---) valid.
- Output ONLY the complete SKILL.md content. No preamble, no commentary, no code fences.
"""


def refine_prompt(
    draft_content: str,
    session_content: str,
    skill_creator_guidance: str,
    evidence_text: str = "",
) -> str:
    """Build the user message for LLM skill-draft refinement.

    Four blocks are optionally provided: current draft, structured evidence,
    recent transcript excerpt, and a selected skill-creator guidance excerpt.
    """
    transcript = session_content[-3000:] if len(session_content) > 3000 else session_content
    guidance = skill_creator_guidance[:2500] if skill_creator_guidance else ""
    evidence_block = evidence_text[-4000:] if evidence_text else ""
    parts = [
        "# Current draft",
        draft_content,
        "",
    ]
    if evidence_block:
        parts.extend(["# Structured evidence", evidence_block, ""])
    parts.extend([
        "# Recent session transcript excerpt",
        transcript,
        "",
        "# Skill-creator guidance excerpt",
        guidance,
        "",
        "Return the improved complete SKILL.md now.",
    ])
    return "\n".join(parts)


def load_skill_creator_guidance() -> str:
    """Load a curated slice of skills/skill-creator/SKILL.md.

    Returns an empty string when the bundled skill is not available.
    """
    try:
        from agentao.skills.manager import _BUNDLED_SKILLS_DIR
    except Exception:
        return ""
    candidate = _BUNDLED_SKILLS_DIR / "skill-creator" / "SKILL.md"
    if not candidate.exists():
        # Also try ~/.agentao/skills as a fallback (installed location).
        alt = user_root() / "skills" / "skill-creator" / "SKILL.md"
        if not alt.exists():
            return ""
        candidate = alt
    try:
        text = candidate.read_text(encoding="utf-8")
    except OSError:
        return ""
    # Extract the "Write the SKILL.md" + "Skill Writing Guide" sections if present,
    # otherwise fall back to a head slice. This keeps the prompt tight.
    marker = "### Write the SKILL.md"
    idx = text.find(marker)
    if idx != -1:
        excerpt = text[idx : idx + 2500]
    else:
        excerpt = text[:2500]
    return excerpt


def _extract_text(llm_response) -> str:
    """Extract text content from an LLM response object."""
    try:
        return llm_response.choices[0].message.content or ""
    except Exception:
        return str(llm_response)


class SkillCrystallizer:
    """Writes skill drafts to the skills/ directory."""

    def create(
        self,
        name: str,
        scope: str,
        skill_md_content: str,
        *,
        project_root: Optional[Path] = None,
    ) -> Path:
        """Write SKILL.md to the appropriate skills/ directory.

        Args:
            name: Directory name for the skill (e.g. "python-testing").
            scope: ``global`` (``~/.agentao/skills/``) or ``project``
                (``<project_root>/.agentao/skills/``).
            skill_md_content: Full SKILL.md file content.
            project_root: Root used when ``scope == "project"``. Callers
                should pass the agent's working directory so ACP or
                background sessions save skills under the session's repo
                rather than the process cwd. Defaults to :func:`Path.cwd`
                for backwards compatibility.

        Returns:
            Path to the written SKILL.md file.
        """
        if scope == "global":
            skills_dir = _GLOBAL_SKILLS_DIR
        else:
            base = Path(project_root) if project_root is not None else Path.cwd()
            skills_dir = base / ".agentao" / "skills"
        target = skills_dir / name / "SKILL.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(skill_md_content, encoding="utf-8")
        return target
