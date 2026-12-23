"""Declarative permission rule engine for tool execution control.

The hardline shell-safety scanner that pre-empts unrecoverable
operations lives in :mod:`agentao.permissions_hardline`; this module
imports its single entry point :func:`hardline_check` and wraps any
non-``None`` return into a DENY decision before rule evaluation.
"""

import copy
import functools
import re
from enum import Enum
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple, TYPE_CHECKING
from urllib.parse import urlparse

from .permissions_hardline import hardline_check
from .permissions_hardline._contexts import _position_contexts, _shell_word_normalize

if TYPE_CHECKING:
    from .host.models import ActivePermissions


class PermissionDecision(Enum):
    ALLOW = "allow"
    DENY = "deny"
    ASK = "ask"


# Maps the rule "action" string (allow/deny/ask) to the decision enum.
# Unknown actions fall through to ASK — the safe-by-default behavior the
# engine has always had.
_ACTION_TO_DECISION: Dict[str, PermissionDecision] = {
    "allow": PermissionDecision.ALLOW,
    "deny": PermissionDecision.DENY,
    "ask": PermissionDecision.ASK,
}

# Stable policy-source prefixes for ``PermissionDecisionDetail.reason``.
# Hosts and audit displays may rely on these prefixes; they are part of
# the public event contract once a ``PermissionDecisionEvent`` is emitted
# with the ``reason`` field. The ``hardline`` prefix lives in
# :mod:`.permissions_hardline` (re-exported as ``REASON_HARDLINE``).
_REASON_MODE_PRESET = "mode-preset"
_REASON_USER_RULE = "user-rule"
# Pre-check tier for spec-injected deny rules. Evaluated after
# hardline but before every other source so a per-run deny cannot be
# shadowed by a user/project ``allow:*`` or a preset ``allow:*``.
_REASON_INJECTED = "injected"


# ---------------------------------------------------------------------------
# Rule validation
# ---------------------------------------------------------------------------
#
# The engine reads exactly four keys off a rule (``tool``, ``action``,
# ``args``, ``domain``) and checks the type of none of them, so until this
# validator existed a one-word typo survived all the way to the permission
# hot path. ``{"tool": "run_shell_command", "pattern": "^git ",
# "action": "allow"}`` loses its condition — the key is ``args`` — and
# widens into a *tool-wide* allow that ``/permissions`` renders as an
# ordinary ``[✓ ALLOW]``. The type failures are not smaller, only worse
# timed: six of the seven raise ``AttributeError``/``TypeError`` out of
# :meth:`PermissionEngine.decide_detail` mid-turn, at the first tool call,
# and the seventh (``domain.allowlist`` as a string) silently degrades a
# ``deny`` to ASK.
#
# The validator is deliberately **pure**, and deliberately takes a rule
# *list* rather than a parsed JSON document: two of its three callers
# (``PermissionEngine(rules=...)`` and :meth:`add_run_rules`) are never
# handed a document at all. Document shape — ``{"rules": [...]}``, the
# top-level object check, the file path in the message — belongs to
# :mod:`agentao.embedding.permission_loader`, the only layer that reads
# documents and the only one that knows a path.

# Both key sets are closed: the engine ignores anything else in silence,
# which is exactly the failure mode above.
_LEGAL_RULE_FIELDS: Tuple[str, ...] = ("action", "args", "dialect", "domain", "tool")

# The label names a *dialect*, never an interpreter: `posix` covers Git Bash
# and the system shell, because what a regular expression can read is decided by the syntax,
# not by which interpreter was selected. A rule written for bash, applied to PowerShell text,
# neither allows nor denies the right thing — it simply fails to match, and a floor that
# fails to match reports clean.
_LEGAL_DIALECTS: Tuple[str, ...] = ("posix", "cmd", "powershell", "*")
_LEGAL_DOMAIN_FIELDS: Tuple[str, ...] = ("allowlist", "blocklist", "url_arg")

# Absence is as dangerous as a typo here: the engine's fallbacks for these
# two keys (``"*"`` and ``"ask"``) silently rewrite the rule rather than
# refuse it, so a closed key set alone would leave the escalation open.
_REQUIRED_RULE_FIELDS: Tuple[str, ...] = ("tool", "action")

# ``(index, reason)``. ``index`` is ``None`` for the one failure with no
# rule ordinal — the collection itself is not a list.
RuleError = Tuple[Optional[int], str]


class PermissionRuleError(ValueError):
    """Raised when host-supplied permission rules fail validation.

    Carries the structured ``(index, reason)`` failures so a caller that
    knows more about provenance than this module does can re-render them.
    File-sourced rules raise
    :class:`agentao.embedding.permission_loader.PermissionConfigError`
    instead, which adds the path.
    """

    def __init__(self, errors: List[RuleError], *, subject: str = "rules") -> None:
        self.errors: List[RuleError] = list(errors)
        self.subject = subject
        super().__init__(
            "Invalid permission rules:"
            + format_permission_rule_errors(self.errors, subject=subject)
        )


def _typename(value: Any) -> str:
    return type(value).__name__


def format_permission_rule_errors(
    errors: List[RuleError], *, subject: str = "rules",
) -> str:
    """Render ``(index, reason)`` pairs as an indented bullet list.

    ``subject`` names the list the indices address — ``"rules"`` for a
    file or a ``rules=`` kwarg, ``"permissions.allow"`` /
    ``"permissions.deny"`` for :meth:`PermissionEngine.add_run_rules`,
    whose two inputs are validated separately so each index stays
    meaningful to the caller that wrote them.
    """
    return "".join(
        "\n  - "
        + (f"{subject}: " if index is None else f"{subject}[{index}]: ")
        + reason
        for index, reason in errors
    )


def validate_permission_rules(rules: Any) -> List[RuleError]:
    """Validate a permission **rule list**. Returns ``[]`` when valid.

    Args:
        rules: The candidate rule list. Any object is accepted — a
            non-list is itself a reported failure, so callers never need
            a type check of their own.

    Returns:
        A list of ``(index, reason)`` pairs, one per distinct problem;
        empty means valid. ``index`` is the rule's ordinal, or ``None``
        when ``rules`` is not a list at all.
    """
    if not isinstance(rules, list):
        return [(None, f"expected a list of rules, got {_typename(rules)}")]
    errors: List[RuleError] = []
    for index, rule in enumerate(rules):
        errors.extend((index, reason) for reason in _rule_errors(rule))
    return errors


def _require_valid_rules(rules: Any, *, subject: str = "rules") -> None:
    """Raise :class:`PermissionRuleError` if ``rules`` does not validate."""
    errors = validate_permission_rules(rules)
    if errors:
        raise PermissionRuleError(errors, subject=subject)


def _rule_errors(rule: Any) -> List[str]:
    if not isinstance(rule, dict):
        return [f"rule must be an object, got {_typename(rule)}"]
    reasons: List[str] = []
    # Presence, not just type. ``configuration.md`` §4 marks both fields
    # required, and the engine's defaults for a *missing* key are exactly
    # the widening this validator exists to stop: ``rule.get("tool", "*")``
    # turns ``{"action": "allow"}`` into an allow-**everything** rule, and
    # ``rule.get("action", "ask")`` quietly re-labels a rule the author
    # meant as a deny.
    for required in _REQUIRED_RULE_FIELDS:
        if required not in rule:
            reasons.append(
                f"missing required field {required!r}"
                + (
                    " (use {\"tool\": \"*\"} for a deliberate wildcard)"
                    if required == "tool" else ""
                )
            )
    # ``key=repr`` because a host can pass a dict with non-string keys,
    # and sorting those against ``str`` raises TypeError.
    for key in sorted((k for k in rule if k not in _LEGAL_RULE_FIELDS), key=repr):
        reasons.append(
            f"unknown field {key!r} "
            f"(allowed: {', '.join(_LEGAL_RULE_FIELDS)})"
        )
    if "tool" in rule and not isinstance(rule["tool"], str):
        reasons.append(f"'tool' must be a string, got {_typename(rule['tool'])}")
    if "action" in rule:
        reasons.extend(_action_errors(rule["action"]))
    if "args" in rule:
        reasons.extend(_args_errors(rule["args"]))
    if "domain" in rule:
        reasons.extend(_domain_errors(rule["domain"]))
    if "dialect" in rule:
        reasons.extend(_dialect_errors(rule["dialect"]))
    return reasons


