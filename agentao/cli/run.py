"""Non-interactive ``agentao run`` subcommand.

Pipeline: spec (stdin or ``--spec``) + CLI overrides → one Agentao turn
→ structured ``text`` or ``json`` result on stdout.

``agentao -p`` is reimplemented as a thin shim over :func:`execute` so
both share one exit-code table.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import signal
import stat
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple

from .run_models import (
    PermissionModeName,
    RunDenial,
    RunErrorEnvelope,
    RunResult,
    RunSpec,
    RunUsage,
)
from .run_template import RunTemplateError, render_spec

if TYPE_CHECKING:
    from ..tools.base import RegistrableTool
    from ..trust import TrustDecision


# Same identifier rule as ``RunParameter.name`` — failing fast at the
# CLI parse stage gives a sharper error than letting it fall through to
# "unknown parameter" downstream.
_PARAM_KEY_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


EXIT_OK = 0
EXIT_RUNTIME_ERROR = 1
EXIT_INVALID_USAGE = 2
EXIT_PERMISSION_OR_INTERACTION = 3
EXIT_MAX_ITERATIONS = 4
EXIT_INTERRUPTED = 130
#: 128 + SIGTERM (15): a supervisor stopped the run (``kill``, systemd,
#: a Kubernetes pod shutdown, a CI job timeout). Kept apart from 130 so
#: whatever wraps the run can tell that from a user's Ctrl+C.
EXIT_TERMINATED = 143

DEFAULT_MAX_ITERATIONS = 100

#: The ``task_description`` of a skill that the spec's ``skills:`` activates.
_RUN_SPEC_SKILL_TASK = "Activated by the run spec. The task is the user's request."

# Maps a TURN_END ``incomplete_reason`` to the error envelope it produces:
# ``{reason: (error type, message stem)}``. All exit 1 — the run has no answer
# to hand back either way — and the ``type`` separates the sub-families a
# pipeline may want to treat differently: "the model said nothing"
# (``empty_response``), "the harness halted a non-converging turn"
# (``length_truncated`` / ``doom_loop`` / ``max_iterations`` — worth retrying
# with a smaller task), and "the LLM call itself failed" (``runtime_error``).
#
# ``max_iterations`` is the one entry this map does not normally serve: the
# iteration cap has its own exit code (4) on the sticky transport flag, which
# ``_classify_outcome`` checks *before* reaching here, so on ``agentao run`` the
# flag always wins. The entry exists because the reason is part of the runtime's
# wire vocabulary regardless (an embedded host on a transport without the flag
# reads it off ``agent.last_turn``), and the parity test below requires the two
# sets to match. Keys are the runtime's ``INCOMPLETE_*`` constants
# (agentao/runtime/chat_loop/_runner.py), kept as literals here so the CLI does
# not import runtime internals at module scope.
_INCOMPLETE_OUTCOMES: Dict[str, Tuple[str, str]] = {
    "no_output": ("empty_response", "the model returned an empty response"),
    "reasoning_only": (
        "empty_response", "the model returned reasoning but no text answer",
    ),
    "length_truncated": (
        "length_truncated",
        "output was cut off at the token limit before the turn could finish",
    ),
    "doom_loop": (
        "doom_loop",
        "the model repeated the same tool call until the doom-loop detector "
        "halted the turn",
    ),
    "max_iterations": (
        "max_iterations",
        "the tool call iteration budget ran out before the model answered",
    ),
    "hook_stop": (
        "hook_stop",
        "a plugin hook returned continue:false or blocked the prompt, and ended the turn",
    ),
    "llm_error": (
        "runtime_error",
        "the LLM API call failed (provider error / rate limit / auth) after "
        "retries",
    ),
}

PERMISSION_MODE_CHOICES = ("read-only", "workspace-write", "full-access", "plan")


def _attach_run_arguments(parser: argparse.ArgumentParser) -> None:
    """Attach the shared ``run`` flag schema to ``parser``."""
    parser.add_argument("--spec", dest="spec_path", default=None, metavar="FILE")
    parser.add_argument("--prompt", dest="prompt", default=None)
    parser.add_argument(
        "--format", dest="output_format",
        choices=["text", "json"], default=None,
    )
    parser.add_argument("--model", dest="model", default=None)
    parser.add_argument("--base-url", dest="base_url", default=None)
    parser.add_argument(
        "--permission-mode", dest="permission_mode",
        choices=list(PERMISSION_MODE_CHOICES), default=None,
    )
    parser.add_argument(
        "--interaction-policy", dest="interaction_policy",
        choices=["reject", "deny"], default=None,
    )
    parser.add_argument(
        "--max-denials", dest="max_denials",
        type=int, default=None, metavar="N",
        help="With --interaction-policy deny: calls declined back to the "
             "model before the next one aborts the run (default 5).",
    )
    parser.add_argument(
        "--max-iterations", dest="max_iterations",
        type=int, default=None,
    )
    parser.add_argument(
        "--thinking", dest="thinking", default=None, metavar="LEVEL",
        help="Thinking depth (minimal|low|medium|high, or off; "
             "anthropic-messages: low|medium|high|xhigh|max). "
             "Example: --thinking high",
    )
    parser.add_argument(
        "--skill", dest="skills",
        action="append", default=None, metavar="NAME",
    )
    # Tri-state: --replay (true) / --no-replay (false) / unset (use spec).
    parser.add_argument(
        "--replay", dest="replay", action="store_true", default=None,
    )
    parser.add_argument(
        "--no-replay", dest="replay",
        action="store_const", const=False,
    )
    parser.add_argument(
        "--no-memory", dest="memory", action="store_const", const=False, default=None,
        help="Run without long-term memory: do not read or save the memory "
             "files or session summaries under ~/.agentao/memory/.",
    )
    parser.add_argument(
        "--trust-project", dest="trust_project", action="store_true", default=False,
        help="Trust the project's MCP servers, plugins, ACP servers and skills for "
             "this run only, without saving the decision (CI on your own checkout).",
    )
    parser.add_argument(
        "--param", dest="params", action="append", default=None,
        metavar="KEY=VALUE",
        help="Set a spec parameter. Repeatable. Example: --param depth=deep",
    )


def add_run_subparser(
    subparsers: argparse._SubParsersAction,
) -> argparse.ArgumentParser:
    """Register the ``run`` subparser. Called by ``entrypoints._build_parser``."""
    parser = subparsers.add_parser(
        "run",
        help="Run a single non-interactive turn from a structured spec.",
    )
    _attach_run_arguments(parser)
    return parser


# ---------------------------------------------------------------------------
# Spec loading & merge
# ---------------------------------------------------------------------------


class _UsageError(Exception):
    """Raised when CLI usage is invalid (exit 2)."""


def _stdin_has_piped_data() -> bool:
    """True only when stdin is an actual pipe / redirect / socket.

    A non-TTY stdin alone is not enough: CI environments commonly attach
    ``/dev/null`` (a character device), which would otherwise be
    misclassified as "piped" and conflict with ``--spec``.
    """
    try:
        if sys.stdin.isatty():
            return False
    except (AttributeError, ValueError):
        return False
    try:
        mode = os.fstat(sys.stdin.fileno()).st_mode
    except (OSError, ValueError):
        # StringIO and similar fakes have no fileno; treat the non-TTY
        # signal as piped data so unit tests still exercise the path.
        return True
    return (
        stat.S_ISFIFO(mode)
        or stat.S_ISREG(mode)
        or stat.S_ISSOCK(mode)
    )


def _load_spec(args: argparse.Namespace) -> Tuple[RunSpec, List[str]]:
    """Load a :class:`RunSpec` from --spec or stdin and return ``(spec, warnings)``."""
    warnings: List[str] = []
    spec_path = args.spec_path
    stdin_has_data = _stdin_has_piped_data()

    if spec_path is not None and stdin_has_data:
        raise _UsageError(
            "agentao run: --spec and piped stdin cannot be combined. "
            "Choose one structured spec source.",
        )

    if spec_path is not None:
        try:
            text = Path(spec_path).read_text(encoding="utf-8")
        except OSError as exc:
            raise _UsageError(
                f"agentao run: failed to read --spec {spec_path}: {exc}"
            )
        return _parse_spec_text(text, source=str(spec_path)), warnings

    if stdin_has_data:
        text = sys.stdin.read()
        if text.strip():
            return _parse_spec_text(text, source="<stdin>"), warnings

    return RunSpec(), warnings


def _parse_spec_text(text: str, *, source: str) -> RunSpec:
    """Parse YAML-or-JSON spec text into a validated :class:`RunSpec`."""
    text = text.strip()
    if not text:
        return RunSpec()
    try:
        import yaml  # type: ignore[import-untyped]
    except ImportError as exc:  # pragma: no cover - exercised by clean-install smoke
        raise _UsageError(
            "agentao run: PyYAML is required to parse spec files; "
            f"install pyyaml or pass JSON only ({exc})."
        )
    try:
        raw = yaml.safe_load(text)
    except yaml.YAMLError as exc:
        raise _UsageError(
            f"agentao run: failed to parse spec from {source}: {exc}"
        )
    if raw is None:
        return RunSpec()
    if not isinstance(raw, dict):
        raise _UsageError(
            f"agentao run: spec {source} must be a mapping, "
            f"got {type(raw).__name__}.",
        )
    try:
        return RunSpec.model_validate(raw)
    except Exception as exc:
        raise _UsageError(
            f"agentao run: spec validation failed ({source}): {exc}"
        )


def _parse_cli_params(items: Optional[List[str]]) -> Dict[str, str]:
    """Parse repeated ``--param KEY=VALUE`` arguments into a dict.

    All errors raise :class:`_UsageError` (exit 2). Duplicate keys
    error rather than last-wins: silent override is more surprising
    than a clear "supplied multiple times" message.
    """
    if not items:
        return {}
    out: Dict[str, str] = {}
    for raw in items:
        # ``split("=", 1)`` preserves further ``=`` chars inside the
        # value — so ``--param expr=a=b`` yields ``("expr", "a=b")``.
        if "=" not in raw:
            raise _UsageError(
                f"agentao run: malformed --param {raw!r} (expected KEY=VALUE)",
            )
        key, value = raw.split("=", 1)
        if not key:
            raise _UsageError(
                f"agentao run: malformed --param {raw!r} (expected KEY=VALUE)",
            )
        if not _PARAM_KEY_RE.fullmatch(key):
            raise _UsageError(
                f"agentao run: --param {key!r} is not a valid identifier "
                "(must match [A-Za-z_][A-Za-z0-9_]*)",
            )
        if key in out:
            raise _UsageError(
                f"agentao run: --param {key!r} supplied multiple times",
            )
        out[key] = value
    return out


def _apply_cli_overrides(spec: RunSpec, args: argparse.Namespace) -> RunSpec:
    """Layer explicit CLI flags on top of the spec.

    Only flags the user explicitly provided override spec values;
    argparse defaults stay invisible so a spec field is never erased
    by an absent flag.
    """
    overrides: Dict[str, Any] = {}
    if args.prompt is not None:
        overrides["prompt"] = args.prompt
    if args.model is not None:
        overrides["model"] = args.model
    if args.base_url is not None:
        overrides["base_url"] = args.base_url
    if args.permission_mode is not None:
        overrides["permission_mode"] = args.permission_mode
    if args.interaction_policy is not None:
        overrides["interaction_policy"] = args.interaction_policy
    if args.max_iterations is not None:
        overrides["max_iterations"] = args.max_iterations
    # ``getattr``: the ``-p`` shim builds its own namespace.
    if getattr(args, "max_denials", None) is not None:
        overrides["max_denials"] = args.max_denials
    if args.skills is not None:
        overrides["skills"] = list(args.skills)
    # ``getattr``: the ``-p`` shim builds its own namespace.
    if getattr(args, "thinking", None) is not None:
        overrides["thinking"] = args.thinking
    if args.replay is not None:
        overrides["replay"] = bool(args.replay)
    if getattr(args, "memory", None) is not None:
        overrides["memory"] = args.memory
    if args.output_format is not None:
        existing = spec.output.model_dump() if spec.output is not None else {}
        existing["format"] = args.output_format
        overrides["output"] = existing
    if not overrides:
        return spec
    merged = spec.model_dump(exclude_none=True)
    merged.update(overrides)
    return RunSpec.model_validate(merged)


# ---------------------------------------------------------------------------
# Pipeline helpers
# ---------------------------------------------------------------------------


def _resolve_cwd(spec: RunSpec) -> Path:
    return Path(spec.cwd or os.getcwd()).expanduser().resolve()


def _resolve_permission_mode(name: Optional[PermissionModeName]):
    """Translate a spec mode name into the runtime enum.

    Defaults to ``workspace-write`` (matches the interactive CLI) when
    the spec leaves the field unset.
    """
    from ..permissions import PermissionMode
    return PermissionMode(name or "workspace-write")


def _usage_totals(llm: Any) -> Dict[str, int]:
    """The client's session totals, read together where it offers that.

    ``LLMClient.usage_snapshot()`` reads them under the lock the adds take,
    so a background sub-agent's roll-up cannot land between two reads. A
    host's own client may not have it, so what came back is checked, and
    each attribute is read on its own otherwise. Type-checked rather than
    ``getattr(..., 0)``: ``llm`` may be a mock that answers any attribute.
    """
    from ..llm._usage import usage_totals

    snapshot = getattr(llm, "usage_snapshot", None)
    try:
        # A host's ``usage_snapshot`` is host code: one that raises must not
        # take the envelope down with it (this runs after the turn too).
        counts = snapshot() if callable(snapshot) else None
    except Exception:
        counts = None
    return usage_totals(counts, llm)


def _apply_thinking(llm: Any, level: str) -> None:
    """Set the spec's thinking depth on ``llm``, or clear it for ``off``.

    Raises ``ValueError`` for a level the wire refuses (more than one word,
    an Anthropic effort outside the static five, since the Models API has not
    answered before the first request) or a client with nowhere to
    write it.
    """
    from ..llm.thinking import OFF, ThinkingUnsupported, clear_thinking, set_thinking

    if level.strip().lower() == OFF:
        # ``clear_thinking`` cannot edit an ``extra_body`` that is not a dict,
        # and a level it holds would still be sent: say so, as a set would.
        extra_body = getattr(llm, "extra_body", None)
        if extra_body is not None and not isinstance(extra_body, dict):
            raise ThinkingUnsupported("the LLM client's extra_body is not a dict")
        clear_thinking(llm)
    else:
        set_thinking(llm, level)


def _serialize_result(result: RunResult, output_format: str) -> str:
    if output_format == "text":
        return result.final_text or ""
    payload = result.model_dump(exclude_none=True)
    return json.dumps(payload, ensure_ascii=False)


def _emit(result: RunResult, output_format: str) -> None:
    text = _serialize_result(result, output_format)
    if output_format == "json":
        sys.stdout.write(text + "\n")
    elif text:
        sys.stdout.write(text)
        if not text.endswith("\n"):
            sys.stdout.write("\n")
    sys.stdout.flush()
    # Text-mode contract: a non-zero exit must carry a diagnostic.
    # ``final_text`` is None for any error status, so without this the
    # ``-p`` shim and ``--format text`` would exit silently on
    # permission-denied / max-iter / interrupted / runtime errors.
    # JSON mode already serializes ``error`` inline, so skip there.
    # Denials get one line each for the same reason: text mode has no
    # envelope, and an exit 0 alone would hide what was not run.
    if output_format == "text":
        for denial in result.denials:
            sys.stderr.write(
                f"agentao run: denied {denial.tool_name} "
                "(needed approval; not run)\n"
            )
    if (
        output_format == "text"
        and result.error is not None
        and result.error.message
    ):
        sys.stderr.write(f"agentao run: {result.error.message}\n")
        sys.stderr.flush()


# ---------------------------------------------------------------------------
# Top-level entry points
# ---------------------------------------------------------------------------


def execute(
    argv: Optional[Sequence[str]] = None,
    *, extra_tools_factory: "Optional[Callable[[], Sequence[RegistrableTool]]]" = None,
) -> int:
    """Top-level entry point — used by the ``-p`` shim and tests."""
    parser = argparse.ArgumentParser(prog="agentao run", add_help=True)
    _attach_run_arguments(parser)
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else EXIT_INVALID_USAGE
    return _execute_with_args(args, extra_tools_factory=extra_tools_factory)


def _spec_engine_rules(spec: RunSpec) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Convert a spec's ``permissions`` block into engine rule dicts.

    Called twice — once by the pre-flight validation in
    :func:`_execute_run`, once at the apply site in :func:`_run_pipeline`
    — so both see byte-identical rules. Conversion is pure and cheap;
    sharing it is what keeps the two from drifting apart.
    """
    if spec.permissions is None:
        return [], []
    return (
        [r.to_engine_dict("allow") for r in spec.permissions.allow],
        [r.to_engine_dict("deny") for r in spec.permissions.deny],
    )


