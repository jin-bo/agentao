"""``/help``, completion, and how a saved session is found and chosen."""

import io
import json
from types import SimpleNamespace

import pytest
from prompt_toolkit.document import Document
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from rich.console import Console

from agentao.cli import session_picker, ui
from agentao.cli._utils import _SLASH_COMMANDS, _SlashCompleter
from agentao.cli.commands import export as export_cmd
from agentao.cli.commands import sessions as sessions_cmd
from agentao.cli.commands import skills as skills_cmd
from agentao.cli.commands._session_match import NoUniqueSession, match_session, short_ids
from agentao.cli.help_text import CLI_HELP_TEXT, COMMAND_SUMMARIES, HELP_SUMMARY, command_help
from agentao.cli.input_loop import _EXIT_COMMANDS, _build_command_table
from agentao.cli.list_picker import build_list_picker_app
from agentao.cli.session_picker import SessionPickerModel
from agentao.embedding.sessions import list_sessions


def console(monkeypatch, *modules, width=80):
    buf = io.StringIO()
    for module in modules:
        monkeypatch.setattr(module, "console", Console(file=buf, width=width))
    return buf


# ── /help ────────────────────────────────────────────────────────────────────


def test_the_summary_fits_one_screen_and_names_every_command(monkeypatch):
    buf = console(monkeypatch, ui)
    ui.print_help(None)
    out = buf.getvalue().strip("\n").splitlines()
    assert len(out) <= 16 and max(map(len, out)) <= 80
    commands = (set(_build_command_table()) | _EXIT_COMMANDS) - {
        "plugin", "clear", "agents", "quit"}  # other names of a command that is shown
    assert [c for c in commands if f"/{c}" not in HELP_SUMMARY] == []


@pytest.mark.parametrize("topic, has, has_not", [
    ("mcp", "/mcp login", "/acp"),
    ("/MCP login", "/mcp logout", "/acp"),
    ("trust", "/trust revoke", "/permission"),     # two entries
    ("plugins", "/plugins hooks", "/trust"),
    ("plugin", "List plugins found", "/trust"),     # the alias
    ("clear", "/new", "/status"),                  # the second name of an entry
    ("agent", "/agent bg", "`/todos`"),
])
def test_help_explains_one_command(topic, has, has_not):
    text = command_help(topic)
    assert has in text and has_not not in text
    assert all(line.startswith(("- ", "  ")) for line in text.splitlines())


def test_every_command_has_help_and_a_summary():
    top = {c for c in _SLASH_COMMANDS if " " not in c}
    assert top == set(COMMAND_SUMMARIES)
    assert [c for c in top if not command_help(c)] == []


def test_help_all_and_an_unknown_command(monkeypatch):
    buf = console(monkeypatch, ui)
    ui.print_help(None, "all")
    assert "Available Tools" in buf.getvalue() and "Available Tools" in CLI_HELP_TEXT
    for topic in ("nope", "[/x]", "/"):
        ui.print_help(None, topic)
        assert f"No command '{topic}'" in buf.getvalue()


# ── completion ───────────────────────────────────────────────────────────────


def complete(text, cursor=None, **values):
    doc = Document(text, len(text) if cursor is None else cursor)
    completer = _SlashCompleter({k.replace("_", " "): v for k, v in values.items()})
    return list(completer.get_completions(doc, None))


def test_commands_have_a_description():
    (one,) = [c for c in complete("/expo") if c.text]
    assert one.display_meta_text == "Save the conversation as Markdown"
    offered = {c.text.strip() for c in complete("/mcp ")}
    assert {"/mcp login", "/mcp logout", "/mcp resources"} <= offered


MODELS = {"/model": lambda: [("gpt-a", "one"), ("gpt-b", ""), ("bad name", ""), ("x\x1b[2J", "")]}


def test_values_complete_and_the_draft_after_the_cursor_stays():
    assert [c.text for c in complete("/model gp", **MODELS)] == ["gpt-a", "gpt-b"]
    assert [c.text for c in complete("/model ", **MODELS) if c.text] == ["gpt-a", "gpt-b"]
    for text, want in (("/model gpplease", "gpt-a "), ("/model gp please", "gpt-a")):
        first = complete(text, cursor=len("/model gp"), **MODELS)[0]
        assert (first.text, first.start_position) == (want, -2)
    assert complete("/model gpt-a more", **MODELS) == []


