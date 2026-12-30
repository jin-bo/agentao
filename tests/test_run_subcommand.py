"""Tests for the non-interactive ``agentao run`` subcommand pipeline.

Covers the M0 test matrix from
``docs/history/implementation/non-interactive-run-plan.md``: spec loading,
merge rules, output formats, exit codes, permission injection
ordering, observer-only emit gate, replay override, ASK
``tool_call_id`` correlation, and read-only enforcement.

These tests exercise the pipeline directly via
``agentao.cli.run._execute_with_args``; we patch ``agent.chat`` so no
real LLM calls happen.
"""

from __future__ import annotations

import argparse
import io
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest


def _trusted(root):
    """A session-only grant for ``root``: the project's MCP servers load (and
    no trust record is written)."""
    from agentao.trust import decide

    return decide(root, mode="trusted")

# Agentao here writes to the process cwd: see ``isolated_cwd`` in conftest.py.
pytestmark = pytest.mark.usefixtures("isolated_cwd")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _build_args(**overrides: Any) -> argparse.Namespace:
    """Build a default ``args`` namespace; tests override a few fields."""
    return argparse.Namespace(
        spec_path=overrides.get("spec_path"),
        prompt=overrides.get("prompt"),
        output_format=overrides.get("output_format"),
        model=overrides.get("model"),
        base_url=overrides.get("base_url"),
        permission_mode=overrides.get("permission_mode"),
        interaction_policy=overrides.get("interaction_policy"),
        max_iterations=overrides.get("max_iterations"),
        skills=overrides.get("skills"),
        replay=overrides.get("replay"),
        memory=overrides.get("memory"),
        trust_project=overrides.get("trust_project", False),
    )


class _TtyStdin(io.StringIO):
    """``io.StringIO`` that reports as a TTY — emulates a terminal."""

    def isatty(self) -> bool:  # pragma: no cover - trivial
        return True


class _PipedStdin(io.StringIO):
    """``io.StringIO`` that reports as a non-TTY (piped data)."""

    def isatty(self) -> bool:  # pragma: no cover - trivial
        return False


def _no_stdin(monkeypatch) -> None:
    """Install a TTY stdin so ``_load_spec`` skips the stdin read path."""
    monkeypatch.setattr(sys, "stdin", _TtyStdin(""))


@pytest.fixture
def stub_pipeline(monkeypatch, tmp_path):
    """Patch ``build_from_environment`` and the agent's chat / runtime
    enough that the pipeline can run without an LLM. Returns a
    ``StubAgent`` factory the test customizes.
    """

    captured: Dict[str, Any] = {}

    class StubAgent:
        def __init__(self, transport, replay_config, working_directory, **kw):
            self.working_directory = Path(working_directory).resolve()
            self.transport = transport
            self._session_id = "session-test"
            self._current_turn_id = "turn-test"
            self._plugin_hook_rules: list = []
            self.replay_manager = None
            self.permission_engine = None
            self.tool_runner = type(
                "TR", (),
                {"set_readonly_mode": lambda self_, enabled: None},
            )()
            self.skill_manager = type(
                "SM", (),
                {
                    "list_available_skills": lambda self_: [],
                    "activate_skill": lambda self_, name, task_description="": "ok",
                },
            )()

            class _Llm:
                model = "stub-model"
                total_prompt_tokens = 0
                total_completion_tokens = 0

            self.llm = _Llm()
            captured["agent"] = self
            captured["transport"] = transport
            captured["replay_config"] = replay_config

        def chat(self, prompt, max_iterations=100, cancellation_token=None):
            captured["chat_prompt"] = prompt
            captured["max_iterations"] = max_iterations
            captured["cancellation_token"] = cancellation_token
            return "stub final text"

        def add_host_event_observer(self, cb):
            captured.setdefault("observers", []).append(cb)
            return cb

        def remove_host_event_observer(self, cb):
            obs = captured.get("observers", [])
            if cb in obs:
                obs.remove(cb)
                return True
            return False

        def close(self):
            captured["closed"] = True

    def _factory(**kwargs):
        captured["factory_kwargs"] = kwargs
        return StubAgent(**kwargs)

    # ``_run_pipeline`` imports ``build_from_environment`` lazily, so
    # the patch lands on the module the import resolves against.
    monkeypatch.setattr(
        "agentao.embedding.build_from_environment", _factory,
    )
    # No plugin loading in tests.
    monkeypatch.setattr(
        "agentao.cli.subcommands._load_and_register_plugins",
        lambda agent: None,
    )
    return captured, StubAgent


# ---------------------------------------------------------------------------
# Spec loading & merge rules
# ---------------------------------------------------------------------------


def test_yaml_spec_loads(monkeypatch, tmp_path, stub_pipeline, capsys):
    captured, _ = stub_pipeline
    spec_path = tmp_path / "task.yaml"
    spec_path.write_text(
        "prompt: hello world\npermission_mode: read-only\n",
        encoding="utf-8",
    )
    _no_stdin(monkeypatch)
    from agentao.cli import run

    args = _build_args(spec_path=str(spec_path), output_format="text")
    rc = run._execute_with_args(args)
    assert rc == 0
    assert captured["chat_prompt"] == "hello world"
    assert captured["factory_kwargs"]["bg_store"] is None
    out = capsys.readouterr().out
    assert "stub final text" in out


def test_json_spec_loads(monkeypatch, tmp_path, stub_pipeline, capsys):
    captured, _ = stub_pipeline
    spec_path = tmp_path / "task.json"
    spec_path.write_text(
        json.dumps({"prompt": "via json", "permission_mode": "workspace-write"}),
        encoding="utf-8",
    )
    _no_stdin(monkeypatch)
    from agentao.cli import run

    args = _build_args(spec_path=str(spec_path), output_format="text")
    rc = run._execute_with_args(args)
    assert rc == 0
    assert captured["chat_prompt"] == "via json"


def test_permission_mode_lands_in_the_replay_timeline(
    monkeypatch, tmp_path, stub_pipeline, capsys,
):
    """``--permission-mode`` is a transition off the engine's default.

    The stub agent elsewhere in this file has ``permission_engine=None``,
    which is the fallback branch. With a real engine the run goes through
    ``runtime/permission_mode.py::apply_permission_mode``, the same helper
    ``/mode`` and ACP ``session/set_mode`` use, so a replay of the run says
    which posture it ran under instead of only showing the denials.
    """
    captured, StubAgent = stub_pipeline
    from agentao.permissions import PermissionEngine, PermissionMode
    from agentao.transport import EventType

    events: list = []

    def _factory(**kwargs):
        agent = StubAgent(**kwargs)
        agent.permission_engine = PermissionEngine(project_root=tmp_path)
        agent.tool_runner = type(
            "TR", (),
            {"set_readonly_mode": lambda self_, enabled: captured.__setitem__(
                "readonly_flag", enabled,
            )},
        )()
        real_emit = agent.transport.emit
        agent.transport.emit = lambda event: (
            events.append(event), real_emit(event),
        )[1]
        return agent

    monkeypatch.setattr("agentao.embedding.build_from_environment", _factory)
    _no_stdin(monkeypatch)
    from agentao.cli import run

    args = _build_args(prompt="hi", permission_mode="read-only",
                       output_format="text")
    assert run._execute_with_args(args) == 0

    agent = captured["agent"]
    assert agent.permission_engine.active_mode is PermissionMode.READ_ONLY
    assert captured["readonly_flag"] is True
    modes = [e for e in events if e.type is EventType.PERMISSION_MODE_CHANGED]
    assert [e.data for e in modes] == [
        {"previous": "workspace-write", "current": "read-only", "cause": "run"},
    ]


def test_invalid_yaml_exits_2(monkeypatch, tmp_path, stub_pipeline, capsys):
    spec_path = tmp_path / "task.yaml"
    spec_path.write_text("prompt: [unterminated\n", encoding="utf-8")
    _no_stdin(monkeypatch)
    from agentao.cli import run

    args = _build_args(spec_path=str(spec_path), output_format="text")
    rc = run._execute_with_args(args)
    assert rc == run.EXIT_INVALID_USAGE


def test_unknown_field_exits_2(monkeypatch, tmp_path, stub_pipeline, capsys):
    spec_path = tmp_path / "task.yaml"
    spec_path.write_text(
        "prompt: hi\nunknown_field: 1\n",
        encoding="utf-8",
    )
    _no_stdin(monkeypatch)
    from agentao.cli import run

    args = _build_args(spec_path=str(spec_path), output_format="text")
    rc = run._execute_with_args(args)
    assert rc == run.EXIT_INVALID_USAGE


def test_spec_and_stdin_together_exit_2(
    monkeypatch, tmp_path, stub_pipeline, capsys,
):
    spec_path = tmp_path / "task.yaml"
    spec_path.write_text("prompt: hi\n", encoding="utf-8")
    monkeypatch.setattr(sys, "stdin", _PipedStdin("prompt: world"))
    from agentao.cli import run

    args = _build_args(spec_path=str(spec_path), output_format="text")
    rc = run._execute_with_args(args)
    assert rc == run.EXIT_INVALID_USAGE


def test_cli_flag_overrides_spec_scalar(
    monkeypatch, tmp_path, stub_pipeline, capsys,
):
    captured, _ = stub_pipeline
    spec_path = tmp_path / "task.yaml"
    spec_path.write_text(
        "prompt: from spec\nmax_iterations: 8\n",
        encoding="utf-8",
    )
    _no_stdin(monkeypatch)
    from agentao.cli import run

    args = _build_args(spec_path=str(spec_path), max_iterations=42, output_format="text")
    rc = run._execute_with_args(args)
    assert rc == 0
    assert captured["max_iterations"] == 42