def _emit_invalid_usage(
    message: str, output_format: str, *, cwd: Optional[str] = None,
    model: str = "",
) -> int:
    """Emit a uniform ``invalid_spec`` failure on the requested channel.

    JSON mode produces a parseable ``RunResult`` envelope so automation
    can read the error structurally; text mode keeps the bare stderr
    line that humans expect from a CLI usage error.
    """
    if output_format == "json":
        _emit(
            RunResult(
                status="error",
                session_id="",
                cwd=cwd or os.getcwd(),
                model=model,
                error=RunErrorEnvelope(
                    type="invalid_spec",
                    message=message,
                ),
            ),
            "json",
        )
    else:
        sys.stderr.write(f"{message}\n")
    return EXIT_INVALID_USAGE


def _signal_interruption(token: Any) -> Optional[Tuple[str, str, int]]:
    """``(type, message, exit_code)`` when a signal cancelled *token*.

    A run that a signal cancelled before its turn reports that, not the
    failure the cancel caused or happened to land beside: a Ctrl+C during the
    build exits 130, not 1. Other cancel reasons (a permission deny) are not
    signals and return ``None``.
    """
    if token is None or not token.is_cancelled:
        return None
    reason = token.reason
    if reason not in ("sigint", "sigterm"):
        return None
    return (
        "interrupted",
        f"interrupted ({reason})",
        EXIT_TERMINATED if reason == "sigterm" else EXIT_INTERRUPTED,
    )


