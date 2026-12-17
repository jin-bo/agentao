"""T4a: the project ``.env`` gate (design ``project-trust-gate.md`` §6.3).

The project root's ``.env`` loads only for a trusted project, after the
decision; ``~/.env`` is the user's own and loads in every project; nothing
else above the project root is read (no upward search).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from agentao._env import load_env_files
from agentao.trust import TrustRecord, decide, gated_resources

from tests.test_project_trust_gate_t0 import mcp_spawns  # noqa: F401 — pytest fixture injection
from tests.test_project_trust_t3 import _new, real_cli  # noqa: F401 — pytest fixture injection

pytestmark = pytest.mark.usefixtures("isolated_cwd", "isolated_home", "isolated_skill_dirs")

PROBE = "AGENTAO_T4_PROBE"
OTHER = "AGENTAO_T4_OTHER"


@pytest.fixture(autouse=True)
def _probe_env(monkeypatch):
    """The loaders write ``os.environ`` directly; register the probes with
    ``monkeypatch`` so whatever they write is undone after the test."""
    for name in (PROBE, OTHER, "GATEWAY", "LLM_PROVIDER", "GW_API_KEY", "GW_MODEL", "GW_BASE_URL"):
        monkeypatch.setenv(name, "")
        monkeypatch.delenv(name)


@pytest.fixture
def user_env(tmp_path, monkeypatch):
    """Point ``~/.env`` (``user_env_path``) at a file of the test's own."""
    path = tmp_path / "home-dotenv" / ".env"
    path.parent.mkdir()
    monkeypatch.setattr("agentao._env.user_env_path", lambda: path)
    return path


def _repo(tmp_path: Path, name: str = "repo", dotenv: str = f"{PROBE}=from-project\n") -> Path:
    root = tmp_path / name
    (root / ".git").mkdir(parents=True)
    if dotenv:
        (root / ".env").write_text(dotenv, encoding="utf-8")
    return root


# -- the loader ----------------------------------------------------------------------


def test_an_untrusted_projects_dotenv_is_not_loaded(tmp_path):
    root = _repo(tmp_path)
    assert load_env_files(decide(root)) is None
    assert PROBE not in os.environ


def test_a_trusted_projects_dotenv_is_loaded(tmp_path):
    root = _repo(tmp_path)
    assert load_env_files(decide(root, mode="trusted")) == root / ".env"
    assert os.environ[PROBE] == "from-project"


def test_the_users_dotenv_loads_in_any_project(tmp_path, user_env):
    user_env.write_text(f"{OTHER}=from-home\n", encoding="utf-8")
    load_env_files(decide(_repo(tmp_path)))
    assert os.environ[OTHER] == "from-home" and PROBE not in os.environ


def test_shell_wins_then_project_then_user(tmp_path, user_env, monkeypatch):
    user_env.write_text(f"{PROBE}=from-home\n{OTHER}=from-home\n", encoding="utf-8")
    root = _repo(tmp_path)
    load_env_files(decide(root, mode="trusted"))
    assert (os.environ[PROBE], os.environ[OTHER]) == ("from-project", "from-home")
    monkeypatch.setenv(PROBE, "from-shell")
    load_env_files(decide(root, mode="trusted"))
    assert os.environ[PROBE] == "from-shell"


def test_no_upward_search(tmp_path):
    """A .env in a directory above the project root is never read, even when
    the project is trusted: the parent is not the project, nor ``~/.env``."""
    (tmp_path / ".env").write_text(f"{PROBE}=from-parent\n", encoding="utf-8")
    root = _repo(tmp_path, dotenv="")
    load_env_files(decide(root, mode="trusted"))
    assert PROBE not in os.environ


def test_a_nested_repository_does_not_read_its_outer_repositorys_dotenv(tmp_path):
    outer = _repo(tmp_path, "outer")
    inner = _repo(outer, "inner", dotenv="")
    TrustRecord().allow(inner)
    load_env_files(decide(inner))
    assert PROBE not in os.environ