def test_repeated_skill_replaces_spec_skills():
    """Repeated ``--skill`` overrides ``skills:`` from the spec wholesale."""
    from agentao.cli.run import _apply_cli_overrides
    from agentao.cli.run_models import RunSpec

    spec = RunSpec.model_validate({
        "prompt": "hi", "skills": ["alpha", "beta"],
    })
    args = _build_args(prompt=None, skills=["gamma"])
    merged = _apply_cli_overrides(spec, args)
    assert merged.skills == ["gamma"]


# ---------------------------------------------------------------------------
# Output contract
# ---------------------------------------------------------------------------


def test_format_text_emits_only_final_text(
    monkeypatch, tmp_path, stub_pipeline, capsys,
):
    _no_stdin(monkeypatch)
    from agentao.cli import run

    args = _build_args(prompt="hi", output_format="text")
    rc = run._execute_with_args(args)
    assert rc == 0
    out = capsys.readouterr().out.strip()
    assert out == "stub final text"


def test_format_json_emits_structured_envelope(
    monkeypatch, tmp_path, stub_pipeline, capsys,
):
    _no_stdin(monkeypatch)
    from agentao.cli import run

    args = _build_args(prompt="hi", output_format="json")
    rc = run._execute_with_args(args)
    assert rc == 0
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert payload["status"] == "ok"
    assert payload["final_text"] == "stub final text"
    assert payload["cwd"]
    assert payload["model"] == "stub-model"


def test_usage_carries_the_cache_parts_of_the_prompt_as_a_delta(
    monkeypatch, tmp_path, stub_pipeline, capsys,
):
    """``usage`` is a delta over the run. The two cache counts are parts of
    ``prompt_tokens`` — billed at another rate — so they do not enter
    ``total_tokens`` a second time."""
    _no_stdin(monkeypatch)
    from agentao.cli import run

    _captured, StubAgent = stub_pipeline

    def chat(self, prompt, max_iterations=100, cancellation_token=None):
        # What was already on the client before this run must not be reported.
        assert (self.llm.total_cache_read_tokens, self.llm.total_cache_creation_tokens) == (50, 5)
        self.llm.total_prompt_tokens += 5000
        self.llm.total_completion_tokens += 40
        self.llm.total_cache_read_tokens += 4000
        self.llm.total_cache_creation_tokens += 200
        return "stub final text"

    real_init = StubAgent.__init__

    def init(self, **kwargs):
        real_init(self, **kwargs)
        self.llm.total_cache_read_tokens = 50
        self.llm.total_cache_creation_tokens = 5

    monkeypatch.setattr(StubAgent, "__init__", init)
    monkeypatch.setattr(StubAgent, "chat", chat)

    assert run._execute_with_args(_build_args(prompt="hi", output_format="json")) == 0
    assert json.loads(capsys.readouterr().out)["usage"] == {
        "prompt_tokens": 5000, "completion_tokens": 40, "total_tokens": 5040,
        "cache_read_tokens": 4000, "cache_creation_tokens": 200,
        "reasoning_tokens": 0,
    }


def test_usage_carries_the_reasoning_part_of_the_completion_as_a_delta(
    monkeypatch, stub_pipeline, capsys,
):
    """``reasoning_tokens`` is a part of ``completion_tokens``, a delta over
    the run like the rest, and not added to ``total_tokens`` (#550)."""
    _no_stdin(monkeypatch)
    from agentao.cli import run

    _captured, StubAgent = stub_pipeline

    def chat(self, prompt, max_iterations=100, cancellation_token=None):
        self.llm.total_completion_tokens += 40
        self.llm.total_reasoning_tokens += 25
        return "stub final text"

    real_init = StubAgent.__init__

    def init(self, **kwargs):
        real_init(self, **kwargs)
        self.llm.total_reasoning_tokens = 9

    monkeypatch.setattr(StubAgent, "__init__", init)
    monkeypatch.setattr(StubAgent, "chat", chat)

    assert run._execute_with_args(_build_args(prompt="hi", output_format="json")) == 0
    usage = json.loads(capsys.readouterr().out)["usage"]
    assert usage["reasoning_tokens"] == 25
    assert usage["total_tokens"] == usage["prompt_tokens"] + usage["completion_tokens"]


def test_usage_reports_no_cache_counts_for_a_client_that_keeps_none(
    monkeypatch, tmp_path, stub_pipeline, capsys,
):
    """The stub client has no cache totals at all — a host's own may not."""
    _no_stdin(monkeypatch)
    from agentao.cli import run

    assert run._execute_with_args(_build_args(prompt="hi", output_format="json")) == 0
    usage = json.loads(capsys.readouterr().out)["usage"]
    assert (usage["cache_read_tokens"], usage["cache_creation_tokens"]) == (0, 0)


# ---------------------------------------------------------------------------
# Empty model turn — must not read as success
# ---------------------------------------------------------------------------


def _emit_incomplete_turn(kind: str, final_text: str):
    """Build a ``chat`` stub that ends the turn the way the runtime does when
    the model returns no usable answer."""
    from agentao.transport import AgentEvent, EventType

    def chat(self, prompt, max_iterations=100, cancellation_token=None):
        self.transport.emit(AgentEvent(EventType.TURN_END, {
            "final_text": final_text,
            "status": "ok",
            "error": None,
            "tool_count": 0,
            "incomplete_reason": kind,
        }))
        return final_text

    return chat


def _real_turn_end_payload(content, *, reasoning=None) -> Dict[str, Any]:
    """Drive a real Agentao turn and return the TURN_END payload it emits.

    The other tests here hand-write that payload, which leaves the producer
    (``runtime/turn.py``) and this module's reader (``run.py``) agreeing only
    by coincidence of a string literal. This reaches for the real thing so the
    seam is covered.
    """
    from agentao import Agentao
    from agentao.transport import EventType

    agent = Agentao(
        api_key="test-key", base_url="https://example.test/v1",
        model="test-model", working_directory=Path.cwd(),
    )
    message = SimpleNamespace(
        content=content, tool_calls=None, reasoning_content=reasoning,
    )
    response = SimpleNamespace(
        choices=[SimpleNamespace(message=message, finish_reason="stop")],
        usage=None, model="test-model",
    )
    agent._llm_call = lambda messages, tools, token: response

    seen: List[Dict[str, Any]] = []
    agent.transport.subscribe(
        lambda ev: seen.append(dict(getattr(ev, "data", None) or {}))
        if getattr(ev, "type", None) == EventType.TURN_END else None
    )
    agent.chat("hi")
    assert seen, "real turn emitted no TURN_END"
    return seen[-1]


def test_run_consumes_the_real_runtime_turn_end_payload(
    monkeypatch, tmp_path, stub_pipeline, capsys,
):
    """Bind the producer to the consumer.

    Feeding run.py the payload the *real* runtime emits means renaming the
    field in turn.py breaks this test, instead of silently disabling the guard
    while every hand-written-payload test stays green.
    """
    payload = _real_turn_end_payload("   \n  ")
    assert payload["incomplete_reason"] == "no_output", (
        "real runtime stopped classifying an empty turn"
    )

    captured, StubAgent = stub_pipeline
    from agentao.transport import AgentEvent, EventType

    def chat(self, prompt, max_iterations=100, cancellation_token=None):
        self.transport.emit(AgentEvent(EventType.TURN_END, payload))
        return payload["final_text"]

    monkeypatch.setattr(StubAgent, "chat", chat)
    _no_stdin(monkeypatch)
    from agentao.cli import run

    rc = run._execute_with_args(_build_args(prompt="hi", output_format="json"))

    assert rc == run.EXIT_RUNTIME_ERROR
    assert json.loads(capsys.readouterr().out)["error"]["type"] == "empty_response"


def test_empty_turn_exits_non_zero_with_envelope(
    monkeypatch, tmp_path, stub_pipeline, capsys,
):
    """The regression this guards: an empty model turn used to exit 0 with the
    bare placeholder as ``final_text``, indistinguishable from a real answer."""
    captured, StubAgent = stub_pipeline
    monkeypatch.setattr(
        StubAgent, "chat", _emit_incomplete_turn("no_output", "[No response]"),
    )
    _no_stdin(monkeypatch)
    from agentao.cli import run

    args = _build_args(prompt="hi", output_format="json")
    rc = run._execute_with_args(args)

    assert rc == run.EXIT_RUNTIME_ERROR
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "error"
    assert payload["error"]["type"] == "empty_response"
    # The placeholder must never be served as the result.
    assert payload.get("final_text") is None


def test_reasoning_only_turn_reports_distinct_diagnostic(
    monkeypatch, tmp_path, stub_pipeline, capsys,
):
    captured, StubAgent = stub_pipeline
    monkeypatch.setattr(
        StubAgent, "chat",
        _emit_incomplete_turn("reasoning_only", "[No text response]"),
    )
    _no_stdin(monkeypatch)
    from agentao.cli import run

    args = _build_args(prompt="hi", output_format="json")
    rc = run._execute_with_args(args)

    assert rc == run.EXIT_RUNTIME_ERROR
    payload = json.loads(capsys.readouterr().out)
    assert payload["error"]["type"] == "empty_response"
    # Structural discriminator, not a substring of a human-facing sentence.
    assert payload["error"]["reason"] == "reasoning_only"


def test_empty_turn_text_mode_writes_stderr_diagnostic(
    monkeypatch, tmp_path, stub_pipeline, capsys,
):
    """Text mode suppresses ``final_text`` on error, so without the stderr
    diagnostic a non-zero exit would carry no explanation at all."""
    captured, StubAgent = stub_pipeline
    monkeypatch.setattr(
        StubAgent, "chat", _emit_incomplete_turn("no_output", "[No response]"),
    )
    _no_stdin(monkeypatch)
    from agentao.cli import run

    args = _build_args(prompt="hi", output_format="text")
    rc = run._execute_with_args(args)

    assert rc == run.EXIT_RUNTIME_ERROR
    streams = capsys.readouterr()
    assert streams.out.strip() == ""
    assert "empty response" in streams.err


