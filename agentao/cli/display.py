"""DisplayController — semantic, low-noise tool execution display for the CLI.

v1 features:
  - Semantic tool headers  (→ read / $ shell / ← edit / ✱ search …)
  - Buffered output with tail-biased truncation and fold indicator
  - 2-space indented output section
  - Completion status:  ✓ read 32ms  /  ✗ shell 1.2s  Permission denied
  - Sub-agent lifecycle: ▶ / ◀ rules

v2 features (this file):
  - 工具聚合  — parallel tools shown with `+` prefix; batch summary on completion
  - 展开/折叠 — output collapsed by default for read/search/memory tools;
                shell always expanded; write/edit show diff instead
  - Diff 渲染 — replace: colored unified diff of old→new;
                write_file: syntax-highlighted content preview (first N lines)
  - 进度增强  — live elapsed counter on spinner for tools running > 0.5 s

Design rules:
  - Never raises. All exceptions are swallowed.
  - Does not touch tool execution logic.
  - Thread-safe: concurrent tools isolated by call_id.
"""

import difflib
import os
import re
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path
from time import monotonic
from typing import Callable, Optional

from rich.cells import cell_len
from rich.console import Console
from rich.markup import escape as markup_escape
from rich.padding import Padding
from rich.syntax import Syntax
from rich.text import Text

from ..security.terminal_text import sanitize_terminal_text
from .transport import AgentEvent, EventType


def _inert(text: object) -> str:
    """Text from the model or a file, made inert for one Rich markup string.

    Control bytes first (an ``ESC`` in an argument or in file content would
    otherwise drive the terminal), then markup. A trailing run of backslashes
    is doubled here rather than by ``rich.markup.escape``, which evens only a
    single one: an odd run of three or more escapes the closing tag the
    caller appends, so ``[/dim]`` is shown and the style runs on. Every
    caller puts a tag right after the value, where Rich halves the run.
    """
    s = sanitize_terminal_text(str(text))
    body = s.rstrip("\\")
    return markup_escape(body) + "\\" * (2 * (len(s) - len(body)))


# ── Tool semantics table ──────────────────────────────────────────────────────
# (icon, verb, primary_arg_key, secondary_arg_key | None)
_SEMANTICS: dict[str, tuple[str, str, Optional[str], Optional[str]]] = {
    "read_file":              ("→", "read",     "file_path",       None),
    "list_directory":         ("→", "list",     "directory_path",  None),
    "glob":                   ("✱", "glob",     "pattern",         "directory"),
    "search_file_content":    ("✱", "search",   "pattern",         "file_path"),
    "write_file":             ("←", "write",    "file_path",       None),
    "replace":                ("←", "edit",     "file_path",       None),
    "run_shell_command":      ("$", "",         "command",         None),
    "web_fetch":              ("↗", "fetch",    "url",             None),
    "web_search":             ("↗", "search",   "query",           None),
    "activate_skill":         ("◉", "skill",    "skill_name",      "task_description"),
    "ask_user":               ("?", "ask",      "question",        None),
    "todo_write":             ("✔", "todos",    None,              None),
    "check_background_agent": ("⟳", "agent status", "agent_id",   None),
}

# Tools that stream raw output to the terminal (expanded by default)
_OUTPUT_TOOLS: frozenset[str] = frozenset({"run_shell_command"})

# Tools rendered via diff / preview instead of raw output
_DIFF_TOOLS: frozenset[str] = frozenset({"replace", "write_file"})

# Progress timer thresholds
_PROGRESS_DELAY    = 0.5   # seconds before first elapsed update
_PROGRESS_INTERVAL = 0.3   # seconds between updates

# Whole escape sequences: a string (OSC, DCS, …: a title, a clipboard write)
# up to its terminator, a CSI sequence, and the short ones such as ``ESC c``.
# Removed before ``sanitize_terminal_text``, which takes only the ``ESC`` and
# would leave ``]0;title`` in the text.
_ANSI_RE = re.compile(
    r"\x1b[\]PX^_][^\x07\x1b]*(?:\x07|\x1b\\)"
    r"|\x1b\[[0-?]*[ -/]*[@-~]"
    r"|\x1b[ -/]*[0-~]"
)