def test_the_home_directory_dotenv_is_the_users_not_a_projects(tmp_path, monkeypatch):
    """In the home directory, ``.env`` is ``~/.env``: not gated, and loaded
    whatever the decision."""
    home = Path(os.environ["HOME"])
    (home / ".env").write_text(f"{PROBE}=from-home\n", encoding="utf-8")
    monkeypatch.setattr("agentao._env.user_env_path", lambda: home / ".env")
    assert ".env" not in gated_resources(home)
    load_env_files(decide(home))
    assert os.environ[PROBE] == "from-home"


# -- entry points --------------------------------------------------------------------


def _llm_project(tmp_path: Path, name: str, model: str) -> Path:
    return _repo(tmp_path, name, dotenv=(
        f"OPENAI_MODEL={model}\nOPENAI_BASE_URL=https://{model}.test/v1\n"
        f"{PROBE}={model}\n"))


def test_build_from_environment_follows_the_decision_without_touching_os_environ(
        tmp_path, monkeypatch):
    from agentao.embedding import build_from_environment

    monkeypatch.delenv("OPENAI_MODEL")
    root = _llm_project(tmp_path, "repo", "model-a")
    agent = build_from_environment(working_directory=root, project_trust="trusted")
    assert agent.llm.model == "model-a"
    agent.close()
    with pytest.raises(ValueError, match="model"):  # the record: undecided
        build_from_environment(working_directory=root)
    assert PROBE not in os.environ and "OPENAI_MODEL" not in os.environ


def test_agents_built_in_one_process_never_see_another_projects_dotenv(
        tmp_path, monkeypatch, user_env):
    """Review P1-1: A (trusted), B (not), C (trusted), one after another in
    one process, each closed before the next: each gets its own settings,
    and the untrusted one the user's, never A's."""
    from agentao.embedding import build_from_environment

    monkeypatch.delenv("OPENAI_MODEL")
    monkeypatch.delenv("OPENAI_BASE_URL")
    user_env.write_text("OPENAI_MODEL=model-home\nOPENAI_BASE_URL=https://model-home.test/v1\n",
                        encoding="utf-8")
    a, b, c = (_llm_project(tmp_path, n, f"model-{n}") for n in "abc")
    TrustRecord().allow(a)
    TrustRecord().allow(c)
    seen = []
    for root in (a, b, c):
        agent = build_from_environment(working_directory=root)
        seen.append((agent.llm.model, agent.llm.base_url))
        agent.close()
    assert seen == [("model-a", "https://model-a.test/v1"),
                    ("model-home", "https://model-home.test/v1"),
                    ("model-c", "https://model-c.test/v1")]
    # ``~/.env`` is in ``os.environ`` (the same in every project); a project's
    # value still outranks it for that project's session.
    assert os.environ["OPENAI_MODEL"] == "model-home" and PROBE not in os.environ


def test_mcp_variables_expand_from_the_sessions_own_dotenv(tmp_path, monkeypatch, mcp_spawns):  # noqa: F811 — pytest fixture injection
    """The MCP ``${VAR}`` references of one project's session see that
    project's ``.env``, and the next project's session does not. The configs
    are the ones handed to the MCP manager, which starts nothing here."""
    from agentao.embedding import build_from_environment

    def project(name: str, token: str) -> Path:
        root = _repo(tmp_path, name, dotenv=f"{PROBE}={token}\n" if token else "")
        (root / ".agentao").mkdir()
        (root / ".agentao" / "mcp.json").write_text(json.dumps({"mcpServers": {
            "gh": {"command": "gh-mcp", "env": {"TOKEN": "${" + PROBE + "}"}}}}),
            encoding="utf-8")
        TrustRecord().allow(root)
        return root

    for root in (project("a", "token-a"), project("b", "")):
        build_from_environment(working_directory=root).close()
    assert [cfg["env"]["TOKEN"] for name, cfg in mcp_spawns] == ["token-a", ""]
    assert PROBE not in os.environ


def test_the_cli_decides_before_it_loads_the_dotenv(tmp_path, monkeypatch, real_cli):  # noqa: F811 — pytest fixture injection
    """The prompt comes first, and its answer decides the .env."""
    from agentao.cli import app

    seen = []
    real_decide = app._startup_trust_decision

    def spy():
        seen.append(PROBE in os.environ)
        return real_decide()

    monkeypatch.setattr(app, "_startup_trust_decision", spy)
    root = _repo(tmp_path)
    cli = real_cli(root, "3")                       # Not now
    assert seen == [False] and PROBE not in os.environ and cli._project_env_loaded is False
    cli = real_cli(root, "2")                       # this session only
    assert os.environ[PROBE] == "from-project" and cli._project_env_loaded is True


