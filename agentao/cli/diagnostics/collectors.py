"""Per-section collectors for ``agentao doctor`` / ``agentao config validate``.

Each collector loads or probes one configuration surface and records its
findings into the shared :class:`DiagnosticReport`. None of them change runtime
startup semantics — they only report presence / parse-status / source paths.
"""

from __future__ import annotations

import importlib.util
import os
import json
import re
import stat
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .._globals import _plugin_inline_dirs
from .loaders import _load_json_object
from .models import DiagnosticReport, Finding


def _collect_settings(wd: Path, report: DiagnosticReport) -> Optional[Dict[str, Any]]:
    """Load this project's settings from the user's side, and record findings.

    The settings live in ``~/.agentao/project_settings.json``, keyed by
    project (design §5.3). Returns this project's settings (``None`` when the
    file is missing or unusable). The path is always reported in the section
    so consumers can see where the loader looked. A project
    ``.agentao/settings.json`` is never read for settings: its presence is
    reported, with the field names it holds, never their values.
    """
    from ...project_settings import (
        legacy_settings_path,
        load_project_settings,
        user_settings_path,
    )

    path = user_settings_path()
    data, status, finding = _load_json_object(
        path, area="settings", label="project_settings.json",
    )
    settings: Optional[Dict[str, Any]] = None
    if finding is not None:
        report.add(finding)
    elif data is not None:
        loaded, problem = load_project_settings(wd)
        if problem is not None:
            status = "malformed"
            report.add(Finding(
                level="error", area="settings", message=problem, source=str(path),
            ))
        else:
            settings = loaded

    section: Dict[str, Any] = {
        "path": str(path),
        "exists": status != "absent",
        "status": status,
    }
    if settings is not None:
        section["keys"] = sorted(settings.keys())

    legacy = legacy_settings_path(wd)
    legacy_data, legacy_status, _ = _load_json_object(
        legacy, area="settings", label="project settings.json",
    )
    if legacy_status != "absent":
        section["ignored_project_file"] = str(legacy)
        # Names only, escaped: they are the repository's, printed on the
        # terminal and in ``--json`` output.
        names = sorted(legacy_data) if legacy_data else []
        listed = ", ".join(json.dumps(n) for n in names[:10])
        if len(names) > 10:
            listed += f" and {len(names) - 10} more"
        held = f" (fields: {listed})" if names else ""
        report.add(Finding(
            level="warning",
            area="settings",
            message=(
                f"{legacy} is not read{held}: settings are yours, saved per "
                f"project in {path}. Use /mode and /replay, or edit that file."
            ),
            source=str(legacy),
        ))
    report.sections["settings"] = section
    return settings


# A query parameter whose *name* says it carries a credential. Some gateways
# take the key in the URL (``?key=…``, ``?api-key=…``, a signed ``sig=``), and a
# base URL is otherwise printed verbatim — in text, and in ``--json`` output a
# user pastes into an issue.
_CREDENTIAL_PARAM = re.compile(r"key|token|secret|pass|sig|auth|credential", re.IGNORECASE)


def _mask_url_credentials(url: Optional[str]) -> Optional[str]:
    """``url`` with its userinfo and credential-named query values masked.

    Everything else is left as written, so the report still shows which
    endpoint is configured. A value that does not parse as a URL is returned
    unchanged: it holds no userinfo or query to mask, and the diagnostic is
    more useful showing what was set.
    """
    if not url:
        return url
    try:
        parts = urlsplit(url)
    except ValueError:
        return url
    netloc = parts.netloc
    if "@" in netloc:
        netloc = "***@" + netloc.rsplit("@", 1)[1]
    query = parts.query
    if query:
        pairs = parse_qsl(query, keep_blank_values=True)
        query = urlencode(
            [(k, "***" if _CREDENTIAL_PARAM.search(k) else v) for k, v in pairs],
            safe="*",
        )
    if netloc == parts.netloc and query == parts.query:
        return url
    return urlunsplit((parts.scheme, netloc, parts.path, query, parts.fragment))