def test_values_that_cannot_be_read_offer_nothing():
    def broken():
        raise OSError("no folder")
    assert [c.text for c in complete("/model ", **{"/model": broken}) if c.text] == []


# ── matching ─────────────────────────────────────────────────────────────────


def entry(stem, sid=None):
    return {"id": stem, "session_id": sid}


#: Newest first, as ``list_sessions`` returns them.
SAVED = [
    entry("20270103", "abc-2"), entry("20270102", "abc"), entry("20270101", "abc-2"),
    entry("20261231"), entry("20261230", 7),
]


@pytest.mark.parametrize("query, stem", [
    ("abc", "20270102"),         # a full id, though it is also a prefix
    ("abc-2", "20270103"),       # the newest file of the session
    ("20270101", "20270101"),    # a full file name, though a newer one exists
    ("abc-", "20270103"),
    ("20261231", "20261231"),
    ("2026123", None), ("ab", None), ("zzz", None),
])
def test_match_session(query, stem):
    if stem is None:
        with pytest.raises(NoUniqueSession):
            match_session(SAVED, query)
    else:
        assert match_session(SAVED, query)["id"] == stem


def test_the_candidates_can_be_told_apart():
    assert short_ids(["aaaabbbb-1", "aaaabbbb-2"]) == ["aaaabbbb-1", "aaaabbbb-2"]
    assert short_ids(["aaaabbbbcccc", "ddddeeeeffff"]) == ["aaaabbbb", "ddddeeee"]
    assert short_ids([]) == []


# ── the commands ─────────────────────────────────────────────────────────────


@pytest.fixture
def root(tmp_path):
    """Two files of one session, then one of another."""
    folder = tmp_path / ".agentao" / "sessions"
    folder.mkdir(parents=True)
    for stem, sid, text in (
        ("20270101_000000_000000", "abcd-1", "older text"),
        ("20270102_000000_000000", "abcd-1", "newer text"),
        ("20270103_000000_000000", "abcd-2", "other text"),
    ):
        (folder / f"{stem}.json").write_text(json.dumps({
            "session_id": sid, "title": text, "model": "m", "active_skills": [],
            "messages": [{"role": "user", "content": text}]}), encoding="utf-8")
    return tmp_path


@pytest.fixture
def cli(root):
    return SimpleNamespace(
        agent=SimpleNamespace(working_directory=root, messages=[]), current_session_id="abcd-2")


def test_export_reads_the_file_that_was_named(cli, root, monkeypatch):
    console(monkeypatch, export_cmd)
    export_cmd.handle_export_command(cli, "old.md --session 20270101_000000_000000")
    assert "older text" in (root / "old.md").read_text(encoding="utf-8")
    export_cmd.handle_export_command(cli, "new.md --session abcd-1")
    assert "newer text" in (root / "new.md").read_text(encoding="utf-8")


@pytest.mark.parametrize("at_launch", [False, True])
def test_an_ambiguous_resume_changes_nothing(cli, monkeypatch, at_launch):
    buf = console(monkeypatch, sessions_cmd)
    sessions_cmd.resume_session(cli, "abcd", at_launch=at_launch)
    assert "matches 2 sessions (abcd-2, abcd-1)" in buf.getvalue()
    assert cli.agent.messages == [] and cli.current_session_id == "abcd-2"


def test_session_choices_are_read_again_only_after_a_change(cli, root, monkeypatch):
    reads = []
    monkeypatch.setattr("agentao.embedding.sessions.list_sessions",
                        lambda **kw: reads.append(1) or list_sessions(**kw))
    want = [("abcd-2", "other text"), ("abcd-1", "newer text")]
    assert sessions_cmd.session_choices(cli) == sessions_cmd.session_choices(cli) == want
    assert len(reads) == 1
    (root / ".agentao/sessions/20270103_000000_000000.json").unlink()
    assert sessions_cmd.session_choices(cli) == want[1:]


def test_a_file_without_an_id_is_offered_by_its_whole_name(cli, root):
    """A date alone would also match the file names of other sessions."""
    for stem, sid in (("20270103_120000_000000", None), ("20270104_000000_000000", 7)):
        (root / f".agentao/sessions/{stem}.json").write_text(json.dumps({
            "session_id": sid, "title": "old", "messages": []}), encoding="utf-8")
    sessions = list_sessions(project_root=root)
    offered = [value for value, _ in sessions_cmd.session_choices(cli)]
    assert offered[:2] == ["20270104_000000_000000", "20270103_120000_000000"]
    assert [match_session(sessions, value)["title"] for value in offered] == [
        "old", "old", "other text", "newer text"]
    with pytest.raises(NoUniqueSession, match="20270103_120000_000000"):
        match_session(sessions, "20270103")


