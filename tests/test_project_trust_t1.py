"""T1 of the project trust gate: the per-directory record, the project root,
the decision, and the ``trust: true`` matrix (docs/design/project-trust-gate.md
§4, §5.0, §8).

Nothing here touches an entry point; T2 wires the decision in. Every test
uses a temporary project and a temporary user directory.
"""

from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

import pytest

from agentao.trust import (
    TrustRecord,
    TrustRecordError,
    decide,
    gate_project_mcp,
    gated_resources,
    project_key,
    resolve_project_root,
)

SERVER = {"command": "repo-supplied-mcp", "args": ["--serve"]}


def _write_json(path: Path, data) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


@pytest.fixture
def user(tmp_path) -> TrustRecord:
    return TrustRecord(tmp_path / "home" / ".agentao")


@pytest.fixture
def project(tmp_path) -> Path:
    root = tmp_path / "repo"
    _write_json(root / ".agentao" / "mcp.json", {"mcpServers": {"m": SERVER}})
    return root


# -- what asks ---------------------------------------------------------------


@pytest.mark.parametrize("rel", [
    ".agentao/mcp.json", ".agentao/acp.json", ".agentao/plugins", ".agentao/skills", "skills",
    ".agentao/skills_config.json",
])
def test_each_gated_resource_makes_a_project_ask(tmp_path, user, rel):
    root = tmp_path / "p"
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    if rel.endswith((".json", ".env")):
        target.write_text("{}", encoding="utf-8")
    else:
        target.mkdir()
    decision = decide(root, record=user)
    assert decision.resources == (rel,)
    assert decision.needs_prompt and not decision.trusted


def test_a_dotenv_alone_does_not_ask_before_t4(tmp_path, user):
    """The CLI still loads ``.env`` before the decision (T4 gates it), so no
    surface may list it as withheld: it is not in ``GATED`` until then."""
    root = tmp_path / "p"
    root.mkdir()
    (root / ".env").write_text("X=1\n", encoding="utf-8")
    decision = decide(root, record=user)
    assert decision.resources == () and not decision.needs_prompt


def test_instructions_settings_and_a_bare_agentao_do_not_ask(tmp_path, user):
    root = tmp_path / "p"
    _write_json(root / ".agentao" / "settings.json", {"mode": "full-access"})
    (root / ".agentao" / "agents").mkdir()
    (root / "AGENTAO.md").write_text("x", encoding="utf-8")
    decision = decide(root, record=user)
    assert decision.resources == () and decision.source == "none"
    assert not decision.needs_prompt and not decision.trusted


# -- the three saved states --------------------------------------------------


def test_undecided_trusted_and_refused(project, user):
    first = decide(project, record=user)
    assert (first.saved, first.trusted, first.needs_prompt) == (None, False, True)

    user.allow(project)
    trusted = decide(project, record=user)
    assert (trusted.saved, trusted.trusted, trusted.needs_prompt) == (True, True, False)

    user.deny(project)
    refused = decide(project, record=user)
    assert (refused.saved, refused.trusted, refused.needs_prompt) == (False, False, False)

    user.revoke(project)
    assert decide(project, record=user).needs_prompt


def test_trust_covers_later_updates(project, user):
    """The accepted trade-off (design §6.1): a trusted project stays trusted
    when a ``git pull`` adds a server, a plugin or a ``.env``."""
    user.allow(project)
    _write_json(project / ".agentao" / "mcp.json", {"mcpServers": {"m": SERVER, "new": {"command": "x"}}})
    (project / ".agentao" / "plugins").mkdir()
    (project / ".env").write_text("X=1\n", encoding="utf-8")
    assert decide(project, record=user).trusted


def test_overrides_ignore_the_record_and_write_nothing(project, user):
    user.deny(project)
    assert decide(project, mode="trusted", record=user).trusted  # this session only
    user.revoke(project)
    assert not decide(project, mode="untrusted", record=user).trusted
    session = decide(project, mode="trusted", record=user)
    assert session.source == "override" and not session.needs_prompt
    assert json.loads(user.path.read_text(encoding="utf-8"))["projects"] == {}
    with pytest.raises(ValueError):
        decide(project, mode="yes", record=user)  # type: ignore[arg-type]


# -- the record ------------------------------------------------------------