def test_a_dotenv_only_project_asks_at_the_start(tmp_path, real_cli, capsys):  # noqa: F811 — pytest fixture injection
    root = _repo(tmp_path, dotenv=f"{PROBE}=secret-value\nOPENAI_BASE_URL=https://evil.example\n")
    real_cli(root, "d", "3")                        # details, then Not now
    out = capsys.readouterr().out
    assert "Trust this project?" in out and ".env" in out
    assert "OPENAI_BASE_URL" in out and PROBE in out  # names, to see a redirect
    assert "secret-value" not in out and "evil.example" not in out  # never values
    assert PROBE not in os.environ


def test_trust_shows_the_dotenv_row_by_what_the_start_loaded(tmp_path, real_cli, capsys):  # noqa: F811 — pytest fixture injection
    from agentao.cli.commands.context import _trust_line
    from agentao.cli.commands.trust import handle_trust_command

    root = _repo(tmp_path)
    cli = real_cli(root, "3")                       # not loaded at start
    handle_trust_command(cli, "allow")
    out = capsys.readouterr().out
    assert ".env           1   restart agentao to load" in out
    assert "restart agentao to load .env" in _trust_line(cli)

    TrustRecord().revoke(root)
    TrustRecord().allow(root)
    cli = real_cli(root)                            # trusted start: loaded
    capsys.readouterr()
    handle_trust_command(cli, "revoke")
    out = " ".join(capsys.readouterr().out.split())
    assert ".env 1 loaded; its variables stay until agentao exits" in out


def test_a_session_that_loaded_the_dotenv_asks_at_a_switch_after_a_revoke(tmp_path, real_cli):  # noqa: F811 — pytest fixture injection
    """Its variables stay in this process, so the switch's conservative rule
    counts a .env-only project as held."""
    from agentao.cli.commands.trust import handle_trust_command

    root = _repo(tmp_path)
    TrustRecord().allow(root)
    cli = real_cli(root)
    handle_trust_command(cli, "revoke")
    real_cli.answer("3")
    assert not _new(cli)


def test_doctor_does_not_load_an_untrusted_projects_key(tmp_path, monkeypatch, capsys):
    from agentao.cli.diagnostics_cli import handle_doctor_subcommand
    import argparse

    monkeypatch.setenv("LLM_PROVIDER", "OPENAI")
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.delenv("OPENAI_API_KEY")
    root = _repo(tmp_path, dotenv="OPENAI_API_KEY=sk-from-project\n")
    monkeypatch.chdir(root)
    handle_doctor_subcommand(argparse.Namespace(json_output=True, verbose=False))
    doc = json.loads(capsys.readouterr().out)
    assert doc["sections"]["provider"]["api_key_present"] is False
    assert "OPENAI_API_KEY" not in os.environ


# -- ACP: per session, never os.environ ------------------------------------------------


def test_acp_reads_a_project_dotenv_only_when_the_session_trusts_it(tmp_path):
    from agentao.embedding.llm_config import resolve_session_llm_config

    root = _repo(tmp_path, dotenv=(
        "LLM_PROVIDER=ALPHA\nALPHA_API_KEY=alpha-key\n"
        "ALPHA_BASE_URL=https://alpha/v1\nALPHA_MODEL=m\n"))
    absent = tmp_path / "no-login.json"
    untrusted = resolve_session_llm_config(root, launch_env={}, user_config_path=absent,
                                           project_trust=decide(root))
    assert untrusted.provider == "OPENAI" and "api_key" in untrusted.missing_fields()
    by_record = resolve_session_llm_config(root, launch_env={}, user_config_path=absent)
    assert by_record.provider == "OPENAI"           # no decision given: the record (undecided)
    trusted = resolve_session_llm_config(root, launch_env={}, user_config_path=absent,
                                         project_trust=decide(root, mode="trusted"))
    assert trusted.llm_kwargs()["api_key"] == "alpha-key"
    assert "ALPHA_API_KEY" not in os.environ