def _collect_provider(report: DiagnosticReport) -> None:
    """Report which LLM provider env vars are present (no secret values)."""
    from ...embedding.factory import resolve_provider_name
    provider = resolve_provider_name()
    api_key = os.getenv(f"{provider}_API_KEY")
    base_url = os.getenv(f"{provider}_BASE_URL")
    model = os.getenv(f"{provider}_MODEL")

    section: Dict[str, Any] = {
        "provider": provider,
        "api_key_present": bool(api_key),
        "base_url": _mask_url_credentials(base_url),
        "model": model,
    }
    temperature_raw = os.getenv("LLM_TEMPERATURE")
    if temperature_raw is not None:
        section["temperature_raw"] = temperature_raw
        try:
            float(temperature_raw)
        except ValueError:
            report.add(Finding(
                level="error",
                area="provider",
                message=(
                    f"LLM_TEMPERATURE='{temperature_raw}' is not a valid float."
                ),
                source="env:LLM_TEMPERATURE",
            ))
    max_tokens_raw = os.getenv("LLM_MAX_TOKENS")
    if max_tokens_raw is not None:
        section["max_tokens_raw"] = max_tokens_raw
        try:
            int(max_tokens_raw)
        except ValueError:
            report.add(Finding(
                level="error",
                area="provider",
                message=(
                    f"LLM_MAX_TOKENS='{max_tokens_raw}' is not a valid integer."
                ),
                source="env:LLM_MAX_TOKENS",
            ))

    report.sections["provider"] = section

    if not api_key:
        report.add(Finding(
            level="warning",
            area="provider",
            message=(
                f"{provider}_API_KEY is not set. LLM calls will fail until "
                f"the key is configured (run `agentao init` or edit .env)."
            ),
            source=f"env:{provider}_API_KEY",
        ))


def _collect_permissions(wd: Path, report: DiagnosticReport) -> None:
    """Load permission rules and capture parse-status findings.

    Deliberately **mirrors** ``embedding.permission_loader`` rather than
    calling it. That loader fails closed — it raises
    ``PermissionConfigError`` and lets session construction abort — and a
    doctor that propagates the same exception would exit at exactly the
    moment the user needs it. So the checks are duplicated here in a
    catch-and-report shape: same failures, same rule validator, all
    downgraded to Findings, and the report always finishes.

    The duplication is the standing risk. When the runtime loader's
    behaviour changes, this mirror has to move in the same commit or it
    goes on describing the old contract.
    """
    from ...paths import user_root

    ur = user_root()
    user_path = ur / "permissions.json"
    project_path = wd / ".agentao" / "permissions.json"

    section: Dict[str, Any] = {
        "user_path": str(user_path),
        "user_status": "absent",
        "project_path": str(project_path),
        "project_status": "absent",
        "rule_count": 0,
        "loaded_sources": [],
    }

    data, status, finding = _load_json_object(
        user_path, area="permissions", label="user-scope permissions.json",
    )
    section["user_status"] = status
    # Every branch below that the runtime loader would have raised on sets
    # this, so the "will not start" finding is emitted exactly once at the
    # end — including for an invalid *rule*, which is the likeliest new
    # failure and the one a per-rule message alone does not explain.
    unusable = finding is not None
    if finding is not None:
        report.add(finding)

    if status == "ok" and data is not None:
        from ...permissions import validate_permission_rules

        # Mirror the loader's *document*-level check as well: ``{"rule":
        # [...]}`` parses cleanly and drops every rule, so a doctor that ran
        # only the rule validator would report the file as healthy.
        stray_keys = sorted(k for k in data if k != "rules")
        rules = data.get("rules", [])
        rule_errors = validate_permission_rules(rules)
        if stray_keys or rule_errors:
            unusable = True
            section["user_status"] = "malformed"
            for key in stray_keys:
                report.add(Finding(
                    level="error",
                    area="permissions",
                    message=(
                        f"permissions.json has unknown top-level key {key!r} "
                        "(allowed: rules). A typo here is silent: the file "
                        "parses and every rule is dropped."
                    ),
                    source=str(user_path),
                ))
            for index, reason in rule_errors:
                where = "rules" if index is None else f"rules[{index}]"
                report.add(Finding(
                    level="error",
                    area="permissions",
                    message=f"permissions.json {where}: {reason}",
                    source=str(user_path),
                ))
        else:
            section["rule_count"] = len(rules)
            section["loaded_sources"].append(f"user:{user_path}")

    if unusable:
        # ``_load_json_object`` / the validator above already reported *what*
        # is wrong. Say what it now costs, which is no longer "the file is
        # ignored".
        report.add(Finding(
            level="error",
            area="permissions",
            message=(
                "Agentao will not start while user-scope permissions.json "
                "is unusable: a dropped deny rule silently becomes an ask, "
                "and for an mcp_* tool it becomes no prompt at all. Fix the "
                "file, or move it aside to run with defaults."
            ),
            source=str(user_path),
        ))

    if project_path.exists():
        section["project_status"] = "ignored"
        report.add(Finding(
            level="warning",
            area="permissions",
            message=(
                "Project-scope permissions.json is no longer honored "
                "(could grant capabilities the user never approved). "
                "Move custom rules to the user-scope file."
            ),
            source=str(project_path),
        ))

    report.sections["permissions"] = section


