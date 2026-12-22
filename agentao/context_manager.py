"""Context window management: compression, and summarization."""

import json
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Callable, Dict, List, Optional, Union

from .cancellation import CancellationToken
from .compaction.request import (
    KEPT_REQUEST_NOTE,
    is_kept_request,
    is_user_request,
    strip_kept_note,
)
from .compaction.types import (
    CompactionDecisionContext,
    CompactionOutcome,
)
from .llm._stream_response import (
    ANTHROPIC_THINKING_BLOCKS,
    OPENAI_REASONING_ITEMS,
    WIRE_CARRIER_KEYS,
)

# ``finish_reason`` spellings (matched case-insensitively) that mean "output was
# truncated at the token limit". OpenAI says ``"length"``; other providers /
# gateways surface the same condition differently (Gemini ``"MAX_TOKENS"``, some
# proxies ``"max_tokens"`` / ``"model_length"``). agentao is provider-neutral, so
# the truncation guards must not couple to a single vendor's exact string.
# Defined here, not in the chat loop: ``runtime/chat_loop/_runner.py`` already
# imports this module, while importing ``agentao.runtime`` from here would load
# the chat loop. Both the summarizer and the chat loop read this one set.
_LENGTH_FINISH_REASONS = frozenset({"length", "max_tokens", "model_length"})

try:
    import tiktoken as _tiktoken
    _TIKTOKEN_AVAILABLE = True
except ImportError:
    _tiktoken = None
    _TIKTOKEN_AVAILABLE = False


#: Model names counted with ``o200k_base``. Checked before the ``cl100k_base``
#: rule, which would otherwise take ``gpt-4o`` / ``gpt-4.1`` by its ``gpt-4``
#: prefix. ``gpt-(5..)`` takes every later major, so a new one does not fall
#: back to the CJK heuristic (#630: ``gpt-6.1-*`` did, and estimated Chinese
#: tool results 20–37% high). ``deepseek`` is here by measurement, not by
#: vendor: on Chinese tool results ``cl100k_base`` ran 40–60% high and
#: ``o200k_base`` 10–17% high against the provider's own count (#630).
_O200K_MODELS = re.compile(
    r"(?:ft:)?(?:chatgpt-4o|gpt-4o|gpt-4\.[15]|gpt-(?:[5-9]|[1-9]\d)|gpt-oss"
    r"|o[1-9]\d*(?:-|$)|deepseek)"
)
_CL100K_MODELS = re.compile(r"(?:ft:)?(?:gpt-4|gpt-3\.5|gpt-35|claude)")


def _tiktoken_encoding_name(model: str) -> Optional[str]:
    """Name the tiktoken encoding for ``model``, or None for the heuristic.

    A gateway's ``provider/`` prefix (``openai/gpt-5``) is dropped first.
    Pure, so the mapping is tested without the ``[tokenizer]`` extra, which
    no CI job installs.
    """
    if not isinstance(model, str):
        return None
    m = model.lower().rsplit("/", 1)[-1]
    if _O200K_MODELS.match(m):
        return "o200k_base"
    if _CL100K_MODELS.match(m):
        return "cl100k_base"
    return None


def _get_tiktoken_encoding(model: str):
    """Return tiktoken Encoding for model, or None if unsupported/unavailable.

    :func:`_tiktoken_encoding_name` picks the encoding. Gemini and unknown
    models get None: the CJK heuristic fallback.
    """
    if not _TIKTOKEN_AVAILABLE:
        return None
    name = _tiktoken_encoding_name(model)
    if name is None:
        return None
    try:
        return _tiktoken.get_encoding(name)
    except Exception:
        return None


#: The heuristic's tokens per non-ASCII character, in hundredths, by model
#: family. Measured on Chinese tool results against each provider's own
#: ``prompt_tokens`` (#630, 1,300+ requests): deepseek 0.84–0.94, gemini 0.91,
#: glm 0.83, kimi 0.72, ``gpt-6.1`` 1.08, claude 1.39. Only the measured
#: families get a lower ratio. Claude and every unmeasured family keep the
#: default, which over- rather than under-estimates.
_CJK_RATIO_DEFAULT = 130
_CJK_RATIOS = (
    (re.compile(r"(?:deepseek|gemini|glm|kimi)"), 100),
    (re.compile(r"(?:ft:)?(?:gpt-(?:[5-9]|[1-9]\d)|o[1-9]\d*(?:-|$))"), 110),
)


def _heuristic_cjk_ratio(model: str) -> int:
    """Tokens per non-ASCII character for ``model``, in hundredths.

    Matched like :func:`_tiktoken_encoding_name`: lower case, ``provider/``
    prefix dropped.
    """
    if not isinstance(model, str):
        return _CJK_RATIO_DEFAULT
    m = model.lower().rsplit("/", 1)[-1]
    for pattern, ratio in _CJK_RATIOS:
        if pattern.match(m):
            return ratio
    return _CJK_RATIO_DEFAULT


def _apply_model_tokenizer(context_manager: Any, model: str) -> None:
    """Point the estimator at ``model``: its tiktoken encoding and its
    heuristic ratio. The one place both are set, so a model switch cannot
    update one and leave the other describing the old model."""
    context_manager._encoding = _get_tiktoken_encoding(model)
    context_manager._cjk_ratio = _heuristic_cjk_ratio(model)


#: Per-message framing the provider bills on top of content (role, delimiters).
#: OpenAI's own cookbook counts 4 for a Chat Completions message; the exact
#: number is provider-specific and small. Used **only** by
#: ``estimate_request_tail_tokens`` — see the note there for why the rest of
#: the estimator can afford to ignore it and that one caller cannot.
_MESSAGE_ENVELOPE_TOKENS = 4


def _heuristic_token_count(text: str, cjk_ratio: int = _CJK_RATIO_DEFAULT) -> int:
    """CJK-aware token estimation (adapted from gemini-cli tokenCalculation.ts).

    Weighted by character class, at every length:
      ASCII (0-127):    0.25 tokens/char
      non-ASCII / CJK:  ``cjk_ratio`` / 100 tokens/char (1.3 by default;
                        :func:`_heuristic_cjk_ratio` gives it per model)

    The ASCII/CJK split is computed at C speed via ``encode("ascii", "ignore")``
    — which drops every non-ASCII char, so the encoded byte length is exactly
    the ASCII-char count — instead of a Python per-character loop. The weights
    are applied with integer arithmetic (``×100 // 100``) so the result is the
    exact floor of ``ascii×0.25 + cjk×ratio``: deterministic, and free of the
    upward drift a running float sum of the inexact ``1.3`` would accumulate.
    This removes the O(chars) interpreter loop from the no-tiktoken estimation
    fallback (T1.2).
    """
    n = len(text)
    if text.isascii():
        return n // 4
    ascii_count = len(text.encode("ascii", "ignore"))
    non_ascii = n - ascii_count
    return (ascii_count * 25 + non_ascii * cjk_ratio) // 100


# ---------------------------------------------------------------------------
# The prepare -> commit snapshot types.
#
# Deliberately **not** in ``agentao/compaction/types.py``: that module is the
# public contract, and these two are the private hand-off between two halves
# of one method. The coordinator never sees either — it reaches this layer
# only through ``_run_compaction`` and the narrow ``apply_*`` methods.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class PrepareRejected:
    """Prepare decided there is nothing to hand to a summarizer.

    Four cases, and they are **not** the same severity: too little history and
    a cut with nothing to shed are ``skipped`` and cost nothing, while no safe
    split point and an un-renderable transcript are structural ``failed``s that
    have to be counted on the auto path or the caller re-enters every
    iteration.
    """

    status: str          # "skipped" | "failed"
    # "history_too_short" | "nothing_to_shed" | "too_little_to_shed"
    # | "no_safe_split"
    # | "summary_input_error"
    detail: str
    counts_as_failure: bool


@dataclass(frozen=True)
class PreparedCompaction:
    """Everything ``commit_compaction`` needs, computed before summarizing.

    Every field here has a reader in commit — the two
    counts in the boundary marker and ``_last_compact_stats``, the kept
    request and surviving half that are spliced into the result, and
    ``pre_tokens`` for the boundary marker and the session-summary row.

    ``clip_on_commit`` means ``to_keep`` is still whole: the overflow path
    clips it in commit, because that clip writes files and a cancelled
    compaction must leave none behind.
    """

    trigger: str
    kind: str
    reason: str
    is_auto: bool
    split_index: int
    to_summarize: List[Dict[str, Any]]
    to_keep: List[Dict[str, Any]]
    kept_request: Optional[Dict[str, Any]]
    recently_read: List[str]
    summary_input: str
    pre_tokens: int
    clip_on_commit: bool = False


@dataclass(frozen=True)
class PreparedMicrocompact:
    """What a microcompaction pass is about to do, in counts.

    ``tool_results_to_clip`` is this kind's whole decision signal: for
    microcompaction ``messages_to_summarize`` is 0 and ``messages_to_keep``
    is the entire list, so neither tells a host anything. ``pre_tokens`` is
    deliberately absent — see :meth:`ContextManager.prepare_microcompact`.
    """

    tool_results_to_clip: int


@dataclass(frozen=True)
class PreparedMinimalHistory:
    """The ladder's last rung, in counts. Nothing is estimated here.

    ``keep_tail`` is what the cut will actually keep, which is not always
    what was asked for: the boundary is repaired so the window cannot open
    on an orphaned tool result (``ContextManager._minimal_history_start``).
    """

    keep_tail: int


PrepareResult = Union[PreparedCompaction, PrepareRejected]


def _is_tool_result(msg: Any) -> bool:
    """True for a ``role: "tool"`` message — one half of the pairing rule."""
    return isinstance(msg, dict) and msg.get("role") == "tool"


def _has_non_text_block(messages: List[Any]) -> bool:
    """True when a message carries a content block that is not text (an image).

    Such a block counts as zero tokens unless the host prices it, so a token
    comparison cannot see what removing it saves.
    """
    return any(
        isinstance(block, dict) and block.get("type") != "text"
        for msg in messages
        if isinstance(msg, dict) and isinstance(msg.get("content"), list)
        for block in msg["content"]
    )


def _trailing_state_start(messages: List[Dict[str, Any]]) -> int:
    """Index where the trailing run of skill-state notes (#552) begins.

    ``len(messages)`` when the history does not end on one.
    """
    from .skills.provenance import is_skill_state_message

    end = len(messages)
    while end > 0 and is_skill_state_message(messages[end - 1]):
        end -= 1
    return end


def _unread_tool_results(messages: List[Dict[str, Any]]) -> set:
    """Indices of the results the model has not read yet.

    The results after the last assistant message: no model reply follows them.
    A ``user`` message may follow them and changes nothing: a skill-state note,
    a ``new_instruction`` at the iteration cap, or the request after a cancelled
    turn.
    """
    unread = set()
    for i in range(len(messages) - 1, -1, -1):
        msg = messages[i]
        if isinstance(msg, dict) and msg.get("role") == "assistant":
            break
        if _is_tool_result(msg):
            unread.add(i)
    return unread


_FILE_HINT_HEAD = "[Files accessed before this summary"

_COMPACTION_SCAFFOLDING_PREFIXES = (
    "[Compact Boundary",
    "[Conversation Summary]",
    _FILE_HINT_HEAD,
)


def _is_compaction_scaffolding(msg: Any) -> bool:
    """True for a system message that an earlier compaction wrote.

    A summary of these alone repeats the summary they already hold.
    """
    return (
        isinstance(msg, dict)
        and msg.get("role") == "system"
        and isinstance(msg.get("content"), str)
        and msg["content"].startswith(_COMPACTION_SCAFFOLDING_PREFIXES)
    )


def _made_tool_calls(msg: Any) -> bool:
    """True for an assistant message that requested at least one tool call."""
    return (
        isinstance(msg, dict)
        and msg.get("role") == "assistant"
        and bool(msg.get("tool_calls"))
    )


def _compose_detail(internal: Optional[str], decision: Optional[str]) -> Optional[str]:
    """Join the internal failure class with the control plane's own reason.

    Composed here, inside the layer that holds the decision object, so that
    ``CompactionOutcome.detail`` is final the moment it is built — the layer
    above copies it straight across rather than appending to it.
    """
    if internal and decision:
        return f"{internal}; {decision}"
    return internal or decision or None


