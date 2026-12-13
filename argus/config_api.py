"""Config file read/write with file locking for Argus.

Provides safe concurrent access to argus.ini via a stable sidecar lock,
automatic backups, and factory-reset support.
"""

from __future__ import annotations

import configparser
import logging
import os
import secrets
import stat
import tempfile
from contextlib import contextmanager, nullcontext
from io import StringIO
from pathlib import Path
from typing import Any

if os.name == "nt":
    import msvcrt

    import ntsecuritycon
    import pywintypes
    import win32api
    import win32con
    import win32file
    import win32security as security
else:
    import fcntl

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Defaults
# ---------------------------------------------------------------------------

DEFAULT_CONFIG_PATH = Path("/opt/argus/config/argus.ini")

_config_path: Path | None = None

# Fields that must be redacted in GET responses
REDACTED_FIELDS: dict[str, set[str]] = {
    "kismet": {"pass"},
    "wifi": {"password"},
    "dashboard": {"password"},
}

REDACTED_VALUE = "***"

# Fields that require a service restart to take effect
RESTART_REQUIRED_FIELDS: dict[str, set[str]] = {
    "dashboard": {"host", "port"},
    "kismet": {"port"},
    "general": {"hostname"},
}


# ---------------------------------------------------------------------------
# Path helpers
# ---------------------------------------------------------------------------


def set_config_path(path: Path | str) -> None:
    """Set the argus.ini path (called at startup)."""
    global _config_path
    _config_path = Path(path)


def get_config_path() -> Path:
    """Return the current argus.ini path."""
    if _config_path is not None:
        return _config_path
    return DEFAULT_CONFIG_PATH


def _backup_path() -> Path:
    return Path(str(get_config_path()) + ".bak")


def _factory_path() -> Path:
    return Path(str(get_config_path()) + ".factory")


# ---------------------------------------------------------------------------
# Read
# ---------------------------------------------------------------------------


def read_config() -> dict[str, dict[str, str]]:
    """Read argus.ini and return as nested dict. Redacts sensitive fields."""
    result = read_config_raw()

    # Redact sensitive fields
    for section, fields in REDACTED_FIELDS.items():
        if section not in result:
            continue
        for fld in fields:
            if fld in result[section] and result[section][fld]:
                result[section][fld] = REDACTED_VALUE

    return result


def read_config_raw() -> dict[str, dict[str, str]]:
    """Read argus.ini and return as nested dict without redaction.

    Internal-only helper for server-side operational logic that needs
    actual secret values.
    """
    path = get_config_path()
    if path.is_symlink():
        raise ValueError("Refusing to read a config symlink")
    if not path.exists():
        return {}
    config = configparser.ConfigParser(inline_comment_prefixes=(";", "#"))
    with path.open(encoding="utf-8") as current:
        config.read_file(current)

    result: dict[str, dict[str, str]] = {}
    for section in config.sections():
        result[section] = dict(config[section])

    return result


# ---------------------------------------------------------------------------
# Write
# ---------------------------------------------------------------------------


@contextmanager
def _exclusive_lock(path: Path):
    # Lock a stable inode across the entire read/merge/replace transaction.
    # The lock file must remain in place between writers.
    lock = path.with_name(path.name + ".lock")
    if lock.is_symlink():
        raise ValueError("Refusing to lock a symlink")
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(lock, flags, 0o600)
    try:
        if os.name == "nt":
            # Wait in the kernel instead of exhausting the CRT's ten retries.
            handle = msvcrt.get_osfhandle(fd)
            offset = pywintypes.OVERLAPPED()
            win32file.LockFileEx(handle, win32con.LOCKFILE_EXCLUSIVE_LOCK, 0, 1, offset)
            try:
                yield
            finally:
                win32file.UnlockFileEx(handle, 0, 1, offset)
        else:
            fcntl.flock(fd, fcntl.LOCK_EX)
            yield
    finally:
        os.close(fd)


