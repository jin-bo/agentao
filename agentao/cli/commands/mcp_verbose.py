"""``/mcp verbose [server]`` — the slow diagnostic view of each MCP server.

Bare ``/mcp`` stays a one-line-per-server summary. This view adds, per
server: how it is started (command or URL), the names of its env vars and
headers, how it signs in, which of its tools are registered and which a tool
filter hid, its resources and templates, and its skills.

**What is hidden.** This is a list of rules, not a guarantee: a secret in
a spot no rule covers (a bare token as a positional arg) is still printed.

- Env vars and headers show their names only, as ``KEY=*****``.
- A server URL shows only ``scheme://host[:port]``. Its path, query,
  fragment and userinfo are hidden: Zapier-style URLs carry a key in the
  path.
- ``load_mcp_config`` expands ``${VAR}`` in ``args``, so the live config can
  hold a key that the file only names. The args come from the raw
  ``mcp.json`` entry instead, and only when that entry, expanded, is exactly
  what the client runs. Otherwise (a server a host or ACP passed in, a file
  edited since startup) only the program name is shown.
- In the args shown, :func:`mask_args` hides the value of every
  ``KEY=VALUE`` arg, the arg after a flag whose name says it holds a secret
  (``--token``, ``--api-key``, ``--header``, …), the word after ``Bearer`` or
  ``Basic``, and redacts any ``scheme://`` arg (``https://``, a database
  DSN) like a server URL. A value
  that is only a ``${VAR}`` reference stays: it is a name, not a value.

Every string a server wrote goes through ``sanitize_terminal_text`` and
``rich.markup.escape``.

Resources are the only network requests here: one listing per server that
declares them, the same requests ``/mcp resources`` makes. A failure on one
server is reported on its own line and does not stop the others.
"""

from __future__ import annotations

import shlex
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from rich.markup import escape

from ...security.terminal_text import sanitize_terminal_text
from .._globals import console

if TYPE_CHECKING:
    from ..app import AgentaoCLI

#: Resources or templates shown per server before "… N more". Tools and
#: skills are listed whole: a diagnostic view that hides a callable tool's
#: name is no diagnostic.
MAX_LISTED = 10

from ...security.arg_mask import (  # noqa: F401 — re-exported: tests and callers import them from here
    _AUTH_SCHEME_RE,
    _SECRET_FLAG_RE,
    _URL_ARG_RE,
    _VAR_ONLY_RE,
    MASK,
    mask_args,
    redact_url,
)


def _clean(text: Any) -> str:
    return escape(" ".join(sanitize_terminal_text(str(text)).split()))


def _clean_keep_spaces(text: Any) -> str:
    """Like :func:`_clean`, but keeps runs of spaces: they matter inside quotes."""
    text = sanitize_terminal_text(str(text)).replace("\n", "\\n").replace("\t", "\\t")
    return escape(text)


def _masked_names(mapping: Any) -> str:
    if not isinstance(mapping, dict) or not mapping:
        return ""
    return ", ".join(f"{k}=*****" for k in sorted(str(k) for k in mapping))


def _raw_entries(cli: AgentaoCLI) -> Dict[str, Dict[str, Any]]:
    """Unexpanded ``mcpServers`` entries, user scope winning like the loader.

    Read quietly: startup already warned about a broken file, and this runs
    on every ``/mcp verbose``.
    """
    from ...mcp.config import _read_json_object
    from ...paths import user_root

    entries: Dict[str, Dict[str, Any]] = {}
    paths: List[Path] = []
    try:
        paths.append(user_root() / "mcp.json")
    except Exception:
        pass
    from .._utils import project_config_root

    # An untrusted project's entries are not what runs: a live server of the
    # same name came from elsewhere, so its args are never taken from here.
    if _project_trusted(cli):
        paths.append(project_config_root(cli.agent) / ".agentao" / "mcp.json")
    for path in paths:
        try:
            servers = _read_json_object(path)[0].get("mcpServers")
        except Exception:
            continue
        if not isinstance(servers, dict):
            continue
        for name, cfg in servers.items():
            if isinstance(cfg, dict) and name not in entries:
                entries[name] = cfg
    return entries


