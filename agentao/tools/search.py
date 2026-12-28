"""Search tools."""

import os
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Dict, FrozenSet, Iterable, List, Optional
import fnmatch
import re

from .base import Tool
from ..capabilities import FileSystem, LocalFileSystem
from ..capabilities.read_scope import ReadScopedFileSystem
# Shared hardened runner (own process group + kill-tree-on-timeout +
# stdin-detach). Aliased to the historical name so the engine call sites
# and the test seam (``monkeypatch.setattr(search, "_run_capture", ...)``)
# stay unchanged.
from ..capabilities.process import run_captured as _run_capture


def _find_executable(name: str) -> Optional[str]:
    """Locate an external binary on PATH (absolute path) or return None."""
    return shutil.which(name)


def _glob_files(fs: FileSystem, path: Path, pattern: str) -> Iterable[Path]:
    """Preserve recursive segments while retaining common host call shapes."""
    head, sep, rest = pattern.partition("**/")
    if sep and not any(ch in head for ch in "*?["):
        return fs.glob(path / head if head else path, rest, recursive=True)
    return fs.glob(path, pattern, recursive=False)


# Files modified within this window are sorted by recency
RECENCY_THRESHOLD = 86400  # 24 hours

# Directories almost no one wants searched: build outputs, vendored deps,
# language caches, VCS internals. Skipping them keeps search_file_content
# from melting on large trees. A caller who explicitly references one of
# these names in `directory` or `file_pattern` opts back in (see
# `_effective_skip_dirs`).
DEFAULT_SKIP_DIRS: FrozenSet[str] = frozenset({
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".tox",
    "dist",
    "build",
    "target",
    ".next",
    ".nuxt",
    ".cache",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
})


def _effective_skip_dirs(file_pattern: str, directory: str) -> FrozenSet[str]:
    """Drop any skip-dir name the caller explicitly asks for.

    If the user passes ``file_pattern='node_modules/lodash/**/*.js'`` or
    ``directory='node_modules/foo'`` they clearly want results from there,
    so we remove ``node_modules`` from the skip set for that call.
    """
    referenced: set = set()
    for raw in (file_pattern or "", directory or ""):
        for part in raw.replace("\\", "/").split("/"):
            if part in DEFAULT_SKIP_DIRS:
                referenced.add(part)
    if not referenced:
        return DEFAULT_SKIP_DIRS
    return frozenset(DEFAULT_SKIP_DIRS - referenced)


def _any_part_in_skip(path_str: str, skip: FrozenSet[str]) -> bool:
    """True if any '/'- or '\\'-separated component of ``path_str`` is in ``skip``."""
    if not skip:
        return False
    return any(p in skip for p in path_str.replace("\\", "/").split("/"))


def _path_in_skip_dirs(file_path: Path, base: Path, skip: FrozenSet[str]) -> bool:
    """True if any path component (relative to ``base``) is a skip-dir name."""
    if not skip:
        return False
    try:
        rel = file_path.relative_to(base)
    except ValueError:
        return False
    return any(part in skip for part in rel.parts)


def _format_match_lines(lines: List[str], pattern: str) -> str:
    """Render an already-prepared list of ``path:lineno:content`` match lines.

    Owns only the ``No matches`` / ``Found N match(es)`` / cap-100 contract,
    operating on the list as-is — no line re-splitting, no skip filtering. The
    git-grep / rg fast paths reach this via :func:`_format_grep_output` (which
    splits + skip-filters subprocess stdout first); the pure-Python fallback —
    whose ``results`` are already skip-filtered during iteration and whose match
    content may contain embedded Unicode line separators — calls this directly,
    so those matches are neither re-split (``splitlines``) nor re-filtered
    against a ``':'``-truncated path.
    """
    if not lines:
        return f"No matches found for pattern: {pattern}"
    header = f"Found {len(lines)} match(es):\n\n"
    if len(lines) > 100:
        return header + "\n".join(lines[:100]) + f"\n\n... and {len(lines) - 100} more matches"
    return header + "\n".join(lines)


