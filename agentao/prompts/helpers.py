"""Prompt-context helpers extracted from ``agentao/agent.py``.

These two helpers are consumed by :class:`agentao.prompts.SystemPromptBuilder`
and by the agent's construction path (AGENTAO.md). Keeping them here
means the agent core no longer owns the text-extraction / file-reading
logic — it just wires results into state. The agent's public method
surface is preserved via thin facades on ``Agentao``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Tuple

import yaml

from ..frontmatter import match_frontmatter


def strip_frontmatter(content: str) -> str:
    """Drop a leading YAML frontmatter block, returning just the body.

    Stripping happens only when the document genuinely opens with a
    frontmatter block — an opening ``---`` fence, a YAML *mapping*, and a
    closing ``---`` fence. If the block is absent, malformed YAML, or parses
    to a non-mapping (e.g. a stray ``---`` horizontal rule wrapping prose),
    the content is returned untouched so real instructions are never silently
    dropped.
    """
    match = match_frontmatter(content)
    if match is None:
        return content
    try:
        meta = yaml.safe_load(match.group("meta"))
    except yaml.YAMLError:
        return content
    if not isinstance(meta, dict):
        return content
    return match.group("body").lstrip("\n")


# Read in this order; the first file that exists is the only one used.
# ``AGENTS.md`` is the cross-tool convention (agents.md); it is read only when
# a project has no ``AGENTAO.md``, so a project that has both keeps the
# behaviour it had. Root of ``working_directory`` only — no nested lookup.
PROJECT_INSTRUCTION_FILES = ("AGENTAO.md", "AGENTS.md")


@dataclass(frozen=True)
class ProjectInstructionsOrigin:
    """Where the project instructions an agent started with came from.

    Recorded once at construction, next to the text it describes, so
    ``/context`` can say which file was read without reading the disk again
    (an edit made since would make a fresh look describe text the model
    never got). ``text`` is what was set then: a reader compares it with the
    agent's current ``project_instructions`` and says "changed" when they
    differ, because nothing here knows where a later value came from.

    ``kind`` is ``"host"`` (a ``project_instructions=`` override), ``"file"``
    (``path`` is the file meant; ``text is None`` means it could not be read)
    or ``"none"`` (no instruction file in the working directory).
    ``shadowed`` lists the instruction files present but not read, because
    only the first is used.
    """

    kind: str
    path: Optional[Path] = None
    shadowed: Tuple[Path, ...] = ()
    text: Optional[str] = None


def existing_project_instruction_files(working_directory: Path) -> List[Path]:
    """The :data:`PROJECT_INSTRUCTION_FILES` present in ``working_directory``, in read order.

    The first is the one :func:`load_project_instructions` reads. A file whose
    existence cannot be checked is left out.
    """
    found: List[Path] = []
    for name in PROJECT_INSTRUCTION_FILES:
        path = working_directory / name
        try:
            if path.exists():
                found.append(path)
        except OSError:
            continue
    return found


def load_project_instructions(
    working_directory: Path,
    logger: Optional[logging.Logger] = None,
) -> Optional[str]:
    """Load project-specific instructions from ``AGENTAO.md``, else ``AGENTS.md``.

    Only the first of :data:`PROJECT_INSTRUCTION_FILES` that exists is read;
    the two are never merged. A leading YAML frontmatter block (e.g. carried
    over from a Cursor rule or another tool's instruction file) is stripped
    via :func:`strip_frontmatter` so it does not leak into the system prompt.
    Returns the (frontmatter-free) file contents or ``None`` when neither
    file is present or the chosen one cannot be read. Errors are logged at
    WARNING and swallowed — the agent should still start. A file that exists
    but cannot be read does not fall through to the next name: the project
    meant that file, and reading a different one would be a silent swap.
    """
    for name in PROJECT_INSTRUCTION_FILES:
        path = working_directory / name
        try:
            if not path.exists():
                continue
            content = path.read_text(encoding="utf-8")
        except Exception as exc:
            if logger is not None:
                logger.warning(f"Could not load {name}: {exc}")
            return None
        body = strip_frontmatter(content)
        if logger is not None:
            if body != content:
                logger.info(
                    f"Loaded project instructions from {path} "
                    f"(ignored leading YAML frontmatter)"
                )
            else:
                logger.info(f"Loaded project instructions from {path}")
        return body
    return None
