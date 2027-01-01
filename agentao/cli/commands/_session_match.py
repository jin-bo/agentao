"""Find the one saved session that an id or a prefix names.

Shared by ``/sessions resume``, ``agentao --resume``, ``/sessions clone`` and
``/export``. A prefix of more than one session names none of them.
"""

from __future__ import annotations

from typing import Any, Dict, Iterable, List


class NoUniqueSession(LookupError):
    """No saved session, or more than one, matches. The text is user-facing."""


def session_key(session: Dict[str, Any]) -> str:
    """The session id of a ``list_sessions`` entry; the file stem when it has none."""
    persisted = session.get("session_id")
    return persisted if isinstance(persisted, str) and persisted else session["id"]


def short_ids(ids: Iterable[str]) -> List[str]:
    """Each id cut to 8 characters, or to as many as keep them apart."""
    ids = list(ids)
    length = 8
    while len({i[:length] for i in ids}) < len(set(ids)):
        length += 1
    return [i[:length] for i in ids]


def shown_ids(sessions: Iterable[Dict[str, Any]]) -> List[str]:
    """What to call each entry (one per session), so that typing it finds it.

    A file name, or a session id that starts with 8 digits like one, is kept
    whole: that start is a date, which the file names of other sessions have too.
    """
    named = [(session_key(s), s["id"]) for s in sessions]
    whole = [key == stem or key[:8].isdigit() for key, stem in named]
    short = iter(short_ids(key for (key, _), w in zip(named, whole) if not w))
    return [key if w else next(short) for (key, _), w in zip(named, whole)]


def match_session(sessions: List[Dict[str, Any]], query: str) -> Dict[str, Any]:
    """The entry of ``list_sessions`` (newest first) that ``query`` names.

    The steps agree with ``embedding/sessions.py::_resolve_session_file``,
    except that an ambiguous prefix is refused. Files are grouped by session
    last: a complete file name can name an older file of a session.
    """
    for exact in (session_key, lambda s: s["id"]):
        for s in sessions:
            if exact(s) == query:
                return s
    matches: Dict[str, Dict[str, Any]] = {}
    for s in sessions:
        if session_key(s).startswith(query) or s["id"].startswith(query):
            matches.setdefault(session_key(s), s)
    if not matches:
        raise NoUniqueSession(f"No saved session matches '{query}'. See /sessions list.")
    if len(matches) > 1:
        raise NoUniqueSession(
            f"'{query}' matches {len(matches)} sessions ({', '.join(shown_ids(matches.values()))}). "
            "Use a longer prefix."
        )
    return next(iter(matches.values()))
