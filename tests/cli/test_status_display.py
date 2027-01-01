"""What the prompt, the toolbar, ``/mode`` and the iteration menu show."""

import io
from functools import partial
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from rich.console import Console

from agentao.cli import transport
from agentao.cli.commands import handle_mode_command, handle_plan_command
from agentao.cli.commands import permission as permission_cmd
from agentao.cli.commands.context import handle_context_command
from agentao.cli.commands.provider import handle_model_command, handle_provider_command
from agentao.cli.input_loop import get_status_toolbar, get_user_input
from agentao.cli.session import on_session_start, refresh_ctx_pct
from agentao.embedding import build_from_environment
from agentao.permissions import PermissionMode


@pytest.fixture
def cli(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    with patch("agentao.cli.app.load_env_files"), \
            patch("agentao.cli.subcommands._load_and_register_plugins"):
        from agentao.cli import AgentaoCLI
        cli = AgentaoCLI(agent_factory=partial(
            build_from_environment, working_directory=tmp_path / "proj"))
    yield cli
    cli.agent.close()


def bar(cli) -> str:
    return get_status_toolbar(cli).value


# ── context usage ────────────────────────────────────────────────────────────


@pytest.fixture
def history(cli):
    """A history that fills about 60% of a small window."""
    cm = cli.agent.context_manager
    cli.agent.messages.append({"role": "user", "content": "word " * 6000})
    used = cm.get_usage_stats(cli.agent.messages)["estimated_tokens"]
    cm.max_tokens = int(used / 0.6)
    cli._cached_ctx_pct = 0.0
    return cm


@pytest.mark.parametrize("source", ["startup", "clear", "resume"])
def test_a_session_start_measures_the_history(cli, history, source):
    on_session_start(cli, source=source)
    assert cli._cached_ctx_pct == pytest.approx(60, abs=1)
    assert "ctx 60%" in bar(cli)


def test_a_new_limit_changes_the_percentage(cli, history):
    handle_context_command(cli, f"limit {history.max_tokens * 2}")
    assert cli._cached_ctx_pct == pytest.approx(30, abs=1)


def test_a_model_or_provider_switch_measures_again(cli, history, monkeypatch):
    def usage():  # not 60: another model can count tokens in another way
        return history.get_usage_stats(cli.agent.messages)["usage_percent"]

    handle_model_command(cli, "other-model")
    assert cli._cached_ctx_pct == usage() > 50
    cli._cached_ctx_pct = 0.0
    for name, value in (("API_KEY", "k"), ("BASE_URL", "https://x.test/v1"), ("MODEL", "m")):
        monkeypatch.setenv(f"OTHER_{name}", value)
    handle_provider_command(cli, "other")
    assert cli._cached_ctx_pct == usage() > 50


def test_an_estimate_that_fails_shows_no_number(cli):
    cli._cached_ctx_pct = 42.0
    with patch.object(cli.agent.context_manager, "get_usage_stats", side_effect=RuntimeError):
        refresh_ctx_pct(cli)
    assert cli._cached_ctx_pct is None
    assert "ctx —" in bar(cli)


@pytest.mark.parametrize("pct, colour", [
    (54.9, 37), (55.1, 93), (79.9, 93), (80.1, 91),
])
def test_the_colours_change_at_the_compaction_thresholds(cli, pct, colour):
    cli._cached_ctx_pct = pct
    assert f"\x1b[{colour}mctx" in bar(cli)


# ── thinking level ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("wire, body, shown", [
    ("openai-completions", {"reasoning_effort": "high"}, True),
    ("anthropic-messages", {"output_config": {"effort": "high"}}, True),
    ("openai-responses", {"reasoning": {"effort": "high"}}, True),
    # Another wire's field is not this wire's level.
    ("anthropic-messages", {"reasoning_effort": "high"}, False),
    ("openai-completions", None, False),
])
def test_the_thinking_level_is_the_one_this_wire_sends(cli, wire, body, shown):
    llm = SimpleNamespace(api_format=wire, extra_body=body)
    with patch.object(cli.agent, "llm", llm):
        assert ("(high)" in bar(cli)) is shown


# ── permission mode ──────────────────────────────────────────────────────────


@pytest.fixture
def mode_output(monkeypatch):
    buf = io.StringIO()
    monkeypatch.setattr(permission_cmd, "console", Console(file=buf, width=120))
    return buf


def test_a_mode_that_the_host_set_is_shown_everywhere(cli, mode_output):
    cli.agent.set_permission_mode(PermissionMode.READ_ONLY, cause="host")
    assert cli.current_mode is PermissionMode.WORKSPACE_WRITE

    handle_mode_command(cli, "")
    assert "Permission mode: read-only" in mode_output.getvalue()
    assert "read-only" in bar(cli)
    with patch.object(cli, "_prompt_session") as session:
        get_user_input(cli)
    assert "[read-only]" in session.prompt.call_args.args[0].value


def test_mode_says_plan_and_what_leaving_it_restores(cli, mode_output):
    cli._apply_mode(PermissionMode.READ_ONLY)
    handle_plan_command(cli, "")
    handle_mode_command(cli, "")
    assert "Permission mode: plan" in mode_output.getvalue()
    assert "restores read-only" in mode_output.getvalue()


# ── iteration menu ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("pending", [[], [{"name": "glob", "args": "{}"}]])
def test_the_iteration_menu_is_english_and_names_the_limit(monkeypatch, pending):
    buf = io.StringIO()
    monkeypatch.setattr(transport, "console", Console(file=buf, width=120))
    monkeypatch.setattr(transport, "read_key", lambda: "1")
    cli = SimpleNamespace(current_status=None)
    assert transport.on_max_iterations(cli, 7, pending) == {"action": "continue"}
    out = buf.getvalue()
    assert "Continue for up to 7 more iterations" in out and "100" not in out
    assert not any("\u4e00" <= ch <= "\u9fff" for ch in out)


def test_an_empty_instruction_means_continue(monkeypatch):
    console = Console(file=io.StringIO())
    monkeypatch.setattr(console, "input", lambda *a, **k: "  ")
    monkeypatch.setattr(transport, "console", console)
    monkeypatch.setattr(transport, "read_key", lambda: "3")
    assert transport.on_max_iterations(SimpleNamespace(current_status=None), 7, []) == {
        "action": "new_instruction", "message": "Continue"}
