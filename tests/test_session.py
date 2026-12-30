"""Regression tests for session save/restore.

Against :mod:`agentao.embedding.sessions`, and against the real on-disk
layout: every call names a ``project_root`` and the files land in
``<root>/.agentao/sessions``. Until 0.5.0 these tests imported through the
``agentao.session`` shim and monkeypatched ``_session_dir`` to a fixed
directory — which replaced the one function that decides where a session
goes, so the ``Path.cwd()`` fallback it used to carry was never on any
test's path. The wrappers below only supply the root; ``_session_dir`` is
the real one.
"""

import datetime
import json
import os
import time
from pathlib import Path

import pytest

import agentao.embedding.sessions as session_module
from agentao.embedding.sessions import format_session_time_local

#: The project root of the test in progress — set by ``project_root`` below.
_ROOT = None


def save_session(*args, **kwargs):
    return session_module.save_session(*args, project_root=_ROOT, **kwargs)


def load_session(*args, **kwargs):
    return session_module.load_session(*args, project_root=_ROOT, **kwargs)


def list_sessions():
    return session_module.list_sessions(_ROOT)


def delete_session(session_id):
    return session_module.delete_session(session_id, _ROOT)


def delete_all_sessions():
    return session_module.delete_all_sessions(_ROOT)


_MESSAGES = [
    {"role": "user", "content": "hello"},
    {"role": "assistant", "content": "hi there"},
]
_MODEL = "gpt-5.4"
_SKILLS = ["my-skill"]


@pytest.fixture(autouse=True)
def project_root(tmp_path, monkeypatch):
    """Every test's sessions live under its own ``tmp_path``."""
    monkeypatch.setattr(f"{__name__}._ROOT", tmp_path)
    return tmp_path


def test_save_and_load_roundtrip():
    _, sid = save_session(_MESSAGES, _MODEL, _SKILLS)
    assert "-" in sid  # UUID format
    messages, model, skills = load_session()
    assert messages == _MESSAGES
    assert model == _MODEL
    assert skills == _SKILLS


def test_load_latest_when_no_id(tmp_path):
    # Write two files with distinct second-precision timestamps directly, so the
    # "latest" is unambiguous regardless of how fast the test runs.
    session_dir = tmp_path / ".agentao" / "sessions"
    session_dir.mkdir(parents=True, exist_ok=True)
    for ts, model, content in [
        ("20260101_000001", "gpt-4", "first"),
        ("20260101_000002", "gpt-5.4", "second"),
    ]:
        data = {
            "timestamp": ts,
            "model": model,
            "active_skills": [],
            "messages": [{"role": "user", "content": content}],
        }
        (session_dir / f"{ts}.json").write_text(json.dumps(data), encoding="utf-8")
    messages, model, _ = load_session()
    assert messages[0]["content"] == "second"
    assert model == "gpt-5.4"


def test_load_by_id_prefix(tmp_path):
    # Create two files with distinct timestamps; load the first one by its full stem prefix.
    session_dir = tmp_path / ".agentao" / "sessions"
    session_dir.mkdir(parents=True, exist_ok=True)
    ts1, ts2 = "20260101_000001", "20260101_000002"
    for ts, content in [(ts1, "alpha"), (ts2, "beta")]:
        data = {"timestamp": ts, "model": "gpt-4", "active_skills": [],
                "messages": [{"role": "user", "content": content}]}
        (session_dir / f"{ts}.json").write_text(json.dumps(data), encoding="utf-8")
    messages, _, _ = load_session(session_id=ts1)
    assert messages[0]["content"] == "alpha"


def test_list_sessions_metadata():
    save_session(_MESSAGES, _MODEL, _SKILLS)
    sessions = list_sessions()
    assert len(sessions) == 1
    s = sessions[0]
    assert s["model"] == _MODEL
    assert s["message_count"] == len(_MESSAGES)
    assert s["active_skills"] == _SKILLS
    assert s["first_user_msg"] == "hello"
    assert "id" in s
    assert "timestamp" in s
    assert "-" in (s.get("session_id") or "")  # stable UUID present
    assert s.get("title") == "hello"            # title derived from first user msg
    assert s.get("created_at") is not None
    assert s.get("updated_at") is not None