def _format_grep_output(stdout: str, pattern: str, skip: FrozenSet[str]) -> str:
    """Shared formatter for ``git grep -n`` / ``rg --line-number`` output.

    Both engines emit ``path:lineno:content`` lines, so skip-list filtering
    and the 100-match truncation are identical.
    """
    # grep records are delimited by LF (or CRLF). Unicode separators in
    # matched file content are ordinary characters, not additional matches.
    lines = [line.removesuffix("\r") for line in stdout.rstrip("\n").split("\n")] if stdout else []
    if skip:
        lines = [ln for ln in lines if not _any_part_in_skip(ln.split(":", 1)[0], skip)]
    return _format_match_lines(lines, pattern)


def _format_scoped_grep_output(
    stdout: str, pattern: str, skip: FrozenSet[str],
    directory: Path, scope: ReadScopedFileSystem,
) -> str:
    """:func:`_format_grep_output` for a run with ``read_paths``.

    Takes ``exact`` output with a NUL after each path (``git grep -z``,
    ``rg --null``) and keeps only the matches in files the scope allows, before
    the count. The usual ``path:lineno`` split would read a file in ``wiki:x/`` as
    ``wiki``. Neither a path nor a matched line can hold a NUL, so a path runs
    to the next NUL and a line to the next LF, also when a path holds an LF.
    """
    allowed: Dict[str, bool] = {}
    lines: List[str] = []
    pos = 0
    while (end := stdout.find("\0", pos)) != -1:
        name = stdout[pos:end]
        stop = stdout.find("\n", end)
        stop = len(stdout) if stop == -1 else stop
        record = stdout[end + 1:stop]
        pos = stop + 1
        # rg can print a notice line about a binary file, without a NUL. It
        # is then in front of the next path. Only a path that does not exist
        # is cut, so a real name with an LF is still judged whole.
        while "\n" in name and not os.path.lexists(directory / name):
            name = name.split("\n", 1)[1]
        if name not in allowed:
            allowed[name] = (
                scope.allows(directory / name)
                and not _any_part_in_skip(name, skip)
            )
        if allowed[name]:
            # git grep separates the line number with a NUL too.
            lines.append(f"{name}:{record.replace(chr(0), ':', 1)}".removesuffix("\r"))
    text = _format_match_lines(lines, pattern)
    # A surrogate escape cannot be encoded for the model or the log.
    return text.encode("utf-8", "surrogateescape").decode("utf-8", "replace")


# ``core.fsmonitor`` in the repo's own ``.git/config`` names a command that
# git runs when it reads the index, which ``git grep`` does. The repo is the
# agent's workspace, so that would run planted code from this read-only tool.
_GIT = ("git", "-c", "core.fsmonitor=false")

class FindFilesTool(Tool):
    """Tool for finding files using glob patterns."""

    @property
    def is_read_only(self) -> bool:
        return True

    @property
    def name(self) -> str:
        return "glob"

    @property
    def description(self) -> str:
        return "Find files matching a glob pattern (e.g., '*.py', '**/*.txt'). Supports recursive search with '**'."

    @property
    def parameters(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "pattern": {
                    "type": "string",
                    "description": "Glob pattern to match files (e.g., '*.py', 'src/**/*.js')",
                },
                "directory": {
                    "type": "string",
                    "description": "Directory to search. Default: the working directory.",
                    "default": ".",
                },
            },
            "required": ["pattern"],
        }

    def _sort_by_recency(self, base_path: Path, file_paths: List[str], fs: FileSystem) -> List[str]:
        """Sort files: recently modified (24h) by mtime desc, then rest alphabetically."""
        now = time.time()
        recent = []
        older = []
        for f in file_paths:
            try:
                mtime = fs.stat(base_path / f).mtime
                if now - mtime < RECENCY_THRESHOLD:
                    recent.append((f, mtime))
                else:
                    older.append(f)
            except OSError:
                older.append(f)
        recent.sort(key=lambda x: x[1], reverse=True)  # newest first
        older.sort()  # alphabetical
        return [f for f, _ in recent] + older

    def execute(self, pattern: str, directory: str = ".") -> str:
        """Find files matching pattern, with recently modified files listed first."""
        try:
            path = self._resolve_path(directory)
            fs = self._get_fs()
            if not fs.exists(path):
                return f"Error: Directory {directory} does not exist"

            matches = []
            for item in _glob_files(fs, path, pattern):
                if fs.is_file(item):
                    matches.append(str(item.relative_to(path)))

            if not matches:
                return f"No files found matching pattern: {pattern}"

            sorted_matches = self._sort_by_recency(path, matches, fs)
            return f"Found {len(sorted_matches)} file(s):\n\n" + "\n".join(sorted_matches)
        except Exception as e:
            return f"Error finding files: {str(e)}"


