"""MCP server configuration loading and env var expansion."""

import json
import logging
import math
import os
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Mapping, Optional, Set

if TYPE_CHECKING:
    from ..trust import TrustDecision

from .. import json_parse
from ..config_file import read_config_text

_logger = logging.getLogger(__name__)


McpServerConfig = Dict[str, Any]
"""
Expected keys per server:
  # Transport selector (optional) — see resolve_transport()
  type: str              — "stdio" | "sse" | "http" (aliases:
                           "streamable-http" / "streamable_http" →
                           "http"). When omitted, the transport is
                           inferred: 'command' → stdio, 'url' → http
                           (Streamable HTTP is the default for a bare
                           'url'; set type "sse" for the legacy SSE
                           transport).

  # Stdio transport
  command: str           — executable to spawn
  args: list[str]        — command-line arguments
  env: dict[str,str]     — extra env vars (supports $VAR / ${VAR})
  cwd: str               — working directory

  # Streamable HTTP transport (default for a URL server) / SSE transport
  url: str               — endpoint URL
  headers: dict[str,str] — HTTP headers

  oauth: false | dict    — see resolve_oauth(). Absent → OAuth on for a URL
                           server with no Authorization header; false → off;
                           a dict carries optional client_id, client_secret
                           ($VAR expanded), callback_port, redirect_host,
                           profile (a separate stored login for the same URL).

  # Common
  timeout: int | dict    — see resolve_timeouts(); int = connect/startup
                           seconds (default 60), or {startup, request}
                           to also bound each tool call after init.
  trust: bool            — skip confirmation if True
  resources: bool        — false hides the server from the generic resource
                           tools (docs/design/mcp-resources.md)
  images: bool           — true lets the server's tool results carry one
                           image to the model's next request
                           (docs/design/tool-result-media.md); only ``true``
                           counts
  skills: bool           — true opts in to the MCP Skills extension
                           (docs/design/mcp-skills.md); only ``true`` counts
  refresh_tools: bool    — true follows the server's
                           ``notifications/tools/list_changed``: its tools are
                           re-listed before the next model request
                           (docs/design/mcp-tool-list-changed.md); only
                           ``true`` counts
"""


class McpTransportConfigError(ValueError):
    """A server config selects an unusable transport.

    Raised by :func:`resolve_transport` when an explicit ``type`` is not one
    of the known transports, or when the transport a config resolves to is
    missing its required key (``command`` for stdio; ``url`` for sse/http).

    It is a :class:`ValueError` subclass so it flows through the same
    ``connect()`` failure path as the legacy "No transport configured" error,
    and — unlike a timeout-coercion fallback — it **fails closed**: a typo in
    ``type`` must never silently resolve to the wrong protocol.
    """


#: Transports the client can dispatch. ``unknown`` is a sentinel for
#: "no ``type`` and no ``command``/``url``", turned into the legacy
#: "No transport configured" error by ``connect()``.
_KNOWN_TRANSPORTS = ("stdio", "sse", "http")

#: Case-insensitive aliases folded onto a canonical transport. Only the
#: unambiguous Streamable-HTTP spellings are accepted; a bare "streamable"
#: (or any other value) fails closed via :class:`McpTransportConfigError`.
_TRANSPORT_ALIASES = {
    "streamable-http": "http",
    "streamable_http": "http",
    "streamablehttp": "http",
}

_ENV_VAR_RE = re.compile(r"\$\{([^}]+)\}|\$([A-Za-z_][A-Za-z0-9_]*)")

_DEFAULT_STARTUP_TIMEOUT = 60.0

_TIMEOUT_KEYS = ("startup", "request")