def test_format_session_time_uses_local_timezone(monkeypatch):
    if not hasattr(time, "tzset"):
        pytest.skip("time.tzset is not available on this platform")

    old_tz = os.environ.get("TZ")
    monkeypatch.setenv("TZ", "UTC")
    time.tzset()
    try:
        assert (
            format_session_time_local("2026-04-24T08:30:00+08:00")
            == "2026-04-24 00:30:00 +0000"
        )
    finally:
        if old_tz is None:
            monkeypatch.delenv("TZ", raising=False)
        else:
            monkeypatch.setenv("TZ", old_tz)
        time.tzset()


def test_list_first_user_msg_truncation():
    long_msg = "x" * 100
    save_session([{"role": "user", "content": long_msg}], _MODEL, [])
    sessions = list_sessions()
    assert sessions[0]["first_user_msg"].endswith("...")
    assert len(sessions[0]["first_user_msg"]) == 80


def test_list_sessions_handles_multimodal_first_message():
    """A first user message with multimodal (image) content must not crash
    list_sessions; its text part is surfaced and the image part ignored."""
    multimodal = [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "what is in this picture?"},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}},
            ],
        },
        {"role": "assistant", "content": "a cat"},
    ]
    save_session(multimodal, _MODEL, [])
    sessions = list_sessions()  # must not raise TypeError
    assert sessions[0]["first_user_msg"] == "what is in this picture?"


def test_persisted_title_from_multimodal_first_message():
    """The persisted ``title`` must be derived from the text part of a
    multimodal first message, not left empty."""
    multimodal = [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "describe this diagram"},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,QUJD"}},
            ],
        },
    ]
    path, _ = save_session(multimodal, _MODEL, [])
    saved = json.loads(path.read_text(encoding="utf-8"))
    assert saved["title"] == "describe this diagram"


def test_rotation_keeps_max_10(tmp_path):
    # save_session uses second-precision timestamps that collide in rapid loops;
    # create session files directly and invoke _rotate_sessions explicitly.
    from agentao.embedding.sessions import _rotate_sessions
    session_dir = tmp_path / ".agentao" / "sessions"
    session_dir.mkdir(parents=True, exist_ok=True)
    for i in range(12):
        ts = f"20260101_{i:06d}"
        data = {"timestamp": ts, "model": _MODEL, "active_skills": [], "messages": []}
        (session_dir / f"{ts}.json").write_text(json.dumps(data), encoding="utf-8")
    _rotate_sessions(session_dir)
    remaining = list(session_dir.glob("*.json"))
    assert len(remaining) == 10


def test_delete_session_by_uuid():
    _, sid = save_session(_MESSAGES, _MODEL, [])
    result = delete_session(sid)  # delete by full UUID
    assert result is True
    assert list_sessions() == []


def test_delete_session_by_timestamp_prefix():
    path, _ = save_session(_MESSAGES, _MODEL, [])
    result = delete_session(path.stem)  # delete by timestamp stem (backward compat)
    assert result is True
    assert list_sessions() == []


def test_delete_session_returns_false_for_missing():
    result = delete_session("nonexistent_id")
    assert result is False


def test_delete_all_sessions(tmp_path):
    # Create two session files with distinct timestamps directly.
    session_dir = tmp_path / ".agentao" / "sessions"
    session_dir.mkdir(parents=True, exist_ok=True)
    for ts in ["20260101_000001", "20260101_000002"]:
        data = {"timestamp": ts, "model": _MODEL, "active_skills": [], "messages": _MESSAGES}
        (session_dir / f"{ts}.json").write_text(json.dumps(data), encoding="utf-8")
    count = delete_all_sessions()
    assert count == 2
    assert list_sessions() == []


def test_load_by_uuid():
    _, sid = save_session(_MESSAGES, _MODEL, _SKILLS)
    messages, model, skills = load_session(session_id=sid)
    assert messages == _MESSAGES
    assert model == _MODEL


def test_load_by_uuid_short_prefix():
    """8-char prefix (no hyphens) as shown by /sessions list must work."""
    _, sid = save_session(_MESSAGES, _MODEL, _SKILLS)
    short = sid[:8]
    assert "-" not in short
    messages, _, _ = load_session(session_id=short)
    assert messages == _MESSAGES


def test_delete_session_by_short_uuid_prefix():
    """8-char UUID prefix (no hyphens) must delete the correct session."""
    _, sid = save_session(_MESSAGES, _MODEL, [])
    short = sid[:8]
    assert "-" not in short
    result = delete_session(short)
    assert result is True
    assert list_sessions() == []