# The label a sub-agent's tool row arrives with, ``[name n/max] tool``
# (``AgentToolWrapper._make_forwarder``). Anchored on both ends: a tool name
# never starts with ``[`` and has no spaces, so nothing else matches.
_SUBAGENT_LABEL_RE = re.compile(r"^(\[[^\[\]]+ \d+/\d+\]) (\S+)$")


def _split_subagent_label(tool: str) -> tuple[str, str]:
    """``("[name n/max]", "tool")`` for a sub-agent's row, else ``("", tool)``."""
    m = _SUBAGENT_LABEL_RE.match(tool)
    return (m.group(1), m.group(2)) if m else ("", tool)

# Argument display budgets
_ARG_TEXT_MAX  = 100   # regular tool argument text
_TASK_TEXT_MAX = 150   # sub-agent task description
_PATH_TAIL_MAX =  55   # chars kept at tail of a path / URL (tail-preserve)
_CMD_HEAD_MAX  =  80   # chars kept from start of shell command (head-first)
_CMD_TAIL_MAX  =  18   # chars kept from end of shell command (context tail)
_FAST_MS       = 2000  # completion footer suppressed for ok tools faster than this

# Warning line prefixes that trigger consolidation in shell output
_WARN_PREFIXES = (
    "Warning:", "[warning]", "WARNING:",
    "LaTeX Warning:", "Package ", "pdfTeX warning",
    "Overfull ", "Underfull ",
)


def _strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text)


def _consolidate_warnings(lines: list) -> list:
    """Collapse runs of similar warning lines into a single summary line."""
    result: list = []
    i = 0
    while i < len(lines):
        stripped = lines[i].strip()
        if any(stripped.startswith(p) for p in _WARN_PREFIXES):
            group_key = stripped.split(":")[0] + ":"
            j = i + 1
            while j < len(lines) and lines[j].strip().startswith(group_key):
                j += 1
            result.append(lines[i])
            count = j - i - 1
            if count > 0:
                result.append(f"  … +{count} similar warnings")
            i = j
        else:
            result.append(lines[i])
            i += 1
    return result


def _shorten(val: str, max_len: int = 60) -> str:
    """General-purpose truncation for error messages / stats (not arg display)."""
    if len(val) <= max_len:
        return val
    return val[:max_len - 1] + "…"


def _shorten_path(val: str) -> str:
    """Shorten file paths to last two segments; tail-truncate URLs."""
    if val.startswith(("http://", "https://")):
        if len(val) <= _PATH_TAIL_MAX:
            return val
        return "…" + val[-_PATH_TAIL_MAX:]
    parts = Path(val).parts
    if len(parts) > 2:
        return str(Path(*parts[-2:]))
    return val


def _fmt_command(cmd: str) -> str:
    """Head-first truncation for shell commands.

    Preserves the command name and leading arguments; appends a small tail
    for end-of-command context.  Never applies path/URL detection to the
    full command string — a command containing paths must still show the
    command name at the front.

    Example:
        pandoc /docs/main.md -o /tmp/out.pdf -V mainfont="PingFang SC" ...
    NOT:
        …PingFang SC" -V geometry:margin=1in
    """
    cmd = cmd.strip()
    if not cmd:
        return ""
    if len(cmd) <= _CMD_HEAD_MAX + _CMD_TAIL_MAX + 1:
        return cmd
    return cmd[:_CMD_HEAD_MAX] + "…" + cmd[-_CMD_TAIL_MAX:]


def _fmt_arg(val: object, max_len: int = _ARG_TEXT_MAX) -> str:
    """Format a single tool argument for display in a header line.

    Routing:
    - Paths / URLs → _shorten_path (tail-preserve, not constrained by max_len)
    - Plain text   → head-truncate at max_len; quote if it contains spaces
    """
    if val is None:
        return ""
    s = str(val).strip()
    if not s:
        return ""
    if "/" in s or "\\" in s or s.startswith(("http://", "https://")):
        return _shorten_path(s)
    if len(s) > max_len:
        s = s[:max_len - 1] + "…"
    if " " in s:
        return f'"{s}"'
    return s


