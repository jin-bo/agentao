"""``agentao memory import``, and the report it shares with ``/memory import``.

Runs without the ``[cli]`` extras (see ``_light``): a user of ACP or
``agentao run`` migrates from a bare install. It builds no agent, so it needs
no API key and starts no MCP server or plugin.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable, List

from ..security.terminal_text import sanitize_terminal_text

if TYPE_CHECKING:
    # Every launch builds the parser from this module; keep it cheap.
    from ..memory.migration import ImportResult

_IMPORT_HELP = (
    "Import the long-term memories agentao 0.5.x saved in memory.db into the "
    "Markdown memory files. Reads ~/.agentao/memory.db; an existing memory "
    "file is never changed."
)
_PROJECT_HELP = (
    "Also import .agentao/memory.db of the current directory into the project's "
    "memory file. That database may have come with the repository, and what it "
    "holds reaches every later session of this project."
)


def add_memory_subparser(subparsers: Any) -> None:
    p = subparsers.add_parser("memory", help="Import memories saved by agentao 0.5.x.")
    actions = p.add_subparsers(dest="memory_action")
    # No abbreviations: ``--project`` is the consent, so ``--pro`` must not give it.
    imp = actions.add_parser(
        "import", help=_IMPORT_HELP, description=_IMPORT_HELP, allow_abbrev=False,
    )
    imp.add_argument("--project", dest="memory_project", action="store_true", help=_PROJECT_HELP)


def result_lines(results: Iterable[ImportResult]) -> List[str]:
    """The report, as plain text safe for a terminal."""
    lines = []
    for r in results:
        name = "User memory" if r.scope == "user" else "Project memory"
        count = f"{r.rows} {'memory' if r.rows == 1 else 'memories'}"
        if r.status == "imported":
            lines.append(f"{name}: imported {count} into {r.target}")
            if r.truncated:
                lines.append(
                    "  Only the start of this file reaches the model; the newest memories are at "
                    "the end. Shorten it, or ask the agent to consolidate it."
                )
        elif r.status == "skipped":
            lines.append(
                f"{name}: skipped, {r.target} already exists. Still in the database: {count}, "
                f"{r.source}. To import, rename that file, run the import "
                "again, then merge the two files."
            )
        elif r.status == "empty":
            lines.append(f"{name}: nothing to import from {r.source}")
        else:
            lines.append(f"{name}: failed, nothing imported from {r.source} ({r.error})")
        if r.leftover is not None:
            lines.append(
                f"  Warning: the temporary file {r.leftover} could not be deleted. It holds "
                "a copy of these memories, and /memory clear does not remove it. Delete it yourself."
            )
        if r.pending_review:
            lines.append(f"  {r.pending_review} pending review item(s) in that database are not imported.")
    return [sanitize_terminal_text(line) for line in lines]


def handle_memory_subcommand(args: argparse.Namespace) -> int:
    """``agentao memory import [--project]``; returns the exit status."""
    if getattr(args, "memory_action", None) != "import":
        sys.stderr.write("usage: agentao memory import [--project]\n")
        return 2
    from ..memory.files import MemoryFiles
    from ..memory.migration import import_legacy_stores
    from ..paths import user_root
    from ..trust import resolve_project_root

    wd = Path.cwd()
    files = MemoryFiles(user_root() / "memory", resolve_project_root(wd))
    results = import_legacy_stores(files, wd, project=args.memory_project)
    for line in result_lines(results):
        sys.stdout.write(line + "\n")
    return 1 if any(r.status == "failed" for r in results) else 0


__all__ = ["add_memory_subparser", "handle_memory_subcommand", "result_lines"]
