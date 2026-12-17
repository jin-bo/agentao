"""Hygiene wrapper for python-dotenv that strips NUL bytes from values.

Pasted API keys occasionally carry embedded NUL bytes that crash
``os.environ[k] = v`` with ``ValueError: embedded null byte`` — which
in turn prevents agentao from starting at all. Borrowed from
hermes-agent commit 75643a615.

Use :func:`safe_load_dotenv` in place of ``dotenv.load_dotenv``; the
no-override default of ``load_dotenv`` is preserved.

**Which files** (design ``project-trust-gate.md`` §6.3, T4): never an upward
search. :func:`load_env_files` reads the project root's ``.env`` only for a
trusted project, then the user's own ``~/.env``, which is never a project
file. Values already in the environment win over both, and the project's
over the user's.
"""

from __future__ import annotations

import logging
import os
import threading
from collections import ChainMap
from pathlib import Path
from typing import TYPE_CHECKING, Dict, List, MutableMapping, Optional, Union

from dotenv.parser import parse_stream
from dotenv.variables import parse_variables

if TYPE_CHECKING:
    from .trust import TrustDecision

_logger = logging.getLogger(__name__)


def user_env_path() -> Path:
    """The user's own ``.env``: ``~/.env``. Read in every project, trusted or not."""
    from .paths import user_home

    return user_home() / ".env"


def _env_files(project_trust: "TrustDecision") -> List[Path]:
    """The ``.env`` files a session decided by ``project_trust`` reads,
    highest first: the project root's, only when the project is trusted, then
    ``~/.env`` (:func:`user_env_path`). Nothing else above the project root.

    When the project root is the home directory (:func:`agentao.trust.is_user_home`:
    the directory, not the file, so a project ``.env`` linked to ``~/.env``
    does not count), its ``.env`` is the user's and is not a project file.
    """
    from .trust import is_user_home

    root = Path(project_trust.project_root)
    files: List[Path] = []
    project = root / ".env"
    if not is_user_home(root) and project.is_file():
        if project_trust.trusted:
            files.append(project)
        else:
            _logger.warning("Project .env withheld, the project is not trusted: %s", project)
    user = user_env_path()
    if user.is_file():
        files.append(user)
    return files


#: Serializes every write of a ``.env`` file into ``os.environ`` and every
#: read of a session's environment (:func:`session_env`), so a session never
#: sees a load half done and :data:`_USER_FILLED` matches ``os.environ``.
_LOCK = threading.RLock()

#: The keys :func:`load_user_env` wrote into ``os.environ`` from ``~/.env``,
#: with the value written: exactly what the loader wrote, never inferred.
#: Such a value is at the user layer though it is in ``os.environ``;
#: :func:`session_env` takes it out of the base it layers a project onto.
_USER_FILLED: Dict[str, str] = {}


def _layer(path: Path, env: MutableMapping[str, str]) -> Dict[str, str]:
    """Add ``path``'s values to ``env`` (``os.environ`` or a session's
    mapping) and return what it wrote. No-override, an empty value counting
    as absent (:func:`safe_load_dotenv`); NUL bytes scrubbed. ``${VAR}``
    references resolve as python-dotenv resolves them without override, one
    assignment at a time in file order: a value in ``env`` first, then the
    one in force at that line (a key assigned twice resolves by the
    assignment before the reference, not the last one)."""
    if not os.path.isfile(path):
        return {}  # a missing file is a no-op, as for python-dotenv
    with open(path, encoding="utf-8") as stream:
        bindings = [(b.key, b.value) for b in parse_stream(stream) if b.key is not None]
    resolved: Dict[str, Optional[str]] = {}
    written: Dict[str, str] = {}
    for key, raw in bindings:
        if raw is None:
            resolved[key] = None  # a bare ``KEY`` resolves to "", as in python-dotenv
            continue
        scope = ChainMap(env, resolved)
        resolved[key] = "".join(atom.resolve(scope) for atom in parse_variables(raw))  # type: ignore[arg-type]
    # Resolved in full before anything is written, so a key assigned twice
    # keeps its last value and no reference sees this file's own writes.
    for key, value in resolved.items():
        if value is None or env.get(key, "").strip():
            continue  # a real ambient value wins (load_dotenv's no-override)
        value = value.replace("\x00", "")
        env[key] = value
        written[key] = value
    return written