def _collect_sandbox(wd: Path, report: DiagnosticReport) -> None:
    """Flag a project-scope sandbox.json, which the runtime ignores.

    Asks the loader's own helper, so a project root that is the home
    directory (where the "project" file is the user file) is not flagged.
    """
    from ...paths import user_root
    from ...sandbox.policy import ignored_project_sandbox_config

    user_path = user_root() / "sandbox.json"
    project_path = wd / ".agentao" / "sandbox.json"
    section: Dict[str, Any] = {
        "user_path": str(user_path),
        "user_present": user_path.is_file(),
        "project_path": str(project_path),
        "project_status": "absent",
    }
    if ignored_project_sandbox_config(wd) is not None:
        section["project_status"] = "ignored"
        report.add(Finding(
            level="warning",
            area="sandbox",
            message=(
                "Project-scope sandbox.json is no longer honored (a "
                "checked-in or agent-written file could switch the sandbox "
                "off). Move settings to the user-scope file."
            ),
            source=str(project_path),
        ))
    report.sections["sandbox"] = section


def _validate_mcp_server_fields(servers: Dict[str, Any]) -> List[str]:
    """Return error messages for any server with non-string env/headers/args.

    The MCP runtime loader walks these fields and assumes every value is a
    string; non-string values raise ``TypeError`` from inside the env-var
    expansion regex. Validate them so the failure surfaces here rather than
    at agent startup.
    """
    messages: List[str] = []
    for name, cfg in servers.items():
        # Only ``true`` turns these on (docs/design/mcp-skills.md §5.1,
        # docs/design/mcp-tool-list-changed.md,
        # docs/design/tool-result-media.md); a ``"true"`` string would leave
        # them silently off.
        for flag in ("skills", "refresh_tools", "images"):
            value = cfg.get(flag)
            if value is not None and not isinstance(value, bool):
                messages.append(f"server {name!r}: {flag!r} must be true or false")
        for field_name in ("env", "headers"):
            value = cfg.get(field_name)
            if value is None:
                continue
            if not isinstance(value, dict):
                messages.append(
                    f"server {name!r}: {field_name!r} must be an object"
                )
                continue
            bad = [k for k, v in value.items() if not isinstance(v, str)]
            if bad:
                messages.append(
                    f"server {name!r}: {field_name!r} values must be strings "
                    f"(non-string keys: {', '.join(repr(k) for k in bad)})"
                )
        args = cfg.get("args")
        if args is None:
            continue
        if not isinstance(args, list):
            messages.append(f"server {name!r}: 'args' must be a list")
            continue
        if not all(isinstance(a, str) for a in args):
            messages.append(f"server {name!r}: 'args' must contain only strings")
    return messages


def _project_trusted(root: Path) -> bool:
    from ...trust import decide

    return decide(root).trusted