def _build_header(tool: str, args: dict) -> str:
    if tool.startswith("agent_"):
        agent_name = tool[len("agent_"):].replace("_", "-")
        task = _fmt_arg(args.get("task", args.get("description", "")), max_len=_TASK_TEXT_MAX)
        return f"▶ {agent_name}" + (f"  {task}" if task else "")

    if tool.startswith("mcp_"):
        rest = tool[4:]
        parts = rest.split("_", 1)
        label = f"{parts[0]}.{parts[1]}" if len(parts) == 2 else rest
        pk = next((k for k in ("path", "file_path", "query", "command", "url") if k in args), None)
        arg_str = _fmt_arg(args.get(pk)) if pk else ""
        return f"⬡ {label}" + (f"  {arg_str}" if arg_str else "")

    sem = _SEMANTICS.get(tool)
    if sem is None:
        first_val = next(iter(args.values()), None) if args else None
        arg_str = _fmt_arg(first_val) if first_val is not None else ""
        return f"⚙ {tool}" + (f"  {arg_str}" if arg_str else "")

    icon, verb, pk, sk = sem
    pval = args.get(pk, "") if pk else ""
    # Shell commands: head-first truncation — command name must never be lost
    if tool == "run_shell_command":
        arg_str = _fmt_command(str(pval).strip()) if pval else ""
    else:
        arg_str = _fmt_arg(pval)
    if sk and sk != pk and arg_str:
        sval = args.get(sk, "")
        if sval:
            arg_str += "  " + _fmt_arg(sval)

    parts = [icon]
    if verb:
        parts.append(verb)
    if arg_str:
        parts.append(arg_str)
    return " ".join(parts)


def _fmt_duration(ms: int) -> str:
    if ms < 1000:
        return f"{ms}ms"
    return f"{ms / 1000:.1f}s"


# ── Diff / preview rendering ──────────────────────────────────────────────────

_DIFF_CONTEXT_LINES = 2
_WRITE_PREVIEW_LINES = 16


def _lexer_for(path: str) -> str:
    """Guess Pygments lexer name from file extension."""
    suffix = Path(path).suffix.lower()
    return {
        ".py": "python", ".js": "javascript", ".ts": "typescript",
        ".json": "json", ".yaml": "yaml", ".yml": "yaml",
        ".md": "markdown", ".sh": "bash", ".bash": "bash",
        ".html": "html", ".css": "css", ".toml": "toml",
        ".go": "go", ".rs": "rust", ".java": "java", ".c": "c",
        ".cpp": "cpp", ".h": "c",
    }.get(suffix, "text")


def _diff_lines(text: str) -> list[str]:
    """Lines as ``replace`` sees them: split at ``\\n`` only, which is kept."""
    return re.findall(r"[^\n]*\n|[^\n]+", text or "")


def _diff_rows(
    old: str, new: str, *, context: int = _DIFF_CONTEXT_LINES, name: str = "file",
) -> list[tuple[str, str]]:
    """The unified diff as ``(type, text)`` rows.

    The first two lines of ``unified_diff`` are the file header, and each
    other line says what it is in its first character. A test for ``---`` or
    ``+++`` would take a deleted ``-- old`` for a header.
    """
    old_lines, new_lines = _diff_lines(old), _diff_lines(new)
    # The sanitizer drops a CR, so each one is made visible: two different
    # lines must not look equal, and a CR can end a comment. Only the CRLF
    # endings of a text that uses no other ending are left out.
    ended = [ln for ln in old_lines + new_lines if ln.endswith("\n")]
    eol = "\r\n" if ended and all(ln.endswith("\r\n") for ln in ended) else "\n"
    final_newline_differs = (old or "").endswith("\n") != (new or "").endswith("\n")
    if old_lines and new_lines and not final_newline_differs and not old_lines[-1].endswith("\n"):
        # Neither text ends its last line, so that is no difference. Without
        # this, ``x`` -> ``x\ny`` would show ``x`` as deleted and added again.
        old_lines[-1] += eol
        new_lines[-1] += eol
    rows: list[tuple[str, str]] = []
    kinds = {"+": "add", "-": "del", "@": "hunk"}
    for n, line in enumerate(difflib.unified_diff(
        old_lines, new_lines, fromfile=f"a/{name}", tofile=f"b/{name}", n=context,
    )):
        kind = "header" if n < 2 else kinds.get(line[0], "context")
        line_text = line.removesuffix(eol).removesuffix("\n").replace("\r", "␍")
        # Only a file name in the header can still hold a line break.
        rows.append((kind, line_text.replace("\n", "␊")))
        if final_newline_differs and not line.endswith("\n"):
            rows.append(("note", "\\ No newline at the end"))
    return rows