class ContextManager:
    """Manages context window size, and compression."""

    DEFAULT_MAX_TOKENS = 256_000
    COMPRESSION_THRESHOLD = 0.80    # Full LLM compression at 80%
    MICROCOMPACT_THRESHOLD = 0.55   # Cheap tool-result clearing at 55%
    KEEP_RECENT_MESSAGES = 20       # Hard cap on verbatim-kept messages
    #: Below this many messages there is nothing worth summarizing. Named so
    #: the CLI's pre-check and this class's guard cannot drift apart.
    MIN_MESSAGES_TO_COMPACT = 5
    #: A full compaction that would shed less than this share of history
    #: stands down (#629). A summary costs a call and a few thousand tokens of
    #: its own, and history that stays this large asks again next iteration.
    #: In real runs the poor cuts shed under 5% and the useful ones over 35%.
    MIN_SHED_RATIO = 0.10
    #: Opt-in token budget for the kept-verbatim tail, as a fraction of the
    #: effective window. ``None`` — the default — is today's behaviour
    #: exactly. Off by default on purpose: the right value has to come from
    #: measurement, and nothing here has measured it.
    KEEP_RECENT_TOKEN_RATIO: Optional[float] = None
    CIRCUIT_BREAKER_LIMIT = 3       # Stop auto-compact after N consecutive failures
    MICROCOMPACT_TOOL_LIMIT = 3_000 # Max chars kept from any old tool result in microcompact
    MICROCOMPACT_PRESERVE_RECENT = 5  # Keep the most recent N tool results at full fidelity
    SUMMARY_END_MARKER = "--- END OF CONTEXT SUMMARY ---"  # Closes the summary block
    SUMMARY_TRUNCATED_NOTE = (
        "[This summary is incomplete: it was cut off at the token limit here.]"
    )

    def __init__(self, llm_client, max_tokens: int = DEFAULT_MAX_TOKENS, memory_manager=None):  # Optional[MemoryManager]
        """Initialize ContextManager.

        Args:
            llm_client: LLMClient instance (borrowed from agent)
            max_tokens: Maximum context window tokens (default 256K)
        """
        self.llm_client = llm_client
        self.max_tokens = max_tokens
        self.memory_manager = memory_manager

        #: Saves a result that the overflow path is about to clip:
        #: ``(tool_name, content) -> note | None``. The agent sets it, as this
        #: class knows no working directory. ``None``, or any answer that is
        #: not a string, clips with no pointer to a copy.
        self.clipped_result_saver: Optional[Callable[[str, str], Optional[str]]] = None

        #: Per-instance override of :attr:`KEEP_RECENT_TOKEN_RATIO`.
        self.keep_recent_token_ratio: Optional[float] = self.KEEP_RECENT_TOKEN_RATIO

        #: Charge for a non-text content block (an image). ``None`` keeps
        #: today's behaviour, which is to charge **zero** — images are simply
        #: invisible to the estimate. Injectable rather than a constant
        #: because the right number is per-provider and per-resolution, and a
        #: wrong constant baked in here would be a silent mis-estimate on
        #: every image-bearing history.
        self.image_token_estimator = None

        # The window the *provider* asserted, learned from an overflow error.
        # ``max_tokens`` above stays exactly what the host configured — it is
        # a documented host-owned knob on four surfaces and reads back what
        # the host wrote. This is a separate, lower ceiling that only ever
        # narrows the budgets below, and it is cleared on a model or provider
        # switch because it describes the model that rejected the request.
        self._observed_limit: Optional[int] = None
        self._observed_limit_provenance: Optional[str] = None

        # Circuit breaker: stop auto-compact after too many consecutive failures
        self._consecutive_compact_failures: int = 0

        # Why the last counted failure happened ("no_safe_split" /
        # "summary_empty" / …). The count alone tells a user that compaction
        # stopped but not what to do about it, and the two classes need
        # different answers: a structural failure will recur until history
        # changes, an empty summary is usually the provider.
        self.last_compaction_failure: Optional[str] = None

        # True when the most recent ``_summarize_messages`` call ended without
        # the provider reporting a finish_reason. That call does not go through
        # ``ChatLoopRunner`` — it is issued straight against ``llm_client`` —
        # so the runner's detector never sees it, yet it is the one call whose
        # output *permanently replaces* conversation history. A truncated
        # summary is inherited by every later turn.
        #
        # Recorded here rather than written to the agent directly: this class
        # deliberately holds no agent reference (it borrows ``llm_client``).
        # The compaction call sites in
        # ``runtime/chat_loop/_compaction.py`` own turn state and fold it in.
        self.last_summary_finish_reason_missing: bool = False

        # True when the most recent summarization was cut off at the token
        # limit (codex #53451). Refused on every path but API overflow, where
        # it is kept (see ``_summarize_formatted``). Read by the compaction
        # failure path so the breaker records ``summary_truncated`` rather than
        # ``summary_empty``: the two need different fixes.
        self.last_summary_truncated: bool = False

        # True when the most recent ``microcompact_messages`` call actually
        # shortened something. It always returns a fresh list, so identity
        # cannot answer this — and the answer decides whether the Tier-1 token
        # anchor is stale. Dropping the anchor on a no-op pass forces a full
        # re-encode of the whole history every iteration in the 55-80% band,
        # which is exactly when the history is largest.
        self.last_microcompact_mutated: bool = False

        # Stats from the last completed compaction (surfaced via get_usage_stats)
        self._last_compact_stats: Optional[Dict[str, Any]] = None

        # Tier 1: real prompt_tokens from the last API response, **minus the
        # request-only volatile tail** — i.e. the real cost of the *persistent*
        # prefix, which is the only part the next request re-sends unchanged.
        self._last_api_prompt_tokens: Optional[int] = None
        # Length of the persistent message list that produced
        # _last_api_prompt_tokens (system + history, excluding the tail), so the
        # hot-path threshold check can reuse the real count for the already-sent
        # prefix and only locally estimate messages appended since.
        self._api_anchor_msg_count: Optional[int] = None
        # The same response's prompt_tokens **unmodified** — what the last
        # request actually cost, tail included. Reporting only (``/context``).
        # Named apart from the anchor above because they answer two different
        # questions and must never be wired into each other: the anchor is a
        # prefix the next request reuses, this is one request's total bill.
        self._last_api_request_tokens: Optional[int] = None
        # Tier 3: cached tiktoken encoding; None = CJK-aware heuristic
        # fallback, at this model family's ratio.
        _apply_model_tokenizer(self, self.llm_client.model)

    # -----------------------------------------------------------------------
    # Token estimation
    # -----------------------------------------------------------------------

    def record_api_usage(
        self,
        prompt_tokens: int,
        message_count: Optional[int] = None,
        *,
        tail_tokens: int = 0,
        anchor: bool = True,
    ) -> None:
        """Store real prompt_tokens from the latest API response (Tier 1).

        ``anchor=False`` records the total and **clears** the history anchor,
        as a non-positive prefix does: for a request that carried a tool image,
        which an endpoint may count or silently drop
        (docs/design/tool-result-media.md Q7 item 2).

        ``message_count`` is the length of the **persistent** message list that
        produced this count (system + history) — *not* the length of the request
        when a request-only volatile tail was appended to it. When provided it
        anchors the hot-path threshold estimate so subsequent turns reuse the
        real count for the already-sent prefix instead of re-encoding the whole
        history. Omitting it (legacy callers) clears the anchor and forces the
        full local estimate.

        ``tail_tokens`` is the local estimate of that request-only tail, frozen
        at send time by the caller. It is subtracted here so the anchor
        describes the persistent prefix and nothing else. Recording the
        request's own length and total instead makes the next slice both skip
        the first new history message *and* count a new tail on top of the old
        one — a per-turn error at whole-tail scale, and one that fires every
        turn rather than settling. The price of the subtraction is that Tier 1
        is now "truth minus a local estimate": an error in ``tail_tokens``
        lands in the anchor. That is the smaller error, and it is bounded by
        the tail, which is the smallest part of the request.

        A subtraction that does not leave a positive prefix **drops the
        anchor** instead of clamping it. A tail estimate at least as large as
        the provider's whole count means one of the two numbers is not
        describing this request (an image-bearing tail, a tokenizer mismatch, a
        gateway reporting ``prompt_tokens`` net of its cache reads), and a 0
        anchor is worse than none: it still reads as fresh, so
        :meth:`_threshold_token_estimate` would report the history as nearly
        empty and compaction would stop firing until some later response
        happened to re-anchor. No anchor just means the full local estimate,
        which is only slower.
        """
        self._last_api_request_tokens = prompt_tokens
        if not anchor:
            self._last_api_prompt_tokens = None
            self._api_anchor_msg_count = None
            return
        if (
            tail_tokens
            and isinstance(prompt_tokens, int)
            and not isinstance(prompt_tokens, bool)
        ):
            # ``_threshold_token_estimate`` guards a non-integer
            # ``prompt_tokens`` on its own, so a provider's malformed usage
            # field is left exactly as it was before.
            prefix_tokens = prompt_tokens - tail_tokens
            if prefix_tokens <= 0:
                self._last_api_prompt_tokens = None
                self._api_anchor_msg_count = None
                return
            self._last_api_prompt_tokens = prefix_tokens
        else:
            self._last_api_prompt_tokens = prompt_tokens
        self._api_anchor_msg_count = message_count

    def invalidate_token_anchor(self) -> None:
        """Drop the Tier-1 anchor after history is mutated in place.

        Both microcompaction and full compression rewrite the already-sent
        prefix, so the real prompt_tokens no longer describes it; the next API
        response re-establishes the anchor.
        """
        self._last_api_prompt_tokens = None
        self._api_anchor_msg_count = None
        self._last_api_request_tokens = None

    def _threshold_token_estimate(
        self, messages: List[Dict[str, Any]], tail_tokens: int = 0,
        *, tools: Optional[List[Dict[str, Any]]] = None,
    ) -> int:
        """Token count for hot-path threshold checks.

        ``messages`` is the **persistent** list (system + history). Reuses the
        real prompt_tokens from the last API response (Tier 1) for the
        already-sent prefix and locally estimates only the messages appended
        since, avoiding a full re-encode of the history every turn. Falls back
        to a full local estimate when no fresh anchor is available (no API
        count yet, or right after compaction).

        ``tail_tokens`` is the estimate for the request-only volatile tail this
        request will carry. It is added on top rather than folded into
        ``messages`` because the tail is not part of the anchored prefix and
        never enters history: the anchor was recorded with it subtracted, so
        adding it back here is what makes the two halves agree. Passing 0
        estimates a request with no tail.

        ``tools`` is the tool list this request will carry. Only the full
        local estimate counts it: the anchor already holds it, because the
        provider bills the tool schemas as prompt. Without it a first request
        is estimated short by the whole schema list, about 3,000 tokens for
        a sub-agent's 14 tools (#630).

        Note: ``messages[0]`` (the system prompt) lives inside the anchored
        prefix. Since 0a it is stable within a session, so the anchor charges
        the right size for it on every turn but the ones where a *stable*
        section changes (a new stable memory, an agent list change); those
        still charge the previous turn's size for one turn until the next API
        response re-anchors — a bounded, self-healing accuracy trade-off, not a
        correctness bug. Do not "fix" it by trusting the anchor harder.
        """
        anchor = self._last_api_prompt_tokens
        n = self._api_anchor_msg_count
        # Guard the anchor token count: a provider can return a malformed
        # ``usage`` field (null / non-numeric prompt_tokens). bool is excluded
        # explicitly since it is an int subclass. (``n`` comes from ``len()``,
        # so it is always a plain int when set.)
        if (
            not isinstance(anchor, int) or isinstance(anchor, bool)
            or not isinstance(n, int)
            or n > len(messages)
        ):
            return (
                self.estimate_tokens(messages)
                + tail_tokens
                + self._count_tools_tokens(tools)
            )
        return (
            anchor
            + sum(self._count_message_tokens(m) for m in messages[n:])
            + tail_tokens
        )

    def estimate_request_tail_tokens(self, message: Dict[str, Any]) -> int:
        """Estimate one request-only tail message, envelope included.

        The envelope constant is the piece :meth:`_count_message_tokens` does
        not charge: it counts content, and the provider also bills the role and
        the framing around it. Everywhere else that omission is harmless
        because it is uniform on both sides of a comparison — here it is not,
        because this number is *subtracted from the provider's own count* in
        :meth:`record_api_usage`, so whatever it misses is left in the anchor.
        """
        return self._count_message_tokens(message) + _MESSAGE_ENVELOPE_TOKENS

    def _count_tools_tokens(self, tools: Optional[List[Dict[str, Any]]]) -> int:
        """Estimate the tool schemas a request carries (0 for none)."""
        if not tools:
            return 0
        try:
            tools_str = json.dumps(tools)
        except Exception:
            tools_str = str(tools)
        return self.count_tokens_in_text(tools_str)

    def count_tokens_in_text(self, text: str) -> int:
        """Count tokens via tiktoken; fall back to CJK-aware heuristic."""
        if self._encoding is not None:
            try:
                return len(self._encoding.encode(text, disallowed_special=()))
            except Exception:
                pass
        return _heuristic_token_count(text, self._cjk_ratio)

    def _count_message_tokens(self, msg: Dict[str, Any]) -> int:
        """Return estimated token count for a single message dict."""
        tokens = 0
        content = msg.get("content", "")
        if isinstance(content, str):
            tokens += self.count_tokens_in_text(content)
        elif isinstance(content, list):
            for block in content:
                if not isinstance(block, dict):
                    continue
                if block.get("type") == "text":
                    tokens += self.count_tokens_in_text(block.get("text", ""))
                elif self.image_token_estimator is not None:
                    # Non-text blocks are charged **zero** by default, which
                    # is what they have always been charged: an image-bearing
                    # history under-estimates by however much the provider
                    # actually bills for it. The charge is injected rather
                    # than constant because the right number is per-provider
                    # and per-resolution, and a wrong constant here would be a
                    # silent mis-estimate on every such history.
                    try:
                        tokens += int(self.image_token_estimator(block))
                    except Exception:
                        pass
        # ``reasoning_content`` is stored whole and goes out only on the
        # ``openai-completions`` wire. The other two wires drop it and send
        # their carrier instead — the same reasoning — so a message that has
        # one is counted once, through the carrier below.
        rc = msg.get("reasoning_content")
        if (
            isinstance(rc, str)
            and rc
            and not any(msg.get(key) for key in WIRE_CARRIER_KEYS)
        ):
            tokens += self.count_tokens_in_text(rc)
        # The ``anthropic-messages`` wire sends signed thinking back whole, and
        # inside a tool loop it is billed as input like any other block.
        blocks = msg.get(ANTHROPIC_THINKING_BLOCKS)
        if isinstance(blocks, list):
            for block in blocks:
                thinking = block.get("thinking") if isinstance(block, dict) else None
                if isinstance(thinking, str):
                    tokens += self.count_tokens_in_text(thinking)
        # The ``openai-responses`` wire sends reasoning items back too. Only
        # the summary is countable: ``encrypted_content`` is opaque, and its
        # length says nothing a tokenizer could use. The Tier-1 anchor takes
        # the provider's own count each turn, so this is the estimate between
        # anchors, not the budget.
        items = msg.get(OPENAI_REASONING_ITEMS)
        if isinstance(items, list):
            for item in items:
                summary = item.get("summary") if isinstance(item, dict) else None
                for part in summary if isinstance(summary, list) else []:
                    text = part.get("text") if isinstance(part, dict) else None
                    if isinstance(text, str):
                        tokens += self.count_tokens_in_text(text)
        if "tool_calls" in msg:
            tokens += self.count_tokens_in_text(str(msg["tool_calls"]))
        return tokens

    def estimate_tokens(self, messages: List[Dict[str, Any]]) -> int:
        """Count tokens for a list of messages (local estimate).

        Uses tiktoken when available (cl100k_base / o200k_base per model family);
        falls back to CJK-aware heuristic (ASCII=0.25, non-ASCII=1.0–1.3 tok/char
        by model family, see ``_heuristic_cjk_ratio``).
        Used in hot-path threshold checks. Signature unchanged for compatibility.
        """
        return sum(self._count_message_tokens(m) for m in messages)

    def estimate_tokens_breakdown(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
        tail: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, int]:
        """Per-component token breakdown (always local estimate).

        Returns dict with keys: system, messages, tail, tools, total.
        Only called at reporting time, not in hot-path threshold checks.

        ``tail`` is the request-only volatile tail message, reported in its own
        bucket rather than folded into ``messages`` (it is not history) or into
        ``system`` (it is not the cached prefix — which is the one thing a
        reader of this breakdown most needs to be able to tell). Omitted, its
        bucket is 0 and ``total`` excludes it, which is the right answer for a
        caller measuring a message list that was never going to carry one.
        """
        system_tokens = 0
        message_tokens = 0
        for msg in messages:
            count = self._count_message_tokens(msg)
            if msg.get("role") == "system":
                system_tokens += count
            else:
                message_tokens += count
        tail_tokens = self.estimate_request_tail_tokens(tail) if tail else 0
        tools_tokens = self._count_tools_tokens(tools)
        total = system_tokens + message_tokens + tail_tokens + tools_tokens
        return {
            "system": system_tokens,
            "messages": message_tokens,
            "tail": tail_tokens,
            "tools": tools_tokens,
            "total": total,
        }

    # -----------------------------------------------------------------------
    # Threshold checks
    # -----------------------------------------------------------------------

    def needs_compression(
        self, messages: List[Dict[str, Any]], tokens: Optional[int] = None
    ) -> bool:
        """Return True when full LLM compression is needed (> 80%).

        ``tokens`` lets the caller pass a pre-computed
        :meth:`_threshold_token_estimate` so the same per-iteration estimate
        feeds both this and :meth:`needs_microcompaction` instead of being
        computed twice (T1.3). Omit it to estimate locally.
        """
        est = tokens if tokens is not None else self._threshold_token_estimate(messages)
        return est > self.effective_max_tokens * self.COMPRESSION_THRESHOLD

    def needs_microcompaction(
        self, messages: List[Dict[str, Any]], tokens: Optional[int] = None
    ) -> bool:
        """Return True when cheap tool-result clearing is warranted (55-80%).

        See :meth:`needs_compression` for the ``tokens`` pre-computation hook.
        """
        est = tokens if tokens is not None else self._threshold_token_estimate(messages)
        return (
            est > self.effective_max_tokens * self.MICROCOMPACT_THRESHOLD
            and est <= self.effective_max_tokens * self.COMPRESSION_THRESHOLD
        )

    # -----------------------------------------------------------------------
    # Microcompaction — cheap pass, no LLM call
    # -----------------------------------------------------------------------

    # Fraction of MICROCOMPACT_TOOL_LIMIT kept from the start of old tool results.
    # 20% head (command invoked, initial output) + 80% tail (errors, final results).
    MICROCOMPACT_HEAD_RATIO = 0.2

    # Matches an omission notice this class wrote, so a re-clip can carry the
    # earlier count forward instead of reporting only its own slice.
    # Up to the first ``…]`` on the line, not the first ``]``: a note can name a
    # saved copy, and a working directory may hold a bracket.
    _OMISSION_NOTICE = re.compile(r"\[… ([\d,]+) chars [^\n]*?…\]")

    @classmethod
    def _prior_omissions(cls, text: str) -> int:
        """Total already reported as dropped by an earlier clip of ``text``."""
        return sum(
            int(m.group(1).replace(",", ""))
            for m in cls._OMISSION_NOTICE.finditer(text)
        )

    @classmethod
    def _head_tail_clip(
        cls,
        text: str,
        limit: int,
        note: str = "omitted",
        head_ratio: Optional[float] = None,
    ) -> str:
        """Keep the head + tail of ``text`` and say how much fell out between.

        ``head_ratio`` is the head's share of what is kept,
        :attr:`MICROCOMPACT_HEAD_RATIO` by default.

        One copy, because the call sites — microcompaction and the summary
        transcript's failure tier — need the identical shape, and the notice is
        load-bearing at both: without it a reader (or the summarizing model)
        cannot tell a clipped result from a complete one and will quote half a
        command or half a path as fact.

        **The notice is budgeted *inside* ``limit``, which makes this a fixed
        point.** It used to be appended on top, so the output was
        ``limit + len(notice)`` characters — strictly longer than the limit
        that produced it. Everything downstream tests "is this over the limit?",
        so the clip re-selected its own output forever: a second pass cut the
        honest ``197,020 chars omitted`` notice out of the middle and wrote
        ``45 chars omitted`` in its place, and every later pass reported ``40``.
        That also pinned ``microcompact_would_mutate()`` at True and
        ``last_microcompact_mutated`` at True for the whole 55-80% band,
        silently defeating both stand-downs added in #181.

        A re-clip of already-clipped text carries the earlier count forward
        (:meth:`_prior_omissions`), so the figure the summarizer sees is the
        total lost, not the last slice.
        """
        if len(text) <= limit:
            return text
        # The reserve has to bound the notice this call will actually write,
        # and ``omitted`` carries any earlier clip's count forward — so it can
        # be *larger* than ``len(text)``. Sizing on ``len(text)`` alone made
        # the notice too long by however many extra digits that carried count
        # needed, pushing the result past ``limit`` and re-arming the very
        # re-clip loop this method exists to close: a result already carrying
        # "999,999 chars omitted" oscillated at ``limit + 4`` forever, with the
        # reported figure growing on every pass. ``len(text) + prior`` is the
        # true worst case (every kept character dropped, every prior notice
        # carried).
        reserve = len(f"\n[… {len(text) + cls._prior_omissions(text):,} chars {note} …]\n")
        avail = max(1, limit - reserve)
        head = int(avail * (cls.MICROCOMPACT_HEAD_RATIO if head_ratio is None else head_ratio))
        tail = avail - head
        kept = text[:head] + text[len(text) - tail:] if tail else text[:head]
        omitted = (
            len(text) - avail
            + cls._prior_omissions(text)
            - cls._prior_omissions(kept)
        )
        return (
            text[:head]
            + f"\n[… {omitted:,} chars {note} …]\n"
            + (text[len(text) - tail:] if tail else "")
        )

    def _microcompactable_indices(
        self,
        messages: List[Dict[str, Any]],
        *,
        overflow: bool = False,
        clip_recent: bool = False,
    ) -> set:
        """Indices of tool messages a microcompact pass would actually shorten.

        Factored out so the *predicate* and the *transform* can never disagree:
        callers that must decide before mutating (announcing ``PreCompact``)
        ask :meth:`microcompact_would_mutate`, and the transform below simply
        rewrites this exact index set.

        An activation result the active-skills block points at is not
        shortened (#552): that block sends a pointer to it instead of the
        skill, so a clip would leave the pointer with nothing behind it. The
        agent names those results (``mcp_pointer_provider``): the latest
        unchanged result of each active MCP skill. Everything else is clipped
        as before — earlier results of a skill, a deactivated skill's, one a
        hook or the formatter changed. Without an answer from the agent, the
        latest result of every MCP skill that could carry a pointer is kept.

        Results the model has not read are not shortened either (#625), unless
        ``overflow`` says the provider refused the request. Then the choice is a
        clipped result or a failed turn.

        ``clip_recent`` also drops the protection of the most recent results.
        Only the standalone overflow clip passes it: a full compaction may have
        shed enough already, and the model still needs what it just read.
        """
        kept = self._pointer_results(messages)
        tool_indices = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
        # Never a count of 0 in the slice: ``tool_indices[-0:]`` is every index.
        preserve = (
            set() if clip_recent
            else set(tool_indices[-self.MICROCOMPACT_PRESERVE_RECENT:])
        )
        if not overflow:
            preserve |= _unread_tool_results(messages)
        return {
            i for i in tool_indices
            if i not in preserve
            and i not in kept
            and isinstance(messages[i].get("content"), str)
            and len(messages[i]["content"]) > self.MICROCOMPACT_TOOL_LIMIT
        }

    def _pointer_results(self, messages: List[Dict[str, Any]]) -> set:
        """Indices of the results that hold an active MCP skill's body."""
        from .skills.provenance import can_carry_pointer, latest_mcp_activations

        kept = self._pointer_targets(messages)
        if kept is None:
            # No answer from the agent: keep every result that could carry a
            # pointer. Keeping too much costs tokens. Clipping a result the
            # tail already points at would send the pointer with nothing
            # behind it, since the tail is built before this pass runs.
            kept = {
                i for i in latest_mcp_activations(messages).values()
                if can_carry_pointer(messages[i]["content"])
            }
        return kept

    def _pointer_targets(self, messages: List[Dict[str, Any]]) -> Optional[set]:
        """Indices the active-skills block points at, from the agent, or ``None``.

        ``mcp_pointer_provider`` is set by the agent, which knows the active
        skills (this class does not). ``None`` — no provider, a raise, or an
        answer that is not a set of in-range ints — means "unknown".
        """
        provider = getattr(self, "mcp_pointer_provider", None)
        if not callable(provider):
            return None
        try:
            answer = provider(messages)
        except Exception:
            return None
        if not isinstance(answer, set) or not all(
            isinstance(i, int) and 0 <= i < len(messages) for i in answer
        ):
            return None
        return answer

    def microcompact_would_mutate(
        self,
        messages: List[Dict[str, Any]],
        *,
        overflow: bool = False,
        clip_recent: bool = False,
    ) -> bool:
        """True when :meth:`microcompact_messages` would shorten something.

        Cheap (lengths only, no encoding). Callers gate the whole microcompact
        step on this *before* announcing the imminent compaction: once every
        old tool result is already at or under ``MICROCOMPACT_TOOL_LIMIT``,
        every further pass in the 55-80% band is a no-op, and announcing one
        would fork a ``PreCompact`` hook subprocess per iteration and emit a
        ``CONTEXT_COMPRESSED`` reporting ``pre == post``.
        """
        return bool(self._microcompactable_indices(
            messages, overflow=overflow, clip_recent=clip_recent,
        ))

    def _clip_note(self, msg: Dict[str, Any], overflow: bool) -> str:
        """The omission note for one clip, naming a saved copy if there is one."""
        note = "omitted by microcompact"
        if not overflow or not callable(self.clipped_result_saver):
            return note
        try:
            saved = self.clipped_result_saver(str(msg.get("name") or "tool"), msg["content"])
        except Exception:
            return note
        return f"{note}; {saved}" if isinstance(saved, str) and saved else note

    def microcompact_messages(
        self,
        messages: List[Dict[str, Any]],
        *,
        overflow: bool = False,
        clip_recent: bool = False,
    ) -> List[Dict[str, Any]]:
        """Truncate large tool results without calling the LLM.

        Keeps the most recent MICROCOMPACT_PRESERVE_RECENT tool results at full
        fidelity; older ones exceeding MICROCOMPACT_TOOL_LIMIT are shortened using
        a head+tail strategy: 20% from the start (command context) and 80% from
        the end (errors and final output tend to appear last).
        Returns a new list; does not mutate the original.

        Results the model has not read stay whole, unless ``overflow`` says the
        provider refused the request (:meth:`_microcompactable_indices`). Then
        each clipped result is saved first, and the note names the copy
        (:attr:`clipped_result_saver`). ``clip_recent`` shortens the most recent
        results too.

        Records whether anything was actually shortened on
        :attr:`last_microcompact_mutated`. The return value cannot carry it —
        a fresh list is always built, so ``result is not messages`` says
        nothing — and callers need it to decide whether the token anchor is
        now stale. Same out-of-band-flag pattern as
        ``last_summary_finish_reason_missing``, and for the same reason: this
        class holds no agent reference, so the call sites fold it in.
        """
        targets = self._microcompactable_indices(
            messages, overflow=overflow, clip_recent=clip_recent,
        )

        result = []
        for i, msg in enumerate(messages):
            if i in targets:
                msg = dict(msg)
                msg["content"] = self._head_tail_clip(
                    msg["content"],
                    self.MICROCOMPACT_TOOL_LIMIT,
                    note=self._clip_note(msg, overflow),
                )
            result.append(msg)

        mutated = len(targets)
        self.last_microcompact_mutated = bool(mutated)
        if mutated:
            try:
                self.llm_client.logger.info(
                    f"Microcompaction: truncated {mutated} large tool result(s)"
                )
            except Exception:
                pass
        return result

    # -----------------------------------------------------------------------
    # Full compression
    # -----------------------------------------------------------------------

    @property
    def effective_max_tokens(self) -> int:
        """The window every internal budget is actually denominated in.

        ``min(configured, observed, reported)``. Read-only: a host that wants
        to change the window sets :attr:`max_tokens`, which this can only
        narrow, never widen — a provider that rejected a request at N is
        evidence about N, not permission to exceed the host's own ceiling, and
        neither is a Models API that advertises a larger window (a 1M window
        may need a tier or a beta header this client does not hold).

        ``reported`` is the client's ``model_input_limit`` — what the
        provider's Models API states, read live so a model switch that clears
        it on the client clears it here. Type-checked: a ``MagicMock`` client
        answers any attribute.
        """
        window = self.max_tokens
        if self._observed_limit is not None:
            window = min(window, self._observed_limit)
        reported = self.reported_limit
        if reported is not None:
            window = min(window, reported)
        return window

    @property
    def reported_limit(self) -> Optional[int]:
        """The model's input window per the provider's Models API, if told."""
        value = getattr(self.llm_client, "model_input_limit", None)
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            return value
        return None

    @property
    def observed_limit(self) -> Optional[int]:
        """The provider-asserted window, or ``None`` if none has been learned."""
        return self._observed_limit

    @property
    def observed_limit_provenance(self) -> Optional[str]:
        """Which pattern :attr:`observed_limit` was read from."""
        return self._observed_limit_provenance

    def observe_overflow_error(self, exc: Exception) -> bool:
        """Learn the provider's window from an overflow error, if it is certain.

        Returns True when a limit was adopted. **This cannot prevent the
        first fall into the recovery ladder** — an overflow error is its only
        input, so by the time it can act, the ladder has already engaged. It
        reduces how often you fall in again afterwards; it does not stand
        between a mis-set window and the ladder.

        A parse that is not certain adopts nothing: see
        :func:`parse_observed_context_limit`.
        """
        parsed = parse_observed_context_limit(exc)
        if parsed is None:
            return False
        limit, provenance = parsed
        if self._observed_limit == limit:
            return False
        previous = self._observed_limit
        self._observed_limit = limit
        self._observed_limit_provenance = provenance
        try:
            if limit < self.max_tokens:
                self.llm_client.logger.warning(
                    f"Provider asserted a context window of {limit:,} tokens "
                    f"({provenance}); the configured window is "
                    f"{self.max_tokens:,}. Compaction budgets now use "
                    f"{self.effective_max_tokens:,}."
                )
            else:
                self.llm_client.logger.info(
                    f"Provider asserted a context window of {limit:,} tokens "
                    f"({provenance}); at or above the configured "
                    f"{self.max_tokens:,}, so budgets are unchanged."
                )
            if previous is not None and previous != limit:
                self.llm_client.logger.info(
                    f"Observed context limit changed {previous:,} -> {limit:,}"
                )
        except Exception:
            pass
        return True

    def clear_observed_limit(self, reason: str = "model switch") -> None:
        """Forget the provider-asserted window.

        Joins the existing clear-on-switch family (thinking artifacts, the
        tiktoken encoding, the token anchor, the capability latches): the
        limit describes the model that rejected the request, and the next
        model's window is simply unverified. Never silently overwrite the
        host's configured value — the point is that it was never overwritten
        in the first place.
        """
        if self._observed_limit is None:
            return
        previous = self._observed_limit
        self._observed_limit = None
        self._observed_limit_provenance = None
        try:
            self.llm_client.logger.warning(
                f"Discarding the observed context limit of {previous:,} tokens "
                f"({reason}); the window is unverified for the new model until "
                "it rejects a request."
            )
        except Exception:
            pass

    def reset_compaction_circuit(self) -> None:
        """Close the breaker and forget the last failure class.

        The counter measures *this* conversation's compaction failures, so
        anything that replaces the conversation invalidates the evidence
        behind it. Before this existed the only reset was a successful
        compaction — which the open breaker itself prevented on the automatic
        path, so ``/clear`` left a session permanently unable to auto-compact.
        """
        self._consecutive_compact_failures = 0
        self.last_compaction_failure = None

    @property
    def circuit_breaker_failures(self) -> int:
        """Consecutive compaction failures — the breaker's read-only state.

        Already exported through ``get_usage_stats()`` and rendered by
        ``/context``; this is the same number without the dictionary, for
        callers that only want to log it.
        """
        return self._consecutive_compact_failures

    @property
    def compaction_circuit_open(self) -> bool:
        """True once :meth:`compress_messages` has given up on auto-compaction.

        Callers gate on this *before* announcing an imminent compaction
        (``PreCompact``): with the breaker open every attempt returns the
        history unchanged, so a caller that keeps announcing would fork a hook
        subprocess per iteration for a compaction that never happens.
        """
        return self._consecutive_compact_failures >= self.CIRCUIT_BREAKER_LIMIT

    def _apply_keep_token_budget(
        self, messages: List[Dict[str, Any]], count_start: int,
        end: Optional[int] = None,
    ) -> int:
        """Tighten the split-point search start with a token budget.

        Aimed at "still heavy *after* compaction", not at the summary input
        budget. The kept tail never reaches the summarizer — only
        ``messages[:split_index]`` does, while the tail is spliced verbatim
        into the result. So a heavy tail does not blow out the summary input;
        it blows out the **post-compaction context**: a compaction replaces
        the old half with a few hundred tokens of summary and leaves tens of
        thousands of tokens of tail untouched, so the threshold is crossed
        again immediately and the next iteration compacts again.

        Combined with ``max``, not ``min``. A later start means fewer kept, so
        the two constraints must be combined by taking the **later** one —
        taking the earlier simply violates the budget on a heavy tail, which
        is the exact thing this exists to fix.

        **Accepted consequence: fewer than 4 messages can be kept.** The
        ``max(4, …)`` inside ``keep_count`` is overridden by the outer ``max``,
        and there was never a real message-count floor anyway —
        ``_find_split_index`` only takes this as a *search start* and scans
        forward. Logged whenever it drops below 4.

        The structural floor of 1 is **enforced here**, not inherited. When
        even the newest message alone busts the budget the backwards scan
        stops at ``len(messages)``, and handing that to
        ``_find_split_index`` gives it an empty range: it returns ``None``,
        which is a counted ``no_safe_split`` failure, so three iterations of
        it open the circuit breaker and disable automatic compaction —
        permanently, on exactly the oversized-tail history this knob exists
        to shrink.

        Off unless a ratio is configured; then this returns ``count_start``
        unchanged and the behaviour is bit-for-bit what it was.
        """
        ratio = self.keep_recent_token_ratio
        if not ratio or ratio <= 0:
            return count_start

        budget = int(self.effective_max_tokens * ratio)
        if budget <= 0:
            return count_start

        # ``end`` excludes trailing ``Skill loaded`` notes (#552): they are
        # kept anyway (the window is a suffix), so they neither spend the
        # budget nor count as the last message the floor keeps.
        if end is None:
            end = len(messages)
        # Accumulate backwards: the smallest i whose suffix still fits.
        spent = 0
        token_start = end
        for i in range(end - 1, -1, -1):
            spent += self._count_message_tokens(messages[i])
            if spent > budget:
                break
            token_start = i

        # Never past the last message: see the floor note in the docstring.
        start = min(max(count_start, token_start), max(0, end - 1))
        if start > count_start:
            kept = len(messages) - start
            try:
                self.llm_client.logger.info(
                    f"Keep-tail token budget ({budget:,}) tightened the split "
                    f"start {count_start} -> {start} ({kept} message(s) kept)"
                    + (" — below the nominal 4" if kept < 4 else "")
                )
            except Exception:
                pass
        return start

    @staticmethod
    def _find_split_index(
        messages: List[Dict[str, Any]], start: int, end: Optional[int] = None,
    ) -> Optional[int]:
        """First safe split point at or after ``start``; ``None`` if there is none.

        A split is unsafe only when it lands **on** a ``role: "tool"`` message:
        tool results are appended contiguously after the assistant message that
        requested them, so cutting anywhere else keeps every result with its
        call. Cutting on one strands it from its ``tool_calls`` and strict APIs
        reject the result.

        A ``user`` boundary is still *preferred* — the kept window then opens on
        a coherent request rather than mid-exchange — but it is no longer
        required. It used to be, and a tail with no user message (routine: 20
        consecutive assistant/tool messages is ~10 tool calls in one turn) made
        compaction a silent permanent no-op.

        Never returns ``len(messages)``: that would leave nothing to keep.
        Nor, given ``end``, an index at or past it: the messages from ``end``
        on are trailing ``Skill loaded`` notes (#552), and a window of only
        notes keeps nothing of the conversation, as in
        :meth:`_minimal_history_start`.
        """
        from .skills.provenance import is_skill_state_message

        if start < 0:
            start = 0
        limit = (len(messages) if end is None else min(end, len(messages))) - 1
        preferred = None
        fallback = None
        for i in range(start, limit + 1):
            role = messages[i].get("role")
            if role == "tool":
                continue
            # A ``Skill loaded`` note is a user message but not a request: a
            # window opening on it would push the request into the summary
            # (#552). It is still a safe cut.
            if role == "user" and not is_skill_state_message(messages[i]):
                preferred = i
                break
            if fallback is None:
                fallback = i
        chosen = preferred if preferred is not None else fallback
        # ``to_summarize`` is ``messages[:chosen]``, so index 0 — a legitimate
        # find — would summarize nothing. Spelled out rather than left to
        # truthiness: ``chosen or None`` silently folds "found index 0" into
        # "no split exists", and the caller charges the difference to the
        # circuit breaker.
        if chosen is None or chosen == 0:
            return None
        return chosen

    @staticmethod
    def _walk_back_split(
        messages: List[Dict[str, Any]], start: int, end: int,
    ) -> Optional[int]:
        """The assistant that opened the tool run around ``start``, or ``None``.

        The last resort after :meth:`_find_split_index` finds nothing, which
        means the rest of history is one run of tool results. Cutting at the
        assistant keeps every result with its call, and summarizes what came
        before the run. The cut lands earlier than ``start`` asked for: the
        kept window and any keep-token budget give way, as the run cannot be
        split.

        ``None`` when the assistant is at index 0 or 1. At 0 nothing would be
        summarized, and at 1 only the message that opened the conversation.
        :meth:`prepare_compaction` then asks whether that is nothing to shed.
        """
        i = ContextManager._run_opener(messages, start, end)
        return i if i is not None and i >= 2 else None

    @staticmethod
    def _run_opener(
        messages: List[Dict[str, Any]], start: int, end: int,
    ) -> Optional[int]:
        """Index of the assistant whose tool run covers ``start``, or ``None``."""
        i = min(start, end - 1)
        if i < 0:
            return None
        while i > 0 and _is_tool_result(messages[i]):
            i -= 1
        return i if _made_tool_calls(messages[i]) else None

    def _nothing_to_shed(
        self,
        to_summarize: List[Dict[str, Any]],
        kept_request: Optional[Dict[str, Any]],
    ) -> bool:
        """True when a cut would pay for a summary and shed nothing (#623).

        Two ways: the cut holds only what an earlier compaction wrote, or only
        the request, whose copy goes straight back and costs as much. The
        result would grow by the summary, and the same history would ask again
        on the next iteration. History changes once the model replies, so this
        is a stand-down and not a failure.

        Clipping is not counted here. It needs no summary, and an overflow gets
        it from its own step in the runner.
        """
        real = [m for m in to_summarize if not _is_compaction_scaffolding(m)]
        if not real:
            return True
        if kept_request is None:
            return False
        return self.estimate_tokens(real) <= self.estimate_tokens([kept_request])

    def _too_little_to_shed(
        self,
        messages: List[Dict[str, Any]],
        split_index: int,
        to_keep: List[Dict[str, Any]],
        kept_request: Optional[Dict[str, Any]],
    ) -> bool:
        """True when a cut would shed less than :attr:`MIN_SHED_RATIO` (#629).

        The size can sit in the kept window: a batch of results the model has
        not read, which no compaction clips before an overflow (#625). Then the
        summarized half is a few small messages, the summary costs about as
        much, and history stays above the threshold, so the next iteration
        compacts again. Once the model has read the results, a cut clips them
        and sheds a lot.

        Shed: the summarized half, less what comes straight back (the kept
        request's copy, compaction scaffolding, and skill state notes, which
        the runner syncs back for an active skill), plus what clipping takes
        out of the kept window. Not on ``api_overflow``: there commit clips the
        unread results too.
        """
        from .skills.provenance import is_skill_state_message

        before = self.estimate_tokens(messages)
        if before <= 0:
            return False
        summarized = [
            m for m in messages[:split_index]
            if not _is_compaction_scaffolding(m) and not is_skill_state_message(m)
        ]
        shed = self.estimate_tokens(summarized)
        if kept_request is not None:
            shed -= self.estimate_tokens([kept_request])
        shed += self.estimate_tokens(messages[split_index:]) - self.estimate_tokens(to_keep)
        return shed < before * self.MIN_SHED_RATIO

    # -----------------------------------------------------------------------
    # Compaction — the ``kind == "full"`` transform
    #
    # ``compress_messages`` used to do all of this in one call: the breaker
    # short-circuit, the cut point, microcompaction of the surviving half,
    # summarization, failure counting, the session-summary
    # write and message assembly. It comes apart because the host control
    # plane has to replace exactly one step — summarization — and because a
    # cancelled compaction must leave **no** irreversible side effect behind.
    #
    # The seam is prepare / commit, with the decision step between them.
    # Ownership: ``prepare`` and ``commit`` make no policy judgement at all
    # (no breaker query, no hook dispatch); the coordinator above owns policy
    # and events; ``_run_compaction`` strings the four stages together and
    # owns the failure counter, because it is the only layer both callers
    # share — the legacy wrapper below has no coordinator in hand.
    # -----------------------------------------------------------------------

    def compress_messages(
        self,
        messages: List[Dict[str, Any]],
        is_auto: bool = True,
    ) -> List[Dict[str, Any]]:
        """Compress conversation history using partial compaction + structured summarization.

        Algorithm:
          1. Apply microcompact pass (strip oversized tool results cheaply)
          2. Partial compaction: keep last N messages verbatim (never more than
             KEEP_RECENT_MESSAGES or 60% of total, whichever is smaller)
          3. Advance the split point to the first *safe* boundary — any non-tool
             message, preferring a 'user' one (see :meth:`_find_split_index`);
             landing on a ``role: "tool"`` message is what orphans a result
          4. Extract recently read file paths from the to-summarize window
          5. Call LLM with structured 9-section prompt to summarize old messages
          6. Save summary to memory
          7. Build result: [boundary_marker, summary, file_hint?, kept_request?, recent…]

        Circuit breaker: after CIRCUIT_BREAKER_LIMIT consecutive failures this
        method returns messages unchanged and logs a warning.

        This is the **legacy surface**, kept because it is documented, pinned
        by tests that call it directly, and reachable from outside the tree.
        It is now a thin composition over :meth:`_run_compaction` and returns
        only the message list, so it cannot say *why* nothing changed. New
        code goes through ``CompactionCoordinator``, which additionally gets
        the host control plane and the breaker's probe policy — a direct call
        here bypasses both.

        Args:
            messages: Current conversation messages (without system prompt)
            is_auto: True for threshold-triggered compression, False for manual

        Returns:
            Compressed messages list
        """
        # The gate stays in front of this method specifically: it is in the
        # docstring above and pinned by a test that calls this method
        # directly. The coordinator applies the same gate itself, one layer
        # up, where it can also decide that this attempt is a probe.
        if self.compaction_circuit_open:
            try:
                self.llm_client.logger.warning(
                    f"Compact circuit breaker open "
                    f"({self._consecutive_compact_failures} consecutive failures) — skipping"
                )
            except Exception:
                pass
            return messages

        # This method has no ``reason`` parameter — its signature is pinned —
        # so derive one. The mapping is one-to-one with the two values a
        # direct caller could mean, and it serves out-of-tree callers only:
        # every in-tree entry point passes its real reason through the
        # coordinator, including API overflow, whose true reason is
        # ``api_overflow`` and which used to ride this default.
        reason = "compression_threshold" if is_auto else "manual_cli"
        return self._run_compaction(
            messages, is_auto=is_auto, reason=reason, decide=None,
        ).messages

    def prepare_compaction(
        self,
        messages: List[Dict[str, Any]],
        *,
        trigger: str,
        kind: str,
        reason: str,
    ) -> "PrepareResult":
        """Everything up to — but not including — the summarization call.

        Pure computation plus one flag and one log line. Deliberately **no**
        store write and no touch of ``agent.messages``: those are exactly the
        side effects a cancelled compaction must not have already caused, so
        they belong to :meth:`commit_compaction`.

        Makes no breaker judgement. That is policy, and policy lives above.

        Returns either a :class:`PreparedCompaction` snapshot or a
        :class:`PrepareRejected` saying which of the early exits fired.
        """
        if len(messages) < self.MIN_MESSAGES_TO_COMPACT:
            return PrepareRejected("skipped", "history_too_short", False)

        # --- Step 2: partial compaction split -------------------------------
        # Keep at most KEEP_RECENT_MESSAGES, but no more than 60% of total
        keep_count = min(
            self.KEEP_RECENT_MESSAGES,
            max(4, int(len(messages) * 0.60)),
        )
        # Trailing ``Skill loaded`` / ``Skill no longer active`` notes (#552)
        # do not count toward the kept window, as in
        # :meth:`_minimal_history_start`: three notes after a tool exchange
        # must not leave the window holding only the notes and summarize the
        # request in flight. Floored at 1, so something is still summarized.
        # The split itself never lands on a trailing note either: a run of
        # tool results before the notes walks back to its call, as without them.
        end = _trailing_state_start(messages)
        count_start = len(messages) - keep_count
        if end < len(messages):
            count_start = max(1, end - keep_count)
        start = self._apply_keep_token_budget(messages, count_start, end=end)
        split_index = self._find_split_index(messages, start, end=end)
        if split_index is None:
            split_index = self._walk_back_split(messages, start, end)

        if split_index is None:
            # The run opens at index 0 or 1, as on a first request that fans
            # out. When all that comes before it is the request, whose copy
            # goes straight back, or scaffolding, there is nothing to shed, and
            # the next reply gives a cut. That is a stand-down, not a failure.
            opener = self._run_opener(messages, start, end)
            if opener is not None and opener < 2:
                head, run = messages[:opener], messages[opener:]
                if self._nothing_to_shed(head, self._request_to_keep(head, run)):
                    return PrepareRejected("skipped", "nothing_to_shed", False)
            # Structural failure, not a summarization failure — but the caller
            # still has to count it on the auto path, or it re-enters every
            # iteration (firing PreCompact hook subprocesses each time) while
            # the context keeps growing, until the API rejects it and the
            # overflow ladder cuts history to the last two messages. The
            # counting itself is ``_run_compaction``'s, which is why this
            # carries a flag rather than incrementing here.
            return PrepareRejected("failed", "no_safe_split", True)

        # ``_find_split_index`` never returns 0, so ``to_summarize`` is
        # non-empty by construction — no second emptiness check needed here.
        to_summarize = messages[:split_index]
        # Microcompact only the half that survives — the summarized half is
        # discarded once the summary exists, so clipping it here is pure loss:
        # ``_format_for_summary`` applies its own content-aware budget, which
        # gives a failing command four times what this pass would have left and
        # keeps the tail where its diagnostic is. Running before the split (as
        # this did) cut the same text twice for no gain.
        #
        # The model has not read the results at the end of history, so they stay
        # whole until the provider refuses them (#625). Then the choice is a
        # clipped result or a failed turn, and commit clips them, each with a
        # saved copy.
        clip_on_commit = reason == "api_overflow"
        to_keep = messages[split_index:]
        if not clip_on_commit:
            to_keep = self.microcompact_messages(to_keep)

        # --- Step 3: keep the request of the turn in progress ----------------
        kept_request = self._request_to_keep(to_summarize, to_keep)
        if self._nothing_to_shed(to_summarize, kept_request):
            return PrepareRejected("skipped", "nothing_to_shed", False)
        # An image in the summarized half counts as zero tokens and does not come
        # back, so the minimum would refuse a cut that sheds megabytes. Not the
        # image of the request in progress: its copy is text only, so the turn
        # would lose it for a cut that sheds next to nothing.
        older = to_summarize
        if kept_request is not None:
            current = next(
                i for i in reversed(range(len(older))) if is_user_request(older[i])
            )
            older = older[:current] + older[current + 1:]
        if (
            not clip_on_commit
            and not _has_non_text_block(older)
            and self._too_little_to_shed(
                messages, split_index, to_keep, kept_request,
            )
        ):
            return PrepareRejected("skipped", "too_little_to_shed", False)

        # --- Step 4: extract recently read files ----------------------------
        recently_read = self._extract_recently_read_files(to_summarize)

        # --- Step 4b: assemble the summarizer's input -----------------------
        # The kept request stays in this input. Its sections "Primary Request"
        # and "Pending Tasks" need the request, and the summarizer of a batch
        # run, whose only user message is that request, would otherwise see no
        # request at all.
        try:
            summary_input = self._format_for_summary(to_summarize, reason=reason)
        except Exception as exc:
            # Transcript assembly used to sit inside ``_summarize_messages``'s
            # ``try``, so a history entry it could not render (a non-dict, a
            # non-string ``role``) degraded to an empty summary and a counted
            # failure. Splitting prepare out of the summarization call moved it
            # outside that guard, and this method is on the API-overflow
            # recovery ladder: an escaping exception there ends the very turn
            # the ladder exists to save. Restored as a *counted* failure, so
            # the breaker still arrests a history that cannot be rendered at
            # all.
            try:
                self.llm_client.logger.warning(
                    f"Could not assemble the summarization transcript: {exc!r}"
                )
            except Exception:
                pass
            return PrepareRejected("failed", "summary_input_error", True)

        return PreparedCompaction(
            trigger=trigger,
            kind=kind,
            reason=reason,
            is_auto=(trigger == "auto"),
            split_index=split_index,
            to_summarize=to_summarize,
            to_keep=to_keep,
            kept_request=kept_request,
            recently_read=recently_read,
            summary_input=summary_input,
            # Excludes the system prompt — the same unit ``post_tokens``
            # below is measured in, and *not* the unit the CONTEXT_COMPRESSED
            # event's token pair uses.
            pre_tokens=self.estimate_tokens(messages),
            clip_on_commit=clip_on_commit,
        )

    def _request_to_keep(
        self,
        dropped: List[Dict[str, Any]],
        kept: List[Dict[str, Any]],
    ) -> Optional[Dict[str, Any]]:
        """The message that keeps the turn's request across a cut, else ``None``.

        Only a cut inside a turn needs one. If the surviving half holds a
        request, the cut fell between turns: the older requests are finished
        work, and the summary is the right home for them. A later turn's
        request also ends the keeping: the copy stays in history until the
        next compaction, which finds that newer request and drops the copy.

        A window that ends on the model's final answer also needs none: that
        turn is over (``/compact`` between turns), and a note to continue it
        would restart finished work.

        A message of this shape was already a kept copy: it comes back with
        the same note, once, however many compactions it crosses.
        """
        if any(is_user_request(m) for m in kept):
            return None
        end = _trailing_state_start(kept)
        if end > 0:
            last = kept[end - 1]
            if (
                isinstance(last, dict)
                and last.get("role") == "assistant"
                and not _made_tool_calls(last)
            ):
                return None
        for message in reversed(dropped):
            if is_user_request(message):
                return self._render_kept_request(message)
        return None

    def _render_kept_request(self, message: Dict[str, Any]) -> Dict[str, Any]:
        """A request as its kept copy: verbatim up to a budget, text only.

        A compaction exists to shrink history, so the copy has the summary
        input's ceiling. Past that it keeps both ends and states the gap,
        because a prompt's hard constraints are often its last lines. Images
        stay out, as they do for every summarized message: their base64 would
        cross every later compaction.
        """
        content = message.get("content")
        if isinstance(content, str):
            text = strip_kept_note(content)
        else:
            parts = [b for b in content if isinstance(b, dict)]
            # This runs on the overflow ladder, outside the guard around
            # ``_format_for_summary``: a malformed part must not end the turn.
            text = "\n".join(
                b["text"] for b in parts
                if b.get("type") == "text" and isinstance(b.get("text"), str)
            )
            images = sum(1 for b in parts if b.get("type") != "text")
            if images:
                text += f"\n[{images} attachment(s) of this request were not kept.]"

        text = self._clip_ends_to_token_budget(text, self._summary_body_allowance())
        return {"role": "user", "content": KEPT_REQUEST_NOTE + text}

    def commit_compaction(
        self,
        prep: "PreparedCompaction",
        summary: str,
        *,
        truncated: bool = False,
    ) -> List[Dict[str, Any]]:
        """The irreversible half: the summary write and the new message list.

        Everything here is reached only once a summary exists, so a
        cancelled or failed compaction leaves the store untouched.

        ``truncated`` marks a summary that was cut off at the token limit and
        kept because the API refused the request. It says so in history, and it
        is not saved: a later session would read it as a complete record.
        """
        pre_tokens = prep.pre_tokens

        # MCP skill content in the window (docs/design/mcp-skills.md): the
        # summary paraphrases it, so it says so — a restore reads the marker
        # to keep the gates on — and it is not saved for the cross-session
        # tail, which would replay it into a later session's prompt.
        from .skills.provenance import skill_origins, strip_markers, summary_marker

        # The summary is model text in a system message, where a marker is
        # trusted: one it wrote is quoted. Its real origins are added below.
        if isinstance(summary, str):
            summary = strip_markers(summary)

        mcp_origins = skill_origins(prep.to_summarize)
        # Plus what the live session holds: an MCP skill put in context only
        # through the active-skills block (a host's direct activation) leaves
        # no message, but the model's messages may still be derived from it.
        provider = getattr(self, "mcp_origins_provider", None)
        if callable(provider):
            try:
                mcp_origins |= set(provider())
            except Exception:
                mcp_origins.add("*")

        # --- Step 6: save session summary (MemoryManager.summary_store) ------
        if self.memory_manager is not None and not mcp_origins and not truncated:
            try:
                self.memory_manager.save_session_summary(
                    summary=summary,
                    tokens_before=pre_tokens,
                    messages_summarized=len(prep.to_summarize),
                )
            except Exception:
                pass

        # --- Step 7: assemble result ----------------------------------------
        boundary_msg = {
            "role": "system",
            "content": (
                f"[Compact Boundary | tokens_before={pre_tokens} | "
                f"messages_summarized={len(prep.to_summarize)} | "
                f"messages_kept={len(prep.to_keep)} | "
                f"timestamp={datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | "
                f"auto={prep.is_auto}]"
            ),
        }

        summary_msg = {
            "role": "system",
            "content": (
                f"[Conversation Summary]\n{summary}\n"
                + (f"{self.SUMMARY_TRUNCATED_NOTE}\n" if truncated else "")
                + (f"{summary_marker(mcp_origins)}\n" if mcp_origins else "")
                + f"{self.SUMMARY_END_MARKER}\n"
                "(The above is historical context. Resume from the live messages "
                "below; do not re-execute already-completed work.)"
            ),
        }

        file_hint_msgs: List[Dict[str, Any]] = []
        if prep.recently_read:
            file_list = "\n".join(f"  - {p}" for p in prep.recently_read)
            file_hint_msgs.append({
                "role": "system",
                "content": (
                    f"{_FILE_HINT_HEAD} — re-read if details are needed:\n"
                    f"{file_list}\n]"
                ),
            })

        kept_request = [prep.kept_request] if prep.kept_request else []
        to_keep = (
            self.microcompact_messages(prep.to_keep, overflow=True)
            if prep.clip_on_commit
            else prep.to_keep
        )
        result = [boundary_msg, summary_msg] + file_hint_msgs + kept_request + to_keep

        post_tokens = self.estimate_tokens(result)
        self._last_compact_stats = {
            "timestamp": datetime.now().isoformat(),
            "pre_compact_tokens": pre_tokens,
            "post_compact_tokens": post_tokens,
            "messages_summarized": len(prep.to_summarize),
            "messages_kept": len(prep.to_keep),
            "is_auto": prep.is_auto,
            "recently_read_files": prep.recently_read,
        }
        try:
            self.llm_client.logger.info(
                f"Compression complete: {pre_tokens} → {post_tokens} tokens, "
                f"{len(prep.to_summarize)} messages summarized, {len(prep.to_keep)} kept"
            )
        except Exception:
            pass

        return result

    def prepare_microcompact(
        self,
        messages: List[Dict[str, Any]],
        *,
        overflow: bool = False,
        clip_recent: bool = False,
    ) -> "PreparedMicrocompact":
        """Count what a microcompaction pass would shorten, without doing it.

        Exists so the coordinator can populate a decision context **without
        reaching into a private member** — it wraps
        ``_microcompactable_indices``, the same index set the transform
        rewrites, so the count and the transform can never disagree.

        No token estimate. Microcompaction runs on every iteration inside its
        band, and the only estimate that path has today measures
        ``[system] + messages`` — the wrong unit for a field declared
        system-exclusive. Computing a fresh history-only one means another
        full-history encode per iteration, precisely when the history is
        largest.
        """
        return PreparedMicrocompact(
            tool_results_to_clip=len(
                self._microcompactable_indices(
                    messages, overflow=overflow, clip_recent=clip_recent,
                ),
            ),
        )

    @staticmethod
    def _minimal_history_start(
        messages: List[Dict[str, Any]], keep_tail: int
    ) -> int:
        """Index where the last rung's kept window opens.

        The nominal boundary is ``len(messages) - keep_tail``, sliced from
        the front rather than as ``messages[-keep_tail:]``: at
        ``keep_tail == 0`` the negative form is ``messages[-0:]``, which is
        the **whole list** — so the ladder's most destructive rung would
        silently become a no-op and the turn would loop on the same overflow.

        That boundary is then repaired so the window never *opens on* a
        ``role: "tool"`` message. :meth:`_find_split_index` states the rule
        for the summarizing path — a result cut from the ``tool_calls`` that
        requested it is rejected by strict APIs — and this is the same rule
        applied to the destructive one, where it costs more: this rung runs
        only after the provider has already refused the request twice, so an
        invalid retry spends the turn's last attempt on a 400 that is no
        longer even a context-length error, and the ladder built to save the
        turn ends it instead. The shape is not exotic: overflow is normally
        detected on the call *after* a batch of tool results was appended, so
        a two-message tail is routinely two results.

        The repair is not symmetric with the summarizing path's, because the
        two want opposite things from a boundary:

        * **Drop the leading results.** The smallest window that is valid,
          and shrinking is this rung's whole purpose. ``[tool, tool, user]``
          keeps ``[user]``.
        * **Unless that empties a window that had content.** Then step
          *back* to the assistant that made the calls, which re-admits every
          result of that one exchange for free — the window is a suffix, so
          admitting the call admits everything after it. Returning nothing
          would hand the model a system prompt and no conversation.

        A window that was already empty stays empty: ``keep_tail == 0`` asks
        for one, and that answer has to stay reachable.
        """
        if keep_tail <= 0:
            return len(messages)

        # Trailing ``Skill loaded`` / ``Skill no longer active`` notes do not
        # count toward ``keep_tail`` (#552). They are always kept (the window
        # is a suffix), and a window of only notes is as empty as no window:
        # ``[request, note A, note B]`` must not keep just the two notes, nor
        # ``[call, result, note]`` just the note.
        end = _trailing_state_start(messages)
        start = max(0, end - keep_tail)
        if start >= end or not _is_tool_result(messages[start]):
            return start

        ahead = start
        while ahead < end and _is_tool_result(messages[ahead]):
            ahead += 1
        if ahead < end:
            return ahead

        # Results all the way to the end. Walk back over the run they belong
        # to and take the assistant that opened it.
        first = start
        while first > 0 and _is_tool_result(messages[first - 1]):
            first -= 1
        if first > 0 and _made_tool_calls(messages[first - 1]):
            return first - 1

        # No call in front of them anywhere: the history was already
        # malformed, and keeping nothing is the only valid answer left.
        return len(messages)

    @staticmethod
    def _window_answers_its_own_calls(window: List[Dict[str, Any]]) -> bool:
        """True when every call in ``window`` is answered inside it, and vice versa.

        :meth:`_minimal_history_start` closes the result → call direction:
        the window cannot open on an orphaned result. It cannot close the
        other one, and the docstring's "the window is a suffix, so admitting
        the call admits everything after it" is only an argument about
        *this* history — it says nothing about a call whose result was never
        appended in the first place. A restored or truncated session can
        hold an assistant message with three calls and one result, and
        strict APIs reject that for the mirror reason.

        Set equality rather than a positional walk: results follow their
        call by construction everywhere agentao writes history, so a window
        that holds both ends of every pair holds them in the right order.
        """
        declared: set = set()
        answered: set = set()
        for msg in window:
            if not isinstance(msg, dict):
                continue
            if msg.get("role") == "tool":
                answered.add(msg.get("tool_call_id"))
            for call in msg.get("tool_calls") or ():
                if isinstance(call, dict):
                    declared.add(call.get("id"))
        return declared == answered

    def minimal_history_would_help(
        self,
        messages: List[Dict[str, Any]],
        *,
        keep_tail: int = 2,
    ) -> bool:
        """True when the last rung's cut is worth applying.

        The dual of :meth:`microcompact_would_mutate`, and it exists for the
        same reason: being *at* a rung says nothing about that rung having
        anything to do. Three ways the repaired cut is not worth making, all
        of them reachable and none of them visible before the repair
        existed, because a flat tail slice always shed something:

        * **It sheds nothing.** One assistant message and a large batch of
          its results is the single most likely shape at this rung, and the
          smallest valid window over it is the whole history. Applying that
          reports ``success``, invalidates the token anchor, emits a
          compaction event with ``pre == post``, and hands the retry the
          request the provider just refused.
        * **It keeps nothing.** Valid, and useless: the turn's own request
          is gone and the model is asked to answer a system prompt.
        * **It cannot be made valid.** The window holds a call whose result
          was never appended (:meth:`_window_answers_its_own_calls`).

        In all three the honest answer is to change nothing and let the
        provider's own context-length error reach the caller — which is
        already what a *cancelled* overflow does.

        Keeping the turn's request can also shed nothing: the only message
        cut is the request, and its copy costs as much.
        """
        start = self._minimal_history_start(messages, keep_tail)
        if start <= 0 or start >= len(messages):
            return False
        if not self._window_answers_its_own_calls(messages[start:]):
            return False
        kept = self._request_to_keep(messages[:start], messages[start:])
        return kept is None or (
            self.estimate_tokens(messages[:start]) > self.estimate_tokens([kept])
        )

    def clip_sheds_more_than_minimal_history(
        self, messages: List[Dict[str, Any]], *, keep_tail: int = 2,
    ) -> bool:
        """True when the standalone clip would shrink history more than the last rung.

        A batch of results at the end of history cannot be cut, so minimal
        history keeps all of it and drops the summary instead. When the size is
        in that batch, the clip is the step that helps. A large result there is
        not enough to say so: the size can also be in a message that only
        minimal history drops, such as the arguments of an earlier call.

        ``False`` when minimal history would drop an image and nothing prices
        images: they count as zero tokens, so the comparison cannot see what
        dropping one saves, and the clip keeps them all.

        Skill bodies that minimal history would drop do not count as shed: the
        runner syncs an active skill's body back before the resend. A body is a
        skill's latest state note, if that is ``Skill loaded``, or the activation
        result of an active MCP skill (:meth:`_pointer_results`). An older copy,
        or the body of a skill that is no longer active, does not come back, so
        it counts as shed.

        Pure: it saves no copy and leaves :attr:`last_microcompact_mutated`.
        """
        from .skills.provenance import (
            is_loaded_state, mcp_activation_name, skill_state_name,
        )

        dropped = messages[:self._minimal_history_start(messages, keep_tail)]
        minimal_helps = self.minimal_history_would_help(messages, keep_tail=keep_tail)
        if (
            minimal_helps
            and self.image_token_estimator is None
            and _has_non_text_block(dropped)
        ):
            return False
        clip_shed = 0
        for i in self._microcompactable_indices(
            messages, overflow=True, clip_recent=True,
        ):
            content = messages[i]["content"]
            clipped = self._head_tail_clip(content, self.MICROCOMPACT_TOOL_LIMIT)
            clip_shed += (
                self.count_tokens_in_text(content) - self.count_tokens_in_text(clipped)
            )
        minimal_shed = 0
        if minimal_helps:
            minimal_shed = self.estimate_tokens(messages) - self.estimate_tokens(
                self.apply_minimal_history(messages, keep_tail=keep_tail)
            )
            latest_state: Dict[str, int] = {}
            for i, msg in enumerate(messages):
                name = skill_state_name(msg)
                if name is not None:
                    latest_state[name] = i
            pointed = self._pointer_results(messages)
            for i in pointed:
                # The result is the copy in use, so an older note is not.
                latest_state.pop(mcp_activation_name(messages[i]), None)
            synced_back = pointed | {
                i for i in latest_state.values()
                if is_loaded_state(messages[i]["content"])
            }
            minimal_shed -= self.estimate_tokens([
                m for i, m in enumerate(dropped) if i in synced_back
            ])
        return clip_shed > minimal_shed

    def prepare_minimal_history(
        self,
        messages: List[Dict[str, Any]],
        *,
        keep_tail: int = 2,
    ) -> "PreparedMinimalHistory":
        """Describe the last rung. It makes no token estimate — nor does this.

        ``keep_tail`` on the result is the **effective** count, not the
        requested one, because the boundary repair in
        :meth:`_minimal_history_start` can move it either way, and a kept
        request adds one. Both halves read :meth:`apply_minimal_history`, so
        the number a host sees in
        ``messages_to_keep`` and the cut it is being asked to approve can
        never disagree — the same reason :meth:`prepare_microcompact` wraps
        the index set its transform rewrites.
        """
        return PreparedMinimalHistory(
            keep_tail=len(self.apply_minimal_history(messages, keep_tail=keep_tail)),
        )

    def apply_minimal_history(
        self,
        messages: List[Dict[str, Any]],
        *,
        keep_tail: int = 2,
    ) -> List[Dict[str, Any]]:
        """The overflow ladder's last rung: cut history back to a short tail.

        It is not simply the newest ``keep_tail`` messages in either
        direction — the boundary repair below can shed more than was asked
        for, or step back and keep more.

        One line, and it lived inline in the runner. It belongs here because
        rewriting history is this class's job and the coordinator's explicit
        non-job — and because the ladder's most destructive step deserves a
        named, unit-testable seam rather than a slice buried in an
        exception handler.

        The boundary itself, and why it is not simply ``keep_tail`` messages
        from the end, is :meth:`_minimal_history_start`.

        This rung keeps no summary, so without the turn's request the model
        would have no record of its task (:meth:`_request_to_keep`). A window
        that is empty on purpose (``keep_tail == 0``) stays empty.
        """
        start = self._minimal_history_start(messages, keep_tail)
        window = messages[start:]
        if not window:
            return window
        kept = self._request_to_keep(messages[:start], window)
        return [kept] + window if kept else window

    def _validate_host_summary(
        self,
        summary: Any,
        max_summary_tokens: int,
    ) -> Optional[str]:
        """Return the name of the first failed check, or ``None`` if valid.

        Four shapes are rejected. The last is the least obvious: a host
        summary containing ``SUMMARY_END_MARKER`` would break the *next*
        compaction's carry-stripping, so the damage would surface one
        compaction later, attributed to the wrong place.
        """
        if not isinstance(summary, str):
            return "not_a_string"
        if not summary.strip():
            return "empty"
        if self.SUMMARY_END_MARKER in summary:
            return "contains_end_marker"
        if self.count_tokens_in_text(summary) > max_summary_tokens:
            return "over_budget"
        return None

    def _run_compaction(
        self,
        messages: List[Dict[str, Any]],
        *,
        is_auto: bool,
        reason: str,
        decide=None,
        cancellation_token: Optional[CancellationToken] = None,
        on_summarize: Optional[Callable[[], None]] = None,
    ) -> CompactionOutcome:
        """prepare -> decide -> summarize -> commit, and the failure counter.

        Handles ``kind == "full"`` only. Microcompaction and
        ``minimal_history`` do not come through here because they have
        nothing to share with it: neither calls a summarizer, writes a summary,
        or touches the breaker counter. Forcing them through would make every
        field optional and buy no reuse.

        ``trigger`` and ``kind`` are not parameters because they are not
        inputs: ``trigger`` is exactly ``is_auto`` in another encoding, and
        ``kind`` is constantly ``full`` here. ``is_auto`` stays in the
        signature rather than being replaced by ``trigger`` because
        :meth:`compress_messages`'s signature is pinned and both callers
        share this layer.

        All three counting points live here — increment on a structural
        failure, increment on an empty summary, reset on success. They cannot
        live in ``commit``, which never runs when summarization returns
        nothing, and they cannot live in the coordinator, which
        :meth:`compress_messages` does not have.

        Never returns ``skipped`` for an open breaker or a suppression latch:
        both are decided above and never reach here. The only ``skipped``s it
        can produce are ``history_too_short``, ``nothing_to_shed`` and
        ``too_little_to_shed``.

        ``cancellation_token`` is the turn's, when there is one. It reaches
        the summarizer's retry waits, and it is read twice here — before the
        summarizer is called, and again **before** the empty-summary failure
        count and the commit. A cancelled turn raises ``AgentCancelledError``
        (the turn's own cancel, which ``run_turn`` already reports): history
        is not rewritten, and the breaker is not charged. Without the second
        read a cancel that interrupted a retry wait came back as an empty
        summary, which counts as a summarizer failure — three cancelled turns
        would have paused automatic compaction. Manual ``/compact`` runs
        outside a turn and passes none.

        ``on_summarize`` is called just before the built-in summarizer, the
        slow step, and only then: not when prepare rejects, the host cancels
        or the host's own summary is taken. Every outcome after that point
        settles, so a caller announcing a start there always sees an end
        (#491). A plain callable, so this class still holds no coordinator.
        """
        trigger = "auto" if is_auto else "manual"
        kind = "full"

        prep = self.prepare_compaction(
            messages, trigger=trigger, kind=kind, reason=reason,
        )
        if isinstance(prep, PrepareRejected):
            if prep.counts_as_failure:
                # Manual ``/compact`` is deliberately exempt: it is user-driven
                # and does not loop, so there is no runaway to arrest — and the
                # breaker it would trip disables *automatic* compaction for the
                # rest of the session with no reset path.
                if is_auto:
                    self._consecutive_compact_failures += 1
                    self.last_compaction_failure = prep.detail
                    tally = f" ({self._consecutive_compact_failures} consecutive failures)"
                else:
                    # The manual path does not increment, so reporting the
                    # counter here would attribute the auto path's tally —
                    # usually 0 — to this failure.
                    tally = ""
                if prep.detail == "no_safe_split":
                    why = (
                        "Compaction found no safe split point — history has no "
                        "non-tool boundary in the summarizable range"
                    )
                else:
                    why = (
                        "Compaction could not assemble a summarization "
                        f"transcript ({prep.detail})"
                    )
                try:
                    self.llm_client.logger.warning(f"{why}; skipping{tally}")
                except Exception:
                    pass
            return CompactionOutcome(
                status=prep.status,
                trigger=trigger,
                kind=kind,
                reason=reason,
                messages=messages,
                pre_tokens=None,
                post_tokens=None,
                detail=prep.detail,
            )

        # ``decision_reason`` starts unset and is assigned **only** once
        # ``decide`` has actually been called and returned a usable decision.
        # The two branches above return before the decision step exists at
        # all, and ``decide`` may legitimately be ``None`` (the legacy
        # wrapper passes exactly that) — so there is no ``decision.reason`` to
        # read on either path, and no exception has to be carved out of the
        # composition rule below.
        decision_reason: Optional[str] = None
        internal_reason: Optional[str] = None
        summary: Optional[str] = None

        if decide is not None:
            max_summary_tokens = self._summary_body_allowance() // 2
            ctx = CompactionDecisionContext(
                trigger=trigger,
                kind=kind,
                reason=reason,
                pre_tokens=prep.pre_tokens,
                messages_to_summarize=len(prep.to_summarize),
                messages_to_keep=len(prep.to_keep),
                recently_read_files=tuple(prep.recently_read),
                summary_input_budget=self._summary_input_budget(reason),
                max_summary_tokens=max_summary_tokens,
                can_provide_summary=True,
                tool_results_to_clip=None,
            )
            decision = decide(ctx)
            decision_reason = decision.reason
            if decision.action == "cancel":
                # No internal reason of its own: running the decision's own
                # reason through the composition rule as well would render it
                # twice.
                return CompactionOutcome(
                    status="cancelled",
                    trigger=trigger,
                    kind=kind,
                    reason=reason,
                    messages=messages,
                    pre_tokens=prep.pre_tokens,
                    post_tokens=None,
                    detail=_compose_detail(None, decision_reason),
                )
            if decision.action == "provide_summary":
                failed_check = self._validate_host_summary(
                    decision.summary, max_summary_tokens,
                )
                if failed_check is None:
                    summary = decision.summary
                else:
                    # Rejecting host text is **not** a terminal state: fall
                    # through to the built-in summarizer as if the host had
                    # said ``allow``. So a bad controller costs one extra
                    # summarization and can never disable auto-compaction in
                    # three calls — what the breaker counts is always the
                    # built-in summarizer's failure.
                    internal_reason = f"host_summary_rejected:{failed_check}"
                    try:
                        self.llm_client.logger.warning(
                            "Host-provided compaction summary rejected "
                            f"({failed_check}); falling back to the built-in summarizer"
                        )
                    except Exception:
                        pass

        # Of this call only: ``last_summary_truncated`` outlives a compaction,
        # and a host's summary must not inherit it.
        truncated = False
        if summary is None:
            if cancellation_token is not None:
                cancellation_token.check()
            if on_summarize is not None:
                on_summarize()
            summary = self._summarize_formatted(
                prep.summary_input, cancellation_token=cancellation_token,
                accept_truncated=(reason == "api_overflow"),
            )
            truncated = self.last_summary_truncated

        # Ahead of both the failure count and the commit, on either summary
        # source: the turn this compaction belongs to has been cancelled, so
        # neither a summary nor its absence is the outcome to record.
        if cancellation_token is not None:
            cancellation_token.check()

        if not summary:
            _why = "summary_truncated" if truncated else "summary_empty"
            internal_reason = (
                f"{internal_reason}+{_why}" if internal_reason else _why
            )
            # Same exemption the structural failure above has, and for the
            # same reason: a user-driven compaction does not loop, so there
            # is no runaway to arrest — and the breaker it would trip pauses
            # *automatic* compaction, which is not the thing that just
            # failed. This increment used to be unconditional, which is how
            # three manual retries could disable auto-compaction.
            if is_auto:
                self._consecutive_compact_failures += 1
                self.last_compaction_failure = internal_reason
            return CompactionOutcome(
                status="failed",
                trigger=trigger,
                kind=kind,
                reason=reason,
                messages=messages,
                pre_tokens=prep.pre_tokens,
                post_tokens=None,
                detail=_compose_detail(internal_reason, decision_reason),
            )

        result = self.commit_compaction(prep, summary, truncated=truncated)
        self.reset_compaction_circuit()  # a success closes the breaker
        return CompactionOutcome(
            status="success",
            trigger=trigger,
            kind=kind,
            reason=reason,
            messages=result,
            pre_tokens=prep.pre_tokens,
            # Written by ``commit_compaction`` a moment ago. Read back rather
            # than re-estimated: a second ``estimate_tokens`` over the whole
            # result is the one cost this plan promises not to add.
            post_tokens=(self._last_compact_stats or {}).get("post_compact_tokens"),
            detail=_compose_detail(internal_reason, decision_reason),
        )

    # -----------------------------------------------------------------------
    # Recently read file extraction
    # -----------------------------------------------------------------------

    def _extract_recently_read_files(self, messages: List[Dict[str, Any]]) -> List[str]:
        """The last 10 paths read in the given messages, latest access last.

        Paths an earlier compaction listed count as older reads, so a second
        compaction does not lose them. They come only from that compaction's
        own system message: a list in a user message or in a summary is text.
        """
        paths: Dict[str, None] = {}

        def add(path: Any) -> None:
            # A line break would forge or break an entry of the hint's list.
            if (
                isinstance(path, str) and path.strip()
                and "\n" not in path and "\r" not in path
            ):
                paths.pop(path, None)
                paths[path] = None

        for msg in messages:
            if _is_compaction_scaffolding(msg):
                if msg["content"].startswith(_FILE_HINT_HEAD):
                    for line in msg["content"].split("\n"):
                        if line.startswith("  - "):
                            add(line[4:])
                continue
            if msg.get("role") != "assistant":
                continue
            tool_calls = msg.get("tool_calls", [])
            if not tool_calls:
                continue
            for tc in tool_calls:
                # Handle both dict (serialized) and object forms
                if isinstance(tc, dict):
                    func = tc.get("function", {})
                    name = func.get("name", "")
                    raw_args = func.get("arguments", "{}")
                else:
                    func = getattr(tc, "function", None)
                    name = getattr(func, "name", "") if func else ""
                    raw_args = getattr(func, "arguments", "{}") if func else "{}"

                if name != "read_file":
                    continue
                try:
                    args = json.loads(raw_args) if isinstance(raw_args, str) else raw_args
                    add(args.get("path") or args.get("file_path", ""))
                except Exception:
                    pass

        return list(paths)[-10:]

    # -----------------------------------------------------------------------
    # Structured 9-section summarization
    # -----------------------------------------------------------------------

    # Per-entry ceilings for the summary transcript, in characters.
    #
    # These used to be 200 (tool results) / 500 (messages), with a 1000-char
    # carve-out for a ``_HIGH_FIDELITY_TOOLS`` name list. Measured against the
    # saved sessions in ``.agentao/sessions``: **12% of tool-result content
    # survived**, while the summary prompt below demands error messages
    # "verbatim" and calls Files/Errors "the most important" sections. The
    # prompt was asking for what the input pipeline had already deleted.
    #
    # The name-based carve-out was worse than useless. ``write_file`` and
    # ``replace`` return ``f"Successfully {action} {path}"`` /
    # ``f"Replaced {n} occurrence(s) in {path}"`` (``tools/file_ops.py:260,394``)
    # — confirmation strings bounded by a path length, measured median 114
    # chars. The 1000-char budget was structurally unreachable, and the file
    # content it was meant to preserve lives in the *call arguments*, which
    # ``_format_tool_calls`` now renders. So the tier is gone, replaced by one
    # keyed on content: a result carrying a failure is what the prompt actually
    # wants quoted, and failures are cheap — 23 of 167 measured results, 3% of
    # the bytes.
    #
    # 2_000 since 0.6.0. At 1_000, an instruction file or a report of 1,300 to
    # 2,000 characters lost its end in every summary.
    _TOOL_RESULT_TRUNCATION = 2_000
    # Strictly above ``MICROCOMPACT_TOOL_LIMIT`` plus the notice line
    # microcompaction leaves behind (~3_050 chars worst case), and that margin
    # is the point, not slack. ``compress_messages`` microcompacts the whole
    # list *before* this runs, so at 3_000 the two head+tail clips used the
    # identical limit and the identical ratio: the second cut landed exactly on
    # the first one's ``[… 200,000 chars omitted by microcompact …]`` notice and
    # replaced it with a claim of 45. The summarizer was told a result lost 45
    # characters when it had lost two hundred thousand — and the summary is what
    # *permanently* replaces the history. Keeping this above the microcompact
    # limit makes an already-clipped result pass through untouched.
    _ERROR_RESULT_TRUNCATION = 4_000
    _MESSAGE_TRUNCATION = 2_000

    # Total ceiling on the assembled transcript, as a fraction of the context
    # window. Raising the per-entry caps without this would be trading one
    # defect for another: nothing bounded the transcript before, so a
    # tool-dense window could overflow the summarization call itself — and a
    # failed summarization increments the circuit breaker, turning a fidelity
    # improvement into a compaction outage. Budget is spent newest-first, so
    # what a long window loses is its oldest end rather than the tail of every
    # single message.
    #
    # Half of the window, up to a fixed cap: at a tenth, a 40K window gave the
    # summarizer 4,000 tokens of a 32,000-token history. The first messages go
    # first, and those are often the instructions the work follows. The cap
    # limits the cost on a large window. A window whose tenth is above the cap
    # keeps the tenth. See :meth:`_summary_input_budget`.
    _SUMMARY_INPUT_BUDGET_RATIO = 0.50
    _SUMMARY_INPUT_BUDGET_CAP = 32_000  # tokens
    # The allowance for text that goes into history *after* a compaction: the
    # kept request, and half of it for a host's summary. It does not grow with
    # the budget above, or a compaction would leave more history behind.
    _SUMMARY_BODY_RATIO = 0.10
    _SUMMARY_INPUT_BUDGET_FLOOR = 2_000  # tokens
    # Who made the cut. Without it, the summary records the cut as a limit of
    # the tool, and the model reads the same file again in small parts.
    _SUMMARY_CLIP_NOTE = "omitted from this copy for the summary; the tool returned them"
    _TOKEN_CLIP_PASSES = 8

    # A tool result is "high value" when it reports a failure — that is the
    # text ``## 4. Errors and Fixes`` asks to be quoted verbatim.
    #
    # Anchored on *diagnostic shapes* (a traceback header, an exception line at
    # column 0, a non-zero exit, a runner's FAILED/ERROR column) rather than on
    # bare words. A bare-word scan is not the cheap over-approximation it looks
    # like: over-tiering does not cost "a few hundred characters", it costs a
    # 2x share of the transcript budget below, and that budget is spent
    # newest-first — so every mis-tiered success evicts *older* messages
    # wholesale. Measured on this repo, ``traceback|exception|\berror\b|…``
    # matched **169 of 272** source files, i.e. two thirds of ordinary
    # ``read_file`` results (and ``read_file`` is 173KB of the 239KB of tool
    # output measured in the sessions that motivated this change). The shapes
    # below match 9 of 272 while still hitting every one of: python traceback,
    # pytest FAILED/E-lines, ``command not found``, non-zero exit, permission
    # denied, ``No such file or directory``, git ``fatal:``, npm ``ERR!``,
    # ruff/mypy ``Found N error(s)``, ``Connection refused``, go ``exit status``.
    #
    # ``(?i:…)`` scopes case-insensitivity to the literals that need it; the
    # column-0 anchors must stay case-sensitive or every ``    error: ...``
    # docstring line and ``ERROR = "error"`` enum member matches again.
    _FAILURE_MARKERS = re.compile(
        r"Traceback \(most recent call last\)"
        r"|^[A-Za-z_][\w.]*(?:Error|Exception)\s*:"
        r"|^(?i:error|fatal|panic|abort)\s*:"
        r"|^(?:FAILED|ERROR|FAIL|E) "
        r"|ERR!"
        r"|(?i:\bexit (?:code|status) [1-9])"
        r"|(?i:\b(?:permission|access) denied\b)"
        r"|(?i:\bcommand not found\b)"
        r"|(?i:\bno such file or directory\b)"
        r"|(?i:\bconnection (?:refused|reset)\b)"
        r"|(?i:\b\d+ (?:failed|errors?)\b)",
        re.MULTILINE,
    )

    # Tool *invocations* get their own budget, separate from tool results.
    # A result says what came back; only the call says which file was read or
    # which command ran — and the summary prompt asks for exactly that
    # ("Every file examined, created, or modified"). Kept deliberately modest:
    # the per-message worst case is _MAX_TOOL_CALLS_RENDERED × ~300 chars.
    _TOOL_CALL_VALUE_TRUNCATION = 200   # per argument value
    _TOOL_CALL_ARGS_TRUNCATION = 300    # per call, after joining values
    _MAX_TOOL_CALLS_RENDERED = 8        # per assistant message

    _SUMMARIZE_SYSTEM_PROMPT = (
        "You are a conversation summarization assistant. Your task is to produce a "
        "detailed, structured summary of the conversation history provided below.\n\n"
        "CRITICAL: Do NOT call any tools. Respond with plain text only.\n\n"
        "Step 1 — write your private analysis inside <analysis> tags: walk through "
        "every message chronologically, identify all user requests, decisions made, "
        "files touched, code snippets, error messages, and the precise state of work "
        "at the end of the conversation.\n\n"
        "Step 2 — write the final summary inside <summary> tags with EXACTLY these "
        "9 sections (use the ## headings verbatim):\n\n"
        "## 1. Primary Request and Intent\n"
        "Every explicit goal, requirement, or task the user stated.\n\n"
        "## 2. Key Technical Concepts\n"
        "Frameworks, libraries, languages, APIs, patterns used or discussed.\n\n"
        "## 3. Files and Code Sections\n"
        "Every file examined, created, or modified. For each: filename, what changed, "
        "and key code snippets (function names, class names, important lines). "
        "Be thorough — this section is critical for seamless continuation.\n\n"
        "## 4. Errors and Fixes\n"
        "Every error encountered and how it was resolved. Quote error messages verbatim.\n\n"
        "## 5. Problem Solving\n"
        "Approaches tried, decisions made, and why. Both solved and unresolved issues.\n\n"
        "## 6. User Messages\n"
        "All non-trivial user messages (quote short ones exactly; paraphrase long ones).\n\n"
        "## 7. Pending Tasks\n"
        "Work explicitly requested but not yet completed.\n\n"
        "## 8. Current Work\n"
        "The precise state of work at the moment this summary was created: what was "
        "being done, which file, which function, which step. Be as specific as possible.\n\n"
        "## 9. Next Step\n"
        "The single most logical next action, directly aligned with the user's latest request.\n\n"
        "Sections 3, 4, and 8 are the most important — prioritize completeness there.\n\n"
        "If the input begins with a <previous-summary> block, it is the summary "
        "of everything before this transcript. Produce an UPDATED summary that "
        "supersedes it: carry forward everything from it that is still true, "
        "fold in what the transcript adds or changes, and drop nothing that is "
        "still relevant. The previous summary is the only record of that "
        "earlier history — anything you omit is gone.\n\n"
        "The transcript is a shortened copy of the conversation. A notice such as "
        "[… 1,200 chars omitted from this copy for the summary …] or "
        "[… 12 earlier message(s) omitted …] shows where text was removed to make "
        "this copy smaller. The assistant received the full text. Do not record "
        "such a cut as a tool limit or as an incomplete read. If the next step "
        "needs the missing text, name the file to read again."
    )

    def _summarize_messages(self, messages: List[Dict[str, Any]]) -> str:
        """Call LLM to produce a structured 9-section summary.

        Uses an <analysis> thinking block (stripped from output) followed by
        a <summary> block for the final result.

        Takes a raw message window and does its own formatting. The compaction
        path no longer comes through here — it
        assembles the input in ``prepare_compaction`` (so the host control
        plane can see exactly what the model will) and calls
        :meth:`_summarize_formatted` directly. Kept for callers that hold
        messages rather than a formatted transcript.

        Returns:
            Formatted summary text, or empty string on failure.
        """
        return self._summarize_formatted(self._format_for_summary(messages))

    def _summarize_formatted(
        self,
        formatted: str,
        *,
        cancellation_token: Optional[CancellationToken] = None,
        accept_truncated: bool = False,
    ) -> str:
        """The LLM half of summarization, over an already-assembled transcript.

        ``cancellation_token`` is handed to ``chat()`` so its retry backoff —
        up to a minute per wait — ends when the turn is cancelled.

        ``accept_truncated`` keeps a summary cut off at the token limit
        instead of refusing it. API overflow passes it: the last rung,
        ``minimal_history``, keeps no summary at all, so a partial one still
        loses less. It must hold summary text: an unfinished ``<analysis>``
        alone is refused there too.

        A response with tool calls is refused even when it also has text. The
        model was continuing the work, not summarizing it.

        Returns:
            Formatted summary text, or empty string on failure.
        """
        # Per-call, so the flag describes *this* summarization and not one
        # from an earlier compaction. ``run_turn`` additionally clears it per
        # turn, for the case where a compaction returns without ever reaching
        # this method.
        self.last_summary_finish_reason_missing = False
        self.last_summary_truncated = False
        try:
            recall_messages = [
                {"role": "system", "content": self._SUMMARIZE_SYSTEM_PROMPT},
                {"role": "user", "content": f"Summarize this conversation:\n\n{formatted}"},
            ]
            response = self.llm_client.chat(
                messages=recall_messages, tools=None,
                cancellation_token=cancellation_token,
            )
            # Same two-producer test the chat loop applies (see
            # ``runtime/chat_loop/_runner.py``): a falsy finish_reason, or a
            # streamed response whose provider never sent one.
            _fr = getattr(response.choices[0], "finish_reason", None)
            if not _fr or not getattr(response, "finish_reason_reported", True):
                self.last_summary_finish_reason_missing = True
            # A list or tuple, not mere truth: a stand-in client answers any
            # attribute.
            message = response.choices[0].message
            calls = getattr(message, "tool_calls", None)
            if isinstance(calls, (list, tuple)) and calls:
                try:
                    self.llm_client.logger.warning(
                        "Summarization refused: the model called a tool"
                    )
                except Exception:
                    pass
                return ""
            summary = self._format_summary(message.content or "")
            # A summary cut off at the token limit is refused, not committed:
            # it replaces history for good, so a half-written one loses
            # everything after the cut. Refused through the
            # empty-summary failure path, which history and the breaker
            # already handle. API overflow keeps it (``accept_truncated``).
            if isinstance(_fr, str) and _fr.strip().lower() in _LENGTH_FINISH_REASONS:
                self.last_summary_truncated = True
                if not accept_truncated or not summary:
                    try:
                        self.llm_client.logger.warning(
                            f"Summarization refused: output cut off at the token limit "
                            f"(finish_reason={_fr!r})"
                        )
                    except Exception:
                        pass
                    return ""
                try:
                    self.llm_client.logger.warning(
                        f"Summarization cut off at the token limit "
                        f"(finish_reason={_fr!r}); kept on the API-overflow path, "
                        f"where the next rung keeps no summary at all"
                    )
                except Exception:
                    pass
            return summary
        except Exception as e:
            try:
                self.llm_client.logger.warning(f"Summarization failed: {e}")
            except Exception:
                pass
            return ""

    @staticmethod
    def _format_summary(raw: str) -> str:
        """The summary body of a response, or an empty string if it has none.

        The body can quote these tags, as a summary of work on this code does.
        So finished analysis goes first, for a ``<summary>`` it mentions is not
        the start of the body, and the body runs to the **last** closing tag, or
        to the end when the output was cut off.

        An analysis that never closed, or a summary written without the tags, can
        mention ``<summary>`` too. So the tag starts the body only where it opens
        a line, or where the response ends with the closing tag. Any other
        mention is a quotation: a plain summary keeps the text before it, and an
        unfinished analysis is no summary. Only a leading ``<analysis>`` counts,
        for in plain prose that tag is a quotation as well.
        """
        raw = re.sub(r"<analysis>.*?</analysis>", "", raw, flags=re.DOTALL).strip()
        start = re.search(r"^[ \t]*<summary>", raw, re.MULTILINE)
        if start is None:
            if raw.startswith("<analysis>"):
                return ""
            if raw.endswith("</summary>"):
                start = re.search(r"<summary>", raw)
        if start is None:
            return raw
        body = raw[start.end():]
        head, closed, _ = body.rpartition("</summary>")
        return (head if closed else body).strip()

    def _format_for_summary(
        self, messages: List[Dict[str, Any]], *, reason: Optional[str] = None,
    ) -> str:
        """Format messages as readable text for the summarization prompt.

        Each message renders to a *block* of lines (content and/or tool-call
        lines); ``_join_within_budget`` then decides how many blocks fit.
        """
        from .skills.provenance import is_skill_state_message, skill_state_head

        blocks: List[List[str]] = []
        carry_text: Optional[str] = None
        origin_index: Optional[int] = None
        for msg in messages:
            role = msg.get("role", "unknown")
            content = msg.get("content", "")
            is_carry = False
            if isinstance(content, list):
                content = " ".join(
                    b.get("text", "")
                    for b in content
                    if isinstance(b, dict) and b.get("type") == "text"
                )
            if role == "user" and isinstance(content, str):
                # The note speaks to the working model, not to the summarizer.
                content = strip_kept_note(content)
            if (
                isinstance(content, str)
                and content.startswith("[Conversation Summary]")
                and self.SUMMARY_END_MARKER in content
            ):
                # Strip a prior summary's end-marker + framing note on rehydration
                # so it doesn't accumulate when an old summary is re-summarized.
                # Anchored on the summary prefix so an unrelated message that merely
                # contains the marker substring is never truncated.
                # The last one: the framing comes after the body, and the body
                # can quote the marker.
                content = content.rsplit(self.SUMMARY_END_MARKER, 1)[0].rstrip()
                is_carry = True
            if is_skill_state_message(msg):
                # Only the first line (``Skill loaded: "<name>"``): the runtime
                # appends an active skill's body again after the compaction
                # (#552), and a body restated in the summary would outlive a
                # later deactivation, which finds no message to retract.
                content = skill_state_head(content)
            if role == "tool":
                tool_name = msg.get("name", "")
                blocks.append([
                    f"[Tool Result - {tool_name}]: {self._clip_tool_result(str(content))}"
                ])
                continue  # tool messages never carry tool_calls
            block = []
            if content:
                # A carry block is rendered out of band below; only its
                # presence matters here.
                text = str(content)[: self._MESSAGE_TRUNCATION]
                block.append(f"[{role.upper()}]: {text}")
            # An assistant turn that only called tools has ``content == ""``
            # (``chat_loop/_runner.py`` stores ``content or ""``), so the branch
            # above skips it entirely. Render the calls separately — otherwise
            # the transcript shows results with no invocation and the summary
            # cannot name the file that was read or the command that failed.
            block.extend(self._format_tool_calls(msg.get("tool_calls")))
            if is_carry and block:
                # Newest wins: summary N was itself produced from a window
                # containing summary N-1, so it already subsumes it. Held out
                # of ``blocks`` entirely — it is not a message competing for
                # eviction, it is the accumulated history everything else is
                # an update to.
                carry_text = str(content)
                continue
            blocks.append(block)
            if role == "user" and block and not is_skill_state_message(msg):
                # The most recent user message in the summarized window is the
                # request whose work may straddle the cut point. Remembered so
                # it can be reserved below. A ``Skill loaded`` note is a
                # skill's body, not a request (#552).
                origin_index = len(blocks) - 1

        total = self._summary_input_budget(reason)
        carry_section, carry_cost = self._render_carry_summary(carry_text, total // 2)
        live_budget = total - carry_cost

        # The originating request gets a reserve, but **never a hole**. The
        # transcript's survivors must stay a contiguous suffix — a gap hands
        # the summarizer a history that omits a step without saying where — so
        # protecting an index in place is not available. Instead: spend
        # normally, and only if the request did not survive does it come back
        # as its own labelled section, with the live budget reduced by exactly
        # what that section costs.
        # A memo, filled in on demand — deliberately **not** precomputed. The
        # join spends newest-first and stops at the first block that does not
        # fit, so on a long history it never looks at most of the list;
        # costing every block up front to save the rare second allocation
        # would encode hundreds of blocks the first pass alone would have
        # skipped, turning a fix for the uncommon path into a regression on
        # the common one. Shared across both calls, so the second re-encodes
        # nothing it has already seen.
        costs: Dict[int, int] = {}
        live, kept = self._join_within_budget(
            blocks, budget=live_budget, total=total, costs=costs,
        )
        origin_section = ""
        if origin_index is not None and origin_index not in kept and blocks[origin_index]:
            origin_section, origin_cost = self._render_origin_request(
                blocks[origin_index], live_budget // 4,
            )
            if origin_cost:
                live, _ = self._join_within_budget(
                    blocks, budget=live_budget - origin_cost, total=total,
                    costs=costs,
                )
        return carry_section + origin_section + live

    def _render_origin_request(self, block: List[str], budget: int) -> "tuple":
        """Render the originating user request as its own labelled section.

        A cut landing mid-turn gives no *guarantee* the request that started
        the work survives to the summarizer: it is in the window, but nothing
        reserved budget for it, so a long tail of tool traffic could evict the
        one sentence saying what the work was for.

        This serves the summary only. Reserving *input* budget does not make
        the summarizing model write the request into its *output*, so the
        working model gets the request from :meth:`_request_to_keep`, which
        splices it into the result without going through the summarizer.
        """
        text = self._clip_to_token_budget("\n".join(block), max(1, budget))
        section = f"<originating-request>\n{text}\n</originating-request>\n\n"
        return section, self.count_tokens_in_text(section)

    def _render_carry_summary(
        self, text: Optional[str], budget: int,
    ) -> "tuple":
        """Render a prior summary as its own ``<previous-summary>`` section.

        Out of band, and that is the point. A rehydrated summary used to be
        fed back as a block **inside the newest-first allocator**, where it is
        by construction the oldest block in the window — so plain backwards
        spending dropped it first and every compaction after the first
        amputated the entire accumulated history. Three local patches fixed
        that (charge it first, never evict it, clip it to half the budget).
        Taking it out of the pool makes the same guarantee structural instead:
        there is no eviction to be exempt from.

        The ceiling is **not** optional and is restated here rather than
        inherited: this text comes back as context in front of the live
        transcript, and past half the budget it starves the messages it exists
        to give context to. Under it the summary stays whole. Past it both ends
        stay, half each: a summary opens with the user's request and closes
        with the pending work and the next step. Returns ``(section, cost)`` where the cost covers
        the rendered section including its tags, so the caller's
        ``carry + live <= budget`` arithmetic is about what is actually sent.
        """
        if not text:
            return "", 0
        frame = "<previous-summary>\n{}\n</previous-summary>\n\n"
        clipped = self._clip_ends_to_token_budget(
            text,
            # One more for rounding: the two parts are counted apart here and
            # together below.
            max(1, budget - self.count_tokens_in_text(frame) - 1),
            head_ratio=0.5,
        )
        section = frame.replace("{}", clipped)
        return section, self.count_tokens_in_text(section)

    def _clip_ends_to_token_budget(
        self, text: str, budget: int, *, head_ratio: Optional[float] = None,
    ) -> str:
        """Keep both ends of ``text`` within ``budget`` tokens and state the gap.

        The cut is proportional, and the ends it keeps can cost more per
        character than the middle it drops, so one pass can miss the budget.
        Later passes cut a tenth more: with dense ends the proportional cut
        alone only creeps towards the budget.
        """
        limit, clipped = len(text), text
        cost = self.count_tokens_in_text(text)
        for attempt in range(self._TOKEN_CLIP_PASSES):
            if cost <= budget:
                break
            # From the whole text each time, so the notice counts what is
            # missing from it and not an earlier pass's notice as well.
            limit = limit * budget // cost
            if attempt:
                limit = limit * 9 // 10
            limit = max(1, limit)
            clipped = self._head_tail_clip(text, limit, head_ratio=head_ratio)
            cost = self.count_tokens_in_text(clipped)
        return clipped

    def _clip_to_token_budget(self, text: str, budget: int) -> str:
        """Clip ``text`` so it costs at most ``budget`` tokens.

        Proportional, not a character constant: a flat char cap under-counts
        CJK more than fivefold, on exactly the histories most likely to be
        long.
        """
        reserve = max(1, budget)
        cost = self.count_tokens_in_text(text)
        if cost <= reserve:
            return text
        return text[: max(1, len(text) * reserve // cost)]

    @classmethod
    def _clip_tool_result(cls, text: str) -> str:
        """Clip one tool result, giving failures a larger head+tail window.

        Two things the flat head-truncation got wrong. A failing command's
        diagnostic is at the *end* of its output — the traceback, the non-zero
        exit, the assertion — which is why microcompaction already keeps a tail
        (``MICROCOMPACT_HEAD_RATIO``). Truncating a failure from the head alone
        would satisfy the larger budget while still dropping the exact text
        ``## 4. Errors and Fixes`` asks to be quoted verbatim, so the failure
        tier keeps both ends and marks the gap.

        And the marker scan runs over the *whole* string for the same reason:
        scanning only the first N characters would miss every command that runs
        fine and then fails, which is most of them.

        Both tiers mark the cut. An unmarked clip is the failure mode
        :meth:`_clip_args` already documents one layer down: the summarizer
        cannot tell a clipped result from a complete one, so it quotes the
        amputated path or command as if it were the whole thing.

        The notice also says that the cut is only in this copy. Not on a result
        that an earlier clip already shortened: its count includes text that
        the model may not have.
        """
        if len(text) <= cls._TOOL_RESULT_TRUNCATION:
            return text
        note = "omitted" if cls._prior_omissions(text) else cls._SUMMARY_CLIP_NOTE
        if not cls._FAILURE_MARKERS.search(text):
            # Head-only: a success's useful part is its opening, and the two
            # disjoint fragments a head+tail split leaves read worse here.
            #
            # The count carries any earlier clip's forward. This is the second
            # cut by construction — full compression microcompacts the kept
            # window first, and the live 55% pass has usually already run — so
            # reporting only this slice would tell the summarizer a result lost
            # 2,000 characters when it lost 199,065.
            kept = text[: cls._TOOL_RESULT_TRUNCATION]
            omitted = (
                len(text) - cls._TOOL_RESULT_TRUNCATION
                + cls._prior_omissions(text)
                - cls._prior_omissions(kept)
            )
            return kept + f"\n[… {omitted:,} chars {note} …]"
        return cls._head_tail_clip(text, cls._ERROR_RESULT_TRUNCATION, note=note)

    def _summary_body_allowance(self) -> int:
        """Token ceiling for text a compaction puts back into history."""
        return max(
            self._SUMMARY_INPUT_BUDGET_FLOOR,
            int(self.effective_max_tokens * self._SUMMARY_BODY_RATIO),
        )

    def _summary_input_budget(self, reason: Optional[str] = None) -> int:
        """Token ceiling for the assembled summary transcript.

        Never below :meth:`_summary_body_allowance`, and equal to it on
        ``api_overflow``. There the provider refused a request for its length,
        so its window can be smaller than the one configured, and a transcript
        of half the configured window could be refused as well.
        """
        allowance = self._summary_body_allowance()
        if reason == "api_overflow":
            return allowance
        return max(allowance, min(
            self._SUMMARY_INPUT_BUDGET_CAP,
            int(self.effective_max_tokens * self._SUMMARY_INPUT_BUDGET_RATIO),
        ))

    def _block_cost(self, block: List[str]) -> int:
        """Estimated token cost of one rendered message block.

        Goes through :meth:`count_tokens_in_text`, not ``_heuristic_token_count``
        directly, so the budget is denominated in the *same* unit as the
        ``max_tokens`` it is a fraction of — tiktoken where the model family is
        known, and the CJK-aware heuristic (non-ASCII 1.0–1.3 tok/char by
        model family, vs ASCII's 0.25) where it is not. Either way this must not be a
        character budget: that would under-count Chinese more than fivefold, on
        the very histories most likely to be long.
        """
        return self.count_tokens_in_text("\n".join(block))

    def _join_within_budget(
        self,
        blocks: List[List[str]],
        *,
        budget: Optional[int] = None,
        total: Optional[int] = None,
        costs: Optional[Dict[int, int]] = None,
    ) -> "tuple":
        """Join per-message blocks newest-first until the token budget runs out.

        Spending from the newest end means an over-long window loses its oldest
        messages whole, rather than losing the tail of every message — the
        recent end is both the more relevant half and the half the kept-verbatim
        window no longer covers. Because allocation runs strictly backwards, the
        survivors are a contiguous suffix, so the transcript stays chronological
        with one elision marker at the seam.

        ``budget`` is what is left after the caller has charged anything it
        renders out of band; ``total`` is only for the elision message, so the
        reader sees the whole budget rather than the remainder. ``costs`` is
        an optional ``{index: token cost}`` memo, **filled in here as blocks
        are costed** rather than supplied precomputed, so a caller that
        allocates twice over the same blocks does not encode them twice and a
        caller that allocates once pays for nothing it did not look at.

        Returns ``(text, kept_indices)`` — the caller needs to know what
        survived to decide whether anything has to be restated out of band.
        """
        if total is None:
            total = self._summary_input_budget()
        if budget is None:
            budget = total
        indexed = [(i, b) for i, b in enumerate(blocks) if b]
        keep: set = set()
        kept_recent = 0
        for i, block in reversed(indexed):
            if costs is None:
                cost = self._block_cost(block)
            else:
                cost = costs.get(i)
                if cost is None:
                    cost = costs[i] = self._block_cost(block)
            if cost > budget and kept_recent:
                # Stop at the first block that does not fit — do not skip it
                # and keep spending on older ones. Skipping would punch a hole
                # in the middle of the transcript, handing the summarizer a
                # history that omits a step without saying where; the whole
                # point of spending backwards is that the survivors form a
                # contiguous suffix. (``kept_recent`` keeps the newest block
                # unconditionally: a transcript of nothing but an elision
                # marker summarizes to nothing, which counts as a compaction
                # failure and increments the circuit breaker.)
                break
            budget -= cost
            keep.add(i)
            kept_recent += 1
        dropped = len(indexed) - len(keep)
        # One marker, immediately above the surviving suffix. Survivors are a
        # contiguous suffix by construction, so this is its head.
        seam = min(keep, default=None)
        lines: List[str] = []
        for i, block in indexed:
            if dropped and i == seam:
                lines.append(
                    f"[… {dropped} earlier message(s) omitted — summary input "
                    f"budget ({total:,} tokens) exhausted …]"
                )
            if i in keep:
                lines.extend(block)
        return "\n".join(lines), keep

    @classmethod
    def _format_tool_call_args(cls, raw: Any) -> str:
        """Render one tool call's ``arguments`` blob for the summary transcript.

        Parses the JSON rather than truncating the raw string, and emits the
        **shortest values first**, so a single oversized argument (a
        ``write_file`` body) cannot evict the short high-value ones beside it
        (``file_path``). Truncating the raw blob would keep whichever key the
        model happened to emit first, which is not a property worth relying on.

        Falls back to raw-string truncation when the blob is not JSON or not an
        object — this is display text for another LLM, so a degraded render is
        always preferable to dropping the call.

        ``arguments`` already decoded to a ``dict`` is accepted as-is, the same
        way :meth:`_extract_recently_read_files` accepts it: ``str()``-ing it
        first would produce a Python repr that ``json.loads`` rejects, so the
        blob would take the raw-truncation path and lose exactly the
        shortest-values-first ordering this method exists to provide.
        """
        if isinstance(raw, dict):
            parsed: Any = raw
        else:
            if not isinstance(raw, str):
                raw = "" if raw is None else str(raw)
            if not raw:
                return ""
            try:
                parsed = json.loads(raw)
            except Exception:
                return cls._clip_args(raw)
            if not isinstance(parsed, dict):
                return cls._clip_args(str(parsed))
        if not parsed:
            return ""

        rendered: List[str] = []
        for key, value in parsed.items():
            if isinstance(value, str):
                text = value
            else:
                try:
                    text = json.dumps(value, ensure_ascii=False, default=str)
                except Exception:
                    text = str(value)
            if len(text) > cls._TOOL_CALL_VALUE_TRUNCATION:
                omitted = len(text) - cls._TOOL_CALL_VALUE_TRUNCATION
                text = f"{text[: cls._TOOL_CALL_VALUE_TRUNCATION]}…(+{omitted:,} chars)"
            rendered.append(f"{key}={text}")
        rendered.sort(key=len)
        return cls._clip_args(", ".join(rendered))

    @classmethod
    def _clip_args(cls, text: str) -> str:
        """Cut to the per-call budget, marking the cut so it reads as a cut.

        The per-*value* path already appends ``…(+N chars)``; without the same
        marker here the joined render can amputate a value mid-way and hand the
        summarizer a plausible-looking but wrong path or command.
        """
        if len(text) <= cls._TOOL_CALL_ARGS_TRUNCATION:
            return text
        return text[: cls._TOOL_CALL_ARGS_TRUNCATION] + "…"

    @classmethod
    def _format_tool_calls(cls, tool_calls: Any) -> List[str]:
        """Render an assistant message's tool calls as transcript lines.

        Returns one ``[Tool Call - name]`` line per call (capped), so the
        summarizer sees the invocation next to the result it produced.

        Accepts both the serialized dict form and the raw SDK object form —
        :meth:`_extract_recently_read_files` is fed the *same* ``to_summarize``
        list and already handles both, so dropping objects here would give an
        embedder-supplied history file hints with no matching invocation line.
        """
        if not isinstance(tool_calls, list) or not tool_calls:
            return []
        lines: List[str] = []
        for tc in tool_calls[: cls._MAX_TOOL_CALLS_RENDERED]:
            if isinstance(tc, dict):
                fn: Any = tc.get("function")
                fn = fn if isinstance(fn, dict) else {}
                name = fn.get("name") or tc.get("name") or "unknown"
                raw_args = fn.get("arguments")
            else:
                fn = getattr(tc, "function", None)
                name = getattr(fn, "name", None) or getattr(tc, "name", None) or "unknown"
                raw_args = getattr(fn, "arguments", None)
            args = cls._format_tool_call_args(raw_args)
            # Every entry in the window yields exactly one line — an
            # unrenderable one degrades to ``[Tool Call - unknown]`` rather
            # than vanishing, so the ``omitted`` count below stays truthful.
            lines.append(f"[Tool Call - {name}]" + (f": {args}" if args else ""))
        overflow = len(tool_calls) - cls._MAX_TOOL_CALLS_RENDERED
        if overflow > 0:
            lines.append(f"[… {overflow} more tool call(s) omitted …]")
        return lines

    # -----------------------------------------------------------------------
    # Usage stats
    # -----------------------------------------------------------------------

    def get_usage_stats(
        self,
        messages: List[Dict[str, Any]],
        tools: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """Return context window usage statistics with token breakdown.

        Args:
            messages: Full message list (including system if present).
            tools: Optional serialized tools schema for breakdown reporting.

        Returns:
            Dict with estimated_tokens, token_count_source ("api"/"local"),
            token_breakdown (system/messages/tail/tools/total), max_tokens,
            usage_percent, message_count, circuit_breaker_failures,
            and (if available) last_compact metadata.
        """
        breakdown = self.estimate_tokens_breakdown(messages, tools=tools)
        # Tier 1: prefer real count from last API response. The *request*
        # total, not the prefix anchor — this is a "what did the last turn
        # cost" surface, and the anchor has the volatile tail subtracted out.
        # One field, not a fallback chain: ``record_api_usage`` always writes
        # this one and ``invalidate_token_anchor`` always clears it, so it is
        # set whenever the prefix anchor is (and also without one, after a
        # request that carried a tool image or a tail larger than the total) —
        # reading the anchor as a second-chance source would be dead code that
        # looks live.
        if self._last_api_request_tokens is not None:
            estimated = self._last_api_request_tokens
            source = "api"
        else:
            estimated = breakdown["total"]
            source = "local"
        # Denominated in the effective window, or ``/context`` reports 70%
        # while the API is already rejecting the request.
        _window = self.effective_max_tokens
        usage_percent = (estimated / _window * 100) if _window > 0 else 0.0
        stats: Dict[str, Any] = {
            "estimated_tokens": estimated,
            "token_count_source": source,
            # Unchanged meaning: what the host configured. Old readers are
            # unaffected; the two keys below are additive.
            "max_tokens": self.max_tokens,
            "effective_max_tokens": self.effective_max_tokens,
            "observed_limit": self._observed_limit,
            "observed_limit_provenance": self._observed_limit_provenance,
            "reported_limit": self.reported_limit,
            "usage_percent": round(usage_percent, 1),
            "message_count": len(messages),
            "token_breakdown": breakdown,
            "circuit_breaker_failures": self._consecutive_compact_failures,
            "circuit_breaker_open": self.compaction_circuit_open,
            "last_compaction_failure": self.last_compaction_failure,
        }
        if self._last_compact_stats:
            stats["last_compact"] = self._last_compact_stats
        return stats


# Patterns whose presence means "context/prompt overflow" — the conversation is
# too long for the model and we should compress and retry. Covers the major
# OpenAI-compatible / Anthropic / Google / xAI / Bedrock / OpenRouter / local
# backends. Example error strings are kept inline so the table is auditable.
# Borrowed structure from pi-mono ai/utils/overflow.ts (two-tier positive + guard).
_OVERFLOW_PATTERNS = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"prompt is too long",  # Anthropic: "prompt is too long: 213462 tokens > 200000 maximum"
        r"exceed (?:your )?context limit",  # Anthropic: "input length and `max_tokens` exceed context limit: 188240 + 21333 > 200000"; "input and output tokens exceed your context limit"
        # Anthropic 413 byte-size overflow: the error code as a whole word only,
        # so a longer identifier ("my_plugin_request_too_large_flag") in an
        # unrelated 400 does not compact history for nothing (pi-mono 32c7f6d7b).
        r"(?<![a-z0-9_])request_too_large(?![a-z0-9_])",
        r"exceeds the context window",  # OpenAI (Completions & Responses)
        r"input length exceeds context window",  # Anthropic (the whole phrase: a bare "exceeds context window" could be an output-limit error)
        r"maximum context length",  # OpenAI/LiteLLM/OpenRouter: "...of N tokens", "...is N tokens", "(N)" — broad; guard below filters throttling
        r"context[_ ]length[_ ]exceeded",  # generic OpenAI-compatible code
        r"input is too long for requested model",  # Amazon Bedrock (not the bare phrase: a single oversized field says it too, and a false overflow compacts history for nothing)
        r"exceed(?:s|ed)? customer model maximum",  # OpenAI
        r"(?:prompt|input)\b(?:(?!max_tokens)[^.\n]){0,40}\bexceed(?:s|ed)? model maximum",  # Bedrock Mantle "prompt tokens (N) exceed model maximum (M)" — not "max_tokens (N) exceeds model maximum", an output-limit error, even after "Malformed input request: "
        r"context window exceeded for given call",  # LiteLLM pre-call check: "litellm.ContextWindowExceededError: ... Context Window exceeded for given call." (the whole phrase: a bare "context window exceeded" could be an output-limit error, like "exceeds context window" above)
        r"exceeds the max_model_len",  # vLLM: "the engine prompt length exceeds the max_model_len"
        r"too many total text bytes",  # OpenAI-compatible byte-size overflow
        r"input token count.*exceeds the maximum",  # Google (Gemini)
        r"maximum prompt length is \d+",  # xAI (Grok)
        r"reduce the length",  # Groq: "reduce the length of the messages or completion" (broad; guard filters rate limits)
        r"exceeds (?:the )?maximum allowed input length of [\d,]+ tokens?",  # OpenRouter/Poolside
        r"is longer than the model'?s context length",  # Together AI
        r"too large for model with \d+ maximum context length",  # Mistral
        r"exceeds the available context size",  # llama.cpp server
        r"greater than the context length",  # LM Studio
        r"exceeded model token limit",  # Kimi For Coding
        r"prompt too long; exceeded (?:max )?context length",  # Ollama
        r"tokens in request more than max tokens allowed",  # Z.AI (GLM)
        r"but the configured context size is [\d,]+ tokens?",  # "Prompt has N tokens, but ..." (opencode #37848)
        r"too many tokens",  # generic fallback (guarded below)
        r"token limit exceeded",  # generic fallback
        r"tokens > ",  # Anthropic-style "X tokens > Y maximum"
        # Alibaba/DashScope: "Range of input length should be [1, N]". Not the
        # error code that precedes it, ``InternalError.Algo.InvalidParameter``:
        # DashScope sends that for every invalid parameter (a bad temperature,
        # max_tokens or image alike; measured 2026-10-09, #484).
        r"range of input length",
    )
]

# Guard patterns — if any of these match, the error is NOT an overflow even when
# a positive pattern also matches (e.g. Bedrock formats throttling as
# "ThrottlingException: Too many tokens, please wait..." which would otherwise
# hit the "too many tokens" fallback). Checked first, short-circuits to False.
_NON_OVERFLOW_PATTERNS = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"throttling",  # AWS Bedrock / generic throttling
        r"rate limit",  # generic rate limiting
        r"too many requests",  # HTTP 429
        r"service unavailable",  # 503
    )
]


