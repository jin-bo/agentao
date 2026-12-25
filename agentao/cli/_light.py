"""The parts of the ``agentao`` command that run without the ``[cli]`` extras.

An ACP Registry client launches Agentao as ``uvx agentao@<version> --acp`` and
logs in with ``--login``. Neither needs ``rich`` or ``prompt_toolkit``, so
:func:`agentao.cli.entrypoint` routes them here before its extras check. This
module, the argument parser and everything they import must stay free of
those packages; ``tests/test_cli_bare_install.py`` holds that line.
"""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING, Any, Callable, List, Optional, Sequence

if TYPE_CHECKING:
    from ..tools.base import RegistrableTool


def run_acp_mode(
    resume: Optional[str] = None,
    trusted_roots: Sequence[str] = (),
    *,
    load_plugins: bool = True,
    plugin_dirs: Sequence[str] = (),
    extra_tools_factory: "Optional[Callable[[], Sequence[RegistrableTool]]]" = None,
) -> None:
    """Launch Agentao as an ACP stdio JSON-RPC server.

    ``resume`` forwards the ``--resume`` selector into ACP mode: ``None``
    starts fresh, ``""`` resumes the latest saved session on the first
    ``session/new``, and a string resumes that specific session.
    ``trusted_roots`` are the ``--trust-project PATH`` grants (design §5.4).
    ``load_plugins=False`` is ``--no-plugins``, and ``plugin_dirs`` are the
    ``--plugin-dir`` directories (``docs/design/acp-plugins.md`` §3.6).
    ``extra_tools_factory`` is the host's, from :func:`agentao.cli.entrypoint`.
    """
    from agentao.acp.__main__ import main as acp_main

    # Only what was given, so a plain launch makes the call it always made.
    kwargs: dict = {}
    if trusted_roots:
        kwargs["trusted_roots"] = tuple(trusted_roots)
    if not load_plugins:
        kwargs["load_plugins"] = False
    if plugin_dirs:
        kwargs["plugin_dirs"] = tuple(plugin_dirs)
    if extra_tools_factory is not None:
        kwargs["extra_tools_factory"] = extra_tools_factory
    acp_main(resume=resume, **kwargs)


