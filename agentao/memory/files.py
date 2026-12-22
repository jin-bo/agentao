"""Long-term memory as two Markdown files: ``user.md`` and the project's file.

Design: ``docs/design/file-based-memory.md`` §4.1–§4.3, §4.9. The model reads
and writes them with ``read_file``, ``write_file`` and ``replace``; there is no
memory tool. This module knows the paths, creates the directories, reads the
files for the prompt and renders them with their instructions.

Kept import-light: standard library only at import time.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, List, Optional, Set, Tuple
from xml.sax.saxutils import escape

from .summaries import _make_private_dirs, is_default_filesystem, project_stem

logger = logging.getLogger(__name__)

#: Bytes of one memory file the prompt shows. Past it the file is cut at the
#: last complete line, followed by a note asking the model to consolidate.
MEMORY_FILE_MAX_BYTES = 4096

#: Bytes read past the cap. A file with no complete line in its first
#: ``MEMORY_FILE_MAX_BYTES`` is redacted over this much more before it is cut,
#: so the cut cannot split a secret into a fragment the patterns miss (§4.9).
_REDACT_MARGIN_BYTES = 1024

#: The tools whose ``file_path`` may name a memory file outside the workspace.
MEMORY_WRITE_TOOLS = ("write_file", "replace")


@dataclass(frozen=True)
class MemoryFile:
    """One memory file as the prompt shows it."""

    scope: str  # "user" or "project"
    path: Path
    text: str = ""
    truncated: bool = False
    symlink: bool = False


def resolve_memory_root(memory_dir: Any, working_directory: Path) -> Optional[Path]:
    """The absolute memory root for ``memory_dir=``, or ``None`` (memory off).

    A relative path is taken from ``working_directory``. Not resolved: the
    prompt names the files under the root as given, so a symlinked memory
    directory keeps its spelling (§4.2).
    """
    if memory_dir is None:
        return None
    if not isinstance(memory_dir, (str, os.PathLike)):
        raise TypeError(
            f"memory_dir must be a path or None, got {type(memory_dir).__name__}"
        )
    if not os.fspath(memory_dir):
        # ``Path("")`` is ``.``: an empty value would put the memory files,
        # their ``projects/`` directory and the summaries in the workspace.
        raise ValueError("memory_dir must not be empty; pass None to turn memory off")
    root = Path(memory_dir).expanduser()
    if not root.is_absolute():
        root = Path(working_directory) / root
    return Path(os.path.normpath(root))


def _trim_partial_utf8(data: bytes) -> bytes:
    """``data`` without a UTF-8 sequence that a byte cut left incomplete at its end."""
    # A lead byte is at most 3 bytes back from the end of a cut sequence.
    for back in range(1, min(4, len(data)) + 1):
        byte = data[-back]
        if byte < 0x80:
            return data  # ASCII: nothing open
        if byte >= 0xC0:  # the lead byte of the last sequence
            need = 2 if byte < 0xE0 else 3 if byte < 0xF0 else 4
            return data if back >= need else data[:-back]
    return data


def _case_insensitive_at(path: Path) -> bool:
    from ..trust.record import _case_insensitive

    # ``Path.exists`` raises on ``EACCES``; memory must never stop a start,
    # and a case-sensitive answer only makes a mismatched spelling ask.
    try:
        probe = path
        while not probe.exists() and probe != probe.parent:
            probe = probe.parent
        return _case_insensitive(probe)
    except OSError:
        return False


class MemoryFiles:
    """The memory root of one agent and its two Markdown files.

    ``project_path`` is ``None`` when the project root has no project key;
    only ``user.md`` is available then. ``filesystem`` is the agent's: the
    files are read through it, and only the default local filesystem gets the
    ``0700`` directories and the symlink check.
    """

    def __init__(
        self,
        root: Path,
        project_root: Optional[Path],
        filesystem: Any = None,
    ) -> None:
        self.root = Path(root)
        self.user_path = self.root / "user.md"
        stem = project_stem(project_root) if project_root is not None else None
        self.project_path: Optional[Path] = (
            self.root / "projects" / f"{stem}.md" if stem is not None else None
        )
        self._filesystem = filesystem
        self.local = is_default_filesystem(filesystem)
        self.ignore_case = _case_insensitive_at(self.root)
        self._reported: Set[Path] = set()

    # ------------------------------------------------------------------
    # Paths
    # ------------------------------------------------------------------

    def paths(self) -> List[Path]:
        """The available memory files: the project's first, then the user's."""
        return [p for p in (self.project_path, self.user_path) if p is not None]

    def normalize(self, raw: str) -> str:
        """The one spelling memory paths are compared in (§4.2): ``normpath``,
        ``normcase``, and case-folded where the filesystem ignores case."""
        text = os.path.normcase(os.path.normpath(raw))
        return text.casefold() if self.ignore_case else text

    def outside(self, workspace: Path) -> List[Path]:
        """The memory files outside ``workspace``.

        Each memory path is compared with its parent directory resolved, so a
        memory root symlinked into the workspace counts as inside.
        ``workspace`` is the agent's resolved working directory.
        """
        result = []
        for path in self.paths():
            real = Path(os.path.realpath(path.parent)) / path.name
            if not real.is_relative_to(workspace):
                result.append(path)
        return result

    def write_target(self, workspace: Path, raw: str) -> Optional[Path]:
        """The memory file outside ``workspace`` that ``raw`` names, or ``None``.

        ``raw`` must be absolute and, normalised, equal one of those paths
        exactly; a ``~/…``, relative or aliased spelling is not a memory
        write (§4.2). Raises :class:`~agentao.security.PathPolicyError` when
        the file is a symbolic link: only its parent directory is resolved.
        """
        if not raw or not os.path.isabs(raw):
            return None
        wanted = self.normalize(raw)
        for path in self.outside(workspace):
            if self.normalize(str(path)) != wanted:
                continue
            if self.local and os.path.islink(path):
                from ..security.path_policy import PathPolicyError

                raise PathPolicyError(
                    f"memory file {path} is a symbolic link; it is not written through"
                )
            return path
        return None

    # ------------------------------------------------------------------
    # Directories
    # ------------------------------------------------------------------

    def ensure_dirs(self) -> None:
        """Create the root and ``projects/`` with mode ``0700`` if missing.

        Only with the default local filesystem: under a host ``FileSystem``
        the host owns the layout. Creates no file. A failure logs one warning;
        long-term memory is never a condition for starting.
        """
        if not self.local:
            return
        target = self.root / "projects" if self.project_path is not None else self.root
        try:
            _make_private_dirs(target)
        except OSError as exc:
            logger.warning(
                "memory directory %s could not be created (%s: %s); "
                "memory writes may fail this session",
                target, type(exc).__name__, exc,
            )

    # ------------------------------------------------------------------
    # Reading
    # ------------------------------------------------------------------

    def read(self) -> List[MemoryFile]:
        """The memory files that exist, as the prompt shows them."""
        files = []
        for scope, path in (("project", self.project_path), ("user", self.user_path)):
            if path is None:
                continue
            entry = self._read_one(scope, path)
            if entry is not None:
                files.append(entry)
        return files

    def _read_one(self, scope: str, path: Path) -> Optional[MemoryFile]:
        if self.local and os.path.islink(path):
            return MemoryFile(scope, path, symlink=True)
        try:
            data = self._read_head(path)
        except FileNotFoundError:
            return None
        except Exception as exc:
            # Not only ``OSError``: a host ``FileSystem`` may refuse a path
            # with its own error (``PathPolicyError`` is a ``ValueError``),
            # and the prompt build must not fail on a memory file.
            if self.local and not isinstance(exc, OSError):
                raise
            if path not in self._reported:
                self._reported.add(path)
                logger.warning(
                    "memory file %s cannot be read (%s: %s); it is left out of the prompt",
                    path, type(exc).__name__, exc,
                )
            return None
        truncated = len(data) > MEMORY_FILE_MAX_BYTES
        if truncated:
            # Cut at the last complete line. A newline byte is never inside a
            # multi-byte UTF-8 sequence, so the cut is always on a boundary.
            head = data[:MEMORY_FILE_MAX_BYTES]
            cut = head.rfind(b"\n") + 1
            if cut:
                data = head[:cut]
            else:
                # No complete line at all (one long line): show its head, cut
                # on a character boundary, rather than nothing. Redacted
                # first, over the margin read past the cap: a secret the cut
                # would split is then replaced whole (§4.9).
                from ..security.secret_scan import redact
                from ..security.unicode_tags import strip_unicode_tags

                text = _trim_partial_utf8(data).decode("utf-8", errors="replace")
                text = redact(strip_unicode_tags(text))
                data = _trim_partial_utf8(text.encode("utf-8")[:MEMORY_FILE_MAX_BYTES])
        return MemoryFile(scope, path, data.decode("utf-8", errors="replace"), truncated)

    def _read_head(self, path: Path) -> bytes:
        if self.local:
            # ``O_NOFOLLOW`` closes the window between the ``islink`` check
            # and the open; reading past the cap tells a full file from a
            # longer one, and gives the redaction the rest of a cut line.
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
            fd = os.open(path, flags)
            try:
                with os.fdopen(fd, "rb") as fh:
                    fd = -1
                    return fh.read(MEMORY_FILE_MAX_BYTES + _REDACT_MARGIN_BYTES)
            finally:
                if fd != -1:
                    os.close(fd)
        return self._filesystem.read_partial(path, MEMORY_FILE_MAX_BYTES + _REDACT_MARGIN_BYTES)

    def describe(self) -> List[Tuple[Path, str]]:
        """Each file's path and its size or state, for people.

        Opens each file: one that exists but cannot be read, and so is not in
        the prompt, must not be described by its size alone.
        """
        result: List[Tuple[Path, str]] = []
        for path in self.paths():
            try:
                if self.local and os.path.islink(path):
                    state = "symbolic link, not read"
                elif self.local:
                    with open(path, "rb") as fh:
                        state = f"{os.fstat(fh.fileno()).st_size:,} bytes"
                else:
                    self._filesystem.read_partial(path, 1)
                    state = f"{self._filesystem.stat(path).size:,} bytes"
            except FileNotFoundError:
                state = "not created yet"
            except Exception as exc:
                state = f"unreadable ({type(exc).__name__})"
            result.append((path, state))
        return result

    # ------------------------------------------------------------------
    # Clearing
    # ------------------------------------------------------------------

    def clear(self) -> Tuple[List[str], List[str]]:
        """Empty each existing file. Returns ``(cleared, not cleared)`` paths.

        Through the agent's ``FileSystem``, and confirmed by reading the file
        back. A missing file is in neither list and is not created. A symbolic
        link is not written through, so it is reported as not cleared. Never
        raises; ``agentao.log`` has the reason for each failure.
        """
        from ..capabilities.filesystem import LocalFileSystem

        fs = self._filesystem if self._filesystem is not None else LocalFileSystem()
        cleared: List[str] = []
        failed: List[str] = []
        for path in self.paths():
            try:
                if self.local and os.path.islink(path):
                    raise OSError("the memory file is a symbolic link")
                try:
                    fs.read_partial(path, 1)
                except FileNotFoundError:
                    continue
                fs.write_text(path, "")
                if fs.read_partial(path, 1):
                    raise OSError("the memory file is not empty after the clear")
            except Exception as exc:
                logger.warning(
                    "clearing memory file %s failed (%s: %s)",
                    path, type(exc).__name__, exc,
                )
                failed.append(str(path))
            else:
                cleared.append(str(path))
        return cleared, failed

    # ------------------------------------------------------------------
    # Prompt
    # ------------------------------------------------------------------

    def render_content(self) -> str:
        """The files' ``<memory-file>`` elements, for ``<memory-stable>``.

        Each file's text is tag-stripped, redacted and XML-escaped (§4.3,
        §4.9). ``""`` when no file exists.
        """
        from ..security.secret_scan import redact
        from ..security.unicode_tags import strip_unicode_tags

        parts = []
        for f in self.read():
            attrs = f'scope="{f.scope}" path="{escape(str(f.path), {chr(34): "&quot;"})}"'
            if f.symlink:
                parts.append(
                    f"<memory-file {attrs}>\n"
                    "[Not shown: this memory file is a symbolic link.]\n"
                    "</memory-file>"
                )
                continue
            # Tags stripped before the redaction: a tag character inside a secret
            # would stop its pattern from matching, then vanish.
            body = escape(redact(strip_unicode_tags(f.text))).rstrip("\n")
            lines = [f"<memory-file {attrs}>"]
            if body:
                lines.append(body)
            if f.truncated:
                lines.append(f"[Truncated: read {escape(str(f.path))} and consolidate it.]")
            lines.append("</memory-file>")
            parts.append("\n".join(lines))
        return "\n".join(parts)

    def render_instructions(self, tool_names: Iterable[str]) -> str:
        """How the model uses its memory files, from the tools it has (§4.3)."""
        tools = set(tool_names)
        lines = ["=== Long-term Memory ===", ""]
        lines.append("You keep long-term memory in Markdown files:")
        if self.project_path is not None:
            lines.append(f"- Project memory: {self.project_path}")
        lines.append(f"- User memory: {self.user_path}")
        lines.append("")
        if self.project_path is not None:
            lines.append(
                "- Facts about this project go in the project file. Only facts "
                "that are true in every project go in the user file."
            )
        lines.append("- Keep each fact in one file only.")
        lines.append("- Never store credentials, tokens or other secrets.")
        lines.append(
            "- Do not save one-off details, task results, or anything that "
            "AGENTAO.md or the repository already records."
        )
        if "read_file" in tools:
            lines.append(
                "- To check what is stored, read the file with read_file. When you "
                "say where something is stored, quote the file's path."
            )
        if "write_file" in tools:
            lines.append(
                "- To remember a fact, append one bullet with "
                'write_file(file_path=<path>, content="- <fact>\\n", append=true). '
                "Use the exact path above. When a file is marked as truncated, "
                "consolidate it before adding to it."
            )
        if "replace" in tools:
            lines.append(
                "- To change or forget a fact, replace its line with the replace tool."
            )
        return "\n".join(lines)


def memory_write_rules(
    paths: Iterable[Path],
    *,
    ignore_case: bool,
    tools: Iterable[str] = MEMORY_WRITE_TOOLS,
) -> List[dict]:
    """Allow rules for ``tools`` (``write_file`` and ``replace`` by default)
    on exactly ``paths`` (§4.2).

    The engine matches with ``re.search``, so each pattern is anchored with
    ``\\A…\\Z``. On Windows the separators match either slash.
    """
    tools = tuple(tools)
    rules = []
    for path in paths:
        if os.name == "nt":
            pure = Path(path)
            parts = [re.escape(pure.drive)] + [re.escape(p) for p in pure.parts[1:]]
            body = r"[/\\]".join(parts)
        else:
            body = re.escape(str(path))
        pattern = ("(?i)" if ignore_case else "") + r"\A" + body + r"\Z"
        for tool in tools:
            rules.append({"tool": tool, "args": {"file_path": pattern}, "action": "allow"})
    return rules


__all__ = [
    "MEMORY_FILE_MAX_BYTES",
    "MemoryFile",
    "MemoryFiles",
    "memory_write_rules",
    "resolve_memory_root",
]