class SearchTextTool(Tool):
    """Tool for searching text content in files."""

    @property
    def is_read_only(self) -> bool:
        return True

    @property
    def name(self) -> str:
        return "search_file_content"

    @property
    def description(self) -> str:
        return (
            "Search files for text or for a regular expression. By default, the "
            "search is case-sensitive and treats the pattern as plain text. The "
            "tool shows a maximum of 100 matching lines and the number of the "
            "other matches. By default, the tool skips large directories: .git, "
            "node_modules, .venv, dist, build, __pycache__, and language caches. "
            "To search one of these directories, name it in `directory` or "
            "`file_pattern`. In a git repository, the tool also skips the files "
            "that .gitignore ignores, even when `file_pattern` names them. If "
            ".gitignore ignores `directory` itself, the tool searches every "
            "file in it. To search an ignored directory, set `directory` to "
            "it. The tool never searches an ignored file in a directory that "
            ".gitignore does not ignore, for example a file that a `*.log` "
            "rule ignores."
        )

    @property
    def parameters(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "pattern": {
                    "type": "string",
                    "description": "Text or regex pattern to search for",
                },
                "file_pattern": {
                    "type": "string",
                    "description": "File glob pattern to search in (e.g., '*.py', '**/*.txt')",
                    "default": "**/*",
                },
                "directory": {
                    "type": "string",
                    "description": "Directory to search. Default: the working directory.",
                    "default": ".",
                },
                "case_sensitive": {
                    "type": "boolean",
                    "description": "If true, match upper and lower case exactly. Default true.",
                    "default": True,
                },
                "regex": {
                    "type": "boolean",
                    "description": "If true, treat pattern as a regular expression. Default false: plain text.",
                    "default": False,
                },
            },
            "required": ["pattern"],
        }

    def _read_scope(self) -> Optional[ReadScopedFileSystem]:
        """The scope of a run with ``read_paths``, else ``None``."""
        fs = self._get_fs()
        return fs if isinstance(fs, ReadScopedFileSystem) else None

    def _is_git_repo(self, directory: Path) -> bool:
        """Check if directory is inside a git repository."""
        try:
            result = _run_capture(
                [*_GIT, "rev-parse", "--is-inside-work-tree"],
                cwd=str(directory),
                timeout=5,
            )
            return result.returncode == 0
        except (subprocess.SubprocessError, FileNotFoundError):
            return False

    def _is_git_ignored(self, directory: Path) -> bool:
        """Check if ``.gitignore`` ignores the directory itself (or a parent of it).

        ``git grep`` never searches ignored files, even with ``--untracked``,
        so its exit 1 there would claim "no matches" for a tree it never
        read (#563). Fails open to ``False``: git grep stays the default.
        """
        try:
            result = _run_capture(
                [*_GIT, "check-ignore", "-q", "."],
                cwd=str(directory),
                timeout=5,
            )
            return result.returncode == 0
        except (subprocess.SubprocessError, FileNotFoundError):
            return False

    def _git_grep(
        self,
        directory: Path,
        pattern: str,
        file_pattern: str,
        case_sensitive: bool,
        regex: bool,
        skip: FrozenSet[str] = frozenset(),
    ) -> Optional[str]:
        """Try searching with git grep. Returns formatted result string, or None if git grep fails."""
        try:
            # ``--untracked``: also search files not yet ``git add``ed (a file
            # the agent just wrote, #563). Ignored files stay excluded.
            cmd = [*_GIT, "grep", "-n", "--no-color", "--untracked"]
            scope = self._read_scope()
            if scope is not None:
                # ``-I``: the line about a binary file has no NUL after its path.
                # The other two override the user's or the repo's git config:
                # a path must be relative to ``directory``.
                cmd.extend(["-z", "-I", "--no-full-name", "--no-column"])
            if not case_sensitive:
                cmd.append("-i")
            if regex:
                cmd.append("-P")  # PCRE matches rg/Python; unsupported git builds fall back.
            else:
                cmd.append("-F")  # fixed string (literal) mode

            # Pattern: use -e to safely accept patterns starting with '-'.
            # For git grep, `--` is the pathspec separator (not an option
            # terminator), so a leading-`-` pattern would still be parsed
            # as a flag without -e.
            cmd.extend(["-e", pattern])

            # File pattern filter (after the pattern, separated by --).
            if file_pattern and file_pattern != "**/*":
                # Convert glob to git pathspec
                # e.g., "*.py" -> "*.py", "**/*.py" -> "*.py"
                clean_pattern = file_pattern.replace("**/", "")
                cmd.extend(["--", clean_pattern])

            # File names decide what the scope lets through.
            exact = {"exact": True} if scope is not None else {}
            result = _run_capture(cmd, cwd=str(directory), timeout=30, **exact)

            if result.returncode == 1:
                return f"No matches found for pattern: {pattern}"
            if result.returncode != 0:
                return None
            if scope is not None:
                return _format_scoped_grep_output(result.stdout, pattern, skip, directory, scope)
            return _format_grep_output(result.stdout, pattern, skip)
        except (subprocess.SubprocessError, FileNotFoundError):
            return None

    def _ripgrep(
        self,
        directory: Path,
        pattern: str,
        file_pattern: str,
        case_sensitive: bool,
        regex: bool,
        skip: FrozenSet[str] = frozenset(),
        no_ignore_vcs: bool = False,
    ) -> Optional[str]:
        """Search using ripgrep. Caller must probe rg via ``_find_executable`` first.

        Primary territory: non-git host trees. ``execute()`` only reaches this
        branch when the directory is not a git repo, is ignored by
        ``.gitignore``, or ``git grep`` itself failed, so we cannot rely on
        ``.gitignore`` semantics to prune heavy directories — we translate
        ``skip`` into ``--glob '!<dir>'`` ourselves to skip them at the source
        rather than post-filter rg's output.

        ``no_ignore_vcs``: set when ``.gitignore`` ignores ``directory``. rg
        reads the parent ``.gitignore`` too, so a rule such as ``kb/*`` or
        ``/kb/**`` would otherwise hide every file there (#563).
        """
        try:
            # ``--no-config``: ``RIPGREP_CONFIG_PATH`` (settable from a project
            # ``.env``) could add ``--pre=<script>`` and run it from this
            # read-only tool, or ``--quiet`` and hide every match.
            cmd = ["rg", "--no-config", "--line-number", "--no-heading", "--color=never"]
            scope = self._read_scope()
            if scope is not None:
                cmd.append("--null")
            if no_ignore_vcs:
                cmd.append("--no-ignore-vcs")
            if not case_sensitive:
                cmd.append("-i")
            if not regex:
                cmd.append("-F")  # fixed-string (literal) mode

            # ripgrep's --glob handles ``**`` natively — no rewrite needed.
            if file_pattern and file_pattern != "**/*":
                cmd.extend(["--glob", file_pattern])

            # Source-level exclusion of skip dirs: gitignore-style, so a bare
            # name matches at any depth. Cheaper than rg-then-filter, and
            # essential in non-git trees where there's no .gitignore to lean
            # on. ``skip`` already honors caller opt-in (see
            # ``_effective_skip_dirs``), so a user who explicitly references
            # ``node_modules`` in their query won't have it excluded here.
            # Order matters: rg gives *later* matching globs precedence, so
            # the negative skip globs MUST come after the positive
            # ``file_pattern`` glob. Reversed, ``--glob '**/*.js'`` would
            # re-enable matches inside ``node_modules/`` and defeat the
            # skip set.
            for d in sorted(skip):
                cmd.extend(["--glob", f"!{d}"])

            # `--` terminates ripgrep options so a pattern like
            # `--pre=/tmp/payload.sh` is treated as text, not a flag.
            cmd.extend(["--", pattern, "."])

            # File names decide what the scope lets through.
            exact = {"exact": True} if scope is not None else {}
            result = _run_capture(cmd, cwd=str(directory), timeout=30, **exact)

            # rg exit codes: 0 = matches, 1 = no matches, 2 = error.
            if result.returncode == 1:
                return f"No matches found for pattern: {pattern}"
            if result.returncode != 0:
                return None
            if scope is not None:
                return _format_scoped_grep_output(result.stdout, pattern, skip, directory, scope)
            return _format_grep_output(result.stdout, pattern, skip)
        except (subprocess.SubprocessError, FileNotFoundError):
            return None

    def execute(
        self,
        pattern: str,
        file_pattern: str = "**/*",
        directory: str = ".",
        case_sensitive: bool = True,
        regex: bool = False,
    ) -> str:
        """Search for text in files. Uses git grep or ripgrep when available for performance."""
        try:
            path = self._resolve_directory(directory)
            fs = self._get_fs()
            if not fs.exists(path):
                return f"Error: Directory {directory} does not exist"

            skip = _effective_skip_dirs(file_pattern, directory)

            # Prefer ``git grep`` in git repos: it constrains the search space
            # to tracked and untracked, non-ignored files (which usually
            # matches "search project code" intent and excludes build
            # artifacts / vendored deps for free) and reuses git's
            # universally-available binary. This is a *semantic* preference
            # — rg's raw scan is faster, but searching a smaller,
            # intent-aligned file set wins end-to-end on most repos. Gate on
            # ``LocalFileSystem`` so an injected virtual / remote FS doesn't
            # get bypassed by the on-disk git repo at ``path`` returning
            # unrelated results. A read scope is the local disk too, and both
            # engines filter their output with it. Skip git grep when
            # ``.gitignore`` ignores ``path`` itself (a data directory inside
            # a checkout): git grep would read none of it and answer "no
            # matches" (#563).
            ignored = False
            on_disk = isinstance(fs, (LocalFileSystem, ReadScopedFileSystem))
            if on_disk and self._is_git_repo(path):
                ignored = self._is_git_ignored(path)
                if not ignored:
                    result = self._git_grep(path, pattern, file_pattern, case_sensitive, regex, skip)
                    if result is not None:
                        return result

            # Fall through to ripgrep for non-git trees, ignored directories,
            # and as a rescue when ``git grep`` errored. Same
            # ``on_disk`` gate as git grep: a virtual / Docker /
            # remote FS would have rg search the wrong tree.
            if on_disk and _find_executable("rg") is not None:
                result = self._ripgrep(
                    path, pattern, file_pattern, case_sensitive, regex, skip,
                    no_ignore_vcs=ignored,
                )
                if result is not None:
                    return result

            # Fallback: Python-based search
            if regex:
                flags = 0 if case_sensitive else re.IGNORECASE
                try:
                    compiled_pattern = re.compile(pattern, flags)
                except re.error as e:
                    return f"Error: Invalid regex pattern: {str(e)}"
            else:
                if not case_sensitive:
                    pattern = pattern.lower()

            files_to_search = _glob_files(fs, path, file_pattern)

            results = []
            for file_path in files_to_search:
                # Skip heavyweight dirs before the stat call: cheap string
                # check, saves an open() on every node_modules/.git file.
                if _path_in_skip_dirs(file_path, path, skip):
                    continue
                if not fs.is_file(file_path):
                    continue

                try:
                    line_iter = fs.open_text(file_path)
                except (UnicodeDecodeError, PermissionError, OSError):
                    continue

                try:
                    for line_num, line in enumerate(line_iter, 1):
                        if regex:
                            match = compiled_pattern.search(line) is not None
                        else:
                            search_line = line if case_sensitive else line.lower()
                            match = pattern in search_line

                        if match:
                            rel_path = file_path.relative_to(path)
                            results.append(f"{rel_path}:{line_num}: {line.rstrip()}")
                except (UnicodeDecodeError, PermissionError, OSError):
                    continue

            # ``results`` are already skip-filtered during iteration and each
            # entry is one match line whose content may itself contain embedded
            # Unicode line separators. Format the list directly — routing through
            # _format_grep_output would re-split on those separators and re-run
            # the skip filter against a ':'-truncated path, both of which
            # corrupt/drop legitimate fallback matches.
            return _format_match_lines(results, pattern)
        except Exception as e:
            return f"Error searching files: {str(e)}"