def _positive_or(value: Any, default: Optional[float]) -> Optional[float]:
    """Return ``value`` as a finite positive float, else ``default``.

    Rejects (returns ``default`` for):
    - ``bool`` — it is an ``int`` subclass, so ``True`` would otherwise sail
      through as ``1.0``;
    - non-numeric types and non-positive numbers;
    - non-finite floats (``inf`` / ``nan`` — ``json.loads`` parses the
      ``Infinity`` / ``NaN`` literals) and integers so large that
      ``float()`` overflows. Either would later blow up ``timedelta()``;
      catching them here keeps :func:`resolve_timeouts` total (never raises).
    """
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)) and value > 0:
        try:
            result = float(value)
        except (OverflowError, ValueError):
            return default
        return result if math.isfinite(result) else default
    return default


def _coerce_timeout(value: Any, default: Optional[float], label: str) -> Optional[float]:
    """Resolve one timeout slot, warning when a *present* value is unusable.

    A missing key (``value is None``) silently takes ``default`` — an unset
    timeout is normal, not a misconfiguration. But a present-but-invalid value
    (wrong type, non-positive, non-finite) is almost always a config mistake
    that would otherwise vanish without trace, so it is logged.
    """
    if value is None:
        return default
    resolved = _positive_or(value, None)
    if resolved is None:
        _logger.warning(
            "MCP 'timeout.%s': ignoring invalid value %r (need a positive finite "
            "number); falling back to %s.",
            label,
            value,
            f"{default:g}s" if default is not None else "no per-request limit",
        )
        return default
    return resolved


def resolve_timeouts(config: McpServerConfig) -> tuple[float, Optional[float]]:
    """Resolve a server's ``timeout`` into ``(startup, request)`` seconds.

    ``timeout`` accepts two forms:

    * an ``int`` / ``float`` — the legacy form. Bounds the *connection /
      startup* phase (it is handed to the URL transport — SSE or Streamable
      HTTP — and bounds the ``initialize()`` / ``list_tools()`` handshake);
      per-request tool calls stay unbounded (the MCP SDK default). Fully
      backward compatible.
    * an object ``{"startup": int, "request": int}`` — both keys optional.
      ``startup`` bounds connection/initialization (default 60 s);
      ``request`` bounds each tool call *after* init (``None`` = unbounded).

    Note: agentao's legacy ``timeout`` governs the *connect* phase (it is
    passed to ``sse_client``), so a legacy int maps to ``startup`` — the
    opposite of opencode #33977, whose legacy timeout meant *request*. The
    architectural difference is deliberate; don't "fix" it to match.

    Never raises: malformed / non-positive / non-finite values fall back to
    the defaults (``startup`` → 60 s, ``request`` → unbounded) and are logged
    via :func:`_coerce_timeout`. ``startup`` is therefore always a finite
    positive float; ``request`` is that or ``None``.
    """
    raw = config.get("timeout")
    if isinstance(raw, dict):
        unknown = sorted(set(raw) - set(_TIMEOUT_KEYS))
        if unknown:
            _logger.warning(
                "MCP 'timeout': ignoring unknown key(s) %s (expected 'startup' "
                "and/or 'request').",
                unknown,
            )
        startup = _coerce_timeout(raw.get("startup"), _DEFAULT_STARTUP_TIMEOUT, "startup")
        return startup, _coerce_timeout(raw.get("request"), None, "request")
    if raw is None:
        # Absent (or explicit null) → default startup, unbounded request.
        return _DEFAULT_STARTUP_TIMEOUT, None
    return _coerce_timeout(raw, _DEFAULT_STARTUP_TIMEOUT, "timeout"), None