def _build_parser():
    """Build the top-level argument parser with subcommands."""
    import argparse

    from agentao import __version__

    parser = argparse.ArgumentParser(prog="agentao", add_help=False)
    parser.add_argument(
        "-h", "--help",
        dest="show_help",
        action="store_true",
        default=False,
        help="Show this help message and exit.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"agentao {__version__}",
        help="Show the version and exit.",
    )
    parser.add_argument("-p", "--print", dest="prompt", nargs="?", const="", default=None)
    parser.add_argument(
        "--resume",
        dest="resume",
        nargs="?",
        const="",
        default=None,
        metavar="SESSION_ID",
        help=(
            "Resume a saved session. Omit SESSION_ID to resume the latest. "
            "With --acp, the first session/new resumes instead of starting blank."
        ),
    )
    parser.add_argument(
        "--acp",
        dest="acp",
        action="store_true",
        default=False,
        help="Launch Agentao as an Agent Client Protocol (ACP) server.",
    )
    parser.add_argument(
        "--stdio",
        dest="stdio",
        action="store_true",
        default=False,
        help=(
            "Use stdio transport for ACP mode (currently the only supported "
            "transport — implied by --acp)."
        ),
    )
    parser.add_argument(
        "--login",
        dest="login",
        action="store_true",
        default=False,
        help=(
            "Configure the LLM provider Agentao's ACP sessions use "
            "(~/.agentao/llm.json) and exit. Also how an ACP client runs "
            "Terminal Auth; takes precedence over --acp."
        ),
    )
    parser.add_argument(
        "--trust-project",
        dest="trust_project_roots",
        action="append",
        default=[],
        metavar="PATH",
        help=(
            "With --acp: trust the project rooted at PATH (repeatable) for sessions "
            "whose cwd resolves to it, without saving the decision. A client "
            "cannot grant trust."
        ),
    )
    parser.add_argument(
        "--plugin-dir",
        dest="plugin_dirs",
        action="append",
        default=[],
        metavar="DIR",
        help="Load a plugin from DIR (repeatable).",
    )
    parser.add_argument(
        "--no-plugins",
        dest="no_plugins",
        action="store_true",
        default=False,
        help="With --acp: load no plugins in ACP sessions.",
    )

    subparsers = parser.add_subparsers(dest="subcommand")

    subparsers.add_parser("init")

    from .run import add_run_subparser
    add_run_subparser(subparsers)

    from .mcp_auth import add_mcp_subparser
    add_mcp_subparser(subparsers)

    from .trust_ui import add_trust_subparser
    add_trust_subparser(subparsers)

    from .memory_import import add_memory_subparser
    add_memory_subparser(subparsers)

    _sub_plugin_dir_kwargs = dict(
        dest="sub_plugin_dirs", action="append", default=None,
        metavar="DIR", help="Load a plugin from DIR (repeatable).",
    )

    plugin_parser = subparsers.add_parser("plugin")
    plugin_parser.add_argument("--plugin-dir", **_sub_plugin_dir_kwargs)
    plugin_sub = plugin_parser.add_subparsers(dest="plugin_action")
    plugin_list_p = plugin_sub.add_parser("list", help="List loaded plugins")
    plugin_list_p.add_argument("--plugin-dir", **_sub_plugin_dir_kwargs)
    plugin_list_p.add_argument(
        "--json", dest="json_output", action="store_true",
        help="Output as JSON",
    )

    skill_parser = subparsers.add_parser("skill")
    skill_parser.add_argument("--plugin-dir", **_sub_plugin_dir_kwargs)
    skill_sub = skill_parser.add_subparsers(dest="skill_action")

    install_p = skill_sub.add_parser("install", help="Install a skill from GitHub")
    install_p.add_argument("ref", help="GitHub ref: owner/repo[:path][@ref]")
    install_p.add_argument(
        "--scope", choices=["global", "project"], default=None,
        help="Install scope (default: auto-detect)",
    )
    install_p.add_argument(
        "--force", action="store_true",
        help="Overwrite existing skill",
    )

    remove_p = skill_sub.add_parser("remove", help="Remove an installed skill")
    remove_p.add_argument("name", help="Skill name to remove")
    remove_p.add_argument(
        "--scope", choices=["global", "project"], default=None,
        help="Scope to remove from (default: auto-detect)",
    )

    list_p = skill_sub.add_parser("list", help="List installed skills")
    list_p.add_argument(
        "--installed", action="store_true",
        help="Show only managed installs",
    )
    list_p.add_argument(
        "--json", dest="json_output", action="store_true",
        help="Output as JSON",
    )

    update_p = skill_sub.add_parser("update", help="Update installed skill(s)")
    update_p.add_argument("name", nargs="?", default=None, help="Skill name to update")
    update_p.add_argument(
        "--all", dest="update_all", action="store_true",
        help="Update all managed skills",
    )
    update_p.add_argument(
        "--scope", choices=["global", "project"], default=None,
        help="Scope to update (default: auto-detect)",
    )

    doctor_parser = subparsers.add_parser(
        "doctor",
        help="Aggregate Agentao health signals (config, plugins, permissions, …).",
    )
    doctor_parser.add_argument(
        "--json", dest="json_output", action="store_true",
        help="Emit a single JSON document instead of a human-readable report.",
    )

    config_parser = subparsers.add_parser(
        "config",
        help="Inspect or validate Agentao configuration.",
    )
    config_sub = config_parser.add_subparsers(dest="config_action")
    config_validate_p = config_sub.add_parser(
        "validate",
        help="Report config errors in settings, permissions, MCP, replay, memory.",
    )
    config_validate_p.add_argument(
        "--json", dest="json_output", action="store_true",
        help="Emit a single JSON document instead of a human-readable report.",
    )

    return parser