def command_display(live: Dict[str, Any], raw: Optional[Dict[str, Any]]) -> str:
    """The command line to show, with the file's ``${VAR}`` spellings kept.

    The raw args are shown only when they expand to exactly the live args,
    so a value that came from the environment is never printed, and then
    through :func:`mask_args` and quoted with ``shlex.join``. Not markup.
    """
    from ...mcp.config import expand_env_vars

    command = str(live.get("command", ""))
    live_args = live.get("args") or []
    if not live_args:
        return command
    if raw is not None:
        raw_args = raw.get("args")
        raw_command = raw.get("command")
        if (
            isinstance(raw_args, list)
            and all(isinstance(a, str) for a in raw_args)
            and raw_command == live.get("command")
            and [expand_env_vars(a) for a in raw_args] == list(live_args)
        ):
            return shlex.join([command, *mask_args(raw_args)])
    return f"{command} (args hidden: not read from mcp.json)"


def _auth_line(client: Any) -> str:
    from ...mcp.config import resolve_oauth

    config = client.config
    if client.transport_type == "stdio":
        return "n/a (stdio)"
    try:
        oauth = resolve_oauth(config)
    except Exception as exc:
        return f"invalid oauth config: {_clean(exc)}"
    if oauth is None:
        headers = config.get("headers") or {}
        if isinstance(headers, dict) and any(
            isinstance(k, str) and k.lower() == "authorization" for k in headers
        ):
            return "Authorization header"
        return "off (\"oauth\": false)"
    name = _clean(client.name)
    if getattr(client.status, "value", client.status) == "needs_auth":
        return f"OAuth: login required — run /mcp login {name}"
    try:
        profile = oauth.get("profile")
        record = client.oauth_runtime.store.load(config.get("url", ""), profile)
    except Exception:
        record = None
    if record is None:
        return f"OAuth: no credentials stored (/mcp login {name} if the server asks)"
    # A stored record says nothing about whether the token still works; the
    # summary line above says whether the connection does.
    return "OAuth: credentials stored" + (f" (profile {_clean(profile)})" if profile else "")


def _registered_tool_names(cli: AgentaoCLI, server: str) -> set:
    registry = cli.agent.tools
    names = set()
    for tool in registry.list_tools():
        if registry.origin(tool.name) != "mcp":
            continue
        if getattr(tool, "_server_name", None) != server:
            continue
        mcp_tool = getattr(tool, "_mcp_tool", None)
        if mcp_tool is not None:
            names.add(mcp_tool.name)
    return names


def _availability(cli: AgentaoCLI) -> Any:
    """What the next request offers, as one answer for the whole report.

    The same ``compute_availability`` the chat loop asks, so the Tools line
    and each tool's own line cannot disagree (D8). ``None`` when it cannot be
    told; the report is then phase B's.
    """
    from ...runtime.tool_availability import ToolAvailability, compute_availability

    agent = cli.agent
    try:
        avail = compute_availability(agent.tools, agent.llm)
    except Exception:
        return None
    return avail if isinstance(avail, ToolAvailability) else None


def _excluded_tool_names(cli: AgentaoCLI, server: str, avail: Any) -> set:
    """Server-side names of this server's tools ``avail`` leaves out."""
    if avail is None:
        return set()
    registry = cli.agent.tools
    names = set()
    for name in avail.excluded:
        tool = registry.tools.get(name)
        if getattr(tool, "_server_name", None) != server:
            continue
        mcp_tool = getattr(tool, "_mcp_tool", None)
        if mcp_tool is not None:
            names.add(mcp_tool.name)
    return names


