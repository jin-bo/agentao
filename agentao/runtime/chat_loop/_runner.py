"""``ChatLoopRunner`` — the inner chat loop body executed by ``Agentao.chat()``.

The loop reads and mutates the same agent state (``messages``,
``context_manager``, ``_last_session_summary_id``, ``_last_user_message``,
``_llm_call_seq`` / ``_llm_call_last_msg_count``) — no shadow copies. The
agent retains the per-turn lifecycle (cancellation token, replay
begin_turn/end_turn, ``_current_token`` bookkeeping) and delegates the
loop body here.

Plugin-hook dispatch and pre-LLM compaction live in sibling mix-in
modules so the file you're reading is mostly the long ``run()`` method
plus the three helpers it calls (``_inject_background_notifications``,
``_call_llm_with_overflow_recovery``, ``_emit_skill_and_memory_diffs``).

**``messages_with_system`` is the persistent prefix, never the request.**
The seven assembly sites in this file all build ``[system] + agent.messages``
and nothing else. The volatile tail (skills, todos, dynamic recall, plan —
stage 0a of ``docs/design/llm-api-adapters.md`` §2.3) is appended in exactly
one place, ``_call_llm_with_overflow_recovery``'s ``_send``, which is the
only code in the package that calls ``agent._llm_call``. That is what keeps
all seven sites correct without seven wirings: none of them can lose or
duplicate a tail they never hold. Appending the tail into
``messages_with_system`` instead would hand it to compaction, to the
threshold estimate twice over, and to the Tier-1 anchor as if it were
history.
"""

from __future__ import annotations

import re
import time
from datetime import datetime
from typing import TYPE_CHECKING, Any, Callable, Dict, List, Optional, Tuple
from xml.sax.saxutils import quoteattr

from ..._tool_image import (
    ToolImageSendError,
    _PendingToolImage,
    is_provider_error,
    mentions_image,
    _ToolImage,
    names_image_property,
    safe_error_label,
    says_type_rejected,
    states_byte_limit,
    status_of,
)
from ...cancellation import AgentCancelledError, CancellationToken
from ...compaction.coordinator import CompactionRequest, CompactionRun
from ...compaction.request import turn_reminder
from ...context_manager import _LENGTH_FINISH_REASONS as _CM_LENGTH_FINISH_REASONS
from ...context_manager import is_context_too_long_error, is_request_too_large_error
from ...skills.provenance import tail_points_into_history
from ...llm._retry import (
    api_error_text,
    _is_image_rejection,
    _is_image_unsupported,
    _is_input_rejection_status,
    _is_tool_schema_error,
)
from ...transport import AgentEvent, EventType
from ..sanitize import canonicalize_tool_arguments, sanitize_assistant_message
from ..tool_availability import OFFER_ALL, ToolAvailability, as_availability
from ..tool_planning import make_tool_result_message
from ._compaction import _CompactionMixin
from ._hook_dispatch import _HookDispatchMixin
from ...plugins.hooks._profile import PROFILE_ID
from ._outcomes import _HookOutcome
from ._serialize import (
    _attach_reasoning,
    _attach_reasoning_echo,
    _attach_thinking_blocks,
    _serialize_tool_call,
)

if TYPE_CHECKING:  # pragma: no cover - import-time only
    from ...agent import Agentao


# ``finish_reason`` spellings that mean "output was truncated at the token
# limit". One set, shared with the compaction summarizer; see
# ``context_manager._LENGTH_FINISH_REASONS``.
_LENGTH_FINISH_REASONS = _CM_LENGTH_FINISH_REASONS

# Refuse to keep re-issuing after this many *consecutive* length-truncated
# tool-call turns. Because the truncation path never runs ``execute()`` (so the
# planner's doom-loop detector never sees these calls), this is the fast-fail
# backstop that keeps a model stuck re-truncating the same oversized call from
# burning the whole ``max_iterations`` budget. Matches ``DOOM_LOOP_THRESHOLD``.
LENGTH_TRUNCATION_ABORT_THRESHOLD = 3


def _is_length_truncation(finish_reason) -> bool:
    """True when ``finish_reason`` signals output-token-limit truncation."""
    return (
        isinstance(finish_reason, str)
        and finish_reason.strip().lower() in _LENGTH_FINISH_REASONS
    )


# Substituted for an empty final assistant message (see
# ``_handle_final_response``) so history stays valid for strict API proxies.
EMPTY_REASONING_ONLY_PLACEHOLDER = "[No text response]"
EMPTY_RESPONSE_PLACEHOLDER = "[No response]"
# The answer of a turn the doom-loop guard ended with no assistant text. The
# sub-agent wrapper treats it as harness text, never as the child's answer.
DOOM_LOOP_PLACEHOLDER = "Tool execution halted by doom-loop detection."

# ``incomplete_reason`` is the single closed vocabulary for one question — why
# this turn's ``final_text`` is not a complete, model-authored answer. Every
# turn-ending path in ``run()`` commits exactly one of these (or ``None`` for a
# real answer); there is no unclassified ending. Three sub-families:
#
#   the turn ended normally and the model simply produced no answer
#       NO_OUTPUT       — nothing at all
#       REASONING_ONLY  — reasoning, but no answer text
#   the harness halted a turn that was not converging, so whatever text came
#   back (a canned string, or the model's own partial text) is incomplete
#       LENGTH_TRUNCATED — output cut off at the token limit (a tool call whose
#                          arguments were truncated, or a final answer cut off
#                          mid-sentence)
#       DOOM_LOOP        — the same call repeated until the detector fired
#       MAX_ITERATIONS   — the tool-call budget ran out before the model
#                          answered, so the caller receives the last partial
#                          text (or the canned "Maximum tool call iterations
#                          reached." string)
#   the LLM call itself failed and never yielded a turn
#       LLM_ERROR       — the provider call raised (5xx / rate limit / auth)
#                          after retries; the harness returned its own
#                          ``[LLM API error: …]`` notice, not a model answer
#
# ``max_iterations`` also rides a sticky transport flag
# (``NonInteractiveTransport.max_iterations_hit``), reached through the
# ``transport.on_max_iterations`` interaction callback, which carries its own
# exit code (4). The two are not redundant: the flag is set when the cap is
# *hit* — even if a host hook then continues past it and the turn goes on to
# answer — whereas this field is committed only when a turn *ends* at the cap
# (``_resolve_stop_hook`` clears it on force-continue). Keeping both preserves
# that distinction; ``cli/run.py::_classify_outcome`` checks the flag first, so
# ``agentao run`` still exits 4. The field exists because the flag lives on one
# transport class: an embedded host reading ``agent.last_turn`` has no other way
# to tell a capped turn from an answered one, and without it ``is_answer``
# reports ``True`` for a turn whose "answer" is a harness string.
#
# These are the wire values hosts branch on, so they are part of the event
# contract — see developer-guide part-4/2-agent-events.md.
INCOMPLETE_NO_OUTPUT = "no_output"
INCOMPLETE_REASONING_ONLY = "reasoning_only"
INCOMPLETE_LENGTH_TRUNCATED = "length_truncated"
INCOMPLETE_DOOM_LOOP = "doom_loop"
INCOMPLETE_MAX_ITERATIONS = "max_iterations"
INCOMPLETE_LLM_ERROR = "llm_error"
# A plugin hook ended the turn: a ``PreToolUse`` / ``PostToolUse`` /
# ``PostToolUseFailure`` hook returned ``continue: false`` (the tools ran), or a
# ``UserPromptSubmit`` hook blocked or stopped the prompt (nothing ran,
# ``tool_count`` is 0). What did not happen is the model's answer, so this is
# an incomplete turn rather than an error — and a *deliberate* one, which is why
# it also joins the halted family below: hook text must not clear it.
INCOMPLETE_HOOK_STOP = "hook_stop"

#: The reference's `Stop` reentry cap. agentao's own default is 3 and stays 3
#: for `agentao-v1`; a continuation produced by a profile rule gets this one.
PROFILE_STOP_REENTRY_CAP = 8

# The complete closed set — the ``incomplete_reason`` wire vocabulary. The CLI
# maps each of these to an error envelope; a parity test binds the two so the
# two lists cannot drift.
INCOMPLETE_ANSWER_REASONS = frozenset({
    INCOMPLETE_NO_OUTPUT,
    INCOMPLETE_REASONING_ONLY,
    INCOMPLETE_LENGTH_TRUNCATED,
    INCOMPLETE_DOOM_LOOP,
    INCOMPLETE_MAX_ITERATIONS,
    INCOMPLETE_LLM_ERROR,
    INCOMPLETE_HOOK_STOP,
})

# The "harness halted a non-converging turn" family. Hook text or a re-entry
# cap does not make such a turn converge, so its classification must survive
# the ``_resolve_stop_hook`` paths that clear the answerless family. (LLM_ERROR
# is not here: it never reaches ``_resolve_stop_hook`` — see the error-return
# path in ``run()``.)
_HALTED_REASONS = frozenset({
    INCOMPLETE_LENGTH_TRUNCATED,
    INCOMPLETE_DOOM_LOOP,
    INCOMPLETE_HOOK_STOP,
    INCOMPLETE_MAX_ITERATIONS,
})


# Model-facing tool-result stamped on every tool call in an assistant message
# that was truncated at the output-token limit. Such a message was cut off, so
# the streamed tool-call arguments may be truncated — the JSON can even balance
# by luck and parse into *valid-but-wrong* args. We refuse to execute any of
# them (a single destructive call with silently-truncated args is worse than a
# retry) and ask the model to re-issue.
LENGTH_TRUNCATED_TOOL_CALL_MESSAGE = (
    "Tool call not executed: the assistant message was cut off at the output "
    "token limit (finish_reason=length), so this call's arguments may be "
    "truncated and untrustworthy. Nothing was run. Re-issue the tool call with "
    "complete arguments (and a shorter response if you were near the limit)."
)


#: The text that takes an image's place in history once it is removed (#480).
#: Worded so the model does not treat it as an attachment it can still open,
#: and true even when an earlier turn's model did see the image.
_IMAGE_REMOVED_NOTES = {
    "provider_rejected": (
        "[Image removed from the conversation history after the model "
        "provider rejected it. It can no longer be viewed.]"
    ),
    "model_unsupported": (
        "[Image removed from the conversation history because the current "
        "model does not accept image input. It can no longer be viewed.]"
    ),
}

#: Appended to the turn's ``[LLM API error: …]`` when images were removed.
#: The user's text stays in history, so it is not asked for again.
_IMAGE_REJECTED_GUIDANCE = (
    "\n\nImage content in this conversation's history was removed because "
    "the model provider rejected it; your text was kept. Re-attach the image "
    "(PNG, JPEG, GIF or WEBP), switch to a model that accepts it, or ask to "
    "continue from the text alone."
)


#: A base64 ``data:`` URL inside error text a provider echoed back. The
#: payload may be URL-safe (``-``/``_``) or JSON-escaped (``\/``); a base64 run
#: ends at a quote, space or brace, so the text after it is kept.
_DATA_URL_IN_TEXT = re.compile(
    r"data:([\w.+-]+\\*/[\w.+-]+);base64,(?:[A-Za-z0-9+/=_-]|\\+/)+"
)