def _dialect_errors(dialect: Any) -> List[str]:
    if not isinstance(dialect, str):
        return [f"'dialect' must be a string, got {_typename(dialect)}"]
    if dialect.lower() not in _LEGAL_DIALECTS:
        return [
            f"unknown dialect {dialect!r} (allowed: {', '.join(_LEGAL_DIALECTS)})"
        ]
    return []


def rule_matches_dialect(rule: Dict[str, Any], dialect: Optional[str]) -> bool:
    """Whether a rule applies to the dialect this call will run in.

    An unlabelled rule matches everything, which keeps every rule written before the label
    existed working exactly as it did. That permissiveness is the reason for the other half
    of the label: an unlabelled rule carrying an ``args.command`` condition is *unspecified*
    rather than universal, and :func:`unspecified_shell_rules` names every one of them so
    selecting PowerShell reports them instead of applying them silently.

    A *labelled* rule against an **unknown** dialect does not match. The label is its author
    saying "this pattern is written for that language"; when nothing has said which language
    this call runs in, applying it anyway is the same guess in the other direction — and an
    ``allow`` labelled ``powershell`` would then grant every call on a POSIX host, which is
    the failure the label exists to prevent. ``dialect`` is ``None`` for every tool that is
    not the shell and for a spec that could not be resolved.
    """
    label = rule.get("dialect")
    if not isinstance(label, str) or label == "*":
        return True
    return dialect is not None and label.lower() == dialect.lower()


def unspecified_shell_rules(rules: Any) -> List[Tuple[int, Dict[str, Any]]]:
    """The rules whose syntax is unknown, which selecting PowerShell makes ambiguous.

    A rule that matches on ``args.command`` was written against *some* shell's syntax, and
    which one is not recorded anywhere. On POSIX and cmd it keeps working, because that is
    what it has always done and nothing here breaks configurations that predate the label.
    On PowerShell there is no safe reading: applying it is applying a pattern to a language
    it was not written for, and skipping it silently drops a rule its author is relying on.

    So they are named and reported — see
    ``agentao.embedding.permission_loader._warn_on_unlabelled_shell_rules``, the one caller.
    Refusing the interpreter over them would make PowerShell unreachable for almost everyone,
    since an unlabelled command rule is the ordinary kind.
    """
    offenders: List[Tuple[int, Dict[str, Any]]] = []
    if not isinstance(rules, list):
        return offenders
    for index, rule in enumerate(rules):
        if not isinstance(rule, dict) or "dialect" in rule:
            continue
        args = rule.get("args")
        if isinstance(args, dict) and "command" in args:
            offenders.append((index, rule))
    return offenders


def _action_errors(action: Any) -> List[str]:
    if not isinstance(action, str):
        return [f"'action' must be a string, got {_typename(action)}"]
    # Case-insensitive by contract (docs/reference/configuration.md §4);
    # unknown values are rejected rather than silently treated as "ask",
    # which is what left ``{"action": "alow"}`` inert.
    if action.lower() not in _ACTION_TO_DECISION:
        return [
            f"'action' must be one of {', '.join(_ACTION_TO_DECISION)} "
            f"(case-insensitive), got {action!r}"
        ]
    return []


def _args_errors(args: Any) -> List[str]:
    if not isinstance(args, dict):
        return [f"'args' must be an object, got {_typename(args)}"]
    reasons: List[str] = []
    for key in sorted(args, key=repr):
        if not isinstance(key, str):
            reasons.append(f"'args' keys must be strings, got {_typename(key)}")
        elif not isinstance(args[key], str):
            reasons.append(
                f"'args.{key}' must be a regex string, got {_typename(args[key])}"
            )
    return reasons


def _domain_errors(domain: Any) -> List[str]:
    if not isinstance(domain, dict):
        return [f"'domain' must be an object, got {_typename(domain)}"]
    reasons: List[str] = []
    for key in sorted((k for k in domain if k not in _LEGAL_DOMAIN_FIELDS), key=repr):
        reasons.append(
            f"unknown field {key!r} under 'domain' "
            f"(allowed: {', '.join(_LEGAL_DOMAIN_FIELDS)})"
        )
    if "url_arg" in domain and not isinstance(domain["url_arg"], str):
        reasons.append(
            f"'domain.url_arg' must be a string, got {_typename(domain['url_arg'])}"
        )
    for field in ("allowlist", "blocklist"):
        if field not in domain:
            continue
        entries = domain[field]
        # A bare string here is the quiet one: ``_domain_matches`` iterates
        # it character by character, nothing matches, and the rule stops
        # firing — a deny degrades to ASK with no error anywhere.
        if not isinstance(entries, list):
            reasons.append(
                f"'domain.{field}' must be a list of strings, got "
                f"{_typename(entries)}"
            )
            continue
        for position, entry in enumerate(entries):
            if not isinstance(entry, str):
                reasons.append(
                    f"'domain.{field}[{position}]' must be a string, got "
                    f"{_typename(entry)}"
                )
    return reasons


class PermissionDecisionDetail:
    """Structured outcome of one permission evaluation.

    Carries enough information for the runtime to build a public
    :class:`PermissionDecisionEvent` without coupling the
    :class:`PermissionEngine` directly to event delivery. ``decision``
    is the existing enum; ``matched_rule`` is a JSON-safe shallow copy
    of the rule that matched (or ``None`` for the no-rule fallback);
    ``reason`` is a stable, redactable string the projection layer can
    surface to hosts.
    """

    __slots__ = ("decision", "matched_rule", "reason")

    def __init__(
        self,
        decision: PermissionDecision,
        matched_rule: Optional[Dict[str, Any]] = None,
        reason: Optional[str] = None,
    ) -> None:
        self.decision = decision
        self.matched_rule = matched_rule
        self.reason = reason


class PermissionMode(Enum):
    READ_ONLY = "read-only"
    WORKSPACE_WRITE = "workspace-write"
    FULL_ACCESS = "full-access"
    PLAN = "plan"  # Internal: read-only writes, safe shell commands allowed


def _parse_permission_mode(value: Any) -> PermissionMode:
    """Return the :class:`PermissionMode` a host-facing argument names.

    The public contract spells a mode as its string value — the same
    ``Literal`` that ``ActivePermissions.mode`` and
    ``PermissionDecisionEvent.mode`` carry — so a host never needs the enum.
    The enum itself is still accepted, for callers that already pass it.

    Raises ``ValueError`` for an unknown string and ``TypeError`` for any
    other type, rather than treating either as "no change".
    """
    if isinstance(value, PermissionMode):
        return value
    if isinstance(value, str):
        try:
            return PermissionMode(value)
        except ValueError:
            valid = ", ".join(repr(m.value) for m in PermissionMode)
            raise ValueError(
                f"unknown permission mode {value!r}; expected one of {valid}"
            ) from None
    raise TypeError(
        "permission mode must be a str or PermissionMode, "
        f"not {type(value).__name__}"
    )


def is_plan_mode(engine: Any) -> bool:
    """Whether ``engine`` is in PLAN. The one test for "are we planning".

    ``False`` without an engine: nothing restricts the call then. ``True`` when
    ``active_mode`` raises: an engine that cannot say must restrict the turn,
    not end it (as in ``ToolRunner.readonly_active``).
    """
    try:
        mode = getattr(engine, "active_mode", None)
    except Exception:
        return True
    return mode is PermissionMode.PLAN


