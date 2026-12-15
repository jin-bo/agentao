"""A hermetic ``Agentao`` that declares exactly a tier's tools (design §3.4).

Nothing from the machine reaches the agent: no ``mcp.json`` (project or user),
no skills, no user memory, no ``AGENTAO.md``, no ``agentao.log``. The built-ins
the tier declares are stand-ins under the built-ins' names (``disable_tools=``
plus ``extra_tools=``), and every other built-in is disabled.

Use one working directory path for every run: the system prompt states it, so
a fresh directory per run would make every run's prompt different.

Building an agent opens no connection. ``ContextManager`` asks ``tiktoken``
for the model's encoding, and ``tiktoken`` downloads one it has not cached; the
eval's policy is **cached encodings only**: a missing one falls back to
agentao's local estimate, and :func:`token_estimator` says which was used.
"""

from __future__ import annotations

import contextlib
import logging
import shutil
from pathlib import Path
from typing import Any, Dict, Iterator, List, Mapping, Tuple

from agentao import Agentao
from agentao.mcp.registry import InMemoryMCPRegistry
from agentao.skills import SkillManager

from . import pool, tools as T

#: Every built-in the eval might otherwise get. Those in ``pool.BUILTIN_NAMES``
#: come back as stand-ins; the rest stay off.
DISABLED_BUILTINS = frozenset(pool.BUILTIN_NAMES) | {"web_fetch", "web_search"}

#: With a logger of its own, ``Agentao`` installs no file handler, so no
#: ``agentao.log`` is held open in a directory that is emptied between runs.
LOGGER = logging.getLogger("eval_tool_selection")
LOGGER.addHandler(logging.NullHandler())
LOGGER.propagate = False


#: Written into every directory :func:`reset_workdir` creates. Only a directory
#: holding it is ever emptied, so a wrong path cannot delete a workspace.
MARKER = ".tool-selection-eval"


def reset_workdir(workdir: Path) -> Path:
    """Empty ``workdir`` (keeping its path) and return it.

    ``workdir`` must not exist yet, or must be one this function created: a
    non-empty directory without the marker is refused, not deleted.
    """
    if workdir.exists():
        if not (workdir / MARKER).is_file() and any(workdir.iterdir()):
            raise ValueError(f"refusing to empty {workdir}: it was not created by reset_workdir")
        shutil.rmtree(workdir)
    workdir.mkdir(parents=True)
    (workdir / MARKER).write_text("emptied between eval runs\n", encoding="utf-8")
    return workdir


class EncodingNotCached(RuntimeError):
    """``tiktoken`` asked for a download; the eval only uses cached encodings."""


@contextlib.contextmanager
def cached_encodings_only() -> Iterator[None]:
    """Refuse ``tiktoken``'s download for the duration; a cached file still loads.

    ``tiktoken.load.read_file_cached`` reads its cache and calls the module's
    ``read_file`` only for what is missing; that call is what this refuses.
    ``ContextManager`` treats the failure as "no encoding" and estimates locally.
    Without ``tiktoken`` installed there is nothing to refuse.
    """
    try:
        import tiktoken.load as load
    except ImportError:
        yield
        return

    def refuse(blobpath: str) -> bytes:
        raise EncodingNotCached(f"not cached, not downloaded: {blobpath}")

    original = load.read_file
    load.read_file = refuse
    try:
        yield
    finally:
        load.read_file = original


def token_estimator(agent: Agentao) -> str:
    """``tiktoken:<encoding>`` when an encoding loaded, else ``heuristic``; for the record."""
    encoding = getattr(agent.context_manager, "_encoding", None)
    name = getattr(encoding, "name", None)
    return f"tiktoken:{name}" if isinstance(name, str) else "heuristic"


#: The placeholders of an offline agent. ``.invalid`` never resolves (RFC 2606).
OFFLINE_LLM = {"api_key": "offline", "base_url": "http://offline.invalid", "model": "offline"}