def resolve_transport(config: McpServerConfig, *, return_source: bool = False):
    """Resolve a server config to its transport, **failing closed**.

    Returns one of ``"stdio"``, ``"sse"``, ``"http"``, or ``"unknown"`` (the
    last only when there is neither an explicit ``type`` nor a
    ``command``/``url`` to infer from — ``connect()`` turns that into the
    legacy "No transport configured" error).

    Resolution:

    1. **Explicit ``type``** — lowercased and alias-folded
       (``streamable-http`` / ``streamable_http`` / ``streamablehttp`` →
       ``http``). Anything outside :data:`_KNOWN_TRANSPORTS` raises
       :class:`McpTransportConfigError`.
    2. **No ``type``** — inferred: ``command`` → ``stdio``; else ``url`` →
       ``http`` (Streamable HTTP is the default for a bare ``url``; set
       ``type: "sse"`` for legacy SSE); else ``"unknown"``.
    3. **Required-key check** — a concrete transport must carry its key
       (``stdio`` → ``command``; ``sse``/``http`` → ``url``). A mismatch
       (e.g. ``{"type": "http", "command": ...}`` with no ``url``) raises
       :class:`McpTransportConfigError` rather than deferring to a downstream
       ``KeyError`` in the ``_connect_*`` methods.

    Unlike :func:`resolve_timeouts` (which warns and falls back to a *safe*
    default), transport selection fails closed: a bad ``type`` would otherwise
    silently connect to the wrong protocol under the Streamable-HTTP default.

    With ``return_source=True`` returns ``(transport, source)`` where
    ``source`` is ``"explicit"`` (``type`` was set) or ``"inferred"``. Callers
    use it to scope the bare-``url``-defaulted-to-http connect hint.
    """
    raw_type = config.get("type")
    if raw_type is not None:
        if not isinstance(raw_type, str):
            raise McpTransportConfigError(
                f"MCP 'type' must be a string, got {type(raw_type).__name__} "
                f"({raw_type!r}); expected one of {', '.join(_KNOWN_TRANSPORTS)}."
            )
        normalized = raw_type.strip().lower()
        transport = _TRANSPORT_ALIASES.get(normalized, normalized)
        if transport not in _KNOWN_TRANSPORTS:
            raise McpTransportConfigError(
                f"Unknown MCP transport type {raw_type!r}; expected one of "
                f"{', '.join(_KNOWN_TRANSPORTS)} "
                f"(aliases: streamable-http / streamable_http → http)."
            )
        source = "explicit"
    elif config.get("command"):
        transport, source = "stdio", "inferred"
    elif config.get("url"):
        transport, source = "http", "inferred"
    else:
        transport, source = "unknown", "inferred"

    # Required-key validation for concrete transports (fail closed, not KeyError).
    if transport == "stdio" and not config.get("command"):
        raise McpTransportConfigError(
            "MCP transport 'stdio' requires a 'command' field."
        )
    if transport in ("sse", "http") and not config.get("url"):
        raise McpTransportConfigError(
            f"MCP transport {transport!r} requires a 'url' field."
        )

    return (transport, source) if return_source else transport


class McpOAuthConfigError(ValueError):
    """A server's ``oauth`` key is malformed.

    Fails closed like :class:`McpTransportConfigError`: a typo in the block
    that names a pre-registered client must not quietly fall back to dynamic
    registration with a different identity.
    """


#: Keys the ``oauth`` object may carry (docs/design/mcp-oauth.md §5.4). There is
#: deliberately no ``scopes``: the SDK replaces the requested scope with the
#: 401 challenge's, so the key would be accepted and ignored.
#: Authorization-request parameters the login sets itself;
#: ``oauth.authorization_params`` may add others but never replace these.
RESERVED_AUTHORIZATION_PARAMS = frozenset({
    "response_type", "client_id", "redirect_uri", "state", "code_challenge",
    "code_challenge_method", "scope", "resource",
})

_OAUTH_KEYS = (
    "client_id", "client_secret", "callback_port", "redirect_host", "profile",
    "authorization_params",
)