def _windows_stage(path: Path, private: bool):
    """Create with the intended DACL. Never rely on changing it after creation."""
    attributes = security.SECURITY_ATTRIBUTES()
    descriptor = attributes.SECURITY_DESCRIPTOR
    if private or not path.exists():
        token = security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
        try:
            owner = security.GetTokenInformation(token, security.TokenOwner)
        finally:
            token.Close()
        acl = security.ACL()
        acl.AddAccessAllowedAce(security.ACL_REVISION, ntsecuritycon.FILE_ALL_ACCESS, owner)
        protected = True
    else:
        original = security.GetFileSecurity(str(path), security.DACL_SECURITY_INFORMATION)
        acl = original.GetSecurityDescriptorDacl()
        protected = original.GetSecurityDescriptorControl()[0] & security.SE_DACL_PROTECTED
    descriptor.SetSecurityDescriptorDacl(True, acl, False)
    if protected:
        descriptor.SetSecurityDescriptorControl(security.SE_DACL_PROTECTED, security.SE_DACL_PROTECTED)

    def create(filename, flags):
        handle = win32file.CreateFile(
            filename, win32con.GENERIC_WRITE, win32con.FILE_SHARE_READ,
            attributes, win32file.CREATE_NEW, win32con.FILE_ATTRIBUTE_NORMAL, None,
        )
        fd = msvcrt.open_osfhandle(int(handle), os.O_BINARY | os.O_WRONLY | os.O_NOINHERIT)
        handle.Detach()  # The CRT descriptor now owns the handle.
        return fd

    candidate = path.with_name(f".{path.name}.{secrets.token_hex(16)}.tmp")
    return open(candidate, "xb", opener=create)


@contextmanager
def _stage(path: Path, *, private: bool = False):
    """Yield a same-directory binary stream. Discard on error or early return."""
    if path.is_symlink():
        raise ValueError("Refusing to replace a config symlink")
    info = path.stat() if path.exists() else None
    if info and not stat.S_ISREG(info.st_mode):
        raise ValueError("Expected a regular config file")
    if os.name == "nt":
        stream = _windows_stage(path, private)
    else:
        stream = tempfile.NamedTemporaryFile(
            dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete=False
        )
    candidate = Path(stream.name)
    try:
        with stream:
            if info and os.name != "nt":
                current = os.fstat(stream.fileno())
                if (info.st_uid, info.st_gid) != (current.st_uid, current.st_gid):
                    os.fchown(stream.fileno(), info.st_uid, info.st_gid)
                if not private:
                    os.fchmod(stream.fileno(), info.st_mode & 0o777)
            yield stream
    finally:
        candidate.unlink(missing_ok=True)


def _finish(stream):
    stream.flush()
    os.fsync(stream.fileno())
    stream.close()


def _sync_parent(path: Path):
    if os.name == "nt":
        return
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _publish(stream, path: Path):
    _finish(stream)
    os.replace(stream.name, path)
    _sync_parent(path)


def _publish_with_backup(stream, path: Path):
    """Keep the previous rollback point until the active rename succeeds."""
    backup = _backup_path()
    _finish(stream)
    with _stage(backup, private=True) as new_backup:
        new_backup.write(path.read_bytes())
        _finish(new_backup)
        rollback = _stage(backup, private=True) if backup.exists() else nullcontext()
        with rollback as prior:
            if prior is not None:
                prior.write(backup.read_bytes())
                _finish(prior)
            os.replace(new_backup.name, backup)
            try:
                _sync_parent(backup)
                os.replace(stream.name, path)
            except OSError:
                if prior is None:
                    backup.unlink()
                else:
                    os.replace(prior.name, backup)
                _sync_parent(backup)
                raise
            # After this rename the new config is visible. Keep its matching
            # backup even if the last directory sync reports an I/O error.
            _sync_parent(path)


def _copy(source: Path, dest: Path, *, private: bool = False):
    with _stage(dest, private=private) as stream:
        stream.write(source.read_bytes())
        _publish(stream, dest)


def write_config(
    updates: dict[str, dict[str, str]], *, validate_import: bool = False
) -> dict[str, Any]:
    """Serialize edits and optionally validate imports before publication."""
    path = get_config_path()
    with _exclusive_lock(path):
        return _merge_locked(path, updates, validate_import)


