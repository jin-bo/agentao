"""Utility functions and data structures for the CLI."""

from __future__ import annotations

from typing import Callable, Mapping

from prompt_toolkit.completion import Completer, Completion

from ._globals import _TOOL_SUMMARY_KEYS, console
from .help_text import COMMAND_SUMMARIES


def project_config_root(agent):
    """Where the session's project configuration lives: its trust decision's root.

    Every read, edit and diagnosis of a gated project file (``mcp.json``,
    ``acp.json``, skills, plugins) uses this root, the one the loaders read,
    so a command run from a subdirectory never writes a second ``.agentao``
    that would become the project root at the next start. The shell, the
    file tools and the workspace keep ``working_directory``. An agent
    without a decision (a test double) falls back to its working directory.
    """
    from pathlib import Path

    from ..trust import TrustDecision

    trust = getattr(agent, "project_trust", None)
    if isinstance(trust, TrustDecision):
        return trust.project_root
    return Path(agent.working_directory)


def refuse_arguments(args: str, notice: str, *, allowed: tuple[str, ...] = ()) -> bool:
    """Print ``notice`` and return True when ``args`` is not blank (#574).

    For commands that take no arguments. They used to drop any they were
    given, so ``/clear just the conversation`` still cleared everything.
    Each handler calls this first, before it reads or changes any state:
    tests and other entry points call the handler directly, so a check in
    the dispatch table alone would miss them.

    ``allowed`` lists the exact arguments a command still accepts, such as
    the documented ``/clear all`` alias.
    """
    if not args.strip() or args.strip() in allowed:
        return False
    console.print(f"\n[warning]{notice}[/warning]\n")
    return True


def _tool_args_summary(tool_name: str, args: dict) -> str:
    """Build a short human-readable summary of tool arguments for display."""
    if not args:
        return ""
    # Try priority keys first
    for key in _TOOL_SUMMARY_KEYS:
        if key in args:
            val = str(args[key])
            if len(val) > 50:
                val = val[:47] + "..."
            return f"({val})"
    # Fall back to first value
    first_val = str(next(iter(args.values())))
    if len(first_val) > 50:
        first_val = first_val[:47] + "..."
    return f"({first_val})"


_SLASH_COMMANDS = [
    '/acp', '/acp cancel', '/acp list', '/acp login', '/acp logs',
    '/acp registry', '/acp registry add', '/acp registry search',
    '/acp restart', '/acp send',
    '/acp start', '/acp status', '/acp stop',
    '/agent', '/agent bg', '/agent cancel', '/agent dashboard', '/agent delete', '/agent list', '/agent status',
    '/agents',
    '/clear', '/copy', '/new',
    '/crystallize', '/crystallize clear', '/crystallize create',
    '/crystallize feedback', '/crystallize refine', '/crystallize revise',
    '/crystallize status', '/crystallize suggest',
    '/goal', '/goal budget', '/goal clear', '/goal edit',
    '/goal pause', '/goal resume', '/goal show',
    '/plan',
    '/compact', '/context', '/context limit', '/diff', '/exit', '/export', '/help',
    '/image', '/image clear',
    '/mcp', '/mcp add', '/mcp list', '/mcp login', '/mcp logout', '/mcp reconnect',
    '/mcp remove', '/mcp resources', '/mcp verbose',
    '/markdown',
    '/memory', '/memory clear', '/memory import', '/memory import project', '/memory session', '/mode', '/model', '/permission', '/provider', '/quit',
    '/sandbox', '/sandbox off', '/sandbox on', '/sandbox profile',
    '/sandbox profiles', '/sandbox status',
    '/sessions', '/sessions clone', '/sessions delete', '/sessions delete all', '/sessions list', '/sessions rename', '/sessions resume',
    '/plugins', '/plugins hooks', '/plugins list',
    '/replay', '/replay list', '/replay on', '/replay off',
    '/replay show', '/replay tail', '/replay prune',
    '/replay delete', '/replay delete all',
    '/skills', '/skills list', '/skills manage', '/skills activate', '/skills deactivate',
    '/skills disable', '/skills enable', '/skills reload', '/status', '/temperature',
    '/thinking', '/todos', '/tools', '/trust', '/trust allow', '/trust revoke',
]