def resolve_oauth(config: McpServerConfig) -> Optional[Dict[str, Any]]:
    """Whether a server uses OAuth, and with which settings. Fails closed.

    Returns ``None`` when OAuth does not apply: a stdio server, ``"oauth":
    false``, or a URL server whose ``headers`` already carry an
    ``Authorization`` header (in any casing) — a 401 there is an ordinary
    failure. Otherwise returns the settings dict, empty when ``oauth`` is
    absent. Raises :class:`McpOAuthConfigError` for a malformed ``oauth`` value
    and lets :class:`McpTransportConfigError` through from
    :func:`resolve_transport`.
    """
    raw = config.get("oauth")
    if raw is False:
        return None
    if raw is not None and not isinstance(raw, dict):
        raise McpOAuthConfigError(
            f"MCP 'oauth' must be false or an object, got {type(raw).__name__} ({raw!r})."
        )
    settings: Dict[str, Any] = dict(raw or {})
    unknown = sorted(set(settings) - set(_OAUTH_KEYS))
    if unknown:
        raise McpOAuthConfigError(
            f"Unknown MCP 'oauth' key(s) {', '.join(map(repr, unknown))}; "
            f"expected any of {', '.join(_OAUTH_KEYS)}."
        )
    for key in ("client_id", "client_secret", "redirect_host", "profile"):
        value = settings.get(key)
        if value is not None and (not isinstance(value, str) or not value.strip()):
            raise McpOAuthConfigError(f"MCP 'oauth.{key}' must be a non-empty string.")
    # Compared exactly, like the URL's path: " work" and "work" would be two
    # logins that look like one.
    profile = settings.get("profile")
    if profile is not None and profile != profile.strip():
        raise McpOAuthConfigError(
            "MCP 'oauth.profile' must not start or end with whitespace."
        )
    if settings.get("client_secret") is not None and settings.get("client_id") is None:
        raise McpOAuthConfigError("MCP 'oauth.client_secret' requires 'oauth.client_id'.")
    port = settings.get("callback_port")
    if port is not None and (
        isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535
    ):
        raise McpOAuthConfigError(
            f"MCP 'oauth.callback_port' must be an integer from 1 to 65535, got {port!r}."
        )

    params = settings.get("authorization_params")
    if params is not None:
        if not isinstance(params, dict) or not all(
            isinstance(k, str) and k.strip() and isinstance(v, str) for k, v in params.items()
        ):
            raise McpOAuthConfigError(
                "MCP 'oauth.authorization_params' must be an object of string values."
            )
        reserved = sorted(k for k in params if k in RESERVED_AUTHORIZATION_PARAMS)
        if reserved:
            raise McpOAuthConfigError(
                f"MCP 'oauth.authorization_params' cannot set {', '.join(map(repr, reserved))}: "
                "the login sets those itself."
            )

    if resolve_transport(config) not in ("sse", "http"):
        return None
    headers = config.get("headers") or {}
    if isinstance(headers, dict) and any(
        isinstance(k, str) and k.lower() == "authorization" for k in headers
    ):
        return None
    return settings


def expand_env_vars(
    value: str, missing: Optional[List[str]] = None, *, empty_is_missing: bool = False,
    env: Optional[Mapping[str, str]] = None,
) -> str:
    """Replace $VAR and ${VAR} references with environment values.

    An unset variable expands to ``""``; its name is appended to ``missing``
    when a list is given, so the caller can say which one it was. With
    ``empty_is_missing`` a variable set to ``""`` is reported too — a CI job
    that exports an unpopulated secret as ``TOKEN=`` fails the same way.
    ``env`` is the mapping to read instead of ``os.environ`` (a session's,
    :func:`agentao._env.session_env`).
    """
    source = os.environ if env is None else env

    def _replace(m: re.Match) -> str:
        var_name = m.group(1) or m.group(2)
        found = source.get(var_name)
        if missing is not None and (found is None or (empty_is_missing and found == "")):
            missing.append(var_name)
        return found or ""
    return _ENV_VAR_RE.sub(_replace, value)


#: Set by :func:`_expand_config_env` on a server whose ``headers`` or
#: ``oauth.client_secret`` named an unset variable; the client refuses to
#: connect it (:class:`McpEnvVarError`). Underscored: a loaded config is never
#: written back (``/mcp add`` and ``remove`` save the raw file).
UNSET_CREDENTIAL_VARS_KEY = "_unset_credential_vars"


class McpEnvVarError(ValueError):
    """A credential field of an MCP server config names an unset variable."""