@pytest.mark.parametrize(
    "reason, expected_type, expected_phrase",
    [
        ("length_truncated", "length_truncated", "cut off at the token limit"),
        ("doom_loop", "doom_loop", "doom-loop detector"),
        # A turn a plugin hook ended. Its own `type`, not `empty_response`:
        # the run was stopped deliberately by the operator's own
        # configuration, which a pipeline may want to treat differently from
        # anything the model or the harness did. The phrase is event-agnostic
        # because `PreToolUse` reaches this path too, not only `PostToolUse*`.
        ("hook_stop", "hook_stop", "plugin hook returned continue:false"),
    ],
)
def test_harness_halted_turn_exits_non_zero_with_own_type(
    monkeypatch, tmp_path, stub_pipeline, capsys,
    reason, expected_type, expected_phrase,
):
    """A turn the harness halted must not exit 0 serving its canned string.

    These get their own ``type`` rather than ``empty_response``: the model did
    answer-ish things, the harness cut the turn short, and a pipeline may want
    to retry those differently from "the model said nothing".
    """
    captured, StubAgent = stub_pipeline
    monkeypatch.setattr(
        StubAgent, "chat", _emit_incomplete_turn(reason, "[halted]"),
    )
    _no_stdin(monkeypatch)
    from agentao.cli import run

    rc = run._execute_with_args(_build_args(prompt="hi", output_format="json"))

    assert rc == run.EXIT_RUNTIME_ERROR
    payload = json.loads(capsys.readouterr().out)
    assert payload["error"]["type"] == expected_type
    assert payload["error"]["reason"] == reason
    assert expected_phrase in payload["error"]["message"]
    assert payload.get("final_text") is None


def test_llm_error_turn_exits_non_zero_and_surfaces_provider_message(
    monkeypatch, tmp_path, stub_pipeline, capsys,
):
    """An LLM call that failed outright must not exit 0 serving its own
    ``[LLM API error: …]`` notice as the model's answer. It exits 1 as
    ``runtime_error`` with ``reason: "llm_error"``, and the envelope surfaces
    the provider's actual message rather than a generic stem.
    """
    captured, StubAgent = stub_pipeline
    monkeypatch.setattr(
        StubAgent, "chat",
        _emit_incomplete_turn("llm_error", "[LLM API error: 502 Bad Gateway]"),
    )
    _no_stdin(monkeypatch)
    from agentao.cli import run

    rc = run._execute_with_args(_build_args(prompt="hi", output_format="json"))

    assert rc == run.EXIT_RUNTIME_ERROR
    payload = json.loads(capsys.readouterr().out)
    assert payload["error"]["type"] == "runtime_error"
    assert payload["error"]["reason"] == "llm_error"
    assert "502 Bad Gateway" in payload["error"]["message"]
    assert payload.get("final_text") is None


def test_hook_stop_turn_surfaces_the_hooks_reason(
    monkeypatch, tmp_path, stub_pipeline, capsys,
):
    """A ``UserPromptSubmit`` block returns ``[Blocked by hook] <reason>``.
    ``final_text`` is nulled on the error envelope, so the message must carry
    the reason or a pipeline cannot see why the run stopped."""
    captured, StubAgent = stub_pipeline
    monkeypatch.setattr(
        StubAgent, "chat",
        _emit_incomplete_turn("hook_stop", "[Blocked by hook] not this prompt"),
    )
    _no_stdin(monkeypatch)
    from agentao.cli import run

    rc = run._execute_with_args(_build_args(prompt="hi", output_format="json"))

    assert rc == run.EXIT_RUNTIME_ERROR
    payload = json.loads(capsys.readouterr().out)
    assert payload["error"]["reason"] == "hook_stop"
    assert "not this prompt" in payload["error"]["message"]
    assert payload.get("final_text") is None


def test_incomplete_outcomes_covers_every_runtime_reason():
    """The CLI outcome table must key on exactly the runtime's wire vocabulary.

    ``_INCOMPLETE_OUTCOMES`` hand-copies the ``INCOMPLETE_*`` values as literals
    to avoid importing runtime internals at module scope (see its comment). That
    duplication is safe only while the two vocabularies stay in lockstep: a
    runtime value with no table entry falls through to the generic
    ``empty_response`` stem instead of its own ``type``. Bind them here so a
    future rename/addition on either side fails loudly rather than silently
    misclassifying.
    """
    from agentao.cli.run import _INCOMPLETE_OUTCOMES
    from agentao.runtime.chat_loop import INCOMPLETE_ANSWER_REASONS

    assert set(_INCOMPLETE_OUTCOMES) == INCOMPLETE_ANSWER_REASONS


def test_normal_turn_still_exits_ok(monkeypatch, tmp_path, stub_pipeline, capsys):
    """A turn that emits TURN_END without a classification stays a success."""
    captured, StubAgent = stub_pipeline
    monkeypatch.setattr(
        StubAgent, "chat", _emit_incomplete_turn(None, "the answer is 42"),
    )
    _no_stdin(monkeypatch)
    from agentao.cli import run

    args = _build_args(prompt="hi", output_format="json")
    rc = run._execute_with_args(args)

    assert rc == run.EXIT_OK
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "ok"
    assert payload["final_text"] == "the answer is 42"


# ``empty_response`` is checked last, so any outcome that explains the missing
# answer keeps its own more specific exit code.
def test_cancelled_empty_turn_reports_interrupted_not_empty():
    """A stream cancelled before its first token returns a normally-built empty
    response (``llm/client.py`` breaks out without raising), so both signals are
    live at once — cancellation must win."""
    from agentao.cli import run

    transport = SimpleNamespace(rejection=None, max_iterations_hit=False)
    token = SimpleNamespace(is_cancelled=True, reason="sigint")

    error, exit_code, status = run._classify_outcome(
        transport=transport, token=token, runtime_error=None,
        max_iterations=10, incomplete_reason="no_output",
    )

    assert exit_code == run.EXIT_INTERRUPTED
    assert error.type == "interrupted"


def test_max_iterations_empty_turn_reports_max_iterations():
    from agentao.cli import run

    transport = SimpleNamespace(rejection=None, max_iterations_hit=True)
    token = SimpleNamespace(is_cancelled=False, reason=None)

    error, exit_code, status = run._classify_outcome(
        transport=transport, token=token, runtime_error=None,
        max_iterations=10, incomplete_reason="no_output",
    )

    assert exit_code == run.EXIT_MAX_ITERATIONS
    assert error.type == "max_iterations"


def test_runtime_error_empty_turn_reports_runtime_error():
    from agentao.cli import run

    transport = SimpleNamespace(rejection=None, max_iterations_hit=False)
    token = SimpleNamespace(is_cancelled=False, reason=None)

    error, exit_code, status = run._classify_outcome(
        transport=transport, token=token, runtime_error=RuntimeError("boom"),
        max_iterations=10, incomplete_reason="no_output",
    )

    assert error.type == "runtime_error"
    assert "boom" in error.message


# ---------------------------------------------------------------------------
# Permission engine extension
# ---------------------------------------------------------------------------


def test_add_run_rules_pre_check_tier(tmp_path):
    """Spec deny pre-empts a user ``allow:*`` under workspace-write."""
    from agentao.permissions import PermissionEngine, PermissionMode

    engine = PermissionEngine(
        project_root=tmp_path,
        rules=[{"tool": "*", "action": "allow"}],
    )
    engine.set_mode(PermissionMode.WORKSPACE_WRITE)
    engine.add_run_rules(
        deny=[{"tool": "run_shell_command", "action": "deny"}],
    )
    detail = engine.decide_detail("run_shell_command", {"command": "rm -rf"})
    assert detail.decision.value == "deny"
    assert detail.reason == "injected:run-spec:run_shell_command"


def test_add_run_rules_full_access_still_blocks(tmp_path):
    """Spec deny pre-empts the ``full-access`` preset ``allow:*``."""
    from agentao.permissions import PermissionEngine, PermissionMode

    engine = PermissionEngine(project_root=tmp_path, rules=[])
    engine.set_mode(PermissionMode.FULL_ACCESS)
    engine.add_run_rules(
        deny=[{"tool": "run_shell_command", "action": "deny"}],
    )
    detail = engine.decide_detail("run_shell_command", {"command": "echo"})
    assert detail.decision.value == "deny"
    assert detail.reason.startswith("injected:run-spec:")


def test_add_run_rules_allow_does_not_override_user_deny(tmp_path):
    """Spec allow joins user list — a user deny earlier still wins."""
    from agentao.permissions import PermissionEngine, PermissionMode

    engine = PermissionEngine(
        project_root=tmp_path,
        rules=[{"tool": "write_file", "action": "deny"}],
    )
    engine.set_mode(PermissionMode.WORKSPACE_WRITE)
    engine.add_run_rules(
        allow=[{"tool": "write_file", "action": "allow"}],
    )
    detail = engine.decide_detail("write_file", {})
    assert detail.decision.value == "deny"
    assert detail.reason == "user-rule:write_file"


def test_add_run_rules_allow_grants_unaddressed_tool(tmp_path):
    """Spec allow grants a tool the user policy doesn't address."""
    from agentao.permissions import PermissionEngine, PermissionMode

    engine = PermissionEngine(project_root=tmp_path, rules=[])
    engine.set_mode(PermissionMode.WORKSPACE_WRITE)
    engine.add_run_rules(
        allow=[{"tool": "custom_tool", "action": "allow"}],
    )
    detail = engine.decide_detail("custom_tool", {})
    assert detail.decision.value == "allow"
    assert detail.reason == "user-rule:custom_tool"


