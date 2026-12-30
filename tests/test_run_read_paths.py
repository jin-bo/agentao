"""``read_paths`` in the ``agentao run`` spec.

The real CLI parser, pipeline and factory; only ``Agentao.chat`` is replaced,
by calls to the file tools the run registered.
"""

from __future__ import annotations

import io
import json
import os
import shutil
import subprocess
import sys

import pytest

from agentao.agent import Agentao
from agentao.capabilities import LocalFileSystem
from agentao.capabilities.read_scope import ReadScopedFileSystem
from agentao.cli import run
from agentao.tools import search

pytestmark = pytest.mark.usefixtures("isolated_cwd")
posix_names = pytest.mark.skipif(
    sys.platform == "win32", reason="needs symlinks, and ':' and LF in names",
)


@pytest.fixture
def kb(tmp_path):
    root = tmp_path / "kb"
    for name in ("wiki", "raw", "private"):
        (root / name).mkdir(parents=True)
        (root / name / "page.md").write_text(f"needle {name}\n", encoding="utf-8")
    (root / ".env").write_text("needle SECRET\n", encoding="utf-8")
    (tmp_path / "outside.md").write_text("needle OUTSIDE\n", encoding="utf-8")
    return root


def _run(monkeypatch, capsys, kb, calls=(), *, code=0, **spec):
    """Run once; the results of *calls*, made inside the turn."""
    out: list = []

    def chat(self, prompt, *args, **kwargs):
        out.extend(self.tools.get(name).execute(**kw) for name, kw in calls)
        return "done"

    monkeypatch.setattr(Agentao, "chat", chat)
    spec = {"prompt": "hi", "cwd": str(kb), "permission_mode": "read-only", **spec}
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(spec)))
    capsys.readouterr()
    assert run.execute(["--format", "json"]) == code
    return out if code == 0 else json.loads(capsys.readouterr().out)["error"]


def _search(fs, root, **kwargs) -> str:
    tool = search.SearchTextTool()
    tool.filesystem, tool.working_directory = fs, root
    return tool.execute(**{"pattern": "needle", **kwargs})


@pytest.fixture(params=["git", "rg", "python"])
def engine(request, kb, monkeypatch):
    """Make the search tool use one engine, and fail if it falls through."""
    def unreachable(*args, **kwargs):
        raise AssertionError("the search fell through to a slower engine")

    if request.param != "python":
        if shutil.which(request.param) is None:
            pytest.skip(f"{request.param} is not installed")
        monkeypatch.setattr(ReadScopedFileSystem, "glob", unreachable)
    if request.param == "git":
        subprocess.run(["git", "init", "-q"], cwd=kb, check=True)
        monkeypatch.setattr(search.SearchTextTool, "_ripgrep", unreachable)
    else:
        monkeypatch.setattr(search.SearchTextTool, "_is_git_repo", lambda *a: False)
    if request.param == "python":
        monkeypatch.setattr(search, "_find_executable", lambda name: None)
    return request.param


def test_run_limits_every_file_tool(monkeypatch, capsys, kb):
    read, listed, nested, found, hits, outside, inside = _run(
        monkeypatch, capsys, kb, read_paths=["wiki", str(kb / "raw")], calls=[
            ("read_file", {"file_path": ".env"}),
            ("list_directory", {}),
            ("list_directory", {"recursive": True}),
            ("glob", {"pattern": "**/*"}),
            ("search_file_content", {"pattern": "needle"}),
            ("search_file_content", {"pattern": "needle", "directory": "private"}),
            ("read_file", {"file_path": "wiki/page.md"}),
        ])
    assert "outside the read_paths" in read and "outside the read_paths" in outside
    assert "needle wiki" in inside
    for text in (listed, nested, found, hits):
        assert "wiki" in text and "raw" in text
        assert "private" not in text and ".env" not in text
    assert hits.startswith("Found 2 match(es)")


def test_empty_list_allows_nothing(monkeypatch, capsys, kb):
    results = _run(monkeypatch, capsys, kb, read_paths=[], calls=[
        ("read_file", {"file_path": "wiki/page.md"}),
        ("list_directory", {}),
        ("glob", {"pattern": "**/*"}),
        ("search_file_content", {"pattern": "needle"}),
    ])
    assert all("outside the read_paths" in r for r in results)


def test_omitted_means_no_limit(monkeypatch, capsys, kb):
    [text] = _run(monkeypatch, capsys, kb, calls=[("read_file", {"file_path": ".env"})])
    assert "SECRET" in text


@pytest.mark.parametrize("spec", [
    {"read_paths": None},  # a bare ``read_paths:`` in YAML
    {"read_paths": [" "]},
    {"read_paths": "wiki"},
    {"read_paths": ["wiki"], "permission_mode": "workspace-write"},
    {"read_paths": ["wiki"], "permission_mode": "plan"},
])
def test_invalid_spec(monkeypatch, capsys, kb, spec):
    error = _run(monkeypatch, capsys, kb, code=run.EXIT_INVALID_USAGE, **spec)
    assert error["type"] == "invalid_spec" and "read_paths" in error["message"]


