"""Top-level entry: ``resolve_all_hook_rules`` + ``prepare_user_turn``.

These two functions are what ``agent.chat()`` and the CLI subcommands
actually call. Everything underneath — parser, payload adapter,
dispatcher, attachment helpers — is composed here into a single
``PreparedUserTurn`` value the chat loop can act on without thinking
about hook plumbing.
"""

from __future__ import annotations

from pathlib import Path

from ..models import (
    LoadedPlugin,
    ParsedHookRule,
    PluginWarning,
    PreparedTurnMessage,
    PreparedUserTurn,
)
from ._attachments import _attachment_to_message
from ._dispatcher import PluginHookDispatcher
from ._parser import ClaudeHooksParser
from ._payload import ClaudeHookPayloadAdapter


def resolve_plugin_hook_rules(
    plugin: LoadedPlugin,
) -> tuple[list[ParsedHookRule], list[PluginWarning], list[str]]:
    """Parse one plugin's hook specs. Returns ``(rules, warnings, failures)``.

    ``failures`` holds one reason per hooks source that failed **as a whole**
    (#760): a declared file that does not exist, a file that cannot be read or
    is not JSON, a top level that is not an object, an unknown contract or one
    that disagrees with the entries. Each reason is also among the warnings. A
    skipped rule is a warning only, so a hooks file written for Claude Code
    with events agentao lacks still loads.
    """
    parser = ClaudeHooksParser()
    rules: list[ParsedHookRule] = []
    warnings: list[PluginWarning] = []
    failures: list[str] = []
    for spec in plugin.hook_specs:
        if isinstance(spec, str):
            # File path reference.
            hook_path = (plugin.root_path / spec).resolve()
            if hook_path.is_file():
                got, warns, fatal = parser.parse_file_checked(
                    hook_path,
                    plugin_name=plugin.name,
                    plugin_root=str(plugin.root_path),
                )
            else:
                fatal = f"Hooks file not found: {hook_path}"
                got, warns = [], [
                    PluginWarning(plugin_name=plugin.name, message=fatal, field="hooks")
                ]
        elif isinstance(spec, dict):
            # Inline hooks dict.
            got, warns, fatal = parser.parse_dict_checked(
                spec, plugin_name=plugin.name, plugin_root=str(plugin.root_path),
            )
        else:
            continue
        rules.extend(got)
        warnings.extend(warns)
        if fatal is not None:
            failures.append(fatal)
    return rules, warnings, failures


def resolve_all_hook_rules(
    plugins: list[LoadedPlugin],
) -> tuple[list[ParsedHookRule], list[PluginWarning]]:
    """Collect and parse hook rules from all loaded plugins.

    Returns ``(rules, warnings)``. A whole-file failure is a warning here; the
    plugin loader (``embedding/plugins/register.py``) uses
    :func:`resolve_plugin_hook_rules` and refuses it.
    """
    all_rules: list[ParsedHookRule] = []
    all_warnings: list[PluginWarning] = []
    for plugin in plugins:
        rules, warnings, _failures = resolve_plugin_hook_rules(plugin)
        all_rules.extend(rules)
        all_warnings.extend(warnings)
    return all_rules, all_warnings


def prepare_user_turn(
    *,
    user_message: str,
    plugins: list[LoadedPlugin],
    session_id: str | None = None,
    cwd: Path | None = None,
) -> PreparedUserTurn:
    """Run UserPromptSubmit hooks and build a PreparedUserTurn.

    This is the single entry point that ``agent.chat()`` should call
    before processing the user's message.
    """
    rules, _warnings = resolve_all_hook_rules(plugins)
    ups_rules = [r for r in rules if r.event == "UserPromptSubmit" and r.is_supported]

    if not ups_rules:
        # No hooks — fast path.
        return PreparedUserTurn(
            original_user_message=user_message,
            should_query=True,
        )

    adapter = ClaudeHookPayloadAdapter()
    payload = adapter.build_user_prompt_submit(
        user_message=user_message,
        session_id=session_id,
        cwd=cwd,
    )

    dispatcher = PluginHookDispatcher(cwd=cwd)
    hook_result = dispatcher.dispatch_user_prompt_submit(
        payload=payload,
        rules=ups_rules,
    )

    # Build normalized messages.
    messages: list[PreparedTurnMessage] = []
    for attachment in hook_result.messages:
        messages.append(
            _attachment_to_message(attachment)
        )

    # Determine whether to proceed with the query.
    should_query = True
    stop_reason: str | None = None

    if hook_result.blocking_error:
        should_query = False
        stop_reason = f"Blocked by hook: {hook_result.blocking_error}"
        messages.append(
            PreparedTurnMessage(
                role="user",
                content=f"[Hook blocking error] {hook_result.blocking_error}",
                is_meta=True,
                source="hook",
            )
        )

    if hook_result.prevent_continuation:
        should_query = False
        stop_reason = stop_reason or hook_result.stop_reason or "Hook prevented continuation"

    # Inject additional contexts as meta user messages.
    for ctx in hook_result.additional_contexts:
        messages.append(
            PreparedTurnMessage(
                role="user",
                content=f"[Hook context] {ctx}",
                is_meta=True,
                source="hook",
            )
        )

    # Always include the original user message so the model sees the
    # actual prompt — unless hooks explicitly blocked continuation.
    if should_query:
        messages.append(
            PreparedTurnMessage(
                role="user",
                content=user_message,
                is_meta=False,
                source=None,
            )
        )

    return PreparedUserTurn(
        original_user_message=user_message,
        hook_attachments=hook_result.messages,
        normalized_messages=messages,
        should_query=should_query,
        stop_reason=stop_reason,
    )