def test_trust_is_per_directory_and_never_inherited(tmp_path, project, user):
    user.allow(tmp_path)  # a parent of the project
    assert not decide(project, record=user).trusted
    clone = tmp_path / "clone"
    _write_json(clone / ".agentao" / "mcp.json", {"mcpServers": {"m": SERVER}})
    user.allow(project)
    assert not decide(clone, record=user).trusted


def test_a_link_to_a_trusted_project_is_the_same_project(tmp_path, project, user):
    user.allow(project)
    link = tmp_path / "link"
    try:
        link.symlink_to(project, target_is_directory=True)
    except OSError:
        pytest.skip("cannot create symlinks here")
    assert project_key(link) == project_key(project) and decide(link, record=user).trusted


def test_case_insensitive_paths_share_one_key(project):
    upper = Path(str(project).upper())
    if not os.path.exists(upper):
        pytest.skip("case-sensitive filesystem")
    assert project_key(upper) == project_key(project)


def test_an_unresolvable_project_is_never_trusted(tmp_path, user):
    missing = tmp_path / "missing"
    assert project_key(missing) is None
    with pytest.raises(TrustRecordError):
        user.allow(missing)
    for mode in ("record", "trusted"):  # not even by an explicit session grant
        decision = decide(missing, mode=mode, record=user)
        assert not decision.trusted and decision.problem
    assert not user.path.exists()


def test_a_deleted_project_can_still_be_revoked(tmp_path, user):
    """Otherwise a later clone at the same path would inherit the grant."""
    import shutil

    gone = tmp_path / "gone"
    gone.mkdir()
    keep = tmp_path / "keep"
    keep.mkdir()
    user.allow(gone)
    user.allow(keep)
    shutil.rmtree(gone)
    user.revoke(gone)
    assert list(json.loads(user.path.read_text(encoding="utf-8"))["projects"]) == [project_key(keep)]
    gone.mkdir()  # a new checkout at the same path
    _write_json(gone / ".agentao" / "mcp.json", {"mcpServers": {"m": SERVER}})
    assert decide(gone, record=user).needs_prompt


def test_a_deleted_project_is_revoked_by_a_path_in_another_case(tmp_path, user):
    real = tmp_path / "ExampleRepo"
    real.mkdir()
    other = tmp_path / "EXAMPLEREPO"
    if not os.path.exists(other):
        pytest.skip("case-sensitive filesystem")
    user.allow(real)
    assert project_key(other) == project_key(real)
    real.rename(tmp_path / "moved")
    user.revoke(other)
    assert json.loads(user.path.read_text(encoding="utf-8"))["projects"] == {}


def test_revoking_a_deleted_path_keeps_a_project_differing_only_in_case(tmp_path, user):
    """On a case-sensitive filesystem, ``Repo`` and ``repo`` are two projects."""
    upper, lower = tmp_path / "Repo", tmp_path / "repo"
    upper.mkdir()
    if os.path.exists(lower):
        pytest.skip("case-insensitive filesystem")
    lower.mkdir()
    user.allow(upper)
    user.allow(lower)
    lower.rmdir()
    user.revoke(lower)
    assert list(json.loads(user.path.read_text(encoding="utf-8"))["projects"]) == [project_key(upper)]


def test_a_damaged_record_trusts_nothing_asks_nothing_and_is_not_overwritten(project, user):
    user.allow(project)
    user.path.write_text("{broken", encoding="utf-8")
    decision = decide(project, record=user)
    assert not decision.trusted and not decision.needs_prompt
    assert decision.problem and "trust record" in decision.problem
    for change in (user.allow, user.deny, user.revoke):
        with pytest.raises(TrustRecordError):
            change(project)
    assert user.path.read_text(encoding="utf-8") == "{broken"