def _elide_data_url(match: "re.Match[str]") -> str:
    return f"data:{match.group(1)};base64,[…]"


def _image_part_count(message: Any) -> int:
    """How many ``image_url`` parts a history message carries."""
    if not isinstance(message, dict):
        return 0
    content = message.get("content")
    if not isinstance(content, list):
        return 0
    return sum(
        1 for part in content
        if isinstance(part, dict) and part.get("type") == "image_url"
    )


def _sent_texts(messages: Any) -> List[str]:
    """The ``user`` and ``tool`` text in history, for the echo check.

    Not ``assistant``: the turn-ending ``[LLM API error: …]`` replies quote
    earlier rejections word for word, so counting them would read the next
    real rejection with the same wording as an echo (#486).
    """
    texts: List[str] = []
    for message in messages if isinstance(messages, list) else []:
        if not isinstance(message, dict) or message.get("role") not in ("user", "tool"):
            continue
        content = message.get("content")
        if isinstance(content, str):
            texts.append(content)
        elif isinstance(content, list):
            texts.extend(
                part["text"] for part in content
                if isinstance(part, dict) and part.get("type") == "text"
                and isinstance(part.get("text"), str)
            )
    return texts


class ChatLoopRunner(_CompactionMixin, _HookDispatchMixin):
    """Run one ``chat()`` turn for an :class:`agentao.agent.Agentao`."""

    def __init__(
        self,
        agent: "Agentao",
        *,
        stop_reentry_cap: int = 3,
    ) -> None:
        self._agent = agent
        # The tools the endpoint excludes, as the last request was built
        # from them. That response's history normalization and execution
        # use this same answer (docs/design/mcp-tool-schema-compat.md D7).
        self._availability: ToolAvailability = OFFER_ALL
        # Tokens of a tail the overflow ladder rebuilt after a compaction,
        # or ``None`` when the request carried the one the iteration built.
        self._sent_tail_tokens: Optional[int] = None
        # The tool image the last batch left for the next model request
        # (docs/design/tool-result-media.md Q3). The runner is built fresh per
        # ``chat()``, so an image a turn never sent goes with it.
        self._pending_tool_image: Optional[_PendingToolImage] = None
        # Whether the response just returned came from a send that carried a
        # tool image: then no history anchor is set (Q7 item 2).
        self._sent_tool_image: bool = False
        # Counters reset per chat() because ChatLoopRunner is
        # instantiated fresh by Agentao._chat_inner.
        self._stop_reentries: int = 0
        self._stop_reentry_cap: int = stop_reentry_cap
        # Consecutive length-truncated tool-call turns (see
        # ``_handle_length_truncated_tool_calls``). Reset on any turn that is
        # not a length-truncation so only back-to-back truncations accumulate.
        self._consecutive_length_truncations: int = 0

    # ------------------------------------------------------------------
    # Loop-step decisions
    # ------------------------------------------------------------------

    class _Step:
        """A branch helper's verdict on how ``run()`` should proceed.

        ``action`` is one of:
          - ``"return"``   — end the turn, hand ``value`` back to the caller.
          - ``"continue"`` — restart ``while True`` (Stop-hook re-entry);
            ``iteration`` is reset to 0 by ``run()``.
          - ``"proceed"``  — fall straight through to the next LLM call
            (max-iter ``continue`` / ``new_instruction`` actions).
          - ``"loop"``     — normal end of a tool-call iteration; carries the
            refreshed skill/memory bookkeeping back into the loop.
        """

        __slots__ = (
            "action", "value", "messages_with_system",
            "system_prompt", "active_skills", "memory_version",
        )

        def __init__(
            self,
            action: str,
            *,
            value: Optional[str] = None,
            messages_with_system=None,
            system_prompt=None,
            active_skills=None,
            memory_version=None,
        ) -> None:
            self.action = action
            self.value = value
            self.messages_with_system = messages_with_system
            self.system_prompt = system_prompt
            self.active_skills = active_skills
            self.memory_version = memory_version

    # Per-site differences in Stop-hook handling. The four sites
    # (max-iterations / doom-loop / length-truncation / final-response)
    # share one code path
    # (``_resolve_stop_hook``); only the log text, the ``force_continue``
    # telemetry label, and whether ``additional_contexts`` ride on the
    # answer differ.
    _STOP_SITES = {
        "max_iterations": {
            "reentry_cap_log": "Stop hook reentry cap (%d) hit at max-iterations; ending turn.",
            "force_continue_log": (
                "Stop hook force_continue at max-iterations; "
                "resetting iteration counter (outcome=continue_at_max_iter)."
            ),
            "force_continue_outcome": "continue_at_max_iter",
            "echo_additional_contexts": False,
        },
        "doom_loop": {
            "reentry_cap_log": "Stop hook reentry cap (%d) hit at doom-loop; ending turn.",
            "force_continue_log": "Stop hook force_continue at doom-loop",
            "force_continue_outcome": "continue",
            "echo_additional_contexts": False,
        },
        "hook_stop": {
            "reentry_cap_log": (
                "Stop hook reentry cap (%d) hit after a PostToolUse stop; ending turn."
            ),
            "force_continue_log": "Stop hook force_continue after a PostToolUse stop",
            "force_continue_outcome": "continue",
            "echo_additional_contexts": False,
        },
        "length_truncation": {
            "reentry_cap_log": (
                "Stop hook reentry cap (%d) hit at length-truncation; ending turn."
            ),
            "force_continue_log": "Stop hook force_continue at length-truncation",
            "force_continue_outcome": "continue",
            "echo_additional_contexts": False,
        },
        "final_response": {
            "reentry_cap_log": "Stop hook reentry cap (%d) hit; ending turn.",
            "force_continue_log": None,
            "force_continue_outcome": "continue",
            "echo_additional_contexts": True,
        },
    }

    # ------------------------------------------------------------------
    # Public entry point
    # ------------------------------------------------------------------

    def run(
        self,
        user_message: str,
        max_iterations: int,
        token: CancellationToken,
        images: Optional[List[Dict[str, str]]] = None,
    ) -> str:
        """Execute the inner chat loop for one turn.

        Raises ``AgentCancelledError`` if cancellation was requested
        mid-turn; returns the assistant's final text otherwise (or a
        bracketed status string for hook short-circuits / max-iterations).
        """
        agent = self._agent
        system_reminder = turn_reminder(datetime.now())
        agent._last_user_message = user_message

        hook_outcome = self._dispatch_user_prompt_submit(user_message)
        if hook_outcome.early_return is not None:
            # The model was never called: the text is the harness's notice,
            # so the turn must not read as an answer (``/goal`` would count it
            # as progress, ``agentao run`` would exit 0 on it).
            agent._turn_incomplete_reason = INCOMPLETE_HOOK_STOP
            return hook_outcome.early_return
        user_message = hook_outcome.user_message

        image_fallback_text: Optional[str] = None
        image_fallback_index: Optional[int] = None
        if images:
            # Multimodal turn: emit OpenAI-style content parts (text +
            # image_url). The base64 data rides on the wire here; the LLM
            # request logger summarizes it instead of dumping it.
            content: list = []
            text_with_reminder = system_reminder + user_message
            if text_with_reminder.strip():
                content.append({"type": "text", "text": text_with_reminder})
            for i, img in enumerate(images):
                try:
                    mime_type = img["mimeType"]
                    data = img["data"]
                except (KeyError, TypeError) as exc:
                    # Fail at the turn boundary with an actionable message
                    # rather than an opaque KeyError deep in the loop.
                    raise ValueError(
                        f"images[{i}] must be a dict with 'mimeType' and 'data' "
                        f"keys; got {img!r}"
                    ) from exc
                if not isinstance(data, str) or not data or \
                        not isinstance(mime_type, str) or not mime_type:
                    # Empty data/mimeType would build a malformed
                    # `data:...;base64,` URL the LLM API rejects opaquely.
                    raise ValueError(
                        f"images[{i}] must have non-empty string 'data' and "
                        f"'mimeType'; got {img!r}"
                    )
                data_url = f"data:{mime_type};base64,{data}"
                content.append({
                    "type": "image_url",
                    "image_url": {"url": data_url},
                })
            image_fallback_text = (
                system_reminder
                + user_message
                + self._render_image_reference_fallback(images)
            )
            image_fallback_index = len(agent.messages)
            agent.add_message("user", content)
        else:
            agent.add_message("user", system_reminder + user_message)

        # Build system prompt (injects all memories)
        system_prompt = agent._build_system_prompt()

        messages_with_system = [
            {"role": "system", "content": system_prompt}
        ] + agent.messages

        self._availability = self._current_availability()
        tools = agent.tools.to_openai_format(
            plan_mode=agent._plan_mode,
            key=self._availability.key,
            excluded=self._availability.excluded,
        )

        # Reset doom-loop counter for this chat() invocation
        agent.tool_runner.reset()

        # System prompt dirty-flag: only rebuild when skills or memories change.
        # Since 0.4.27 the system message no longer reads the *active* set —
        # the catalogue lists active skills too — so an activation rebuilds a
        # byte-identical string. The active set stays in the flag because the
        # same comparison drives the skill-diff events.
        current_active_skills = frozenset(agent.skill_manager.get_active_skills().keys())
        current_memory_version = agent.memory_manager.write_version

        iteration = 0
        assistant_message = None
        while True:
            if iteration >= max_iterations:
                step = self._handle_iteration_cap(
                    max_iterations=max_iterations,
                    assistant_message=assistant_message,
                    messages_with_system=messages_with_system,
                    system_prompt=system_prompt,
                )
                if step.action == "return":
                    return step.value
                # Both "proceed" (transport continue / new_instruction) and
                # "continue" (Stop-hook re-entry) reset the budget; only the
                # latter restarts the loop instead of falling through.
                messages_with_system = step.messages_with_system
                system_prompt = step.system_prompt
                iteration = 0
                if step.action == "continue":
                    continue

            iteration += 1
            agent.llm.logger.info(f"LLM iteration {iteration}/{max_iterations}")

            # One threshold estimate per iteration, shared by both compaction
            # predicates (T1.3). The ranges are mutually exclusive (micro
            # 55-80%, full >80%) and microcompaction only lowers the count, so
            # reusing the pre-mutation estimate yields the same fire/no-op
            # decision as recomputing — without the redundant second estimate.
            # One volatile-tail build per iteration, shared by the threshold
            # estimate, the request itself and the anchor arithmetic below.
            # Building it again for the request would spend a second
            # memory-recall pass and could hand the estimate a different tail
            # than the request carried, which is the one thing the anchor
            # subtraction cannot tolerate.
            #
            # Skill bodies first: they are history, so the estimate and the
            # compaction below must see them, and the tail's pointer to them
            # must hold (#552).
            messages_with_system = self._sync_skill_state(
                messages_with_system, system_prompt,
            )
            tail_msg, tail_tokens = self._volatile_tail()
            est_tokens = agent.context_manager._threshold_token_estimate(
                messages_with_system, tail_tokens=tail_tokens, tools=tools,
            )
            messages_with_system, system_prompt = self._maybe_microcompact(
                messages_with_system, system_prompt, tokens=est_tokens,
            )
            # Taken after microcompaction: it replaces the list but never
            # clips an MCP skill's activation result, so a pointer survives
            # it, and rebuilding would spend a recall pass for nothing.
            history_before = agent.messages
            messages_with_system, system_prompt = self._maybe_full_compress(
                messages_with_system, system_prompt, tokens=est_tokens,
                cancellation_token=token,
            )
            if agent.messages is not history_before:
                # A compaction replaced history and may have removed a
                # skill's loaded body: load it again (#552).
                messages_with_system = self._sync_skill_state(
                    messages_with_system, system_prompt,
                )
                if tail_points_into_history(tail_msg):
                    # The tail points at a skill's body in history, which the
                    # compaction may have removed (#552). A tail without a
                    # pointer is still right: no recall pass.
                    tail_msg, tail_tokens = self._volatile_tail()
            messages_with_system = self._inject_background_notifications(
                messages_with_system, system_prompt,
            )

            # A ``"refresh_tools": true`` MCP server changed its tool list
            # (docs/design/mcp-tool-list-changed.md): send the new one.
            refreshed = self._refresh_mcp_tools()
            # The endpoint's exclusions, read again: a ``/model`` switch from
            # another thread, or a refresh, changes them (design D6).
            availability = self._current_availability()
            if refreshed or availability != self._availability:
                self._availability = availability
                tools = agent.tools.to_openai_format(
                    plan_mode=agent._plan_mode,
                    key=availability.key,
                    excluded=availability.excluded,
                )

            # Check cancellation before each LLM call (e.g. Ctrl+C fired during
            # tool execution of the previous iteration).
            token.check()

            # Signal transport to reset display before each LLM call
            agent.transport.emit(AgentEvent(EventType.TURN_START, {}))

            llm_outcome = self._call_llm_with_overflow_recovery(
                messages_with_system,
                system_prompt,
                tools,
                token,
                tail=tail_msg,
                image_fallback_text=image_fallback_text if iteration == 1 else None,
                image_fallback_index=image_fallback_index if iteration == 1 else None,
            )
            if llm_outcome.error_return is not None:
                # The LLM call failed and was swallowed into a ``[LLM API
                # error: …]`` notice (see ``_call_llm_with_overflow_recovery``).
                # This return bypasses ``_resolve_stop_hook``, so classify the
                # turn here — otherwise the harness's own error notice ships as
                # a successful model answer at exit 0. Same commit discipline as
                # every other ending site: no turn leaves ``run()`` unclassified.
                agent._turn_incomplete_reason = INCOMPLETE_LLM_ERROR
                return llm_outcome.error_return
            response = llm_outcome.response
            messages_with_system = llm_outcome.messages_with_system
            system_prompt = llm_outcome.system_prompt
            if self._sent_tail_tokens is not None:
                # A ladder rung rebuilt the tail; anchor on the one sent.
                tail_tokens = self._sent_tail_tokens

            # Tier 1 token count: record real prompt_tokens from API response.
            # Anchored on the **persistent** prefix — ``messages_with_system``
            # is exactly that, and ``tail_tokens`` is the local estimate of the
            # request-only tail that rode on top of it, subtracted out by
            # ``record_api_usage``. Recording the request's own length and
            # total would make the next slice skip the first new history
            # message and re-charge a tail.
            if getattr(response, "usage", None) and getattr(response.usage, "prompt_tokens", None):
                if self._sent_tool_image:
                    # The endpoint may count the image or drop it silently,
                    # and nothing says which: record the total, set no
                    # anchor (docs/design/tool-result-media.md Q7 item 2).
                    agent.context_manager.record_api_usage(
                        response.usage.prompt_tokens, len(messages_with_system),
                        anchor=False,
                    )
                else:
                    agent.context_manager.record_api_usage(
                        response.usage.prompt_tokens, len(messages_with_system),
                        tail_tokens=tail_tokens,
                    )

            assistant_message = response.choices[0].message
            finish_reason = getattr(response.choices[0], "finish_reason", None)

            # Did the provider actually say why generation stopped? Two
            # producers, one question: the streaming path carries an explicit
            # flag (its ``finish_reason`` falls back to "stop"), while a real
            # ChatCompletion that omits the field simply reports ``None``.
            #
            # Sticky for the whole turn, set by *any* call — not just the last.
            # An intermediate call that ends without a finish_reason may have
            # had its tool-call arguments cut off with nothing to detect it:
            # ``_is_length_truncation`` never fires, so those arguments are
            # executed. That is the sharper hazard, and it is invisible if only
            # the final call is inspected.
            #
            # Reported, never acted on. This deliberately does NOT join
            # ``INCOMPLETE_ANSWER_REASONS`` (see that set's comment): every
            # value there becomes a CLI error envelope, which would turn a
            # merely-unconfirmed turn into a hard failure for every provider
            # that omits the field — the strict behaviour agentao chose not to
            # adopt. It rides its own axis.
            # ``not finish_reason`` rather than ``is None``: the streaming
            # recorder gates on truthiness (``if choice.finish_reason:`` in
            # client.py), so a provider sending ``""`` leaves the flag False
            # there. Testing ``is None`` here would call the identical ``""``
            # reported, and the answer would then depend on whether the turn
            # happened to take the streaming or the bypass path — a transport
            # detail no host can see.
            if not finish_reason or not getattr(
                response, "finish_reason_reported", True
            ):
                agent._turn_finish_reason_missing = True

            if assistant_message.tool_calls:
                if _is_length_truncation(finish_reason):
                    # The message hit the output-token limit mid-stream, so the
                    # tool-call arguments may be truncated. Refuse to execute
                    # them, answer each with a re-issue prompt, and loop.
                    step = self._handle_length_truncated_tool_calls(
                        assistant_message=assistant_message,
                        finish_reason=finish_reason,
                        iteration=iteration,
                        messages_with_system=messages_with_system,
                        system_prompt=system_prompt,
                        active_skills=current_active_skills,
                        memory_version=current_memory_version,
                    )
                else:
                    self._consecutive_length_truncations = 0
                    step = self._handle_tool_calls(
                        assistant_message=assistant_message,
                        iteration=iteration,
                        token=token,
                        messages_with_system=messages_with_system,
                        system_prompt=system_prompt,
                        active_skills=current_active_skills,
                        memory_version=current_memory_version,
                    )
                if step.action == "return":
                    return step.value
                messages_with_system = step.messages_with_system
                system_prompt = step.system_prompt
                # Both "loop" and a batch ending's Stop-hook "continue" carry
                # the post-batch bookkeeping; the length-truncation path
                # carries none and leaves it as it was.
                if step.active_skills is not None:
                    current_active_skills = step.active_skills
                    current_memory_version = step.memory_version
                if step.action == "continue":  # batch-ending Stop-hook re-entry
                    iteration = 0
                    continue
            else:
                self._consecutive_length_truncations = 0
                step = self._handle_final_response(
                    assistant_message=assistant_message,
                    iteration=iteration,
                    system_prompt=system_prompt,
                    finish_reason=finish_reason,
                )
                if step.action == "continue":  # Stop-hook re-entry
                    messages_with_system = step.messages_with_system
                    system_prompt = step.system_prompt
                    iteration = 0
                    continue
                return step.value

    # ------------------------------------------------------------------
    # Loop-branch helpers
    # ------------------------------------------------------------------

    def _handle_iteration_cap(
        self,
        *,
        max_iterations: int,
        assistant_message,
        messages_with_system: list,
        system_prompt: str,
    ) -> "ChatLoopRunner._Step":
        """Resolve the iteration-budget exhaustion at the top of the loop.

        Consults ``transport.on_max_iterations`` and, on ``"stop"``,
        finalizes the turn through the shared Stop-hook path (which may
        itself force a re-entry).
        """
        agent = self._agent
        pending = []
        if assistant_message and getattr(assistant_message, "tool_calls", None):
            for tc in assistant_message.tool_calls:
                pending.append({"name": tc.function.name, "args": tc.function.arguments})

        _handler = getattr(agent.transport, "on_max_iterations", None)
        result = _handler(max_iterations, pending) if callable(_handler) else {"action": "stop"}
        action = result.get("action", "stop")
        if action == "continue":
            return ChatLoopRunner._Step(
                "proceed",
                messages_with_system=messages_with_system,
                system_prompt=system_prompt,
            )
        if action == "new_instruction":
            new_msg = result.get("message", "")
            if new_msg:
                # The date reminder marks it as a request, so a compaction
                # keeps this instruction and not the one it replaced.
                agent.messages.append({
                    "role": "user",
                    "content": turn_reminder(datetime.now()) + new_msg,
                })
                messages_with_system = [
                    {"role": "system", "content": system_prompt}
                ] + agent.messages
            return ChatLoopRunner._Step(
                "proceed",
                messages_with_system=messages_with_system,
                system_prompt=system_prompt,
            )

        # action == "stop": finalize max-iter inside the loop body so a
        # Stop hook ``force_continue`` can re-enter ``while True``.
        agent.llm.logger.warning(
            f"Maximum tool call iterations ({max_iterations}) reached"
        )
        assistant_content_max = (
            assistant_message.content if assistant_message else None
        ) or "Maximum tool call iterations reached."
        reasoning_content_max = (
            getattr(assistant_message, "reasoning_content", None)
            if assistant_message else None
        )
        final_msg_max: Dict[str, Any] = {
            "role": "assistant",
            "content": assistant_content_max,
        }
        _attach_reasoning_echo(final_msg_max, reasoning_content_max)
        if sanitize_assistant_message(final_msg_max):
            agent.llm.logger.warning(
                "Sanitised max-iteration assistant message (lone surrogates and/or "
                "invisible Unicode tag characters)"
            )
        return self._resolve_stop_hook(
            turn_end_reason="max_iterations",
            assistant_content=assistant_content_max,
            final_msg=final_msg_max,
            system_prompt=system_prompt,
            incomplete_reason=INCOMPLETE_MAX_ITERATIONS,
        )

    def _serialize_and_record_assistant_tool_message(
        self,
        assistant_message,
        iteration: int,
    ):
        """Normalize, serialize, sanitize and append a tool-call assistant message.

        Shared by the execute path (:meth:`_handle_tool_calls`) and the
        length-truncation path (:meth:`_handle_length_truncated_tool_calls`)
        so both record byte-identical history — the assistant message and its
        answering tool results must agree on ids/names regardless of whether
        the calls ran. Emits nothing: the reasoning streamed as ``THINKING``
        and the text as ``LLM_TEXT`` (``runtime/llm_call.py``). Appends the
        message to ``agent.messages``, and returns
        ``(assistant_msg, clean_tool_calls, reasoning_content)``.
        """
        agent = self._agent

        # Pre-pass: clean surrogates and repair tool names so the history
        # serializer and the runner see identical ids/names/arguments
        # (frozen SDK objects otherwise diverge between the two paths).
        clean_tool_calls, tcs_changed = (
            agent.tool_runner.normalize_tool_calls(
                assistant_message.tool_calls, availability=self._availability,
            )
        )

        # The reasoning already streamed as ``THINKING`` (``llm_call.py``).
        reasoning_content = getattr(assistant_message, "reasoning_content", None)

        assistant_msg: Dict[str, Any] = {
            "role": "assistant",
            "content": assistant_message.content or "",
            "tool_calls": [
                _serialize_tool_call(tc, logger=agent.llm.logger)
                for tc in clean_tool_calls
            ],
        }
        _attach_reasoning(assistant_msg, reasoning_content)
        _attach_thinking_blocks(assistant_msg, assistant_message)

        msg_sanitized = sanitize_assistant_message(assistant_msg)
        if tcs_changed or msg_sanitized:
            agent.llm.logger.warning(
                "Sanitised outbound assistant message (lone surrogates and/or "
                "invisible Unicode tag characters) (iteration %d)",
                iteration,
            )
        agent.messages.append(assistant_msg)
        return assistant_msg, clean_tool_calls, reasoning_content

    def _handle_length_truncated_tool_calls(
        self,
        *,
        assistant_message,
        finish_reason,
        iteration: int,
        messages_with_system: list,
        system_prompt: str,
        active_skills: frozenset,
        memory_version: int,
    ) -> "ChatLoopRunner._Step":
        """Record a length-truncated tool-call message without executing it.

        When the assistant message hit the output-token limit its streamed
        tool-call arguments may be cut off mid-JSON — the repair pipeline can
        even balance the brackets by luck and yield *valid-but-wrong* args — so
        running any of them risks a destructive call the model never finished
        composing.

        We still append the assistant message (history must carry the
        ``tool_calls``) and answer each call with a re-issue prompt so the
        request stays well-formed, then ``"loop"`` — the model re-issues with
        complete arguments. Nothing runs, so the planner's doom-loop detector
        never sees these calls; a dedicated consecutive-truncation counter is
        the fast-fail backstop (after :data:`LENGTH_TRUNCATION_ABORT_THRESHOLD`
        it finalizes the turn through the Stop hook) so a model stuck
        re-truncating an oversized call cannot burn the whole ``max_iterations``
        budget.
        """
        agent = self._agent
        self._consecutive_length_truncations += 1
        agent.llm.logger.warning(
            "Assistant message truncated at the output-token limit "
            "(finish_reason=%s) with %d tool call(s) in iteration %d "
            "(consecutive #%d); refusing to execute and asking the model to "
            "re-issue",
            finish_reason,
            len(assistant_message.tool_calls),
            iteration,
            self._consecutive_length_truncations,
        )

        assistant_msg, _clean_tool_calls, reasoning_content = (
            self._serialize_and_record_assistant_tool_message(
                assistant_message, iteration
            )
        )
        # The model *made* these calls even though none ran — count them so
        # TURN_END telemetry matches the execute path (turn.py reports
        # ``_turn_tool_count``).
        agent._turn_tool_count = (
            getattr(agent, "_turn_tool_count", 0) + len(assistant_msg["tool_calls"])
        )

        # Answer every truncated call so the assistant message is followed by
        # matching tool results (strict Chat-Completions APIs reject an
        # unanswered tool_call on the next request). ``normalize_tool_calls``
        # (run inside the shared helper) already guaranteed a non-empty id; a
        # call truncated before its name streamed keeps ``name == ""``, so we
        # stamp the same placeholder on the assistant tool_call and its result
        # in lock-step — strict proxies reject a name mismatch between the two.
        for serialized_tc in assistant_msg["tool_calls"]:
            call_id = serialized_tc["id"]
            fn = serialized_tc.get("function")
            if not isinstance(fn, dict):
                fn = {}
                serialized_tc["function"] = fn
            name = fn.get("name") or "unknown"
            fn["name"] = name
            agent.messages.append(make_tool_result_message(
                call_id,
                name,
                LENGTH_TRUNCATED_TOOL_CALL_MESSAGE,
            ))

        messages_with_system = [
            {"role": "system", "content": system_prompt}
        ] + agent.messages

        if self._consecutive_length_truncations >= LENGTH_TRUNCATION_ABORT_THRESHOLD:
            # The model keeps truncating the same oversized call; re-issuing
            # again would only repeat it. Finalize the turn through the shared
            # Stop-hook path (which may still force a re-entry).
            agent.llm.logger.warning(
                "Tool calls truncated at the output-token limit %d times in a "
                "row; ending the turn instead of re-issuing further",
                self._consecutive_length_truncations,
            )
            assistant_content = (assistant_msg.get("content") or "").strip() or (
                "Tool calls were repeatedly cut off at the output-token limit "
                "and could not be completed."
            )
            final_msg: Dict[str, Any] = {
                "role": "assistant",
                "content": assistant_content,
            }
            _attach_reasoning_echo(final_msg, reasoning_content)
            if sanitize_assistant_message(final_msg):
                agent.llm.logger.warning(
                    "Sanitised length-truncation abort message (lone surrogates and/or "
                    "invisible Unicode tag characters)"
                )
            # The harness gave up on a turn the model could not get through, so
            # ``assistant_content`` is either our canned string or whatever
            # partial text preceded the truncated calls — incomplete either way.
            return self._resolve_stop_hook(
                turn_end_reason="length_truncation",
                assistant_content=assistant_content,
                final_msg=final_msg,
                system_prompt=system_prompt,
                incomplete_reason=INCOMPLETE_LENGTH_TRUNCATED,
            )

        return ChatLoopRunner._Step(
            "loop",
            messages_with_system=messages_with_system,
            system_prompt=system_prompt,
            active_skills=active_skills,
            memory_version=memory_version,
        )

    def _handle_tool_calls(
        self,
        *,
        assistant_message,
        iteration: int,
        token: CancellationToken,
        messages_with_system: list,
        system_prompt: str,
        active_skills: frozenset,
        memory_version: int,
    ) -> "ChatLoopRunner._Step":
        """Serialize, execute, and account for one batch of tool calls.

        Returns a ``"return"`` / ``"continue"`` step when the doom-loop
        Stop-hook fires, otherwise a ``"loop"`` step carrying the
        refreshed skill/memory bookkeeping. Raises ``AgentCancelledError``
        if cancellation landed during execution.
        """
        agent = self._agent
        agent.llm.logger.info(
            f"Processing {len(assistant_message.tool_calls)} tool call(s) "
            f"in iteration {iteration}"
        )

        assistant_msg, clean_tool_calls, reasoning_content = (
            self._serialize_and_record_assistant_tool_message(
                assistant_message, iteration
            )
        )

        doom_triggered, tool_results = agent.tool_runner.execute(
            clean_tool_calls,
            cancellation_token=token,
            availability=self._availability,
        )
        agent.messages.extend(tool_results)
        self._pending_tool_image = self._take_tool_image()
        # The stop is read **after** the results are appended, never instead of
        # them: ``format_batch`` emits exactly one message per plan, and an
        # assistant ``tool_calls`` entry with no answering ``role:"tool"``
        # message is rejected by strict APIs. Ending the turn is not a rollback.
        _raw_hook_stop = getattr(agent.tool_runner, "last_hook_stop", None)
        # A **string** or nothing. The runner may be a test double — this
        # codebase substitutes ``MagicMock`` agents freely — and a mock attribute
        # is neither ``None`` nor a string, so an ``is not None`` test here would
        # let any stub end a turn it never meant to.
        hook_stop = _raw_hook_stop if isinstance(_raw_hook_stop, str) else None
        # Turn-level telemetry: count tool calls the LLM made this
        # iteration; run_turn reset this to 0 and TURN_END reports the total.
        agent._turn_tool_count = (
            getattr(agent, "_turn_tool_count", 0) + len(clean_tool_calls)
        )
        # One post-batch step runs before any ending is chosen (#632). The hook
        # stop, ``complete_task`` and doom-loop endings used to return before
        # it, so they skipped both halves:
        #
        # 1. Skill/memory events first. A ``save_memory`` or skill activation
        #    in this batch already took effect, so its event fires even when
        #    the batch was cancelled — the event reports what happened.
        # 2. Then the cancel. A cancel wins over every ending, including an
        #    answer ``complete_task`` already produced: the user asked to stop,
        #    and the other calls of a cancelled batch may be incomplete, so an
        #    answer built on them is not one to hand back as a success.
        new_active_skills = frozenset(agent.skill_manager.get_active_skills().keys())
        new_memory_version = agent.memory_manager.write_version
        bookkeeping_changed = (
            new_active_skills != active_skills
            or new_memory_version != memory_version
        )
        if bookkeeping_changed:
            self._emit_skill_and_memory_diffs(
                prev_active=active_skills,
                new_active=new_active_skills,
                prev_memory_version=memory_version,
                new_memory_version=new_memory_version,
            )
            active_skills = new_active_skills
            memory_version = new_memory_version
        if token.is_cancelled:
            raise AgentCancelledError(token.reason)
        # A write to a memory file goes through the ordinary file tools and
        # changes no version, so the files' rendered content is compared
        # instead (design ``file-based-memory.md`` §4.3). Not an event.
        if bookkeeping_changed or agent._memory_files_changed():
            # Rebuilt before the endings too: a Stop hook that forces the turn
            # to continue re-enters with this prompt.
            system_prompt = agent._build_system_prompt()
        if hook_stop is not None:
            # ``continue: false`` on a Post* event ends the **turn**, not the
            # call: the tool already ran and its result is recorded above. The
            # stop maps through the ordinary turn-outcome path, so `agentao run`
            # needs no exit code of its own for it.
            stop_content = hook_stop.strip() or "Turn stopped by a PostToolUse hook."
            final_msg_hook: Dict[str, Any] = {
                "role": "assistant",
                "content": stop_content,
            }
            _attach_reasoning_echo(final_msg_hook, reasoning_content)
            sanitize_assistant_message(final_msg_hook)
            return self._with_bookkeeping(self._resolve_stop_hook(
                turn_end_reason="hook_stop",
                assistant_content=stop_content,
                final_msg=final_msg_hook,
                system_prompt=system_prompt,
                incomplete_reason=INCOMPLETE_HOOK_STOP,
            ), active_skills, memory_version)
        _raw_complete = getattr(agent.tool_runner, "last_task_complete", None)
        if isinstance(_raw_complete, str):
            # ``complete_task`` is the sub-agent's answer, so the turn ends on it
            # as on a final response, with the same Stop hook. Before, the loop
            # went on: the model saw its answer come back as a tool result,
            # called ``complete_task`` again with "see above", and that line
            # became the result the parent read. The real answer was lost.
            final_msg_done: Dict[str, Any] = {
                "role": "assistant",
                "content": _raw_complete.strip(),
            }
            _attach_reasoning_echo(final_msg_done, reasoning_content)
            sanitize_assistant_message(final_msg_done)
            # Judged after the sanitize: an answer of only invisible tag
            # characters is empty once stripped, and is no answer.
            answer = (final_msg_done.get("content") or "").strip()
            if not answer:
                final_msg_done["content"] = EMPTY_RESPONSE_PLACEHOLDER
            return self._with_bookkeeping(self._resolve_stop_hook(
                turn_end_reason="final_response",
                assistant_content=final_msg_done["content"],
                final_msg=final_msg_done,
                system_prompt=system_prompt,
                incomplete_reason=None if answer else INCOMPLETE_NO_OUTPUT,
            ), active_skills, memory_version)
        if doom_triggered:
            doom_content = (assistant_msg.get("content") or "").strip()
            assistant_content_doom = (
                doom_content
                or DOOM_LOOP_PLACEHOLDER
            )
            final_msg_doom: Dict[str, Any] = {
                "role": "assistant",
                "content": assistant_content_doom,
            }
            _attach_reasoning_echo(final_msg_doom, reasoning_content)
            if sanitize_assistant_message(final_msg_doom):
                agent.llm.logger.warning(
                    "Sanitised doom-loop assistant message (lone surrogates and/or "
                    "invisible Unicode tag characters)"
                )
            # ToolRunner's doom counter is NOT reset across a Stop-hook
            # force_continue — re-tripping doom is a reasonable outcome of
            # "host insisted on continuing despite the model misbehaving."
            return self._with_bookkeeping(self._resolve_stop_hook(
                turn_end_reason="doom_loop",
                assistant_content=assistant_content_doom,
                final_msg=final_msg_doom,
                system_prompt=system_prompt,
                incomplete_reason=INCOMPLETE_DOOM_LOOP,
            ), active_skills, memory_version)
        messages_with_system = [
            {"role": "system", "content": system_prompt}
        ] + agent.messages
        return ChatLoopRunner._Step(
            "loop",
            messages_with_system=messages_with_system,
            system_prompt=system_prompt,
            active_skills=active_skills,
            memory_version=memory_version,
        )

    def _handle_final_response(
        self,
        *,
        assistant_message,
        iteration: int,
        system_prompt: str,
        finish_reason: Optional[str] = None,
    ) -> "ChatLoopRunner._Step":
        """Finalize a turn that ended without tool calls."""
        agent = self._agent
        agent.llm.logger.info(f"Reached final response in iteration {iteration}")
        reasoning_content = getattr(assistant_message, "reasoning_content", None)
        assistant_content = assistant_message.content or ""
        truncated = _is_length_truncation(finish_reason)
        incomplete_reason: Optional[str] = None
        if not assistant_content.strip():
            # Some models (byte-level reasoning backends — Kimi, GLM,
            # Qwen-via-Ollama) end a turn with empty/whitespace content and
            # no tool calls. Persisting "" leaves a contentless assistant
            # message that strict API proxies reject on the next turn.
            # Substitute a neutral marker.
            assistant_content = (
                EMPTY_REASONING_ONLY_PLACEHOLDER
                if reasoning_content
                else EMPTY_RESPONSE_PLACEHOLDER
            )
            # The placeholder keeps history valid but is not an answer. Record
            # which kind so hosts can tell "model emitted nothing" from "model
            # reasoned but never answered"; ``_resolve_stop_hook`` commits it
            # once the Stop hook has had its say. Truncation wins over both:
            # when the empty content is the model hitting the output-token limit
            # mid-reasoning (``finish_reason=length``), the actionable fact is
            # "ran out of tokens" (retry smaller), not "chose not to answer".
            incomplete_reason = (
                INCOMPLETE_LENGTH_TRUNCATED
                if truncated
                else INCOMPLETE_REASONING_ONLY if reasoning_content
                else INCOMPLETE_NO_OUTPUT
            )
            agent.llm.logger.warning(
                "Empty final assistant content in iteration %d; "
                "substituted placeholder to keep history valid",
                iteration,
            )
        elif truncated:
            # Non-empty answer, but the model was cut off at the output-token
            # limit mid-sentence — a partial answer, not a complete one. Keep
            # the partial text in history, but flag the turn incomplete so
            # ``agentao run`` does not serve a half-sentence as a finished
            # answer at exit 0.
            incomplete_reason = INCOMPLETE_LENGTH_TRUNCATED
            agent.llm.logger.warning(
                "Final assistant content truncated at the output-token limit "
                "in iteration %d (finish_reason=%s)",
                iteration, finish_reason,
            )
        final_msg: Dict[str, Any] = {"role": "assistant", "content": assistant_content}
        _attach_reasoning(final_msg, reasoning_content)
        _attach_thinking_blocks(final_msg, assistant_message)
        if sanitize_assistant_message(final_msg):
            agent.llm.logger.warning(
                "Sanitised final assistant message (lone surrogates and/or invisible "
                "Unicode tag characters) (iteration %d)", iteration,
            )
        return self._resolve_stop_hook(
            turn_end_reason="final_response",
            assistant_content=assistant_content,
            final_msg=final_msg,
            system_prompt=system_prompt,
            incomplete_reason=incomplete_reason,
        )

    @staticmethod
    def _with_bookkeeping(
        step: "ChatLoopRunner._Step",
        active_skills: frozenset,
        memory_version: int,
    ) -> "ChatLoopRunner._Step":
        """Carry the post-batch skill/memory bookkeeping on an ending's step.

        The batch endings refresh the bookkeeping before they run (#632). On
        a Stop-hook ``continue`` the loop goes on, so it must start from the
        refreshed values, or the next batch would emit the same diff again.
        """
        step.active_skills = active_skills
        step.memory_version = memory_version
        return step

    def _resolve_stop_hook(
        self,
        *,
        turn_end_reason: str,
        assistant_content: str,
        final_msg: Dict[str, Any],
        system_prompt: str,
        incomplete_reason: Optional[str] = None,
    ) -> "ChatLoopRunner._Step":
        """Dispatch the Stop hook and translate its verdict into a step.

        Shared by every turn-ending site (max-iterations, doom-loop,
        length-truncation, hook stop, final-response — including the
        ``complete_task`` end); per-site differences live in
        ``_STOP_SITES``.
        ``final_msg`` is appended to history here (after a possible
        ``blocking_error`` / ``additional_contexts`` rewrite) so the
        original answer never leaks into history on a block.

        ``incomplete_reason`` is the caller's classification of *why* the turn
        has no complete model-authored answer. All four sites pass a value —
        ``final_response`` (``no_output`` / ``reasoning_only`` /
        ``length_truncated``), ``length_truncation``, ``doom_loop``, and
        ``max_iterations`` (which additionally keeps its own exit-4 channel via
        the transport flag; see the vocabulary comment). It is
        recorded on the agent at each return point rather than at substitution
        time, because only here is the turn's outcome final: the Stop hook may
        replace the answer (block), hand the turn back to the loop
        (force-continue), the re-entry cap may fire, or the hook may merely
        decorate the answer (additional_contexts). A hook supplying text cures
        the *answerless* family (``no_output`` / ``reasoning_only``) — the
        caller now receives that text — but does not cure a *halted* turn
        (``length_truncated`` / ``doom_loop`` / ``max_iterations``): hook text
        does not make a non-converging turn converge, so ``_HALTED_REASONS``
        survives the block.
        """
        agent = self._agent
        # Take the answer from the *sanitized* message rather than the
        # caller's local. Every site builds ``final_msg`` from its own
        # ``assistant_content`` string and then sanitizes the dict in place —
        # which rewrites ``final_msg["content"]`` and leaves that local
        # untouched. Since this local is what reaches the Stop hook, the CLI,
        # `agentao run` stdout and the ACP final text, trusting it would ship
        # the reader an answer that history no longer contains: surrogates for
        # the original fix, and invisible smuggled instructions for the tag
        # strip. Re-reading here fixes all four sites at once and keeps a
        # fifth from reintroducing the split.
        sanitized_content = final_msg.get("content")
        if isinstance(sanitized_content, str):
            assistant_content = sanitized_content
        site = self._STOP_SITES[turn_end_reason]
        stop_result = self._dispatch_stop(
            turn_end_reason=turn_end_reason,
            last_assistant_message=assistant_content,
        )

        if stop_result.blocking_error:
            blocked = f"[Blocked by Stop hook] {stop_result.blocking_error}"
            final_msg["content"] = blocked
            agent.messages.append(final_msg)
            # The hook supplied the text the caller receives, so an *answerless*
            # turn (no_output / reasoning_only) is no longer answerless. A
            # *halted* turn (length_truncated / doom_loop) is not cured by hook
            # text — it still never converged — so its classification survives,
            # keeping ``agentao run`` at exit 1 instead of serving the hook's
            # diagnostic string as a successful answer.
            agent._turn_incomplete_reason = (
                incomplete_reason if incomplete_reason in _HALTED_REASONS else None
            )
            self._emit_stop_hook_fired(
                outcome="block",
                turn_end_reason=turn_end_reason,
                stop_result=stop_result,
            )
            return ChatLoopRunner._Step("return", value=blocked)

        if stop_result.force_continue:
            # The cap is **contract-resolved**: 8 under `claude-code@profile-1`,
            # which is the reference's own number, and 3 under `agentao-v1`,
            # which is what a v1 author's hooks were written against. Keeping 3
            # under a `claude-code` label would make reentries 4 through 8 behave
            # differently on the two tools — the exact class of divergence the
            # profile exists to close. The contract is the one that produced
            # *this* continuation, so a pure v1 setup keeps its number and a
            # mixed session is not silently loosened for hooks that never asked.
            effective_cap = self._stop_reentry_cap
            if stop_result.continuation_contract == PROFILE_ID:
                effective_cap = PROFILE_STOP_REENTRY_CAP
            # Cap check FIRST — without it a cap-hit would fall through to
            # allow and silently mask the pathological hook.
            if self._stop_reentries >= effective_cap:
                agent.llm.logger.warning(site["reentry_cap_log"], effective_cap)
                agent.messages.append(final_msg)
                # Capped: the caller receives ``assistant_content`` unchanged
                # (no hook text substituted), so the turn is exactly as
                # incomplete as when it entered — an answerless or halted turn
                # stays classified. Without this, a capped length_truncation /
                # doom_loop turn would emit ``None`` and exit 0.
                agent._turn_incomplete_reason = incomplete_reason
                self._emit_stop_hook_fired(
                    outcome="reentry_capped",
                    turn_end_reason=turn_end_reason,
                    stop_result=stop_result,
                )
                return ChatLoopRunner._Step("return", value=assistant_content)
            follow_up = (
                stop_result.follow_up_message
                or stop_result.stop_reason
                or "Stop hook requested continuation"
            )
            self._stop_reentries += 1
            if site["force_continue_log"]:
                agent.llm.logger.warning(site["force_continue_log"])
            agent.messages.append(final_msg)
            agent.messages.append({
                "role": "user",
                "content": (
                    "<system-reminder>Stop hook injected this</system-reminder>\n"
                    f"{follow_up}"
                ),
            })
            messages_with_system = [
                {"role": "system", "content": system_prompt}
            ] + agent.messages
            # The turn is not ending — the loop gets another iteration, which
            # will re-classify when it reaches its own ending site. Clearing
            # here keeps an earlier empty iteration from sticking to a turn
            # that goes on to answer (or to end for some other reason).
            agent._turn_incomplete_reason = None
            self._emit_stop_hook_fired(
                outcome=site["force_continue_outcome"],
                turn_end_reason=turn_end_reason,
                stop_result=stop_result,
            )
            return ChatLoopRunner._Step(
                "continue",
                messages_with_system=messages_with_system,
                system_prompt=system_prompt,
            )

        # allow: additional_contexts ride on the answer as a ``<stop-hook>``
        # block unless the hook set ``suppressOutput: true`` (Agentao
        # extension to the Claude semantic, which documents only stdout
        # suppression). Only final-response echoes them — decorating a
        # max-iter / doom-loop fallback string would be unhelpful UX.
        if (
            site["echo_additional_contexts"]
            and stop_result.additional_contexts
            and not stop_result.suppress_output
        ):
            extra = "\n".join(
                f"<stop-hook>\n{ctx}\n</stop-hook>"
                for ctx in stop_result.additional_contexts
            )
            final_msg["content"] = f"{assistant_content}\n{extra}"
            assistant_content = final_msg["content"]
        agent.messages.append(final_msg)
        # ``additional_contexts`` decorates the answer, it does not supply one:
        # an empty turn wrapped in a ``<stop-hook>`` block is still a turn the
        # model never answered, so the classification survives the rewrite.
        agent._turn_incomplete_reason = incomplete_reason
        self._emit_stop_hook_fired(
            outcome="allow",
            turn_end_reason=turn_end_reason,
            stop_result=stop_result,
        )
        return ChatLoopRunner._Step("return", value=assistant_content)

    # ------------------------------------------------------------------
    # Request assembly — the volatile tail (stage 0a)
    # ------------------------------------------------------------------

    def _volatile_tail(self) -> tuple[Optional[Dict[str, Any]], int]:
        """This request's volatile tail message plus its frozen token estimate.

        ``(None, 0)`` when nothing volatile renders, in which case the request
        is byte-for-byte the pre-0a one.

        The returned dict is a plain ``user`` message and is appended to the
        outgoing request only — never to ``agent.messages``. The two existing
        ``<system-reminder>`` patterns (the per-turn date/time, background
        notifications) are both persisted; this one is not, and conflating them
        would pile a todos snapshot into the transcript every turn.

        **It is a second ``user`` message, and on the first request of a turn
        that makes two in a row** (the turn's own user message, then this).
        Chat Completions allows it, and agentao already produced the shape
        before 0a — a background notification lands after a tool batch and the
        next turn's user message follows it. What changed is the frequency:
        every request now, rather than occasionally. Endpoints that enforce
        strict role alternation (native Anthropic, and translators that map
        OpenAI messages 1:1 without merging) reject it, so stage 1's
        ``anthropic-messages`` adapter has to merge consecutive same-role
        messages. Folding the tail into a copy of the preceding message instead
        would only fix a turn's *first* request: every later iteration ends on a
        ``role: "tool"`` message, which cannot carry it.
        """
        agent = self._agent
        text = agent._build_volatile_tail()
        # Type-check the answer, not the attribute: a ``MagicMock`` agent (this
        # suite substitutes them freely) answers this call with a truthy mock,
        # and sending that as message content would put a repr on the wire.
        # Same fail-closed rule as the capability probes in CLAUDE.md.
        if not isinstance(text, str) or not text:
            return None, 0
        msg: Dict[str, Any] = {"role": "user", "content": text}
        try:
            tail_tokens = agent.context_manager.estimate_request_tail_tokens(msg)
        except Exception:  # noqa: BLE001 - estimation never fails a turn
            tail_tokens = 0
        if not isinstance(tail_tokens, int) or isinstance(tail_tokens, bool):
            # Same reason as above. A mock estimate must not reach the anchor
            # arithmetic, which would then subtract a mock from real usage.
            tail_tokens = 0
        return msg, tail_tokens

    # ------------------------------------------------------------------
    # Plugin-hook dispatch
    # ------------------------------------------------------------------

    def _sync_skill_state(self, messages_with_system: list, system_prompt: str) -> list:
        """Persist active skills' bodies in history, then rebuild the request (#552).

        Idempotent: the skill manager derives what is missing from history
        alone (``skill_state_messages``), so a call that finds nothing to add
        returns ``messages_with_system`` unchanged. Called before the request
        is estimated and compacted, so a newly loaded body counts against the
        budget, and again wherever a compaction replaced history.
        """
        agent = self._agent
        try:
            # A host manager whose ``get_skills_context`` predates the
            # ``history`` keyword sends every body in the tail
            # (``prompts/builder.py``): persisting it too would send it twice.
            from ...tools.skill import _takes

            if not _takes(agent.skill_manager.get_skills_context, "history"):
                return messages_with_system
            pending = getattr(agent.skill_manager, "skill_state_messages", None)
            notes = pending(agent.messages) if callable(pending) else None
        except Exception:
            agent.llm.logger.warning("Could not sync skill-state messages", exc_info=True)
            return messages_with_system
        # Check the answer, not the attribute: a stand-in manager answers
        # anything. The tail still carries a body this leaves out.
        if not isinstance(notes, list) or not notes or not all(
            isinstance(n, str) and n for n in notes
        ):
            return messages_with_system
        for note in notes:
            agent.messages.append({"role": "user", "content": note})
        return [{"role": "system", "content": system_prompt}] + agent.messages

    def _inject_background_notifications(
        self,
        messages_with_system: list,
        system_prompt: str,
    ) -> list:
        agent = self._agent
        if agent.bg_store is None:
            return messages_with_system
        # ``is False``, not falsiness: only a runtime explicitly marked as a
        # non-consumer (a sub-agent) skips the drain. See
        # ``Agentao._wire_tooling``.
        if getattr(agent, "_drains_background_notifications", True) is False:
            return messages_with_system
        bg_notes = agent.bg_store.drain_notifications()
        if not bg_notes:
            return messages_with_system
        # A finished task's result may carry MCP skill origins from the
        # conversation that launched it: re-arm the gates here, or withhold.
        # Per note, so withholding one task's result never blanks another's.
        admit = getattr(agent, "_mcp_admit", None)
        if callable(admit):
            bg_notes = [admit(note) for note in bg_notes]
        note_content = "\n\n".join(bg_notes)
        agent.messages.append({
            "role": "user",
            "content": (
                f"<system-reminder>\n"
                f"Background agent update:\n{note_content}\n"
                f"</system-reminder>"
            ),
        })
        messages_with_system = [
            {"role": "system", "content": system_prompt}
        ] + agent.messages
        agent.transport.emit(AgentEvent(EventType.BACKGROUND_NOTIFICATION_INJECTED, {
            "note_count": len(bg_notes),
            "content": note_content,
        }))
        return messages_with_system

    # ------------------------------------------------------------------
    # LLM call with API-overflow recovery
    # ------------------------------------------------------------------

    class _LlmOutcome:
        __slots__ = ("response", "messages_with_system", "system_prompt", "error_return")

        def __init__(
            self,
            *,
            response=None,
            messages_with_system=None,
            system_prompt=None,
            error_return: Optional[str] = None,
        ) -> None:
            self.response = response
            self.messages_with_system = messages_with_system
            self.system_prompt = system_prompt
            self.error_return = error_return

    def _current_availability(self) -> ToolAvailability:
        """The tools the endpoint excludes now; nothing, when that is unknown.

        A failure is logged and excludes nothing: today's behaviour, where
        every tool is offered. A stand-in agent's answer is not a
        ``ToolAvailability`` and excludes nothing too.
        """
        agent = self._agent
        probe = getattr(agent, "_tool_availability", None)
        if not callable(probe):
            return OFFER_ALL
        try:
            return as_availability(probe())
        except AgentCancelledError:
            raise
        except Exception:
            agent.llm.logger.warning(
                "Could not tell which tools this endpoint offers; offering all",
                exc_info=True,
            )
            return OFFER_ALL

    def _refresh_mcp_tools(self) -> bool:
        """Re-register the tools of MCP servers that changed their list.

        A failure is logged and the request goes out with the tools it had:
        a server's tool list must not end the turn. A cancel still does.
        """
        agent = self._agent
        refresh = getattr(agent, "_refresh_mcp_tools", None)
        if refresh is None:
            return False
        try:
            # ``is True``, not truthiness: a stand-in agent answers anything.
            return refresh() is True
        except AgentCancelledError:
            raise
        except Exception:
            agent.llm.logger.warning("MCP tool-list refresh failed", exc_info=True)
            return False

    def _call_llm_with_overflow_recovery(
        self,
        messages_with_system: list,
        system_prompt: str,
        tools: list,
        token: CancellationToken,
        tail: Optional[Dict[str, Any]] = None,
        image_fallback_text: Optional[str] = None,
        image_fallback_index: Optional[int] = None,
    ) -> "ChatLoopRunner._LlmOutcome":
        """Send one request, recovering from image rejection and overflow.

        Every ``_llm_call`` in the package goes through ``_send`` below, which
        is where — and the only place where — the request-only volatile tail is
        appended to the persistent prefix. The same ``tail`` is reused for
        every attempt on the ladder while history is unchanged. Once a rung
        replaced history, a tail that carries an active-skills pointer is
        built again: an active MCP skill's block reads as a pointer to its
        ``activate_skill`` result while that result is in history (#552),
        and a compaction can remove it. A tail without one is kept, so no
        recall pass is spent for nothing. The
        tokens of the tail actually sent are left on
        ``self._sent_tail_tokens`` for the caller's anchor.
        """
        agent = self._agent
        self._sent_tail_tokens = None
        self._sent_tool_image = False
        built_for = agent.messages
        # Only the first send of this logical request may carry the tool
        # image, and it is released whatever happens to that send (Q3, Q7).
        pending = self._pending_tool_image
        self._pending_tool_image = None
        if pending is not None and self._tool_image_latched():
            pending = None

        def _send(persistent: list, image: Optional[_PendingToolImage] = None):
            """Assemble ``persistent + [tail]`` and run one LLM attempt.

            ``image`` is attached by ``run_llm_call`` to the request copy,
            after the replay events and before the client (Q3).
            """
            nonlocal tail, built_for
            if agent.messages is not built_for:
                built_for = agent.messages
                if tail_points_into_history(tail):
                    tail, self._sent_tail_tokens = self._volatile_tail()
            agent._llm_request_tool_image = image
            try:
                if tail is None:
                    agent._llm_request_tail_count = 0
                    return agent._llm_call(persistent, tools, token)
                # Recorded for ``run_llm_call``'s replay-delta baseline, which
                # counts *history*: without it the next call's delta would
                # start one message late and silently drop a history message
                # from the audit record.
                agent._llm_request_tail_count = 1
                return agent._llm_call(persistent + [tail], tools, token)
            finally:
                agent._llm_request_tool_image = None

        def _send_first(persistent: list):
            """The first send: with the tool image, and its fallback (Q7 item 1)."""
            if pending is None:
                return _send(persistent)
            try:
                response = _send(persistent, image=pending)
            except AgentCancelledError:
                raise
            except Exception as exc:
                if not pending.attached:
                    # No target, no image: an ordinary failure.
                    raise
                failure = exc
            else:
                self._sent_tool_image = pending.attached
                return response
            # Outside the ``except``, so the provider's exception is not the
            # context of anything raised from here.
            if not is_provider_error(failure):
                # Not the endpoint's answer (a host ``llm_client=`` of another
                # SDK, a local bug): no image fallback. Its text may still
                # echo the request, so only the status and class go out (Q3).
                agent.llm.logger.warning(
                    f"A request with a tool image failed ({safe_error_label(failure)}) "
                    "outside the provider SDKs; no recovery"
                )
                raise ToolImageSendError(failure)
            return self._tool_image_fallback(failure, _send, persistent, token)

        try:
            response = _send_first(messages_with_system)
            return ChatLoopRunner._LlmOutcome(
                response=response,
                messages_with_system=messages_with_system,
                system_prompt=system_prompt,
            )
        except AgentCancelledError:
            # A cancel between a failed tool-image send and its image-free
            # resend (``_tool_image_fallback``'s ``token.check()``) is a
            # cancel, never an "[LLM API error: …]" in history.
            raise
        except Exception as e:
            # The image turn's own degradation keeps its old trigger (the
            # message alone). Removing *earlier* turns' images is permanent,
            # so it also needs a 400/413/422: a 429 or 5xx that happens to
            # say "vision … not supported" must not strip them. Nor may a
            # tool-schema 400 that names an ``images`` parameter: the same
            # guard ``_is_image_rejection`` applies on the terminal path.
            err_text = api_error_text(e)
            remove_older = (
                _is_input_rejection_status(e) and not _is_tool_schema_error(err_text)
            )
            if (
                _is_image_unsupported(err_text)
                and (image_fallback_text or remove_older)
                and self._history_has_images()
            ):
                agent.llm.logger.info(
                    "Model rejected image input; retrying without image content"
                )
                # This turn's images keep the documented ``<attachment/>``
                # degradation; any image left in history (an earlier turn's,
                # e.g. after a switch to a text-only model) is removed with a
                # note, or the retry would carry it and fail the same way.
                degraded = (
                    self._replace_image_message_for_fallback(
                        image_fallback_text,
                        image_fallback_index,
                    )
                    if image_fallback_text
                    else None
                )
                self._remove_history_images(
                    "model_unsupported", also=degraded, scan=remove_older,
                )
                messages_with_system = [
                    {"role": "system", "content": system_prompt}
                ] + agent.messages
                try:
                    response = _send(messages_with_system)
                    return ChatLoopRunner._LlmOutcome(
                        response=response,
                        messages_with_system=messages_with_system,
                        system_prompt=system_prompt,
                    )
                except Exception as fallback_e:
                    e = fallback_e
            if not is_context_too_long_error(e):
                # A ``ToolImageSendError`` keeps the status, so a 413 that
                # ``_tool_image_fallback`` refused to recover (output already
                # reached the host) must not get a compaction and resend here.
                if (
                    is_request_too_large_error(e)
                    and not isinstance(e, ToolImageSendError)
                    and not self._is_history_image_rejection(e)
                ):
                    return self._recover_request_too_large(
                        e, _send, system_prompt, messages_with_system, token,
                    )
                return self._llm_error_outcome(e, "LLM call failed")
            agent.llm.logger.warning(f"Context overflow from API, forcing compression: {e}")
            # The provider just told us its real window, if it named one.
            # This is the only place that information exists, and it is why
            # PR-5 cannot prevent the *first* fall into this ladder — an
            # overflow error is its sole input.
            agent.context_manager.observe_overflow_error(e)
            # Rung 1 of the ladder. It goes through the coordinator like every
            # other entry — which is what finally lets it pass its real
            # ``api_overflow`` reason instead of riding ``compress_messages``'s
            # ``is_auto=True`` default and reporting itself as a threshold
            # compaction, contradicting the hook payload it just emitted. It
            # also stops announcing success when the breaker made the attempt
            # a no-op.
            run = agent.compaction_coordinator.run(
                CompactionRequest("auto", "full", "api_overflow"),
                system_prompt=system_prompt,
                messages_with_system=messages_with_system,
                # Unchanged from today: this rung has never carried tokens on
                # the event, and filling them in would mean two new
                # full-history estimates on the path where the context has
                # already blown up.
                measure_system_tokens=False,
                cancellation_token=token,
            )
            run = self._clip_if_not_compacted(run)
            if run.outcome.status == "cancelled":
                # The host said no to the *overflow* question, which is a
                # separate question from the threshold one it may have
                # already declined. Return the provider's own error rather
                # than quietly falling through to the next rung: the runaway
                # the earlier design feared comes from a cancel that is
                # ignored, not from one that is honoured and reported.
                agent.llm.logger.warning(
                    "Compaction cancelled by the host on an API overflow; "
                    "returning the context-length error"
                )
                return self._llm_error_outcome(e, None)
            system_prompt = run.system_prompt
            messages_with_system = self._sync_skill_state(
                run.messages_with_system, system_prompt,
            )
            try:
                response = _send(messages_with_system)
                return ChatLoopRunner._LlmOutcome(
                    response=response,
                    messages_with_system=messages_with_system,
                    system_prompt=system_prompt,
                )
            except Exception as e2:
                if is_context_too_long_error(e2):
                    agent.llm.logger.warning(
                        "Context still too long after compression, keeping minimal history"
                    )
                    agent.context_manager.observe_overflow_error(e2)
                    run = agent.compaction_coordinator.run(
                        CompactionRequest(
                            "auto", "minimal_history", "api_overflow_after_compression",
                        ),
                        system_prompt=system_prompt,
                        messages_with_system=messages_with_system,
                        measure_system_tokens=False,
                    )
                    if run.outcome.status != "success":
                        # A separate dispatch site from the rung above, and
                        # reachable only once that one was allowed, compacted
                        # successfully, and the request *still* overflowed —
                        # so it gets its own answer, with the same semantics:
                        # honoured and reported, never a quiet fall-through to
                        # an unchanged history.
                        #
                        # Not just ``cancelled``: this rung also stands down
                        # when the smallest *valid* window is the whole
                        # history or none of it (``no_valid_minimal_cut``),
                        # and retrying then means spending the turn's last
                        # attempt on the request the provider just refused.
                        # Every non-success here means history did not shrink,
                        # so the provider's own error is the honest answer.
                        agent.llm.logger.warning(
                            "Minimal-history compaction did not shrink history "
                            f"({run.outcome.status}"
                            + (f": {run.outcome.detail}" if run.outcome.detail else "")
                            + "); returning the context-length error"
                        )
                        return self._llm_error_outcome(e2, None)
                    messages_with_system = self._sync_skill_state(
                        run.messages_with_system, system_prompt,
                    )
                    try:
                        response = _send(messages_with_system)
                        return ChatLoopRunner._LlmOutcome(
                            response=response,
                            messages_with_system=messages_with_system,
                            system_prompt=system_prompt,
                        )
                    except Exception as e3:
                        return self._llm_error_outcome(
                            e3, "LLM call failed after compression"
                        )
                else:
                    return self._llm_error_outcome(
                        e2, "LLM call failed after compression"
                    )

    # ------------------------------------------------------------------
    # Tool-result images (docs/design/tool-result-media.md)
    # ------------------------------------------------------------------

    def _take_tool_image(self) -> Optional[_PendingToolImage]:
        """The image the batch that just ran left for the next request, or ``None``."""
        tool_runner = self._agent.tool_runner
        raw = getattr(tool_runner, "last_tool_image", None)
        if raw is not None:
            # Taken, not borrowed: the runner outlives the turn, and the
            # image's bytes (up to MAX_IMAGE_BYTES) must not stay pinned on it
            # until the next batch.
            try:
                tool_runner.last_tool_image = None
            except Exception:
                pass
        if (
            isinstance(raw, tuple)
            and len(raw) == 2
            and isinstance(raw[0], str)
            and isinstance(raw[1], _ToolImage)
        ):
            return _PendingToolImage(tool_call_id=raw[0], image=raw[1])
        return None

    def _tool_image_latch_key(self) -> Tuple[Any, Any, Any]:
        llm = self._agent.llm
        return (
            getattr(llm, "api_format", None),
            getattr(llm, "base_url", None),
            getattr(llm, "model", None),
        )

    def _tool_image_latch(self) -> set:
        """The endpoints that refused image parts in tool results.

        On the agent, in memory, never in settings: it describes the endpoint,
        not the conversation, so ``/clear``, ``/new`` and ``/sessions resume``
        (which reuse the agent) keep it. A model or endpoint change is another
        key (Q7).
        """
        agent = self._agent
        latch = getattr(agent, "_tool_image_latch", None)
        if not isinstance(latch, set):
            latch = set()
            agent._tool_image_latch = latch
        return latch

    def _tool_image_latched(self) -> bool:
        return self._tool_image_latch_key() in self._tool_image_latch()

    def _tool_image_fallback(
        self,
        exc: BaseException,
        send: Callable[..., Any],
        persistent: list,
        token: CancellationToken,
    ) -> Any:
        """A send that carried a tool image failed: resend once without it, or fail.

        The rules of docs/design/tool-result-media.md Q7 item 1, in order:

        1. **Output gate.** Text or reasoning already reached the host: no
           image-related recovery at all.
        2. **Capacity** (context too long, a 413 or a 400 that states a
           request-body byte limit, or that wording in an in-stream error):
           drop the image and resend first. Sets no latch.
        3. **Rejection**: any other 400 / 422, or an in-stream error whose text
           shows the image is the problem: drop the image and resend.
        4. Anything else fails as is.

        What leaves this method in place of the provider's exception is a
        :class:`ToolImageSendError` holding only the status and class (Q3). The
        resend carries no image, so its own exception goes out as usual and
        the caller's recovery (overflow ladder, request-too-large) takes it.
        """
        agent = self._agent
        raw = api_error_text(exc)
        label = safe_error_label(exc)
        shown = (
            getattr(exc, "streamed", False) is True
            or getattr(exc, "reasoning_shown", False) is True
        )
        if shown:
            if is_context_too_long_error(exc):
                # No recovery (the output gate), but the window it states is
                # still worth learning.
                agent.context_manager.observe_overflow_error(exc)
            agent.llm.logger.info(
                f"A request with a tool image failed ({label}) after output "
                "reached the host; no recovery"
            )
            raise ToolImageSendError(exc)
        status = status_of(exc)
        in_stream = status is None or status == 200
        too_long = is_context_too_long_error(exc)
        if too_long or is_request_too_large_error(exc) or (
            in_stream and states_byte_limit(raw)
        ):
            reason = "capacity"
            if too_long:
                agent.context_manager.observe_overflow_error(exc)
        elif status in (400, 422) or (
            in_stream and (
                says_type_rejected(raw)
                or (names_image_property(raw) and mentions_image(raw))
            )
        ):
            reason = "rejected"
        else:
            raise ToolImageSendError(exc)
        token.check()
        agent.llm.logger.info(
            f"A request with a tool image failed ({label}, {reason}); "
            "resending once without the image"
        )
        response = send(persistent)
        if (
            reason == "rejected"
            and says_type_rejected(raw)
            and not names_image_property(raw)
        ):
            self._tool_image_latch().add(self._tool_image_latch_key())
            agent.llm.logger.info(
                "The endpoint refuses image parts in tool results; later "
                "requests to this model and endpoint send none"
            )
        return response

    def _clip_if_not_compacted(self, run: "CompactionRun") -> "CompactionRun":
        """Clip tool results when an overflow's full compaction did not succeed (#625).

        A first request that fans out, or a compaction that already holds only
        the newest run, leaves nothing to summarize: the size is in the results
        themselves. Sending the same request again can only fail, and the last
        rung has to keep the whole run too. So this clips them, with a saved copy
        of each, even though the model has not read them. A summarizer failure
        gets the clip as well: it keeps more history than the last rung would.

        Not on a 413 or a byte-limit 400, which do not say that tokens are the
        problem (:meth:`_recover_request_too_large`).

        Through the coordinator, so the hooks and the host can refuse it. A host's
        cancel of the full compaction stands, and no clip runs after it. With
        nothing to clip, the outcome is ``skipped`` and the ladder goes on.
        """
        if run.outcome.status in ("success", "cancelled"):
            return run
        return self._agent.compaction_coordinator.run(
            CompactionRequest("auto", "microcompact", "api_overflow"),
            system_prompt=run.system_prompt,
            messages_with_system=run.messages_with_system,
            measure_system_tokens=False,
        )

    def _recover_request_too_large(
        self,
        e: BaseException,
        send: Callable[[list], Any],
        system_prompt: str,
        messages_with_system: list,
        token: CancellationToken,
    ) -> "ChatLoopRunner._LlmOutcome":
        """One full compaction and one retry for an uninformative 413 (#572).

        Also for a 400 that states a request-body byte limit (OpenCode Go's
        "decoded body exceeds N bytes"): see ``is_request_too_large_error``.

        The body cannot say whether the whole request or one image is too
        large, so this is the bounded half of the overflow ladder: no minimal
        history, no second compaction, and no image removal on the strength of
        this error. A compaction that did not succeed (cancelled, skipped,
        failed) returns the provider's error, since retrying would resend the
        same request. Whatever the retry raises goes to the terminal path as
        it stands: a 413 again, or an image rejection that now says so.

        A retry that is still too large does not count against the compaction
        breaker: the summary was made, so the compactor did not fail.
        """
        agent = self._agent
        agent.llm.logger.warning(
            f"Request too large ({getattr(e, 'status_code', None)}), "
            f"compacting once and retrying: {e}"
        )
        # ``api_overflow`` means "the API refused an input too large", which
        # covers request bytes as well as the token window, so this entry
        # shares that reason's half-open probe, hook payload and breaker rules.
        run = agent.compaction_coordinator.run(
            CompactionRequest("auto", "full", "api_overflow"),
            system_prompt=system_prompt,
            messages_with_system=messages_with_system,
            measure_system_tokens=False,
            cancellation_token=token,
        )
        if run.outcome.status != "success":
            agent.llm.logger.warning(
                f"Compaction on a request-too-large error did not shrink history ({run.outcome.status}); "
                "returning the provider's error"
            )
            return self._llm_error_outcome(e, None)
        # The compaction replaced history and may have removed a skill's
        # loaded body: load it again, as the overflow rungs do (#552).
        messages_with_system = self._sync_skill_state(
            run.messages_with_system, run.system_prompt,
        )
        try:
            response = send(messages_with_system)
        except Exception as e2:
            if is_context_too_long_error(e2):
                # Not compacted again, but a window the provider stated is
                # still learned, as on the overflow ladder.
                agent.context_manager.observe_overflow_error(e2)
            return self._llm_error_outcome(e2, "LLM call failed after compression")
        return ChatLoopRunner._LlmOutcome(
            response=response,
            messages_with_system=messages_with_system,
            system_prompt=run.system_prompt,
        )

    # ------------------------------------------------------------------
    # Image fallback helpers
    # ------------------------------------------------------------------

    def _llm_error_outcome(
        self, e: BaseException, log_prefix: Optional[str]
    ) -> "ChatLoopRunner._LlmOutcome":
        """End the turn on a provider error — the one terminal error path.

        When the provider refused the request because of an image
        (:func:`_is_image_rejection`) and history still carries one, every
        image is removed from history first (#480). Otherwise the image would
        go out again with every later request and fail the same way, for the
        rest of the session and after a resume. The provider does not say
        which image it refused, so all of them go, earlier turns' included;
        the turn then stops rather than retrying, since the user asked about
        an image the model can no longer see.

        A genuine context overflow never removes images, on any exit — the
        host declining the overflow compaction, minimal history that could not
        shrink, or a retry that still overflows. Such a message may say
        "including 3 images" without refusing any of them, and a declined
        overflow returns the provider's context-length error with history
        untouched. ``log_prefix=None`` means the caller has already logged.
        A ``data:`` URL the provider echoed back is cut from the saved text,
        which otherwise kept the image's base64 in history.
        """
        agent = self._agent
        err_text = _DATA_URL_IN_TEXT.sub(_elide_data_url, str(e))
        err_msg = "[LLM API error: " + err_text + "]"
        if log_prefix is not None:
            agent.llm.logger.error(f"{log_prefix}: {err_text}")
        if self._is_history_image_rejection(e) and not is_context_too_long_error(e):
            removed = self._remove_history_images("provider_rejected")
            agent.llm.logger.warning(
                f"Provider rejected an image; removed {removed} image(s) "
                "from conversation history"
            )
            err_msg += _IMAGE_REJECTED_GUIDANCE
        agent.messages.append({"role": "assistant", "content": err_msg})
        return ChatLoopRunner._LlmOutcome(error_return=err_msg)

    def _is_history_image_rejection(self, e: BaseException) -> bool:
        """A provider refused an image, and history still carries one.

        An error that only echoes the conversation's own words back ("…
        describe this image") is not a refusal (#486).
        """
        return self._history_has_images() and _is_image_rejection(
            e, _sent_texts(self._agent.messages),
        )

    def _history_has_images(self) -> bool:
        return any(
            _image_part_count(m) for m in self._agent.messages
        )

    def _remove_history_images(
        self,
        reason: str,
        *,
        also: Optional[Tuple[int, int]] = None,
        scan: bool = True,
    ) -> int:
        """Replace every image part in history with a note; return how many.

        Only the ``image_url`` parts change. Each message keeps its role, its
        other keys, its text and any other content part, in order. The note
        never repeats the data URL. The rewrite is announced as
        ``IMAGES_REMOVED``: replay records only the messages a turn *adds*,
        so an in-place rewrite of an earlier one is otherwise invisible to it.
        ``also`` is ``(index, images)`` for a message the caller already
        rewrote (the image turn's ``<attachment/>`` degradation), so the one
        event covers that rewrite too; ``scan=False`` reports only that one.
        """
        agent = self._agent
        note = _IMAGE_REMOVED_NOTES[reason]
        removed = also[1] if also else 0
        indices: List[int] = [also[0]] if also else []
        for i, message in enumerate(agent.messages if scan else ()):
            count = _image_part_count(message)
            if not count:
                continue
            agent.messages[i] = {
                **message,
                "content": [
                    {"type": "text", "text": note}
                    if isinstance(part, dict) and part.get("type") == "image_url"
                    else part
                    for part in message["content"]
                ],
            }
            removed += count
            indices.append(i)
        if removed:
            # History was rewritten in place, so the Tier-1 anchor no longer
            # describes the already-sent prefix (it still counts the images).
            agent.context_manager.invalidate_token_anchor()
            # Reached from an ``except`` handler: a host transport that
            # raises here must not replace the provider error being handled.
            try:
                agent.transport.emit(AgentEvent(EventType.IMAGES_REMOVED, {
                    "reason": reason,
                    "images_removed": removed,
                    "message_indices": sorted(indices),
                }))
            except Exception:
                agent.llm.logger.warning(
                    "IMAGES_REMOVED emit failed", exc_info=True
                )
        return removed

    def _render_image_reference_fallback(self, images: List[Dict[str, str]]) -> str:
        """Render images as ``<attachment uri=... mimetype=.../>`` tags.

        Vision degradation format for non-vision models: one self-closing
        tag per image, appended at the end of the user message.
        """
        tags = []
        for i, img in enumerate(images, 1):
            uri = (
                img.get("_source")
                or img.get("url")
                or img.get("path")
                or img.get("_label")
                or f"inline-image-{i}"
            )
            # mimeType is validated as a non-empty string by run() before
            # the fallback text is built; uri may be host-supplied (e.g. a
            # pathlib.Path in _source), hence the str() cast.
            tags.append(
                f"<attachment uri={quoteattr(str(uri))} "
                f"mimetype={quoteattr(img['mimeType'])}/>"
            )
        return "\n\n" + "\n".join(tags)

    def _replace_image_message_for_fallback(
        self,
        fallback_text: str,
        preferred_index: Optional[int],
    ) -> Optional[Tuple[int, int]]:
        """Rewrite the image turn's message; return ``(index, images)``."""
        agent = self._agent
        if (
            preferred_index is not None
            and 0 <= preferred_index < len(agent.messages)
            and self._message_has_image_content(agent.messages[preferred_index])
        ):
            count = _image_part_count(agent.messages[preferred_index])
            agent.messages[preferred_index] = {
                "role": "user",
                "content": fallback_text,
            }
            return preferred_index, count

        for i in range(len(agent.messages) - 1, -1, -1):
            if self._message_has_image_content(agent.messages[i]):
                count = _image_part_count(agent.messages[i])
                agent.messages[i] = {"role": "user", "content": fallback_text}
                return i, count
        return None

    @staticmethod
    def _message_has_image_content(message: Dict[str, Any]) -> bool:
        if message.get("role") != "user":
            return False
        return _image_part_count(message) > 0

    # ------------------------------------------------------------------
    # Skill / memory diff replay events
    # ------------------------------------------------------------------

    def _emit_skill_and_memory_diffs(
        self,
        *,
        prev_active: frozenset,
        new_active: frozenset,
        prev_memory_version: int,
        new_memory_version: int,
    ) -> None:
        agent = self._agent
        for activated in sorted(new_active - prev_active):
            try:
                agent.transport.emit(AgentEvent(EventType.SKILL_ACTIVATED, {
                    "skill": activated,
                }))
            except Exception:
                pass
        for deactivated in sorted(prev_active - new_active):
            try:
                agent.transport.emit(AgentEvent(EventType.SKILL_DEACTIVATED, {
                    "skill": deactivated,
                }))
            except Exception:
                pass
        if new_memory_version != prev_memory_version:
            try:
                agent.transport.emit(AgentEvent(EventType.MEMORY_WRITE, {
                    "version_before": prev_memory_version,
                    "version_after": new_memory_version,
                    "total_entries": len(agent.memory_manager.get_all_entries()),
                }))
            except Exception:
                pass
