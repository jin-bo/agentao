"""One-line per-event summaries used by both raw and grouped views."""

from __future__ import annotations

from rich.markup import escape as markup_escape


# ``plugin_hook_fired`` outcome → colour. The vocabulary is per ``hook_name``
# and this has to cover the union of all six emit sites, not the three the
# renderer was first written against: a ``PreToolUse`` ``deny``, a
# ``PreCompact`` ``cancel`` and a ``PostToolUse*`` ``notice`` all fell through
# to the default and rendered green, i.e. a refused tool call read as fine.
_HOOK_OUTCOME_COLORS = {
    "block": "error",
    "deny": "error",
    "stop": "warning",
    "ask": "warning",
    "cancel": "warning",
    "reentry_capped": "warning",
    "modify": "yellow",
    "notice": "yellow",
}


def _hook_outcome_color(outcome: str) -> str:
    """Colour for one ``plugin_hook_fired`` outcome. Unknown → green.

    Green is the right default: a value this table does not know is either
    ``allow`` or one of the ``continue`` family, and an unrecognised future
    verdict should not be coloured as a failure on a guess.
    """
    return _HOOK_OUTCOME_COLORS.get(outcome, "green")


def _hook_rule_count(payload: dict) -> object:
    """The event's rule count, whichever of the two fields carries it.

    ``PreToolUse`` / ``Stop`` / ``PreCompact`` send ``matched_rule_count``
    (rules selected for dispatch); ``UserPromptSubmit`` / ``PostToolUse*`` /
    the post-compaction ``SessionStart`` send ``rule_count`` (rules
    configured), because at the point they emit there is no matched count in
    hand. Reading only one of the two rendered ``rules=None`` for half the
    hook events.
    """
    for key in ("matched_rule_count", "rule_count"):
        value = payload.get(key)
        if value is not None:
            return value
    return None


#: ``llm_call_started`` fields whose change between two adjacent calls the raw
#: view marks, and the mark (llm-cache-diagnostics.md D9).
_STARTED_DELTA_FIELDS = (
    ("system_prompt_hash", "Δsystem"),
    ("tools_schema_hash", "Δtools"),
    ("api_format", "Δwire"),
)


def _started_deltas(previous: "dict | None", payload: dict) -> list:
    """The ``Δ`` marks for a started call against the one before it.

    Facts only: a field marks when both events carry it and the values
    differ. A replay written before a field existed has no mark for it. No
    judgement of whether the cache could have survived (§7 of the design).
    """
    if not isinstance(previous, dict):
        return []
    marks = []
    for key, mark in _STARTED_DELTA_FIELDS:
        before, after = previous.get(key), payload.get(key)
        if before is not None and after is not None and before != after:
            marks.append(mark)
    return marks