@pytest.mark.parametrize("sid", [7, None])
def test_resuming_a_file_without_a_usable_id_gives_it_one(cli, root, monkeypatch, sid):
    from unittest.mock import MagicMock
    buf = console(monkeypatch, sessions_cmd)
    (root / ".agentao/sessions/20270104_000000_000000.json").write_text(json.dumps({
        "session_id": sid, "title": "old", "active_skills": [],
        "messages": [{"role": "user", "content": "hi"}]}), encoding="utf-8")
    agent = MagicMock(working_directory=root, messages=[], bg_store=None)
    agent.get_current_model.return_value = "m"
    cli.agent = agent
    sessions_cmd.resume_session(cli, "20270104", at_launch=True)
    assert "Resuming session" in buf.getvalue()
    assert isinstance(cli.current_session_id, str) and len(cli.current_session_id) == 36


def test_the_picker_resumes_the_file_that_was_chosen(cli, root, monkeypatch):
    """ACP saves a file without an id under its name, which is then also an id."""
    from unittest.mock import MagicMock
    console(monkeypatch, sessions_cmd)
    old = "20260101_000000_000000"
    for stem, sid, text in ((old, None, "old"), ("20270104_000000_000000", old, "new")):
        (root / f".agentao/sessions/{stem}.json").write_text(json.dumps({
            "session_id": sid, "title": text, "model": "m", "active_skills": [],
            "messages": [{"role": "user", "content": text}]}), encoding="utf-8")
    cli.agent = MagicMock(working_directory=root, messages=[], bg_store=None)
    cli.agent.get_current_model.return_value = "m"
    monkeypatch.setattr(skills_cmd, "_interactive_terminal", lambda: True)
    monkeypatch.setattr(session_picker, "pick_session", lambda sessions, current: sessions[-1])
    monkeypatch.setattr("agentao.cli.commands.trust.confirm_session_switch", lambda cli: True)
    sessions_cmd.handle_sessions_command(cli, "")
    assert cli.agent.messages[0]["content"] == "old"


def test_choosing_the_session_in_progress_does_not_load_it_again(cli, root, monkeypatch):
    buf = console(monkeypatch, sessions_cmd)
    resumed = []
    live = root / ".agentao/sessions/20270103_000000_000000.json"
    cli._session_checkpoint = ("abcd-2", live, None)
    monkeypatch.setattr(skills_cmd, "_interactive_terminal", lambda: True)
    monkeypatch.setattr(session_picker, "pick_session", lambda sessions, current: sessions[0])
    monkeypatch.setattr(sessions_cmd, "resume_session", lambda cli, *, chosen: resumed.append(chosen))
    sessions_cmd.handle_sessions_command(cli, "")
    assert resumed == [] and "already in this session" in buf.getvalue()


def test_the_list_shows_ids_that_resume_accepts(cli, root, monkeypatch):
    for stem, sid in (("20270104_000000_000000", "session-one"),
                      ("20270105_000000_000000", "session-two"),
                      # Its first 8 characters are also those of a file name.
                      ("20270106_000000_000000", "20270101-report")):
        (root / f".agentao/sessions/{stem}.json").write_text(json.dumps({
            "session_id": sid, "title": sid, "messages": []}), encoding="utf-8")
    buf = console(monkeypatch, sessions_cmd)
    sessions_cmd.handle_sessions_command(cli, "list")
    lines = [line.strip() for line in buf.getvalue().splitlines()]
    ids = [line[2:] for line in lines if line.startswith("• ")]
    sessions = list_sessions(project_root=root)
    assert [match_session(sessions, i)["session_id"] for i in ids] == [
        s["session_id"] for s in sessions]


def test_clone_prints_the_source_id_as_text(cli, root, monkeypatch):
    buf = console(monkeypatch, sessions_cmd)
    (root / ".agentao/sessions/20270104_000000_000000.json").write_text(json.dumps({
        "session_id": "ab\x1b[2J", "model": "m", "active_skills": [],
        "messages": [{"role": "user", "content": "hi"}]}), encoding="utf-8")
    sessions_cmd.handle_sessions_command(cli, "clone 20270104_000000_000000")
    assert "Copied session ab[2J" in buf.getvalue() and "\x1b" not in buf.getvalue()