def test_save_continuation_preserves_created_at():
    # First save — establishes created_at.
    _, sid = save_session(_MESSAGES, _MODEL, [])
    sessions_before = list_sessions()
    created_at_original = sessions_before[0]["created_at"]

    # Second save with same session_id — created_at must be preserved.
    extended = _MESSAGES + [{"role": "user", "content": "more"}]
    _, sid2 = save_session(extended, _MODEL, [], session_id=sid)
    assert sid2 == sid  # same UUID returned
    sessions_after = list_sessions()
    # Pick the entry with matching session_id
    match = next(s for s in sessions_after if s.get("session_id") == sid)
    assert match["created_at"] == created_at_original


def test_delete_removes_all_checkpoints_with_same_uuid(tmp_path):
    """Deleting a session UUID must remove every checkpoint file sharing that UUID."""
    import uuid as _uuid
    session_dir = tmp_path / ".agentao" / "sessions"
    session_dir.mkdir(parents=True, exist_ok=True)
    sid = str(_uuid.uuid4())
    # Write two checkpoint files with distinct timestamps but the same session_id.
    for ts in ["20260101_000001", "20260101_000002"]:
        data = {
            "session_id": sid,
            "title": "test",
            "created_at": "2026-01-01T00:00:01",
            "updated_at": ts,
            "model": _MODEL,
            "active_skills": [],
            "messages": _MESSAGES,
        }
        (session_dir / f"{ts}.json").write_text(json.dumps(data), encoding="utf-8")
    assert len(list_sessions()) == 2
    result = delete_session(sid)
    assert result is True
    assert list_sessions() == []


_A1 = "aaaaaaaa-1111-4000-8000-000000000001"
_A2 = "aaaaaaaa-2222-4000-8000-000000000002"


def _write(root, stem, sid):
    session_dir = root / ".agentao" / "sessions"
    session_dir.mkdir(parents=True, exist_ok=True)
    path = session_dir / f"{stem}.json"
    path.write_text(json.dumps({"session_id": sid, "messages": _MESSAGES}), encoding="utf-8")
    return path


@pytest.mark.parametrize("prefix", ["a", "aaaaaaaa", "2026"])
def test_delete_refuses_a_prefix_of_two_sessions(tmp_path, prefix):
    files = [_write(tmp_path, "20260101_000001", _A1), _write(tmp_path, "20260102_000001", _A2)]
    with pytest.raises(session_module.AmbiguousSessionId) as exc:
        delete_session(prefix)
    assert all(p.exists() for p in files)
    # The ids must tell the candidates apart: both share their first 8 characters.
    expected = [p.stem for p in files] if prefix == "2026" else [_A1, _A2]
    assert all(i in str(exc.value) for i in expected)


def test_delete_refuses_a_prefix_of_one_uuid_and_another_sessions_timestamp(tmp_path):
    files = [_write(tmp_path, "20260101_000001", _A1),
             _write(tmp_path, "19990101_000001", "2026aaaa-1111-4000-8000-000000000001")]
    with pytest.raises(session_module.AmbiguousSessionId):
        delete_session("2026")
    assert all(p.exists() for p in files)


def test_delete_by_a_unique_prefix_removes_every_checkpoint_and_no_other(tmp_path):
    gone = [_write(tmp_path, "20260101_000001", _A1), _write(tmp_path, "20260102_000001", _A1)]
    kept = _write(tmp_path, "20260103_000001", _A2)
    assert delete_session("aaaaaaaa-1") is True
    assert not any(p.exists() for p in gone)
    assert kept.exists()


def test_delete_by_a_full_stem_wins_over_a_longer_name(tmp_path):
    # ``_1`` is the suffix a save gets when its timestamp is taken.
    first = _write(tmp_path, "20260101_000001", _A1)
    second = _write(tmp_path, "20260101_000001_1", _A2)
    assert delete_session("20260101_000001") is True
    assert not first.exists() and second.exists()


@pytest.mark.parametrize("given", ["20260101_000001", "2026"])
def test_delete_refuses_a_name_that_is_one_sessions_id_and_anothers_file(tmp_path, given):
    # A host picks its own ids, so an id can look like a file name.
    by_file = _write(tmp_path, "20260101_000001", "alpha")
    by_id = _write(tmp_path, "19990101_000001", "20260101_000001")
    with pytest.raises(session_module.AmbiguousSessionId) as exc:
        delete_session(given)
    assert by_file.exists() and by_id.exists()
    # The message gives a name that works for each of them.
    assert "alpha" in str(exc.value) and by_id.stem in str(exc.value)
    assert delete_session("alpha") is True
    assert not by_file.exists() and by_id.exists()