_SLASH_COMMAND_HINTS = {
    '/acp cancel': '<name>',
    '/acp login': '<name> [method-id]',
    '/acp logs': '<name> [lines]',
    '/acp registry add': '<id> [name]',
    '/acp registry search': '<keyword>',
    '/acp restart': '<name>',
    '/acp send': '<name> <message>',
    '/acp start': '<name>',
    '/acp status': '[name]',
    '/acp stop': '<name>',
    '/crystallize create': '[skill-name]',
    '/crystallize feedback': '<text>',
    '/goal': '<objective> [--for 30m] [--turns 10] [--unbounded]',
    '/goal budget': '[--for <d>] [--turns <n>] | --clear',
    '/goal edit': '<new objective>',
    '/agent bg': '<agent-name> <task>',
    '/agent cancel': '<agent-id>',
    '/agent delete': '<agent-id>',
    '/agent status': '[agent-id|--all]',
    '/mode': '[read-only|workspace-write|full-access]',
    '/model': '<model-name>',
    '/provider': '<provider-name>',
    '/skills activate': '<skill-name>',
    '/skills deactivate': '<skill-name>',
    '/skills enable': '<skill-name>',
    '/skills disable': '<skill-name>',
    '/context limit': '<tokens>',
    '/export': '<path> [--session <id>] [--tools] [--force]',
    '/image': '<path>',
    '/temperature': '<value|off|on>',
    '/thinking': '<minimal|low|medium|high|off>',
    '/sessions clone': '[session-id]',
    '/sessions rename': '<name>',
    '/sessions resume': '<session-id>',
    '/sessions delete': '<session-id>',
    '/mcp add': '<name> <command|url>',
    '/mcp login': '<name> [--no-browser]',
    '/mcp logout': '<name>',
    '/mcp remove': '<name>',
    '/mcp resources': '[server]',
    '/mcp reconnect': '<name>',
    '/sandbox profile': '<name>',
    '/replay show': '<id>',
    '/replay tail': '<id> [n]',
    '/replay delete': '<id> | all',
}


class _SlashCompleter(Completer):
    """Slash-command completer that preserves draft tail.

    Two behaviors that matter for the "typed prose first, then prepended
    a slash command" workflow:

    - Exact match of an arg-taking command (e.g. ``/agent bg``) yields a
      display-only hint that inserts nothing. The previous version
      inserted the literal hint string (`` <agent-name> <task>``) into
      the buffer, which collided with any draft after the cursor.
    - Prefix completion of an arg-taking command appends a trailing
      space unless the cursor is already followed by whitespace. This
      keeps ``/ageplease refactor`` → ``/agent please refactor`` instead
      of the broken ``/agentplease refactor``.
    - The hint does **not** suppress subcommand completions. A command
      can be both arg-taking and a prefix of its own subcommands —
      ``/goal <objective>`` alongside ``/goal show``, ``/goal pause``,
      … — and returning after the hint hid every one of those. Only
      ``/goal`` and ``/image`` have that shape today, which is why the
      breakage was invisible next to ``/mcp`` and ``/replay`` (no hint
      entry, so they never took the early return).

    ``values`` maps a command to a function that returns its possible values
    as ``(value, description)``. It runs on every key, so it must not use the
    network.
    """

    def __init__(
        self, values: Mapping[str, Callable[[], list[tuple[str, str]]]] | None = None,
    ) -> None:
        self._values = values or {}

    def _value_completions(self, text_before: str, text_after: str):
        for cmd, get_values in self._values.items():
            typed = text_before[len(cmd) + 1:]
            if not text_before.startswith(cmd + ' ') or ' ' in typed:
                continue
            try:
                values = get_values()
            except Exception:
                return  # completion is a help: it must not break the prompt
            space = ' ' if text_after and not text_after[0].isspace() else ''
            for value, description in values:
                # A value can come from a file that someone else wrote.
                if (
                    value.startswith(typed) and value != typed
                    and value.isprintable() and ' ' not in value
                ):
                    yield Completion(
                        text=value + space,
                        start_position=-len(typed),
                        display=value,
                        display_meta=description[:60],
                    )

    def get_completions(self, document, complete_event):
        text_before = document.text_before_cursor
        if not text_before.startswith('/'):
            return

        text_after = document.text_after_cursor
        stripped = text_before.rstrip()

        # Exact match → display-only hint. Inserting ``''`` keeps the
        # popup informational without rewriting the buffer.
        showed_hint = stripped in _SLASH_COMMAND_HINTS
        if showed_hint:
            hint = _SLASH_COMMAND_HINTS[stripped]
            yield Completion(
                text='',
                start_position=0,
                display=hint,
                display_meta='arg',
            )

        # Prefix completion for command names. Fall through after the
        # hint so subcommands stay reachable, but skip re-offering the
        # exact command the hint just described.
        for cmd in _SLASH_COMMANDS:
            if not cmd.startswith(text_before):
                continue
            if showed_hint and cmd == stripped:
                continue
            takes_args = cmd in _SLASH_COMMAND_HINTS
            needs_space = takes_args and not (
                text_after and text_after[0].isspace()
            )
            suffix = ' ' if needs_space else ''
            yield Completion(
                text=cmd + suffix,
                start_position=-len(text_before),
                display_meta=COMMAND_SUMMARIES.get(cmd),
            )

        yield from self._value_completions(text_before, text_after)
