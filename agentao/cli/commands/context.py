"""``/context`` — context-window status and limit override."""

from __future__ import annotations

from typing import TYPE_CHECKING

from rich.markup import escape

from ...prompts.helpers import PROJECT_INSTRUCTION_FILES, ProjectInstructionsOrigin
from .._globals import console
from ..session import refresh_ctx_pct

if TYPE_CHECKING:
    from ..app import AgentaoCLI


def _instructions_line(agent: object, cm: object) -> str:
    """Say where the project instructions in the system prompt came from.

    Reads the origin recorded at construction, never the disk: the file is
    read once, so an edit since then is not what the model has. Only the
    names in ``PROJECT_INSTRUCTION_FILES`` are printed, never a path.
    """
    origin = getattr(agent, "_project_instructions_origin", None)
    current = getattr(agent, "project_instructions", None)
    if not isinstance(origin, ProjectInstructionsOrigin):
        return "[dim]unknown[/dim]"

    def size(text: str) -> str:
        try:
            tokens = cm.count_tokens_in_text(text)  # type: ignore[attr-defined]
        except Exception:
            return f"{len(text):,} chars"
        if isinstance(tokens, bool) or not isinstance(tokens, int):
            return f"{len(text):,} chars"
        return f"~{tokens:,} tokens"

    if current != origin.text:
        if isinstance(current, str) and current:
            return f"changed since the session started [dim]({size(current)})[/dim]"
        return "none [dim](cleared since the session started)[/dim]"
    if origin.kind == "host":
        if not (isinstance(current, str) and current):
            return "none [dim](set empty by the host)[/dim]"
        return f"set by the host [dim]({size(current)})[/dim]"
    if origin.kind == "file" and origin.path is not None:
        name = escape(origin.path.name)
        shadowed = [f"{escape(p.name)} also present, not read" for p in origin.shadowed]
        if not isinstance(current, str):
            notes = ["see agentao.log", *shadowed]
            return f"{name} [yellow]could not be read[/yellow] [dim]({'; '.join(notes)})[/dim]"
        notes = [size(current) if current else "empty", *shadowed, "read at session start"]
        return f"{name} [dim]({'; '.join(notes)})[/dim]"
    return f"none [dim](no {' or '.join(PROJECT_INSTRUCTION_FILES)} in the working directory)[/dim]"


def _trust_line(cli: "AgentaoCLI") -> str:
    """This session's project trust: its decision, and anything this session
    has loaded or withheld that the decision does not match yet."""
    from ...trust import TrustDecision
    from ..trust_ui import session_summary
    from .trust import session_load

    decision = getattr(cli.agent, "project_trust", None)
    if not isinstance(decision, TrustDecision):
        return "[dim]unknown[/dim]"
    load = session_load(cli, decision)
    line = escape(session_summary(decision, load=load))
    if line.startswith("nothing"):
        return f"[dim]{line}[/dim]"
    held = bool(load.mcp or load.plugins or load.skills or decision.trusted)
    return line if held else f"[warning]{line}[/warning]"