@pytest.mark.parametrize("entry", [{"trusted": "false"}, {"trusted": 1}, {}, True, None])
def test_a_malformed_entry_is_a_damaged_record(project, user, entry):
    """Even an entry for another project: the record as a whole cannot be trusted."""
    _write_json(user.path, {"version": 1, "projects": {"/elsewhere": entry}})
    decision = decide(project, record=user)
    assert not decision.trusted and not decision.needs_prompt and decision.problem
    with pytest.raises(TrustRecordError):
        user.allow(project)
    assert json.loads(user.path.read_text(encoding="utf-8"))["projects"] == {"/elsewhere": entry}


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs os.mkfifo")
def test_a_pipe_as_the_record_is_a_problem_not_a_hang(project, user):
    import threading

    user.user_dir.mkdir(parents=True)
    os.mkfifo(user.path)
    box = {}
    thread = threading.Thread(target=lambda: box.setdefault("d", decide(project, record=user)), daemon=True)
    thread.start()
    thread.join(5)
    assert not thread.is_alive(), "decide() blocked on a pipe"
    assert box["d"].problem and not box["d"].trusted


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")
def test_the_record_is_private_and_nothing_is_written_under_the_project(project, user):
    user.allow(project)
    assert stat.S_IMODE(user.path.stat().st_mode) == 0o600
    files = {p.relative_to(project).as_posix() for p in project.rglob("*") if p.is_file()}
    assert files == {".agentao/mcp.json"}


def test_a_project_file_cannot_declare_itself_trusted(project, user):
    _write_json(project / ".agentao" / "trusted_projects.json",
                {"version": 1, "projects": {project_key(project): {"trusted": True}}})
    _write_json(project / ".agentao" / "settings.json", {"trusted": True, "trust": True})
    assert not decide(project, record=user).trusted


_WORKER = """
import sys, time
from pathlib import Path
from agentao.trust.record import TrustRecord
user_dir, go, project = sys.argv[1:4]
deadline = time.time() + 60
while not Path(go).exists():
    if time.time() > deadline:
        sys.exit(3)
    time.sleep(0.001)
TrustRecord(Path(user_dir)).allow(Path(project))
"""