#: The modes ``permission_mode=`` accepts at construction. ``plan`` is left
#: out on purpose: planning is a phase a session enters and leaves, not a
#: starting posture. A host switches to it with ``set_permission_mode``.
_CONSTRUCTION_PERMISSION_MODES = (
    PermissionMode.READ_ONLY,
    PermissionMode.WORKSPACE_WRITE,
    PermissionMode.FULL_ACCESS,
)


def _parse_construction_permission_mode(value: Any) -> PermissionMode:
    """:func:`_parse_permission_mode`, restricted to the construction modes.

    Used by ``Agentao(permission_mode=)`` and
    ``build_from_environment(permission_mode=)``. ``"plan"`` (or
    ``PermissionMode.PLAN``) raises ``ValueError``: plan mode is entered
    after construction.
    """
    mode = _parse_permission_mode(value)
    if mode not in _CONSTRUCTION_PERMISSION_MODES:
        valid = ", ".join(repr(m.value) for m in _CONSTRUCTION_PERMISSION_MODES)
        raise ValueError(
            f"permission_mode={mode.value!r} is not accepted at construction; "
            f"expected one of {valid}. To enter plan mode, call "
            "set_permission_mode('plan') on the agent."
        )
    return mode


def _saved_permission_mode(
    settings: Mapping[str, Any], *, path: Optional[Path] = None,
) -> Tuple[PermissionMode, Optional[str]]:
    """The CLI's saved project mode, and why it fell back, if it did.

    Returns ``(mode, fallback_reason)``. A missing key is the default with no
    reason. ``plan`` and anything that is not a construction mode fall back to
    ``workspace-write`` with a reason: a session does not start in plan mode,
    and leaving plan mode must not lead back to it (#675). Private: it
    is the CLI's reading of its settings file, shared by the CLI's four
    readers so they cannot disagree, not an engine API.
    """
    default = PermissionMode.WORKSPACE_WRITE
    if "mode" not in settings:
        return default, None
    value = settings["mode"]
    where = path or "the project settings"
    if value in (PermissionMode.PLAN.value, PermissionMode.PLAN):
        return default, f"Plan mode in {where} was ignored. Enter it with /plan."
    try:
        return _parse_construction_permission_mode(value), None
    except (ValueError, TypeError):
        return default, f'invalid config value {value!r} for "mode" in {where}'


def _extract_domain(url: str) -> Optional[str]:
    """Extract and normalize the hostname from a URL for domain matching.

    Returns lowercase hostname (no port), or None if parsing fails.
    Handles missing scheme by prepending https://.
    """
    if not url:
        return None
    # urlparse needs a scheme to correctly identify the hostname
    if "://" not in url:
        url = "https://" + url
    try:
        parsed = urlparse(url)
        hostname = parsed.hostname  # lowercase, no port, no userinfo
        return hostname if hostname else None
    except Exception:
        return None


# Shell-rc and credential-file writes via redirection / mover utilities.
# Mode-scoped to ``workspace-write`` and emits ASK — installers (Homebrew,
# pyenv, rustup) and devops scripts legitimately edit these files.
# ``full-access`` deliberately doesn't carry this rule: that mode promises
# literal full access, and disk-wipe-class attacks already trip the hardline
# floor.
#
# Known coverage gap (a ``bashlex`` pass would close it): variable
# indirection (``dst=~/.bashrc; echo X > "$dst"``), process-substitution
# wrappers, and literal expanded paths (``/Users/<u>/.bashrc``) that need
# user enumeration to detect.
_SHELL_SENSITIVE_FILE_RE = (
    r"(?:~|\$HOME|\$\{HOME\})/"
    r"\.(?:bashrc|zshrc|profile|bash_profile|zprofile|netrc|pgpass|npmrc|pypirc)"
    # Strict terminator — ``\b`` would match ``~/.bashrc.bak`` and
    # ``~/.bashrc-old`` because ``c`` ↔ ``.``/``-`` is a word boundary.
    r"(?=\s|[;|&)>'\"<]|$)"
)

_SHELL_SENSITIVE_WRITE_RE = "(?:" + "|".join([
    # Redirect (``>``, ``>>``, optional space). ``re.search`` finds the ``>``
    # anywhere in the command, so an FD prefix like ``2>`` is handled
    # without an explicit token here.
    rf">>?\s*{_SHELL_SENSITIVE_FILE_RE}",
    rf"\btee\b(?:\s+-\S+)*\s+{_SHELL_SENSITIVE_FILE_RE}",
    rf"\b(?:cp|mv)\b(?:\s+-\S+)*\s+\S+\s+{_SHELL_SENSITIVE_FILE_RE}",
    # Require the literal ``-i`` / ``-i.bak`` token before the file. Lazy
    # ``\S+`` quantifiers let the engine backtrack to the trailing file.
    rf"\bsed\b(?:\s+\S+)*?\s+-i(?:\.\S+)?(?:\s+\S+)*?\s+{_SHELL_SENSITIVE_FILE_RE}",
]) + ")"


def _domain_matches(hostname: str, patterns: List[str]) -> bool:
    """Check if hostname matches any pattern in the list.

    Pattern semantics:
    - Leading dot (e.g. ".github.com"): suffix match — matches
      "github.com" and "api.github.com" but not "notgithub.com".
    - No leading dot (e.g. "r.jina.ai"): exact match only.
    """
    for pattern in patterns:
        pattern_lower = pattern.lower()
        if pattern_lower.startswith("."):
            # Suffix match: ".github.com" matches "github.com" and "x.github.com"
            bare = pattern_lower[1:]  # "github.com"
            if hostname == bare or hostname.endswith(pattern_lower):
                return True
        else:
            # Exact match
            if hostname == pattern_lower:
                return True
    return False


# Tools whose ``file_path`` argument names a file, so a ``deny`` / ``ask``
# ``file_path`` rule on them is matched against the path's resolved spellings
# as well as the raw string (:meth:`PermissionEngine._path_candidates`).
_PATH_ARG_TOOLS = frozenset({"read_file", "write_file", "replace"})


# What a pattern that cannot be compiled raises. ``re.error`` alone missed two:
# ``a{99999999999}`` raises OverflowError and deep nesting RecursionError, and
# either one escaped ``decide()`` and ended every turn that called the tool.
# All three take the documented fallback, literal equality.
_BAD_PATTERN_ERRORS = (re.error, OverflowError, RecursionError)


def _arg_matches(pattern: str, value: str, *, ignore_case: bool = False) -> bool:
    try:
        flags = re.IGNORECASE if ignore_case else 0
        return re.search(pattern, value, flags) is not None
    except _BAD_PATTERN_ERRORS:
        if ignore_case:
            return pattern.casefold() == value.casefold()
        return pattern == value


_SHELL_TOOL = "run_shell_command"

# POSIX characters that, unquoted and unescaped, join a second command
# (``;`` ``&`` ``|`` newline), redirect (``<`` ``>``), open a subshell or a
# process substitution (``(`` ``)``), or expand when the command runs (``$``,
# a backtick, a glob). Brace expansion is checked separately: ``{`` and ``}``
# alone are text (``stash@{0}``), and only a group holding ``,`` or ``..``
# expands.
_POSIX_UNQUOTED_SYNTAX = frozenset(";&|<>()\n\r$`*?[]")
# Inside double quotes only expansion is live.
_POSIX_DOUBLE_QUOTED_SYNTAX = frozenset("$`")
# PowerShell and cmd are checked without reading their quoting: any of these
# characters anywhere makes the command not simple. ``$`` expands inside a
# PowerShell double-quoted string, and cmd's quoting does not stop ``%`` or
# ``!`` expansion, so a quote-aware reading would buy little.
_POWERSHELL_SYNTAX = frozenset(";&|<>(){}$@`\n\r")
_CMD_SYNTAX = frozenset("&|<>()^%!\n\r")


