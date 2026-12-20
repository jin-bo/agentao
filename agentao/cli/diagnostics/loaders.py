"""Dotenv bootstrap + shared JSON-object loader for the diagnostics commands."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from .models import FileStatus, Finding
from ... import json_parse
from ...config_file import read_config_text


def _load_dotenv(wd: Path) -> None:
    """Load the environment files as ``build_from_environment`` does: the
    project root's ``.env`` when the record trusts the project, and ``~/.env``.

    Without this, ``_collect_provider`` reads ``os.getenv`` against a process
    env that has not seen the ``.env`` yet, and ``agentao doctor`` falsely
    warns that the API key is missing right after the user ran
    ``agentao init`` (which writes the key to ``.env``). Reads the record,
    never writes it.
    """
    from ..._env import load_env_files
    from ...trust import decide, resolve_project_root

    load_env_files(decide(resolve_project_root(wd)))


def _load_json_object(
    path: Path,
    *,
    area: str,
    label: Optional[str] = None,
) -> Tuple[Optional[Dict[str, Any]], FileStatus, Optional[Finding]]:
    """Read ``path`` as a JSON object with explicit absence/parse semantics.

    Returns ``(data, status, finding)``:

    - ``data`` is the parsed object, or ``None`` for any non-``"ok"`` status;
    - ``status`` distinguishes ``"absent"`` (no file) from ``"unreadable"``
      (filesystem error) and ``"malformed"`` (JSON or shape error);
    - ``finding`` is ``None`` when status is ``"absent"`` or ``"ok"``;
      otherwise it is an error-level Finding the caller can append.

    ``label`` is used in user-facing messages so files that exist in multiple
    scopes (``"user-scope mcp.json"``) read sensibly. Defaults to ``path.name``.
    """
    display = label or path.name
    try:
        # ``utf-8-sig`` so a BOM'd file reads instead of being reported
        # malformed. ``UnicodeDecodeError`` is caught explicitly because it
        # subclasses ``ValueError`` — neither ``OSError`` nor
        # ``json.JSONDecodeError`` covers it, and this reader is the one a
        # user reaches for *because* their config is broken. Not
        # ``is_file()`` first: that reported a directory or a pipe as absent
        # while startup warned about it; it is ``"unreadable"`` below.
        text = read_config_text(path)
    except UnicodeDecodeError as exc:
        return None, "malformed", Finding(
            level="error",
            area=area,
            message=(
                f"{display} is not valid UTF-8 ({exc.reason} at byte "
                f"{exc.start}). Re-save it as UTF-8 — PowerShell 5.1 writes "
                "UTF-16LE from `>` and `Out-File`."
            ),
            source=str(path),
        )
    except OSError as exc:
        return None, "unreadable", Finding(
            level="error",
            area=area,
            message=f"Cannot read {display}: {type(exc).__name__}: {exc}",
            source=str(path),
        )
    if text is None:
        return None, "absent", None
    try:
        data = json_parse.loads(text)
    except json.JSONDecodeError as exc:
        return None, "malformed", Finding(
            level="error",
            area=area,
            message=(
                f"Invalid JSON in {display}: "
                f"{exc.msg} (line {exc.lineno}, col {exc.colno})"
            ),
            source=str(path),
        )
    if not isinstance(data, dict):
        return None, "malformed", Finding(
            level="error",
            area=area,
            message=f"Top-level value in {display} is not an object",
            source=str(path),
        )
    return data, "ok", None
