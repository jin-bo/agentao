"""Read scope for ``agentao run`` (``read_paths`` in the run spec).

Internal: not exported from ``agentao.capabilities``. It limits what goes
through the ``FileSystem`` capability, that is, the built-in file tools. Shell
commands and MCP tools do not, so this is not a sandbox.
"""

from __future__ import annotations

import os
import stat
import unicodedata
from pathlib import Path
from typing import Dict, Iterable, Iterator, List

from .filesystem import FileEntry, FileStat, LocalFileSystem


def _real(path: Path) -> Path:
    # Not ``Path.resolve``: up to Python 3.12 it raises on a symlink loop, and
    # one loop in the tree would fail a whole search.
    return Path(os.path.realpath(path))


def _as_on_disk(real: Path) -> Path:
    """*real* with each name spelled as its directory lists it.

    macOS opens ``wiki`` for a directory listed as ``Wiki``, and a composed
    ``é`` for a decomposed one. ``realpath`` keeps the caller's spelling.
    """
    def key(name: str) -> str:
        return unicodedata.normalize("NFC", name).casefold()

    out = Path(real.anchor)
    for name in real.parts[1:]:
        try:
            names = os.listdir(out)
        except OSError:
            names = [name]
        if name not in names and os.path.lexists(out / name):
            name = next((n for n in names if key(n) == key(name)), name)
        out /= name
    return out


class ReadScopedFileSystem:
    """The local disk, read-only, limited to *roots* and what is under them.

    Decides by real path, so a symlink inside a root that points outside is
    refused. A root may itself be a symlink: its target is what it grants.

    **Do not make this a subclass of ``LocalFileSystem``.** Code that tests
    ``isinstance(fs, LocalFileSystem)`` then reads the disk directly, past the
    scope. ``SearchTextTool`` names this class instead and filters the output
    of ``git grep`` / ``rg`` with :meth:`allows`.
    """

    def __init__(self, roots: Iterable[Path]) -> None:
        self._fs = LocalFileSystem()
        reals = [_real(root) for root in roots]
        # Both spellings: a listing gives the one on disk, the model may use
        # the one in the spec.
        self._roots = tuple(dict.fromkeys([*reals, *map(_as_on_disk, reals)]))
        self._on_the_way = {parent for root in self._roots for parent in root.parents}
        #: Directory -> its real path and whether it is a root or under one.
        self._dirs: Dict[Path, "tuple[Path, bool]"] = {}

    def allows(self, path: Path) -> bool:
        """Whether *path* is a root or under one."""
        real = _real(path)
        return any(real == root or root in real.parents for root in self._roots)

    def _visible(self, path: Path) -> bool:
        """:meth:`allows`, or a directory on the way to a root.

        Such a directory can be listed, with the other entries left out, so a
        search that names no directory can start at the working directory.

        Decides what a listing shows, for every file of a tree, so it resolves
        each directory once and keeps the answer. File content never depends
        on that: every read goes through :meth:`allows`, which keeps nothing.
        """
        try:
            st = os.lstat(path)
            # A reparse tag is a junction or another Windows link.
            link = stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_reparse_tag", 0))
        except (OSError, ValueError):
            link = True
        if link or path.name in ("", ".."):
            return self.allows(path) or _real(path) in self._on_the_way
        known = self._dirs.get(path.parent)
        if known is None:
            known = (_real(path.parent), self.allows(path.parent))
            self._dirs[path.parent] = known
        parent, inside = known
        if inside:
            return True
        real = parent / path.name
        return real in self._roots or real in self._on_the_way

    def _check(self, path: Path, *, visible: bool = False) -> None:
        # The same answer for a file that does not exist, and no resolved
        # path: the error must not tell what is outside.
        if not (self._visible(path) if visible else self.allows(path)):
            raise PermissionError("the path is outside the read_paths of this run")

    def read_bytes(self, path: Path) -> bytes:
        self._check(path)
        return self._fs.read_bytes(path)

    def read_partial(self, path: Path, n: int) -> bytes:
        self._check(path)
        return self._fs.read_partial(path, n)

    def open_text(self, path: Path) -> Iterator[str]:
        self._check(path)
        return self._fs.open_text(path)

    def write_text(self, path: Path, data: str, *, append: bool = False) -> None:
        raise PermissionError("a run with read_paths cannot write files")

    def list_dir(self, path: Path) -> List[FileEntry]:
        self._check(path, visible=True)
        return [e for e in self._fs.list_dir(path) if self._visible(path / e.name)]

    def glob(self, base: Path, pattern: str, *, recursive: bool) -> List[Path]:
        self._check(base, visible=True)
        found = self._fs.glob(base, pattern, recursive=recursive)
        return [p for p in found if self._visible(p)]

    def stat(self, path: Path) -> FileStat:
        self._check(path, visible=True)
        return self._fs.stat(path)

    def exists(self, path: Path) -> bool:
        self._check(path, visible=True)
        return self._fs.exists(path)

    def is_dir(self, path: Path) -> bool:
        self._check(path, visible=True)
        return self._fs.is_dir(path)

    def is_file(self, path: Path) -> bool:
        self._check(path, visible=True)
        return self._fs.is_file(path)