def handle_context_command(cli: AgentaoCLI, args: str) -> None:
    """Handle /context command."""
    args = args.strip()
    cm = cli.agent.context_manager

    if not args:
        stats = cm.get_usage_stats(cli.agent.messages)
        console.print("\n[info]Context Window Status:[/info]")
        # Two different quantities share this line. With an API count it is
        # the size of the *last request* — exact, and one step behind: what
        # has been appended since (the reply, tool results) is not in it.
        # Without one it is a local estimate of the history as it stands.
        if stats.get("token_count_source") == "api":
            basis = "last request, as the API counted it"
        else:
            basis = "local estimate"
        console.print(
            f"  Estimated tokens: [cyan]{stats['estimated_tokens']:,}[/cyan] [dim]({basis})[/dim]"
        )
        console.print(f"  Max tokens:       [cyan]{stats['max_tokens']:,}[/cyan] [dim](configured)[/dim]")
        observed = stats.get("observed_limit")
        reported = stats.get("reported_limit")
        effective = stats.get("effective_max_tokens", stats["max_tokens"])
        # Both narrowing inputs are named, not only the one that won: the
        # window is ``min(configured, observed, reported)``, and a line keyed
        # on ``observed`` alone said nothing when the Models API was what
        # narrowed it — which is the common case, since that needs no overflow.
        sources = []
        if observed is not None:
            sources.append(
                f"provider asserted {observed:,} — "
                f"{stats.get('observed_limit_provenance')}"
            )
        if reported is not None:
            sources.append(f"Models API reports {reported:,}")
        if sources and effective != stats["max_tokens"]:
            # The mismatch is the whole point of showing this: budgets are
            # denominated in the effective window, and a user reading only
            # the configured one would not know why compaction fires early.
            console.print(
                f"  Effective:        [yellow]{effective:,}[/yellow] "
                f"[dim]({'; '.join(sources)})[/dim]"
            )
        elif sources:
            console.print(
                f"  Effective:        [cyan]{effective:,}[/cyan] "
                f"[dim]({'; '.join(sources)}; at or above configured)[/dim]"
            )

        pct = stats["usage_percent"]
        # Read the tiers off the constants — hard-coded 55/65 silently lied
        # about when compaction fires the moment a threshold moved.
        micro_pct = cm.MICROCOMPACT_THRESHOLD * 100
        full_pct = cm.COMPRESSION_THRESHOLD * 100
        color = "green" if pct < micro_pct else "yellow" if pct < full_pct else "red"
        console.print(f"  Usage:            [{color}]{pct:.1f}%[/{color}]")
        console.print(f"  Messages:         {stats['message_count']}")
        console.print(f"  Instructions:     {_instructions_line(cli.agent, cm)}")
        console.print(f"  Project trust:    {_trust_line(cli)}")

        failures = stats.get("circuit_breaker_failures", 0)
        if failures > 0:
            is_open = stats.get("circuit_breaker_open", failures >= cm.CIRCUIT_BREAKER_LIMIT)
            fb_color = "red" if is_open else "yellow"
            state = "open" if is_open else "closed"
            why = stats.get("last_compaction_failure")
            console.print(
                f"  Compact breaker:  [{fb_color}]{state}[/{fb_color}] "
                f"[dim]({failures}/{cm.CIRCUIT_BREAKER_LIMIT} consecutive failures"
                + (f", last: {why}" if why else "")
                + ")[/dim]"
            )
            if is_open:
                # Say how to get out of it. The old line said "auto-compact
                # disabled" and stopped there, which was true and useless:
                # the state is recoverable and the user is the one who can
                # recover it.
                console.print(
                    "  [dim]                  automatic compaction is paused; "
                    "/compact runs as a probe and a success resets it "
                    "(so does /clear)[/dim]"
                )

        lc = stats.get("last_compact")
        if lc:
            pre = lc.get("pre_compact_tokens", 0)
            post = lc.get("post_compact_tokens", 0)
            summarized = lc.get("messages_summarized", 0)
            kept = lc.get("messages_kept", 0)
            ts = lc.get("timestamp", "")[:19]
            console.print(
                f"  Last compact:     {ts}  "
                f"[dim]{pre:,} → {post:,} tokens | "
                f"{summarized} summarized, {kept} kept[/dim]"
            )
            files = lc.get("recently_read_files", [])
            if files:
                console.print(f"  Re-injected files: [dim]{', '.join(files[-5:])}[/dim]")
        console.print()

    elif args.startswith("limit "):
        limit_str = args[6:].strip()
        try:
            new_limit = int(limit_str)
            if new_limit < 1000:
                console.print("\n[error]Context limit must be at least 1,000 tokens[/error]\n")
                return
            cm.max_tokens = new_limit
            refresh_ctx_pct(cli)
            console.print(f"\n[success]Context limit set to {new_limit:,} tokens[/success]\n")
        except ValueError:
            console.print(f"\n[error]Invalid number: {limit_str}[/error]\n")
    else:
        console.print("\n[error]Usage: /context  OR  /context limit <n>[/error]\n")