def _merge_locked(path, updates, validate_import):
    restart_needed: list[str] = []
    skipped: list[str] = []

    if path.is_symlink():
        raise ValueError("Refusing to replace a config symlink")

    # Read current config
    config = configparser.ConfigParser(inline_comment_prefixes=(";", "#"))
    # ConfigParser.read silently ignores I/O failures. Never overwrite an
    # unreadable file with an empty configuration.
    with path.open(encoding="utf-8") as current:
        config.read_file(current)
    if not config.sections():
        raise ValueError("Refusing to overwrite an empty config")

    # Apply updates
    for section, fields in updates.items():
        if not isinstance(fields, dict):
            continue
        if not config.has_section(section):
            skipped.append(f"{section} (unknown section)")
            continue
        for key, value in fields.items():
            key = config.optionxform(key)
            if isinstance(value, bool):
                value = "true" if value else "false"
            elif not isinstance(value, str):
                value = str(value)
            # Skip redacted placeholder -- preserve existing value
            if value == REDACTED_VALUE and key in REDACTED_FIELDS.get(section, set()):
                continue
            if not config.has_option(section, key):
                skipped.append(f"{section}.{key} (unknown field)")
                continue
            old_value = config.get(section, key)
            if old_value != value:
                config.set(section, key, value)
                # Log field names only, including for newly added secret fields.
                logger.info("CONFIG EDIT: %s.%s", section, key)
                # Check if restart required
                if (
                    section in RESTART_REQUIRED_FIELDS
                    and key in RESTART_REQUIRED_FIELDS[section]
                ):
                    restart_needed.append(f"{section}.{key}")

    result: dict[str, Any] = {"restart_required": restart_needed, "skipped": skipped}
    with _stage(path) as stream:
        text = StringIO()
        config.write(text)
        stream.write(text.getvalue().encode("utf-8"))
        if validate_import:
            from .config_schema import validate

            stream.flush()
            validation = validate(stream.name)
            result["validation"] = validation
            if validation.errors:
                return result
        _publish_with_backup(stream, path)
    logger.info("Config written to %s", path)
    return result


def has_backup() -> bool:
    """Check if a config backup (.bak) exists."""
    return _backup_path().exists()


def restore_backup() -> bool:
    """Restore argus.ini from argus.ini.bak. Returns True on success."""
    path = get_config_path()
    bak = _backup_path()
    with _exclusive_lock(path):
        if not bak.exists() or not _parseable(bak):
            return False
        _copy(bak, path)
    logger.info("Config restored from backup: %s", bak)
    return True


def has_factory() -> bool:
    """Check if the factory defaults file (.factory) exists."""
    return _factory_path().exists()


def restore_factory() -> bool:
    """Restore argus.ini from argus.ini.factory. Returns True on success.

    Backs up the current config to .bak before overwriting.
    """
    path = get_config_path()
    factory = _factory_path()
    with _exclusive_lock(path):
        if not factory.exists() or not _parseable(factory):
            return False
        if path.exists() and _parseable(path):
            with _stage(path) as stream:
                stream.write(factory.read_bytes())
                _publish_with_backup(stream, path)
        else:
            _copy(factory, path)
    logger.info("Config restored from factory defaults: %s", factory)
    return True


def _parseable(path: Path, *, dashboard: bool = False, fallback: bool = False) -> bool:
    cfg = configparser.ConfigParser(inline_comment_prefixes=(";", "#"))
    try:
        if path.is_symlink() or not path.is_file():
            return False
        with path.open(encoding="utf-8") as current:
            cfg.read_file(current)
        if not any(cfg.options(section) for section in cfg.sections()):
            return False
        if dashboard:
            password = cfg.get("dashboard", "password").strip()
            # Recovery must not silently turn off authentication.
            if fallback and not password:
                return False
            cfg.getint("dashboard", "session_timeout_min", fallback=480)
        return True
    except (configparser.Error, ValueError, FileNotFoundError):
        # Permission and storage errors must abort recovery, not trigger a reset.
        return False


def attempt_corrupt_recovery(*, dashboard: bool = False) -> bool:
    """Sweep orphan temp files and recover a corrupted active config from .bak or .factory."""
    path = get_config_path()
    if not path.parent.is_dir() or path.is_symlink():
        return False
    with _exclusive_lock(path):
        for orphan in path.parent.glob(f".{path.name}.*.tmp"):
            try:
                orphan.unlink()
            except OSError:
                pass
        if _parseable(path, dashboard=dashboard):
            return True
        for label, source in (("backup", _backup_path()), ("factory", _factory_path())):
            if _parseable(source, dashboard=dashboard, fallback=True):
                _copy(source, path)
                logger.warning("Recovered corrupted config %s from %s (%s)", path, label, source)
                return True
        logger.error("Active config %s is corrupted and no valid backup or factory file exists", path)
        return False


def backup_on_boot() -> None:
    """Keep the previous backup when the active file cannot be parsed."""
    path = get_config_path()
    if not path.exists():
        return
    with _exclusive_lock(path):
        if not _parseable(path):
            logger.warning("Invalid config, keeping previous backup")
            return
        _copy(path, _backup_path(), private=True)
    logger.info("Config backed up to %s", _backup_path())