@pytest.mark.parametrize("command", ["list", "resume 20270104_000000_000000"])
@pytest.mark.parametrize("sid", ["ab\x1b[2J", 7])
def test_text_from_a_session_file_is_printed_as_text(cli, root, monkeypatch, command, sid):
    from unittest.mock import MagicMock
    buf = console(monkeypatch, sessions_cmd, width=200)
    (root / ".agentao/sessions/20270104_000000_000000.json").write_text(json.dumps({
        "session_id": sid, "title": "t", "model": "[/x]\x1b]0;pwn\x07", "timestamp": "[/t]\x1b[2J",
        "active_skills": ["[/s]\x1b[2J", 3], "messages": [{"role": "user", "content": "hi"}],
    }), encoding="utf-8")
    cli.agent = MagicMock(working_directory=root, messages=[], bg_store=None)
    cli.agent.get_current_model.return_value = "m"
    monkeypatch.setattr("agentao.embedding.sessions.restore_agent_skills",
                        lambda *a, **kw: ([], ["[/s]\x1b[2J"]))
    monkeypatch.setattr("agentao.cli.commands.trust.confirm_session_switch", lambda cli: True)
    sessions_cmd.handle_sessions_command(cli, command)
    out = buf.getvalue()
    assert "\x1b" not in out and "\x07" not in out
    assert "[/x]" in out and "[/s]" in out


# ── the picker ───────────────────────────────────────────────────────────────


def press(model, keys):
    with create_pipe_input() as inp:
        inp.send_text(keys)
        build_list_picker_app(model, input=inp, output=DummyOutput()).run()
    return model.chosen and model.chosen["title"]


@pytest.mark.parametrize("keys, chosen", [
    ("\r", "other text"),
    ("\x1b[B\r", "newer text"),
    ("older\r", "older text"),
    ("newer text\r", "newer text"),      # a space is part of the search
    ("20270101\r", "older text"),
    ("nothing\r\x03", None),             # no row: Enter does nothing
    ("\x03", None),
])
def test_choosing_a_session(root, keys, chosen):
    assert press(SessionPickerModel(list_sessions(project_root=root)), keys) == chosen


def test_a_short_terminal_scrolls_to_the_current_row():
    from prompt_toolkit.data_structures import Size

    class Short(DummyOutput):
        def get_size(self):
            return Size(rows=8, columns=80)

    model = SessionPickerModel([
        {"id": f"f{i}", "session_id": f"sess-{i}", "title": "t"} for i in range(10)])
    shown = []
    with create_pipe_input() as inp:
        app = build_list_picker_app(model, input=inp, output=Short())

        def after_render(app):
            screen = app.renderer.last_rendered_screen
            if screen is None:  # the last render erases the list
                return
            shown.append("\n".join(
                "".join(screen.data_buffer[y][x].char for x in range(20))
                for y in range(screen.height)))
            if "› sess-9" in shown[-1] or len(shown) > 20:
                app.exit()
            else:
                inp.send_text("\x1b[B")

        app.after_render += after_render
        app.run()
    assert "› sess-9" in shown[-1]


def test_the_rows_are_one_clean_line_each(root):
    sessions = list_sessions(project_root=root)
    sessions[0]["title"] = "a\nb\x1b[2J"
    model = SessionPickerModel(sessions, current="abcd-2")
    text = "".join(part for _, part in model.fragments())
    assert "› abcd-2  a b[2J (current)" in text and "\x1b" not in text
    assert text.count("\n") == 2 + len(sessions)


@pytest.mark.parametrize("args, terminal, opened", [
    ("", True, True), ("", False, False), ("list", True, False),
])
def test_sessions_opens_the_picker_only_bare_and_on_a_terminal(
    cli, monkeypatch, args, terminal, opened,
):
    buf = console(monkeypatch, sessions_cmd)
    resumed = []
    monkeypatch.setattr(skills_cmd, "_interactive_terminal", lambda: terminal)
    monkeypatch.setattr(session_picker, "pick_session", lambda sessions, current: sessions[2])
    monkeypatch.setattr(sessions_cmd, "resume_session", lambda cli, *, chosen: resumed.append(chosen["id"]))
    sessions_cmd.handle_sessions_command(cli, args)
    assert resumed == (["20270101_000000_000000"] if opened else [])
    assert ("Saved Sessions (3)" in buf.getvalue()) is not opened