def _expand_config_env(
    config: McpServerConfig, name: str = "?", env: Optional[Mapping[str, str]] = None,
) -> McpServerConfig:
    """Expand env vars in a server config's string fields.

    An unset variable used to expand to ``""`` silently. In a header that is
    worse than a failed connect: ``"Authorization": "Bearer ${TOKEN}"`` with
    ``TOKEN`` unset sends ``Bearer `` — and because an ``Authorization``
    header turns OAuth off (:func:`resolve_oauth`), the 401 that follows is an
    ordinary error with nothing pointing at the variable. So an unset variable
    in ``headers`` or ``oauth.client_secret`` — or one set to ``""`` there —
    keeps the server from connecting, naming the variable; in ``env`` and
    ``args``, where an empty value can be intended, an unset one is a warning.
    """
    result = dict(config)
    credential_missing: List[str] = []
    other_missing: List[str] = []

    # Expand env dict values
    if "env" in result and isinstance(result["env"], dict):
        result["env"] = {
            k: expand_env_vars(v, other_missing, env=env) for k, v in result["env"].items()
        }

    # Expand header values
    if "headers" in result and isinstance(result["headers"], dict):
        result["headers"] = {
            k: expand_env_vars(v, credential_missing, empty_is_missing=True, env=env)
            for k, v in result["headers"].items()
        }

    # Expand command args
    if "args" in result and isinstance(result["args"], list):
        result["args"] = [expand_env_vars(a, other_missing, env=env) for a in result["args"]]

    # Expand a pre-registered OAuth client secret (the only oauth value that
    # is a credential; the rest are identifiers and ports).
    oauth = result.get("oauth")
    if isinstance(oauth, dict) and isinstance(oauth.get("client_secret"), str):
        result["oauth"] = {
            **oauth,
            "client_secret": expand_env_vars(
                oauth["client_secret"], credential_missing, empty_is_missing=True, env=env,
            ),
        }

    if other_missing:
        _logger.warning(
            "MCP server %r: environment variable(s) %s not set; expanded to an "
            "empty string.", name, ", ".join(sorted(set(other_missing))),
        )
    if credential_missing:
        result[UNSET_CREDENTIAL_VARS_KEY] = tuple(sorted(set(credential_missing)))
    return result


def check_credential_vars(config: McpServerConfig) -> None:
    """Raise :class:`McpEnvVarError` for a server :func:`_expand_config_env` flagged.

    Not narrowed to servers that use OAuth: an empty ``oauth.client_secret``
    is refused by :func:`resolve_oauth` whatever the headers say, so this only
    names the variable behind that refusal.
    """
    names = config.get(UNSET_CREDENTIAL_VARS_KEY)
    if names:
        raise McpEnvVarError(
            f"environment variable(s) {', '.join(names)} not set or empty, but used in "
            "'headers' or 'oauth.client_secret'. Set them, or remove the reference."
        )


class McpConfigWriteError(ValueError):
    """``mcp.json`` was left unchanged because writing it would lose data.

    Raised by :func:`save_mcp_config` and :func:`read_mcp_servers_for_update`
    when the existing file cannot be read as a JSON object (rewriting it from
    scratch would delete every server and key in it), when its ``mcpServers``
    is not an object, or when its contents hold a number JSON cannot represent.
    """


def _read_json_object(path: Path) -> "tuple[Dict[str, Any], Optional[str]]":
    """``(data, problem)``: the parsed object, or ``({}, why it is unusable)``.

    Missing is not a problem. Reads ``utf-8-sig`` so a BOM'd file loads, and
    catches ``UnicodeDecodeError`` explicitly — it subclasses ``ValueError``,
    so the original ``(json.JSONDecodeError, OSError)`` pair let a UTF-16 file
    raise straight out of config loading. A directory or a pipe at the path
    is a problem, not a missing file (``config_file``).
    """
    try:
        text = read_config_text(path)
        if text is None:
            return {}, None
        data = json_parse.loads(text)
    except UnicodeDecodeError as exc:
        return {}, (
            f"not valid UTF-8 ({exc.reason} at byte {exc.start}). Re-save it as "
            "UTF-8 — PowerShell 5.1 writes UTF-16LE from `>` and `Out-File`."
        )
    except (json.JSONDecodeError, OSError) as exc:
        return {}, f"{type(exc).__name__}: {exc}"
    # The return type is the contract every caller relies on: ``load_mcp_config``
    # does ``.get("mcpServers")`` and ``save_mcp_config`` does ``existing[...] =``,
    # so a top-level list or string would be an AttributeError / TypeError out
    # of config loading rather than the documented "warn and use the default".
    if not isinstance(data, dict):
        return {}, (
            f"top-level value must be a JSON object, got {type(data).__name__}."
        )
    return data, None