# Patterns that read the provider's **stated limit** out of an overflow error.
#
# This is deliberately not a number scrape. Of the detection patterns above,
# roughly half carry no number at all, and most of the ones that do carry
# **two** — Anthropic's "213462 tokens > 200000 maximum" has the request size
# and the limit, and so does OpenAI's. Picking the wrong one permanently
# shrinks the effective window until the next model switch: a silent
# degradation with no warning, which is the exact failure class this work
# exists to remove.
#
# So every pattern here is anchored to the phrase that *names* the limit and
# captures exactly one group. Ollama's "exceeded max context length by 1200
# tokens" is the case that proves the rule: 1200 is a delta, and no pattern
# below can match it.
_OBSERVED_LIMIT_PATTERNS = [
    (re.compile(p, re.IGNORECASE), name)
    for p, name in (
        # Anthropic: "prompt is too long: 213462 tokens > 200000 maximum"
        (r"\d[\d,]*\s*tokens?\s*>\s*([\d,]+)\s*maximum", "anthropic:tokens>maximum"),
        # Anthropic, input + max_tokens over the window: "exceed context limit:
        # 188240 + 21333 > 200000". Three numbers; only the one after ``>`` is
        # the window. On the native wire this is the overflow met *first* — it
        # fires as soon as the prompt leaves less room than ``max_tokens``.
        (r"exceed context limit:\s*[\d,]+\s*\+\s*[\d,]+\s*>\s*([\d,]+)", "anthropic:exceed_context_limit"),
        # OpenAI / LiteLLM / OpenRouter: "maximum context length is|of N tokens"
        (r"maximum context length\s+(?:is|of)\s+([\d,]+)", "maximum_context_length_is"),
        # OpenAI paren form: "exceeds model's maximum context length (262144)"
        (r"maximum context length\s*\(\s*([\d,]+)", "maximum_context_length_paren"),
        # Mistral: "too large for model with 32768 maximum context length"
        (r"model with\s+([\d,]+)\s+maximum context length", "model_with_n_maximum_context_length"),
        # xAI: "This model's maximum prompt length is 131072 but ..."
        (r"maximum prompt length is\s+([\d,]+)", "maximum_prompt_length_is"),
        # OpenRouter / Poolside: "maximum allowed input length of 4096 tokens"
        (r"maximum allowed input length of\s+([\d,]+)", "maximum_allowed_input_length_of"),
        # Google: "exceeds the maximum number of tokens allowed (1048575)"
        (r"maximum number of tokens allowed\s*\(\s*([\d,]+)", "maximum_number_of_tokens_allowed"),
        # Together AI: "is longer than the model's context length (8192 tokens)"
        (r"longer than the model'?s context length\s*\(\s*([\d,]+)", "longer_than_model_context_length"),
        # Kimi: "Your request exceeded model token limit: 131072 (requested: ...)"
        (r"exceeded model token limit:\s*([\d,]+)", "exceeded_model_token_limit"),
        # "Prompt has 5,958,968 tokens, but the configured context size is
        # 256,000 tokens" — the first number is the request.
        (r"configured context size is\s+([\d,]+)", "configured_context_size_is"),
    )
]