_DIFF_STYLES = {"header": "bold", "hunk": "cyan", "add": "green", "del": "red"}


def _cut_to_width(text: str, width: int) -> list[str]:
    """Cut by width, not at words: Rich's word wrap drops the spaces at a cut.

    Not ``rich.cells.chop_cells``: it reverses the text in Rich 13.0.
    """
    parts, start, used = [], 0, 0
    for n, ch in enumerate(text):
        # U+FE0F makes the character before it wide, which ``cell_len`` of one
        # character cannot see: the row would be too long, and Rich wraps it.
        cells = 1 if ch == "\ufe0f" else cell_len(ch)
        if used + cells > width and n > start:
            parts.append(text[start:n])
            start, used = n, 0
        used += cells
    return [*parts, text[start:]]


def _print_diff_rows(console: Console, rows: list[tuple[str, str]]) -> None:
    # ``Text``, not markup: the lines are file content, and ``x[i]`` would lose
    # ``[i]`` as a tag while a stray ``[/b]`` raises and drops the rest of the
    # diff. Wrapped here, because Rich continues a long line at column 0: an
    # added ``… -v`` would show ``-v`` as a deleted line of its own.
    width = max(console.width - 3, 2)
    for kind, line in rows:
        # Tab stops count from the edge of the screen: counted from the sign, a
        # leading tab would look equal to the eight spaces that replace it.
        shown = sanitize_terminal_text(line[1:])
        body = ("   " + shown).expandtabs(8)[3:]
        for n, part in enumerate(_cut_to_width(body, width)):
            sign = "↪" if n else line[0]
            console.print(Text("  ").append(sign + part, _DIFF_STYLES.get(kind, "dim")))
        # Said, not dropped in silence: the file gets these characters, and
        # without this row two different lines can look equal.
        hidden = len(line) - 1 - len(shown)
        if hidden:
            console.print(Text(f"  \\ {hidden} hidden control character(s) in the line above", "yellow"))


def _render_replace_diff(console: Console, path: str, old: str, new: str) -> None:
    """Print a colored unified diff for a replace operation."""
    name = Path(path).name if path else "file"
    _print_diff_rows(console, _diff_rows(old, new, name=name))


def _render_proposed_replace(console: Console, old: str, new: str) -> bool:
    """Print every line of a ``replace`` call for approval. ``False``: no change to show."""
    context = len(_diff_lines(old)) + len(_diff_lines(new))
    rows = [r for r in _diff_rows(old, new, context=context) if r[0] not in ("header", "hunk")]
    _print_diff_rows(console, rows)
    return bool(rows)


def _render_write_preview(console: Console, path: str, content: str) -> None:
    """Print a syntax-highlighted preview of written content."""
    if not content:
        return
    # File content, often model-written: no control byte reaches the terminal
    # through the Syntax renderer either.
    lines = sanitize_terminal_text(content).splitlines()
    preview = "\n".join(lines[:_WRITE_PREVIEW_LINES])
    hidden = max(0, len(lines) - _WRITE_PREVIEW_LINES)
    lexer = _lexer_for(path)
    try:
        syn = Syntax(preview, lexer, theme="monokai", line_numbers=False,
                     background_color="default", indent_guides=False)
        console.print(Padding(syn, (0, 0, 0, 2)))
    except Exception:
        for line in lines[:_WRITE_PREVIEW_LINES]:
            console.print(f"  [dim]{_inert(line)}[/dim]")
    if hidden > 0:
        console.print(f"  [dim]… +{hidden} lines[/dim]")