class _TokenSnapshot(NamedTuple):
    """The token's state when the turn ended, for :func:`_classify_outcome`."""

    is_cancelled: bool
    reason: str


# A second signal this soon after the first is the same interrupt delivered
# twice (the terminal signals the process group and a wrapper forwards it, or
# a supervisor signals both the group and the process), not a user asking to
# exit now.
_SIGNAL_DEBOUNCE_S = 0.5


class _RunSignals:
    """State shared between the run and its SIGINT / SIGTERM handler.

    The run records how far it got (:attr:`turn_done`, :attr:`result_code`);
    the handler records the first signal (:attr:`first_code`) and decides
    what a second one does. See :func:`_install_signal_handlers`.
    """

    def __init__(self, token: Any) -> None:
        self.token = token
        self.first_code: Optional[int] = None
        self.first_at = 0.0
        self.turn_done = False
        self.result_code: Optional[int] = None


def _fail_built(
    agent: Any, cwd: Any, warnings: List[str], output_format: str,
    error_type: str, message: str, exit_code: int, *,
    signals: Optional[_RunSignals] = None,
) -> int:
    """End a run whose agent is built but which never ran a turn.

    Emits the error envelope with the agent's session, closes the agent and
    returns ``exit_code``. The agent is closed even when the envelope cannot
    be written (a closed stdout pipe), so its log and MCP connections do not
    outlive the run. If a signal already cancelled the run, the envelope and
    exit code report the interruption instead (:func:`_signal_interruption`).
    """
    interrupted = _signal_interruption(signals.token if signals else None)
    if interrupted is not None:
        error_type, message, exit_code = interrupted
    try:
        _emit(RunResult(
            status="error",
            session_id=agent._session_id or "",
            turn_id=agent._current_turn_id,
            cwd=str(cwd),
            model=agent.llm.model,
            error=RunErrorEnvelope(type=error_type, message=message),
            tool_calls=0,
            warnings=warnings,
            withheld=_withheld(agent),
        ), output_format)
        if signals is not None:
            signals.result_code = exit_code
    finally:
        agent.close()
    return exit_code