# ``NAME=value cmd`` sets a variable for the command it prefixes, and
# ``PAGER='sh -c …' git log`` runs what the variable names. The reserved
# words ``!`` and ``time [-p]`` may come before the assignment, and a line
# continuation (backslash-newline) is removed before the shell reads words.
_POSIX_ASSIGNMENT_PREFIX = re.compile(
    r"(?:[ \t]*(?:!|time|-p)(?=[ \t]))*[ \t]*[A-Za-z_][A-Za-z0-9_]*\+?="
)


def _posix_command_is_simple(command: str) -> bool:
    if _POSIX_ASSIGNMENT_PREFIX.match(command.replace("\\\n", "")):
        return False
    contexts, escaped = _position_contexts(command)
    # One entry per open unquoted ``{``: whether it holds ``,`` or ``..`` at
    # its own level, which is what makes bash expand it.
    brace_groups: List[bool] = []
    for i, c in enumerate(command):
        if i in escaped:
            continue
        ctx = contexts[i]
        if ctx is None:
            if c in _POSIX_UNQUOTED_SYNTAX:
                return False
            if c == "{":
                brace_groups.append(False)
            elif c == "}" and brace_groups:
                if brace_groups.pop():
                    return False
            elif brace_groups and (
                c == ","
                or (
                    c == "."
                    and i + 1 < len(command)
                    and command[i + 1] == "."
                    and contexts[i + 1] is None
                    and i + 1 not in escaped
                )
            ):
                brace_groups[-1] = True
        elif ctx == '"':
            if c in _POSIX_DOUBLE_QUOTED_SYNTAX:
                return False
        elif ctx != "'":
            # Inside a ``$(...)`` or backtick substitution.
            return False
    return True


def _powershell_command_is_simple(command: str) -> bool:
    # ``--%`` stops PowerShell's parsing: the rest goes to the program as-is,
    # with cmd-style ``%VAR%`` expansion.
    return not (set(command) & _POWERSHELL_SYNTAX) and "--%" not in command


def shell_command_is_simple(command: str, dialect: Optional[str]) -> bool:
    """Whether *command* is one command whose text is what runs.

    A pattern in an ``allow`` rule can only vouch for the text it reads. Text
    that chains a second command, redirects, opens a subshell or expands when
    the shell runs it holds something the pattern never saw: ``^git `` matches
    ``git status && curl … | sh`` and ``git log $(…)``. Such a command is not
    simple, and a custom ``allow`` rule on ``args.command`` does not apply to
    it (:meth:`PermissionEngine.decide_detail`).

    The check reads *dialect*'s syntax. POSIX quoting is honoured: ``;`` inside
    quotes is text, ``$`` inside double quotes is not. PowerShell and cmd are
    checked by character, without reading quotes. An unknown dialect (``None``
    or ``"unknown"``) must pass all three checks.
    """
    d = (dialect or "unknown").lower()
    if d == "posix":
        return _posix_command_is_simple(command)
    if d == "powershell":
        return _powershell_command_is_simple(command)
    if d == "cmd":
        return not (set(command) & _CMD_SYNTAX)
    return (
        _posix_command_is_simple(command)
        and _powershell_command_is_simple(command)
        and not (set(command) & _CMD_SYNTAX)
    )


# A program's ``.exe`` / ``.com`` / ``.cmd`` / ``.bat`` suffix, only on a word
# in command position (the start, or after ``;`` ``&`` ``|`` ``(`` or a newline):
# stripped from an argument it would turn ``curl x.com`` into ``curl x`` and
# fire a ``deny`` whose negative lookahead was meant to spare that URL.
# The program word may not run past a separator, or ``;a;a;a…`` would be
# rescanned from every ``;`` (quadratic).
_EXE_SUFFIX = re.compile(r"(?i)((?:^|[;&|(\n])[ \t]*[^\s;&|()]*?\w)\.(?:exe|com|cmd|bat)(?=\s|$)")
_WHITESPACE_RUN = re.compile(r"[ \t]+")
# A program's directory, on a word in command position (as for
# ``_EXE_SUFFIX``), so ``ls && /usr/bin/git push`` reads ``ls && git push``.
_PROGRAM_DIRECTORY = re.compile(r"((?:^|[;&|(\n])[ \t]*)[^\s;&|()]*[/\\](?=[^\s;&|()])")
# A quoted program path in command position, which may hold spaces:
# ``"C:\Program Files\Git\bin\git.exe" push``, also after ``&&``. Its
# directory has to go before the quotes do, or the space splits the program
# word. Each scan stops at the next quote, so it stays linear.
_QUOTED_PROGRAM = re.compile(
    r"""((?:^|[;&|(\n])[ \t]*(?:[&@][ \t]*)?)(["'])[^"'\n]*[/\\]([^"'/\\\n]+)\2"""
)
# PowerShell's ``&`` call operator and cmd's ``@`` (echo off) before the
# program: ``& git push`` and ``@git push`` run ``git push``.
_LEADING_CALL_OPERATOR = re.compile(r"^[ \t]*[&@][ \t]*")
# ``git --no-pager`` in command position. The presets allow it before a
# read-only subcommand, so a ``deny`` / ``ask`` on ``^git show`` must see
# ``git --no-pager show`` too, or the preset would grant what the rule stops.
_GIT_NO_PAGER = re.compile(r"(?i)((?:^|[;&|(\n])[ \t]*git)(?:[ \t]+--no-pager(?=[ \t]))+")


def _canonical_tail(text: str) -> str:
    text = _WHITESPACE_RUN.sub(" ", text).lstrip(" \t")
    text = _PROGRAM_DIRECTORY.sub(r"\1", text)
    return _EXE_SUFFIX.sub(r"\1", text)


def _posix_reading(command: str) -> str:
    try:
        # A backslash-newline is a line continuation: bash drops both.
        posix, _ = _shell_word_normalize(command.replace("\\\n", ""))
    except Exception:  # a deny check must never raise
        posix = command
    return _canonical_tail(posix.replace("^", ""))


def _windows_reading(command: str) -> str:
    # cmd escapes with ``^``, PowerShell with a backtick.
    # Line continuations first: cmd drops ``^`` + newline, PowerShell reads
    # a backtick + newline as a space.
    text = re.sub(r"\^\r?\n", "", command)
    text = re.sub(r"`\r?\n", " ", text)
    text = text.replace('"', "").replace("'", "").replace("^", "").replace("`", "")
    return _canonical_tail(_LEADING_CALL_OPERATOR.sub("", text, count=1))


def _compute_shell_command_canonicals(command: str) -> Tuple[str, ...]:
    sources = [command]
    unquoted = _QUOTED_PROGRAM.sub(r"\1\3", command)
    if unquoted != command:
        sources.append(unquoted)
    out: List[str] = []
    for source in sources:
        for text in (_posix_reading(source), _windows_reading(source)):
            for spelling in (text, _GIT_NO_PAGER.sub(r"\1", text)):
                if spelling != command and spelling not in out:
                    out.append(spelling)
    return tuple(out)


# The cache holds the command strings themselves, and a shell command can carry
# a whole file in a heredoc, so only short commands are cached: 256 entries of
# at most 4 KiB each.
_CANONICALS_CACHE_MAX_CHARS = 4096
_shell_command_canonicals_cached = functools.lru_cache(maxsize=256)(
    _compute_shell_command_canonicals
)