# ── Output buffer ─────────────────────────────────────────────────────────────

_MAX_DISPLAY_LINES = 8
_MAX_DISPLAY_CHARS = 1200


@dataclass
class _OutputBuffer:
    _lines: list[str] = field(default_factory=list)
    _current: str = field(default="")

    def feed(self, chunk: str) -> None:
        """Accept a raw output chunk.

        Handles: multi-chunk, empty chunks, incomplete newlines, bare \\r
        (progress-bar overwrite), ANSI codes, \\r\\n Windows endings.
        """
        if not chunk:
            return
        # Normalize Windows CRLF → LF before bare-\r processing
        chunk = chunk.replace("\r\n", "\n")
        combined = self._current + chunk
        parts = combined.split("\n")
        for part in parts[:-1]:
            # Bare \r: carriage-return overwrite — keep only last segment
            self._lines.append(part.split("\r")[-1])
        # Partial line: same \r semantics for any in-progress overwrite
        self._current = parts[-1].split("\r")[-1]

    def flush(self) -> None:
        """Commit any partial line to _lines."""
        if self._current:
            self._lines.append(self._current)
            self._current = ""

    def render(self) -> tuple[str, int]:
        """Return (visible_text, hidden_line_count) with tail-biased truncation.

        - Escape sequences and other control characters removed
        - Trailing blank lines removed
        - Last _MAX_DISPLAY_LINES lines kept; earlier lines folded
        - visible_text capped at _MAX_DISPLAY_CHARS chars
        """
        all_lines = list(self._lines)
        if self._current:
            all_lines.append(self._current)
        # Strip ANSI, consolidate warnings, then drop trailing blank lines
        clean = [sanitize_terminal_text(_strip_ansi(ln)) for ln in all_lines]
        clean = _consolidate_warnings(clean)
        while clean and not clean[-1].strip():
            clean.pop()
        total = len(clean)
        if total == 0:
            return "", 0
        if total <= _MAX_DISPLAY_LINES:
            text = "\n".join(clean)
            hidden = 0
        else:
            # Tail-biased: errors/results typically appear at the end
            visible = clean[-_MAX_DISPLAY_LINES:]
            hidden = total - _MAX_DISPLAY_LINES
            text = "\n".join(visible)
        if len(text) > _MAX_DISPLAY_CHARS:
            text = "…" + text[-(_MAX_DISPLAY_CHARS - 1):]
        return text, hidden


# ── Per-call state ────────────────────────────────────────────────────────────

@dataclass
class _ToolState:
    tool: str
    call_id: str
    header: str
    buffer: _OutputBuffer = field(default_factory=_OutputBuffer)
    start_ts: float = field(default_factory=monotonic)
    show_output: bool = True   # True → render buffered output at completion
    diff_context: dict = field(default_factory=dict)  # populated for replace/write_file
    _timer: object = field(default=None, repr=False)  # threading.Timer | None


# ── Output summary helpers ────────────────────────────────────────────────────

def _diff_stats(old: str, new: str) -> tuple[int, int]:
    """Return (added_lines, removed_lines) for a replace operation."""
    kinds = [kind for kind, _ in _diff_rows(old, new)]
    return kinds.count("add"), kinds.count("del")


def _save_full_output(lines: list[str]) -> str:
    """Write full buffered output to a temp file; return the path."""
    fd, path = tempfile.mkstemp(prefix="agentao_output_", suffix=".txt")
    try:
        os.write(fd, "\n".join(lines).encode())
    finally:
        os.close(fd)
    return path