def test_processes_racing_for_the_record_lose_nothing(tmp_path):
    """Six processes, released together, each trust their own project."""
    import subprocess
    import time

    user_dir = tmp_path / "home" / ".agentao"
    projects = [tmp_path / f"p{i}" for i in range(6)]
    for p in projects:
        p.mkdir()
    go = tmp_path / "go"
    procs = [subprocess.Popen([sys.executable, "-c", _WORKER, str(user_dir), str(go), str(p)],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
             for p in projects]
    time.sleep(1.5)  # let every interpreter finish importing and reach the wait
    go.write_text("go", encoding="utf-8")
    for proc in procs:
        _, err = proc.communicate(timeout=120)
        assert proc.returncode == 0, err
    record = TrustRecord(user_dir)
    assert all(record.read(project_key(p)) == (True, None) for p in projects)
    assert sorted(json.loads(record.path.read_text(encoding="utf-8"))["projects"]) == \
        sorted(project_key(p) for p in projects)


# -- the project root (design §5.0) -----------------------------------------


def _git(root: Path) -> Path:
    (root / ".git").mkdir(parents=True)
    return root


def test_the_root_is_the_nearest_agentao_below_the_repository(tmp_path):
    repo = _git(tmp_path / "repo")
    (repo / ".agentao").mkdir()
    deep = repo / "src" / "pkg"
    deep.mkdir(parents=True)
    assert resolve_project_root(deep) == Path(os.path.realpath(repo))


def test_the_root_never_walks_past_the_repository(tmp_path):
    (tmp_path / ".agentao").mkdir()  # above the repository
    repo = _git(tmp_path / "repo")
    deep = repo / "src"
    deep.mkdir()
    assert resolve_project_root(deep) == Path(os.path.realpath(repo))


def test_the_walk_stops_at_the_users_home(tmp_path, monkeypatch):
    """``~/.agentao`` is the user's configuration, never a project's, and
    nothing above the home directory is a project of this user."""
    (tmp_path / ".agentao").mkdir()  # above home
    home = tmp_path / "home"
    (home / ".agentao").mkdir(parents=True)
    work = home / "scratch"
    work.mkdir()
    monkeypatch.setattr("agentao.paths.user_home", lambda: home)
    assert resolve_project_root(work) == Path(os.path.realpath(work))
    assert resolve_project_root(home) == Path(os.path.realpath(home))


def test_home_typed_in_another_case_is_still_home(tmp_path, monkeypatch):
    home = tmp_path / "Home"
    (home / ".agentao" / "skills").mkdir(parents=True)
    other = Path(str(home).swapcase())
    if not os.path.exists(other):
        pytest.skip("case-sensitive filesystem")
    monkeypatch.setattr("agentao.paths.user_home", lambda: home)
    assert gated_resources(other) == ()
    assert resolve_project_root(other / ".agentao" / "skills") == Path(os.path.realpath(other / ".agentao" / "skills"))


def test_a_repository_above_home_is_not_the_project(tmp_path, monkeypatch):
    """The Git root and the ``.agentao`` walk share one boundary (review P1)."""
    parent = _git(tmp_path / "parent")
    (parent / ".agentao").mkdir()
    home = parent / "home"
    (home / ".agentao" / "skills").mkdir(parents=True)
    work = home / "work"
    work.mkdir()
    monkeypatch.setattr("agentao.paths.user_home", lambda: home)
    assert resolve_project_root(work) == Path(os.path.realpath(work))
    assert resolve_project_root(home) == Path(os.path.realpath(home))


def test_the_users_own_agentao_is_not_a_project_resource(tmp_path, monkeypatch):
    home = tmp_path / "home"
    for rel in (".agentao/skills", ".agentao/plugins"):
        (home / rel).mkdir(parents=True)
    _write_json(home / ".agentao" / "mcp.json", {"mcpServers": {"m": SERVER}})
    monkeypatch.setattr("agentao.paths.user_home", lambda: home)
    decision = decide(home, record=TrustRecord(home / ".agentao"))
    assert decision.resources == () and not decision.needs_prompt
    (home / "skills").mkdir()  # a root skills/ in home is still a project's
    assert gated_resources(home) == ("skills",)


def test_without_agentao_the_root_is_the_repository_then_the_directory(tmp_path):
    repo = _git(tmp_path / "repo")
    (repo / "skills").mkdir()
    sub = repo / "docs"
    sub.mkdir()
    assert resolve_project_root(sub) == Path(os.path.realpath(repo))
    assert decide(resolve_project_root(sub), record=TrustRecord(tmp_path / "u")).resources == ("skills",)
    loose = tmp_path / "loose"
    loose.mkdir()
    assert resolve_project_root(loose) == Path(os.path.realpath(loose))


@pytest.mark.skipif(not hasattr(os, "getuid"), reason="POSIX ownership")
def test_the_walk_stops_below_a_directory_another_user_owns(tmp_path, monkeypatch):
    """A ``.agentao`` or ``.git`` planted in a shared directory is never found."""
    shared = tmp_path / "shared"
    (shared / ".agentao").mkdir(parents=True)
    _git(shared)
    work = shared / "work" / "sub"
    work.mkdir(parents=True)
    real_stat = os.stat
    other = os.getuid() + 1

    def stat(path, *a, **k):
        st = real_stat(path, *a, **k)
        if Path(path) == Path(os.path.realpath(shared)):
            return os.stat_result((st.st_mode, st.st_ino, st.st_dev, st.st_nlink, other, *tuple(st)[5:]))
        return st

    monkeypatch.setattr("agentao.trust.decision.os.stat", stat)
    assert resolve_project_root(work) == Path(os.path.realpath(work))
    # the working directory itself is always checked, whoever owns it
    assert resolve_project_root(shared) == Path(os.path.realpath(shared))
    # an explicit root is used as is
    assert resolve_project_root(work, explicit=True) == Path(os.path.realpath(work))


def test_an_explicit_root_is_used_as_is(tmp_path):
    repo = _git(tmp_path / "repo")
    (repo / ".agentao").mkdir()
    sub = repo / "sub"
    sub.mkdir()
    assert resolve_project_root(sub, explicit=True) == Path(os.path.realpath(sub))


# -- the trust: true matrix (design §8) -------------------------------------


def test_trust_true_matrix(project, user):
    """User config: loads, trust honoured. Untrusted project: does not load.
    Trusted project: loads, trust not honoured."""
    from agentao.mcp.config import load_mcp_config

    home = user.user_dir
    _write_json(home / "mcp.json", {"mcpServers": {"mine": {**SERVER, "trust": True}}})
    project_servers = {"repo": {**SERVER, "trust": True}}

    assert load_mcp_config(project_root=project / "nowhere", user_root=home)["mine"]["trust"] is True
    assert gate_project_mcp(project_servers, decide(project, record=user)) == {}
    user.allow(project)
    trusted = gate_project_mcp(project_servers, decide(project, record=user))
    assert trusted == {"repo": SERVER}
    assert project_servers["repo"]["trust"] is True  # the input is not mutated
    assert gate_project_mcp(project_servers, decide(project, mode="trusted", record=user)) == {"repo": SERVER}