def _collect_trust(root: Path, report: DiagnosticReport) -> None:
    """The project's trust state and what it withholds (design §5.1).

    Read-only: the record is read, never written. A withheld project is a
    warning, not an error, so ``doctor`` still exits 0 for it.
    """
    from ...trust import decide
    from ..trust_ui import _state, project_resources

    decision = decide(root)
    counts = dict(project_resources(root).counts()) if decision.resources else {}
    report.sections["trust"] = {
        "project_root": str(decision.project_root),
        "state": _state(decision),
        "trusted": decision.trusted,
        "saved": decision.saved,
        "resources": list(decision.resources),
        "counts": counts,
        "problem": decision.problem,
    }
    if decision.problem and decision.resources:
        report.add(Finding(level="warning", area="trust",
                           message=f"project trust cannot be checked: {decision.problem}",
                           source=str(decision.project_root)))
    elif decision.resources and not decision.trusted:
        what = ", ".join(f"{n} {label}" for label, n in counts.items()) or ", ".join(decision.resources)
        report.add(Finding(level="warning", area="trust",
                           message=f"project not trusted ({_state(decision)}): {what} withheld; "
                                   "`agentao trust allow` trusts it",
                           source=str(decision.project_root)))


def _collect_mcp(wd: Path, report: DiagnosticReport) -> None:
    """Validate MCP config files and report server counts."""
    from ...paths import user_root

    ur = user_root()
    user_path = ur / "mcp.json"
    project_path = wd / ".agentao" / "mcp.json"

    section: Dict[str, Any] = {
        "user_path": str(user_path),
        "user_status": "absent",
        "user_server_count": 0,
        "project_path": str(project_path),
        "project_status": "absent",
        "project_server_count": 0,
        # The project file's servers load only for a trusted project.
        "project_trusted": _project_trusted(wd),
    }
    server_names: Dict[str, set] = {"user": set(), "project": set()}

    def _check(label: str, path: Path) -> None:
        data, status, finding = _load_json_object(
            path, area="mcp", label=f"{label}-scope mcp.json",
        )
        if finding is not None:
            report.add(finding)
        section[f"{label}_status"] = status
        if status != "ok" or data is None:
            return
        servers = data.get("mcpServers", {})
        if not isinstance(servers, dict):
            section[f"{label}_status"] = "malformed"
            report.add(Finding(
                level="error",
                area="mcp",
                message=f"'mcpServers' in {label}-scope mcp.json must be an object",
                source=str(path),
            ))
            return
        # Each entry value must also be a dict — the runtime loader's
        # ``_expand_config_env`` calls ``dict(config)`` on it and will raise
        # on a string/list/null, so validation should reject it up front.
        bad_entries = [
            name for name, cfg in servers.items() if not isinstance(cfg, dict)
        ]
        if bad_entries:
            section[f"{label}_status"] = "malformed"
            report.add(Finding(
                level="error",
                area="mcp",
                message=(
                    f"{label}-scope mcp.json has non-object server entries: "
                    f"{', '.join(repr(n) for n in bad_entries)}"
                ),
                source=str(path),
            ))
            return
        # The runtime loader's ``expand_env_vars`` walks ``env``, ``headers``,
        # and ``args`` and assumes every value is a string. Non-string values
        # would raise ``TypeError`` at startup. Validate them up front so the
        # failure is visible from ``config validate`` instead of first run.
        nested_errors = _validate_mcp_server_fields(servers)
        if nested_errors:
            section[f"{label}_status"] = "malformed"
            for msg in nested_errors:
                report.add(Finding(
                    level="error",
                    area="mcp",
                    message=f"{label}-scope mcp.json: {msg}",
                    source=str(path),
                ))
            return
        section[f"{label}_server_count"] = len(servers)
        server_names[label] = set(servers.keys())

    _check("user", user_path)
    _check("project", project_path)

    # User scope wins on name collision; the runtime drops project-scope
    # entries that share a name with a user entry and logs a warning. The
    # validator must mirror that so the user notices the project entry will
    # not take effect.
    shadowed = server_names["user"] & server_names["project"]
    if shadowed:
        section["shadowed_project_servers"] = sorted(shadowed)
        report.add(Finding(
            level="warning",
            area="mcp",
            message=(
                "Project-scope mcp.json entries are shadowed by user-scope "
                "entries with the same name (project entries ignored at "
                f"runtime): {', '.join(repr(n) for n in sorted(shadowed))}"
            ),
            source=str(project_path),
        ))

    report.sections["mcp"] = section


