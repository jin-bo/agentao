"""Ask user tool for interactive clarification during LLM task execution."""

from typing import Callable, List, Optional

from .base import Tool

_NO_CALLBACK_ANSWER = "[ask_user: not available in non-interactive mode]"

# What the transports return when there is no answer. They are documented
# return values, so they stay as they are; the note is added here, where every
# transport's answer passes on its way to the model.
_NO_RESPONSE = "(no response)"
_UNANSWERED = frozenset({
    _NO_CALLBACK_ANSWER,         # NullTransport, SdkTransport without a callback
    "(user unavailable)",        # ACP: cancelled, not supported, or failed
    _NO_RESPONSE,                # CLI: empty line
    "(user interrupted)",        # CLI: Ctrl-C or EOF
    "[interaction_required]",    # agentao run
})

# Without this, a model reads a bare marker as leave to choose for the user (#754).
UNANSWERED_NOTE = (
    "The user did not answer this question. Do not treat a guess as the user's "
    "choice, and do not take an action that depends on the answer. If you cannot "
    "continue without the answer, end your turn and put the question in your reply."
)


def _with_unanswered_note(answer: str) -> str:
    """Add :data:`UNANSWERED_NOTE` when ``answer`` is blank or a marker."""
    # A host callback can break the ``str`` contract, and a list is unhashable.
    if not isinstance(answer, str):
        return answer
    # Hosts are told to return an empty string when the user cancels.
    if not answer.strip():
        answer = _NO_RESPONSE
    if answer in _UNANSWERED:
        return f"{answer}\n{UNANSWERED_NOTE}"
    return answer


class AskUserTool(Tool):
    """Tool that allows the LLM to ask the user a clarifying question.

    The question may be plain free-form text, or it may carry optional
    structured hints (``header`` / ``options`` / ``multiple`` /
    ``allow_custom``) that richer transports can render as a choice
    prompt. The structured fields are advisory: a transport is free to
    ignore them and fall back to a plain text prompt, and the answer is
    always returned as a single string.
    """

    @property
    def is_read_only(self) -> bool:
        return True

    def __init__(self, ask_user_callback: Optional[Callable[..., str]] = None):
        self._callback = ask_user_callback

    @property
    def name(self) -> str:
        return "ask_user"

    @property
    def description(self) -> str:
        return (
            "Ask the user a question and wait for the answer. Use this tool when you "
            "need information that you do not have, or when a requirement has more "
            "than one meaning. Do not use this tool for a yes/no confirmation. "
            "To offer choices, pass `options`. To let the user pick more than one "
            "option, set `multiple` to true. To accept only the listed options, set "
            "`allow_custom` to false."
        )

    @property
    def parameters(self):
        return {
            "type": "object",
            "properties": {
                "question": {
                    "type": "string",
                    "description": "The question to ask the user",
                },
                "header": {
                    "type": "string",
                    "description": "Optional short label (a few words) categorizing the question.",
                },
                "options": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Optional list of suggested answers to present as choices. "
                        "The user may still type a custom answer unless allow_custom is false."
                    ),
                },
                "multiple": {
                    "type": "boolean",
                    "description": "Whether the user may select more than one option. Default false.",
                },
                "allow_custom": {
                    "type": "boolean",
                    "description": (
                        "Whether the user may type a free-form answer in addition to any options. "
                        "Default true."
                    ),
                },
            },
            "required": ["question"],
        }

    @property
    def requires_confirmation(self) -> bool:
        return False

    def execute(
        self,
        question: str,
        header: Optional[str] = None,
        options: Optional[List[str]] = None,
        multiple: bool = False,
        allow_custom: bool = True,
    ) -> str:
        if self._callback:
            # Forward the structured hints only to callbacks that accept
            # them, so a legacy 1-arg ``AskUserTool(lambda q: ...)`` keeps
            # working instead of raising ``TypeError`` on the new kwargs.
            from ..transport.sdk import invoke_ask_user_callback

            return _with_unanswered_note(invoke_ask_user_callback(
                self._callback,
                question,
                {
                    "header": header,
                    "options": options,
                    "multiple": multiple,
                    "allow_custom": allow_custom,
                },
            ))
        return _with_unanswered_note(_NO_CALLBACK_ANSWER)