def _schema_lines(cli: AgentaoCLI, server: str, avail: Any = None) -> List[str]:
    """A line per registered tool whose schema has names some APIs refuse.

    On an endpoint with verified rules (docs/design/mcp-tool-schema-compat.md
    D8), a tool one of them refuses is listed as not offered there, and each
    name says what the rules say about it: refused, accepted or not verified.
    Elsewhere the lines are phase B's. Names are server text, so each piece
    goes through :func:`_clean` once (it already escapes Rich markup); the
    pieces come capped and one-line from ``schema_compat.describe``.
    """
    from ...mcp.schema_compat import TOP_LEVEL, describe, has_top_level, one_line
    from ...mcp.schema_rules import UNVERIFIED, finding_status, refusing_rule, rules_for

    key = avail.key if avail is not None else None
    excluded = avail.excluded if avail is not None else frozenset()
    with_rules = bool(rules_for(key))
    status = (lambda f: finding_status(f, key)) if with_rules else None
    registry = cli.agent.tools
    lines: List[str] = []
    for tool in sorted(registry.list_tools(), key=lambda t: t.name):
        if registry.origin(tool.name) != "mcp":
            continue
        if getattr(tool, "_server_name", None) != server:
            continue
        error = getattr(tool, "schema_check_error", None)
        if isinstance(error, str):
            lines.append(
                f"    • [dim]{_clean(tool.name)}: schema not checked ({_clean(error)})[/dim]"
            )
            continue
        findings = getattr(tool, "schema_findings", None)
        if not isinstance(findings, tuple) or not findings:
            continue
        refused = refusing_rule(findings, key) if with_rules else None
        shown, left_out = describe(
            findings, status=status, pin=refused[0] if refused is not None else None,
        )
        text = "; ".join(_clean(s) for s in shown)
        if left_out:
            text += f"; … {left_out} more"
        if tool.name in excluded:
            # Whether the tool is left out is the availability's answer; the
            # rule only says which one and when it was verified.
            if refused is not None:
                rule = refused[1]
                what = rule.category + (f" {rule.chars[0]!r}" if rule.chars else "")
                why = (
                    f"a rule verified {_clean(rule.evidence)} refuses "
                    f"{_clean(one_line(what))} here"
                )
            else:
                why = "a verified rule refuses a name here"
            lines.append(
                f"    • [error]Not offered on this endpoint[/error]: "
                f"{_clean(tool.name)} ({why}): {text}"
            )
        elif refused is not None:
            # A rule matches, but the decision failed and kept the tool: it
            # is offered, and the request may fail over it.
            lines.append(
                f"    • [warning]Could not decide whether {_clean(tool.name)} is "
                f"offered on this endpoint; it is offered[/warning]: {text}"
            )
        elif with_rules:
            if any(
                f.placement == TOP_LEVEL and finding_status(f, key) == UNVERIFIED
                for f in findings
            ):
                lines.append(
                    f"    • [warning]Top-level property names not verified on "
                    f"this endpoint[/warning] in {_clean(tool.name)}: {text}"
                )
            else:
                lines.append(
                    f"    • [dim]Property names in {_clean(tool.name)}: {text}[/dim]"
                )
        elif has_top_level(findings):
            lines.append(
                f"    • [warning]Property names some model APIs refuse[/warning] "
                f"in {_clean(tool.name)}: {text}"
            )
        else:
            # Below the top level only: the API probed so far accepted those.
            lines.append(
                f"    • [dim]Property names below the top level in "
                f"{_clean(tool.name)}: {text}[/dim]"
            )
    return lines


def _listing(label: str, items: List[str], cap: Optional[int] = None) -> str:
    if not items:
        return f"    • {label}: (none)"
    shown = ", ".join(items if cap is None else items[:cap])
    more = 0 if cap is None else len(items) - cap
    suffix = f", … {more} more" if more > 0 else ""
    return f"    • {label}: {shown}{suffix}"