def _collect_replay(
    wd: Path,
    report: DiagnosticReport,
    settings_data: Optional[Dict[str, Any]],
) -> None:
    """Report effective replay configuration.

    Takes this project's already-parsed settings so the doctor doesn't
    open the same file twice. ``ReplayConfig.from_mapping`` is *deliberately*
    lenient at runtime — it coerces malformed values to defaults so a broken
    settings file never blocks startup. That leniency is the wrong default
    for an explicit validation command, so we walk the raw block first and
    surface findings for shapes that ``from_mapping`` would silently swallow.
    """
    from ...replay.config import (
        CAPTURE_FLAG_DEFAULTS,
        ReplayConfig,
        check_max_instances,
    )
    from ...project_settings import user_settings_path

    raw = settings_data.get("replay") if settings_data else None
    source = str(user_settings_path())

    if raw is not None and not isinstance(raw, dict):
        report.add(Finding(
            level="error",
            area="replay",
            message=(
                f"'replay' in the project settings must be an object, got "
                f"{type(raw).__name__}"
            ),
            source=source,
        ))
    elif isinstance(raw, dict):
        if "enabled" in raw and not isinstance(raw["enabled"], (bool, str)):
            report.add(Finding(
                level="error",
                area="replay",
                message=(
                    f"replay.enabled must be a bool or bool-like string, "
                    f"got {type(raw['enabled']).__name__}"
                ),
                source=source,
            ))
        if "max_instances" in raw:
            # The same reading runtime uses, so the verdict cannot drift.
            check = check_max_instances(raw["max_instances"])
            if check.level is not None:
                report.add(Finding(
                    level=check.level,
                    area="replay",
                    message=check.message,
                    source=source,
                ))
        raw_flags = raw.get("capture_flags")
        if raw_flags is not None and not isinstance(raw_flags, dict):
            report.add(Finding(
                level="error",
                area="replay",
                message=(
                    f"replay.capture_flags must be an object, got "
                    f"{type(raw_flags).__name__}"
                ),
                source=source,
            ))
        elif isinstance(raw_flags, dict):
            unknown = [k for k in raw_flags if k not in CAPTURE_FLAG_DEFAULTS]
            if unknown:
                report.add(Finding(
                    level="warning",
                    area="replay",
                    message=(
                        f"Unknown replay.capture_flags keys (ignored at "
                        f"runtime): {', '.join(repr(k) for k in unknown)}"
                    ),
                    source=source,
                ))
            for key, value in raw_flags.items():
                if key in CAPTURE_FLAG_DEFAULTS and not isinstance(value, (bool, str)):
                    report.add(Finding(
                        level="error",
                        area="replay",
                        message=(
                            f"replay.capture_flags[{key!r}] must be a bool or "
                            f"bool-like string, got {type(value).__name__}"
                        ),
                        source=source,
                    ))

    cfg = ReplayConfig.from_mapping(raw)
    report.sections["replay"] = {
        "source": source,
        "status": "ok",
        "enabled": cfg.enabled,
        "max_instances": cfg.max_instances,
        "capture_flags": dict(cfg.capture_flags),
        "deep_capture_enabled": cfg.deep_capture_enabled(),
    }


def _collect_acp_schema(report: DiagnosticReport) -> None:
    """Best-effort probe that the host/ACP schema exports still resolve."""
    section: Dict[str, Any] = {}
    try:
        from ...host.schema import (
            export_host_acp_json_schema,
            export_host_event_json_schema,
        )
        events_schema = export_host_event_json_schema()
        acp_schema = export_host_acp_json_schema()
        section["status"] = "ok"
        section["events_defs"] = len(events_schema.get("$defs", {}))
        section["acp_defs"] = len(acp_schema.get("$defs", {}))
    except Exception as exc:
        section["status"] = "error"
        section["error"] = f"{type(exc).__name__}: {exc}"
        report.add(Finding(
            level="error",
            area="acp_schema",
            message=f"Host/ACP schema export failed: {type(exc).__name__}: {exc}",
        ))
    report.sections["acp_schema"] = section


