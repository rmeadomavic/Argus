"""Fault injection for config persistence. All files live under tmp_path."""

import errno
import logging
import os
import stat
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest

from argus import config_api as api

ORIGINAL = b"[general]\nhostname = old\n[dashboard]\npassword = sample\n"
EDIT = {"general": {"hostname": "new"}}


@pytest.fixture
def active(tmp_path, monkeypatch):
    path = tmp_path / "argus.ini"
    path.write_bytes(ORIGINAL)
    path.chmod(0o640)
    monkeypatch.setattr(api, "_config_path", path)
    return path


def test_edit_backup_restore_and_visibility(active, caplog):
    with caplog.at_level(logging.INFO):
        result = api.write_config({**EDIT, "dashboard": {"PASSWORD": "fake-secret"}})
        api.write_config({"dashboard": {"PASSWORD": "***"}})
    assert "fake-secret" not in caplog.text
    assert api.read_config_raw()["dashboard"]["password"] == "fake-secret"
    assert api.read_config()["dashboard"]["password"] == "***"
    assert result["restart_required"] == ["general.hostname"]
    if os.name == "nt":
        import win32security as security

        descriptor = security.GetFileSecurity(
            str(api._backup_path()),
            security.OWNER_SECURITY_INFORMATION | security.DACL_SECURITY_INFORMATION,
        )
        acl = descriptor.GetSecurityDescriptorDacl()
        assert acl.GetAceCount() == 1
        assert acl.GetAce(0)[2] == descriptor.GetSecurityDescriptorOwner()
    else:
        assert stat.S_IMODE(active.stat().st_mode) == 0o640
        assert stat.S_IMODE(api._backup_path().stat().st_mode) == 0o600
    api.write_config({"general": {"hostname": "another"}})
    assert api.restore_backup()
    assert api.read_config()["general"]["hostname"] == "new"