def test_active_permissions_includes_injected_source(tmp_path):
    from agentao.permissions import PermissionEngine, PermissionMode

    engine = PermissionEngine(project_root=tmp_path, rules=[])
    engine.set_mode(PermissionMode.WORKSPACE_WRITE)
    engine.add_run_rules(
        deny=[{"tool": "run_shell_command", "action": "deny"}],
        source="run-spec",
    )
    snap = engine.active_permissions()
    assert "injected:run-spec" in snap.loaded_sources
    assert snap.rules[0] == {"tool": "run_shell_command", "action": "deny"}


# ---------------------------------------------------------------------------
# Read-only short-circuit reason prefix
# ---------------------------------------------------------------------------


def test_readonly_short_circuit_uses_mode_preset_prefix():
    """The readonly fallback reason must use the existing ``mode-preset:`` family."""
    from agentao.runtime.tool_planning import ToolCallPlanner

    class _ReadOnlyTool:
        is_read_only = True
        requires_confirmation = False

    class _WriteTool:
        is_read_only = False
        requires_confirmation = False

    class _Tools:
        tools = {"writer": _WriteTool()}

        def get(self, name):
            return self.tools[name]

    import logging
    planner = ToolCallPlanner(_Tools(), permission_engine=None, logger=logging.getLogger("t"))
    decision, detail = planner._decide(
        _WriteTool(), "writer", {}, readonly_mode=True,
    )
    assert decision.value == "deny"
    assert detail.reason == "mode-preset:read-only"


# ---------------------------------------------------------------------------
# Observer-only emit gate
# ---------------------------------------------------------------------------


def test_has_listeners_true_with_observer_only():
    """The new ``_has_listeners`` returns True when only an observer is attached."""
    from agentao.host.events import EventStream

    stream = EventStream()
    assert not stream._has_listeners()
    stream.add_observer(lambda e: None)
    assert stream._has_listeners() is True
    # ``_has_subscribers`` (the older introspection hook) MUST keep
    # its narrower semantics — observers do not count.
    assert stream._has_subscribers() is False


# ---------------------------------------------------------------------------
# NonInteractiveTransport
# ---------------------------------------------------------------------------


def test_non_interactive_confirm_records_rejection_and_cancels():
    from agentao.cancellation import CancellationToken
    from agentao.transport import AgentEvent, EventType, NonInteractiveTransport

    token = CancellationToken()
    transport = NonInteractiveTransport(token=token)
    transport.queue_ask("write_file", "call_42")
    # The runner announces the call on the same thread just before asking.
    transport.emit(AgentEvent(EventType.TOOL_CONFIRMATION, {
        "tool": "write_file", "args": {}, "call_id": "call_42",
    }))
    assert transport.confirm_tool("write_file", "desc", {}) is False
    assert transport.rejection["type"] == "permission_required"
    assert transport.rejection["tool_call_id"] == "call_42"
    assert token.is_cancelled
    assert "permission_required" in token.reason


def test_non_interactive_ask_user_records_interaction():
    from agentao.cancellation import CancellationToken
    from agentao.transport import NonInteractiveTransport

    token = CancellationToken()
    transport = NonInteractiveTransport(token=token)
    answer = transport.ask_user("anything?")
    assert answer == "[interaction_required]"
    assert transport.rejection["type"] == "interaction_required"
    assert transport.rejection["tool_name"] == "ask_user"
    assert token.is_cancelled
    assert "interaction_required" in token.reason


def test_non_interactive_same_name_asks_pair_by_id():
    """Two ASK plans for the same tool name → each confirmation gets its own id."""
    from agentao.cancellation import CancellationToken
    from agentao.transport import AgentEvent, EventType, NonInteractiveTransport

    transport = NonInteractiveTransport(token=CancellationToken())
    transport.queue_ask("write_file", "call_1")
    transport.queue_ask("write_file", "call_2")
    for call_id in ("call_2", "call_1"):
        transport.emit(AgentEvent(EventType.TOOL_CONFIRMATION, {
            "tool": "write_file", "args": {}, "call_id": call_id,
        }))
        transport.confirm_tool("write_file", "d", {})
        assert transport.rejection["tool_call_id"] == call_id
        transport.rejection = None


def test_non_interactive_max_iterations_flag():
    from agentao.transport import NonInteractiveTransport

    transport = NonInteractiveTransport()
    out = transport.on_max_iterations(100, [])
    assert out == {"action": "stop"}
    assert transport.max_iterations_hit is True


# ---------------------------------------------------------------------------
# Run model — extra="forbid" / to_engine_dict
# ---------------------------------------------------------------------------


def test_run_permission_rule_action_is_injected_not_authored():
    """``RunPermissionRule`` rejects ``action:`` written by hand."""
    from pydantic import ValidationError

    from agentao.cli.run_models import RunPermissionRule

    with pytest.raises(ValidationError):
        RunPermissionRule.model_validate({"tool": "write_file", "action": "allow"})


def test_run_permission_rule_to_engine_dict_shapes():
    from agentao.cli.run_models import RunPermissionRule

    r = RunPermissionRule.model_validate({
        "tool": "write_file",
        "args": {"path": "^/tmp"},
        "domain": {"allowlist": [".github.com"]},
    })
    out = r.to_engine_dict("deny")
    assert out["tool"] == "write_file"
    assert out["action"] == "deny"
    assert out["args"] == {"path": "^/tmp"}
    assert out["domain"] == {"allowlist": [".github.com"]}


# ---------------------------------------------------------------------------
# Pipeline classification: max-iterations
# ---------------------------------------------------------------------------


def test_max_iterations_exit_4(monkeypatch, tmp_path, stub_pipeline, capsys):
    captured, StubAgent = stub_pipeline

    # Customize stub so chat() flips the transport's max-iter flag.
    def chat(self, prompt, max_iterations=100, cancellation_token=None):
        # Simulate ``runtime`` reaching its iteration cap.
        self.transport.on_max_iterations(max_iterations, [])
        return "[partial]"

    monkeypatch.setattr(StubAgent, "chat", chat)
    _no_stdin(monkeypatch)
    from agentao.cli import run

    args = _build_args(prompt="hi", output_format="json")
    rc = run._execute_with_args(args)
    assert rc == run.EXIT_MAX_ITERATIONS
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "error"
    assert payload["error"]["type"] == "max_iterations"


def test_runtime_error_exit_1(monkeypatch, tmp_path, stub_pipeline, capsys):
    captured, StubAgent = stub_pipeline

    def chat(self, prompt, max_iterations=100, cancellation_token=None):
        raise RuntimeError("boom")

    monkeypatch.setattr(StubAgent, "chat", chat)
    _no_stdin(monkeypatch)
    from agentao.cli import run

    args = _build_args(prompt="hi", output_format="json")
    rc = run._execute_with_args(args)
    assert rc == run.EXIT_RUNTIME_ERROR
    payload = json.loads(capsys.readouterr().out)
    assert payload["error"]["type"] == "runtime_error"
    assert "boom" in payload["error"]["message"]


def test_sigint_exit_130(monkeypatch, tmp_path, stub_pipeline, capsys):
    captured, StubAgent = stub_pipeline

    def chat(self, prompt, max_iterations=100, cancellation_token=None):
        # Simulate the SIGINT path: the chat loop swallows
        # KeyboardInterrupt and turn.py returns sentinel text after
        # cancelling the token.
        if cancellation_token is not None:
            cancellation_token.cancel("sigint")
        return "[Interrupted by user]"

    monkeypatch.setattr(StubAgent, "chat", chat)
    _no_stdin(monkeypatch)
    from agentao.cli import run

    args = _build_args(prompt="hi", output_format="json")
    rc = run._execute_with_args(args)
    assert rc == run.EXIT_INTERRUPTED
    payload = json.loads(capsys.readouterr().out)
    assert payload["error"]["type"] == "interrupted"


def test_sigterm_exit_143(monkeypatch, tmp_path, stub_pipeline, capsys):
    """A supervisor's SIGTERM is not a user's Ctrl+C: 128 + 15, not 130."""
    captured, StubAgent = stub_pipeline

    def chat(self, prompt, max_iterations=100, cancellation_token=None):
        if cancellation_token is not None:
            cancellation_token.cancel("sigterm")
        return "[Interrupted by user]"

    monkeypatch.setattr(StubAgent, "chat", chat)
    _no_stdin(monkeypatch)
    from agentao.cli import run

    args = _build_args(prompt="hi", output_format="json")
    rc = run._execute_with_args(args)
    assert rc == run.EXIT_TERMINATED == 143
    payload = json.loads(capsys.readouterr().out)
    assert payload["error"]["type"] == "interrupted"
    assert payload["error"]["message"] == "interrupted (sigterm)"


@pytest.mark.skipif(sys.platform == "win32", reason="os.kill(SIGTERM) terminates on Windows")
@pytest.mark.parametrize("signame,reason", [("SIGINT", "sigint"), ("SIGTERM", "sigterm")])
def test_a_delivered_signal_cancels_with_its_own_reason(signame, reason):
    """Real delivery through the installed handler, not a stubbed cancel."""
    import os
    import signal

    from agentao.cancellation import CancellationToken
    from agentao.cli import run

    token = CancellationToken()
    prev = run._install_signal_handlers(token)
    # A failed install (not the main thread) would deliver the real signal
    # to the test process: SIGTERM kills the worker, SIGINT aborts the run.
    if prev == (None, None):
        pytest.skip("signal handlers can only be installed on the main thread")
    try:
        os.kill(os.getpid(), getattr(signal, signame))
        # The handler runs between bytecodes; poll until it has fired.
        for _ in range(100):
            if token.is_cancelled:
                break
            time.sleep(0.01)
    finally:
        run._restore_signal_handlers(*prev)
    assert token.reason == reason