def _collect_memory(project_root: Path, report: DiagnosticReport) -> None:
    """Report the default memory files, without creating or reading any.

    The two Markdown files and the project's session-summary JSONL under
    ``~/.agentao/memory/``: path, existence, size, symlink, plus the mode of
    each directory. No content is read, and no SQLite database is opened.
    """
    from ...memory.files import MemoryFiles
    from ...memory.summaries import project_sessions_path
    from ...paths import user_root

    ur = user_root()
    if ur is None:
        report.sections["memory"] = {"root": None, "directories": [], "files": []}
        return
    memory = MemoryFiles(ur / "memory", project_root)

    def _probe(path: Path) -> Dict[str, Any]:
        entry: Dict[str, Any] = {"path": str(path), "exists": False}
        try:
            st = os.lstat(path)
        except FileNotFoundError:
            return entry
        except OSError as exc:
            entry["error"] = f"{type(exc).__name__}: {exc}"
            report.add(Finding(
                level="warning", area="memory",
                message=f"Memory path cannot be read: {entry['error']}",
                source=str(path),
            ))
            return entry
        entry["exists"] = True
        entry["symlink"] = stat.S_ISLNK(st.st_mode)
        entry["size"] = st.st_size
        entry["mode"] = f"{stat.S_IMODE(st.st_mode):04o}"
        return entry

    files = []
    for kind, path in (
        ("user", memory.user_path),
        ("project", memory.project_path),
        ("session_summaries", project_sessions_path(memory.root, project_root)),
    ):
        if path is None:  # no project key: only the user file is available
            continue
        entry = {"kind": kind, **_probe(path)}
        if entry.get("symlink"):
            report.add(Finding(
                level="warning", area="memory",
                message="Memory file is a symbolic link; it is not read.",
                source=str(path),
            ))
        files.append(entry)
    report.sections["memory"] = {
        "root": str(memory.root),
        "directories": [_probe(memory.root), _probe(memory.root / "projects")],
        "files": files,
    }


def _collect_plugins(report: DiagnosticReport) -> None:
    """Reuse ``collect_full_plugin_diagnostics`` for the plugin section.

    Shares the post-load registration simulation with ``agentao plugin list``
    so the two commands cannot drift on which plugins they consider failed.
    """
    from ...embedding.plugins.diagnostics import collect_full_plugin_diagnostics

    try:
        loaded, failed_plugins, diag = collect_full_plugin_diagnostics(
            inline_dirs=_plugin_inline_dirs or None,
        )
    except Exception as exc:
        report.sections["plugins"] = {
            "status": "error",
            "error": f"{type(exc).__name__}: {exc}",
        }
        report.add(Finding(
            level="error",
            area="plugins",
            message=f"Plugin discovery failed: {type(exc).__name__}: {exc}",
        ))
        return

    plugins = [
        {
            "name": p.name,
            "version": p.version,
            "source": p.source,
            "marketplace": p.marketplace,
            "qualified_name": p.qualified_name,
            "root_path": str(p.root_path),
            "status": "failed" if p.name in failed_plugins else "ok",
        }
        for p in loaded
    ]
    report.sections["plugins"] = {
        "status": "ok",
        "count": diag.plugin_count,
        "plugins": plugins,
        "warnings": [str(w) for w in diag.warnings],
        "errors": [str(e) for e in diag.errors],
    }
    for w in diag.warnings:
        report.add(Finding(level="warning", area="plugins", message=str(w)))
    for e in diag.errors:
        report.add(Finding(level="error", area="plugins", message=str(e)))


def _collect_optional_deps(report: DiagnosticReport) -> None:
    """Probe optional dependencies relevant to common features."""
    # Keep this list short — only deps the design doc explicitly allows
    # ("only where the feature is configured or obviously requested").
    probes = (
        ("rich", "cli"),
        ("prompt_toolkit", "cli"),
        ("readchar", "cli"),
        ("mcp", "mcp"),
        ("openai", "llm"),
        ("httpx", "web"),
    )
    deps: Dict[str, Dict[str, Any]] = {}
    for name, feature in probes:
        try:
            present = importlib.util.find_spec(name) is not None
        except (ImportError, ValueError):
            present = False
        deps[name] = {"feature": feature, "present": present}
    report.sections["optional_deps"] = deps