def _shell_command_canonicals(command: str) -> List[str]:
    """Spellings of *command* with the ways around a ``deny`` taken out.

    ``g''it push``, ``"git" push``, ``g\\it push``, cmd's ``g^it push`` and
    PowerShell's ``g`it push`` all run ``git push``, as do ``git.exe push``,
    ``/usr/bin/git push``, ``C:\\Tools\\git.exe push``,
    ``"C:\\Program Files\\Git\\bin\\git.exe" push``, ``& git push``,
    ``@git push``, `` git push``, ``git  push`` and
    ``git --no-pager push``. A ``deny`` / ``ask``
    pattern is matched against these as well as the raw text. Two readings,
    because a backslash is an escape in POSIX and a path separator on
    Windows. The results are never run, and never matched by an ``allow``:
    matching more spellings would grant more. Cached, because every shell
    ``deny`` / ``ask`` rule asks for the same command's spellings.
    """
    if len(command) > _CANONICALS_CACHE_MAX_CHARS:
        return list(_compute_shell_command_canonicals(command))
    return list(_shell_command_canonicals_cached(command))


def _shell_command_canonical(command: str) -> str:
    """The POSIX reading of :func:`_shell_command_canonicals`."""
    return _posix_reading(command)


def _rule_vouches_for_shell_command(rule: Dict[str, Any], tool_name: str) -> bool:
    """An ``allow`` (custom or preset) that granted a shell call because of its command text."""
    if tool_name != _SHELL_TOOL:
        return False
    if str(rule.get("action", "ask")).lower() != "allow":
        return False
    args = rule.get("args")
    return isinstance(args, dict) and "command" in args


# The presets' shell deny: a recursive force ``rm`` in any flag spelling
# (``-rf``, ``-fr``, ``-r -f``, ``--recursive --force`` or GNU's abbreviations
# such as ``--rec --forc``, within one command),
# ``sudo``, ``mkfs`` and ``dd if=``. Matched without case, like every shell
# deny pattern (:meth:`PermissionEngine._matches`). Each lookahead stops at the
# end of the command or at the next ``rm``, so ``rm rm rm …`` stays linear,
# and a flag is checked with a lookahead before it is consumed, so a long
# ``-rrrr…`` word is not backtracked over once per split point. ``--rm``
# (``docker run --rm``) is an option, not the ``rm`` program.
# ``rm`` as a word of its own: not ``--rm`` (``docker run --rm``), not the last
# part of a path (``build/rm``). A path such as ``/bin/rm -rf`` is still caught,
# because a deny is also matched against the command with the program's
# directory taken out (``_shell_command_canonicals``). The scan for the flags
# stops at the end of the command or at the next such ``rm``, which keeps
# ``rm rm rm …`` linear without letting ``rm -r build/rm -f`` cut it short.
_RM_WORD = r"(?<![^\s;&|(])rm(?![^\s;&|)])"
_RM_ARGS = rf"(?:(?!{_RM_WORD})[^;&|\n])*"
_PRESET_SHELL_DENY_RE = (
    _RM_WORD +
    rf"(?={_RM_ARGS}\s(?:-(?=[a-z]*r)[a-z]+|--r[a-z]*)(?=[\s;&|()<>]|$))"
    rf"(?={_RM_ARGS}\s(?:-(?=[a-z]*f)[a-z]+|--f[a-z]*)(?=[\s;&|()<>]|$))"
    r"|sudo\s|mkfs|dd\s+if="
)

# Shell commands both ``workspace-write`` and ``plan`` run without asking.
# Anything that does not match falls through to the mode's own ASK / DENY,
# so leaving a command out costs a prompt, never access. Every clause below
# closes a way a "read-only" command was made to run or write something:
#
#  - Command names end at a space or the end of the string, not ``\b``:
#    ``\b`` lets ``cat-tool`` and ``git statusx`` through. The lookahead
#    consumes nothing, so the newline ban in the tail still applies.
#  - No shell operators, substitution, redirects or newlines (``; & | ` $ < >``),
#    no parentheses (PowerShell runs ``echo (Set-Content x y)``'s argument
#    as a command), and no quotes, backslashes or glob/brace characters: ``--out""put=x``
#    and ``--out\put=x`` reach git as ``--output=x``, and ``git diff *``
#    picks up a file the model named ``--output=x``. A command using any
#    of them asks.
#  - git: subcommands that cannot mutate state, and none of ``--output``
#    (writes anywhere), ``--ext-diff`` / ``--textconv`` (run configured
#    programs). The lookahead matches prefixes because git accepts a unique
#    abbreviation of a long option (``--ext`` runs the external diff).
#    ``--no-pager`` is the only global option allowed before the subcommand:
#    the shell tool's description asks for it, and it only stops git from
#    starting a program. ``-c`` can configure one.
#  - ``env`` runs its argument (``env sh -c ...``) and ``file -C`` writes a
#    magic file, so neither is here. ``find`` is not either (``-delete``,
#    ``-exec``).
#
# Drivers already present in git configuration can still run from
# ``git status`` / ``git diff`` (a clean filter, a textconv on ``git log -p``);
# this list keeps the model from *adding* one, through the protected-path
# rules below, and does not claim more.
_SHELL_READ_ONLY_ALLOW_RE = (
    r"^(?:"
    r"git[ \t]+(?:--no-pager[ \t]+)?"
    r"(?:status|log|diff|show|stash[ \t]+list|shortlog|describe|blame"
    r"|ls-files|ls-tree|rev-parse|config[ \t]+--get[a-z-]*)(?=[ \t]|$)"
    r"(?![^\n]*--(?:ext|textc|out))"
    r"|(?:ls|cat|echo|pwd|which|head|tail|wc|diff|grep|du|df|ps)(?=[ \t]|$)"
    r")"
    r"[^;&|`$<>()\n\r'\"\\*?\[\]{}]*\Z"
)

# Write targets that ask in ``workspace-write``: a ``.git`` directory or file
# (submodules and worktrees included) and ``.agentao``, at any depth.
# Case-insensitive: on macOS's and Windows' default filesystems ``.GIT/config``
# is ``.git/config``, and resolving a path does not fold its case. Either
# separator: on Windows a path outside the project has only ``\`` spellings.
_PROTECTED_WRITE_PATH_RE = r"(?i)(?:^|[/\\])\.(?:git|agentao)(?:[/\\]|$)"

# Credential files that ask in ``workspace-write``, at any depth: ``.env`` and
# its variants, and ``*.pem`` / ``*.key``. A write can replace a key or plant
# a variable the next run loads. ``.env.example`` / ``.sample`` / ``.template``
# / ``.dist`` are templates committed without secrets, so they stay allowed.
# Either separator, because the raw ``file_path`` is matched too and on
# Windows that may use ``\``.
_CREDENTIAL_WRITE_PATH_RE = (
    r"(?i)(?:^|[/\\])\.env(?:\.(?!(?:example|sample|template|dist)$)[^/\\]+)?$"
    r"|\.(?:pem|key)$"
)


