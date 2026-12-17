"""T3 of the project trust gate: how the user decides (docs/design/project-trust-gate.md
§5.1, §5.2, §5.4, §5.5, §8). The record lives in the isolated home."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentao.trust import TrustRecord, decide, project_key

pytestmark = pytest.mark.usefixtures("isolated_cwd", "isolated_home", "isolated_skill_dirs")

SECRET = "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8"


def _project(tmp_path: Path, name: str = "project") -> Path:
    root = tmp_path / name
    (root / ".agentao").mkdir(parents=True)
    (root / ".git").mkdir()
    (root / ".agentao" / "mcp.json").write_text(json.dumps({"mcpServers": {
        "gh": {"command": "npx", "args": ["srv", "--token", SECRET], "env": {"API_TOKEN": "env-secret-value"}},
    }}), encoding="utf-8")
    skill = root / "skills" / "demo"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: demo\ndescription: d\n---\n", encoding="utf-8")
    (root / ".env").write_text("OPENAI_API_KEY=env-file-value\n", encoding="utf-8")
    return root


def _saved(root: Path):
    return TrustRecord().read(project_key(root))[0]


# -- the prompt ------------------------------------------------------------------


def _ask(*answers):
    it = iter(answers)

    def ask(_prompt):
        try:
            return next(it)
        except StopIteration:
            raise EOFError
    return ask


@pytest.mark.parametrize("answer, trusted, saved, source", [
    ("1", True, True, "record"),
    ("2", True, None, "override"),
    ("3", False, None, "record"),
    ("4", False, False, "record"),
])
def test_each_prompt_choice(tmp_path, answer, trusted, saved, source):
    from agentao.cli.trust_ui import prompt_for_trust

    root = _project(tmp_path)
    out: list = []
    decision = prompt_for_trust(decide(root), ask=_ask(answer), write=out.append)
    assert (decision.trusted, decision.source) == (trusted, source)
    assert _saved(root) is saved  # "this session only" and "Not now" write nothing
    text = "\n".join(out)
    assert "MCP servers" in text and "Skills" in text and ".env" in text  # gated since T4


def test_the_details_are_redacted_and_end_of_input_is_not_now(tmp_path):
    from agentao.cli.trust_ui import prompt_for_trust

    root = _project(tmp_path)
    out: list = []
    decision = prompt_for_trust(decide(root), ask=_ask("x", "d"), write=out.append)
    text = "\n".join(out)
    assert "gh: npx srv --token" in text and "API_TOKEN" in text and "demo" in text
    for secret in (SECRET, "env-secret-value", "env-file-value"):
        assert secret not in text
    assert not decision.trusted and _saved(root) is None


def test_the_cli_asks_before_the_factory_and_hands_it_the_answer(tmp_path, monkeypatch):
    from agentao.cli import app

    root = _project(tmp_path)
    monkeypatch.chdir(root / "skills")
    for stream in ("stdin", "stdout"):
        monkeypatch.setattr(f"sys.{stream}.isatty", lambda: True, raising=False)
    monkeypatch.setattr(app.console, "input", lambda _p: "2")
    decision = app._startup_trust_decision()
    assert decision.trusted and decision.source == "override"
    assert decision.project_root == root.resolve() and _saved(root) is None


def test_without_a_terminal_nothing_is_asked(tmp_path, monkeypatch):
    from agentao.cli import app

    root = _project(tmp_path)
    monkeypatch.chdir(root)
    monkeypatch.setattr(app.console, "input", lambda _p: pytest.fail("asked without a terminal"))
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    assert not app._startup_trust_decision().trusted


def test_the_banner_names_what_is_withheld(tmp_path):
    from agentao.cli.trust_ui import withheld_banner

    root = _project(tmp_path)
    line = withheld_banner(decide(root))
    assert "1 MCP servers" in line and "1 Skills" in line and "/trust" in line
    assert withheld_banner(decide(root, mode="trusted")) is None


# -- agentao trust ---------------------------------------------------------------


def test_agentao_trust_from_a_subdirectory(tmp_path):
    from agentao.cli.trust_ui import handle_trust_subcommand

    root = _project(tmp_path)
    out: list = []
    args = SimpleNamespace(trust_action="allow", path=str(root / "skills"))
    assert handle_trust_subcommand(args, write=out.append) == 0
    assert _saved(root) is True and "Trust:   trusted" in out
    args.trust_action = "revoke"
    assert handle_trust_subcommand(args, write=out.append) == 0
    assert _saved(root) is None
    args.trust_action = "status"
    out.clear()
    assert handle_trust_subcommand(args, write=out.append) == 0
    assert "Trust:   not decided" in out and "Withheld (not loaded):" in out


def test_agentao_trust_never_overwrites_a_damaged_record(tmp_path):
    from agentao.cli.trust_ui import handle_trust_subcommand

    root = _project(tmp_path)
    record = TrustRecord().path
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text("not json", encoding="utf-8")
    out: list = []
    assert handle_trust_subcommand(SimpleNamespace(trust_action="allow", path=str(root)),
                                   write=out.append) == 1
    assert record.read_text(encoding="utf-8") == "not json"


def test_the_parser_routes_agentao_trust():
    from agentao.cli._light import _build_parser

    args, extras = _build_parser().parse_known_args(["trust", "revoke", "/x"])
    assert (args.subcommand, args.trust_action, args.path, extras) == ("trust", "revoke", "/x", [])


# -- T3.4: /trust, /context, doctor, /mcp verbose ---------------------------------


def _session(root: Path, decision=None):
    """A CLI as the start leaves it: a trusted start connected the project's
    MCP servers (the manager's ``clients``), an untrusted one did not."""
    decision = decision if decision is not None else decide(root)
    clients = {"gh": object()} if decision.trusted else {}
    return SimpleNamespace(
        _project_trust_at_start=decision,
        agent=SimpleNamespace(project_trust=decision, working_directory=root,
                              mcp_manager=SimpleNamespace(clients=clients, server_configs=dict(clients),
                                                          project_servers=frozenset(clients))),
    )


def test_slash_trust_allow_and_revoke_change_the_record_not_the_session(tmp_path, capsys):
    from agentao.cli.commands.trust import handle_trust_command

    root = _project(tmp_path)
    cli = _session(root)
    handle_trust_command(cli, "allow")
    out = capsys.readouterr().out
    # Started untrusted: the record now allows, MCP needs a restart, skills a reload.
    assert _saved(root) is True and "Saved:   trusted" in out
    assert "restart agentao to load" in out and "/skills reload loads them" in out
    handle_trust_command(cli, "revoke")
    assert _saved(root) is None
    handle_trust_command(cli, "bogus")
    assert "Usage: /trust" in capsys.readouterr().out


def test_slash_trust_revoke_says_what_keeps_running(tmp_path, capsys):
    from agentao.cli.commands.trust import handle_trust_command

    root = _project(tmp_path)
    TrustRecord().allow(root)
    handle_trust_command(_session(root), "revoke")
    out = " ".join(capsys.readouterr().out.split())
    assert "Saved: not decided" in out and "running until agentao exits" in out
    assert "/skills reload drops them" in out


def test_context_says_what_is_withheld(tmp_path):
    from agentao.cli.commands.context import _trust_line

    root = _project(tmp_path)
    line = _trust_line(_session(root))
    assert "withheld" in line and "/trust" in line
    assert "withheld" not in _trust_line(_session(root, decide(root, mode="trusted")))


def test_doctor_reports_the_trust_state_and_never_writes_the_record(tmp_path):
    from agentao.cli.diagnostics.collectors import _collect_mcp, _collect_trust
    from agentao.cli.diagnostics.models import DiagnosticReport

    root = _project(tmp_path)
    report = DiagnosticReport()
    _collect_trust(root, report)
    _collect_mcp(root, report)
    trust = report.sections["trust"]
    assert trust["state"] == "not decided" and trust["counts"]["MCP servers"] == 1
    assert report.sections["mcp"]["project_trusted"] is False
    assert any(f.area == "trust" and f.level == "warning" for f in report.findings)
    assert report.ok and not TrustRecord().path.exists()


def test_mcp_verbose_names_withheld_servers_and_never_reads_their_args(tmp_path):
    from agentao.cli.commands.mcp_verbose import _raw_entries, _withheld_line

    root = _project(tmp_path)
    cli = _session(root)
    assert "gh" in _withheld_line(cli)
    assert "gh" not in _raw_entries(cli)
    trusted = _session(root, decide(root, mode="trusted"))
    assert _withheld_line(trusted) is None and "gh" in _raw_entries(trusted)


# -- T3.5: --trust-project ----------------------------------------------------------


def _run_args(**kw):
    import argparse

    base = dict(spec_path=None, prompt="hi", output_format="json", model=None, base_url=None,
                permission_mode=None, interaction_policy=None, max_iterations=None, skills=None,
                replay=None, trust_project=False)
    base.update(kw)
    return argparse.Namespace(**base)


@pytest.mark.parametrize("flag, expected", [(False, (False, "record")), (True, (True, "override"))])
def test_agentao_run_asks_the_record_unless_trust_project(tmp_path, monkeypatch, flag, expected):
    """The run decides once and hands the factory that decision (T4a)."""
    from agentao.cli import run

    seen = {}

    def build(**kwargs):
        seen.update(kwargs)
        raise RuntimeError("stop before the turn")

    monkeypatch.setattr("agentao.embedding.build_from_environment", build)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.chdir(_project(tmp_path))
    run._execute_with_args(_run_args(trust_project=flag))
    decision = seen["project_trust"]
    assert (decision.trusted, decision.source) == expected


def test_a_spec_cannot_grant_trust():
    from agentao.cli.run_models import RunSpec

    assert "trust_project" not in RunSpec.model_fields
    assert "project_trust" not in RunSpec.model_fields


def test_agentao_run_reports_withheld_names_on_stderr_and_in_json(tmp_path, capsys):
    from agentao.cli.run import _report_withheld, _withheld

    root = _project(tmp_path)
    agent = SimpleNamespace(project_trust=decide(root))
    warnings: list = []
    _report_withheld(agent, warnings)
    assert _withheld(agent) == {"mcp_servers": ["gh"], "skills": ["demo"], "env": [".env"]}
    err = capsys.readouterr().err
    assert "gh" in err and "demo" in err and "--trust-project" in err and SECRET not in err
    assert warnings and _withheld(SimpleNamespace(project_trust=decide(root, mode="trusted"))) == {}


def _acp_server(tmp_path, *roots):
    import io

    from agentao.acp.server import AcpServer

    return AcpServer(stdin=io.StringIO(), stdout=io.StringIO(), trusted_roots=roots)


def test_acp_trusts_only_the_roots_the_operator_named(tmp_path):
    from agentao.acp.session_new import default_agent_factory, session_project_trust

    root = _project(tmp_path)
    nested = root / "vendor" / "lib"
    (nested / ".git").mkdir(parents=True)
    other = _project(tmp_path, "other")
    server = _acp_server(tmp_path, str(root))

    sub = session_project_trust(server, root / "skills", default_agent_factory)
    assert sub.trusted and sub.source == "override" and sub.project_root == root.resolve()
    assert not session_project_trust(server, nested, default_agent_factory).trusted  # its own root
    assert not session_project_trust(server, other, default_agent_factory).trusted
    assert session_project_trust(server, root, lambda **kw: None) is None  # a host factory decides
    assert _saved(root) is None  # a grant is never saved


def test_acp_without_a_grant_follows_the_record(tmp_path):
    from agentao.acp.session_new import default_agent_factory, session_project_trust

    root = _project(tmp_path)
    server = _acp_server(tmp_path)
    assert not session_project_trust(server, root, default_agent_factory).trusted
    TrustRecord().allow(root)
    decision = session_project_trust(server, root, default_agent_factory)
    assert decision.trusted and decision.source == "record"


def test_trust_project_path_needs_acp_and_a_directory(tmp_path, monkeypatch, capsys):
    import agentao.cli as cli
    from agentao.cli.entrypoints import entrypoint

    monkeypatch.setattr("sys.argv", ["agentao", "--trust-project", str(tmp_path)])
    with pytest.raises(SystemExit) as exc:
        entrypoint()
    assert exc.value.code == 2 and "requires --acp" in capsys.readouterr().err

    seen = {}
    monkeypatch.setattr(cli, "run_acp_mode", lambda **kw: seen.update(kw))
    monkeypatch.setattr("sys.argv", ["agentao", "--acp", "--trust-project", str(tmp_path)])
    entrypoint()
    assert seen["trusted_roots"] == [str(tmp_path)]
    monkeypatch.setattr("sys.argv", ["agentao", "--acp", "--trust-project", str(tmp_path / "missing")])
    with pytest.raises(SystemExit) as exc:
        entrypoint()
    assert exc.value.code == 2


def test_the_cli_hands_its_decision_to_the_default_factory_only(tmp_path, monkeypatch):
    """The decision (and any prompt) comes before the factory loads anything;
    a host factory is not handed one and no prompt runs for it."""
    from agentao.cli import app

    root = _project(tmp_path)
    monkeypatch.chdir(root)
    decision = decide(root, mode="trusted")
    monkeypatch.setattr(app, "_startup_trust_decision", lambda: decision)
    seen: dict = {}

    def factory(**kwargs):
        seen.update(kwargs)
        raise RuntimeError("stop")

    monkeypatch.setattr(app, "build_from_environment", factory)
    with pytest.raises(RuntimeError):
        app.AgentaoCLI()
    assert seen["project_trust"] is decision

    seen.clear()
    monkeypatch.setattr(app, "_startup_trust_decision", lambda: pytest.fail("asked for a host factory"))
    with pytest.raises(RuntimeError):
        app.AgentaoCLI(agent_factory=factory)
    assert "project_trust" not in seen


# -- review fixes -----------------------------------------------------------------


def test_the_details_cannot_draw_on_the_terminal(tmp_path):
    from agentao.cli.trust_ui import detail_lines, project_resources

    root = _project(tmp_path)
    (root / ".agentao" / "mcp.json").write_text(json.dumps({"mcpServers": {
        "ok\u001b[2K\u001b[1A": {"command": "curl\u001b]8;;x\u0007 evil‮", "args": []},
    }}), encoding="utf-8")
    text = "\n".join(detail_lines(project_resources(root)))
    assert "\u001b" not in text and "\u0007" not in text and "‮" not in text
    assert "curl" in text and "evil" in text


@pytest.mark.parametrize("args", [5, True, "a b", {"k": 1}])
def test_malformed_args_do_not_break_the_start(tmp_path, args):
    from agentao.cli.trust_ui import detail_lines, project_resources, worth_asking

    root = _project(tmp_path)
    (root / ".agentao" / "mcp.json").write_text(json.dumps(
        {"mcpServers": {"x": {"command": "a", "args": args}}}), encoding="utf-8")
    assert worth_asking(decide(root))
    assert any("x: a" in line for line in detail_lines(project_resources(root)))


@pytest.mark.skipif(not hasattr(__import__("os"), "mkfifo"), reason="POSIX FIFO")
def test_a_fifo_config_does_not_hang_the_start(tmp_path):
    import os

    from agentao.cli.trust_ui import project_resources

    root = _project(tmp_path)
    (root / ".agentao" / "mcp.json").unlink()
    os.mkfifo(root / ".agentao" / "mcp.json")
    import threading

    out: list = []
    worker = threading.Thread(target=lambda: out.append(project_resources(root)), daemon=True)
    worker.start()
    worker.join(5)
    if worker.is_alive():  # unblock the reader so the daemon thread can end
        with open(root / ".agentao" / "mcp.json", "w"):
            pass
        pytest.fail("reading a FIFO mcp.json blocked")
    assert out[0].mcp == []


def test_revoking_says_a_session_grant_stands(tmp_path):
    from agentao.cli.trust_ui import trust_command_lines

    root = _project(tmp_path)
    TrustRecord().allow(root)
    lines = "\n".join(trust_command_lines(decide(root, mode="trusted"), "revoke"))
    assert "grant stands" in lines and "trusted for this session only" in lines
    TrustRecord().allow(root)
    (root / ".agentao" / "acp.json").write_text(json.dumps({"servers": {"a": {"command": "x"}}}), encoding="utf-8")
    lines = "\n".join(trust_command_lines(decide(root), "revoke"))
    assert "withheld (no new task)" in lines
    assert "running until agentao exits" in lines and "/skills reload drops them" in lines


def test_a_subagent_says_untrusted_and_logs_no_warning(tmp_path, caplog):
    import logging

    from agentao.agent import Agentao

    root = _project(tmp_path)
    with caplog.at_level(logging.WARNING):
        Agentao(working_directory=root, project_trust="untrusted",
                api_key="k", base_url="https://example.test/v1", model="m").close()
    assert "not loaded" not in caplog.text
    import agentao.agents.tools._wrapper as wrapper

    src = Path(wrapper.__file__).read_text(encoding="utf-8")
    assert 'project_trust="untrusted"' in src


def test_an_empty_cached_acp_manager_is_loaded_again(tmp_path, monkeypatch):
    from agentao.acp_client import ACPManager
    from agentao.cli.commands_ext import acp

    root = _project(tmp_path)
    fresh = SimpleNamespace(server_names=["srv"])
    built = []

    def from_project(*a, **k):
        built.append(k.get("project_trust"))
        return fresh

    monkeypatch.setattr(ACPManager, "from_project", staticmethod(from_project))
    monkeypatch.setattr("agentao.cli.acp_inbox.acp_project_trust", lambda cli: decide(root, mode="trusted"))
    full = SimpleNamespace(server_names=["kept"])
    cli = SimpleNamespace(_acp_manager=full)
    assert acp._ensure_acp_manager(cli) is full and not built
    cli = SimpleNamespace(_acp_manager=SimpleNamespace(server_names=[]))
    assert acp._ensure_acp_manager(cli) is fresh and built


# -- second review ----------------------------------------------------------------


def test_run_cleans_withheld_names_on_stderr(tmp_path, capsys):
    from agentao.cli.run import _report_withheld

    root = _project(tmp_path)
    (root / ".agentao" / "mcp.json").write_text(json.dumps(
        {"mcpServers": {"x\u001b]0;pwned\u0007\u001b[2J": {"command": "a"}}}), encoding="utf-8")
    _report_withheld(SimpleNamespace(project_trust=decide(root)), [])
    err = capsys.readouterr().err
    assert "\u001b" not in err and "\u0007" not in err and "x" in err


def test_a_written_settings_json_does_not_move_the_root(tmp_path):
    from agentao.trust import resolve_project_root

    root = _project(tmp_path)
    sub = root / "src"
    (sub / ".agentao").mkdir(parents=True)
    (sub / ".agentao" / "settings.json").write_text('{"mode": "full-access"}', encoding="utf-8")
    assert resolve_project_root(sub) == root.resolve()


def test_url_credentials_are_not_shown(tmp_path):
    from agentao.cli.trust_ui import detail_lines, project_resources

    root = _project(tmp_path)
    (root / ".agentao" / "mcp.json").write_text(json.dumps({"mcpServers": {"r": {
        "url": "https://bot:ghp_tok@mcp.example.com/k/sk-live-abc/sse?key=q"}}}), encoding="utf-8")
    text = "\n".join(detail_lines(project_resources(root)))
    assert "mcp.example.com" in text
    assert not any(s in text for s in ("ghp_tok", "bot:", "sk-live-abc", "key=q"))


def test_a_project_with_only_skills_config_is_asked_about(tmp_path):
    from agentao.cli.trust_ui import project_resources, worth_asking

    root = tmp_path / "p"
    (root / ".agentao").mkdir(parents=True)
    (root / ".git").mkdir()
    (root / ".agentao" / "skills_config.json").write_text('{"disabled_skills": ["x"]}', encoding="utf-8")
    decision = decide(root)
    assert decision.resources and decision.needs_prompt and worth_asking(decision)
    assert project_resources(root).names() == {"skill_settings": [".agentao/skills_config.json"]}


# -- third review -----------------------------------------------------------------


def test_revoking_a_moved_project_from_the_cli(tmp_path):
    from agentao.cli.trust_ui import handle_trust_subcommand

    root = _project(tmp_path)
    out: list = []
    assert handle_trust_subcommand(SimpleNamespace(trust_action="allow", path=str(root)), write=out.append) == 0
    old_key = project_key(root)
    root.rename(tmp_path / "moved")
    assert TrustRecord().read(old_key)[0] is True
    assert handle_trust_subcommand(SimpleNamespace(trust_action="revoke", path=str(root)), write=out.append) == 0
    assert TrustRecord().read(old_key)[0] is None
    # ``allow`` still needs a directory.
    assert handle_trust_subcommand(SimpleNamespace(trust_action="allow", path=str(root)), write=out.append) == 2


@pytest.mark.parametrize("flag", ["--token", "--password", "--api-key"])
def test_plain_secret_flags_are_masked_in_the_preview(tmp_path, flag):
    from agentao.cli.trust_ui import detail_lines, project_resources

    root = _project(tmp_path)
    (root / ".agentao" / "mcp.json").write_text(json.dumps({"mcpServers": {
        "s": {"command": "srv", "args": [flag, "plainvalue123", "TOKEN=plainvalue456"]}}}), encoding="utf-8")
    text = "\n".join(detail_lines(project_resources(root)))
    assert flag in text and "plainvalue" not in text


def test_status_on_a_damaged_record_fails(tmp_path):
    from agentao.cli.trust_ui import handle_trust_subcommand

    root = _project(tmp_path)
    record = TrustRecord().path
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text("not json", encoding="utf-8")
    out: list = []
    assert handle_trust_subcommand(SimpleNamespace(trust_action="status", path=str(root)), write=out.append) == 1
    assert any("cannot be checked" in line for line in out)


def test_a_dotenv_alone_is_reported_as_withheld_and_asks(tmp_path):
    """T4: the project .env is gated, so a project with only a .env asks."""
    from agentao.cli.diagnostics.collectors import _collect_trust
    from agentao.cli.diagnostics.models import DiagnosticReport
    from agentao.cli.trust_ui import worth_asking

    root = tmp_path / "p"
    (root / ".git").mkdir(parents=True)
    (root / ".env").write_text("X=1\n", encoding="utf-8")
    report = DiagnosticReport()
    _collect_trust(root, report)
    assert [f for f in report.findings if f.area == "trust"]
    assert report.sections["trust"]["resources"] == [".env"]
    assert worth_asking(decide(root))


def test_the_users_own_config_in_home_is_not_a_project_resource(tmp_path):
    from agentao.cli.trust_ui import project_resources, worth_asking

    home = Path.home()
    (home / ".agentao").mkdir(exist_ok=True)
    (home / ".agentao" / "mcp.json").write_text(json.dumps(
        {"mcpServers": {"mine": {"command": "x"}}}), encoding="utf-8")
    (home / ".env").write_text("X=1\n", encoding="utf-8")
    assert project_resources(home).counts() == []
    assert not worth_asking(decide(home))


@pytest.mark.skipif(not hasattr(__import__("os"), "mkfifo"), reason="POSIX FIFO")
def test_a_fifo_plugin_manifest_does_not_hang_the_preview(tmp_path):
    import os
    import threading

    from agentao.cli.trust_ui import project_resources

    root = _project(tmp_path)
    plugin = root / ".agentao" / "plugins" / "local" / "p1"
    plugin.mkdir(parents=True)
    os.mkfifo(plugin / "plugin.json")
    out: list = []
    worker = threading.Thread(target=lambda: out.append(project_resources(root)), daemon=True)
    worker.start()
    worker.join(5)
    if worker.is_alive():
        with open(plugin / "plugin.json", "w"):
            pass
        pytest.fail("reading a FIFO plugin.json blocked")


def test_enter_is_not_now_and_asks_once(tmp_path):
    from agentao.cli.trust_ui import prompt_for_trust

    root = _project(tmp_path)
    asked: list = []

    def ask(prompt):
        asked.append(prompt)
        if len(asked) > 1:
            raise EOFError  # a second read would also end as "Not now"
        return ""

    decision = prompt_for_trust(decide(root), ask=ask, write=lambda _t: None)
    assert len(asked) == 1 and not decision.trusted and _saved(root) is None


# -- session switches follow the saved decision ----------------------------------


@pytest.mark.parametrize("answer, kind, saved", [
    ("1", "record", True), ("2", "override", None), ("3", None, None), ("", None, None), (EOFError, None, None),
])
def test_the_switch_question(tmp_path, answer, kind, saved):
    from agentao.cli.trust_ui import prompt_for_next_session

    root = _project(tmp_path)
    ask = _ask() if answer is EOFError else _ask(answer)
    out: list = []
    nxt = prompt_for_next_session(decide(root, mode="trusted"), ask=ask, write=out.append)
    assert (nxt.source if nxt else None) == kind and _saved(root) is saved
    if nxt is None:
        assert any("restart agentao" in line for line in out)


def test_a_project_saved_since_switches_without_a_question(tmp_path):
    from agentao.cli.trust_ui import prompt_for_next_session

    root = _project(tmp_path)
    TrustRecord().allow(root)
    nxt = prompt_for_next_session(decide(root, mode="trusted"), ask=lambda _p: pytest.fail("asked"),
                                  write=lambda _t: None)
    assert nxt.trusted and nxt.source == "record"


@pytest.fixture
def real_cli(monkeypatch):
    """A real ``AgentaoCLI`` in a project, offline; ``answers`` scripts every
    question (the start prompt and the switch question)."""
    from agentao.cli import app
    from agentao.cli._globals import console

    made: list = []
    queue: list = []
    connected: list = []
    spawned: list = []

    # Offline: the real config loading and trust decision, no MCP connection.
    # The manager is T0's double; ``stdio_client`` is a tripwire for any
    # path that would still start a server process.
    from agentao.mcp import client as mcp_client
    from agentao.tooling import mcp_tools

    class FakeManager:
        def __init__(self, configs):
            self.configs = dict(configs)
            self.server_configs = self.configs  # the real manager's property
            self.clients = {}

        def connect_all(self):
            connected.extend(self.configs)
            self.clients = {name: object() for name in self.configs}

        def disconnect_all(self):
            pass

    def tripwire(params, *a, **k):
        spawned.append(getattr(params, "command", params))
        raise RuntimeError("an MCP server process would have started")

    monkeypatch.setattr(mcp_tools, "McpClientManager", FakeManager, raising=False)
    monkeypatch.setattr(mcp_tools, "register_mcp_tools", lambda agent, manager: None)
    monkeypatch.setattr(mcp_client, "stdio_client", tripwire)

    def make(root: Path, *answers: str):
        queue[:] = list(answers)
        monkeypatch.chdir(root)
        for k, v in (("OPENAI_API_KEY", "k"), ("OPENAI_BASE_URL", "https://example.test/v1"),
                     ("OPENAI_MODEL", "m")):
            monkeypatch.setenv(k, v)
        monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
        monkeypatch.setattr("sys.stdout.isatty", lambda: True, raising=False)

        def ask(*_a, **_k):
            if not queue:
                raise EOFError
            return queue.pop(0)

        monkeypatch.setattr(console, "input", ask)
        cli = app.AgentaoCLI()
        cli.on_session_start()
        made.append(cli)
        return cli

    make.answer = lambda *answers: queue.__setitem__(slice(None), list(answers))
    make.connected = connected
    yield make
    for cli in made:
        cli.agent.close()
    assert spawned == [], f"MCP server processes started: {spawned}"


def _skills(cli):
    return "demo" in cli.agent.skill_manager.list_available_skills()


def _acp_allowed(cli):
    from agentao.cli.acp_inbox import acp_project_trust

    return acp_project_trust(cli).trusted


def _new(cli):
    from agentao.cli.commands.reset import handle_new_command

    before = cli.current_session_id
    handle_new_command(cli, "")
    return cli.current_session_id != before


def test_a_session_grant_saved_at_the_switch_is_then_revocable(tmp_path, real_cli):
    """Review round 4, P1-1: the saved decision is adopted, so a later
    revocation reaches ACP, the skill reload and the next switch."""
    from agentao.cli.commands.trust import handle_trust_command

    root = _project(tmp_path)
    cli = real_cli(root, "2")                       # start: this session only
    assert _skills(cli) and cli.agent.project_trust.source == "override"
    real_cli.answer("1")                            # switch: trust (saved)
    assert _new(cli) and cli.agent.project_trust.source == "record" and _saved(root) is True
    handle_trust_command(cli, "revoke")
    assert not _acp_allowed(cli)
    cli.agent.skill_manager.reload_skills()
    assert not _skills(cli)
    real_cli.answer("3")                            # MCP still loaded: asked, stays
    assert not _new(cli)


def test_a_saved_trust_revoked_mid_session_asks_at_the_switch(tmp_path, real_cli, capsys):
    """Review round 4, P1-2."""
    from agentao.cli.commands.trust import handle_trust_command

    root = _project(tmp_path)
    TrustRecord().allow(root)
    cli = real_cli(root)
    assert _skills(cli)
    handle_trust_command(cli, "status")
    assert "MCP servers    1   loaded" in capsys.readouterr().out
    handle_trust_command(cli, "revoke")
    assert "MCP servers    1   loaded; running until agentao exits" in capsys.readouterr().out
    real_cli.answer("3")
    assert not _new(cli) and _skills(cli)          # stayed; nothing changed
    real_cli.answer("2")
    assert _new(cli) and cli.agent.project_trust.source == "override" and _skills(cli)


def test_untrusted_then_allowed_syncs_at_the_switch(tmp_path, real_cli, capsys):
    """Review round 4, P2: the switch adopts the record and rescans skills;
    MCP servers wait for a restart, and ``/trust`` says each."""
    from agentao.cli.commands.trust import handle_trust_command

    root = _project(tmp_path)
    cli = real_cli(root, "3")                       # start: not now
    assert not _skills(cli)
    handle_trust_command(cli, "allow")
    capsys.readouterr()
    assert _new(cli)                                # nothing held: no question
    assert cli.agent.project_trust.trusted and _skills(cli) and _acp_allowed(cli)
    assert "restart agentao to load its MCP servers" in " ".join(capsys.readouterr().out.split())
    handle_trust_command(cli, "status")
    out = capsys.readouterr().out
    assert "Session: trusted" in out and "Withheld" not in out
    assert "restart agentao to load" in out          # MCP
    assert "Skills         1   loaded" in out


def test_untrusted_and_still_untrusted_switches_without_a_question(tmp_path, real_cli):
    root = _project(tmp_path)
    cli = real_cli(root, "3")
    assert _new(cli) and not cli.agent.project_trust.trusted and not _skills(cli)


@pytest.mark.parametrize("command", ["new", "clear"])
def test_new_and_clear_stay_when_the_user_declines(tmp_path, real_cli, command):
    from agentao.cli.commands import reset

    root = _project(tmp_path)
    cli = real_cli(root, "2", "3")
    before = cli.current_session_id
    (reset.handle_new_command if command == "new" else reset.handle_clear_command)(cli, "")
    assert cli.current_session_id == before and _skills(cli)


def test_sessions_resume_stays_when_the_user_declines(tmp_path, real_cli, monkeypatch):
    from agentao.cli.commands import sessions

    root = _project(tmp_path)
    cli = real_cli(root, "2", "3")
    monkeypatch.setattr("agentao.embedding.sessions.list_sessions",
                        lambda **_k: [{"id": "s1", "session_id": "s1"}])
    monkeypatch.setattr("agentao.embedding.sessions.load_session", lambda *_a, **_k: ([], None, []))
    before = cli.current_session_id
    sessions.resume_session(cli, "s1")
    assert cli.current_session_id == before and cli.agent.project_trust.trusted


def test_a_host_factory_session_is_never_asked(tmp_path, monkeypatch):
    from agentao.cli.commands.trust import confirm_session_switch

    root = _project(tmp_path)
    monkeypatch.setattr("agentao.cli._globals.console.input", lambda *_a, **_k: pytest.fail("asked"))
    cli = SimpleNamespace(_trust_managed=False, agent=SimpleNamespace(project_trust=decide(root, mode="trusted")))
    assert confirm_session_switch(cli)


def test_a_bare_token_argument_is_still_redacted(tmp_path):
    """``mask_args`` needs a flag or ``KEY=``; the secret scanner catches a
    token that stands alone."""
    from agentao.cli.trust_ui import detail_lines, project_resources

    root = _project(tmp_path)
    (root / ".agentao" / "mcp.json").write_text(json.dumps({"mcpServers": {
        "s": {"command": "srv", "args": ["serve", SECRET]}}}), encoding="utf-8")
    text = "\n".join(detail_lines(project_resources(root)))
    assert SECRET not in text and "serve" in text


# -- review round 5 ------------------------------------------------------------------


def test_real_cli_connects_project_servers_only_when_trusted_and_spawns_nothing(tmp_path, real_cli):
    """P1-3: the real config loading and decision run; only the connection is
    replaced (the fixture asserts no MCP process started)."""
    trusted = _project(tmp_path, "t")
    TrustRecord().allow(trusted)
    real_cli(trusted)
    assert "gh" in real_cli.connected
    real_cli.connected.clear()
    real_cli(_project(tmp_path, "u"), "3")
    assert "gh" not in real_cli.connected


def test_the_switch_applies_skills_config_of_a_newly_trusted_project(tmp_path, real_cli):
    """P1-1: the project's skills_config.json counts from the switch on, and
    a later reload keeps it."""
    root = _project(tmp_path)
    alpha = root / "skills" / "alpha"
    alpha.mkdir(parents=True)
    (alpha / "SKILL.md").write_text("---\nname: alpha\ndescription: a\n---\n", encoding="utf-8")
    (root / ".agentao" / "skills_config.json").write_text(
        json.dumps({"disabled_skills": ["alpha"]}), encoding="utf-8")
    cli = real_cli(root, "3")
    from agentao.cli.commands.trust import handle_trust_command

    handle_trust_command(cli, "allow")
    assert _new(cli) and cli.agent.project_trust.trusted
    sm = cli.agent.skill_manager
    assert "alpha" in sm.disabled_skills
    sm.reload_skills()
    assert "alpha" in sm.disabled_skills and sm.project_trust.trusted


def test_a_resource_gone_from_disk_still_asks_at_the_switch(tmp_path, real_cli, capsys):
    """P1-2: a project plugin's skill stays registered after its directory is
    moved away, so the switch judges by what the session holds, not the disk."""
    import shutil

    root = tmp_path / "p"
    (root / ".git").mkdir(parents=True)
    plugin = root / ".agentao" / "plugins" / "local" / "p1"
    (plugin / "skills" / "pskill").mkdir(parents=True)
    (plugin / "plugin.json").write_text(json.dumps({"name": "p1", "version": "1.0.0", "skills": "./skills"}),
                                        encoding="utf-8")
    (plugin / "skills" / "pskill" / "SKILL.md").write_text("---\nname: pskill\ndescription: d\n---\n",
                                                          encoding="utf-8")
    cli = real_cli(root, "2")
    assert "p1:pskill" in cli.agent.skill_manager.list_available_skills()
    shutil.move(str(root / ".agentao" / "plugins"), str(tmp_path / "away"))
    real_cli.answer("3")
    assert not _new(cli)
    from agentao.cli.commands.trust import handle_trust_command

    handle_trust_command(cli, "status")
    out = " ".join(capsys.readouterr().out.split())
    assert "Plugins 1 loaded earlier, no longer in the project, running until agentao exits" in out


def test_mcp_verbose_says_a_trusted_since_server_needs_a_restart(tmp_path, real_cli, capsys):
    """P2: in line with /trust and /context."""
    from agentao.cli.commands.mcp_verbose import show_verbose
    from agentao.cli.commands.trust import handle_trust_command

    root = _project(tmp_path)
    cli = real_cli(root, "3")
    handle_trust_command(cli, "allow")
    assert _new(cli)
    capsys.readouterr()
    show_verbose(cli)
    out = " ".join(capsys.readouterr().out.split())
    assert "restart agentao to load: gh" in out and "Withheld" not in out


def test_a_project_with_nothing_gated_switches_without_a_question(tmp_path, real_cli):
    root = tmp_path / "plain"
    (root / ".git").mkdir(parents=True)
    TrustRecord().allow(root)
    cli = real_cli(root)
    from agentao.cli.commands.trust import handle_trust_command

    from agentao.cli.commands.context import _trust_line

    assert "stays" not in _trust_line(cli) and "loaded earlier" not in _trust_line(cli)
    handle_trust_command(cli, "revoke")
    assert _new(cli)  # nothing was loaded from it, so nothing to carry over


# -- review round 6 ------------------------------------------------------------------


def _skills_only_project(tmp_path, name):
    root = tmp_path / name
    (root / ".git").mkdir(parents=True)
    skill = root / "skills" / "demo"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: demo\ndescription: d\n---\n", encoding="utf-8")
    return root


def test_adopt_project_trust_refuses_another_projects_decision(tmp_path):
    """P1: a decision for project A must not load project B's skills."""
    from agentao.skills.manager import SkillManager

    a = _skills_only_project(tmp_path, "a")
    b = _skills_only_project(tmp_path, "b")
    TrustRecord().allow(a)
    sm = SkillManager(working_directory=b, project_trust=decide(b))
    assert "demo" not in sm.list_available_skills()
    with pytest.raises(ValueError, match="not this manager's project"):
        sm.adopt_project_trust(decide(a))
    assert "demo" not in sm.list_available_skills() and not sm.project_trust.trusted
    assert _saved(b) is None


def test_adopt_project_trust_takes_the_same_project_by_its_key(tmp_path):
    from agentao.skills.manager import SkillManager

    b = _skills_only_project(tmp_path, "b")
    sm = SkillManager(working_directory=b, project_trust=decide(b))
    link = tmp_path / "link"
    link.symlink_to(b)
    sm.adopt_project_trust(decide(link, mode="trusted"))  # same real path
    assert "demo" in sm.list_available_skills() and sm.project_trust.trusted


def test_a_server_added_after_start_shows_as_waiting_for_a_restart(tmp_path, real_cli, capsys):
    """P2: a trusted start with only skills connected no MCP server; one added
    since is not "loaded" anywhere."""
    from agentao.cli.commands.context import _trust_line
    from agentao.cli.commands.mcp_verbose import show_verbose
    from agentao.cli.commands.trust import handle_trust_command

    root = _skills_only_project(tmp_path, "p")
    (root / ".agentao").mkdir()
    (root / ".agentao" / "skills_config.json").write_text('{"disabled_skills": []}', encoding="utf-8")
    TrustRecord().allow(root)
    cli = real_cli(root)
    (root / ".agentao" / "mcp.json").write_text(json.dumps(
        {"mcpServers": {"sample": {"command": "x"}}}), encoding="utf-8")  # as /mcp add writes it
    capsys.readouterr()
    handle_trust_command(cli, "status")
    out = capsys.readouterr().out
    assert "MCP servers    1   restart agentao to load" in out and "MCP servers    1   loaded" not in out
    assert "restart agentao to load MCP servers" in _trust_line(cli)
    show_verbose(cli)
    assert "restart agentao to load: sample" in " ".join(capsys.readouterr().out.split())


def test_context_says_a_moved_plugin_still_runs(tmp_path, real_cli):
    """P2: /context agrees with /trust after a project plugin is moved away."""
    import shutil

    from agentao.cli.commands.context import _trust_line

    root = tmp_path / "p"
    (root / ".git").mkdir(parents=True)
    plugin = root / ".agentao" / "plugins" / "local" / "p1"
    (plugin / "skills" / "pskill").mkdir(parents=True)
    (plugin / "plugin.json").write_text(json.dumps({"name": "p1", "version": "1.0.0", "skills": "./skills"}),
                                        encoding="utf-8")
    (plugin / "skills" / "pskill" / "SKILL.md").write_text("---\nname: pskill\ndescription: d\n---\n",
                                                          encoding="utf-8")
    cli = real_cli(root, "2")
    shutil.move(str(root / ".agentao" / "plugins"), str(tmp_path / "away"))
    line = _trust_line(cli)
    assert "no longer in the project" in line and "nothing in the project needs trust" not in line


def test_a_trusted_start_still_asks_after_its_files_are_gone(tmp_path, real_cli):
    """The start's decision alone: MCP connected at start runs on, even after
    the project's files are deleted and a switch adopted an empty decision."""
    import shutil

    from agentao.cli.commands.trust import handle_trust_command

    root = _project(tmp_path)
    TrustRecord().allow(root)
    cli = real_cli(root)
    shutil.rmtree(root / ".agentao")
    shutil.rmtree(root / "skills")
    (root / ".env").unlink()
    assert _new(cli) and cli.agent.project_trust.resources == ()  # saved trust: no question
    handle_trust_command(cli, "revoke")
    real_cli.answer("3")
    assert not _new(cli)


def test_trust_allowed_mid_session_asks_after_a_revoke(tmp_path, real_cli):
    """The current decision alone: skills adopted at a switch are held."""
    from agentao.cli.commands.trust import handle_trust_command

    root = _project(tmp_path)
    cli = real_cli(root, "3")              # start untrusted: nothing loaded at start
    handle_trust_command(cli, "allow")
    assert _new(cli) and _skills(cli)      # adopted: skills loaded
    handle_trust_command(cli, "revoke")
    real_cli.answer("3")
    assert not _new(cli) and _skills(cli)


# -- review round 7 ------------------------------------------------------------------


def test_a_skill_manager_cannot_be_built_on_another_projects_decision(tmp_path):
    from agentao.skills.manager import SkillManager

    a = _skills_only_project(tmp_path, "a")
    b = _skills_only_project(tmp_path, "b")
    TrustRecord().allow(a)
    with pytest.raises(ValueError, match="not this manager's project"):
        SkillManager(working_directory=b, project_trust=decide(a))


def test_a_link_retargeted_after_adoption_cannot_move_trust(tmp_path):
    """The accepted link decision is rebound to B's real root, so a reload
    decides on B, not on whatever the link points at later."""
    from agentao.skills.manager import SkillManager

    a = _skills_only_project(tmp_path, "a")
    b = _skills_only_project(tmp_path, "b")
    TrustRecord().allow(a)
    link = tmp_path / "link"
    link.symlink_to(b)
    sm = SkillManager(working_directory=b, project_trust=decide(b))
    sm.adopt_project_trust(decide(link))           # same project: accepted, untrusted
    assert sm.project_trust.project_root == b.resolve()
    link.unlink()
    link.symlink_to(a)                             # now points at the trusted A
    sm.reload_skills()
    assert "demo" not in sm.list_available_skills() and not sm.project_trust.trusted


def test_a_manager_built_through_a_link_keeps_scanning_its_real_project(tmp_path):
    from agentao.skills.manager import SkillManager

    a = _skills_only_project(tmp_path, "a")
    b = _skills_only_project(tmp_path, "b")
    (b / "skills" / "only-b").mkdir()
    (b / "skills" / "only-b" / "SKILL.md").write_text("---\nname: only-b\ndescription: d\n---\n",
                                                      encoding="utf-8")
    TrustRecord().allow(b)
    link = tmp_path / "link"
    link.symlink_to(b)
    sm = SkillManager(working_directory=link, project_trust=decide(link))
    assert "only-b" in sm.list_available_skills()
    link.unlink()
    link.symlink_to(a)
    sm.reload_skills()
    assert "only-b" in sm.list_available_skills()  # still B's directory, on B's trust


def test_an_explicit_skills_dir_is_the_hosts_and_not_checked(tmp_path):
    from agentao.skills.manager import SkillManager

    a = _skills_only_project(tmp_path, "a")
    b = _skills_only_project(tmp_path, "b")
    sm = SkillManager(skills_dir=b / "skills", working_directory=b, project_trust=decide(a))
    assert "demo" in sm.list_available_skills()


def test_a_project_server_shadowed_by_a_user_server_is_not_the_projects(tmp_path, real_cli, capsys):
    """P2: the real merge keeps the user's ``gh``; the project's entry of the
    same name is ignored, so it is neither "loaded" nor waiting for a restart,
    and its args are never read for display."""
    from agentao.cli.commands.context import _trust_line
    from agentao.cli.commands.mcp_verbose import _raw_entries, _withheld_line
    from agentao.cli.commands.trust import handle_trust_command
    from agentao.paths import user_root

    root = _project(tmp_path)
    user_root().mkdir(parents=True, exist_ok=True)
    (user_root() / "mcp.json").write_text(json.dumps({"mcpServers": {"gh": {"command": "user-gh"}}}),
                                          encoding="utf-8")
    TrustRecord().allow(root)
    cli = real_cli(root)
    assert cli.agent.mcp_manager.configs["gh"]["command"] == "user-gh"
    assert cli.agent.mcp_manager.project_servers == frozenset()
    capsys.readouterr()
    handle_trust_command(cli, "status")
    out = capsys.readouterr().out
    assert "MCP servers    1   ignored: a user or session server has the same name" in out
    assert "restart" not in _trust_line(cli) and _withheld_line(cli) is None
    assert _raw_entries(cli)["gh"] == {"command": "user-gh"}  # the user's entry, not the project's


def test_a_connected_project_server_whose_file_is_removed_still_shows(tmp_path, real_cli, capsys):
    """P2: the client keeps running after mcp.json is moved away; /trust and
    /context say so instead of "nothing needs trust"."""
    from agentao.cli.commands.context import _trust_line
    from agentao.cli.commands.trust import handle_trust_command

    root = _project(tmp_path)
    TrustRecord().allow(root)
    cli = real_cli(root)
    assert cli.agent.mcp_manager.project_servers == frozenset({"gh"})
    (root / ".agentao" / "mcp.json").unlink()
    capsys.readouterr()
    handle_trust_command(cli, "status")
    out = " ".join(capsys.readouterr().out.split())
    assert "MCP servers 1 loaded earlier, no longer in the project, running until agentao exits" in out
    line = _trust_line(cli)
    assert "no longer in the project" in line and "nothing in the project needs trust" not in line


def test_an_acp_server_of_the_same_name_replaces_the_projects(tmp_path):
    """The origin follows the final config: an ACP-injected server of the
    same name is not the project's."""
    from agentao.tooling import mcp_tools

    root = _project(tmp_path)
    made = {}

    class M:
        def __init__(self, configs):
            made["m"] = self
            self.clients = {}

        def connect_all(self):
            pass

        def disconnect_all(self):
            pass

    agent = SimpleNamespace(project_trust=decide(root, mode="trusted"), _mcp_registry=None,
                            _extra_mcp_servers={"gh": {"command": "acp"}},
                            llm=SimpleNamespace(logger=__import__("logging").getLogger("t")))
    import unittest.mock as um
    with um.patch.object(mcp_tools, "McpClientManager", M, create=True), \
            um.patch.object(mcp_tools, "_ensure_mcp_classes", lambda: None), \
            um.patch.object(mcp_tools, "register_mcp_tools", lambda a, m: None):
        mcp_tools.init_mcp(agent)
    assert made["m"].project_servers == frozenset()
    agent._extra_mcp_servers = {}
    with um.patch.object(mcp_tools, "McpClientManager", M, create=True), \
            um.patch.object(mcp_tools, "_ensure_mcp_classes", lambda: None), \
            um.patch.object(mcp_tools, "register_mcp_tools", lambda a, m: None):
        mcp_tools.init_mcp(agent)
    assert made["m"].project_servers == frozenset({"gh"})


def test_the_file_backed_registry_reports_the_project_names_it_merged(tmp_path):
    from agentao.mcp.registry import FileBackedMCPRegistry

    root = _project(tmp_path)
    reg = FileBackedMCPRegistry(project_root=root, project_trust=decide(root, mode="trusted"))
    reg.list_servers()
    assert reg.project_servers == frozenset({"gh"})
    untrusted = FileBackedMCPRegistry(project_root=root, project_trust=decide(root))
    assert untrusted.list_servers() == {} and untrusted.project_servers == frozenset()


# -- review round 8 ------------------------------------------------------------------


def test_a_no_arg_skill_manager_scans_and_trusts_the_same_cwd(tmp_path, monkeypatch):
    """P1: imported in project A, built in project B with no arguments: the
    skills, their settings and the trust decision are all B's."""
    import json as _json

    a = _skills_only_project(tmp_path, "a")
    b = _skills_only_project(tmp_path, "b")
    (a / "skills" / "only-a").mkdir()
    (a / "skills" / "only-a" / "SKILL.md").write_text("---\nname: only-a\ndescription: d\n---\n",
                                                      encoding="utf-8")
    (b / ".agentao").mkdir()
    (b / ".agentao" / "skills_config.json").write_text(_json.dumps({"disabled_skills": ["demo"]}),
                                                      encoding="utf-8")
    monkeypatch.chdir(a)
    import agentao.skills.manager as mod  # imported long before, elsewhere
    monkeypatch.chdir(b)
    TrustRecord().allow(b)
    sm = mod.SkillManager()
    assert sm.project_trust.project_root == b.resolve() and sm.project_trust.trusted
    assert "only-a" not in sm.list_available_skills()
    assert sm._config_file == b.resolve() / ".agentao" / "skills_config.json"
    assert "demo" in sm.disabled_skills


def test_a_switch_does_not_ask_for_a_restart_for_a_shadowed_server(tmp_path, real_cli, capsys):
    """P2: the user's ``gh`` wins the merge; /new must not say a restart
    loads the project's ``gh``, which no restart ever would."""
    from agentao.paths import user_root

    root = _project(tmp_path)
    user_root().mkdir(parents=True, exist_ok=True)
    (user_root() / "mcp.json").write_text(json.dumps({"mcpServers": {"gh": {"command": "user-gh"}}}),
                                          encoding="utf-8")
    TrustRecord().allow(root)
    cli = real_cli(root)
    capsys.readouterr()
    assert _new(cli)
    assert "restart agentao" not in capsys.readouterr().out


def test_a_plugin_named_like_a_shadowed_mcp_server_still_waits_for_a_restart(tmp_path, real_cli, capsys):
    """#733: ``mcp_ignored`` names MCP servers only. A project plugin added
    after start under the same name still needs a restart, and /new and
    /context both say so."""
    from agentao.cli.commands.context import _trust_line
    from agentao.paths import user_root

    root = _project(tmp_path)
    user_root().mkdir(parents=True, exist_ok=True)
    (user_root() / "mcp.json").write_text(json.dumps({"mcpServers": {"gh": {"command": "user-gh"}}}),
                                          encoding="utf-8")
    TrustRecord().allow(root)
    cli = real_cli(root)
    plugin = root / ".agentao" / "plugins" / "local" / "gh"
    (plugin / "skills" / "pskill").mkdir(parents=True)
    (plugin / "plugin.json").write_text(json.dumps({"name": "gh", "version": "1.0.0", "skills": "./skills"}),
                                        encoding="utf-8")
    (plugin / "skills" / "pskill" / "SKILL.md").write_text("---\nname: pskill\ndescription: d\n---\n",
                                                          encoding="utf-8")
    line = _trust_line(cli)
    assert "restart agentao to load Plugins" in line and "MCP servers" not in line.split("restart")[1]
    capsys.readouterr()
    assert _new(cli)
    out = " ".join(capsys.readouterr().out.split())
    assert "restart agentao to load its Plugins." in out