# Sanity bounds. A parsed window below the floor or above the ceiling is a
# misparse by definition, and adopting one would be worse than adopting
# nothing: the fallback is the two-rung recovery ladder, which works.
_OBSERVED_LIMIT_FLOOR = 1_024
_OBSERVED_LIMIT_CEILING = 100_000_000


def parse_observed_context_limit(exc: Exception) -> Optional[tuple]:
    """Read the provider's stated context limit out of an overflow error.

    Returns ``(limit, provenance)`` or ``None``. **If the parse is not
    certain, it returns ``None``** — three ways it can be uncertain, and all
    three are treated the same:

    * no anchored pattern matched at all;
    * the value is outside the sanity bounds;
    * two different patterns matched and disagreed. That last one is the
      strongest guard, because it is exactly what a number scrape would get
      wrong silently.

    Falling back to the recovery ladder is the safe outcome; a wrong limit is
    a permanent silent degradation.
    """
    from .llm._retry import api_error_text

    msg = api_error_text(exc)
    found = {}
    for pattern, name in _OBSERVED_LIMIT_PATTERNS:
        m = pattern.search(msg)
        if not m:
            continue
        try:
            value = int(m.group(1).replace(",", ""))
        except (ValueError, IndexError):
            continue
        if not (_OBSERVED_LIMIT_FLOOR <= value <= _OBSERVED_LIMIT_CEILING):
            continue
        found[value] = found.get(value) or name
    if len(found) != 1:
        return None
    value, provenance = next(iter(found.items()))
    return value, provenance