def test_delete_refuses_an_id_that_equals_the_name_of_a_file_without_an_id(tmp_path):
    files = [_write(tmp_path, "20260101_000001", None),
             _write(tmp_path, "19990101_000001", "20260101_000001")]
    with pytest.raises(session_module.AmbiguousSessionId):
        delete_session("20260101_000001")
    assert all(p.exists() for p in files)


def test_delete_by_a_timestamp_leaves_the_sessions_other_files(tmp_path):
    named = _write(tmp_path, "20260101_000001", _A1)
    other = _write(tmp_path, "20260202_000001", _A1)
    assert delete_session("202601") is True
    assert not named.exists() and other.exists()


@pytest.mark.parametrize("name", ["", "?", "*", "[2]"])
def test_delete_treats_the_id_as_text_not_as_a_pattern(tmp_path, name):
    path = _write(tmp_path, "20260101_000001", _A1)
    assert delete_session(name) is False
    assert path.exists()


def test_a_file_that_is_not_utf8_is_skipped_and_can_be_deleted_by_name(tmp_path):
    good = _write(tmp_path, "20260101_000001", _A1)
    bad = good.with_name("20260102_000001.json")
    bad.write_bytes(b"\xff\xfe\x80")
    assert [s["session_id"] for s in list_sessions()] == [_A1]
    with pytest.raises(ValueError):
        load_session(session_id=bad.stem)
    assert delete_session(bad.stem) is True
    assert good.exists() and not bad.exists()


def test_sessions_delete_command_reports_an_ambiguous_prefix(tmp_path, monkeypatch):
    import io
    from types import SimpleNamespace

    from rich.console import Console

    from agentao.cli._globals import custom_theme
    from agentao.cli.commands import sessions as command

    files = [_write(tmp_path, "20260101_000001", _A1), _write(tmp_path, "20260102_000001", _A2)]
    out = io.StringIO()
    monkeypatch.setattr(command, "console", Console(file=out, width=200, theme=custom_theme))
    cli = SimpleNamespace(agent=SimpleNamespace(working_directory=tmp_path))
    command.handle_sessions_command(cli, "delete aaaaaaaa")
    assert "Not deleted" in out.getvalue() and _A2 in out.getvalue()
    assert all(p.exists() for p in files)


def test_sessions_delete_command_strips_control_characters_from_ids(tmp_path, monkeypatch):
    import io
    from types import SimpleNamespace

    from rich.console import Console

    from agentao.cli._globals import custom_theme
    from agentao.cli.commands import sessions as command

    _write(tmp_path, "20260101_000001", "aa\x1b]0;owned\x07-1")
    _write(tmp_path, "20260102_000001", "aa-2")
    out = io.StringIO()
    monkeypatch.setattr(command, "console", Console(file=out, width=200, theme=custom_theme))
    cli = SimpleNamespace(agent=SimpleNamespace(working_directory=tmp_path))
    command.handle_sessions_command(cli, "delete aa")
    assert "Not deleted" in out.getvalue()
    assert "\x1b" not in out.getvalue()


def test_delete_removes_the_other_files_when_one_cannot_be_deleted(tmp_path, monkeypatch):
    stuck = _write(tmp_path, "20260101_000001", _A1)
    other = _write(tmp_path, "20260102_000001", _A1)
    real_unlink = Path.unlink

    def unlink(self, *args, **kwargs):
        if self.name == stuck.name:
            raise PermissionError("locked")
        return real_unlink(self, *args, **kwargs)

    monkeypatch.setattr(Path, "unlink", unlink)
    with pytest.raises(PermissionError):
        delete_session(_A1)
    assert stuck.exists() and not other.exists()