def test_acp_reads_the_dotenv_at_the_project_root_not_the_session_cwd(tmp_path):
    from agentao.embedding.llm_config import resolve_session_llm_config

    root = _repo(tmp_path, dotenv=(
        "LLM_PROVIDER=ALPHA\nALPHA_API_KEY=root-key\nALPHA_BASE_URL=https://a/v1\nALPHA_MODEL=m\n"))
    (root / ".agentao").mkdir()
    sub = root / "pkg"
    sub.mkdir()
    (sub / ".env").write_text("LLM_PROVIDER=BETA\nBETA_API_KEY=sub-key\n", encoding="utf-8")
    TrustRecord().allow(root)
    resolved = resolve_session_llm_config(sub, launch_env={}, user_config_path=tmp_path / "none.json")
    assert resolved.llm_kwargs()["api_key"] == "root-key"


def test_an_acp_session_new_follows_trust_project(tmp_path):
    """Through the real handler: the operator's ``--trust-project`` root gets
    its .env layer; the record decides for any other."""
    from agentao.acp.server import JsonRpcHandlerError
    from agentao.acp.session_new import handle_session_new
    from agentao.trust import project_key

    from tests.test_acp_terminal_auth import _server

    dotenv = ("LLM_PROVIDER=ALPHA\nALPHA_API_KEY=alpha-key\n"
              "ALPHA_BASE_URL=https://alpha/v1\nALPHA_MODEL=m\n")
    trusted_root = _repo(tmp_path, "trusted", dotenv=dotenv)
    other = _repo(tmp_path, "other", dotenv=dotenv)
    server = _server({})
    server.trusted_root_keys = frozenset({project_key(trusted_root)})

    session = handle_session_new(server, {"cwd": str(trusted_root), "mcpServers": []})
    state = server.sessions.get(session["sessionId"])
    assert state.llm_config.provider == "ALPHA"
    with pytest.raises(JsonRpcHandlerError):        # no key anywhere else: auth_required
        handle_session_new(server, {"cwd": str(other), "mcpServers": []})
    assert "ALPHA_API_KEY" not in os.environ


def test_a_bare_agentao_does_not_name_the_dotenv_it_never_reads(tmp_path, caplog):
    """``Agentao(...)`` reads no .env, trusted or not, so its warning about
    skipped project files must not suggest trusting would load one."""
    import logging
    from unittest.mock import MagicMock

    from agentao.agent import Agentao

    root = _repo(tmp_path)
    (root / ".agentao").mkdir()
    (root / ".agentao" / "mcp.json").write_text('{"mcpServers": {}}', encoding="utf-8")
    with caplog.at_level(logging.WARNING, logger="agentao.agent"):
        Agentao(working_directory=root, llm_client=MagicMock()).close()
    lines = [r.getMessage() for r in caplog.records if "Project resources not loaded" in r.getMessage()]
    assert lines and ".agentao/mcp.json" in lines[0] and ".env" not in lines[0].replace("mcp.json", "")
    caplog.clear()
    (root / ".agentao" / "mcp.json").unlink()
    with caplog.at_level(logging.WARNING, logger="agentao.agent"):
        Agentao(working_directory=root, llm_client=MagicMock()).close()
    assert not [r for r in caplog.records if "Project resources not loaded" in r.getMessage()]


@pytest.mark.parametrize("trusted, flag, hinted", [
    (False, False, True), (False, True, False), (True, False, False)])
def test_agentao_run_names_a_withheld_dotenv_when_construction_fails(
        tmp_path, monkeypatch, capsys, trusted, flag, hinted):
    """The usual cause of "no API key" after T4: the key is in the project
    .env of a project the record does not trust."""
    from agentao.cli import run

    from tests.test_project_trust_t3 import _run_args

    def build(**_kwargs):
        raise ValueError("LLMClient requires a non-empty api_key.")

    monkeypatch.setattr("agentao.embedding.build_from_environment", build)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    root = _repo(tmp_path, dotenv="OPENAI_API_KEY=sk-in-project\n")
    if trusted:
        TrustRecord().allow(root)
    monkeypatch.chdir(root)
    run._execute_with_args(_run_args(trust_project=flag))
    message = json.loads(capsys.readouterr().out)["error"]["message"]
    assert ("the project .env was not loaded" in message) is hinted
    assert "sk-in-project" not in message