def test_a_sigterm_after_a_ctrl_c_keeps_exit_130(monkeypatch, tmp_path, stub_pipeline, capsys):
    captured, StubAgent = stub_pipeline

    def chat(self, prompt, max_iterations=100, cancellation_token=None):
        cancellation_token.cancel("sigint")
        cancellation_token.cancel("sigterm")
        return "[Interrupted by user]"

    monkeypatch.setattr(StubAgent, "chat", chat)
    _no_stdin(monkeypatch)
    from agentao.cli import run

    rc = run._execute_with_args(_build_args(prompt="hi", output_format="json"))
    assert rc == run.EXIT_INTERRUPTED


def test_unknown_interaction_policy_exit_2(monkeypatch, tmp_path, stub_pipeline, capsys):
    spec_path = tmp_path / "task.yaml"
    spec_path.write_text(
        "prompt: hi\ninteraction_policy: approve_all\n",
        encoding="utf-8",
    )
    _no_stdin(monkeypatch)
    from agentao.cli import run

    args = _build_args(spec_path=str(spec_path), output_format="json")
    rc = run._execute_with_args(args)
    assert rc == run.EXIT_INVALID_USAGE


def test_missing_skill_fails_before_chat(
    monkeypatch, tmp_path, stub_pipeline, capsys,
):
    captured, StubAgent = stub_pipeline
    # The stub agent's skill_manager has no skills available.
    spec_path = tmp_path / "task.yaml"
    spec_path.write_text(
        "prompt: hi\nskills:\n  - missing-skill\n",
        encoding="utf-8",
    )
    _no_stdin(monkeypatch)
    from agentao.cli import run

    args = _build_args(spec_path=str(spec_path), output_format="json")
    rc = run._execute_with_args(args)
    assert rc == run.EXIT_INVALID_USAGE
    # chat must not have been called.
    assert "chat_prompt" not in captured


def test_a_spec_skill_that_fails_to_activate_is_a_warning(
    monkeypatch, stub_pipeline, capsys,
):
    """An MCP skill passes the name check and can still fail to load.

    ``activate_skill`` answers ``"Error: ..."`` then. The run goes on, and
    the result says which skill is missing.
    """
    captured, StubAgent = stub_pipeline
    real_init = StubAgent.__init__

    def _init(self, *args, **kwargs):
        real_init(self, *args, **kwargs)
        self.skill_manager = type(
            "SM", (),
            {
                "list_available_skills": lambda self_: ["mcp:docs:skill://x"],
                "activate_skill": (
                    lambda self_, name, task_description="":
                    "Error: verification failed"
                ),
            },
        )()

    monkeypatch.setattr(StubAgent, "__init__", _init)
    _no_stdin(monkeypatch)
    from agentao.cli import run

    rc = run._execute_with_args(_build_args(
        prompt="hi", skills=["mcp:docs:skill://x"], output_format="json",
    ))

    assert rc == 0
    assert captured["chat_prompt"] == "hi"
    assert (
        "skill 'mcp:docs:skill://x': Error: verification failed"
        in json.loads(capsys.readouterr().out)["warnings"]
    )


def test_a_spec_skill_does_not_copy_the_prompt_into_the_tail(
    monkeypatch, tmp_path, capsys,
):
    """``skills:`` activates with a pointer task, not ``spec.prompt`` (#549).

    The active-skills block renders the task as ``Task:`` in the volatile
    tail. The tail is re-sent on every request and never cached, and the
    prompt is already the first user message. This runs a real ``Agentao``
    through the pipeline and reads the first request it sends.
    """
    import agentao.embedding as embedding
    from agentao.cli import run

    skill_dir = tmp_path / "skills" / "ingest"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text(
        "---\nname: ingest\ndescription: Ingest pages.\n---\n\n"
        "SKILL-BODY-MARKER: follow these steps.\n",
        encoding="utf-8",
    )
    prompt = "PROMPT-MARKER " + "catalogue entry " * 200
    spec_path = tmp_path / "task.yaml"
    spec_path.write_text(
        json.dumps({"prompt": prompt, "skills": ["ingest"]}), encoding="utf-8",
    )

    sent: List[list] = []
    real_build = embedding.build_from_environment

    def _build(**kwargs):
        agent = real_build(
            resolved_llm={
                "api_key": "test-key",
                "base_url": "https://example.test/v1",
                "model": "test-model",
            },
            **kwargs,
        )

        def _call(messages, tools, token):
            sent.append(list(messages))
            message = SimpleNamespace(
                content="done", tool_calls=None, reasoning_content=None,
            )
            return SimpleNamespace(
                choices=[SimpleNamespace(message=message, finish_reason="stop")],
                usage=None, model="test-model",
            )

        agent._llm_call = _call
        return agent

    monkeypatch.setattr("agentao.embedding.build_from_environment", _build)
    monkeypatch.setattr(
        "agentao.cli.subcommands._load_and_register_plugins",
        lambda agent: None,
    )
    _no_stdin(monkeypatch)

    # The skill is the project's: this run trusts it (``--trust-project``).
    args = _build_args(spec_path=str(spec_path), output_format="json", trust_project=True)
    assert run._execute_with_args(args) == run.EXIT_OK

    tail = sent[0][-1]
    assert tail["role"] == "user"
    assert "=== Active Skills ===" in tail["content"]
    # The skill still activates. Its body is persisted once in history, not
    # re-sent in the uncached tail (#552).
    assert "SKILL-BODY-MARKER" not in tail["content"]
    assert sum("SKILL-BODY-MARKER" in str(m.get("content", "")) for m in sent[0]) == 1
    assert "PROMPT-MARKER" not in tail["content"]
    # The prompt is sent once, as the user message in history.
    assert sum("PROMPT-MARKER" in str(m.get("content", "")) for m in sent[0]) == 1


# ---------------------------------------------------------------------------
# -p shim shares the unified pipeline
# ---------------------------------------------------------------------------


def test_print_mode_shim_returns_4_on_max_iter(
    monkeypatch, tmp_path, stub_pipeline, capsys,
):
    captured, StubAgent = stub_pipeline

    def chat(self, prompt, max_iterations=100, cancellation_token=None):
        self.transport.on_max_iterations(max_iterations, [])
        return "[partial]"

    monkeypatch.setattr(StubAgent, "chat", chat)
    _no_stdin(monkeypatch)
    from agentao.cli.entrypoints import run_print_mode

    rc = run_print_mode("hello world")
    assert rc == 4


# ---------------------------------------------------------------------------
# Spec permission rules — validated before the runtime exists
# ---------------------------------------------------------------------------


class TestSpecPermissionRulesArePreflighted:
    """``permissions:`` is spec input, so a bad rule is an ``invalid_spec``.

    The engine's validator is the first thing that can reject
    ``args: {command: 1}`` — ``RunPermissionRule.args`` is
    ``Dict[str, Any]``, so pydantic lets it through. Validating it after
    ``build_from_environment`` would misreport it as whatever construction
    failed on first, and would build the whole runtime before rejecting
    input that was invalid from the start.
    """

    SPEC = {
        "prompt": "hi",
        "permissions": {
            "allow": [{"tool": "run_shell_command", "args": {"command": 1}}],
        },
    }

    def _run(self, monkeypatch, tmp_path, fmt="json"):
        spec_path = tmp_path / "task.json"
        spec_path.write_text(json.dumps(self.SPEC), encoding="utf-8")
        _no_stdin(monkeypatch)
        from agentao.cli import run

        return run._execute_with_args(
            _build_args(spec_path=str(spec_path), output_format=fmt),
        )

    def test_rejected_as_invalid_spec(self, monkeypatch, tmp_path, stub_pipeline, capsys):
        from agentao.cli.run import EXIT_INVALID_USAGE

        assert self._run(monkeypatch, tmp_path) == EXIT_INVALID_USAGE
        payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        assert payload["error"]["type"] == "invalid_spec"
        assert "permissions.allow[0]" in payload["error"]["message"]

    def test_no_agent_is_constructed(self, monkeypatch, tmp_path, capsys):
        """The point of pre-flighting: no runtime, no on-disk side effects.

        Deliberately does **not** use ``stub_pipeline`` — the factory here
        raises, standing in for any construction failure at all (a missing
        API key is the common one). If the rule check still runs first,
        this call never reaches it.
        """
        def _boom(**kwargs):  # pragma: no cover - must never be called
            raise AssertionError("agent was constructed before the spec was validated")

        monkeypatch.setattr("agentao.embedding.build_from_environment", _boom)
        from agentao.cli.run import EXIT_INVALID_USAGE

        assert self._run(monkeypatch, tmp_path) == EXIT_INVALID_USAGE

    def test_invalid_spec_outranks_a_construction_failure(
        self, monkeypatch, tmp_path, capsys,
    ):
        """A missing API key must not turn exit 2 into exit 1.

        This is the ordering bug itself: with the check after
        construction, the runtime error is reported first and automation
        reads a spec typo as a transient runtime problem.
        """
        monkeypatch.setattr(
            "agentao.embedding.build_from_environment",
            lambda **kw: (_ for _ in ()).throw(ValueError("api_key required")),
        )
        from agentao.cli.run import EXIT_INVALID_USAGE, EXIT_RUNTIME_ERROR

        rc = self._run(monkeypatch, tmp_path)
        assert rc == EXIT_INVALID_USAGE
        assert rc != EXIT_RUNTIME_ERROR
        payload = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
        assert payload["error"]["type"] == "invalid_spec"
        assert "api_key" not in payload["error"]["message"]

    def test_a_valid_permissions_block_passes_the_gate(
        self, monkeypatch, tmp_path, stub_pipeline,
    ):
        """Counterfactual — the gate must not reject working specs.

        Scoped to the gate: the stub agent carries
        ``permission_engine = None``, so this asserts the pre-flight let
        the spec through, not that the rules were installed. The engine
        side is covered by
        ``test_permission_rule_validation.py::TestCallers``.
        """
        captured, _ = stub_pipeline
        spec_path = tmp_path / "task.json"
        spec_path.write_text(json.dumps({
            "prompt": "hi",
            "permissions": {
                "allow": [{"tool": "run_shell_command",
                           "args": {"command": "^git "}}],
                "deny": [{"tool": "web_fetch",
                          "domain": {"blocklist": [".evil.example"]}}],
            },
        }), encoding="utf-8")
        _no_stdin(monkeypatch)
        from agentao.cli import run

        rc = run._execute_with_args(
            _build_args(spec_path=str(spec_path), output_format="text"),
        )
        assert rc == 0