def _agent(workdir: Path, *, extra_tools: List[Any], disable_tools: frozenset,
           **llm: Any) -> Agentao:
    for key, value in OFFLINE_LLM.items():
        llm.setdefault(key, value)
    with cached_encodings_only():
        return _construct(workdir, extra_tools=extra_tools, disable_tools=disable_tools, **llm)


def _construct(workdir: Path, *, extra_tools: List[Any], disable_tools: frozenset,
               **llm: Any) -> Agentao:
    return Agentao(
        working_directory=workdir,
        logger=LOGGER,
        mcp_registry=InMemoryMCPRegistry(),
        skill_manager=SkillManager(skills_dir=str(workdir / "no-skills"), working_directory=workdir),
        permission_mode="read-only",
        extra_tools=extra_tools,
        disable_tools=disable_tools,
        **llm,
    )


def builtin_schemas(workdir: Path) -> Dict[str, Tuple[str, Dict[str, Any]]]:
    """The real built-ins' descriptions and parameters, as a session in ``workdir`` declares them.

    Read from an agent built like the eval's, with the built-ins left on; it
    sends nothing. ``workdir`` should be the eval's, since a description may
    mention the working directory.
    """
    agent = _agent(workdir, extra_tools=[], disable_tools=frozenset())
    try:
        out = {}
        for name in pool.BUILTIN_NAMES:
            tool = agent.tools.get(name)
            if tool is None:
                raise RuntimeError(f"built-in {name!r} is not registered; the stand-ins cannot copy it")
            out[name] = T.schema_of(tool)
        return out
    finally:
        agent.close()


def build_agent(workdir: Path, tier_tools: List[T.EvalTool], **llm: Any) -> Agentao:
    """An **offline** agent declaring exactly ``tier_tools``.

    A key, URL or model not given is a placeholder (``OFFLINE_LLM``), so this
    agent can be measured, or pointed at a scripted wire, and never reaches a
    real host. A paid run uses :func:`build_live_agent`.
    """
    return _agent(workdir, extra_tools=list(tier_tools), disable_tools=DISABLED_BUILTINS, **llm)


class LiveConfigError(ValueError):
    """A live agent was asked for without a usable key, endpoint or model."""


def endpoint_host(base_url: object) -> str:
    """The host of an ``http(s)`` base URL; refuses anything else, and the placeholder."""
    from urllib.parse import urlparse

    if not isinstance(base_url, str) or not base_url.strip():
        raise LiveConfigError("no base URL")
    parsed = urlparse(base_url.strip())
    host = parsed.hostname
    if parsed.scheme not in ("http", "https") or not host:
        raise LiveConfigError("the base URL is not an http(s) URL with a host")
    if host.endswith(".invalid"):
        raise LiveConfigError("the base URL is the offline placeholder")
    return host


def build_live_agent(workdir: Path, tier_tools: List[T.EvalTool], *, api_key: object = None,
                     base_url: object = None, model: object = None, **llm: Any) -> Agentao:
    """An agent for a paid run: key, endpoint and model must all be given.

    Checked before the client is built, so a missing value never leaves a real
    key on a client aimed at a placeholder (or at an SDK default nobody chose).
    """
    endpoint_host(base_url)
    for name, key, value in (("API key", "api_key", api_key), ("model", "model", model)):
        if not isinstance(value, str) or not value.strip() or value == OFFLINE_LLM[key]:
            raise LiveConfigError(f"no {name}")
    return _agent(workdir, extra_tools=list(tier_tools), disable_tools=DISABLED_BUILTINS,
                  api_key=api_key, base_url=base_url, model=model, **llm)


def declared_names(agent: Agentao) -> List[str]:
    """The tool names the next request sends, in the order sent."""
    return [entry["function"]["name"] for entry in agent.tools.to_openai_format()]


def positions(names: List[str], namespace: str = "billing") -> Mapping[str, Tuple[int, float]]:
    """Each of the two target tools' 1-based index in the list sent, and index ÷ count.

    Matched by exact name, never by prefix: another tool may share a prefix.
    """
    targets = set(T.billing_tool_names(namespace))
    return {
        name: (index, index / len(names))
        for index, name in enumerate(names, start=1)
        if name in targets
    }