def _resource_lines(manager: Any, client: Any) -> List[str]:
    from ...mcp.resources import (
        McpResourceError,
        visible_resources,
        visible_templates,
        walk_all_pages,
    )

    name = client.name
    if not manager.resources_allowed(name):
        return ["    • Resources: [dim]disabled by config[/dim]"]
    if getattr(client.status, "value", client.status) != "connected":
        # A listing would try to reconnect (or hit a login wall); the summary
        # line above already says why the server is down.
        return ["    • Resources: (not connected)"]
    if not client.supports_resources:
        return ["    • Resources: (not declared)"]

    def resource_page(cursor):
        page = manager.list_resources(name, cursor)
        return page.resources, page.next_cursor

    def template_page(cursor):
        page = manager.list_resource_templates(name, cursor)
        return page.templates, page.next_cursor

    lines = []
    try:
        resources = visible_resources(walk_all_pages(name, resource_page, "resources"))
        lines.append(_listing("Resources", [
            f"{_clean(r.title or r.name)} [dim]({_clean(r.uri)})[/dim]" for r in resources
        ], cap=MAX_LISTED))
    except Exception as exc:
        return [f"    • Resources: [red]{_clean(exc)}[/red]"]
    try:
        templates = visible_templates(walk_all_pages(name, template_page, "resource templates"))
        lines.append(_listing("Resource templates", [
            f"{_clean(t.title or t.name)} [dim]({_clean(t.uri_template)})[/dim]"
            for t in templates
        ], cap=MAX_LISTED))
    except McpResourceError as exc:
        if exc.kind != "unsupported":
            lines.append(f"    • Resource templates: [red]{_clean(exc)}[/red]")
    except Exception as exc:
        lines.append(f"    • Resource templates: [red]{_clean(exc)}[/red]")
    return lines


_UNSET: Any = object()


def server_detail_lines(
    cli: AgentaoCLI, client: Any, raw: Optional[Dict[str, Any]], avail: Any = _UNSET,
) -> List[str]:
    """The detail lines under one server, as Rich markup.

    ``avail`` is the one availability answer of the whole report
    (:func:`show_verbose` passes it to every server); called alone, the
    function takes its own.
    """
    config = client.config if isinstance(client.config, dict) else {}
    lines: List[str] = []
    if client.transport_type == "stdio":
        lines.append(f"    • Command: {_clean_keep_spaces(command_display(config, raw))}")
        if config.get("cwd"):
            lines.append(f"    • Cwd: {_clean(config['cwd'])}")
        env = _masked_names(config.get("env"))
        if env:
            lines.append(f"    • Env: {_clean(env)}")
    else:
        lines.append(f"    • URL: {_clean(redact_url(str(config.get('url', ''))))}")
        headers = _masked_names(config.get("headers"))
        if headers:
            lines.append(f"    • Headers: {_clean(headers)}")
    lines.append(f"    • Auth: {_auth_line(client)}")

    offered = sorted({t.name for t in client.tools})
    registered = _registered_tool_names(cli, client.name)
    if avail is _UNSET:
        avail = _availability(cli)
    excluded = _excluded_tool_names(cli, client.name, avail)
    lines.append(_listing(
        "Tools", [_clean(n) for n in offered if n in registered and n not in excluded],
    ))
    hidden = [n for n in offered if n not in registered]
    if hidden and getattr(client.status, "value", client.status) == "connected":
        lines.append(
            f"    • [dim]Not offered to the model (tool filter or name clash): "
            f"{', '.join(_clean(n) for n in hidden)}[/dim]"
        )

    lines.extend(_schema_lines(cli, client.name, avail))

    lines.extend(_resource_lines(cli.agent.mcp_manager, client))

    if client.skills_requested:
        lines.extend(_skill_lines(cli, client))
    return lines