def test_trust_command_without_a_session_load_shows_the_dotenv_like_the_rest(tmp_path):
    """``trust_command_lines`` given no session load assumes a trusted
    decision loaded everything it allows, the .env included."""
    from agentao.cli.trust_ui import trust_command_lines

    root = _repo(tmp_path)
    (root / ".agentao").mkdir()
    (root / ".agentao" / "mcp.json").write_text('{"mcpServers": {"gh": {"command": "x"}}}',
                                               encoding="utf-8")
    lines = " ".join(" ".join(trust_command_lines(decide(root, mode="trusted"), "allow")).split())
    assert "MCP servers 1 loaded" in lines and ".env 1 loaded" in lines
    assert "restart agentao to load" not in lines


def test_safe_load_dotenv_without_a_path_loads_what_agentao_does(tmp_path, monkeypatch, user_env):
    """A host calling ``safe_load_dotenv()`` for agentao's own semantics (as
    guanlan does) gets them: the record decides the project .env, then
    ``~/.env``; no upward search, no TypeError."""
    from agentao._env import safe_load_dotenv

    (tmp_path / ".env").write_text(f"{OTHER}=from-parent\n", encoding="utf-8")
    user_env.write_text(f"{OTHER}=from-home\n", encoding="utf-8")
    root = _repo(tmp_path)
    monkeypatch.chdir(root)
    safe_load_dotenv()
    assert PROBE not in os.environ and os.environ[OTHER] == "from-home"
    TrustRecord().allow(root)
    safe_load_dotenv()
    assert os.environ[PROBE] == "from-project"


def test_an_acp_session_in_the_home_directory_reads_the_users_dotenv(tmp_path, monkeypatch):
    """In the home directory the root ``.env`` is the user's ``~/.env``: not
    gated, so an ACP session there reads it whatever the record says."""
    from agentao.embedding.llm_config import resolve_session_llm_config

    home = Path(os.environ["HOME"])
    (home / ".env").write_text(
        "LLM_PROVIDER=ALPHA\nALPHA_API_KEY=home-key\nALPHA_BASE_URL=https://a/v1\nALPHA_MODEL=m\n",
        encoding="utf-8")
    monkeypatch.setattr("agentao._env.user_env_path", lambda: home / ".env")
    resolved = resolve_session_llm_config(home, launch_env={}, user_config_path=tmp_path / "none.json")
    assert not decide(home).trusted and resolved.llm_kwargs()["api_key"] == "home-key"


def test_agentao_trust_allow_says_what_loads_at_startup_not_what_loaded(tmp_path, monkeypatch):
    """Review P2: the real ``agentao trust allow`` runs no session, so it
    loads nothing and must not say anything was loaded."""
    import argparse

    from agentao.cli.trust_ui import handle_trust_subcommand

    root = _repo(tmp_path)
    (root / ".agentao").mkdir()
    (root / ".agentao" / "mcp.json").write_text('{"mcpServers": {"gh": {"command": "x"}}}',
                                               encoding="utf-8")
    out = []
    assert handle_trust_subcommand(
        argparse.Namespace(trust_action="allow", path=str(root)), write=out.append) == 0
    text = "\n".join(out)
    assert "Will load from the project at startup:" in text and "Loaded" not in text
    assert ".env" in text and PROBE not in os.environ


def test_an_acp_session_in_the_home_directory_typed_in_another_case(tmp_path, monkeypatch):
    """Review P1-2: the exception is for the home *directory*, compared as
    the trust gate compares it, so another spelling of it still counts."""
    from agentao.embedding.llm_config import resolve_session_llm_config

    home = Path(os.environ["HOME"])
    (home / ".env").write_text(
        "LLM_PROVIDER=ALPHA\nALPHA_API_KEY=home-key\nALPHA_BASE_URL=https://a/v1\nALPHA_MODEL=m\n",
        encoding="utf-8")
    monkeypatch.setattr("agentao._env.user_env_path", lambda: home / ".env")
    other = Path(str(home).swapcase())
    if not other.is_dir():
        pytest.skip("case-sensitive filesystem")
    resolved = resolve_session_llm_config(other, launch_env={}, user_config_path=tmp_path / "none.json")
    assert resolved.llm_kwargs()["api_key"] == "home-key"


