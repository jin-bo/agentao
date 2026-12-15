"""Fingerprints of a project's gated entries, keyed with a secret on the user's side.

A fingerprint says "this entry is the one the user approved". Every
fingerprint is an HMAC-SHA-256 under a key kept in ``~/.agentao/trust.key``,
never a plain hash: the trust record then holds nothing a reader could test
a guess against, so a short secret the project wrote into ``mcp.json`` or
``.env`` does not leak through the record (design §4, §6.1).

What is fingerprinted is the entry **as the project wrote it**, before any
``$VAR`` expansion: a value that refers to the user's own environment
(``${GITHUB_TOKEN}``) counts as the reference, so rotating that secret does
not ask again, while a value written into the file counts as the value.

- ``mcp`` / ``acp`` entries: the whole raw server object (any change asks).
- ``env``: the bytes of the project ``.env``.
- ``plugin``: the plugin's whole directory tree (relative paths and file
  contents), since a hook command runs files next to the manifest.

**What cannot be covered is refused, not skipped.** A plugin whose tree,
root, or group directory is or holds a symlink (or a Windows junction) is not
fingerprinted: the loader resolves paths through links, so content outside
the tree could change behind an unchanged fingerprint. A file that is not a
regular file (a FIFO, a socket, a device) is refused without blocking.
``__pycache__`` is fingerprinted like any other directory: Python loads an
*unchecked-hash* ``.pyc`` there without looking at the source (PEP 552), so
skipping it would let a pulled ``.pyc`` change a hook unseen. Only
``.DS_Store`` (Finder metadata, never executed) is skipped.

Reads go through :func:`agentao.config_file.open_regular_file`, so nothing
here waits on a pipe at startup.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import stat
from pathlib import Path
from typing import Any, Iterable

from agentao.config_file import NotARegularFileError, open_regular_file, read_config_bytes

KEY_FILE = "trust.key"
_KEY_BYTES = 32
_LOCK_TIMEOUT_S = 10.0

#: A tree past either bound is not fingerprinted, so it is never loaded.
MAX_TREE_FILES = 5000
MAX_TREE_BYTES = 64 * 1024 * 1024
#: Also the bound for a single file (the project ``.env``).
MAX_FILE_BYTES = MAX_TREE_BYTES
_SKIPPED_NAMES = frozenset({".DS_Store"})


class TrustKeyError(Exception):
    """The user-side key cannot be read or created; nothing can be verified."""


class FingerprintError(Exception):
    """An entry cannot be fingerprinted; it is withheld."""


def _read_key(path: Path) -> bytes:
    """The key, or ``FileNotFoundError`` when there is none yet."""
    try:
        data = read_config_bytes(path)
    except OSError as exc:
        raise TrustKeyError(f"cannot read {path}: {type(exc).__name__}") from exc
    if data is None:
        raise FileNotFoundError(str(path))
    try:
        key = bytes.fromhex(data.decode("ascii").strip())
    except (UnicodeDecodeError, ValueError) as exc:
        raise TrustKeyError(f"{path} is not a trust key") from exc
    if len(key) != _KEY_BYTES:
        raise TrustKeyError(
            f"{path} does not hold a {_KEY_BYTES}-byte key; delete it to start "
            "over (every project will ask again)"
        )
    return key


def load_or_create_key(user_dir: Path) -> bytes:
    """The user's trust key, created on first use (mode 0600).

    A key that exists but is unreadable or malformed raises
    :class:`TrustKeyError` rather than being replaced: replacing it would
    silently drop every approval, and a caller treats the error as "nothing
    is approved", which fails closed. Creation is serialized with a file
    lock, so processes starting together agree on one key.
    """
    path = user_dir / KEY_FILE
    try:
        return _read_key(path)
    except FileNotFoundError:
        pass
    from filelock import FileLock, Timeout

    try:
        user_dir.mkdir(parents=True, exist_ok=True)
        with FileLock(str(path) + ".lock", timeout=_LOCK_TIMEOUT_S):
            try:
                return _read_key(path)  # another process created it meanwhile
            except FileNotFoundError:
                pass
            key = secrets.token_bytes(_KEY_BYTES)
            flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0)
            fd = os.open(path, flags, 0o600)
            with os.fdopen(fd, "w", encoding="ascii") as f:
                f.write(key.hex() + "\n")
            return key
    except (OSError, Timeout) as exc:
        raise TrustKeyError(f"cannot create {path}: {type(exc).__name__}: {exc}") from exc


def is_link(path: Path) -> bool:
    """Whether ``path`` is a symlink, or on Windows any reparse point (a junction)."""
    try:
        info = os.lstat(path)
    except OSError:
        return False
    if stat.S_ISLNK(info.st_mode):
        return True
    attributes = getattr(info, "st_file_attributes", 0)
    return bool(attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))


def _mac(key: bytes, kind: str) -> "hmac.HMAC":
    return hmac.new(key, kind.encode("ascii") + b"\0", hashlib.sha256)


def fingerprint_config(key: bytes, kind: str, entry: Any) -> str:
    """Fingerprint of a raw server object from ``mcp.json`` / ``acp.json``."""
    try:
        payload = json.dumps(
            entry, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        ).encode("utf-8", "surrogatepass")
    except (TypeError, ValueError) as exc:
        raise FingerprintError(f"cannot serialize the entry: {type(exc).__name__}") from exc
    mac = _mac(key, kind)
    mac.update(payload)
    return mac.hexdigest()


def fingerprint_bytes(key: bytes, kind: str, data: bytes) -> str:
    """Fingerprint of a file's bytes, as read by :func:`read_file_snapshot`."""
    mac = _mac(key, kind)
    mac.update(data)
    return mac.hexdigest()