# Preset rule lists for each mode. Evaluated after project/user JSON rules.
_PRESET_RULES: Dict[str, List[Dict[str, Any]]] = {
    "read-only": [],  # ToolRunner handles this via is_read_only check; no extra rules needed
    "workspace-write": [
        # Writes into git metadata or agentao's own config ask even here: a
        # ``core.fsmonitor`` in ``.git/config`` runs on the next auto-allowed
        # ``git status``, and ``.agentao/`` holds MCP servers, hooks and
        # plugins that run next session. The runtime writes its own state
        # there (sessions, replays, tool-outputs) without going through the
        # engine, so the model has no ordinary reason to. Matched against
        # the raw path and its resolved forms — see ``_PATH_ARG_TOOLS``.
        {"tool": "write_file", "args": {"file_path": _PROTECTED_WRITE_PATH_RE}, "action": "ask"},
        {"tool": "replace", "args": {"file_path": _PROTECTED_WRITE_PATH_RE}, "action": "ask"},
        {"tool": "write_file", "args": {"file_path": _CREDENTIAL_WRITE_PATH_RE}, "action": "ask"},
        {"tool": "replace", "args": {"file_path": _CREDENTIAL_WRITE_PATH_RE}, "action": "ask"},
        {"tool": "write_file", "action": "allow"},
        {"tool": "replace", "action": "allow"},
        {"tool": "run_shell_command", "args": {"command": _SHELL_READ_ONLY_ALLOW_RE}, "action": "allow"},
        {
            "tool": "run_shell_command",
            "args": {"command": _PRESET_SHELL_DENY_RE},
            "action": "deny",
        },
        # ASK — not DENY — so installers/devops scripts can proceed with
        # operator confirmation. Inspectable via ``active_permissions()`` so
        # a host UI can render "shell-rc writes will prompt" without
        # reverse-engineering the engine.
        {
            "tool": "run_shell_command",
            "args": {"command": _SHELL_SENSITIVE_WRITE_RE},
            "action": "ask",
        },
        {"tool": "run_shell_command", "action": "ask"},
        # Domain-tiered web_fetch: allowlist auto-allows, blocklist auto-denies, rest asks
        {
            "tool": "web_fetch",
            "domain": {"allowlist": [".github.com", ".docs.python.org", ".wikipedia.org", "r.jina.ai", ".pypi.org", ".readthedocs.io"]},
            "action": "allow",
        },
        {
            "tool": "web_fetch",
            "domain": {"blocklist": ["localhost", "127.0.0.1", "0.0.0.0", "169.254.169.254", ".internal", ".local", "::1"]},
            "action": "deny",
        },
        {"tool": "web_fetch", "action": "ask"},
        {"tool": "web_search", "action": "ask"},
    ],
    "full-access": [
        {"tool": "*", "action": "allow"},
    ],
    # Plan mode: allows safe read-only shell commands (diff, git diff, ls, cat, grep, …)
    # but denies all file-write and session-mutation operations. Use this instead of
    # "read-only" so that the ToolRunner does not short-circuit via is_read_only and
    # shell analysis can still run.
    "plan": [
        {"tool": "write_file", "action": "deny"},
        {"tool": "replace", "action": "deny"},
        # Deny task mutations — plan mode is research-only.
        {"tool": "todo_write", "action": "deny"},
        {"tool": "run_shell_command", "args": {"command": _SHELL_READ_ONLY_ALLOW_RE}, "action": "allow"},
        {"tool": "run_shell_command", "args": {"command": _PRESET_SHELL_DENY_RE}, "action": "deny"},
        {"tool": "run_shell_command", "action": "deny"},
        # Domain-tiered web_fetch (same as workspace-write)
        {
            "tool": "web_fetch",
            "domain": {"allowlist": [".github.com", ".docs.python.org", ".wikipedia.org", "r.jina.ai", ".pypi.org", ".readthedocs.io"]},
            "action": "allow",
        },
        {
            "tool": "web_fetch",
            "domain": {"blocklist": ["localhost", "127.0.0.1", "0.0.0.0", "169.254.169.254", ".internal", ".local", "::1"]},
            "action": "deny",
        },
        {"tool": "web_fetch", "action": "ask"},
        {"tool": "web_search", "action": "ask"},
    ],
}