def _withheld(agent: Any) -> Dict[str, List[str]]:
    """The project resources this run did not load, by kind (names only)."""
    from ..trust import TrustDecision
    from .trust_ui import project_resources

    decision = getattr(agent, "project_trust", None)
    if not isinstance(decision, TrustDecision) or decision.trusted or not decision.resources:
        return {}
    try:
        return project_resources(decision.project_root).names()
    except Exception:
        return {}


def _withheld_dotenv_hint(decision: "Optional[TrustDecision]") -> str:
    """When the run's project has a ``.env`` its trust decision kept out, say
    so: a key kept there is the usual cause of a failed construction (§5.2).
    The run's own decision, never read again from the record."""
    if decision is None or decision.trusted or ".env" not in decision.resources:
        return ""
    return (" (the project .env was not loaded: the project is not trusted;"
            " run `agentao trust allow` or pass --trust-project)")


def _report_withheld(agent: Any, warnings: List[str]) -> None:
    """Say on stderr, and in ``warnings``, what an untrusted project withheld."""
    withheld = _withheld(agent)
    if not withheld:
        return
    from ..security.terminal_text import sanitize_terminal_text

    # The names come from the project's files: no control or bidi characters
    # reach the terminal.
    what = "; ".join(
        f"{kind.replace('_', ' ')}: {', '.join(sanitize_terminal_text(str(n)) for n in names)}"
        for kind, names in withheld.items()
    )
    message = (f"project not trusted, withheld: {what} "
               "(--trust-project trusts it for this run; `agentao trust allow` saves it)")
    warnings.append(message)
    sys.stderr.write(f"agentao run: {message}\n")


def _execute_with_args(
    args: argparse.Namespace,
    *, extra_tools_factory: "Optional[Callable[[], Sequence[RegistrableTool]]]" = None,
) -> int:
    """Pipeline body. ``extra_tools_factory``: see :func:`agentao.cli.entrypoint`."""
    # ``--format`` may live on either the CLI or the spec. We need a
    # best-effort answer up-front so the early invalid-usage branches
    # can still emit a JSON envelope when JSON mode was requested.
    output_format = args.output_format or "text"

    try:
        spec, warnings = _load_spec(args)
    except _UsageError as exc:
        return _emit_invalid_usage(str(exc), output_format)

    # Once the spec is loaded, prefer its declared format if the CLI
    # didn't override it.
    if (
        args.output_format is None
        and spec.output is not None
        and spec.output.format is not None
    ):
        output_format = spec.output.format

    try:
        spec = _apply_cli_overrides(spec, args)
    except Exception as exc:
        return _emit_invalid_usage(
            f"agentao run: invalid CLI override: {exc}", output_format,
        )

    if spec.output is not None and spec.output.format is not None:
        output_format = spec.output.format

    # Snapshot pre-render presence so the prompt-required diagnostic
    # below can distinguish "no prompt supplied" from "template rendered
    # to empty" — the former points at --prompt / spec.prompt, the
    # latter at the param value that produced the empty render.
    prompt_was_supplied = bool(spec.prompt)

    # Render must come after _apply_cli_overrides (so a --prompt
    # override can itself be a template against spec.parameters) and
    # before the "prompt required" check.
    try:
        cli_params = _parse_cli_params(getattr(args, "params", None))
        spec = render_spec(spec, cli_params)
    except (_UsageError, RunTemplateError) as exc:
        return _emit_invalid_usage(str(exc), output_format)

    if not spec.prompt:
        if prompt_was_supplied:
            return _emit_invalid_usage(
                "agentao run: prompt template rendered to empty; "
                "check --param values.",
                output_format,
            )
        return _emit_invalid_usage(
            "agentao run: prompt is required (set spec.prompt or pass --prompt).",
            output_format,
        )

    # The wire-free half of the thinking check, here with the other spec
    # checks so a malformed level is not reported after (or as) a
    # construction failure. Which levels a wire takes is checked later.
    if spec.thinking is not None and len(spec.thinking.split()) != 1:
        return _emit_invalid_usage(
            f"agentao run: invalid thinking {spec.thinking!r}: expected a "
            "single level or 'off'.",
            output_format,
        )

    # The Literal on ``RunSpec`` already refuses an unknown policy.
    if spec.max_denials is not None:
        if spec.interaction_policy != "deny":
            return _emit_invalid_usage(
                "agentao run: max_denials applies only with "
                "interaction_policy 'deny'.",
                output_format,
            )
        if spec.max_denials < 0:
            return _emit_invalid_usage(
                f"agentao run: invalid max_denials {spec.max_denials!r}: "
                "expected an integer >= 0.",
                output_format,
            )

    # In any other mode a shell command could read past the limit.
    if spec.read_paths is not None and spec.permission_mode != "read-only":
        return _emit_invalid_usage(
            "agentao run: read_paths applies only with permission_mode "
            "'read-only'.",
            output_format,
        )

    # Permission rules are validated here, with the rest of the spec
    # checks, because this is the last point before a runtime exists.
    # ``RunPermissionRule.args`` is ``Dict[str, Any]``, so pydantic
    # accepts ``args: {command: 1}`` and the engine's validator is the
    # first thing to reject it — a *spec* error that has to be reported
    # as one. Validating after ``build_from_environment`` cannot do that:
    # any unrelated construction failure (a missing API key, an unusable
    # user permissions file) reports first and turns an invalid spec into
    # ``runtime_error``/exit 1, and even on the success path the whole
    # runtime and its on-disk side effects are created before the input
    # that was invalid all along is rejected.
    from ..permissions import (
        format_permission_rule_errors,
        validate_permission_rules,
    )

    pre_allow, pre_deny = _spec_engine_rules(spec)
    for subject, candidate in (
        ("permissions.deny", pre_deny),
        ("permissions.allow", pre_allow),
    ):
        rule_errors = validate_permission_rules(candidate)
        if rule_errors:
            return _emit_invalid_usage(
                f"agentao run: invalid {subject}:"
                + format_permission_rule_errors(rule_errors, subject=subject),
                output_format,
            )

    # Never from the spec: a spec file can live in the repository it would grant.
    return _run_pipeline(
        spec, output_format=output_format, warnings=warnings,
        trust_project=bool(getattr(args, "trust_project", False)),
        extra_tools_factory=extra_tools_factory,
    )


# ---------------------------------------------------------------------------
# Pipeline body
# ---------------------------------------------------------------------------