def read_file_snapshot(path: Path) -> bytes:
    """A gated file's bytes (the project ``.env``), read once.

    The caller fingerprints these bytes and loads these bytes, never the file
    again. A symlink, a non-regular file or a file over
    :data:`MAX_FILE_BYTES` raises :class:`FingerprintError`.
    """
    if is_link(path):
        raise FingerprintError(f"{path.name} is a symbolic link")
    try:
        with open_regular_file(path, follow_symlinks=False) as f:
            data = f.read(MAX_FILE_BYTES + 1)
    except NotARegularFileError as exc:
        raise FingerprintError(f"{path.name} is not a regular file") from exc
    except OSError as exc:
        raise FingerprintError(f"cannot read {path.name}: {type(exc).__name__}") from exc
    if len(data) > MAX_FILE_BYTES:
        raise FingerprintError(f"{path.name} is larger than {MAX_FILE_BYTES} bytes")
    return data


def fingerprint_tree(
    key: bytes, kind: str, root: Path, *, ancestors: Iterable[Path] = (),
) -> str:
    """Fingerprint of a directory tree: relative paths and file contents.

    Raises :class:`FingerprintError` when ``root`` or one of ``ancestors``
    (the directories it is found through, such as ``plugins/local``) is a
    link, when the tree holds a link or a non-regular file, or when it is
    past :data:`MAX_TREE_FILES` / :data:`MAX_TREE_BYTES`.
    """
    for directory in (*ancestors, root):
        if is_link(directory):
            raise FingerprintError(f"{directory.name} is a symbolic link")
    mac = _mac(key, kind)
    files = 0
    total = 0

    def _raise(exc: OSError) -> None:
        raise exc

    try:
        for dirpath, dirnames, filenames in os.walk(root, onerror=_raise, followlinks=False):
            rel_dir = Path(dirpath).relative_to(root)
            for name in dirnames:
                if is_link(Path(dirpath, name)):
                    raise FingerprintError(
                        f"contains a symbolic link: {(rel_dir / name).as_posix()}"
                    )
            dirnames.sort()
            for name in sorted(n for n in filenames if n not in _SKIPPED_NAMES):
                full = Path(dirpath, name)
                rel = (rel_dir / name).as_posix()
                if is_link(full):
                    raise FingerprintError(f"contains a symbolic link: {rel}")
                files += 1
                if files > MAX_TREE_FILES:
                    raise FingerprintError(f"more than {MAX_TREE_FILES} files")
                digest = hashlib.sha256()
                try:
                    with open_regular_file(full, follow_symlinks=False) as f:
                        for chunk in iter(lambda: f.read(1 << 16), b""):
                            total += len(chunk)
                            if total > MAX_TREE_BYTES:
                                raise FingerprintError(f"more than {MAX_TREE_BYTES} bytes")
                            digest.update(chunk)
                except NotARegularFileError as exc:
                    raise FingerprintError(f"not a regular file: {rel}") from exc
                record = ["file", rel, digest.hexdigest()]
                mac.update(json.dumps(record, ensure_ascii=False).encode("utf-8", "surrogatepass"))
                mac.update(b"\n")
    except OSError as exc:
        raise FingerprintError(f"cannot read the directory: {type(exc).__name__}") from exc
    return mac.hexdigest()
