"""Helpers for the user's project settings (``~/.agentao/project_settings.json``).

``conftest.py`` points :func:`agentao.project_settings.user_settings_path` at a
file per test; these read and write that file the way the runtime keys it.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict


def user_file() -> Path:
    from agentao.project_settings import user_settings_path

    return user_settings_path()


def store(wd: Path, settings: Dict[str, Any], *, migrated: bool = True) -> Dict[str, Any]:
    """The whole user file holding ``settings`` for ``wd``.

    ``migrated``: the entry is marked as past the one-time migration from
    the project's ``settings.json``, as it is after the first CLI start.
    """
    from agentao.project_settings import settings_key

    key = settings_key(wd)
    assert key is not None, wd
    entry: Dict[str, Any] = {"path": os.path.abspath(wd), "settings": settings}
    if migrated:
        entry["migrated"] = True
    return {"version": 1, "projects": {key: entry}}


def write_settings(wd: Path, settings: Dict[str, Any], *, migrated: bool = True) -> Path:
    """Save ``settings`` for ``wd``, replacing the whole user file."""
    return write_raw(json.dumps(store(wd, settings, migrated=migrated)).encode("utf-8"))


def write_raw(data: bytes) -> Path:
    path = user_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def saved_settings(wd: Path) -> Dict[str, Any]:
    """What is saved for ``wd``; asserts the file is usable."""
    from agentao.project_settings import load_project_settings

    data, problem = load_project_settings(wd)
    assert problem is None, problem
    return data


def write_legacy(wd: Path, data: Any) -> Path:
    """A project's own ``.agentao/settings.json`` (never read for settings)."""
    path = Path(wd) / ".agentao" / "settings.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path