def dispatch_acp_or_login(
    parser: Any, args: Any, extras: List[str],
    *, extra_tools_factory: "Optional[Callable[[], Sequence[RegistrableTool]]]" = None,
) -> bool:
    """Run ``--login`` or ``--acp`` if requested; ``False`` means neither.

    Login comes first: a Terminal Auth client may append ``--login`` to the
    ``--acp`` it launches with (the ACP spec) or replace it (the Registry's
    description), and either way it must not get a server. Both modes refuse
    leftovers, since ``parse_known_args`` would otherwise swallow a typo'd
    flag and start a server that reads stdin to EOF and exits 0, which a
    client reads as "login succeeded".

    Calls go through the ``agentao.cli`` package so tests can monkeypatch
    ``run_login`` / ``run_acp_mode`` there.
    """
    if not (args.login or args.acp):
        return False
    import agentao.cli as _cli

    if extras:
        parser.error("unrecognized arguments: " + " ".join(extras))
    if args.login:
        sys.exit(_cli.run_login())
    roots = list(getattr(args, "trust_project_roots", None) or [])
    from pathlib import Path

    bad = [r for r in roots if not Path(r).is_dir()]
    if bad:
        parser.error("--trust-project: not a directory: " + ", ".join(bad))
    plugin_dirs = list(getattr(args, "plugin_dirs", None) or [])
    no_plugins = bool(getattr(args, "no_plugins", False))
    if no_plugins and plugin_dirs:
        parser.error("--no-plugins cannot be combined with --plugin-dir")
    bad = [d for d in plugin_dirs if not Path(d).is_dir()]
    if bad:
        parser.error("--plugin-dir: not a directory: " + ", ".join(bad))
    # Only what was given, so a plain launch makes the call it always made.
    kwargs: dict = {"resume": args.resume}
    if roots:
        kwargs["trusted_roots"] = roots
    if no_plugins:
        kwargs["load_plugins"] = False
    if plugin_dirs:
        kwargs["plugin_dirs"] = [str(Path(d).resolve()) for d in plugin_dirs]
    if extra_tools_factory is not None:
        kwargs["extra_tools_factory"] = extra_tools_factory
    _cli.run_acp_mode(**kwargs)
    return True


def refuse_acp_only_flags(args: Any) -> None:
    """Exit 2 when a flag that only means something with ``--acp`` came without it."""
    if args.stdio:
        sys.stderr.write(
            "agentao: --stdio requires --acp (no other transport mode uses stdio)\n"
        )
        sys.exit(2)
    if getattr(args, "no_plugins", False):
        sys.stderr.write(
            "agentao: --no-plugins requires --acp (other modes load the plugins "
            "you installed; remove one to stop it)\n"
        )
        sys.exit(2)
    if getattr(args, "trust_project_roots", None):
        sys.stderr.write(
            "agentao: --trust-project PATH requires --acp; `agentao run --trust-project` "
            "trusts one run, and `agentao trust allow` saves the decision\n"
        )
        sys.exit(2)


def run_light(
    argv: List[str],
    *, extra_tools_factory: "Optional[Callable[[], Sequence[RegistrableTool]]]" = None,
) -> bool:
    """Handle *argv* if it asks for ``--acp`` / ``--login`` / ``mcp`` / ``memory`` / ``--version``; else ``False``.

    Only consulted when one of those tokens is present, so every other
    command still meets the extras check first. A command line that does not
    parse, or where the token belongs to something else (``plugin list
    --acp``), is left to the full entry point and its usual errors.
    """
    parser = _build_parser()
    try:
        args, extras = parser.parse_known_args(argv)
    except SystemExit as e:
        if e.code == 0:
            raise  # a subcommand's ``-h`` printed its help; printing it twice helps no one
        if next((t for t in argv if not t.startswith("-")), None) in ("mcp", "memory"):
            # Its subparser already printed its usage error; handing
            # the line to the full entry point would print it a second time.
            raise
        return False
    if args.subcommand in ("mcp", "memory") and not (args.login or args.acp):
        if getattr(args, "show_help", False):
            parser.print_help()
            sys.exit(0)
        if extras:
            parser.error("unrecognized arguments: " + " ".join(extras))
        refuse_acp_only_flags(args)
        if args.subcommand == "memory":
            from .memory_import import handle_memory_subcommand

            sys.exit(handle_memory_subcommand(args))
        from .mcp_auth import handle_mcp_subcommand

        sys.exit(handle_mcp_subcommand(args))
    if not (args.login or args.acp):
        return False
    if getattr(args, "show_help", False):
        parser.print_help()
        sys.exit(0)
    return dispatch_acp_or_login(
        parser, args, extras, extra_tools_factory=extra_tools_factory,
    )