def test_is_not_a_local_filesystem():
    # Else an ``isinstance`` gate reads the disk directly, past the scope.
    assert not issubclass(ReadScopedFileSystem, LocalFileSystem)


@posix_names
def test_decides_by_real_path(kb, tmp_path):
    (kb / "wiki" / "link.md").symlink_to(tmp_path / "outside.md")
    (kb / "wiki" / "loop").symlink_to(kb / "wiki" / "loop")
    (tmp_path / "store").mkdir()
    (kb / "linked").symlink_to(tmp_path / "store")
    fs = ReadScopedFileSystem([kb / "wiki", kb / "linked"])
    assert fs.allows(kb / "wiki" / "page.md")
    assert fs.allows(tmp_path / "store" / "x.md")  # a root may be a link
    assert not fs.allows(kb / "wiki" / "link.md")
    assert not fs.allows(kb / "wiki" / ".." / ".env")
    assert not fs.allows(kb / "wiki2")
    assert {e.name for e in fs.list_dir(kb / "wiki")} == {"page.md", "loop"}
    with pytest.raises(PermissionError):
        fs.write_text(kb / "wiki" / "page.md", "x")


@pytest.mark.parametrize("on_disk, in_spec", [("Notes", "notes"), ("e\u0301", "\u00e9")])
def test_root_spelled_unlike_the_disk(engine, kb, on_disk, in_spec):
    (kb / on_disk).mkdir()
    (kb / on_disk / "page.md").write_text("needle\n", encoding="utf-8")
    if not (kb / in_spec).exists():
        pytest.skip("the disk tells the two spellings apart")
    fs = ReadScopedFileSystem([kb / in_spec])
    assert [e.name for e in fs.list_dir(kb)] == [on_disk]
    assert fs.allows(kb / in_spec / "page.md") and not fs.allows(kb / "wiki")
    assert _search(fs, kb).startswith("Found 1 match(es)")


@posix_names
def test_search_engines_leak_nothing(engine, kb, tmp_path):
    (kb / "wiki" / "link.md").symlink_to(tmp_path / "outside.md")
    # Names that a split at the first ":" or at each LF reads as ``wiki``.
    for name in ("wiki:x", "evil\nwiki", "evil\rwiki"):
        (kb / name).mkdir()
        (kb / name / "page.md").write_text("needle SECRET\n", encoding="utf-8")
    (kb / "raw" / "中文:1.md").write_text("a\nneedle 知识:库\r\n", encoding="utf-8")
    fs = ReadScopedFileSystem([kb / "wiki", kb / "raw"])

    lines = _search(fs, kb).splitlines()
    assert lines[0] == "Found 3 match(es):"
    space = " " if engine == "python" else ""
    assert sorted(ln.removeprefix("./") for ln in lines[2:]) == sorted([
        f"raw/page.md:1:{space}needle raw",
        f"raw/中文:1.md:2:{space}needle 知识:库",
        f"wiki/page.md:1:{space}needle wiki",
    ])
    for pattern in (".env", "private/*", "wiki:x/*", "evil*/*", "**/link.md"):
        assert _search(fs, kb, file_pattern=pattern).startswith("No matches found")


@pytest.mark.skipif(sys.platform != "linux", reason="needs names that are not UTF-8")
def test_search_judges_an_undecodable_name(engine, kb):
    bad = os.fsencode(kb) + b"/evil\xff\nwiki"
    os.mkdir(bad)
    with open(bad + b"/page.md", "wb") as f:
        f.write(b"needle SECRET\n")
    (kb / "wiki" / "latin.md").write_bytes(b"needle \xe9\n")
    text = _search(ReadScopedFileSystem([kb / "wiki"]), kb)
    assert "wiki/page.md" in text and "SECRET" not in text
    text.encode("utf-8")


def test_git_config_does_not_change_the_paths(kb, monkeypatch):
    if shutil.which("git") is None:
        pytest.skip("git is not installed")
    top = kb.parent
    subprocess.run(["git", "init", "-q"], cwd=top, check=True)
    for key in ("grep.fullName", "grep.column"):
        subprocess.run(["git", "config", key, "true"], cwd=top, check=True)
    (top / "wiki").mkdir()
    (top / "wiki" / "page.md").write_text("needle SECRET\n", encoding="utf-8")
    monkeypatch.setattr(search, "_find_executable", lambda name: None)
    fs = ReadScopedFileSystem([kb / "wiki"])
    assert _search(fs, kb).endswith("\n\nwiki/page.md:1:needle wiki")
    assert _search(fs, kb, file_pattern=":/wiki/*").startswith("No matches found")


@posix_names
def test_binary_notice_does_not_hide_the_next_file(engine, kb):
    # rg prints a line with no NUL after a match in a binary file.
    for i in range(4):
        (kb / "raw" / f"{i}.bin").write_bytes(b"needle x\n" + b"y" * 100_000 + b"\0\n")
    (kb / "raw" / "z.md").write_text("needle z\n", encoding="utf-8")
    text = _search(ReadScopedFileSystem([kb / "raw"]), kb)
    assert "raw/z.md:1:" in text and "raw/page.md:1:" in text
