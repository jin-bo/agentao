"""ACP client configuration loader.

Reads ``<project_root>/.agentao/acp.json`` and returns a validated
:class:`~agentao.acp_client.models.AcpClientConfig`.  v1 only supports
project-level configuration — no global fallback, no parent-directory
traversal.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from .models import AcpClientConfig, AcpConfigError, AcpServerConfig
from .. import json_parse
from ..config_file import read_config_text

if TYPE_CHECKING:
    from ..trust import TrustDecision

_logger = logging.getLogger(__name__)


def load_acp_client_config(
    project_root: Optional[Path] = None,
    *,
    project_trust: Optional["TrustDecision"] = None,
) -> AcpClientConfig:
    """Load and validate ACP client config from ``.agentao/acp.json``.

    **The servers load only for a trusted project** (design
    ``project-trust-gate.md`` §5.6): for an untrusted one the result is an
    empty config, and the withheld names are logged. Nothing is started
    either way.

    Args:
        project_root: Directory containing the ``.agentao/`` folder.
            Defaults to ``Path.cwd()`` when ``None``.
        project_trust: The session's decision; ``None`` decides here, from
            the user's trust record, for ``project_root``. A caller that
            reloads asks again on each reload.

    Returns:
        Validated :class:`AcpClientConfig`.  If the config file does not
        exist, returns an empty config (no servers).

    Raises:
        AcpConfigError: On invalid JSON, unreadable file, or schema
            validation failure.
    """
    root = project_root if project_root is not None else Path.cwd()
    parsed = _read_parsed(root)
    if parsed is _MISSING:
        return AcpClientConfig()

    from ..trust import decide

    decision = project_trust if project_trust is not None else decide(root)
    if not decision.trusted:
        withheld = _server_names(parsed)
        if withheld:
            _logger.warning(
                "Project ACP servers withheld, the project is not trusted: %s (%s)",
                ", ".join(withheld), root / ".agentao" / "acp.json",
            )
        return AcpClientConfig()
    return AcpClientConfig.from_dict(parsed, project_root=root)


def _validated(root: Path) -> AcpClientConfig:
    """Read and validate ``acp.json`` whatever the project's trust: for
    ``add_server_entry``, which must refuse an invalid file rather than
    overwrite it, and loads nothing."""
    parsed = _read_parsed(root)
    return AcpClientConfig() if parsed is _MISSING else AcpClientConfig.from_dict(parsed, project_root=root)


#: What :func:`_read_parsed` returns when there is no file. Not ``None``:
#: a file holding JSON ``null`` parses to ``None`` and must be validated
#: (and refused), not read as absent.
_MISSING: Any = object()


def _read_parsed(root: Path) -> Any:
    """The parsed ``acp.json``, or :data:`_MISSING` when there is none.
    Raises :class:`AcpConfigError` for a file that cannot be read or parsed."""
    config_path = root / ".agentao" / "acp.json"

    try:
        # Not ``is_file()`` first: a directory or a pipe here is an
        # ``OSError`` below, not a missing file, so ``/acp add`` refuses it.
        text = read_config_text(config_path)
    except UnicodeDecodeError as exc:
        # Subclasses ValueError, not OSError — without this clause a
        # UTF-16 acp.json bypassed AcpConfigError and surfaced as a raw
        # traceback, the one failure mode this function exists to prevent.
        raise AcpConfigError(
            f"{config_path} is not valid UTF-8 ({exc.reason} at byte "
            f"{exc.start}). Re-save it as UTF-8 — PowerShell 5.1 writes UTF-16LE from `>` and `Out-File`."
        ) from exc
    except OSError as exc:
        raise AcpConfigError(f"cannot read {config_path}: {exc}") from exc
    if text is None:
        return _MISSING

    try:
        return json_parse.loads(text)
    except json.JSONDecodeError as exc:
        raise AcpConfigError(f"invalid JSON in {config_path}: {exc}") from exc


def _server_names(parsed: Any) -> List[str]:
    servers = parsed.get("servers") if isinstance(parsed, dict) else None
    return sorted(str(name) for name in servers) if isinstance(servers, dict) else []


def project_server_names(project_root: Path) -> List[str]:
    """The server names ``<project_root>/.agentao/acp.json`` declares, read
    without validating or loading anything, so the CLI can say a server is
    withheld instead of passing the message to the model. Best effort: an
    unreadable or invalid file has no names."""
    try:
        text = read_config_text(Path(project_root) / ".agentao" / "acp.json")
        return _server_names(json_parse.loads(text)) if text is not None else []
    except (OSError, ValueError):
        return []


def add_server_entry(
    name: str,
    server: Dict[str, Any],
    project_root: Optional[Path] = None,
) -> AcpServerConfig:
    """Add one server to ``<project_root>/.agentao/acp.json``.

    The existing file is read and validated first: an unreadable or invalid
    file is refused rather than overwritten, and a name that is already
    configured is refused rather than replaced. Every other top-level field
    and server entry is kept as it was. The new entry is validated before
    anything is written, and the file is replaced atomically (a temporary
    file in the same directory, then ``os.replace``), so a failure leaves
    the previous file intact.

    Args:
        name: Server name — the key under ``servers``.
        server: The server object, in ``acp.json`` shape.
        project_root: Directory containing ``.agentao/``; ``Path.cwd()`` by
            default.

    Returns:
        The validated :class:`AcpServerConfig` for the new entry — what
        :meth:`ACPManager.add_server` takes.

    Raises:
        AcpConfigError: Invalid name or entry, an existing file that cannot
            be read or is invalid, a name collision, or a failed write.
    """
    if not isinstance(name, str) or not name.strip() or name != name.strip():
        raise AcpConfigError(f"invalid server name {name!r}")
    root = project_root if project_root is not None else Path.cwd()
    config_path = root / ".agentao" / "acp.json"
    validated = AcpServerConfig.from_dict(name, server, project_root=root)

    from filelock import FileLock, Timeout

    try:
        config_path.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise AcpConfigError(f"cannot create {config_path.parent}: {exc}") from exc
    # The lock spans the whole read-modify-write: two writers that each read
    # before either replaced the file would otherwise both succeed, and the
    # second replacement would silently drop the first one's entry.
    lock = FileLock(str(config_path.parent / _CONFIG_LOCK_NAME), timeout=_CONFIG_LOCK_TIMEOUT_S)
    try:
        lock.acquire()
    except Timeout as exc:
        raise AcpConfigError(
            f"timed out after {_CONFIG_LOCK_TIMEOUT_S}s waiting for another "
            f"process to finish updating {config_path}; try again"
        ) from exc
    try:
        _add_locked(config_path, root, name, server)
    finally:
        lock.release()
    return validated


#: Lock file guarding ``acp.json`` read-modify-writes, next to the file.
_CONFIG_LOCK_NAME = ".acp.json.lock"
_CONFIG_LOCK_TIMEOUT_S = 10.0


def _add_locked(config_path: Path, root: Path, name: str, server: Dict[str, Any]) -> None:
    """``add_server_entry`` body — caller holds the config lock."""
    # Same reader and validation the manager uses, trusted project or not;
    # raises AcpConfigError, including for a directory or a pipe at the path.
    _validated(root)
    try:
        text = read_config_text(config_path)
    except OSError as exc:
        raise AcpConfigError(f"cannot read {config_path}: {exc}") from exc
    raw = {} if text is None else json.loads(text)
    servers = raw.setdefault("servers", {})
    if name in servers:
        raise AcpConfigError(
            f"server '{name}' already exists in {config_path}; choose another name"
        )
    servers[name] = server
    text = json.dumps(raw, indent=2, ensure_ascii=False) + "\n"
    try:
        fd, tmp = tempfile.mkstemp(
            dir=str(config_path.parent), prefix=".acp.json.", suffix=".tmp",
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)
            os.replace(tmp, config_path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    except OSError as exc:
        raise AcpConfigError(f"cannot write {config_path}: {exc}") from exc