def _load_json_file(path: Path) -> Dict[str, Any]:
    """Load a JSON file, returning empty dict if missing or unusable.

    Missing is silent; every other failure warns with the path.
    """
    data, problem = _read_json_object(path)
    if problem is not None:
        _logger.warning("Ignoring %s: %s", path, problem)
    return data


def _read_for_update(config_path: Path) -> Dict[str, Any]:
    data, problem = _read_json_object(config_path)
    if problem is not None:
        raise McpConfigWriteError(
            f"{config_path} was not changed because it could not be read: "
            f"{problem.rstrip('.')}. Fix the file or move it aside, then try again."
        )
    return data


def read_mcp_servers_for_update(config_dir: Path) -> Dict[str, Any]:
    """The ``mcpServers`` object of ``<config_dir>/mcp.json``, for editing.

    ``{}`` when the file or the key is absent. Raises
    :class:`McpConfigWriteError` when the file exists but cannot be read as
    a JSON object, or ``mcpServers`` is not an object: startup ignores such a
    file with a warning, and an edit saved over it would delete every server
    in it (#497).
    """
    config_path = config_dir / "mcp.json"
    servers = _read_for_update(config_path).get("mcpServers")
    if servers is None:
        # Absent or ``null``: nothing in it to lose.
        return {}
    if not isinstance(servers, dict):
        raise McpConfigWriteError(
            f"{config_path} was not changed: 'mcpServers' must be a JSON "
            f"object, got {type(servers).__name__}. Fix the file or move it "
            "aside, then try again."
        )
    return servers


def load_mcp_config(
    *,
    project_root: Path,
    user_root: Optional[Path] = None,
    project_trust: Optional["TrustDecision"] = None,
    project_names: Optional[Set[str]] = None,
    env: Optional[Mapping[str, str]] = None,
) -> Dict[str, McpServerConfig]:
    """Load MCP server configs from user-scope and project-scope files.

    ``$VAR`` references expand against ``env`` (a session's environment,
    :func:`agentao._env.session_env`), else ``os.environ``.

    **Project servers load only for a trusted project** (design
    ``project-trust-gate.md``): ``project_trust`` is the session's decision;
    ``None`` decides here from the user's trust record, for ``project_root``.
    A project entry's ``trust: true`` is never honoured, trusted or not; a
    user-scope entry keeps its ``trust``. Both happen before the merge and
    before ``$VAR`` expansion.

    Merge policy is **add-only for project scope**: a project-level
    entry may declare a *new* server name, but it cannot override a
    user-level entry with the same name. Name collisions are resolved
    in favor of the user file and a warning is logged. This prevents a
    checked-in ``.agentao/mcp.json`` from silently redirecting a
    well-known server name (e.g. ``github``) to a different transport
    or endpoint.

    Environment variables in config values are expanded.

    ``project_names``, when given, is filled with the names whose entry in
    the result came from the project file: what ``/trust`` reports as the
    project's servers. Names only, no copy of their configs.

    Args:
        project_root: Project directory to resolve
            ``<project_root>/.agentao/mcp.json`` against. Required:
            the loader performs no implicit cwd resolution.
        user_root: Optional user-scope directory to resolve
            ``<user_root>/mcp.json`` against. ``None`` (the default)
            skips the user-scope read; pass an explicit path
            (typically ``~/.agentao``) to opt in.

    Returns:
        Dict mapping server name to its expanded config.
    """
    if project_root is None:
        raise TypeError(
            "load_mcp_config requires a project_root keyword argument."
        )
    project_path = project_root / ".agentao" / "mcp.json"

    project_cfg = _load_json_file(project_path)
    global_cfg: Dict[str, Any] = (
        _load_json_file(user_root / "mcp.json") if user_root is not None else {}
    )

    user_servers = global_cfg.get("mcpServers", {})
    if not isinstance(user_servers, dict):
        user_servers = {}
    project_servers = project_cfg.get("mcpServers", {})
    if not isinstance(project_servers, dict):
        project_servers = {}
    if project_servers:
        from ..trust import decide, gate_project_mcp

        decision = project_trust if project_trust is not None else decide(project_root)
        allowed = gate_project_mcp(project_servers, decision)
        if not allowed:
            _logger.warning(
                "Project MCP servers withheld, the project is not trusted: %s (%s)",
                ", ".join(sorted(map(str, project_servers))), project_path,
            )
        project_servers = allowed

    # User scope wins on name collision; project may only add new names.
    servers: Dict[str, McpServerConfig] = dict(user_servers)
    for name, cfg in project_servers.items():
        if name in servers:
            _logger.warning(
                "Project mcp.json entry %r collides with a user-scope "
                "server; ignoring (project cannot override user). Rename "
                "the project entry or remove the user-scope one.",
                name,
            )
            continue
        servers[name] = cfg
        if project_names is not None:
            project_names.add(name)

    # Expand env vars in each server config
    return {name: _expand_config_env(conf, name, env) for name, conf in servers.items()}