@pytest.mark.parametrize(
    "operation,nth",
    [
        ("serialize", 1),
        ("fsync", 1),
        ("fsync", 2),
        *([("fsync", 3)] if os.name == "posix" else []),
        ("replace", 1),
        ("replace", 2),
    ],
)
def test_precommit_failure_keeps_active(active, monkeypatch, operation, nth):
    owner = os
    if operation == "serialize":
        owner = api.configparser.ConfigParser
        operation = "write"
    original = getattr(owner, operation)
    calls = 0

    def fail(*args, **kwargs):
        nonlocal calls
        calls += 1
        if calls == nth:
            raise OSError(errno.ENOSPC, "synthetic storage failure")
        return original(*args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(owner, operation, fail)
        with pytest.raises(OSError, match="synthetic storage"):
            api.write_config(EDIT)
    assert active.read_bytes() == ORIGINAL
    assert not list(active.parent.glob("*.tmp"))
    api.write_config(EDIT)
    assert api._backup_path().read_bytes() == ORIGINAL


@pytest.mark.skipif(os.name == "nt", reason="directory fsync is POSIX-only")
def test_error_after_rename_reports_uncertain_durability(active, monkeypatch):
    real = os.fsync
    calls = 0

    def fail(fd):
        nonlocal calls
        calls += 1
        if calls == 4:
            raise OSError(errno.EIO, "directory sync failed")
        real(fd)

    monkeypatch.setattr(os, "fsync", fail)
    with pytest.raises(OSError, match="directory sync failed"):
        api.write_config(EDIT)
    assert api.read_config()["general"]["hostname"] == "new"
    assert api._backup_path().read_bytes() == ORIGINAL


def test_corrupt_active_never_displaces_backup(active):
    api.backup_on_boot()
    active.write_bytes(b"\xff")
    api.backup_on_boot()
    api._factory_path().write_bytes(b"[general]\nhostname=factory\n")
    assert api.restore_factory()
    assert api._backup_path().read_bytes() == ORIGINAL
    assert api.restore_backup()
    assert active.read_bytes() == ORIGINAL


@pytest.mark.parametrize("source", ["factory", "backup"])
def test_malformed_restore_source_rejected(active, source):
    source_path = api._factory_path() if source == "factory" else api._backup_path()
    source_path.write_bytes(b"invalid")
    restore = api.restore_factory if source == "factory" else api.restore_backup
    assert not restore()
    assert active.read_bytes() == ORIGINAL


def test_unreadable_file_never_replaced(active, monkeypatch):
    original = Path.open

    def fail(self, *args, **kwargs):
        if self == active:
            raise PermissionError("read denied")
        return original(self, *args, **kwargs)

    with monkeypatch.context() as m:
        m.setattr(Path, "open", fail)
        with pytest.raises(PermissionError):
            api.write_config(EDIT)
    assert active.read_bytes() == ORIGINAL


def test_concurrent_edits_survive(active):
    # Exceed the ten retries of the Windows CRT's blocking lock.
    workers = 16
    barrier = Barrier(workers, timeout=10)
    active.write_text("[general]\n" + "".join(f"k{i}=old\n" for i in range(workers)))

    def update(i):
        barrier.wait()
        api.write_config({"general": {f"k{i}": "new"}})

    with ThreadPoolExecutor(workers) as pool:
        list(pool.map(update, range(workers)))
    assert api.read_config()["general"] == {f"k{i}": "new" for i in range(workers)}


def test_boolean_values_store_lowercase(active):
    active.write_text("[tailscale]\nenabled = true\nssh = false\n", encoding="utf-8")
    api.write_config({"tailscale": {"enabled": False, "ssh": True}})
    saved = api.read_config()["tailscale"]
    assert saved["enabled"] == "false"
    assert saved["ssh"] == "true"


def test_attempt_corrupt_recovery_sweeps_orphans_and_recovers(active, caplog):
    orphan = active.parent / f".{active.name}.stale.tmp"
    orphan.write_bytes(b"[partial")
    assert api.attempt_corrupt_recovery() is True
    assert not orphan.exists()
    assert active.read_bytes() == ORIGINAL

    # Corrupt active file -> recovers from .bak
    api._backup_path().write_bytes(ORIGINAL)
    active.write_bytes(b"[broken\n")
    orphan.write_bytes(b"[another-orphan")
    with caplog.at_level(logging.WARNING):
        assert api.attempt_corrupt_recovery() is True
    assert not orphan.exists()
    assert active.read_bytes() == ORIGINAL
    assert "backup" in caplog.text.lower()

    # Corrupt active AND corrupt .bak -> falls back to .factory
    active.write_bytes(b"\xff\xfe")
    api._backup_path().write_bytes(b"not-an-ini")
    factory_bytes = b"[general]\nhostname = factory-node\n"
    api._factory_path().write_bytes(factory_bytes)
    assert api.attempt_corrupt_recovery() is True
    assert active.read_bytes() == factory_bytes

    # All three unusable -> returns False cleanly
    active.write_bytes(b"")
    api._backup_path().unlink()
    api._factory_path().write_bytes(b"")
    assert api.attempt_corrupt_recovery() is False


def test_non_regular_target_and_symlinks_rejected(active, tmp_path):
    # Directory where regular config file is expected
    dir_target = tmp_path / "dir.ini"
    dir_target.mkdir()
    api.set_config_path(dir_target)
    with pytest.raises((ValueError, OSError)):
        api.write_config(EDIT)

    # Symlink guards when OS permits creating a symlink
    api.set_config_path(active)
    victim = tmp_path / "victim.txt"
    victim.write_bytes(b"do-not-touch")
    lock_path = active.with_name(active.name + ".lock")
    try:
        lock_path.symlink_to(victim)
    except OSError:
        pytest.skip("symlinks require elevated privileges on this host")
    with pytest.raises(ValueError, match="symlink"):
        api.write_config(EDIT)
    lock_path.unlink()
    active.unlink()
    active.symlink_to(victim)
    with pytest.raises((ValueError, OSError)):
        api.write_config(EDIT)
    assert victim.read_bytes() == b"do-not-touch"
