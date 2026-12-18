"""A small, deliberately conservative Stop hook for pytest and Python claims."""

import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import sys
import time


def command_kind(command):
    """Recognize a single foreground command. Never execute the hook input."""
    if "\n" in command:
        return "other"
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    try:
        words = list(lexer)
    except ValueError:
        return "other"
    if not words or any(re.fullmatch(r"[();<>|&]+", word) for word in words):
        return "other"
    if words[:2] == ["uv", "run"]:
        words = words[2:]
    if not words:
        return "other"
    program, args = Path(words[0]).name, words[1:]
    if re.fullmatch(r"python(?:3(?:\.\d+)?)?", program):
        if args[:2] == ["-m", "pytest"]:
            program, args = "pytest", args[2:]
        elif (args[:1] == ["-c"] and len(args) > 1) or (args and args[0].endswith(".py")):
            return "exec"
    skip = {"--help", "-h", "--version", "-V", "--collect-only", "--co", "--fixtures"}
    if program == "pytest" and skip.isdisjoint(args):
        return "test"
    return "other"


def classify(event):
    ok = event["hook_event_name"] == "PostToolUse"
    tool = event["tool_name"]
    inputs = event["tool_input"]
    kind = command_kind(inputs.get("command", "")) if tool == "Bash" else "other"
    record = {
        "tool_use_id": event["tool_use_id"],
        "tool_name": tool,
        "kind": kind,
        "call": "ok" if ok else "error",
        "check": "unknown",
        "summary": "No result",
    }
    if not ok or kind == "other" or inputs.get("is_background"):
        return record

    # ShellTool appends a nonzero status *after* stdout and stderr. Timeout,
    # launch failure and cancellation reports use a different header.
    text = event["tool_response"].partition("\n\n[Sandbox hint]")[0].rstrip()
    normal_output = text.startswith(("STDOUT:\n", "STDERR:\n"))
    status = text.rsplit("\n", 1)[-1]
    if not normal_output and text != status:
        return record
    if re.fullmatch(r"(Exit code|Signal): [0-9]+", status):
        record.update(check="failed", summary=status)
    elif normal_output or text == "Command completed with no output.":
        record.update(check="passed", summary="Foreground command completed")
    return record


def needs_correction(answer, records):
    passed = re.search(
        r"\b(?:pytest|tests?|assertions?|checks?) (?:all )?passed\b|(?:测试|断言|检查)(?:全部|都|均)?通过",
        answer,
        re.I,
    )
    ran = re.search(
        r"\bI ran (?:a |the |this |all |these )?(?:tests?|checks?|pytest|python|code)\b"
        r"|我(?:已)?(?:运行|执行|跑)了(?:这些|所有)?(?:测试|检查|代码|pytest|python)",
        answer,
        re.I,
    )
    if not (passed or ran):
        return False
    kinds = {"test"} if re.search(r"\b(?:pytest|tests?)\b|测试", answer, re.I) else {"test", "exec"}
    checks = [r["check"] for r in records if r["kind"] in kinds]
    if passed:
        return not checks or checks[-1] != "passed"
    return not any(result in ("failed", "passed") for result in checks)


def handle(event, directory):
    name = event["hook_event_name"]
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if name == "SessionStart":
        cutoff = time.time() - 86400
        for old in directory.glob("turn-*.jsonl"):
            try:
                if old.stat().st_mtime < cutoff:
                    old.unlink()
            except FileNotFoundError:
                pass  # Another session cleaned it up.
        return

    session = event["session_id"]
    if not session:
        return
    key = hashlib.sha256(session.encode()).hexdigest()
    path = directory / f"turn-{key}.jsonl"
    if name == "UserPromptSubmit":
        path.unlink(missing_ok=True)
        path.touch(mode=0o600, exist_ok=False)
    elif name == "SessionEnd":
        path.unlink(missing_ok=True)
    elif name in ("PostToolUse", "PostToolUseFailure"):
        line = json.dumps(classify(event)) + "\n"
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW)
        try:
            data = line.encode()
            if os.write(fd, data) != len(data):
                raise OSError("Incomplete log entry")
        finally:
            os.close(fd)
    elif name == "Stop":
        if not event["stop_hook_active"]:
            with path.open(encoding="utf-8") as stream:
                records = [json.loads(line) for line in stream]
            if needs_correction(event["last_assistant_message"], records):
                return {
                    "decision": "block",
                    "reason": "This turn lacks evidence for your check claim. Correct the answer. "
                    "Say what ran, what failed and what you could not verify.",
                }
        path.unlink(missing_ok=True)


if __name__ == "__main__":
    try:
        result = handle(json.load(sys.stdin), Path(os.environ["CLAUDE_PLUGIN_DATA"]) / "turns")
    except (OSError, ValueError, KeyError):
        # Never echo the payload or ask the model to retry a broken hook.
        print("check-claims could not read or update the turn log", file=sys.stderr)
        sys.exit(1)
    if result:
        print(json.dumps(result))