def _run_pipeline(
    spec: RunSpec,
    *,
    output_format: str,
    warnings: List[str],
    trust_project: bool = False,
    extra_tools_factory: "Optional[Callable[[], Sequence[RegistrableTool]]]" = None,
) -> int:
    """Run *spec* with SIGINT / SIGTERM routed to the run's token throughout.

    The handlers go in before the agent is built and come out after the
    result is written and the agent closed. A signal during a SessionStart
    or SessionEnd hook, the build or the write therefore cancels the run
    instead of killing the process with no output. A second signal exits at
    once (:func:`_install_signal_handlers`).
    """
    from ..cancellation import CancellationToken

    token = CancellationToken()
    signals = _RunSignals(token)
    prev_sigint, prev_sigterm = _install_signal_handlers(token, signals)
    try:
        return _run_pipeline_with_token(
            spec, signals=signals, output_format=output_format,
            warnings=warnings, trust_project=trust_project,
            extra_tools_factory=extra_tools_factory,
        )
    finally:
        _restore_signal_handlers(prev_sigint, prev_sigterm)


def _run_pipeline_with_token(
    spec: RunSpec,
    *,
    signals: _RunSignals,
    output_format: str,
    warnings: List[str],
    trust_project: bool = False,
    extra_tools_factory: "Optional[Callable[[], Sequence[RegistrableTool]]]" = None,
) -> int:
    token = signals.token
    # Local imports keep ``agentao --help`` snappy and avoid pulling
    # the LLM stack when the user only inspects --help.
    from ..embedding import build_from_environment
    from ..host.models import PermissionDecisionEvent
    from ..permissions import PermissionMode
    from ..replay import ReplayConfig
    from ..transport import EventType, NonInteractiveTransport
    from ..transport.non_interactive import DEFAULT_MAX_DENIALS
    from .session import (
        dispatch_plugin_session_end, dispatch_plugin_session_start,
    )
    from .subcommands import _load_and_register_plugins

    cwd = _resolve_cwd(spec)
    permission_mode = _resolve_permission_mode(spec.permission_mode)
    # ``or`` would silently rewrite an explicit ``0`` to the default;
    # automation needs to keep the zero-iteration path testable.
    max_iterations = (
        DEFAULT_MAX_ITERATIONS
        if spec.max_iterations is None
        else spec.max_iterations
    )

    transport = NonInteractiveTransport(
        token=token,
        policy=spec.interaction_policy or "reject",
        max_denials=(
            DEFAULT_MAX_DENIALS if spec.max_denials is None else spec.max_denials
        ),
    )

    # spec.replay is authoritative — pass an explicit ReplayConfig so
    # the factory's disk auto-load is bypassed when ``replay: false``.
    replay_enabled = bool(spec.replay)
    replay_config = ReplayConfig(enabled=replay_enabled)

    factory_kwargs: Dict[str, Any] = dict(
        working_directory=cwd,
        transport=transport,
        replay_config=replay_config,
        bg_store=None,
    )
    # Only an explicit ``False``: the factory's default applies to an absent key.
    if spec.memory is False:
        factory_kwargs["memory_dir"] = None
    if spec.model is not None:
        factory_kwargs["model"] = spec.model
    if spec.base_url is not None:
        factory_kwargs["base_url"] = spec.base_url
    # When the spec carries non-empty instructions, route them through
    # the existing ``project_instructions`` kwarg on Agentao. The agent
    # short-circuits the AGENTAO.md disk read for any non-None value,
    # so a guard against both ``""`` and whitespace-only output is
    # necessary to avoid silently nuking the AGENTAO.md fallback. The
    # whitespace case shows up naturally with YAML block scalars
    # (``instructions: |\n  {{ extra }}\n``) when ``extra`` is empty —
    # Jinja's ``keep_trailing_newline=True`` leaves a bare ``"\n"``.
    if spec.instructions and spec.instructions.strip():
        factory_kwargs["project_instructions"] = spec.instructions

    from .._env import load_env_files
    from ..trust import decide, resolve_project_root

    decision: "Optional[TrustDecision]" = None
    try:
        # One decision for the run (design §5.2; ``--trust-project`` grants
        # this run only): the .env load, the factory and the hint all use it.
        decision = decide(resolve_project_root(cwd),
                          mode="trusted" if trust_project else "record")
        factory_kwargs["project_trust"] = decision
        # One project per process, as the interactive CLI: the project's
        # ``.env`` (when trusted) and ``~/.env`` go into ``os.environ``, so
        # tools and child processes see them too, not only the LLM settings.
        load_env_files(decision)
        # The environment that load produced: the factory reads no ``.env``
        # again, so a ``${VAR}`` cannot resolve twice, differently.
        factory_kwargs["environment"] = dict(os.environ)
        if spec.read_paths is not None:
            from ..capabilities.read_scope import ReadScopedFileSystem

            # Not the default filesystem, so the factory also leaves memory off.
            factory_kwargs["filesystem"] = ReadScopedFileSystem(
                cwd / Path(p).expanduser() for p in spec.read_paths
            )
        if extra_tools_factory is not None:
            try:
                factory_kwargs["extra_tools"] = list(extra_tools_factory())
            except SystemExit as exc:
                # It would pass the handler below: no result document, and the
                # factory's exit code (maybe ``0``) as the run's.
                raise RuntimeError(f"extra_tools_factory failed: {exc}") from exc
        agent = build_from_environment(**factory_kwargs)
    except Exception as exc:
        # JSON callers expect a parseable envelope for every failure
        # mode; without this branch a missing API key would give them
        # only a stderr line + non-zero exit, breaking automation.
        error_type, message, exit_code = _signal_interruption(token) or (
            "runtime_error", f"failed to construct agent: {exc}{_withheld_dotenv_hint(decision)}",
            EXIT_RUNTIME_ERROR,
        )
        _emit(
            RunResult(
                status="error",
                session_id="",
                cwd=str(cwd),
                model=spec.model or "",
                error=RunErrorEnvelope(type=error_type, message=message),
                warnings=warnings,
            ),
            output_format,
        )
        signals.result_code = exit_code
        return exit_code

    # A signal during the build cancelled the run, and the build finished
    # anyway. Stop here rather than load plugins, fetch skills and run hooks
    # nobody wants any more.
    if _signal_interruption(token) is not None:
        return _fail_built(
            agent, cwd, warnings, output_format, "interrupted", "", 0,
            signals=signals,
        )

    # Everything between the build and the turn. One ``try`` around it: an
    # exception here (a hook dispatch, a permission or skill call) used to end
    # the run with a traceback, no result document and the agent left open.
    # Now it ends through ``_fail_built``, which closes the agent and reports
    # ``interrupted`` instead when a signal already cancelled the run.
    replay_path: Optional[str] = None

    # Set once ``_set_up`` hands the run to ``_fail_built``: if that raises
    # (a closed stdout), the outer handler must not emit and close again.
    handed_off = False

    def _end_built(*args: Any, **kwargs: Any) -> int:
        nonlocal handed_off
        handed_off = True
        return _fail_built(*args, **kwargs)

    def _set_up() -> Optional[int]:
        """Prepare the built agent; an exit code ends the run early."""
        nonlocal replay_path
        # Mirror the interactive CLI's session.py wiring: ToolExecutor reads
        # ``tool_runner._session_id`` when stamping PreToolUse/PostToolUse
        # hook payloads, so plugins lose Session correlation without this.
        try:
            agent.tool_runner._session_id = agent._session_id
        except AttributeError:  # pragma: no cover - test stubs without the attr
            pass

        # Permission mode + read-only flag, through the one helper the CLI's
        # ``/mode`` and ACP ``session/set_mode`` also use. The engine's
        # ``read-only`` preset is empty by design; the runner's gate
        # (``ToolRunner.readonly_active``) enforces read-only from either the
        # flag or the engine's mode, and the helper emits both replay events —
        # here the run's posture differs from the engine's ``workspace-write``
        # default, so ``--permission-mode`` lands in the replay file as a
        # transition with ``cause="run"``.
        if agent.permission_engine is not None:
            from ..runtime.permission_mode import apply_permission_mode

            apply_permission_mode(agent, permission_mode, cause="run")
        else:
            agent.tool_runner.set_readonly_mode(
                permission_mode == PermissionMode.READ_ONLY,
            )

        if agent.permission_engine is not None:
            engine_allow, engine_deny = _spec_engine_rules(spec)
            if engine_allow or engine_deny:
                from ..permissions import PermissionRuleError

                try:
                    agent.permission_engine.add_run_rules(
                        allow=engine_allow,
                        deny=engine_deny,
                        source="run-spec",
                    )
                except PermissionRuleError as exc:
                    # Backstop only. ``_execute_run`` validates these same
                    # rules — from the same converter — before the agent is
                    # built, so this is reachable only if a caller reaches
                    # ``_run_pipeline`` directly. Kept because the envelope
                    # is still the right answer if that happens: a traceback
                    # here would give a JSON caller nothing to parse.
                    return _end_built(
                        agent, cwd, warnings, output_format,
                        "invalid_spec", f"invalid permissions rule: {exc}",
                        EXIT_INVALID_USAGE, signals=signals,
                    )

        if spec.thinking is not None:
            from ..llm.thinking import ThinkingUnsupported

            try:
                _apply_thinking(agent.llm, spec.thinking)
            except ValueError as exc:
                # A client with nowhere to write a level is the runtime's
                # problem, not the spec's: exit 1, like a failed construction.
                if isinstance(exc, ThinkingUnsupported):
                    return _end_built(
                        agent, cwd, warnings, output_format,
                        "runtime_error", f"cannot set thinking: {exc}",
                        EXIT_RUNTIME_ERROR, signals=signals,
                    )
                return _end_built(
                    agent, cwd, warnings, output_format,
                    "invalid_spec", f"invalid thinking: {exc}", EXIT_INVALID_USAGE,
                    signals=signals,
                )

        _report_withheld(agent, warnings)
        # A plugin failure that cannot cost a hook (discovery, an MCP name
        # clash, a skill or agent that does not load in a plugin without
        # hooks) is caught inside the loader and does not raise. A hooks file
        # that fails as a whole (#760) or a skill or agent that does not load
        # in a plugin with hooks (#761) raises ``PluginFailClosedError``; any
        # other exception would leave a half-loaded agent. Fail closed on
        # either, as the interactive CLI and ACP do (#757).
        try:
            _load_and_register_plugins(agent)
        except Exception as exc:
            return _end_built(
                agent, cwd, warnings, output_format,
                "runtime_error", f"plugin load failed: {exc}", EXIT_RUNTIME_ERROR,
                signals=signals,
            )

        if _signal_interruption(token) is not None:
            return _end_built(
                agent, cwd, warnings, output_format, "interrupted", "", 0,
                signals=signals,
            )

        if spec.skills:
            available = set(agent.skill_manager.list_available_skills())
            missing = [s for s in spec.skills if s not in available]
            if missing:
                return _end_built(
                    agent, cwd, warnings, output_format,
                    "invalid_spec",
                    "missing skill(s): " + ", ".join(repr(s) for s in missing),
                    EXIT_INVALID_USAGE, signals=signals,
                )
            # The task is a pointer, not ``spec.prompt``. The active-skills block
            # renders it as ``Task:`` in the volatile tail, which is re-sent on
            # every request and never cached. The prompt is already the
            # first user message in history (#549).
            for skill_name in spec.skills:
                result = agent.skill_manager.activate_skill(
                    skill_name, task_description=_RUN_SPEC_SKILL_TASK,
                )
                # An MCP skill can still fail here (fetch or verification),
                # after the name check above passed. Do not drop it silently.
                if isinstance(result, str) and result.startswith("Error:"):
                    warnings.append(f"skill {skill_name!r}: {result}")

        # Skill activation can fetch from an MCP server; check again before the
        # replay file and the SessionStart hooks.
        if _signal_interruption(token) is not None:
            return _end_built(
                agent, cwd, warnings, output_format, "interrupted", "", 0,
                signals=signals,
            )

        if replay_enabled and agent.replay_manager is not None:
            try:
                path = agent.replay_manager.start(agent._session_id)
                if path is not None:
                    replay_path = str(path)
            except Exception as exc:  # pragma: no cover - best-effort
                warnings.append(f"replay start: {exc}")

        # SessionStart notices ride on the same channel SessionEnd's do. They are
        # collected here rather than printed, because a headless run has one
        # output and it is written at the end.
        warnings.extend(dispatch_plugin_session_start(
            agent, agent._session_id or "", source="startup",
        ))
        return None

    try:
        ended = _set_up()
    except Exception as exc:
        if handed_off:
            raise
        return _fail_built(
            agent, cwd, warnings, output_format,
            "runtime_error", f"run setup failed: {exc}", EXIT_RUNTIME_ERROR,
            signals=signals,
        )
    if ended is not None:
        return ended

    # From here the agent is closed however the run ends, also when the result
    # cannot be written (a closed stdout pipe) or ``chat()`` is interrupted by
    # something other than an ``Exception``.
    try:
        def _on_event(event: Any) -> None:
            if not isinstance(event, PermissionDecisionEvent):
                return
            if event.outcome == "deny":
                transport.record_rejection({
                    "type": "permission_denied",
                    "tool_name": event.tool_name,
                    "tool_call_id": event.tool_call_id,
                    "matched_rule": event.matched_rule,
                    "message": event.reason or "denied",
                })
                token.cancel(f"permission_denied: {event.tool_name}")
            elif event.outcome == "prompt":
                transport.queue_ask(
                    event.tool_name, event.tool_call_id, event.matched_rule,
                )

        agent.add_host_event_observer(_on_event)

        pre_usage = _usage_totals(agent.llm)

        tool_calls_count = 0
        captured_turn_id: Optional[str] = None
        incomplete_reason: Optional[str] = None
        finish_reason_missing = False

        def _on_transport_event(event: Any) -> None:
            nonlocal tool_calls_count, captured_turn_id, incomplete_reason
            nonlocal finish_reason_missing
            ev_type = getattr(event, "type", None)
            # A hook notice computed mid-turn — ``UserPromptSubmit``,
            # ``PostToolUse*``, ``SessionStart(source="compact")`` — has no other
            # way out on this surface: the dispatch sites are a chat loop, a tool
            # worker and the compaction coordinator, none of which owns an output.
            # ``warnings`` is the channel the two lifecycle dispatches already use
            # and is already serialized, so the notice lands in the same document
            # as the result it belongs to.
            if ev_type == EventType.PLUGIN_HOOK_FIRED:
                for _notice in (getattr(event, "data", None) or {}).get(
                    "user_notices"
                ) or []:
                    if isinstance(_notice, str) and _notice:
                        warnings.append(_notice)
                return
            # ``run_turn`` clears ``agent._current_turn_id`` in its finally
            # block, so by the time we serialize RunResult the field is
            # always None. Snapshot it on TURN_BEGIN so the JSON envelope
            # can correlate the run with replay / host events.
            if ev_type == EventType.TURN_BEGIN and captured_turn_id is None:
                captured_turn_id = getattr(agent, "_current_turn_id", None)
                return
            # The runtime reports a turn that produced no complete answer; the
            # classifier below turns that into a non-zero exit so a pipeline
            # can't read "the model said nothing" as success.
            if ev_type == EventType.TURN_END:
                _turn_data = getattr(event, "data", None) or {}
                incomplete_reason = _turn_data.get("incomplete_reason")
                # Reported on the envelope, never fed to ``_classify_outcome``:
                # exiting non-zero on this would fail every run against a provider
                # that never sends finish_reason. See RunResult.
                finish_reason_missing = bool(
                    _turn_data.get("finish_reason_missing", False)
                )
                return
            # ToolExecutor fires TOOL_START *before* the deny check, so
            # counting that event would over-report denied / user-cancelled
            # tools. TOOL_COMPLETE always fires last, with status set to
            # "ok" / "error" / "cancelled" — count the executed paths only
            # so the JSON ``tool_calls`` metric reflects real work.
            if ev_type != EventType.TOOL_COMPLETE:
                return
            data = getattr(event, "data", None) or {}
            if data.get("status") == "cancelled":
                return
            tool_calls_count += 1

        transport_unsubscribe = transport.subscribe(_on_transport_event)

        final_text = ""
        runtime_error: Optional[BaseException] = None
        turn_token = _TokenSnapshot(False, "")
        try:
            # A signal during the build or SessionStart has already cancelled the
            # run. Do not start a turn for it: the turn would still fire
            # UserPromptSubmit and record TURN_BEGIN before its first token check.
            if not token.is_cancelled:
                final_text = agent.chat(
                    spec.prompt or "",
                    max_iterations=max_iterations,
                    cancellation_token=token,
                )
        except Exception as exc:
            runtime_error = exc
        finally:
            # Snapshot the token as soon as the turn ends, before any cleanup. A
            # signal that lands after the turn (the cleanup, the SessionEnd hook,
            # the write) must not turn a finished run into an interrupted one.
            turn_token = _TokenSnapshot(token.is_cancelled, token.reason)
            signals.turn_done = True
            agent.remove_host_event_observer(_on_event)
            transport_unsubscribe()

        if replay_path is None and agent.replay_manager is not None:
            recorder = agent.replay_manager.recorder
            if recorder is not None:
                replay_path = str(recorder.path)

        error, exit_code, status = _classify_outcome(
            transport=transport,
            token=turn_token,
            runtime_error=runtime_error,
            max_iterations=max_iterations,
            incomplete_reason=incomplete_reason,
            final_text=final_text,
        )

        from ..llm.thinking import sent_thinking

        post_usage = _usage_totals(agent.llm)
        delta = {key: max(0, value - pre_usage[key]) for key, value in post_usage.items()}
        usage = RunUsage(
            total_tokens=delta["prompt_tokens"] + delta["completion_tokens"],
            **delta,
        )

        result = RunResult(
            status=status,
            session_id=agent._session_id or "",
            # Prefer the snapshot taken on TURN_BEGIN — ``run_turn`` clears
            # ``agent._current_turn_id`` in its finally block, so reading it
            # here would always serialize ``null``.
            turn_id=captured_turn_id or agent._current_turn_id,
            cwd=str(cwd),
            model=agent.llm.model,
            final_text=final_text if status == "ok" else None,
            error=error,
            replay_path=replay_path,
            usage=usage,
            tool_calls=tool_calls_count,
            finish_reason_missing=finish_reason_missing,
            thinking=sent_thinking(agent.llm),
            denials=[RunDenial(**d) for d in transport.denials],
            warnings=warnings,
            withheld=_withheld(agent),
        )

        # SessionEnd runs BEFORE the emit, not after it. The old order made a
        # `SessionEnd` hook's exit-2 stderr — which the reference routes to the
        # user — reach a headless user through no path at all: observers are
        # detached well above, and `_emit` writes the run's entire output. Moving
        # the dispatch up and carrying its notices on `warnings`, which is already
        # serialized, is the whole route.
        # ``other`` is upstream's own value for "none of the named causes", and a
        # non-interactive run genuinely ends with none of them — `prompt_input_exit`
        # means leaving an interactive prompt, which this surface has none of. Passed
        # explicitly so the value reads as a decision rather than a default.
        for notice in dispatch_plugin_session_end(
            agent, agent._session_id or "", reason="other",
        ):
            result.warnings.append(notice)

        _emit(result, output_format)
        signals.result_code = exit_code
        return exit_code
    finally:
        # A close that fails must not replace the run's exit code or error.
        try:
            agent.close()
        except Exception:
            pass


