"""Structured event types emitted by the Agentao runtime."""

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict


class EventType(str, Enum):
    TURN_START    = "turn_start"    # about to call LLM (reset display, spinner to "Thinking…")
    # ── Replay turn semantics (distinct from TURN_START's per-LLM-iteration reset) ──
    # TURN_BEGIN fires once at the start of each user-driven turn carrying
    # the user message. TURN_END fires once at the end carrying the final
    # assistant text + status/error. They replace direct calls into the
    # replay adapter from runtime/turn.py so the recorder can subscribe
    # to the Transport instead of being reached through agent state.
    TURN_BEGIN    = "turn_begin"
    TURN_END      = "turn_end"
    TOOL_START    = "tool_start"    # tool execution starting
    TOOL_OUTPUT   = "tool_output"   # streaming chunk from a tool
    TOOL_COMPLETE = "tool_complete" # tool execution finished (status + duration)
    TOOL_RESULT   = "tool_result"   # tool execution final result (content + hash + disk meta)
    THINKING      = "thinking"      # LLM reasoning / thought text
    LLM_TEXT      = "llm_text"      # LLM response text chunk (streaming)
    LLM_CALL_STARTED   = "llm_call_started"    # metadata before hitting the LLM
    LLM_CALL_COMPLETED = "llm_call_completed"  # usage + finish_reason after the call
    LLM_CALL_DELTA     = "llm_call_delta"      # messages NEW since the previous call
    LLM_CALL_IO        = "llm_call_io"         # full messages + tools (opt-in deep capture)
    LLM_RETRY          = "llm_retry"           # a failed provider call is about to be retried
    ERROR         = "error"         # runtime error
    AGENT_START       = "agent_start"       # sub-agent started (replaces __agent_start__ magic string)
    AGENT_END         = "agent_end"         # sub-agent finished (replaces __agent_end__ magic string)
    TOOL_CONFIRMATION = "tool_confirmation" # about to ask user to confirm a tool call
    # Step 5 — interaction + history lifecycle (replay observability)
    ASK_USER_REQUESTED = "ask_user_requested"
    ASK_USER_ANSWERED  = "ask_user_answered"
    BACKGROUND_NOTIFICATION_INJECTED = "background_notification_injected"
    CONTEXT_COMPRESSED = "context_compressed"
    # Terminal event for one compaction attempt, whatever the outcome.
    # CONTEXT_COMPRESSED only ever describes a compaction that *changed*
    # history; this one also reports the attempts that were skipped by
    # policy, vetoed, or failed — and its two token fields are named apart
    # because they exclude the system prompt where the older pair includes it.
    COMPACTION_SETTLED = "compaction_settled"
    # A full compaction is about to call the summarizer — the slow part, up
    # to a minute. Live only, for a UI to say "compacting" rather than
    # "thinking" (#491); never recorded to replay, since COMPACTION_SETTLED
    # already carries the duration. Every start is followed by a
    # COMPACTION_SETTLED for the same attempt, unless the turn is cancelled.
    COMPACTION_STARTED = "compaction_started"
    SESSION_SUMMARY_WRITTEN = "session_summary_written"
    # Step 6 — runtime state changes
    SKILL_ACTIVATED         = "skill_activated"
    SKILL_DEACTIVATED       = "skill_deactivated"
    MEMORY_WRITE            = "memory_write"   # not emitted since 0.6.0
    MEMORY_DELETE           = "memory_delete"  # not emitted since 0.6.0
    MEMORY_CLEARED          = "memory_cleared"
    MODEL_CHANGED           = "model_changed"
    PERMISSION_MODE_CHANGED = "permission_mode_changed"
    READONLY_MODE_CHANGED   = "readonly_mode_changed"
    PLUGIN_HOOK_FIRED       = "plugin_hook_fired"
    # Image parts were replaced with a note in history — after a provider
    # refused an image, or a model refused image input (#480). An in-place
    # rewrite: without this event a replay would never show it.
    IMAGES_REMOVED          = "images_removed"