def load_user_env() -> None:
    """Load ``~/.env`` into ``os.environ`` (no-override). The user's own
    file, the same in every project: loading it into the process shares
    nothing between projects."""
    user = user_env_path()
    if not user.is_file():
        return
    with _LOCK:
        _USER_FILLED.update(_layer(user, os.environ))


def load_env_files(project_trust: "TrustDecision") -> Optional[Path]:
    """Load the session's ``.env`` files (:func:`_env_files`) into
    ``os.environ``, for a process that serves **one** project: the CLI,
    ``agentao run``, ``agentao doctor``, ``agentao mcp login``.

    No-override, so the shell wins, then the project, then the user's file.
    Returns the project ``.env`` it loaded, if any. A process that builds
    agents for several projects must not load a project's file into
    ``os.environ``: ``build_from_environment()`` uses :func:`session_env`.
    """
    user = user_env_path()
    project = [p for p in _env_files(project_trust) if p != user]
    with _LOCK:
        for path in project:
            _layer(path, os.environ)
        load_user_env()
    return project[0] if project else None


def session_env(project_trust: "TrustDecision") -> Dict[str, str]:
    """The environment a session decided by ``project_trust`` sees, as a new
    mapping, **nothing written** to ``os.environ``. ``build_from_environment()``
    resolves the LLM settings and MCP ``${VAR}`` references against it, so
    agents built one after another, or at once, for different projects in one
    process never see each other's project variables (design §6.3).

    The base is ``os.environ`` without what :func:`load_user_env` wrote
    there; the project's file, then ``~/.env``, are layered onto it as
    :func:`load_env_files` layers them onto the process. So the order, and
    what a ``${VAR}`` in either file resolves to, are the CLI's."""
    with _LOCK:
        env = dict(os.environ)
        for key, value in _USER_FILLED.items():
            if env.get(key) == value:
                del env[key]
        for path in _env_files(project_trust):
            _layer(path, env)
    return env


def safe_load_dotenv(dotenv_path: Optional[Union[str, Path]] = None) -> None:
    """``load_dotenv`` variant that scrubs NUL bytes from values.

    With no path, it loads what agentao itself loads in the current
    directory (:func:`load_env_files` under the user's trust record for the
    project there): the project root's ``.env`` only when trusted, then
    ``~/.env``. It no longer searches upward (T4). A host that called it
    with no argument for "agentao's own ``.env`` semantics" keeps them.

    ``dotenv_values`` parses the file in pure Python without touching
    ``os.environ``, so it does not raise on NUL-containing values. We
    then strip NULs and assign, preserving the default no-override
    behavior of ``load_dotenv`` — with one deliberate exception.

    **Present-but-empty is treated as absent.** A plain ``setdefault``
    lets an empty string in the ambient environment permanently mask the
    real value in ``.env``: the key *is* set, so no-override declines to
    write, and every downstream ``os.getenv`` sees ``""``. That is not
    hypothetical — Claude Code injects ``ANTHROPIC_API_KEY=""`` into
    child processes to neuter their LLM calls, so any agentao invoked
    from a Claude Code session fails with "no API key" while a valid key
    sits unread in ``.env``. An empty or whitespace-only value carries no
    configuration meaning, so letting ``.env`` fill it in loses nothing
    and unbreaks that case. A non-empty ambient value still wins, which
    is the part of no-override callers actually rely on.
    """
    if dotenv_path is None:
        from .trust import decide, resolve_project_root

        load_env_files(decide(resolve_project_root(Path.cwd())))
        return
    with _LOCK:
        _layer(Path(dotenv_path), os.environ)
