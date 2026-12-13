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


@pytest.mark.parametrize("prior", [None, b"[general]\nhostname = prior\n"])
@pytest.mark.parametrize("operation", ["save", "factory"])
def test_failed_active_replace_keeps_previous_backup(active, monkeypatch, prior, operation):
    backup = api._backup_path()
    if prior is not None:
        backup.write_bytes(prior)
    api._factory_path().write_bytes(b"[general]\nhostname = factory\n")
    replace = os.replace

    def fail_active(src, dst):
        if Path(dst) == active:
            raise OSError("active replace failed")
        return replace(src, dst)

    monkeypatch.setattr(os, "replace", fail_active)
    with pytest.raises(OSError, match="active replace failed"):
        if operation == "factory":
            api.restore_factory()
        else:
            api.write_config(EDIT)
    assert active.read_bytes() == ORIGINAL
    assert (backup.read_bytes() if backup.exists() else None) == prior
    assert not list(active.parent.glob("*.tmp"))


def test_missing_and_header_only_recovery(active):
    active.unlink()
    assert not api.attempt_corrupt_recovery()
    api._backup_path().write_bytes(ORIGINAL)
    assert api.attempt_corrupt_recovery()
    assert active.read_bytes() == ORIGINAL
    active.write_bytes(b"[general]\n")
    assert api.attempt_corrupt_recovery()
    assert active.read_bytes() == ORIGINAL
    api.set_config_path(active.parent / "absent" / "argus.ini")
    assert not api.attempt_corrupt_recovery()


def test_dashboard_recovers_before_reading_password(active, monkeypatch):
    from fastapi.testclient import TestClient
    from argus.web import app_state, server

    monkeypatch.setattr(app_state, "web_password", None)
    monkeypatch.setattr(app_state, "session_timeout_sec", 60)
    monkeypatch.setattr(app_state, "startup_events", lambda: None)
    api._backup_path().write_bytes(ORIGINAL)
    active.write_bytes(b"[general]\nhostname = partial\n")
    with TestClient(server.create_app()) as client:
        assert active.read_bytes() == ORIGINAL
        assert app_state.web_password == "sample"
        assert client.get("/api/config/full").status_code == 401


def test_dashboard_stops_if_recovery_fails(active):
    from fastapi.testclient import TestClient
    from argus.web import server

    active.unlink()
    with pytest.raises(RuntimeError, match="configuration"):
        with TestClient(server.create_app()):
            pass


def test_dashboard_does_not_recover_to_open_access(active):
    open_config = b"[dashboard]\npassword =\n"
    api._factory_path().write_bytes(open_config)
    api._backup_path().write_bytes(open_config)
    active.write_bytes(b"[bad")
    assert not api.attempt_corrupt_recovery(dashboard=True)
    assert active.read_bytes() == b"[bad"
    # Explicit open access in a valid active file is still supported.
    active.write_bytes(open_config)
    assert api.attempt_corrupt_recovery(dashboard=True)
    active.unlink()
    api._factory_path().write_bytes(ORIGINAL)
    assert api.attempt_corrupt_recovery(dashboard=True)
    assert active.read_bytes() == ORIGINAL


@pytest.mark.parametrize("fail_at", [1, 2])
def test_backup_follows_visible_config_on_sync_error(active, monkeypatch, fail_at):
    prior = b"[general]\nhostname = prior\n"
    api._backup_path().write_bytes(prior)
    calls = 0

    def fail_sync(path):
        nonlocal calls
        calls += 1
        if calls == fail_at:
            raise OSError("sync failure")

    monkeypatch.setattr(api, "_sync_parent", fail_sync)
    with pytest.raises(OSError, match="sync failure"):
        api.write_config(EDIT)
    if fail_at == 1:
        assert active.read_bytes() == ORIGINAL
        assert api._backup_path().read_bytes() == prior
    else:
        assert api.read_config()["general"]["hostname"] == "new"
        assert api._backup_path().read_bytes() == ORIGINAL
    assert not list(active.parent.glob("*.tmp"))


def test_recovery_does_not_overwrite_unreadable_active(active, monkeypatch):
    api._backup_path().write_bytes(b"[general]\nhostname = prior\n")
    original = Path.open

    def deny_read(path, *args, **kwargs):
        if path == active:
            raise PermissionError("read denied")
        return original(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", deny_read)
        with pytest.raises(PermissionError):
            api.attempt_corrupt_recovery()
    assert active.read_bytes() == ORIGINAL
