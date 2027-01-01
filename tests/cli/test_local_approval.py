"""The tool confirmation: what ``replace`` shows, and the second key for full access."""

import io
from types import SimpleNamespace

import pytest
from rich.console import Console

from agentao.cli import transport
from agentao.cli.display import _diff_rows, _diff_stats, _render_replace_diff
from agentao.permissions import PermissionEngine, PermissionMode

ESC = "\x1b"


@pytest.fixture
def screen(monkeypatch):
    buf = io.StringIO()
    monkeypatch.setattr(transport, "console", Console(file=buf, width=100))
    return buf


@pytest.fixture
def cli(monkeypatch, tmp_path):
    from agentao.runtime import permission_mode

    engine = PermissionEngine(project_root=tmp_path)
    monkeypatch.setattr(
        permission_mode, "apply_permission_mode",
        lambda agent, mode, cause: (causes.append(cause), engine.set_mode(mode)),
    )
    causes = []
    return SimpleNamespace(
        agent=None, permission_engine=engine, current_status=None, causes=causes,
        allow_all_tools=False, readonly_mode=False, _pre_grant_mode=None,
        current_mode=PermissionMode.WORKSPACE_WRITE,
    )


def confirm(cli, monkeypatch, *keys, tool="write_file", args=None):
    left = list(keys)

    def read_key():
        key = left.pop(0)
        if isinstance(key, BaseException):
            raise key
        return key

    monkeypatch.setattr(transport, "read_key", read_key)
    answer = transport.confirm_tool_execution(cli, tool, "d", args or {"file_path": "x"})
    assert left == [], "every key was read"
    return answer


# ── the second key ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("key", ["y", "Y"])
def test_y_allows_the_call_and_grants_full_access(cli, screen, monkeypatch, key):
    assert confirm(cli, monkeypatch, "2", key) is True
    assert cli.permission_engine.active_mode is PermissionMode.FULL_ACCESS
    assert cli.allow_all_tools is True and cli.causes == ["cli-allow-all"]
    assert cli._pre_grant_mode is PermissionMode.WORKSPACE_WRITE


@pytest.mark.parametrize("keys, answer, menus", [
    (["2", ESC], False, 1),
    (["2", KeyboardInterrupt()], False, 1),
    (["2", OSError("no terminal")], False, 1),
    # Any other key is not an answer: the menu comes back.
    (["2", "2", "3"], False, 2),
    (["2", "n", "1"], True, 2),
    (["2", "1", "1"], True, 2),
    (["2", "3", "2", ESC], False, 2),
])
def test_nothing_else_grants_it(cli, screen, monkeypatch, keys, answer, menus):
    assert confirm(cli, monkeypatch, *keys) is answer
    assert cli.permission_engine.active_mode is PermissionMode.WORKSPACE_WRITE
    assert cli.allow_all_tools is False and cli.causes == []
    assert cli._pre_grant_mode is None
    assert screen.getvalue().count("Choose an option:") == menus


def test_the_question_names_the_mode_to_go_back_to(cli, screen, monkeypatch):
    cli.current_mode = PermissionMode.READ_ONLY
    confirm(cli, monkeypatch, "2", ESC)
    assert "End it with /mode read-only." in screen.getvalue()
    assert "Mandatory checks still apply" in screen.getvalue()


# ── replace as a diff ────────────────────────────────────────────────────────


def proposed(cli, screen, monkeypatch, old, new, *, tool="replace", **more):
    confirm(cli, monkeypatch, "3", tool=tool,
            args={"file_path": "a.py", "old_text": old, "new_text": new, **more})
    return screen.getvalue()


def test_replace_shows_every_line_and_the_other_arguments(cli, screen, monkeypatch):
    same = "".join(f"line{n}\n" for n in range(30))
    out = proposed(cli, screen, monkeypatch, same + "was\n", same + "now\n")
    assert all(f"   line{n}\n" in out for n in range(30))
    assert "  -was\n" in out and "  +now\n" in out
    assert "file_path: a.py" in out and "(first match)" in out
    assert "old_text" not in out and "@@" not in out


def test_replace_says_when_it_changes_every_match(cli, screen, monkeypatch):
    out = proposed(cli, screen, monkeypatch, "a", "b", tool="[coder] replace", replace_all=True)
    assert "(all matches)" in out and "replace_all: True" in out and "  -a\n" in out


def test_an_empty_diff_shows_both_arguments(cli, screen, monkeypatch):
    out = proposed(cli, screen, monkeypatch, "same", "same")
    assert "old_text: same" in out and "new_text: same" in out