def is_context_too_long_error(exc: Exception) -> bool:
    """Return True if the exception is a 'prompt too long' / context overflow API error.

    Two-tier match: a negative guard (rate-limit / throttling / 429 / 503) is
    checked first so a fallback overflow phrase can't misclassify a transient
    error as overflow and trigger a destructive history compaction.
    """
    from .llm._retry import api_error_text

    msg = api_error_text(exc)
    if any(pat.search(msg) for pat in _NON_OVERFLOW_PATTERNS):
        return False
    return any(pat.search(msg) for pat in _OVERFLOW_PATTERNS)


#: A request-body byte limit stated in an HTTP 400. OpenCode Go: "Upstream
#: request failed: [invalid_request_error] decoded body exceeds 50331648 bytes"
#: (pi-mono e2e8a4fb2). It names bytes, not tokens, so it is a request-size
#: error, not a window overflow: no observed limit is read from it.
_REQUEST_BODY_LIMIT_400 = re.compile(r"decoded body exceeds \d+ bytes", re.IGNORECASE)


def is_request_too_large_error(exc: Exception) -> bool:
    """Return True for a request-size error that is not a recognised context overflow.

    That is an HTTP 413, or an HTTP 400 that states a request-body byte limit
    (:data:`_REQUEST_BODY_LIMIT_400`). The 400 says the request is too large
    and says nothing more, the same as Copilot's 413, so it gets the same
    bounded recovery. Only a real ``int`` 400 with that text counts.

    A request-size overflow, not a token-window one (#572): GitHub Copilot
    answers an oversized request with a bare 413 whose body says nothing
    ("failed to parse request"). Such a body cannot tell a whole request that
    is too large from one image that is, so the runner gives it one full
    compaction and one retry, and nothing more.

    The status is read off the SDK exception and type-checked: a ``"413"``
    string, a ``bool`` or a body that merely mentions 413 is not one. A 413
    that :func:`is_context_too_long_error` already recognises (Anthropic's
    ``request_too_large``) stays on the overflow ladder.
    """
    from .llm._retry import api_error_text

    status = getattr(exc, "status_code", None)
    if not isinstance(status, int) or isinstance(status, bool):
        return False
    if status == 400:
        return bool(_REQUEST_BODY_LIMIT_400.search(api_error_text(exc))) and not (
            is_context_too_long_error(exc)
        )
    return status == 413 and not is_context_too_long_error(exc)