@dataclass
class AgentEvent:
    """A single structured event emitted by the Agentao runtime.

    All data values must be JSON-serializable so transports can forward
    events over SSE / WebSocket without extra marshalling.

    ``schema_version`` is the runtime-payload version contract for the
    wire form (independent of ACP's protocol version); bump it when a
    payload field's shape or semantics change. Adding a new key is not
    such a change: consumers ignore keys they do not know, so additive
    fields ship without a bump (``tool_count`` and ``incomplete_reason``
    both joined TURN_END this way). That holds for these open ``data``
    dicts only. The public ``agentao.host`` models and the replay's typed
    payloads are closed (``additionalProperties: false``), so a field
    added to one is a new snapshot version (``agentao/host/schema.py``,
    ``docs/reference/replay-schema-policy.md``). Because the version is a single value
    across every event type, bumping it for one payload would strand a
    consumer pinned to the old version on *that* event rather than let it
    skip one unread field.

    Common data payloads:
        TURN_START    {} — or {"display_reset": True} when it only resets the
                       display after a rejected confirmation (no LLM call follows)
        TURN_BEGIN    {"user_message": "..."}
        TURN_END      {"final_text": "...", "status": "ok"|"error"|"cancelled",
                       "error": None, "tool_count": 3,
                       "incomplete_reason": None|"no_output"|"reasoning_only"
                       |"length_truncated"|"doom_loop"|"max_iterations"
                       |"llm_error",
                       "finish_reason_missing": False}
        TOOL_CONFIRMATION {"tool": "run_shell_command", "args": {...}, "call_id": "uuid"}
        TOOL_START    {"tool": "run_shell_command", "args": {...}, "call_id": "uuid"}
        TOOL_OUTPUT   {"tool": "run_shell_command", "chunk": "hello\\n", "call_id": "uuid"}
        TOOL_COMPLETE {"tool": "run_shell_command", "call_id": "uuid",
                       "status": "ok"|"error"|"cancelled",
                       "duration_ms": 123, "error": None}
        TOOL_RESULT   {"tool": "run_shell_command", "call_id": "uuid",
                       "content": "…full raw result…",
                       "content_hash": "sha256:abcd…",
                       "original_chars": 12345,
                       "saved_to_disk": True|False,
                       "disk_path": "<working_directory>/.agentao/tool-outputs/…"|None,
                       "status": "ok"|"error"|"cancelled",
                       "duration_ms": 123}
        THINKING      {"text": "Let me think..."}
        LLM_TEXT      {"chunk": "Sure, I can help"}
        LLM_RETRY     {"retry": 1, "max_retries": 4, "delay_s": 1.62,
                       "reason": "status=503"|"RemoteProtocolError"}
        ERROR         {"message": "...", "detail": "..."}
        AGENT_START       {"agent": "codebase-investigator", "task": "...", "max_turns": 15,
                       "child_task_id": "uuid"}
        AGENT_END         {"agent": "codebase-investigator", "state": "completed",
                       "turns": 3, "tool_calls": 5, "tokens": 1200,
                       "duration_ms": 8000, "error": None,
                       "child_task_id": "uuid"}
                      A counter that is not known is left out: a sub-agent
                      that raised before it ran sends no turns / tool_calls /
                      tokens / duration_ms.
                      ``child_task_id`` is one id per foreground run, also
                      on every child event the run forwards (#578).
    """

    type: EventType
    data: Dict[str, Any] = field(default_factory=dict)
    schema_version: int = 1

    def to_dict(self) -> Dict[str, Any]:
        """Serialize to the JSON-safe wire shape ``{type, schema_version, data}``.

        ``data`` aliases ``self.data`` (no copy); callers must not mutate it.
        """
        return {
            "type": self.type.value,
            "schema_version": self.schema_version,
            "data": self.data,
        }