def _build_output_summary(state: "_ToolState", status: str, visible: str, hidden: int) -> str:
    """Build a short annotation string for the completion footer.

    Returns a dim hint like  "42 lines"  /  "+3 −1"  /  "→ /tmp/agentao_xyz.txt"
    or a combination. Empty string when nothing useful to show.
    """
    parts: list[str] = []

    # ── Shell / read / search: line count + optional full-output file ──────────
    if visible or hidden:
        shown_lines = len(visible.splitlines()) if visible else 0
        total = shown_lines + hidden
        if total > 0:
            parts.append(f"{total} lines")
        char_truncated = visible.startswith("…")
        if (hidden > 0 or char_truncated) and state.show_output:
            # Truncated output (by line count or char cap) — save full content
            try:
                path = _save_full_output(list(state.buffer._lines))
                parts.append(f"full → {path}")
            except Exception:
                pass

    # ── Replace: +added −removed ───────────────────────────────────────────────
    if status == "ok" and state.diff_context.get("kind") == "replace":
        added, removed = _diff_stats(
            state.diff_context.get("old", ""),
            state.diff_context.get("new", ""),
        )
        if added or removed:
            parts.append(f"+{added} \u2212{removed}")

    # ── Write: N lines written ─────────────────────────────────────────────────
    if status == "ok" and state.diff_context.get("kind") == "write":
        n = len((state.diff_context.get("content") or "").splitlines())
        if n:
            parts.append(f"{n} lines")

    return "  ".join(parts)


# ── DisplayController ─────────────────────────────────────────────────────────