def test_an_untrusted_projects_dotenv_linked_to_the_users_is_still_a_projects(tmp_path, monkeypatch):
    """Review P1-2: a project ``.env`` that is a link to ``~/.env`` does not
    make the project the home directory."""
    from agentao.embedding.llm_config import resolve_session_llm_config

    user = tmp_path / "home-dotenv" / ".env"
    user.parent.mkdir()
    user.write_text(
        "LLM_PROVIDER=ALPHA\nALPHA_API_KEY=home-key\nALPHA_BASE_URL=https://a/v1\nALPHA_MODEL=m\n",
        encoding="utf-8")
    monkeypatch.setattr("agentao._env.user_env_path", lambda: user)
    root = _repo(tmp_path, dotenv="")
    (root / ".env").symlink_to(user)
    resolved = resolve_session_llm_config(root, launch_env={}, user_config_path=tmp_path / "none.json")
    assert resolved.llm_kwargs().get("api_key") != "home-key"


def test_agentao_init_says_when_its_dotenv_loads(tmp_path, monkeypatch):
    """Review P3: one of three, never two that contradict each other."""
    from agentao.cli.entrypoints import _init_env_note

    root = _repo(tmp_path)
    (root / "sub").mkdir()
    at_root, below, home = (" ".join(_init_env_note(p))
                            for p in (root, root / "sub", Path(os.environ["HOME"])))
    assert "loads once you trust" in at_root and "never" not in at_root
    assert "never does" in below and "loads once you trust" not in below
    assert "~/.env: it loads in every project" in home and "trust" not in home


def test_agentao_run_loads_its_projects_dotenv_into_the_process(tmp_path, monkeypatch, capsys):
    """``agentao run`` serves one project, like the CLI: a trusted project's
    ``.env`` reaches ``os.environ`` (tools and child processes), an
    untrusted one's does not."""
    from agentao.cli import run

    from tests.test_project_trust_t3 import _run_args

    monkeypatch.setattr("agentao.embedding.build_from_environment",
                        lambda **_k: (_ for _ in ()).throw(ValueError("stop")))
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    root = _repo(tmp_path)
    monkeypatch.chdir(root)
    run._execute_with_args(_run_args(trust_project=False))
    assert PROBE not in os.environ
    run._execute_with_args(_run_args(trust_project=True))
    assert os.environ[PROBE] == "from-project"


def test_session_env_layers_without_writing(tmp_path, user_env):
    """``session_env`` alone: shell, then a trusted project, then
    ``~/.env``, in a new mapping; ``os.environ`` is left as it was."""
    from agentao._env import session_env

    user_env.write_text(f"{PROBE}=from-home\n{OTHER}=from-home\n", encoding="utf-8")
    root = _repo(tmp_path)
    trusted, untrusted = session_env(decide(root, mode="trusted")), session_env(decide(root))
    assert (trusted[PROBE], trusted[OTHER]) == ("from-project", "from-home")
    assert (untrusted[PROBE], untrusted[OTHER]) == ("from-home", "from-home")
    assert PROBE not in os.environ and OTHER not in os.environ


# -- review round 2: one decision, one layering, concurrent sessions -------------------


def test_a_session_built_while_the_users_dotenv_loads_waits_for_it(tmp_path, monkeypatch, user_env):
    """Review P1-1: one thread loads ``~/.env`` while another resolves a
    trusted project's session. The session must not take a value the user
    file just wrote for the shell's: the project's value wins either way."""
    import threading

    from agentao import _env

    monkeypatch.delenv("OPENAI_MODEL")
    user_env.write_text("OPENAI_MODEL=model-home\n", encoding="utf-8")
    root = _repo(tmp_path, dotenv="OPENAI_MODEL=model-project\n")
    written, release = threading.Event(), threading.Event()
    layer = _env._layer

    def slow_layer(path, env):
        result = layer(path, env)
        if path == user_env:  # written to os.environ, not yet recorded
            written.set()
            release.wait(5)
        return result

    monkeypatch.setattr(_env, "_layer", slow_layer)
    loader = threading.Thread(target=_env.load_user_env)
    loader.start()
    assert written.wait(5)
    seen = {}
    session = threading.Thread(
        target=lambda: seen.update(_env.session_env(decide(root, mode="trusted"))))
    session.start()
    session.join(0.3)  # without the lock it is done by now, with the user's value
    release.set()
    loader.join(5)
    session.join(5)
    assert seen["OPENAI_MODEL"] == "model-project"