def _skill_lines(cli: AgentaoCLI, client: Any) -> List[str]:
    """Each skill's name, with ``(active)`` / ``(disabled)`` from this session."""
    from ...mcp.skills import model_name

    entries = list(client.skill_entries)
    if not entries and client.skills_problem:
        return [f"    • Skills: [red]{_clean(client.skills_problem)}[/red]"]
    manager = getattr(cli.agent, "skill_manager", None)
    # ``or``: a host-injected manager may carry ``None`` here.
    active = getattr(manager, "active_skills", None) or {}
    disabled = getattr(manager, "disabled_skills", None) or ()
    names = []
    for e in entries:
        label = _clean(e.name or e.uri)
        full = model_name(e.label, e.uri)
        tags = [t for t, on in (("active", full in active), ("disabled", full in disabled)) if on]
        if tags:
            label += f" [dim]({', '.join(tags)})[/dim]"
        if e.unavailable:
            label += f" [dim](unavailable: {_clean(e.unavailable)})[/dim]"
        names.append(label)
    return [_listing("Skills", names)]


def _loaded_project_servers(cli: AgentaoCLI) -> tuple:
    """The project ``mcp.json`` servers this agent connected. They connect
    once, at start, so a decision taken since adds or removes none
    (``commands/trust.py::session_load``)."""
    from ...trust import TrustDecision
    from .trust import session_load

    decision = getattr(cli.agent, "project_trust", None)
    return session_load(cli, decision).mcp if isinstance(decision, TrustDecision) else ()


def _project_trusted(cli: AgentaoCLI) -> bool:
    """Whether the project's ``mcp.json`` args may be read: only when this
    agent connected servers from it."""
    return bool(_loaded_project_servers(cli))


def _withheld_line(cli: AgentaoCLI) -> Optional[str]:
    """The project ``mcp.json`` servers this session did not load, by name,
    and why: not trusted, or trusted since start and waiting for a restart."""
    from ...trust import TrustDecision, redecide
    from .._utils import project_config_root

    decision = getattr(cli.agent, "project_trust", None)
    if not isinstance(decision, TrustDecision):
        return None
    from ..trust_ui import _servers
    from .trust import session_load

    load = session_load(cli, decision)
    skip = set(load.mcp) | set(load.mcp_ignored)  # loaded, or another source's name
    names = [name for name, _cmd in _servers(project_config_root(cli.agent) / ".agentao" / "mcp.json",
                                              "mcpServers") if name not in skip]
    if not names:
        return None
    if redecide(decision).trusted:
        return (f"[warning]Not loaded, restart agentao to load:[/warning] {_clean(', '.join(names))} "
                "[dim](trusted after this agentao started; see /trust)[/dim]")
    return (f"[warning]Withheld, the project is not trusted:[/warning] {_clean(', '.join(names))} "
            "[dim](see /trust)[/dim]")


def show_verbose(cli: AgentaoCLI, server: str = "") -> None:
    """Print each server's summary line, then its detail lines."""
    from .mcp import print_server_summary

    withheld = _withheld_line(cli)
    manager = cli.agent.mcp_manager
    if not manager or not manager.clients:
        console.print("\n[warning]No MCP servers configured.[/warning]")
        if withheld:
            console.print(withheld)
        console.print("[info]Add servers to .agentao/mcp.json or use /mcp add[/info]\n")
        return
    clients = dict(manager.clients)
    if server and server not in clients:
        console.print(f"\n[error]MCP server '{_clean(server)}' not found.[/error]\n")
        return

    raw = _raw_entries(cli)
    statuses = {s["name"]: s for s in manager.get_server_status()}
    names = [server] if server else sorted(clients)
    # One answer for the whole report: every server's lines say what the
    # same request would offer (D8).
    avail = _availability(cli)
    console.print(f"\n[info]MCP Servers ({len(names)}):[/info]\n")
    for name in names:
        status = statuses.get(name)
        if status is not None:
            print_server_summary(status)
        else:
            console.print(f"  [cyan]{_clean(name)}[/cyan]")
        try:
            detail = server_detail_lines(cli, clients[name], raw.get(name), avail)
        except Exception as exc:  # one broken server must not hide the rest
            detail = [f"    • [red]details unavailable: {_clean(exc)}[/red]"]
        for line in detail:
            console.print(line, soft_wrap=True)
        console.print()
    if withheld and not server:
        console.print(withheld + "\n")
