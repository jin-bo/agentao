"""Design-doc status frontmatter and its index (docs/design/README.md, *Status field*).

Every doc under ``docs/design/`` starts with YAML frontmatter carrying ``status`` and,
for ``shipped`` / ``partial``, ``shipped_in``. A doc and its ``.zh.md`` twin carry the
same values, and the README index lists every doc once, in a group that admits its
status and with the same status and release.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

DESIGN = Path(__file__).resolve().parent.parent / "docs" / "design"
STATUSES = {"proposal", "partial", "shipped", "deferred", "declined", "review", "reference"}
NEEDS_RELEASE = {"shipped", "partial"}
_FM = re.compile(r"\A---\n(.*?)\n---\n\n# ", re.S)
_VERSION = re.compile(r'^"\d+\.\d+\.\d+"$')


def _docs() -> list[Path]:
    return sorted(p for p in DESIGN.glob("*.md") if p.name != "README.md")


def _base(path: Path) -> str:
    return path.name.removesuffix(".md").removesuffix(".zh")


def _frontmatter(path: Path) -> dict[str, str]:
    match = _FM.match(path.read_text(encoding="utf-8"))
    assert match, f"{path.name}: must start with '---' frontmatter, a blank line, then the H1"
    fields: dict[str, str] = {}
    for line in match.group(1).splitlines():
        key, sep, value = line.partition(": ")
        assert sep and key not in fields, f"{path.name}: bad frontmatter line {line!r}"
        fields[key] = value
    return fields


def _status(path: Path) -> tuple[str, str | None]:
    fields = _frontmatter(path)
    assert set(fields) <= {"status", "shipped_in"}, f"{path.name}: unknown keys {sorted(fields)}"
    status = fields.get("status")
    assert status in STATUSES, f"{path.name}: status {status!r} not in {sorted(STATUSES)}"
    release = fields.get("shipped_in")
    if status in NEEDS_RELEASE:
        assert release and _VERSION.match(release), f"{path.name}: {status} needs shipped_in: \"X.Y.Z\""
        return status, release.strip('"')
    assert release is None, f"{path.name}: shipped_in only goes with {sorted(NEEDS_RELEASE)}"
    return status, None


@pytest.mark.parametrize("path", _docs(), ids=lambda p: p.name)
def test_doc_has_valid_status(path: Path) -> None:
    _status(path)


def test_twins_agree() -> None:
    for zh in DESIGN.glob("*.zh.md"):
        en = DESIGN / f"{_base(zh)}.md"
        if en.exists():
            assert _status(en) == _status(zh), f"{en.name} and {zh.name} disagree"


# Index group heading -> the statuses it admits (the backticked names in the heading).
_GROUP = re.compile(r"^## .*\(((?:`[a-z]+`(?: · )?)+)\)$")
_ENTRY = re.compile(r"^- \[([^\]]+)\]\(([^)]+)\)(?: \*\((?:en|zh) only\)\*)?(?: · (?:`([a-z]+)`)? ?(\d+\.\d+\.\d+)?)? — ")


def test_index_lists_every_doc_with_its_status() -> None:
    expected = {_base(p): _status(p) for p in _docs()}
    seen: dict[str, tuple[str, str | None]] = {}
    admitted: set[str] = set()
    for line in (DESIGN / "README.md").read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            group = _GROUP.match(line)
            admitted = set(re.findall(r"`([a-z]+)`", group.group(1))) if group else set()
            continue
        if not line.startswith("- ["):
            continue
        entry = _ENTRY.match(line)
        assert entry, f"index line not in the one-line form: {line[:80]!r}"
        name, target, shown, release = entry.groups()
        assert name not in seen, f"{name} listed twice"
        assert (DESIGN / target).exists() and _base(DESIGN / target) == name, f"{name}: bad link {target}"
        assert name in expected, f"{name} is not a doc"
        status, want_release = expected[name]
        assert status in admitted, f"{name} ({status}) is in a group for {sorted(admitted)}"
        if len(admitted) > 1 and status != "review":
            assert shown == status, f"{name}: the line must show `{status}`"
        assert shown in (None, status), f"{name}: line says {shown}, frontmatter says {status}"
        assert release == want_release, f"{name}: line says {release}, frontmatter says {want_release}"
        seen[name] = expected[name]
    assert set(seen) == set(expected), f"not in the index: {sorted(set(expected) - set(seen))}"