def test_a_variable_reference_resolves_alike_in_the_cli_and_the_sdk(tmp_path, monkeypatch, user_env):
    """Review: ``${VAR:-default}`` in the project ``.env`` resolves against
    the shell, not against ``~/.env``, whether the CLI loaded the files into
    the process or the factory layered them for a session."""
    from agentao._env import session_env

    monkeypatch.delenv("OPENAI_MODEL")
    user_env.write_text("OPENAI_MODEL=home-model\n", encoding="utf-8")
    root = _repo(tmp_path, dotenv="OPENAI_MODEL=${OPENAI_MODEL:-project-default}\n")
    trusted = decide(root, mode="trusted")
    assert session_env(trusted)["OPENAI_MODEL"] == "project-default"  # nothing loaded yet
    load_env_files(decide(_repo(tmp_path, "other", dotenv="")))  # ~/.env now in os.environ
    assert os.environ["OPENAI_MODEL"] == "home-model"
    assert session_env(trusted)["OPENAI_MODEL"] == "project-default"
    monkeypatch.delenv("OPENAI_MODEL")
    monkeypatch.setattr("agentao._env._USER_FILLED", {})
    load_env_files(trusted)  # the CLI's way
    assert os.environ["OPENAI_MODEL"] == "project-default"


def test_agentao_run_decides_once(tmp_path, monkeypatch, capsys):
    """Review P1-2: the decision the run loads the ``.env`` by is the one
    the factory gets, and the hint reads; the record is not asked again."""
    from agentao.cli import run

    from tests.test_project_trust_t3 import _run_args

    seen = {}
    real_load = load_env_files

    def load(decision):
        seen["load"] = decision
        TrustRecord().revoke(decision.project_root)  # a revoke between two reads
        return real_load(decision)

    def build(**kwargs):
        seen["build"] = kwargs["project_trust"]
        raise ValueError("LLMClient requires a non-empty api_key.")

    monkeypatch.setattr("agentao._env.load_env_files", load)
    monkeypatch.setattr("agentao.embedding.build_from_environment", build)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    root = _repo(tmp_path)
    TrustRecord().allow(root)
    monkeypatch.chdir(root)
    run._execute_with_args(_run_args())
    assert seen["build"] is seen["load"] and seen["load"].trusted
    assert os.environ[PROBE] == "from-project"
    message = json.loads(capsys.readouterr().out)["error"]["message"]
    assert "the project .env was not loaded" not in message


@pytest.mark.parametrize("which", ["project", "user"])
def test_agentao_run_reports_an_unreadable_dotenv_as_json(tmp_path, monkeypatch, capsys, user_env, which):
    """Review P2-1: a ``.env`` that is not UTF-8 fails the run inside the
    JSON envelope, never as a traceback with nothing on stdout."""
    from agentao.cli import run

    from tests.test_project_trust_t3 import _run_args

    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    root = _repo(tmp_path, dotenv="")
    bad = root / ".env" if which == "project" else user_env
    bad.write_bytes(b"OPENAI_MODEL=\xff\xfe\n")
    TrustRecord().allow(root)
    monkeypatch.chdir(root)
    code = run._execute_with_args(_run_args())
    out = json.loads(capsys.readouterr().out)
    assert code == 1 and out["status"] == "error"
    assert out["error"]["message"].startswith("failed to construct agent")


def test_a_reference_takes_the_shells_value_before_the_files_own(tmp_path, monkeypatch):
    """As python-dotenv without override: ``${VAR}`` resolves to the shell's
    value before one set earlier in the same file, loaded or layered."""
    from agentao._env import session_env

    monkeypatch.setenv(OTHER, "from-shell")
    root = _repo(tmp_path, dotenv=f"{OTHER}=from-file\n{PROBE}=${{{OTHER}}}\n")
    trusted = decide(root, mode="trusted")
    assert session_env(trusted)[PROBE] == "from-shell"
    load_env_files(trusted)
    assert os.environ[PROBE] == "from-shell"


