"""``CompleteTaskTool`` and the ``TaskComplete`` exception it raises.

Sub-agents call ``complete_task(result=...)`` to return their final
answer. The tool's ``execute`` raises a ``TaskComplete`` exception.
``ToolExecutor`` turns it into an ordinary result marked ``task_complete``,
and the chat loop ends the turn with that result as the answer. This is the
only Tool that uses control-flow-by-exception, kept here so the convention
stays in one place.
"""

from __future__ import annotations

from typing import Any, Dict

from ...security.unicode_tags import strip_unicode_tags
from ...tools.base import Tool


class TaskComplete(Exception):
    """Raised by CompleteTaskTool to signal sub-agent task completion."""

    def __init__(self, result: str):
        self.result = result


class CompleteTaskTool(Tool):
    """Tool that sub-agents call to return their result."""

    @property
    def is_read_only(self) -> bool:
        return True

    @property
    def name(self) -> str:
        return "complete_task"

    @property
    def description(self) -> str:
        return (
            "Call this tool when you finish the assigned task. "
            "Pass the final result as a string. You MUST call this tool to finish."
        )

    @property
    def parameters(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "result": {
                    "type": "string",
                    "description": "The final result of the completed task",
                }
            },
            "required": ["result"],
        }

    def execute(self, result: str) -> str:
        # A ``null`` answer, or text that is empty once Unicode tags and
        # whitespace are gone, is no answer (#697). The error is an ordinary
        # tool failure, so the model calls again; a model that keeps sending
        # the same empty call is stopped by the doom-loop guard. Other values
        # (a dict, a list) are an answer and go through ``str()`` (#695).
        if result is None or (
            isinstance(result, str) and not strip_unicode_tags(result).strip()
        ):
            raise ValueError(
                "complete_task needs your final answer as non-empty text in "
                "`result`. Call complete_task again with the answer."
            )
        raise TaskComplete(result)
