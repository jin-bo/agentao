"""Hardened subprocess execution shared across the runtime.

A plain ``subprocess.run(..., timeout=)`` is unsafe for an embedded /
ACP-over-stdio host in two ways this module closes:

1. **Timeout reaps only the direct child.** On timeout ``subprocess.run``
   calls ``Popen.kill()``, which signals just the immediate child. A
   process that forked grandchildren (``git`` spawning credential helpers
   on Windows, a user hook running ``mytool &``) leaves them alive — and
   because they inherit the captured pipe's write end, ``communicate()``
   never sees EOF and the caller hangs far past the timeout.
2. **Inherited stdin.** With no ``stdin=`` the child inherits the host's
   stdin, which over ACP is the JSON-RPC channel — a child that reads it
   (a credential prompt) steals protocol bytes.

:func:`run_captured` runs the child in its own process group / session,
detaches or feeds stdin explicitly, and on timeout kills the *whole* tree
before re-raising :class:`subprocess.TimeoutExpired` so callers fall back
exactly as they did under ``subprocess.run``.

``LocalShellExecutor`` (``capabilities/shell.py``) keeps its own
reader-thread run loop for streaming + inactivity-timeout semantics, but
shares :func:`kill_process_tree` for teardown; batch callers
(``search_file_content``, plugin hook commands) use :func:`run_captured`.
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import threading
import time
from typing import Any, Dict, List, Optional, Sequence, Union

__all__ = [
    "run_captured",
    "kill_process_tree",
    "build_child_env",
    "OutputLimitExceeded",
    "HARNESS_ENV_KEYS",
]


# Environment variables that carry *agentao's own* credentials: the provider
# keys and the ``web_search`` keys.
# These are the harness's keys, not the user's: the agent is a separate
# principal from the person running it, and nothing an LLM decides to run
# needs the key that pays for the LLM. Stripping them means a prompt-
# injected ``run_shell_command("env")`` yields nothing worth stealing.
#
# The keys of agentao's own search backends (``web_search``: Tavily, Jina;
# Jina also backs the ``web_fetch`` fallback) are the harness's for the same
# reason: the tool runs in this process and reads them here, so no child needs
# them. ``DEEPSEEK_API_KEY`` is already listed as a provider key.
#
# Deliberately narrow. Scrubbing the user's *other* secrets (AWS, GitHub,
# database URLs) is the host's call, not the harness's — a host that wants
# a tighter environment can already pass an explicit ``env`` through
# ``ShellRequest``, and guessing here would break far more than it fixed.
# ``GOOGLE_API_KEY`` is deliberately absent: it is the standard name for
# Maps / Drive / YouTube credentials too, so stripping it would break user
# scripts the agent was asked to run, with a 401 that points nowhere near
# agentao. Gemini's own ``GEMINI_API_KEY`` is unambiguous and is stripped.
HARNESS_ENV_KEYS: frozenset = frozenset({
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GEMINI_API_KEY",
    "AZURE_OPENAI_API_KEY",
    "DEEPSEEK_API_KEY",
    "MOONSHOT_API_KEY",
    "GROQ_API_KEY",
    "MISTRAL_API_KEY",
    "OPENROUTER_API_KEY",
    "XAI_API_KEY",
    "LLM_API_KEY",
    "LLM_EXTRA_BODY",
    "TAVILY_API_KEY",
    "JINA_API_KEY",
})


def _provider_key_names(source: Any) -> set:
    """Provider-prefixed key names implied by ``LLM_PROVIDER``.

    ``embedding/factory.py`` resolves the API key as
    ``f"{provider}_API_KEY"``, so the credential a user on an unlisted
    provider actually supplies (``LLM_PROVIDER=QWEN`` → ``QWEN_API_KEY``)
    never appears in :data:`HARNESS_ENV_KEYS`. Hard-coding a list would
    silently give exactly those users no scrubbing at all, which is worse
    than not scrubbing — they would read the docs and believe they were
    covered. Derive the name the same way the factory does.
    """
    provider = str(source.get("LLM_PROVIDER", "")).strip().upper()
    if not provider or not provider.replace("_", "").isalnum():
        return set()
    return {f"{provider}_API_KEY"}


# Provider keys this process actually sent. ``/provider X``, a host's
# ``set_provider`` and an ACP config switch all reach a key that
# ``LLM_PROVIDER`` does not name, so :func:`_provider_key_names` alone would
# let the key in use reach ``env`` in a child. Matched by *value*: the entry
# path knows the key, not the env var it came from. Process-wide, like the
# environment it scrubs.
_used_credential_values: set = set()
_used_credential_lock = threading.Lock()

# Below this length a value is not a credential worth scrubbing for, and
# matching it would drop unrelated variables (``EMPTY``, ``ollama``, ``1``).
_MIN_CREDENTIAL_LEN = 16


def note_credential_value(value: Optional[str]) -> None:
    """Record that ``value`` is a credential agentao itself uses.

    :func:`build_child_env` drops every variable whose value is a recorded
    one, whatever its name. ``LLMClient`` calls this each time it takes a
    key, and ``WebSearchTool`` for each search key a host passes it. Do not
    widen the scrub to every ``*_API_KEY`` name: those belong to the user's
    own tools as often as to agentao.
    """
    if not isinstance(value, str) or len(value) < _MIN_CREDENTIAL_LEN:
        return
    with _used_credential_lock:
        _used_credential_values.add(value)


# Escape hatch. Running ``agentao run`` — or any script that calls the
# provider — from inside the agent's own shell is a legitimate workflow
# that this scrubbing breaks. Set to "0"/"false"/"no" to restore full
# inheritance.
_SCRUB_OPT_OUT_VAR = "AGENTAO_SCRUB_CHILD_ENV"


def build_child_env(
    overrides: Optional[Dict[str, str]] = None,
    *,
    base: Optional[Dict[str, str]] = None,
) -> Dict[str, str]:
    """Return the environment to hand a child process.

    Copies ``base`` (default ``os.environ``), drops
    :data:`HARNESS_ENV_KEYS`, the key ``LLM_PROVIDER`` implies and every
    variable holding a value passed to :func:`note_credential_value`, then
    applies ``overrides`` — which are
    applied *after* the drop, so a caller that deliberately wants a
    provider key in the child can still pass one explicitly.

    Opt out with ``AGENTAO_SCRUB_CHILD_ENV=0`` to restore the previous
    full-inheritance behavior.

    This is defense in depth, not a seal: an agent that can run arbitrary
    shell commands can still ``cat .env``. It closes the cheapest path
    (``env``), not every path.
    """
    source = os.environ if base is None else base
    opt_out = str(source.get(_SCRUB_OPT_OUT_VAR, "")).strip().lower()
    if opt_out in {"0", "false", "no", "off"}:
        env = dict(source)
    else:
        with _used_credential_lock:
            used = set(_used_credential_values)
        drop = HARNESS_ENV_KEYS | _provider_key_names(source)
        env = {
            k: v for k, v in source.items() if k not in drop and v not in used
        }
    if overrides:
        env.update(overrides)
    return env


def kill_process_tree(proc: "subprocess.Popen[Any]") -> None:
    """Best-effort kill of ``proc`` *and every descendant it spawned*.

    ``Popen.kill()`` only signals the direct child, so a timed-out process
    that forked helpers leaves grandchildren holding the inherited pipe's
    write end, which keeps ``communicate()`` blocked. We address the whole
    tree: ``taskkill /T`` on Windows, the process group via ``killpg``
    elsewhere.
    """
    if sys.platform == "win32":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=5,
            )
            return
        except Exception:
            pass  # fall through to the single-process kill below
    else:
        # ``start_new_session=True`` made the child a session/group leader,
        # so its pgid == its pid. Use the pid directly rather than
        # ``os.getpgid(pid)``: if the direct child already exited (leaving a
        # grandchild holding the pipe), getpgid on the zombie can fail and
        # we'd lose the whole group. The group id stays valid while any
        # member lives, so ``killpg(pid)`` still reaps the grandchild.
        try:
            os.killpg(proc.pid, signal.SIGKILL)
            return
        except Exception:
            pass  # fall through to the single-process kill below
    try:
        proc.kill()
    except Exception:
        pass


class OutputLimitExceeded(subprocess.SubprocessError):
    """A child wrote more than ``max_output_bytes`` on one stream.

    Raised by :func:`run_captured` *only* when the caller opted in. The
    process tree is already dead by the time it surfaces: the point of the
    bound is that the bytes never accumulate, so there is no partial result
    worth handing back. Callers that want the partial output should not set
    the limit.
    """

    def __init__(self, limit: int, stream: str) -> None:
        super().__init__(
            f"child wrote more than {limit} bytes on {stream}; process tree killed"
        )
        self.limit = limit
        self.stream = stream


_READ_CHUNK = 65536


def _drain_capped(
    stream: Any,
    limit: int,
    chunks: List[bytes],
    exceeded: Dict[str, str],
    name: str,
    on_exceed: Any,
) -> None:
    """Read ``stream`` into ``chunks`` until EOF or ``limit`` bytes.

    On exceeding the limit this records the stream name and calls
    ``on_exceed`` — which kills the process tree, so the *other* reader
    unblocks too rather than waiting on a writer that will never stop.
    """
    total = 0
    try:
        while True:
            chunk = stream.read(_READ_CHUNK)
            if not chunk:
                break
            total += len(chunk)
            if total > limit:
                # Nothing is kept past the ceiling: the caller gets
                # ``OutputLimitExceeded``, never a result, so a partial tail
                # would only be memory held for no reader.
                exceeded.setdefault("stream", name)
                on_exceed()
                break
            chunks.append(chunk)
    except Exception:  # pragma: no cover - pipe torn down under us
        pass
    finally:
        try:
            stream.close()
        except Exception:
            pass


def _feed_stdin(stream: Any, payload: bytes) -> None:
    try:
        if payload:
            stream.write(payload)
        stream.flush()
    except Exception:
        pass
    finally:
        try:
            stream.close()
        except Exception:
            pass


def _run_capped(
    cmd: Union[Sequence[str], str],
    popen_kwargs: Dict[str, Any],
    *,
    input: Optional[str],
    timeout: Optional[float],
    max_output_bytes: int,
) -> "subprocess.CompletedProcess[str]":
    """``run_captured``'s bounded path — reader threads instead of ``communicate()``.

    ``communicate()`` cannot be bounded: it reads each pipe to EOF, so a
    child that prints without stopping is only limited by RAM. Reading in
    chunks against a ceiling is the whole difference; the process-group,
    stdin and decoding guarantees are the same, which is why this is a
    branch of the same function rather than a second runner.
    """
    popen_kwargs = dict(popen_kwargs)
    popen_kwargs["text"] = False           # count bytes, not decoded characters
    popen_kwargs.pop("errors", None)

    proc = subprocess.Popen(cmd, **popen_kwargs)
    out_chunks: List[bytes] = []
    err_chunks: List[bytes] = []
    exceeded: Dict[str, str] = {}
    killed = threading.Event()

    def _kill_once() -> None:
        if not killed.is_set():
            killed.set()
            kill_process_tree(proc)

    threads = [
        threading.Thread(
            target=_drain_capped,
            args=(proc.stdout, max_output_bytes, out_chunks, exceeded, "stdout", _kill_once),
            daemon=True,
        ),
        threading.Thread(
            target=_drain_capped,
            args=(proc.stderr, max_output_bytes, err_chunks, exceeded, "stderr", _kill_once),
            daemon=True,
        ),
    ]
    if proc.stdin is not None:
        threads.append(threading.Thread(
            target=_feed_stdin,
            args=(proc.stdin, (input or "").encode("utf-8", "replace")),
            daemon=True,
        ))
    for th in threads:
        th.start()

    deadline = None if timeout is None else time.monotonic() + timeout
    timed_out = False
    for th in threads:
        remaining = None if deadline is None else deadline - time.monotonic()
        if remaining is not None and remaining <= 0:
            timed_out = True
            break
        th.join(remaining)
        if th.is_alive():
            timed_out = True
            break

    if exceeded and not timed_out:
        # The reader already killed the tree. Reap it and report *that*, rather
        # than letting the process wait below turn a budget kill into a timeout.
        for th in threads:
            th.join(5)
        try:
            proc.wait(timeout=5)
        except Exception:
            pass
        raise OutputLimitExceeded(max_output_bytes, exceeded["stream"])

    if not timed_out:
        # EOF on the pipes is **not** process exit: a child that closes its
        # stdio and keeps working (``exec >/dev/null 2>&1; …``) reaches here
        # still running. ``communicate()`` waits for the process, so this path
        # must too — otherwise the caller's timeout is silently replaced by
        # "a few seconds after the pipes closed" and the result carries
        # ``returncode=None``, which every ``!= 0`` check misreads.
        remaining = None if deadline is None else deadline - time.monotonic()
        try:
            proc.wait(timeout=remaining)
        except subprocess.TimeoutExpired:
            timed_out = True

    if timed_out:
        _kill_once()
        for th in threads:
            th.join(5)
        try:
            proc.wait(timeout=5)
        except Exception:
            pass
        raise subprocess.TimeoutExpired(cmd, timeout or 0)

    return subprocess.CompletedProcess(
        cmd,
        proc.returncode,
        b"".join(out_chunks).decode("utf-8", "replace"),
        b"".join(err_chunks).decode("utf-8", "replace"),
    )


def run_captured(
    cmd: Union[Sequence[str], str],
    *,
    cwd: Optional[str] = None,
    timeout: Optional[float] = None,
    input: Optional[str] = None,
    shell: bool = False,
    env: Optional[Dict[str, str]] = None,
    max_output_bytes: Optional[int] = None,
    exact: bool = False,
) -> "subprocess.CompletedProcess[str]":
    """Run ``cmd`` capturing text stdout/stderr, hardened for timeouts.

    Behaves like ``subprocess.run(capture_output=True, text=True, ...)``
    with three differences that matter for an embedded / ACP-over-stdio
    host:

    - The child leads its own process group / session, so a timeout can
      reap the *entire* tree (see :func:`kill_process_tree`) rather than
      just the direct child.
    - stdin is handled explicitly: ``input`` is fed over a pipe when
      given, otherwise stdin is detached (``DEVNULL``) so a child can
      never read — and thereby steal — the host's stdin stream.
    - Output is decoded with ``errors="replace"`` so a non-UTF-8 line
      can't raise ``UnicodeDecodeError`` (which is neither
      ``SubprocessError`` nor ``OSError``, and would escape callers'
      ``except`` clauses and abort the whole operation).

    ``max_output_bytes`` is **opt-in and off by default**, because it changes
    the failure mode: past the ceiling the tree is killed and
    :class:`OutputLimitExceeded` is raised instead of a result being
    returned. It exists because ``communicate()`` cannot be bounded — it
    reads to EOF — so without it a child that prints without stopping is
    limited only by the host's memory. Callers that want whatever the child
    managed to print must leave it unset.

    ``exact``: for output that holds file names. A CR stays a CR (text mode
    turns it into an LF), and a byte that is not UTF-8 becomes a surrogate
    escape, so each name still opens the same file. Not with ``input`` or
    ``max_output_bytes``.

    On timeout the process tree is killed, the pipes drained, and the
    original :class:`subprocess.TimeoutExpired` re-raised. Spawn failures
    (missing binary) propagate as ``FileNotFoundError`` / ``OSError`` from
    :class:`subprocess.Popen`, exactly as ``subprocess.run`` would.
    """
    if exact and (input is not None or max_output_bytes is not None):
        raise ValueError("exact cannot be combined with input or max_output_bytes")
    popen_kwargs: Dict[str, Any] = {
        "cwd": cwd,
        # An explicit ``env`` is the caller's decision; otherwise scrub the
        # harness's own provider keys. Plugin hooks and ``search_file_content``
        # both run through here, and a hook that dumps its environment on
        # error (a ``set -x`` script, a wrapper echoing os.environ) would
        # otherwise write the live provider key into output that is injected
        # straight back into the model's context.
        "env": env if env is not None else build_child_env(),
        # Feed ``input`` over a pipe when provided; otherwise detach stdin.
        "stdin": subprocess.PIPE if input is not None else subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": not exact,
        "errors": None if exact else "replace",
        "shell": shell,
    }
    if sys.platform == "win32":
        popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        popen_kwargs["start_new_session"] = True

    if max_output_bytes is not None:
        return _run_capped(
            cmd, popen_kwargs,
            input=input, timeout=timeout, max_output_bytes=max_output_bytes,
        )

    proc = subprocess.Popen(cmd, **popen_kwargs)
    try:
        stdout, stderr = proc.communicate(input=input, timeout=timeout)
    except subprocess.TimeoutExpired:
        kill_process_tree(proc)
        # The group is dead now, so the inherited pipe write ends are
        # released and this second drain returns promptly.
        try:
            proc.communicate(timeout=5)
        except Exception:
            pass
        raise
    if exact:
        stdout, stderr = (b.decode("utf-8", "surrogateescape") for b in (stdout, stderr))
    return subprocess.CompletedProcess(cmd, proc.returncode, stdout, stderr)