def _summarize_replay_event(event: dict) -> str:
    """Return a short one-line summary for a replay event in /replays show.

    Unknown event kinds fall through to a generic payload-keys preview
    so a v1.2 file still renders against a v1.1 reader without a crash.
    """
    kind = event.get("kind")
    payload = event.get("payload") or {}
    if not isinstance(payload, dict):
        return ""
    if kind == "replay_header":
        cf = payload.get("capture_flags") or {}
        on = [k for k, v in cf.items() if v]
        flags_part = (
            f", capture=[{markup_escape(','.join(sorted(on)))}]" if on else ""
        )
        return (
            f"[dim]schema={markup_escape(str(payload.get('schema_version', '')))}, "
            f"session={markup_escape(str(payload.get('session_id', ''))[:8])}, "
            f"instance={markup_escape(str(payload.get('instance_id', '')))}"
            f"{flags_part}[/dim]"
        )
    if kind == "replay_footer":
        hits = payload.get("redaction_hits") or {}
        total_hits = sum(int(v) for v in hits.values()) if hits else 0
        trunc = payload.get("truncated_field_hits") or {}
        dropped = payload.get("dropped_field_hits") or {}
        bits = [f"events={payload.get('event_count', 0)}"]
        if total_hits:
            bits.append(f"redactions={total_hits}")
        if trunc:
            bits.append(f"truncated_fields={sum(trunc.values())}")
        if dropped:
            bits.append(f"dropped_fields={sum(dropped.values())}")
        return f"[dim]{markup_escape(', '.join(bits))}[/dim]"
    if kind == "session_started":
        return (
            f"[dim]cwd={markup_escape(str(payload.get('cwd', '')))} "
            f"model={markup_escape(str(payload.get('model', '')))}[/dim]"
        )
    if kind == "session_ended":
        # Written by ``ReplayManager.end()`` on /clear, /new and exit, so
        # it lands in every completed replay file — it was previously
        # exempted here as "never emitted" and degraded to a key preview.
        return f"[dim]session={markup_escape(str(payload.get('session_id', ''))[:8])}[/dim]"
    if kind == "user_message":
        text = str(payload.get("content", ""))
        return f"[dim]{markup_escape(text[:120])}[/dim]" + ("…" if len(text) > 120 else "")
    if kind == "assistant_text_chunk":
        chunk = str(payload.get("chunk", ""))
        return f"[dim]{markup_escape(chunk[:120])}[/dim]"
    if kind == "assistant_thought_chunk":
        text = str(payload.get("text", ""))
        return f"[dim]{markup_escape(text[:120])}[/dim]"
    if kind == "tool_started":
        return (
            f"[green]{markup_escape(str(payload.get('tool', '')))}[/green] "
            f"[dim]source={markup_escape(str(payload.get('tool_source', '')))}[/dim]"
        )
    if kind == "tool_output_chunk":
        trunc = " [warning](truncated)[/warning]" if payload.get("truncated") else ""
        return f"[dim]{markup_escape(str(payload.get('tool', '')))}[/dim]{trunc}"
    if kind == "tool_completed":
        status = payload.get("status")
        color = "green" if status == "ok" else "warning"
        return (
            f"[{color}]{status}[/{color}] "
            f"[dim]{markup_escape(str(payload.get('tool', '')))} in {payload.get('duration_ms')}ms[/dim]"
        )
    if kind == "tool_result":
        trunc = (payload.get("content_truncation") or {}).get("truncated")
        saved = payload.get("saved_to_disk")
        chars = payload.get("original_chars")
        bits = [f"{markup_escape(str(payload.get('tool', '')))}"]
        if chars is not None:
            bits.append(f"{chars:,} chars")
        if trunc:
            bits.append("truncated")
        if saved:
            bits.append("saved_to_disk")
        return f"[dim]{markup_escape(', '.join(bits))}[/dim]"
    if kind == "tool_confirmation_requested":
        return f"[dim]ask: {markup_escape(str(payload.get('tool', '')))}[/dim]"
    if kind == "tool_confirmation_resolved":
        return (
            f"[dim]tool={markup_escape(str(payload.get('tool', '')))} approved="
            f"{payload.get('approved')}[/dim]"
        )
    if kind == "subagent_started":
        task = str(payload.get("task", ""))
        return (
            f"[dim]agent={markup_escape(str(payload.get('agent', '')))} "
            f"task={markup_escape(task[:80])}[/dim]"
        )
    if kind == "subagent_completed":
        # ``turns`` is ``None`` for a sub-agent that raised before it ran.
        turns = payload.get("turns")
        return (
            f"[dim]agent={markup_escape(str(payload.get('agent', '')))} "
            f"state={markup_escape(str(payload.get('state', '')))}"
            + (f" turns={turns}" if turns is not None else "")
            + "[/dim]"
        )
    if kind == "turn_completed":
        final = str(payload.get("final_text", ""))
        status = payload.get("status", "ok")
        color = "green" if status == "ok" else "yellow"
        return (
            f"[{color}]{status}[/{color}]  "
            f"[green]{markup_escape(final)}[/green]"
        )
    if kind == "error":
        return f"[error]{markup_escape(str(payload.get('message', '')))}[/error]"
    # --- v1.1 runtime observability ---
    if kind == "llm_call_started":
        return (
            f"[dim]attempt={payload.get('attempt')} model="
            f"{markup_escape(str(payload.get('model', '')))} "
            f"msgs={payload.get('n_messages')} tools={payload.get('tool_count')}[/dim]"
        )
    if kind == "llm_call_completed":
        status = payload.get("status", "ok")
        color = "green" if status == "ok" else "error"
        usage = []
        if payload.get("prompt_tokens") is not None:
            usage.append(f"p={payload['prompt_tokens']}")
        if payload.get("completion_tokens") is not None:
            usage.append(f"c={payload['completion_tokens']}")
        # Parts of ``p``. A count the provider stated is shown, 0 included:
        # a stated 0 says no tokens were read (or written) this time. A replay from before the ``_reported``
        # flags (llm-cache-diagnostics.md D7) cannot tell 0 from "not
        # stated", so there a count shows only when it is not 0.
        for key, label in (
            ("cache_read_tokens", "cached"),
            ("cache_creation_tokens", "cache-write"),
        ):
            value = payload.get(key)
            reported = payload.get(f"{key}_reported")
            if (value is not None and reported is True) or (
                not isinstance(reported, bool) and value
            ):
                usage.append(f"{label}={value}")
        # A part of ``c``, likewise.
        if payload.get("reasoning_tokens"):
            usage.append(f"reasoning={payload['reasoning_tokens']}")
        # The model the provider named; absent when it named none.
        served = payload.get("response_model")
        if isinstance(served, str) and served:
            usage.insert(0, f"model={served}")
        return (
            f"[{color}]{status}[/{color}] [dim]"
            f"finish={markup_escape(str(payload.get('finish_reason')))} "
            f"{payload.get('duration_ms')}ms "
            f"{markup_escape(' '.join(usage))}[/dim]"
        )
    if kind == "llm_call_delta":
        return (
            f"[dim]+{len(payload.get('added_messages') or [])} msg(s) "
            f"(total={payload.get('total_messages')})[/dim]"
        )
    if kind == "llm_call_io":
        return f"[dim]deep-capture: full_messages + tools[/dim]"
    if kind == "ask_user_requested":
        q = str(payload.get("question", ""))
        return f"[dim]{markup_escape(q[:120])}[/dim]"
    if kind == "ask_user_answered":
        ans = str(payload.get("answer", ""))
        return f"[dim]answer: {markup_escape(ans[:120])}[/dim]"
    if kind == "background_notification_injected":
        return f"[dim]note_count={payload.get('note_count')}[/dim]"
    if kind == "context_compressed":
        t = payload.get("type", "?")
        return (
            f"[dim]{markup_escape(t)} "
            f"msgs={payload.get('pre_msgs')}→{payload.get('post_msgs')} "
            f"tok={payload.get('pre_est_tokens')}→{payload.get('post_est_tokens')}"
            f"[/dim]"
        )
    if kind == "compaction_settled":
        # Both non-success statuses and the token unit are the point here:
        # ``context_compressed`` above reports the system-**inclusive**
        # estimate, these two exclude the system prompt.
        status = str(payload.get("status", "?"))
        detail = payload.get("detail")
        line = (
            f"{markup_escape(str(payload.get('kind', '?')))} "
            f"{markup_escape(status)} "
            f"({markup_escape(str(payload.get('trigger', '?')))}/"
            f"{markup_escape(str(payload.get('reason', '?')))}) "
            f"msgs={payload.get('pre_msgs')}→{payload.get('post_msgs')} "
            f"hist_tok={payload.get('pre_tokens_history')}→"
            f"{payload.get('post_tokens_history')}"
        )
        if detail:
            line += f" {markup_escape(str(detail)[:80])}"
        colour = "dim" if status == "success" else "warning"
        return f"[{colour}]{line}[/{colour}]"
    if kind == "images_removed":
        indices = payload.get("message_indices") or []
        return (
            f"[warning]{markup_escape(str(payload.get('images_removed')))} image(s) removed "
            f"({markup_escape(str(payload.get('reason', '?')))}) "
            f"from message(s) {markup_escape(str(indices)[:80])}[/warning]"
        )
    if kind == "session_summary_written":
        return (
            f"[dim]id={markup_escape(str(payload.get('summary_id', ''))[:8])} "
            f"msgs={payload.get('messages_summarized')} "
            f"size={payload.get('summary_size')}b[/dim]"
        )
    if kind in ("skill_activated", "skill_deactivated"):
        return f"[dim]{markup_escape(str(payload.get('skill', '')))}[/dim]"
    if kind == "memory_write":
        return (
            f"[dim]v{payload.get('version_before')}→v{payload.get('version_after')} "
            f"entries={payload.get('total_entries')}[/dim]"
        )
    if kind == "memory_delete":
        return (
            f"[dim]key={markup_escape(str(payload.get('key', '')))} "
            f"count={payload.get('deleted_count')}[/dim]"
        )
    if kind == "memory_cleared" and "files_cleared" in payload:
        files = payload.get("files_cleared")
        return (
            f"[dim]files={len(files) if isinstance(files, list) else 0} "
            f"summaries={payload.get('session_summaries_cleared')}[/dim]"
        )
    if kind == "memory_cleared":  # recorded by 0.5.x: counts
        return (
            f"[dim]memories={payload.get('memories_cleared')} "
            f"summaries={payload.get('session_summaries_cleared')}[/dim]"
        )
    if kind == "model_changed":
        return (
            f"[dim]{markup_escape(str(payload.get('old_model', '')))} → "
            f"{markup_escape(str(payload.get('new_model', '')))} "
            f"({markup_escape(str(payload.get('cause', '')))})[/dim]"
        )
    if kind in ("permission_mode_changed", "readonly_mode_changed"):
        # ``cause`` names the entry path that made the switch ("cli",
        # "cli-allow-all", "cli-plan", "cli-plan-exit", "cli-plan-implement",
        # "cli-reset", "cli-resume", "acp", "run", "host"), and it is the
        # whole point
        # of the record: a jump to full-access reads very differently as
        # ``/mode`` than as "the user answered yes-to-all at a prompt".
        # ``readonly_mode_changed`` has no cause — it reports one switch's
        # boolean — so this renders it only when present, rather than
        # printing an empty pair of parentheses on half the rows.
        cause = payload.get("cause")
        suffix = f" ({markup_escape(str(cause))})" if cause else ""
        return (
            f"[dim]{markup_escape(str(payload.get('previous')))} → "
            f"{markup_escape(str(payload.get('current')))}{suffix}[/dim]"
        )
    if kind == "plugin_hook_fired":
        outcome = str(payload.get("outcome", "allow"))
        color = _hook_outcome_color(outcome)
        count = _hook_rule_count(payload)
        rules = f" rules={count}" if count is not None else ""
        return (
            f"[{color}]{outcome}[/{color}] "
            f"[dim]{markup_escape(str(payload.get('hook_name', '')))}{rules}[/dim]"
        )
    # ── v1.2 host-projected audit kinds ─────────────────────────────
    # These mirror the public models in ``agentao.host.models``. They
    # exist so an embedded host has one audit artifact instead of two
    # parallel streams, so the CLI's own view must render them rather
    # than fall through to the key-name preview below.
    if kind == "tool_lifecycle":
        phase = str(payload.get("phase", ""))
        outcome = payload.get("outcome")
        label = str(outcome or phase)
        color = {
            "ok": "green", "error": "error", "cancelled": "warning",
        }.get(label, "cyan")
        bits = [str(payload.get("tool_name", ""))]
        # ``tool_call_id`` is required on ToolLifecycleEvent. Without it,
        # three interleaved read_file calls render as three identical
        # lines that cannot be told apart or joined to the ``id=`` column
        # in the turn's tools table — which defeats the whole point of a
        # single audit artifact.
        call_id = str(payload.get("tool_call_id", "") or "")
        if call_id:
            bits.append(f"id={call_id[:8]}")
        if payload.get("error_type"):
            bits.append(str(payload["error_type"]))
        if payload.get("summary"):
            bits.append(str(payload["summary"])[:80])
        return (
            f"[{color}]{markup_escape(label)}[/{color}] "
            f"[dim]{markup_escape(' · '.join(b for b in bits if b))}[/dim]"
        )
    if kind == "subagent_lifecycle":
        phase = str(payload.get("phase", ""))
        color = {
            "completed": "green", "failed": "error", "cancelled": "warning",
        }.get(phase, "cyan")
        task = str(payload.get("task_summary", "") or "")
        tail = f" {markup_escape(task[:80])}" if task else ""
        return (
            f"[{color}]{markup_escape(phase)}[/{color}] "
            f"[dim]task={markup_escape(str(payload.get('child_task_id', '')))}"
            f"{tail}[/dim]"
        )
    if kind == "permission_decision":
        outcome = str(payload.get("outcome", ""))
        color = {
            "allow": "green", "deny": "error", "prompt": "warning",
        }.get(outcome, "cyan")
        reason = str(payload.get("reason", "") or "")
        tail = f" {markup_escape(reason[:80])}" if reason else ""
        return (
            f"[{color}]{markup_escape(outcome)}[/{color}] "
            f"[dim]{markup_escape(str(payload.get('tool_name', '')))} "
            f"mode={markup_escape(str(payload.get('mode', '')))}{tail}[/dim]"
        )

    # Unknown kind — preview payload keys rather than a crash or a blank.
    preview_keys = ", ".join(sorted(str(k) for k in payload.keys())[:5])
    return f"[dim]{markup_escape(preview_keys)}[/dim]"