# ---------------------------------------------------------------------------
# SessionEnd hook notices — the headless route (conformance plan §5.2.1)
# ---------------------------------------------------------------------------


def test_session_end_hook_notices_reach_the_emitted_result(
    monkeypatch, stub_pipeline, capsys,
):
    """A `SessionEnd` hook's exit-2 stderr is a **user** notice, and headless is
    the surface where it had no path at all: observers are detached long before,
    and `_emit` used to write the run's entire output *before* the dispatch ran.
    Written against that ordering this test fails.
    """
    _no_stdin(monkeypatch)
    from agentao.cli import run

    # ``_run_pipeline`` imports these lazily from ``.session``, so the patch has
    # to land on the module the import resolves against — the same reason the
    # ``build_from_environment`` patch above targets ``agentao.embedding``.
    monkeypatch.setattr(
        "agentao.cli.session.dispatch_plugin_session_end",
        lambda agent, sid, *, reason="other": ["goodbye-problem"],
    )

    rc = run._execute_with_args(_build_args(prompt="hi", output_format="json"))

    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert "goodbye-problem" in payload["warnings"]


def test_session_start_hook_notices_reach_the_emitted_result(
    monkeypatch, stub_pipeline, capsys,
):
    _no_stdin(monkeypatch)
    from agentao.cli import run

    monkeypatch.setattr(
        "agentao.cli.session.dispatch_plugin_session_start",
        lambda agent, sid, *, source="startup": ["startup-problem"],
    )

    rc = run._execute_with_args(_build_args(prompt="hi", output_format="json"))

    assert rc == 0
    assert "startup-problem" in json.loads(capsys.readouterr().out)["warnings"]


def _deliver(signame):
    import os
    import signal
    import threading

    # Off the main thread the run cannot install its handlers, and a real
    # SIGTERM would then kill the test process.
    if threading.current_thread() is not threading.main_thread():
        pytest.skip("signal handlers can only be installed on the main thread")
    os.kill(os.getpid(), getattr(signal, signame))
    # The handler runs between bytecodes; give it a moment.
    time.sleep(0.05)


@pytest.mark.skipif(sys.platform == "win32", reason="os.kill(SIGTERM) terminates on Windows")
def test_a_sigterm_during_session_start_is_caught_and_reported(
    monkeypatch, stub_pipeline, capsys,
):
    """Before, the handlers went in after SessionStart: the signal killed the
    process with the default action and no result was written. The
    cancelled run must not start a turn either."""
    captured, _ = stub_pipeline
    _no_stdin(monkeypatch)
    from agentao.cli import run

    def _session_start(agent, sid, *, source="startup"):
        _deliver("SIGTERM")
        return []

    monkeypatch.setattr("agentao.cli.session.dispatch_plugin_session_start", _session_start)

    rc = run._execute_with_args(_build_args(prompt="hi", output_format="json"))

    assert rc == run.EXIT_TERMINATED
    payload = json.loads(capsys.readouterr().out)
    assert payload["error"]["message"] == "interrupted (sigterm)"
    assert "chat_prompt" not in captured


@pytest.mark.skipif(sys.platform == "win32", reason="os.kill(SIGTERM) terminates on Windows")
def test_a_sigterm_during_session_end_still_writes_the_result(
    monkeypatch, stub_pipeline, capsys,
):
    """The turn already finished, so its result stands; the write is not lost."""
    _no_stdin(monkeypatch)
    from agentao.cli import run

    def _session_end(agent, sid, *, reason="other"):
        _deliver("SIGTERM")
        return []

    monkeypatch.setattr("agentao.cli.session.dispatch_plugin_session_end", _session_end)

    rc = run._execute_with_args(_build_args(prompt="hi", output_format="json"))

    assert rc == 0
    assert json.loads(capsys.readouterr().out)["final_text"] == "stub final text"


@pytest.mark.skipif(sys.platform == "win32", reason="os.kill(SIGTERM) terminates on Windows")
def test_a_sigterm_after_the_turn_does_not_flip_the_outcome(
    monkeypatch, stub_pipeline, capsys,
):
    """A signal between the turn's end and the classification leaves rc 0."""
    _no_stdin(monkeypatch)
    from agentao.cli import run

    real_classify = run._classify_outcome

    def _classify(**kwargs):
        _deliver("SIGTERM")
        return real_classify(**kwargs)

    monkeypatch.setattr(run, "_classify_outcome", _classify)

    rc = run._execute_with_args(_build_args(prompt="hi", output_format="json"))

    assert rc == 0
    assert json.loads(capsys.readouterr().out)["final_text"] == "stub final text"


def test_handlers_are_restored_after_the_run(monkeypatch, stub_pipeline, capsys):
    import signal

    _no_stdin(monkeypatch)
    from agentao.cli import run

    before = (signal.getsignal(signal.SIGINT), signal.getsignal(signal.SIGTERM))
    run._execute_with_args(_build_args(prompt="hi", output_format="json"))
    assert (signal.getsignal(signal.SIGINT), signal.getsignal(signal.SIGTERM)) == before


@pytest.mark.skipif(sys.platform == "win32", reason="os.kill(SIGINT) is not a signal on Windows")
def test_a_build_that_fails_after_a_signal_reports_the_interruption(
    monkeypatch, stub_pipeline, capsys,
):
    """Ctrl+C during the build, then the build raises: 130, not 1."""
    _no_stdin(monkeypatch)
    from agentao.cli import run

    def _factory(**kwargs):
        _deliver("SIGINT")
        raise RuntimeError("MCP handshake aborted")

    monkeypatch.setattr("agentao.embedding.build_from_environment", _factory)

    rc = run._execute_with_args(_build_args(prompt="hi", output_format="json"))

    assert rc == run.EXIT_INTERRUPTED
    error = json.loads(capsys.readouterr().out)["error"]
    assert (error["type"], error["message"]) == ("interrupted", "interrupted (sigint)")


@pytest.mark.skipif(sys.platform == "win32", reason="os.kill(SIGTERM) terminates on Windows")
def test_an_early_failure_after_a_signal_reports_the_interruption(
    monkeypatch, stub_pipeline, capsys,
):
    """A missing skill found after a SIGTERM during the build: 143, not 2."""
    captured, _ = stub_pipeline
    _no_stdin(monkeypatch)
    from agentao.cli import run

    import agentao.embedding as embedding

    stub_factory = embedding.build_from_environment

    def _factory(**kwargs):
        agent = stub_factory(**kwargs)
        _deliver("SIGTERM")
        return agent

    monkeypatch.setattr("agentao.embedding.build_from_environment", _factory)

    rc = run._execute_with_args(
        _build_args(prompt="hi", output_format="json", skills=["absent"]),
    )

    assert rc == run.EXIT_TERMINATED
    assert json.loads(capsys.readouterr().out)["error"]["type"] == "interrupted"
    assert captured.get("closed") is True


def test_an_exception_during_setup_ends_with_a_result_document(
    monkeypatch, stub_pipeline, capsys,
):
    """Before, it ended the run with a traceback, no JSON and the agent open."""
    captured, _ = stub_pipeline
    _no_stdin(monkeypatch)
    from agentao.cli import run

    def _session_start(agent, sid, *, source="startup"):
        raise RuntimeError("hook dispatcher broke")

    monkeypatch.setattr("agentao.cli.session.dispatch_plugin_session_start", _session_start)

    rc = run._execute_with_args(_build_args(prompt="hi", output_format="json"))

    assert rc == run.EXIT_RUNTIME_ERROR
    error = json.loads(capsys.readouterr().out)["error"]
    assert error["type"] == "runtime_error"
    assert error["message"] == "run setup failed: hook dispatcher broke"
    assert captured.get("closed") is True
    assert "chat_prompt" not in captured


@pytest.mark.skipif(sys.platform == "win32", reason="os.kill(SIGTERM) terminates on Windows")
def test_an_exception_during_setup_after_a_signal_reports_the_interruption(
    monkeypatch, stub_pipeline, capsys,
):
    _no_stdin(monkeypatch)
    from agentao.cli import run

    def _session_start(agent, sid, *, source="startup"):
        _deliver("SIGTERM")
        raise RuntimeError("hook dispatcher broke")

    monkeypatch.setattr("agentao.cli.session.dispatch_plugin_session_start", _session_start)

    rc = run._execute_with_args(_build_args(prompt="hi", output_format="json"))

    assert rc == run.EXIT_TERMINATED
    assert json.loads(capsys.readouterr().out)["error"]["type"] == "interrupted"


def test_a_result_that_cannot_be_written_still_closes_the_agent(
    monkeypatch, stub_pipeline,
):
    """A closed stdout pipe after a finished turn left the agent open."""
    captured, _ = stub_pipeline
    _no_stdin(monkeypatch)
    from agentao.cli import run

    class _ClosedPipe(io.StringIO):
        def write(self, text):
            raise BrokenPipeError("reader is gone")

    monkeypatch.setattr(sys, "stdout", _ClosedPipe())

    with pytest.raises(BrokenPipeError):
        run._execute_with_args(_build_args(prompt="hi", output_format="json"))

    assert captured["chat_prompt"] == "hi"  # the turn ran; only the write failed
    assert captured.get("closed") is True