class DisplayController:
    """Consume AgentEvents and render a semantic, low-noise tool display."""

    def __init__(
        self,
        console: Console,
        get_status: Callable[[], object],
    ) -> None:
        self._console = console
        self._get_status = get_status
        self._states: dict[str, _ToolState] = {}
        self._active_calls: set[str] = set()   # for tool aggregation
        self._lock = threading.Lock()

    # ── Public entry point ────────────────────────────────────────────────────

    def on_event(self, event: AgentEvent) -> None:
        try:
            t = event.type
            d = event.data
            if t == EventType.TOOL_START:
                self._on_tool_start(
                    d.get("tool", ""),
                    d.get("args", {}),
                    d.get("call_id") or d.get("tool", ""),
                )
            elif t == EventType.TOOL_OUTPUT:
                self._on_tool_output(
                    d.get("chunk", ""),
                    d.get("call_id") or d.get("tool", ""),
                )
            elif t == EventType.TOOL_COMPLETE:
                self._on_tool_complete(
                    d.get("call_id") or d.get("tool", ""),
                    d.get("status", "ok"),
                    d.get("duration_ms", 0),
                    d.get("error"),
                )
            elif t == EventType.AGENT_START:
                self._on_agent_start(d)
            elif t == EventType.AGENT_END:
                self._on_agent_end(d)
        except Exception:
            pass

    # ── Spinner helpers ───────────────────────────────────────────────────────

    def _stop_spinner(self) -> None:
        st = self._get_status()
        if st is not None:
            try:
                st.stop()
            except Exception:
                pass

    def _start_spinner(self, text: Optional[str] = None) -> None:
        st = self._get_status()
        if st is not None:
            try:
                if text:
                    st.update(text)
                st.start()
            except Exception:
                pass

    def _update_spinner(self, text: str) -> None:
        st = self._get_status()
        if st is not None:
            try:
                st.update(text)
            except Exception:
                pass

    # ── Progress timer ────────────────────────────────────────────────────────

    def _arm_progress_timer(self, call_id: str, header: str, start_ts: float) -> None:
        """Start a daemon timer that updates the spinner with elapsed time."""
        def _tick() -> None:
            with self._lock:
                if call_id not in self._states:
                    return
            elapsed = monotonic() - start_ts
            self._update_spinner(f"[dim]{header}[/dim]  [dim]{elapsed:.1f}s[/dim]")
            # Schedule next tick
            t = threading.Timer(_PROGRESS_INTERVAL, _tick)
            t.daemon = True
            with self._lock:
                state = self._states.get(call_id)
                if state is not None:
                    state._timer = t
                    t.start()

        t = threading.Timer(_PROGRESS_DELAY, _tick)
        t.daemon = True
        with self._lock:
            state = self._states.get(call_id)
            if state is not None:
                state._timer = t
        t.start()

    def _cancel_progress_timer(self, state: _ToolState) -> None:
        if state._timer is not None:
            try:
                state._timer.cancel()
            except Exception:
                pass
            state._timer = None

    # ── Tool lifecycle ────────────────────────────────────────────────────────

    def _on_tool_start(self, tool: str, args: dict, call_id: str) -> None:
        # A sub-agent's row carries its ``[name n/max]`` label in front of the
        # tool name. Everything keyed on the name — the header's icon and
        # verb, shell output, the diff — reads the bare name; the label goes
        # back in front of the header.
        label, tool = _split_subagent_label(tool)
        # Escaped once, here, because every use below is Rich markup: the
        # header carries the model's arguments (a path, a command) and the
        # label, either of which Rich would otherwise read as tags — dropping
        # text, or raising on a stray closing tag and losing the line.
        header = _build_header(tool, args)
        header = _inert(f"{label} {header}" if label else header)
        show_output = tool in _OUTPUT_TOOLS

        # Collect diff context for write/edit tools
        diff_ctx: dict = {}
        if tool == "replace":
            diff_ctx = {
                "kind": "replace",
                "path": args.get("file_path", ""),
                "old": args.get("old_text", ""),
                "new": args.get("new_text", ""),
            }
        elif tool == "write_file":
            diff_ctx = {
                "kind": "write",
                "path": args.get("file_path", ""),
                "content": args.get("content", ""),
            }

        state = _ToolState(
            tool=tool, call_id=call_id, header=header,
            show_output=show_output, diff_context=diff_ctx,
        )

        with self._lock:
            is_parallel = len(self._active_calls) > 0
            self._active_calls.add(call_id)
            self._states[call_id] = state

        self._stop_spinner()
        if is_parallel:
            # Secondary tool in a parallel batch — indent to signal grouping
            self._console.print(f"  [dim]+ {header}[/dim]")
        else:
            self._console.print(f"[bold yellow]{header}[/bold yellow]")
        self._start_spinner(f"[dim]⚙ {header}[/dim]")

        # Arm progress timer (fires after _PROGRESS_DELAY seconds)
        self._arm_progress_timer(call_id, header, state.start_ts)

    def _on_tool_output(self, chunk: str, call_id: str) -> None:
        # All output — including shell — is buffered and shown at completion.
        # This prevents screen flooding and handles \r progress bars correctly.
        with self._lock:
            state = self._states.get(call_id)
        if state is not None:
            state.buffer.feed(chunk)
        # Orphaned chunks (no matching state) are silently discarded.

    def _on_tool_complete(
        self,
        call_id: str,
        status: str,
        duration_ms: int,
        error: Optional[str],
    ) -> None:
        with self._lock:
            state = self._states.pop(call_id, None)
            self._active_calls.discard(call_id)
            still_active = len(self._active_calls) > 0

        if state is None:
            if not still_active:
                self._start_spinner("[bold yellow]Thinking…[/bold yellow]")
            return

        self._cancel_progress_timer(state)

        # ── Flush buffer and decide what to show ──────────────────────────────
        state.buffer.flush()
        # show_output=True  → expanded tool (shell): always show tail
        # show_output=False → collapsed tool: show tail only on error so the
        #                     cause is visible; on success show diff/preview
        render_buf = state.show_output or (status == "error")
        visible = ""
        hidden = 0
        if render_buf:
            visible, hidden = state.buffer.render()
            if visible:
                for line in visible.splitlines():
                    self._console.print("  " + line, markup=False, highlight=False)
                if hidden > 0:
                    self._console.print(f"  [dim]… +{hidden} lines[/dim]")

        # ── Diff / preview for write tools (success only) ─────────────────────
        has_diff = bool(state.diff_context) and status == "ok"
        if has_diff:
            ctx = state.diff_context
            if ctx.get("kind") == "replace":
                _render_replace_diff(self._console, ctx["path"], ctx["old"], ctx["new"])
            elif ctx.get("kind") == "write":
                _render_write_preview(self._console, ctx["path"], ctx["content"])

        # ── Completion line ───────────────────────────────────────────────────
        # Suppress footer for fast, successful, silent tools — the header alone is enough.
        has_visible_output = bool(visible)
        show_footer = (
            status != "ok"
            or has_visible_output
            or has_diff
            or duration_ms >= _FAST_MS
        )
        if show_footer:
            dur_str = f"  [dim]{_fmt_duration(duration_ms)}[/dim]" if duration_ms > 0 else ""
            summary = _build_output_summary(state, status, visible, hidden)
            summary_str = f"  [dim]{_inert(summary)}[/dim]" if summary else ""
            if status == "ok":
                self._console.print(f"[green]✓[/green] [dim]{state.header}[/dim]{dur_str}{summary_str}")
            elif status == "cancelled":
                reason = f"  [dim]{_inert(error)}[/dim]" if error else ""
                self._console.print(f"[yellow]✗[/yellow] [dim]{state.header}[/dim]{dur_str}{reason}")
            else:  # error
                err_str = (
                    f"  [dim red]{_inert(_shorten(error or '', 80))}[/dim red]"
                    if error else ""
                )
                self._console.print(f"[red]✗[/red] [dim]{state.header}[/dim]{dur_str}{err_str}{summary_str}")
            self._console.print()

        # Only restore "Thinking…" once the last tool in a parallel batch is done
        if not still_active:
            self._start_spinner("[bold yellow]Thinking…[/bold yellow]")

    # ── Sub-agent lifecycle ───────────────────────────────────────────────────

    # The rules below are Rich markup, so every value is escaped: unescaped,
    # the ``[name]`` label is read as a tag and disappears, and the task —
    # the model's text — could restyle or hide the line.

    def _on_agent_start(self, d: dict) -> None:
        label = _inert(f"[{d.get('agent', 'agent')}]")
        task = d.get("task", "")
        _t = (task[:_TASK_TEXT_MAX - 1] + "…") if len(task) > _TASK_TEXT_MAX else task
        task_preview = f": [dim]{_inert(_t)}[/dim]" if _t else ""
        self._stop_spinner()
        self._console.rule(f"[bold cyan]▶ {label}{task_preview}[/bold cyan]", style="cyan")
        self._start_spinner(f"[bold cyan]{label} Running…[/bold cyan]")

    def _on_agent_end(self, d: dict) -> None:
        label = _inert(f"[{d.get('agent', 'agent')}]")
        state = d.get("state", "completed")
        error = d.get("error")

        # A counter that is missing is not known — the sub-agent raised before
        # it could be read — so it is left out rather than shown as zero.
        parts = []
        if d.get("turns") is not None:
            parts.append(f"{d['turns']} turns")
        if d.get("tool_calls") is not None:
            parts.append(f"{d['tool_calls']} tool calls")
        if d.get("tokens") is not None:
            parts.append(f"~{d['tokens']:,} tokens")
        if d.get("duration_ms") is not None:
            parts.append(_fmt_duration(d["duration_ms"]))
        if error:
            parts.append(_inert(_shorten(error, 50)))
        stats = " · ".join(parts)

        if state == "completed":
            style = "cyan"
        elif state == "cancelled":
            # The user's own Ctrl+C, not a crash. ``error`` is empty on this
            # path by design, so without the label the rule would be a bare
            # line of statistics — and red would report the cancel as a
            # failure, which is the surface half of #244.
            style, stats = "dim", " · ".join(["cancelled"] + parts)
        else:
            style = "red"
        self._stop_spinner()
        self._console.rule(f"[bold {style}]◀ {label}  {stats}[/bold {style}]", style=style)
        self._start_spinner("[bold yellow]Thinking…[/bold yellow]")