class PermissionEngine:
    """Evaluates permission rules to decide tool execution policy.

    Rules are sourced from the user scope (``<user_root>/permissions.json``).
    Hosts may inject additional policy via :meth:`add_loaded_source`.

    Project-scope ``.agentao/permissions.json`` is intentionally NOT
    loaded: a checked-in rule could grant the agent capabilities the
    user never approved (e.g. ``{"tool": "*", "action": "allow"}``
    inside a cloned repo would defeat the entire user policy because
    the engine returns on the first matching rule). Permissions are a
    user/host concern, not a cwd concern — the same model OS
    permissions and IDE workspace-trust use. If such a file exists, it
    is ignored with a warning.

    **Two construction modes.** First-party callers pre-load rules via
    :func:`agentao.embedding.permission_loader.load_permission_rules`
    and pass them explicitly with ``rules=`` / ``loaded_sources=``; the
    engine then performs **no disk I/O** of its own. Legacy callers
    that pass only ``project_root`` / ``user_root`` still work — the
    engine lazy-delegates to the embedding loader to fill in the
    rules — but the file I/O is no longer part of this module.

    Rule format::

        {
            "rules": [
                {"tool": "run_shell_command", "args": {"command": "^git (status|branch)$"}, "action": "allow"},
                {"tool": "write_file", "action": "ask"},
                {"tool": "run_shell_command", "args": {"command": "rm -rf"}, "action": "deny"}
            ]
        }

    When no rule matches a tool call, ``decide()`` returns ``None`` and the
    caller falls back to the tool's own ``requires_confirmation`` attribute.
    """

    def __init__(
        self,
        *,
        project_root: Path,
        user_root: Optional[Path] = None,
        rules: Optional[List[Dict[str, Any]]] = None,
        loaded_sources: Optional[List[str]] = None,
        enable_hardline: bool = True,
    ):
        """Initialize the permission engine.

        Args:
            project_root: Project directory. Used (a) to detect and
                warn on a stray ``<project_root>/.agentao/permissions.json``
                on the legacy auto-load path, and (b) as a label
                attribute on the engine. Required so the warning's
                path is self-explanatory.
            user_root: Optional user-scope directory whose
                ``<user_root>/permissions.json`` is loaded on the
                legacy auto-load path. Ignored when ``rules=`` is
                passed (the caller has already loaded). ``None`` on
                the auto-load path skips the user-scope read.
            rules: Pre-loaded rule list. When provided (the
                recommended path), the engine treats it as the sole
                file-source rule list and does **not** read disk.
                Pair with ``loaded_sources`` so
                :meth:`active_permissions` reports correct provenance.
                Use :func:`agentao.embedding.permission_loader.load_permission_rules`
                to produce both values.
            loaded_sources: Source labels (e.g. ``"user:/path/to/permissions.json"``)
                that match ``rules``. Defaults to an empty list when
                ``rules`` is provided without explicit sources.
            enable_hardline: When ``True`` (the default), a small set
                of *unrecoverable* operations (rm -rf /, mkfs, dd to
                raw block devices, fork bombs, shutdown / reboot, …)
                are denied before any rule is consulted — including
                ``full-access``. Embedded hosts that take policy
                responsibility themselves (typically because Agentao
                is sandboxed in a container or the host has its own
                deny pipeline) can pass ``False`` to make
                ``full-access`` literally mean full access.
        """
        if project_root is None:
            raise TypeError(
                "PermissionEngine requires a project_root keyword argument."
            )
        self._user_root: Optional[Path] = user_root
        # The root a relative ``file_path`` resolves against — the same
        # working directory the file tools resolve it against.
        self._project_root: Path = Path(project_root).expanduser().resolve()
        self._enable_hardline: bool = enable_hardline
        self._mode_rules: List[Dict[str, Any]] = []
        self.active_mode: PermissionMode = PermissionMode.WORKSPACE_WRITE
        # ``injected:*`` entries are appended by hosts via
        # :meth:`add_loaded_source`. Preset source is composed
        # dynamically from ``active_mode`` so a mode switch is
        # reflected without re-reading disk.
        self._injected_sources: List[str] = []
        # Cached :class:`ActivePermissions` projection. Invalidated by
        # mode switches and source-list mutations so the permission
        # decision hot path can call ``active_permissions()`` cheaply.
        self._active_cache: Optional["ActivePermissions"] = None

        if rules is not None:
            # Host-supplied rules go through the same validator as the
            # file path; there is no path to name, so the failure is a
            # plain PermissionRuleError raised at the constructor.
            _require_valid_rules(rules)
            self.rules: List[Dict[str, Any]] = list(rules)
            self._file_sources: List[str] = list(loaded_sources or [])
        else:
            # Lazy import: avoid module-load dep on agentao.embedding.
            from .embedding.permission_loader import load_permission_rules
            self.rules, self._file_sources = load_permission_rules(
                project_root=project_root, user_root=user_root,
            )

        # Spec-injected deny rules — see :meth:`add_run_rules`. Spec
        # allow rules join ``self.rules`` and follow the standard
        # per-mode ordering instead.
        self._run_scope_rules: List[Dict[str, Any]] = []

        self._mode_rules = _PRESET_RULES[self.active_mode.value]

    def set_mode(self, mode: PermissionMode) -> None:
        """Switch the active permission preset. Mode rules are evaluated after project/user rules."""
        self.active_mode = mode
        self._mode_rules = _PRESET_RULES[mode.value]
        self._active_cache = None

    def add_run_rules(
        self,
        *,
        allow: Optional[List[Dict[str, Any]]] = None,
        deny: Optional[List[Dict[str, Any]]] = None,
        source: str = "run-spec",
    ) -> None:
        """Inject per-run permission rules.

        ``deny`` rules go into the pre-check tier
        (:attr:`_run_scope_rules`) evaluated after hardline but before
        any other source in every mode, so a per-run restriction
        cannot be shadowed by a project/user ``allow:*`` or a preset
        ``allow:*``. ``allow`` rules append to the standard user-rule
        list and follow the engine's existing per-mode ordering —
        they do **not** create a new priority tier.

        Both lists must already be in engine dict shape; the caller
        injects the ``action`` field (see
        :meth:`agentao.cli.run_models.RunPermissionRule.to_engine_dict`).

        Provenance is recorded once under ``"injected:<source>"``
        (default ``"injected:run-spec"``).
        """
        # Validated per-list so a reported index maps back to the
        # ``permissions.allow`` / ``permissions.deny`` block the spec
        # author actually wrote.
        if deny is not None:
            _require_valid_rules(deny, subject="permissions.deny")
        if allow is not None:
            _require_valid_rules(allow, subject="permissions.allow")
        if deny:
            self._run_scope_rules.extend(deny)
        if allow:
            self.rules.extend(allow)
        if allow or deny:
            self.add_loaded_source(f"injected:{source}")
            self._active_cache = None

    def remove_rules(self, rules: List[Dict[str, Any]]) -> None:
        """Take rules added by :meth:`add_run_rules` (``allow``) back out.

        Matched by identity, never by equality: a user's own rule that reads
        the same stays.
        """
        self.rules[:] = [r for r in self.rules if not any(r is d for d in rules)]
        self._active_cache = None

    def snapshot(self, *, project_root: Path) -> "PermissionEngine":
        """A separate engine that decides as this one does right now.

        It holds copies of the same rules (those read from files, those passed
        as ``rules=``, and a run spec's allow and deny rules), the same mode,
        sources and floor setting, and reads nothing from disk. A sub-agent
        decides with one: re-reading the files instead missed every rule that
        lives only on the engine, so a sub-agent allowed what its parent
        denied. Being separate, it is not changed by a later mode switch on
        this engine.
        """
        engine = PermissionEngine(
            project_root=project_root,
            user_root=self._user_root,
            rules=copy.deepcopy(self.rules),
            loaded_sources=list(self._file_sources),
            enable_hardline=self._enable_hardline,
        )
        engine.set_mode(self.active_mode)
        engine._run_scope_rules = copy.deepcopy(self._run_scope_rules)
        engine._injected_sources = list(self._injected_sources)
        return engine

    def add_loaded_source(self, label: str) -> None:
        """Record an injected policy source label (``injected:<name>``).

        Hosts that layer policy on top of file/preset sources call this
        so :meth:`active_permissions` reports a complete provenance
        list. Duplicate labels are coalesced.
        """
        if not isinstance(label, str) or not label:
            return
        if label not in self._injected_sources:
            self._injected_sources.append(label)
            self._active_cache = None

    def decide(self, tool_name: str, tool_args: Dict[str, Any]) -> Optional[PermissionDecision]:
        """Evaluate rules for a tool call.

        Evaluation order (first match wins):
          - full-access / plan mode: mode preset rules run first (can't be overridden)
          - all other modes: user JSON rules → mode preset rules

        Returns:
            PermissionDecision.ALLOW / DENY / ASK for the first matching rule,
            or None if no rule matches.
        """
        detail = self.decide_detail(tool_name, tool_args)
        return detail.decision if detail is not None else None

    @property
    def hardline_enabled(self) -> bool:
        """Whether the floor is consulted at all.

        Read by the planner, which computes this call's frozen record before the engine sees
        it: a host that disabled the floor must not get shell denials through the record
        instead. Exposed rather than reached for, so the two readers are reading one flag.
        """
        return self._enable_hardline

    def decide_detail(
        self,
        tool_name: str,
        tool_args: Dict[str, Any],
        *,
        shell_spec: Any = None,
        decided: Any = None,
    ) -> Optional[PermissionDecisionDetail]:
        """Same evaluation as :meth:`decide`, plus the matched rule.

        Returns ``None`` when no rule matches (the runtime falls back to
        the tool's own ``requires_confirmation`` attribute). The
        ``reason`` field is a short, stable, **policy-source-tagged**
        string suitable for projection into a public event ``reason``
        field. Source prefixes:

        - ``hardline:<description>`` — opt-out floor refused the call
        - ``mode-preset:<rule_tool>`` — preset rule matched
        - ``user-rule:<rule_tool>`` — user JSON rule matched
        """
        # Hardline pre-check runs before mode/preset/user-rule routing
        # so a ``full-access`` ``allow:*`` rule cannot silently shadow
        # it. When the host has disabled the floor the caller has
        # accepted policy responsibility — fall through.
        if self._enable_hardline:
            reason = hardline_check(
                tool_name, tool_args, shell_spec=shell_spec, decided=decided,
            )
            if reason is not None:
                return PermissionDecisionDetail(
                    PermissionDecision.DENY,
                    matched_rule=None,
                    reason=reason,
                )

        # ``full-access`` / ``plan`` modes evaluate preset rules first
        # so a stray user rule cannot shadow the mode's promise; every
        # other mode evaluates user rules first so they can override.
        # ``_run_scope_rules`` (spec deny) always evaluates first so a
        # per-run restriction cannot be shadowed by any other source.
        if self.active_mode in (PermissionMode.FULL_ACCESS, PermissionMode.PLAN):
            sources: List[Tuple[List[Dict[str, Any]], str]] = [
                (self._run_scope_rules, f"{_REASON_INJECTED}:run-spec"),
                (self._mode_rules, _REASON_MODE_PRESET),
                (self.rules, _REASON_USER_RULE),
            ]
        else:
            sources = [
                (self._run_scope_rules, f"{_REASON_INJECTED}:run-spec"),
                (self.rules, _REASON_USER_RULE),
                (self._mode_rules, _REASON_MODE_PRESET),
            ]
        dialect = getattr(getattr(shell_spec, "dialect", None), "value", None)
        for rules, source in sources:
            for rule in rules:
                # The dialect label before anything else about the rule: a label that does not name
                # this call's dialect means the rule was written for a different language,
                # and a pattern from another language does not fail loudly here — it fails
                # to match, which reads as "no rule applied".
                if not rule_matches_dialect(rule, dialect):
                    continue
                if not self._matches(rule, tool_name, tool_args):
                    continue
                # A shell ``allow`` on a command pattern vouches only for a
                # command whose text is what runs. For a chained, redirected or
                # expanding command it is skipped and evaluation goes on, so a
                # later ``deny`` still applies. The presets' read-only list goes
                # through this too: its regex refuses POSIX syntax only, and on
                # cmd ``echo %VAR%`` expands. ``full-access`` has no command
                # pattern and still grants every command.
                if (
                    _rule_vouches_for_shell_command(rule, tool_name)
                    and not shell_command_is_simple(
                        str(tool_args.get("command", "")), dialect,
                    )
                ):
                    continue
                action = rule.get("action", "ask").lower()
                decision = _ACTION_TO_DECISION.get(action, PermissionDecision.ASK)
                return PermissionDecisionDetail(
                    decision,
                    matched_rule=rule,
                    reason=f"{source}:{rule.get('tool', '*')}",
                )
        return None

    def _matches(self, rule: Dict[str, Any], tool_name: str, tool_args: Dict[str, Any]) -> bool:
        rule_tool = rule.get("tool", "*")
        if rule_tool != "*" and not self._match_pattern(rule_tool, tool_name):
            return False
        # Domain-based matching (for web_fetch and similar URL tools)
        domain_spec = rule.get("domain")
        if domain_spec is not None:
            url_arg = domain_spec.get("url_arg", "url")
            raw_url = str(tool_args.get(url_arg, ""))
            hostname = _extract_domain(raw_url)
            if hostname is None:
                return False  # unparseable URL never matches a domain rule
            allowlist = domain_spec.get("allowlist")
            blocklist = domain_spec.get("blocklist")
            if allowlist and _domain_matches(hostname, allowlist):
                return True
            if blocklist and _domain_matches(hostname, blocklist):
                return True
            return False  # domain rule present but no match
        # Regex-based arg matching
        for arg_key, arg_pattern in rule.get("args", {}).items():
            arg_value = str(tool_args.get(arg_key, ""))
            # Only a rule that restricts reads the resolved spellings: an
            # ``allow`` pattern matched against more strings grants more, and
            # a negative lookahead (``^(?!secrets/)``) matches the absolute
            # spelling of the very file it excludes.
            if (
                arg_key == "file_path"
                and tool_name in _PATH_ARG_TOOLS
                and str(rule.get("action", "ask")).lower() != "allow"
            ):
                candidates = self._path_candidates(arg_value)
            elif arg_key == "command" and tool_name == _SHELL_TOOL and (
                str(rule.get("action", "ask")).lower() != "allow"
            ):
                candidates = [arg_value, *_shell_command_canonicals(arg_value)]
            else:
                candidates = [arg_value]
            # ``GIT push`` runs git on macOS's and Windows' default
            # filesystems, and PowerShell and cmd ignore case, so a ``deny`` /
            # ``ask`` pattern on a shell command matches without case, on both
            # the pattern and the command (``Remove-Item`` catches
            # ``remove-item``). It may then catch a flag it did not mean
            # (``-x`` matches ``-X``), which only refuses or asks more; a
            # pattern can keep a part exact with ``(?-i:...)``. An ``allow``
            # stays case-sensitive: matching more spellings would grant more.
            ignore_case = (
                arg_key == "command"
                and tool_name == _SHELL_TOOL
                and str(rule.get("action", "ask")).lower() != "allow"
            )
            if not any(
                _arg_matches(arg_pattern, c, ignore_case=ignore_case)
                for c in candidates
            ):
                return False
        return True

    def _path_candidates(self, raw: str) -> List[str]:
        """The spellings a ``file_path`` rule is matched against.

        The raw argument, its resolved absolute path, and — inside the
        project — its resolved path relative to the project root, in POSIX
        form. A ``deny`` or ``ask`` rule matching any of them matches: before
        this, ``^secrets/`` denied ``secrets/k`` and allowed ``./secrets/k``,
        ``sub/../secrets/k`` and the absolute path, all the same file. An
        ``allow`` rule still sees only the raw string. The raw form stays
        because it is the only one that still carries a symlinked
        directory's own name.
        """
        candidates = [raw]
        if not raw:
            return candidates
        try:
            path = Path(raw).expanduser()
            if not path.is_absolute():
                path = self._project_root / path
            resolved = path.resolve(strict=False)
        except (OSError, RuntimeError, ValueError):
            return candidates
        candidates.append(str(resolved))
        if resolved.is_relative_to(self._project_root):
            candidates.append(resolved.relative_to(self._project_root).as_posix())
        return candidates

    def _match_pattern(self, pattern: str, value: str) -> bool:
        try:
            return bool(re.fullmatch(pattern, value))
        except _BAD_PATTERN_ERRORS:
            return pattern == value

    def active_permissions(self) -> "ActivePermissions":
        """Return a JSON-safe :class:`ActivePermissions` snapshot.

        The result is cached and invalidated by :meth:`set_mode` and
        :meth:`add_loaded_source`. Permission decisions may invoke this
        on the tool execution hot path, so the implementation must not
        re-read disk on every call.

        Source order: preset first, then custom rules — i.e. the same
        order :meth:`decide` evaluates them. ``rules`` is a deep copy so
        callers cannot mutate the engine's internal state through the
        returned snapshot.
        """
        if self._active_cache is not None:
            return self._active_cache
        # Lazy import to keep ``agentao.permissions`` free of a hard
        # dependency on the harness package at module-load time.
        from .host.models import ActivePermissions
        loaded_sources = [f"preset:{self.active_mode.value}"]
        loaded_sources.extend(self._file_sources)
        loaded_sources.extend(self._injected_sources)
        # Dedupe defensively while preserving order.
        seen: set = set()
        deduped = [s for s in loaded_sources if not (s in seen or seen.add(s))]
        # Mirror :meth:`decide`'s rule-evaluation order. Spec deny
        # (``_run_scope_rules``) always sits in front because it
        # pre-checks every mode after hardline.
        if self.active_mode in (PermissionMode.FULL_ACCESS, PermissionMode.PLAN):
            ordered_rules = (
                self._run_scope_rules + self._mode_rules + self.rules
            )
        else:
            ordered_rules = (
                self._run_scope_rules + self.rules + self._mode_rules
            )
        snapshot = ActivePermissions(
            mode=self.active_mode.value,  # type: ignore[arg-type]
            rules=copy.deepcopy(ordered_rules),
            loaded_sources=deduped,
        )
        self._active_cache = snapshot
        return snapshot

    def get_rules_display(self) -> str:
        """Return a human-readable summary of loaded rules and active mode."""
        symbols = {"allow": "✓ ALLOW", "deny": "✗ DENY", "ask": "? ASK"}
        lines = [f"Permission Mode: {self.active_mode.value}"]
        lines.append(f"Preset rules: {len(self._mode_rules)} | Custom rules: {len(self.rules)}\n")

        if self.rules:
            order_note = "evaluated after mode preset" if self.active_mode in (PermissionMode.FULL_ACCESS, PermissionMode.PLAN) else "evaluated before presets"
            lines.append(f"Custom Rules ({len(self.rules)} total, {order_note}):\n")
            for i, rule in enumerate(self.rules, 1):
                tool = rule.get("tool", "*")
                action = rule.get("action", "ask").lower()
                args = rule.get("args", {})
                label = symbols.get(action, f"? {action.upper()}")
                line = f"  {i}. [{label}] {tool}"
                domain = rule.get("domain")
                if domain:
                    if "allowlist" in domain:
                        line += f"\n        domain allowlist: {', '.join(domain['allowlist'])}"
                    if "blocklist" in domain:
                        line += f"\n        domain blocklist: {', '.join(domain['blocklist'])}"
                if args:
                    for k, v in args.items():
                        line += f"\n        {k}: {v}"
                lines.append(line)
        else:
            lines.append(
                "No custom rules. Create ~/.agentao/permissions.json to add rules.\n"
                "(Project-scope .agentao/permissions.json is no longer honored.)\n\n"
                "Example:\n"
                '  {"rules": [\n'
                '    {"tool": "run_shell_command", "args": {"command": "^git (status|branch)$"}, "action": "allow"},\n'
                '    {"tool": "write_file", "action": "ask"},\n'
                '    {"tool": "*", "action": "ask"}\n'
                "  ]}"
            )
        return "\n".join(lines)