@pytest.mark.parametrize("good, bad", [(1, 1), (0, 1), (2, 0)])
@pytest.mark.parametrize("key, deleted", [("1", True), ("n", False)])
def test_sessions_delete_all_asks_about_every_file_it_deletes(
    tmp_path, monkeypatch, good, bad, key, deleted,
):
    import io
    from types import SimpleNamespace

    from rich.console import Console

    from agentao.cli._globals import custom_theme
    from agentao.cli.commands import sessions as command

    files = [_write(tmp_path, f"2026010{i}_000001", f"{i}-id") for i in range(good + bad)]
    for path in files[good:]:
        path.write_bytes(b"\xff\xfe\x80")  # not in the session list, but deleted too
    out = io.StringIO()
    monkeypatch.setattr(command, "console", Console(file=out, width=200, theme=custom_theme))
    monkeypatch.setattr(command.readchar, "readkey", lambda: key)
    cli = SimpleNamespace(agent=SimpleNamespace(working_directory=tmp_path))
    command.handle_sessions_command(cli, "delete all")
    n = good + bad
    assert f"Delete all {n} saved session file(s)?" in out.getvalue()
    assert (f"Deleted {n} session file(s)." in out.getvalue()) is deleted
    assert [p.exists() for p in files] == [not deleted] * n


def test_load_nonexistent_raises_file_not_found():
    with pytest.raises(FileNotFoundError):
        load_session()


def _write_named(root, stem, sid):
    path = _write(root, stem, sid)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["messages"] = [{"role": "user", "content": stem}]
    path.write_text(json.dumps(data), encoding="utf-8")


def _loaded(session_id):
    return load_session(session_id=session_id)[0][0]["content"]


def test_load_by_a_full_stem_wins_over_a_longer_name(tmp_path):
    # Two saves in one clock tick: the second file gets the suffix ``_1``.
    # ``/sessions resume`` loads by stem, and got the other session's messages.
    _write_named(tmp_path, "20260101_000001", _A1)
    _write_named(tmp_path, "20260101_000001_1", _A2)
    assert _loaded("20260101_000001") == "20260101_000001"
    assert _loaded("20260101_000001_1") == "20260101_000001_1"


def test_load_by_a_full_id_wins_over_a_longer_id(tmp_path):
    # A host picks its own ids, so one can be the start of another.
    _write_named(tmp_path, "20260101_000001", "chat-1")
    _write_named(tmp_path, "20260102_000001", "chat-1")
    _write_named(tmp_path, "20260103_000001", "chat-10")
    assert _loaded("chat-1") == "20260102_000001"   # the newest save of that id
    assert _loaded("chat-10") == "20260103_000001"
    assert _loaded("chat") == "20260103_000001"     # a prefix still takes the newest


def test_load_with_bad_id_raises_file_not_found():
    save_session(_MESSAGES, _MODEL, [])
    with pytest.raises(FileNotFoundError):
        load_session(session_id="no_such_id")


class TestTheFilenameIsNotAUniquenessGuarantee:
    """Two saves in one clock tick used to leave one session on disk.

    The file is named from ``datetime.now()`` down to microseconds, and nothing
    checked whether that name was taken. Windows reports the clock far more coarsely
    than six digits suggest, so two saves in quick succession collided and the second
    silently destroyed the first — a session still resumable by id simply gone. POSIX
    makes the same race narrow rather than impossible.

    The clock is frozen rather than raced, so the assertion states the property on
    every platform instead of depending on one platform's granularity.
    """

    def _freeze_clock(self, monkeypatch, tmp_path):
        from agentao.embedding import sessions as sessions_mod

        fixed = datetime.datetime(2026, 9, 5, 12, 0, 0, 123456).astimezone()

        class _FrozenDatetime(datetime.datetime):
            @classmethod
            def now(cls, tz=None):
                return fixed

        monkeypatch.setattr(sessions_mod, "datetime", _FrozenDatetime)

    def test_two_saves_in_one_tick_both_survive(self, monkeypatch, tmp_path):
        self._freeze_clock(monkeypatch, tmp_path)

        first, _ = save_session(messages=[{"role": "user", "content": "alpha"}],
                                model="m", session_id="sess_alpha")
        second, _ = save_session(messages=[{"role": "user", "content": "beta"}],
                                 model="m", session_id="sess_beta")

        assert first != second
        assert first.exists() and second.exists()

    def test_the_older_session_is_still_resolvable_by_id(self, monkeypatch, tmp_path):
        self._freeze_clock(monkeypatch, tmp_path)

        save_session(messages=[{"role": "user", "content": "alpha"}],
                     model="m", session_id="sess_alpha")
        save_session(messages=[{"role": "user", "content": "beta"}],
                     model="m", session_id="sess_beta")

        messages, _model, _skills = load_session(session_id="sess_alpha")
        assert messages == [{"role": "user", "content": "alpha"}]