def test_markup_and_control_characters_in_a_diff_are_inert(cli, screen, monkeypatch):
    out = proposed(cli, screen, monkeypatch, "x[/b]\n", "y[red]\x1b[2J\n")
    assert "-x[/b]" in out and "+y[red][2J" in out and ESC not in out


def test_a_wrapped_line_does_not_look_like_another_diff_line(cli, screen, monkeypatch):
    out = proposed(cli, screen, monkeypatch, "", "run " + "x" * 92 + " -rf /data\n" + "y" * 200)
    rows = out.split("(first match):\n")[1].split("  • file_path")[0].splitlines()
    assert [row[:3] for row in rows] == ["  +", "  ↪", "  +", "  ↪", "  ↪"]
    assert rows[1] == "  ↪-rf /data"
    assert sum(row.count("y") for row in rows) == 200


def test_a_row_of_wide_emoji_is_not_wrapped_by_rich(cli, screen, monkeypatch):
    out = proposed(cli, screen, monkeypatch, "", "\u2764\ufe0f" * 60 + " x -rf /data")
    rows = out.split("(first match):\n")[1].split("  • file_path")[0].splitlines()
    assert {row[:3] for row in rows} == {"  +", "  ↪"}


def test_spaces_where_a_long_line_is_cut_are_kept(cli, screen, monkeypatch):
    out = proposed(cli, screen, monkeypatch, "a" + " " * 120 + "b", "a" + " " * 130 + "b")
    rows = [row[3:] for row in out.splitlines() if row[:3] in ("  -", "  +", "  ↪")]
    assert [len(row) for row in rows] == [97, 25, 97, 35]


def test_a_tab_and_eight_spaces_do_not_look_equal(cli, screen, monkeypatch):
    out = proposed(cli, screen, monkeypatch, "\tx\n", " " * 8 + "x\n")
    assert "  -" + " " * 5 + "x\n" in out and "  +" + " " * 8 + "x\n" in out


def test_hidden_characters_in_a_diff_are_reported(cli, screen, monkeypatch):
    out = proposed(cli, screen, monkeypatch, 'ok = "user"\n', 'ok = "user\u202e\x00"\n')
    assert '  +ok = "user"\n  \\ 2 hidden control character(s) in the line above\n' in out
    assert out.count("hidden control") == 1


def test_arguments_that_are_not_text_are_listed(cli, screen, monkeypatch):
    out = proposed(cli, screen, monkeypatch, None, "b")
    assert "old_text: None" in out and "new_text: b" in out


# ── diff rows ────────────────────────────────────────────────────────────────


def test_changed_lines_that_look_like_headers_are_counted_and_coloured():
    old, new = "a\n-- old\n", "a\n++ new\n"
    assert _diff_stats(old, new) == (1, 1)
    assert _diff_rows(old, new, name="f")[:2] == [("header", "--- a/f"), ("header", "+++ b/f")]
    assert _diff_rows(old, new)[-2:] == [("del", "--- old"), ("add", "+++ new")]
    buf = io.StringIO()
    _render_replace_diff(
        Console(file=buf, force_terminal=True, color_system="standard"), "f", old, new)
    assert "\x1b[31m--- old" in buf.getvalue() and "\x1b[32m+++ new" in buf.getvalue()


@pytest.mark.parametrize("old, new, rows", [
    ("a", "a\n", [("del", "-a"), ("note", "\\ No newline at the end"), ("add", "+a")]),
    ("a\r\n", "a\n", [("del", "-a␍"), ("add", "+a")]),
    # The whole text uses CRLF: nothing to point out.
    ("a\r\n", "b\r\n", [("del", "-a"), ("add", "+b")]),
    ("a", "b", [("del", "-a"), ("add", "+b")]),
    # Neither text ends its last line: that is not a change of the line.
    ("a", "a\nb", [("context", " a"), ("add", "+b")]),
    ("a", "a\r\nb", [("context", " a"), ("add", "+b")]),
    ("a\nb", "b", [("del", "-a"), ("context", " b")]),
    # A CR that is not part of a line ending is never dropped.
    ("# a", "# a\rb", [("del", "-# a"), ("add", "+# a␍b")]),
    ("a\rb\r\n", "ab\r\n", [("del", "-a␍b"), ("add", "+ab")]),
    ("a\x0cb\n", "a\x0cc\n", [("del", "-a\x0cb"), ("add", "+a\x0cc")]),
])
def test_a_difference_in_line_endings_is_visible(old, new, rows):
    assert _diff_rows(old, new)[3:] == rows