def test_a_turn_ended_by_keyboard_interrupt_still_closes_the_agent(
    monkeypatch, stub_pipeline,
):
    captured, StubAgent = stub_pipeline
    _no_stdin(monkeypatch)
    from agentao.cli import run

    def _chat(self, prompt, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(StubAgent, "chat", _chat)

    with pytest.raises(KeyboardInterrupt):
        run._execute_with_args(_build_args(prompt="hi", output_format="json"))

    assert captured.get("closed") is True


@pytest.mark.parametrize("write_fails", [False, True])
def test_a_close_that_fails_does_not_hide_how_the_run_ended(
    monkeypatch, stub_pipeline, write_fails,
):
    _, StubAgent = stub_pipeline
    _no_stdin(monkeypatch)
    from agentao.cli import run

    def _close(self):
        raise RuntimeError("close broke")

    monkeypatch.setattr(StubAgent, "close", _close)
    args = _build_args(prompt="hi", output_format="json")
    if not write_fails:
        assert run._execute_with_args(args) == run.EXIT_OK
        return

    def _emit(result, output_format):
        raise BrokenPipeError("reader is gone")

    monkeypatch.setattr(run, "_emit", _emit)
    with pytest.raises(BrokenPipeError):
        run._execute_with_args(args)


def _plugin_load_breaks(monkeypatch, message="plugin loader broke", before=None):
    def _load(agent):
        if before is not None:
            before()
        raise RuntimeError(message)
    monkeypatch.setattr("agentao.cli.subcommands._load_and_register_plugins", _load)


def _record_session_start(monkeypatch) -> List[str]:
    fired: List[str] = []

    def _session_start(agent, sid, *, source="startup"):
        fired.append(sid)
        return []
    monkeypatch.setattr("agentao.cli.session.dispatch_plugin_session_start", _session_start)
    return fired


def test_a_plugin_load_that_raises_ends_the_run(monkeypatch, stub_pipeline, capsys):
    """#757: fail closed. A half-loaded agent would run plugin skills without their hooks."""
    captured, _ = stub_pipeline
    _no_stdin(monkeypatch)
    from agentao.cli import run

    _plugin_load_breaks(monkeypatch)
    fired = _record_session_start(monkeypatch)

    rc = run._execute_with_args(_build_args(prompt="hi", output_format="json"))

    assert rc == run.EXIT_RUNTIME_ERROR
    doc = json.loads(capsys.readouterr().out)
    assert doc["status"] == "error"
    assert doc["error"] == {"type": "runtime_error", "message": "plugin load failed: plugin loader broke"}
    assert captured.get("closed") is True
    assert "chat_prompt" not in captured
    assert fired == []  # no SessionStart


@pytest.mark.skipif(sys.platform == "win32", reason="os.kill(SIGTERM) terminates on Windows")
@pytest.mark.parametrize("step", ["plugin load", "skill activation"])
def test_a_signal_during_a_setup_step_stops_before_the_next_one(
    monkeypatch, stub_pipeline, capsys, step,
):
    captured, _ = stub_pipeline
    _no_stdin(monkeypatch)
    import agentao.embedding as embedding
    from agentao.cli import run

    activated: List[str] = []

    def _activate(name, task_description=""):
        activated.append(name)
        _deliver("SIGTERM")
        return "ok"

    stub_factory = embedding.build_from_environment

    def _factory(**kwargs):
        agent = stub_factory(**kwargs)
        agent.skill_manager.list_available_skills = lambda: ["s"]
        agent.skill_manager.activate_skill = _activate
        return agent

    monkeypatch.setattr("agentao.embedding.build_from_environment", _factory)
    if step == "plugin load":
        monkeypatch.setattr(
            "agentao.cli.subcommands._load_and_register_plugins",
            lambda agent: _deliver("SIGTERM"),
        )
    fired = _record_session_start(monkeypatch)

    rc = run._execute_with_args(
        _build_args(prompt="hi", output_format="json", skills=["s"]),
    )

    assert rc == run.EXIT_TERMINATED
    assert json.loads(capsys.readouterr().out)["error"]["type"] == "interrupted"
    assert activated == ([] if step == "plugin load" else ["s"])
    assert fired == []
    assert captured.get("closed") is True
    assert "chat_prompt" not in captured


def test_a_permission_rule_the_engine_refuses_is_an_invalid_spec(
    monkeypatch, tmp_path, stub_pipeline, capsys,
):
    """The backstop behind the pre-flight check of the same rules."""
    captured, _ = stub_pipeline
    import agentao.embedding as embedding
    from agentao.cancellation import CancellationToken
    from agentao.cli import run
    from agentao.cli.run_models import RunSpec
    from agentao.permissions import PermissionEngine

    stub_factory = embedding.build_from_environment

    def _factory(**kwargs):
        agent = stub_factory(**kwargs)
        agent.permission_engine = PermissionEngine(project_root=tmp_path, rules=[])
        return agent

    monkeypatch.setattr("agentao.embedding.build_from_environment", _factory)
    spec = RunSpec.model_validate({
        "prompt": "hi",
        "permissions": {"deny": [{"tool": "run_shell_command", "args": {"command": 1}}]},
    })

    rc = run._run_pipeline_with_token(
        spec, signals=run._RunSignals(CancellationToken()),
        output_format="json", warnings=[],
    )

    assert rc == run.EXIT_INVALID_USAGE
    error = json.loads(capsys.readouterr().out)["error"]
    assert error["type"] == "invalid_spec"
    assert error["message"].startswith("invalid permissions rule: ")
    assert captured.get("closed") is True


def test_tool_calls_counts_completed_tools_but_not_cancelled_ones(
    monkeypatch, stub_pipeline, capsys,
):
    _, StubAgent = stub_pipeline
    _no_stdin(monkeypatch)
    from agentao.cli import run
    from agentao.transport import AgentEvent, EventType

    def _chat(self, prompt, **kwargs):
        for status in ("ok", "error", "cancelled"):
            self.transport.emit(AgentEvent(EventType.TOOL_START, {}))
            self.transport.emit(AgentEvent(EventType.TOOL_COMPLETE, {"status": status}))
        return "done"

    monkeypatch.setattr(StubAgent, "chat", _chat)

    assert run._execute_with_args(_build_args(prompt="hi", output_format="json")) == 0
    assert json.loads(capsys.readouterr().out)["tool_calls"] == 2


def test_a_plugin_load_that_raises_is_reported_on_stderr_in_text_mode(
    monkeypatch, stub_pipeline, capsys,
):
    captured, _ = stub_pipeline
    _no_stdin(monkeypatch)
    from agentao.cli import run

    _plugin_load_breaks(monkeypatch)

    rc = run._execute_with_args(_build_args(prompt="hi", output_format="text"))

    out = capsys.readouterr()
    assert rc == run.EXIT_RUNTIME_ERROR
    assert "plugin load failed: plugin loader broke" in out.err
    assert "stub final text" not in out.out
    assert captured.get("closed") is True


def test_a_report_with_plugin_failures_still_runs(monkeypatch, stub_pipeline, capsys):
    """A plugin's own failure is in the loader's report; it does not end the run."""
    captured, _ = stub_pipeline
    _no_stdin(monkeypatch)
    from agentao.cli import run
    from agentao.embedding.plugins.register import PluginLoadReport

    report = PluginLoadReport(failures=[("bad", "skill registration failed: name taken")])
    monkeypatch.setattr("agentao.cli.subcommands._load_and_register_plugins", lambda agent: report)

    rc = run._execute_with_args(_build_args(prompt="hi", output_format="json"))

    assert rc == run.EXIT_OK
    assert json.loads(capsys.readouterr().out)["status"] == "ok"
    assert captured["chat_prompt"] == "hi"


@pytest.mark.skipif(sys.platform == "win32", reason="os.kill(SIGTERM) terminates on Windows")
def test_a_plugin_load_that_raises_after_a_signal_reports_the_interruption(
    monkeypatch, stub_pipeline, capsys,
):
    captured, _ = stub_pipeline
    _no_stdin(monkeypatch)
    from agentao.cli import run

    _plugin_load_breaks(monkeypatch, before=lambda: _deliver("SIGTERM"))

    rc = run._execute_with_args(_build_args(prompt="hi", output_format="json"))

    assert rc == run.EXIT_TERMINATED
    assert json.loads(capsys.readouterr().out)["error"]["type"] == "interrupted"
    assert captured.get("closed") is True


@pytest.mark.usefixtures("isolated_home", "isolated_skill_dirs")
@pytest.mark.skipif(sys.platform == "win32", reason="the test plugin's hooks run python3 directly")
def test_a_real_half_loaded_plugin_ends_the_run(monkeypatch, tmp_path, capsys):
    """The real loader: a plugin skill registers, then the MCP rebuild raises
    before any hook rule is installed. The run must not go on."""
    from agentao.agent import Agentao
    from agentao.cli import run
    from tests.test_acp_plugins import LLM_ENV, _log, _plugin, _user_plugins

    _no_stdin(monkeypatch)
    for name, value in LLM_ENV.items():
        monkeypatch.setenv(name, value)
    _plugin(_user_plugins(), "guard", events=("PreToolUse", "SessionStart"), skill="guarded-skill",
            mcp={"own": {"command": "plugin-own"}})
    closed: List[Any] = []
    real_close = Agentao.close
    monkeypatch.setattr(Agentao, "close", lambda self: (closed.append(self), real_close(self))[1])

    def _reinit_breaks(self):
        raise RuntimeError("MCP rebuild broke")
    monkeypatch.setattr(Agentao, "_reinit_mcp", _reinit_breaks)
    monkeypatch.setattr(Agentao, "chat", lambda self, *a, **kw: pytest.fail("a turn ran"))

    rc = run._execute_with_args(_build_args(prompt="hi", output_format="json"))

    assert rc == run.EXIT_RUNTIME_ERROR
    error = json.loads(capsys.readouterr().out)["error"]
    assert error == {"type": "runtime_error", "message": "plugin load failed: MCP rebuild broke"}
    assert len(closed) == 1
    assert _log(_user_plugins(), "guard") == []  # no SessionStart


def test_a_permission_cancel_is_not_read_as_a_signal():
    from agentao.cancellation import CancellationToken
    from agentao.cli import run

    token = CancellationToken()
    assert run._signal_interruption(token) is None
    token.cancel("permission_denied: write_file")
    assert run._signal_interruption(token) is None


class _Exited(Exception):
    pass


@pytest.fixture
def signal_handler(monkeypatch):
    """Install the run's handlers; yield ``(fire, signals, exits)``.

    ``fire(signame, at)`` calls the installed handler as if the signal
    arrived at monotonic time ``at``. ``os._exit`` raises :class:`_Exited`
    and records its status in ``exits``.
    """
    import signal

    from agentao.cancellation import CancellationToken
    from agentao.cli import run

    exits = []

    def _fake_exit(status):
        exits.append(status)
        raise _Exited

    monkeypatch.setattr(run.os, "_exit", _fake_exit)
    clock = [0.0]
    monkeypatch.setattr(run.time, "monotonic", lambda: clock[0])
    token = CancellationToken()
    signals = run._RunSignals(token)
    prev = run._install_signal_handlers(token, signals)
    if prev == (None, None):
        pytest.skip("signal handlers can only be installed on the main thread")

    def fire(signame, at):
        clock[0] = at
        signum = getattr(signal, signame)
        signal.getsignal(signum)(signum, None)

    try:
        yield fire, signals, exits
    finally:
        run._restore_signal_handlers(*prev)


@pytest.mark.parametrize("signame,code", [("SIGTERM", 143), ("SIGINT", 130)])
def test_a_second_signal_exits_at_once(signal_handler, capfd, signame, code):
    """A tool that blocks and never checks the token must not make kill a no-op."""
    fire, signals, exits = signal_handler
    fire(signame, at=10.0)
    assert signals.token.is_cancelled and exits == []
    # The first signal says it arrived, so a run stuck in a step that
    # never checks the token is not silent.
    assert "send the signal again to exit now" in capfd.readouterr().err
    with pytest.raises(_Exited):
        fire(signame, at=11.0)
    assert exits == [code]


def test_the_first_signal_decides_the_quick_exit_code(signal_handler):
    """A Ctrl+C, then a SIGTERM: 130, as the exit-code table says."""
    fire, _, exits = signal_handler
    fire("SIGINT", at=10.0)
    with pytest.raises(_Exited):
        fire("SIGTERM", at=11.0)
    assert exits == [130]


def test_one_interrupt_delivered_twice_is_not_a_second_signal(signal_handler):
    """The terminal signals the group and a wrapper forwards it: one interrupt."""
    fire, signals, exits = signal_handler
    fire("SIGINT", at=10.0)
    fire("SIGINT", at=10.0 + 0.001)
    assert exits == [] and signals.token.reason == "sigint"


def test_a_quick_exit_after_the_result_keeps_its_code(signal_handler, capfd):
    """The result says ok: the exit code must not say terminated."""
    fire, signals, exits = signal_handler
    signals.turn_done = True
    signals.result_code = 0
    fire("SIGTERM", at=10.0)
    assert "result written" in capfd.readouterr().err
    with pytest.raises(_Exited):
        fire("SIGTERM", at=11.0)
    assert exits == [0]


def test_after_the_turn_the_hint_does_not_invite_a_second_signal(signal_handler, capfd):
    fire, signals, _ = signal_handler
    signals.turn_done = True
    fire("SIGINT", at=10.0)
    err = capfd.readouterr().err
    assert "the turn has finished" in err
    assert "send the signal again" not in err


def test_a_signal_while_the_token_lock_is_held_does_not_deadlock():
    """The handler interrupts the main thread inside add_done_callback."""
    from agentao.cancellation import CancellationToken

    token = CancellationToken()
    with token._cb_lock:
        # A plain cancel() here would wait forever on the lock this thread
        # holds. This returns, and the cancel completes once it is released.
        token.cancel_from_signal("sigint")
        assert not token.is_cancelled
    for _ in range(200):
        if token.is_cancelled:
            break
        time.sleep(0.005)
    assert token.reason == "sigint"


def test_a_signal_with_the_lock_free_cancels_at_once():
    from agentao.cancellation import CancellationToken

    token = CancellationToken()
    calls = []
    token.add_done_callback(lambda: calls.append(1))
    token.cancel_from_signal("sigterm")
    assert token.reason == "sigterm" and calls == [1]


@pytest.mark.skipif(sys.platform == "win32", reason="os.kill(SIGTERM) terminates on Windows")
def test_a_signal_during_the_build_skips_the_rest_of_the_setup(
    monkeypatch, stub_pipeline, capsys,
):
    """No skill fetch, no SessionStart hook for a run already cancelled."""
    captured, _ = stub_pipeline
    _no_stdin(monkeypatch)
    import agentao.embedding as embedding
    from agentao.cli import run

    stub_factory = embedding.build_from_environment
    activated = []
    started = []

    def _factory(**kwargs):
        agent = stub_factory(**kwargs)
        agent.skill_manager = type("SM", (), {
            "list_available_skills": lambda self_: ["s"],
            "activate_skill": lambda self_, name, task_description="": activated.append(name),
        })()
        _deliver("SIGTERM")
        return agent

    monkeypatch.setattr("agentao.embedding.build_from_environment", _factory)
    monkeypatch.setattr(
        "agentao.cli.session.dispatch_plugin_session_start",
        lambda agent, sid, *, source="startup": started.append(sid) or [],
    )

    rc = run._execute_with_args(
        _build_args(prompt="hi", output_format="json", skills=["s"]),
    )

    assert rc == run.EXIT_TERMINATED
    assert json.loads(capsys.readouterr().out)["error"]["type"] == "interrupted"
    assert activated == [] and started == []
    assert captured.get("closed") is True


@pytest.mark.skipif(sys.platform == "win32", reason="os.kill(SIGTERM) terminates on Windows")
def test_a_signal_during_observer_cleanup_does_not_flip_the_outcome(
    monkeypatch, stub_pipeline, capsys,
):
    _no_stdin(monkeypatch)
    import agentao.embedding as embedding
    from agentao.cli import run

    def _remove(cb):
        _deliver("SIGTERM")
        return True

    stub_factory = embedding.build_from_environment

    def _factory(**kwargs):
        agent = stub_factory(**kwargs)
        agent.remove_host_event_observer = _remove
        return agent

    monkeypatch.setattr("agentao.embedding.build_from_environment", _factory)

    rc = run._execute_with_args(_build_args(prompt="hi", output_format="json"))

    assert rc == 0
    assert json.loads(capsys.readouterr().out)["final_text"] == "stub final text"


def test_mid_turn_hook_notices_reach_the_emitted_result(
    monkeypatch, stub_pipeline, capsys,
):
    """The other four notice-producing events have no return value to consume.

    ``UserPromptSubmit``, ``Stop``, ``PostToolUse*`` and the post-compaction
    ``SessionStart`` are dispatched mid-turn, in a chat loop, a tool worker and
    the compaction coordinator — none of which owns this surface's single
    output. They reach it on ``PLUGIN_HOOK_FIRED`` and nowhere else, so a run
    that drops the event drops the notice (conformance plan §5.2.1).
    """
    captured, StubAgent = stub_pipeline
    from agentao.transport import AgentEvent, EventType

    def chat(self, prompt, max_iterations=100, cancellation_token=None):
        self.transport.emit(AgentEvent(EventType.PLUGIN_HOOK_FIRED, {
            "hook_name": "SessionStart",
            "source": "compact",
            "outcome": "allow",
            "user_notices": ["context reload failed"],
        }))
        return "done"

    monkeypatch.setattr(StubAgent, "chat", chat)
    _no_stdin(monkeypatch)
    from agentao.cli import run

    rc = run._execute_with_args(_build_args(prompt="hi", output_format="json"))

    assert rc == 0
    assert "context reload failed" in json.loads(capsys.readouterr().out)["warnings"]


def test_a_host_snapshot_without_reasoning_tokens_falls_back_to_the_attribute():
    """A host ``usage_snapshot`` from before #550 returns four keys. The
    reasoning count its client keeps must not read as 0."""
    from types import SimpleNamespace

    from agentao.cli.run import _usage_totals

    llm = SimpleNamespace(
        usage_snapshot=lambda: {
            "prompt_tokens": 10, "completion_tokens": 5,
            "cache_read_tokens": 0, "cache_creation_tokens": 0,
        },
        total_reasoning_tokens=3,
    )
    assert _usage_totals(llm) == {
        "prompt_tokens": 10, "completion_tokens": 5, "cache_read_tokens": 0,
        "cache_creation_tokens": 0, "reasoning_tokens": 3,
    }


def test_a_sub_agent_snapshot_without_reasoning_tokens_falls_back_to_the_attribute():
    """The sub-agent roll-up reads a pre-#550 snapshot the same way as the run."""
    from types import SimpleNamespace

    from agentao.llm._usage import usage_totals

    llm = SimpleNamespace(total_reasoning_tokens=4)
    assert usage_totals({"prompt_tokens": 2}, llm)["reasoning_tokens"] == 4