def save_mcp_config(
    servers: Dict[str, McpServerConfig],
    *,
    config_dir: Path,
) -> Path:
    """Save MCP server configs to ``<config_dir>/mcp.json``.

    Args:
        servers: Server configs to save.
        config_dir: Directory in which to write ``mcp.json``. Callers
            pass ``<working_directory>/.agentao`` for project scope or
            ``~/.agentao`` for user scope.

    Returns:
        Path to the saved config file.

    Raises:
        McpConfigWriteError: the existing file cannot be read as a JSON
            object, or holds a number JSON cannot represent or text UTF-8
            cannot encode. The file is left unchanged.
    """
    if config_dir is None:
        raise TypeError(
            "save_mcp_config requires a config_dir keyword argument."
        )

    config_path = config_dir / "mcp.json"

    # Load existing to preserve other keys. A file that exists but cannot be
    # read is refused rather than replaced (#497): startup ignored it with a
    # warning, so writing ``{"mcpServers": ...}`` over it would delete every
    # server and key in it.
    existing = _read_for_update(config_path)
    existing["mcpServers"] = servers
    try:
        # ``allow_nan=False``: ``1e309`` elsewhere in the file reads as
        # infinity, and the default would write it back as ``Infinity``,
        # which is not JSON.
        text = json.dumps(existing, indent=2, ensure_ascii=False, allow_nan=False)
    except ValueError as exc:
        raise McpConfigWriteError(
            f"{config_path} was not changed: it holds a number JSON cannot "
            f"represent ({exc}). Replace it with a finite value."
        ) from exc
    try:
        # Encode before opening: ``write_text`` truncates the file first, so a
        # lone surrogate (``"\ud800"`` is valid JSON) failing to encode
        # mid-write would leave it empty.
        payload = (text + "\n").encode("utf-8")
    except UnicodeEncodeError as exc:
        raise McpConfigWriteError(
            f"{config_path} was not changed: it holds text UTF-8 cannot "
            f"encode ({exc.reason}). Fix the file, then try again."
        ) from exc

    from ..capabilities.filesystem import write_bytes_atomic

    config_dir.mkdir(parents=True, exist_ok=True)
    # Atomic: a crash or full disk mid-write must not leave a torn file that
    # the next ``/mcp add`` refuses (#497) and startup ignores.
    write_bytes_atomic(config_path, payload)
    return config_path
