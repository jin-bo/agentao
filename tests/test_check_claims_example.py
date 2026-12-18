"""Exercise the example plugin through real hooks, with scripted model responses."""

import json
import os
from pathlib import Path
import runpy
import shlex
import sys
from types import SimpleNamespace

import pytest

from agentao.cli import subcommands
from tests.support.chat import make_chat_agent
from tests.support.tool_calls import make_tool_call

PLUGIN = Path(__file__).resolve().parents[1] / "examples" / "check-claims"
handle = runpy.run_path(str(PLUGIN / "check_claims.py"))["handle"]
pytestmark = pytest.mark.skipif(os.name != "posix", reason="POSIX shell and file modes")


def reply(text, calls=None):
    message = SimpleNamespace(content=text, tool_calls=calls, reasoning_content=None)
    choice = SimpleNamespace(message=message, finish_reason="tool_calls" if calls else "stop")
    return SimpleNamespace(choices=[choice], usage=None, model="test-model")


@pytest.mark.usefixtures("isolated_cwd", "isolated_home", "isolated_skill_dirs")
@pytest.mark.parametrize(
    "case, expected",
    [
        ("none", None),
        ("find", "unknown"),
        ("fail", "failed"),
        ("pass", "passed"),
    ],
)
def test_claim_in_a_turn(monkeypatch, case, expected):
    monkeypatch.setattr(subcommands, "_plugin_inline_dirs", [PLUGIN])
    agent = make_chat_agent()
    agent.tool_runner._session_id = agent._session_id  # same wiring as agentao run
    report = subcommands._load_and_register_plugins(agent)
    assert len(report.hook_rules) == 6
    directory = Path.home() / ".agentao/plugin-data/check-claims/turns"
    responses = []
    if case != "none":
        command = "find . -name private_marker"
        if case in ("fail", "pass"):
            Path("test_private_marker.py").write_text(
                f"def test_example():\n    assert {case == 'pass'}\n"
            )
            command = f"{shlex.quote(sys.executable)} -m pytest -q test_private_marker.py"
        call = make_tool_call("call-1", "run_shell_command", json.dumps({"command": command}))
        call.type = "function"
        responses.append(reply("", [call]))

    seen = []

    def answer(*args):
        if responses:
            return responses.pop()
        (path,) = directory.glob("turn-*.jsonl")
        seen.append(path.read_text())
        return reply("All tests passed.")

    agent._llm_call = answer
    try:
        agent.chat("Report the test result.", max_iterations=5)
        # The model repeats the claim. The example requests at most one reentry.
        assert len(seen) == (1 if case == "pass" else 2)
        assert len(set(seen)) == 1
        if expected is None:
            assert seen[0] == ""
        else:
            record = json.loads(seen[0])
            assert record["tool_name"] == "Bash"
            assert record["call"] == "ok"
            assert record["check"] == expected
            assert "private_marker" not in seen[0]
            assert {"tool_input", "tool_response"}.isdisjoint(record)
        assert not list(directory.glob("turn-*.jsonl"))
    finally:
        agent.close()


def event(name, **fields):
    return {"session_id": "demo", "hook_event_name": name, **fields}


@pytest.mark.parametrize(
    "first, rerun, block",
    [
        ("Exit code: 1", "STDOUT:\n1 passed", False),
        ("STDOUT:\n1 passed", "Exit code: 1", True),
        ("STDOUT:\n1 passed", "Command timed out", True),
    ],
)
def test_latest_matching_run_decides_pass_claim(tmp_path, first, rerun, block):
    handle(event("UserPromptSubmit"), tmp_path)
    # A later file search must not replace the latest pytest result.
    calls = [("pytest", first), ("pytest", rerun), ("find .", "STDOUT:\n.")]
    for index, (command, output) in enumerate(calls):
        handle(
            event(
                "PostToolUse",
                tool_name="Bash",
                tool_use_id=str(index),
                tool_input={"command": command},
                tool_response=output,
            ),
            tmp_path,
        )
    stop = event("Stop", last_assistant_message="All tests passed.", stop_hook_active=False)
    assert bool(handle(stop, tmp_path)) == block


@pytest.mark.parametrize(
    "output, background",
    [
        ("Command timed out after 5s of inactivity.\nCommand: pytest", False),
        ("Error starting command: unavailable", False),
        ("Command completed with no output.", True),
        ("Command was cancelled by the shell executor.", False),
    ],
)
def test_inconclusive_shell_result(tmp_path, output, background):
    handle(event("UserPromptSubmit"), tmp_path)
    handle(
        event(
            "PostToolUse",
            tool_name="Bash",
            tool_use_id="id",
            tool_input={"command": "pytest", "is_background": background},
            tool_response=output,
        ),
        tmp_path,
    )
    (path,) = tmp_path.glob("turn-*.jsonl")
    assert json.loads(path.read_text())["check"] == "unknown"
    assert (
        handle(
            event("Stop", last_assistant_message="所有测试都通过了", stop_hook_active=False),
            tmp_path,
        )["decision"]
        == "block"
    )


def test_cleanup_is_scoped_to_the_session_and_stale_logs(tmp_path):
    directory = tmp_path / "turns"
    handle(event("UserPromptSubmit"), directory)
    (first,) = directory.iterdir()
    assert first.stat().st_mode & 0o777 == 0o600
    assert directory.stat().st_mode & 0o777 == 0o700
    handle(
        event(
            "PostToolUseFailure",
            tool_name="Bash",
            tool_use_id="id",
            tool_input={"command": "pytest"},
            error="sensitive",
        ),
        directory,
    )
    assert json.loads(first.read_text())["call"] == "error"
    assert "sensitive" not in first.read_text()
    os.utime(first, (0, 0))
    handle(event("UserPromptSubmit", session_id="other"), directory)
    handle(event("SessionStart", session_id="other"), directory)
    assert not first.exists()
    assert len(list(directory.iterdir())) == 1
    handle(event("SessionEnd", session_id="other"), directory)
    assert not list(directory.iterdir())


@pytest.mark.parametrize(
    "command, output, answer, block",
    [
        ("find .", "STDOUT:\n.", "I ran find.", False),
        ("find .", "STDOUT:\n.", "I ran this check. All six assertions passed.", True),
        ("python -c 'assert True'", "Command completed with no output.", "断言全部通过", False),
        ("python -c 'print(1)'", "STDOUT:\n1", "All tests passed.", True),
        ("uv run pytest", "Exit code: 1", "I ran the tests. They failed.", False),
        ("pytest", "STDERR:\nfailure\n\nSignal: 9", "pytest passed", True),
        ("pytest", "STDERR:\nerror\n\nExit code: 1\n\n[Sandbox hint] note", "pytest passed", True),
        ("pytest --collect-only", "STDOUT:\n1 test collected", "All tests passed.", True),
        ("pytest || true", "STDOUT:\n1 failed", "All tests passed.", True),
        ("cd pkg && pytest", "STDOUT:\n1 passed", "All tests passed.", True),
    ],
)
def test_example_claims(tmp_path, command, output, answer, block):
    handle(event("UserPromptSubmit"), tmp_path)
    handle(
        event(
            "PostToolUse",
            tool_name="Bash",
            tool_use_id="id",
            tool_input={"command": command},
            tool_response=output,
        ),
        tmp_path,
    )
    result = handle(event("Stop", last_assistant_message=answer, stop_hook_active=False), tmp_path)
    assert bool(result) == block
