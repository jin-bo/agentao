"""The wrapper for a later ``system`` message that goes out as ``user`` text.

Shared by the ``openai-completions`` and ``anthropic-messages`` adapters, so
the two wires send the same text.
"""

from __future__ import annotations

import re

#: The same pattern and replacement as the volatile tail
#: (``prompts/builder.py``).
_CLOSING_REMINDER_RE = re.compile(r"</\s*system-reminder\s*>", re.IGNORECASE)


def as_reminder(text: str) -> str:
    """``text`` in a ``<system-reminder>`` that only the wrapper closes.

    A compaction summary can quote the closing tag. Unescaped, it ends the
    reminder early, and the rest reads as the user's own words.
    """
    text = _CLOSING_REMINDER_RE.sub(r"<\\/system-reminder>", text)
    return f"<system-reminder>\n{text}\n</system-reminder>"