def _classify_outcome(
    *,
    transport,
    token,
    runtime_error: Optional[BaseException],
    max_iterations: int,
    incomplete_reason: Optional[str] = None,
    final_text: str = "",
) -> Tuple[Optional[RunErrorEnvelope], int, str]:
    """Map post-chat state to ``(error_envelope, exit_code, status)``.

    ``incomplete_reason`` is the TURN_END classification of a turn that ended
    without a complete model answer (see :data:`_INCOMPLETE_OUTCOMES`, else
    ``None``). It is checked last, so every outcome that *explains* the
    missing answer — rejection, max-iterations, cancellation, a raised
    error — keeps its own more specific code. ``final_text`` is the turn's
    return value, used to surface the provider's actual message on the
    ``llm_error`` path (where it holds the ``[LLM API error: …]`` notice).
    """

    if transport.rejection is not None:
        return (
            RunErrorEnvelope(**transport.rejection),
            EXIT_PERMISSION_OR_INTERACTION,
            "error",
        )
    if transport.max_iterations_hit:
        return (
            RunErrorEnvelope(
                type="max_iterations",
                message=(
                    f"reached max tool call iterations ({max_iterations}); "
                    "response may be incomplete."
                ),
            ),
            EXIT_MAX_ITERATIONS,
            "error",
        )
    if token.is_cancelled:
        # SIGINT / SIGTERM path. ``runtime/turn.py`` already swallowed the
        # KeyboardInterrupt and returned sentinel text. The token keeps the
        # first signal's reason, so a SIGTERM after a Ctrl+C still exits 130.
        return (
            RunErrorEnvelope(
                type="interrupted",
                message=f"interrupted ({token.reason or 'sigint'})",
            ),
            EXIT_TERMINATED if token.reason == "sigterm" else EXIT_INTERRUPTED,
            "error",
        )
    if runtime_error is not None:
        return (
            RunErrorEnvelope(type="runtime_error", message=str(runtime_error)),
            EXIT_RUNTIME_ERROR,
            "error",
        )
    if incomplete_reason is not None:
        # The turn completed, but there is no complete model answer to return.
        # Exiting 0 here would hand a pipeline the bare "[No response]"
        # placeholder — or the harness's own abort text — as if the model had
        # said it. Any tool calls the turn made still ran (see ``tool_calls``
        # on the same envelope), so the wording never claims nothing happened.
        envelope_type, detail = _INCOMPLETE_OUTCOMES.get(
            incomplete_reason,
            ("empty_response", "the model produced no answer"),
        )
        # On the ``llm_error`` path the turn's return value is the harness's
        # ``[LLM API error: …]`` notice — the provider's actual failure. Surface
        # it so the envelope is as informative as a raised ``runtime_error``,
        # rather than dropping it behind the generic stem when ``final_text`` is
        # nulled for a non-"ok" status.
        # The ``hook_stop`` path is the same case: the text is the hook's own
        # reason (``[Blocked by hook] …`` / ``[Hook stopped] …`` / a
        # ``stopReason``), and ``final_text`` is nulled on the error envelope,
        # so dropping it here would leave a pipeline no way to see why.
        if incomplete_reason in ("llm_error", "hook_stop") and final_text.strip():
            message = f"{detail}: {final_text.strip()}"
        else:
            message = f"{detail}; the run produced no answer."
        return (
            RunErrorEnvelope(
                type=envelope_type,
                # Machine-readable discriminator: a consumer branching on the
                # variant must not have to parse ``message``.
                reason=incomplete_reason,
                message=message,
            ),
            EXIT_RUNTIME_ERROR,
            "error",
        )
    return None, EXIT_OK, "ok"