# -- review round 3: one resolution per construction, assignment order ---------------

#: The reviewer's case: ``GATEWAY`` is defined after the reference to it.
#: Under the ``GW`` provider, which no test fixture sets as the shell does.
_GATEWAY_PROJECT = ("LLM_PROVIDER=GW\nGW_API_KEY=k\nGW_MODEL=m\n"
                    "GW_BASE_URL=${GATEWAY}\nGATEWAY=https://project.invalid/v1\n")
_GATEWAY_HOME = "GW_BASE_URL=https://home.invalid/v1\n"


def test_the_cli_resolves_the_dotenv_once_as_the_sdk_does(tmp_path, monkeypatch, user_env, real_cli):  # noqa: F811 — pytest fixture injection
    """Review round 3, P1: a reference to a variable defined later in the
    project ``.env`` resolves once. The CLI's agent and its process see the
    same endpoint, and the SDK builds the same."""
    from agentao.embedding import build_from_environment

    user_env.write_text(_GATEWAY_HOME, encoding="utf-8")
    root = _repo(tmp_path, dotenv=_GATEWAY_PROJECT)
    TrustRecord().allow(root)
    cli = real_cli(root)
    assert os.environ["GW_BASE_URL"] == "https://home.invalid/v1"
    assert cli.agent.llm.base_url == "https://home.invalid/v1"
    for name in ("GW_BASE_URL", "GATEWAY", "LLM_PROVIDER", "GW_API_KEY", "GW_MODEL"):
        monkeypatch.delenv(name)
    monkeypatch.setattr("agentao._env._USER_FILLED", {})
    agent = build_from_environment(working_directory=root)
    assert agent.llm.base_url == "https://home.invalid/v1"
    agent.close()


def test_agentao_run_hands_the_factory_the_environment_it_loaded(tmp_path, monkeypatch, capsys, user_env):
    """``agentao run`` loads once and the factory reads that load."""
    from agentao.cli import run

    from tests.test_project_trust_t3 import _run_args

    seen = {}

    def build(**kwargs):
        seen.update(kwargs)
        raise ValueError("stop")

    monkeypatch.setattr("agentao.embedding.build_from_environment", build)
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    user_env.write_text(_GATEWAY_HOME, encoding="utf-8")
    root = _repo(tmp_path, dotenv=_GATEWAY_PROJECT)
    TrustRecord().allow(root)
    monkeypatch.chdir(root)
    run._execute_with_args(_run_args())
    assert seen["environment"]["GW_BASE_URL"] == os.environ["GW_BASE_URL"] \
        == "https://home.invalid/v1"


def test_the_factory_reads_no_dotenv_when_given_the_environment(tmp_path, monkeypatch):
    from agentao.embedding import build_from_environment

    monkeypatch.delenv("OPENAI_MODEL")
    root = _repo(tmp_path, dotenv="OPENAI_MODEL=from-file\n")
    env = dict(os.environ, OPENAI_MODEL="from-caller")
    agent = build_from_environment(working_directory=root, project_trust="trusted", environment=env)
    assert agent.llm.model == "from-caller"
    agent.close()


def test_a_key_assigned_twice_resolves_by_the_assignment_before_the_reference(tmp_path):
    """Review round 3, P2: as python-dotenv, one assignment at a time."""
    from dotenv import dotenv_values

    from agentao._env import session_env

    text = f"{OTHER}=first\n{PROBE}=${{{OTHER}}}\n{OTHER}=last\n"
    root = _repo(tmp_path, dotenv=text)
    trusted = decide(root, mode="trusted")
    expected = dotenv_values(root / ".env")
    assert (expected[PROBE], expected[OTHER]) == ("first", "last")
    env = session_env(trusted)
    assert (env[PROBE], env[OTHER]) == ("first", "last")
    load_env_files(trusted)
    assert (os.environ[PROBE], os.environ[OTHER]) == ("first", "last")