def _write_stderr(text: bytes) -> None:
    """Write to fd 2 from a signal handler (no buffered ``sys.stderr``)."""
    try:
        os.write(2, text)
    except OSError:
        pass


def _install_signal_handlers(
    token, signals: Optional[_RunSignals] = None,
) -> Tuple[Any, Any]:
    """Route SIGINT and SIGTERM through the run's token.

    The reason names the signal (``"sigint"`` / ``"sigterm"``), and
    :func:`_classify_outcome` maps it to exit code 130 or 143. The first
    signal decides the code, also on the quick exit below.

    The first signal only cancels: the turn stops at its next check and the
    run still writes its result. It also writes one line to stderr, so a
    user whose run is stuck in a step that does not check the token (an MCP
    handshake, a blocked tool) sees that the signal arrived. Once the turn
    has finished the line says so instead of inviting a second signal.

    A second signal at least :data:`_SIGNAL_DEBOUNCE_S` after the first
    exits at once. Sooner, it is taken for the same interrupt delivered
    twice and ignored. The quick exit flushes stdout and exits with the
    result's code once the result is written, else with the first signal's
    code and no result. Without it, a tool that blocks and never checks the
    token would leave ``kill`` with no effect, and a supervisor would have
    to escalate to SIGKILL. It runs no other cleanup: shell children run in
    their own session, so one still running is left behind.

    Returns the previous handlers so :func:`_restore_signal_handlers`
    can put them back. ``(None, None)`` is returned when the install
    fails (not on the main thread); the restore is then a no-op.
    """
    if signals is None:
        signals = _RunSignals(token)

    def _on_signal(signum, frame):  # noqa: ARG001
        now = time.monotonic()
        is_term = signum == signal.SIGTERM
        if signals.first_code is None:
            signals.first_code = EXIT_TERMINATED if is_term else EXIT_INTERRUPTED
            signals.first_at = now
            if signals.result_code is not None:
                _write_stderr(b"agentao run: result written, closing\n")
            elif signals.turn_done:
                _write_stderr(
                    b"agentao run: the turn has finished, writing its result;"
                    b" a second signal exits now without it\n"
                )
            else:
                _write_stderr(
                    b"agentao run: cancelling; send the signal again to exit now\n"
                )
            token.cancel_from_signal("sigterm" if is_term else "sigint")
            return
        if now - signals.first_at < _SIGNAL_DEBOUNCE_S:
            return
        _write_stderr(b"agentao run: second signal, exiting now\n")
        if signals.result_code is not None:
            # Only a written result is flushed. Before that, the buffer can
            # hold part of a result ``_emit`` is still writing, and a flush
            # would hand the caller a truncated document.
            try:
                sys.stdout.flush()
            except Exception:
                pass
        os._exit(
            signals.result_code
            if signals.result_code is not None
            else signals.first_code
        )

    try:
        # ``None`` means the previous handler was not set from Python (an
        # embedding host). It cannot be put back, and returning it would make
        # the restore a no-op that leaves this run's handler, with its quick
        # exit, installed after the run. Restore the default action instead.
        prev_sigint = signal.signal(signal.SIGINT, _on_signal)
        if prev_sigint is None:
            prev_sigint = signal.SIG_DFL
    except (ValueError, OSError):
        return None, None
    try:
        prev_sigterm = signal.signal(signal.SIGTERM, _on_signal)
        if prev_sigterm is None:
            prev_sigterm = signal.SIG_DFL
    except (ValueError, OSError):
        # Do not leave SIGINT bound to this run's token when the pair
        # cannot be installed; the caller's restore is a no-op then.
        try:
            signal.signal(signal.SIGINT, prev_sigint)
        except (ValueError, OSError):
            pass
        return None, None
    return prev_sigint, prev_sigterm


def _restore_signal_handlers(prev_sigint, prev_sigterm) -> None:
    if prev_sigint is None and prev_sigterm is None:
        return
    try:
        if prev_sigint is not None:
            signal.signal(signal.SIGINT, prev_sigint)
        if prev_sigterm is not None:
            signal.signal(signal.SIGTERM, prev_sigterm)
    except (ValueError, OSError):
        pass


__all__ = [
    "DEFAULT_MAX_ITERATIONS",
    "EXIT_INTERRUPTED",
    "EXIT_INVALID_USAGE",
    "EXIT_MAX_ITERATIONS",
    "EXIT_OK",
    "EXIT_PERMISSION_OR_INTERACTION",
    "EXIT_RUNTIME_ERROR",
    "EXIT_TERMINATED",
    "_execute_with_args",
    "add_run_subparser",
    "execute",
]
