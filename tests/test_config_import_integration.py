"""Exercise the real import path against temporary factory defaults."""

import asyncio
import io
import json
from pathlib import Path

import pytest
from fastapi import HTTPException
from starlette.datastructures import UploadFile

from argus import config_api
from argus.web.routers import config


@pytest.fixture
def active(tmp_path, monkeypatch):
    path = tmp_path / "argus.ini"
    factory = Path(__file__).resolve().parents[1] / "config/argus.ini.factory"
    path.write_bytes(factory.read_bytes())
    monkeypatch.setattr(config_api, "_config_path", path)
    return path


def upload(updates):
    file = UploadFile(
        filename="config.json", file=io.BytesIO(json.dumps(updates).encode())
    )
    return asyncio.run(config.config_import(file))


def test_config_import_success(active):
    before = active.read_bytes()
    result = upload({"general": {"callsign": "ARGUS-TEST"}})
    assert result["status"] == "ok"
    assert config_api.read_config()["general"]["callsign"] == "ARGUS-TEST"
    assert config_api._backup_path().read_bytes() == before


def test_rejected_import_never_publishes_or_replaces_backup(active):
    config_api._backup_path().write_bytes(b"prior backup")
    before = active.stat().st_ino, active.read_bytes()
    with pytest.raises(HTTPException) as error:
        upload({"dashboard": {"port": "70000"}})
    assert error.value.status_code == 422
    assert error.value.detail["message"] == "Config import failed schema validation."
    assert error.value.detail["errors"]
    assert (active.stat().st_ino, active.read_bytes()) == before
    assert config_api._backup_path().read_bytes() == b"prior backup"
    assert not list(active.parent.glob("*.tmp"))


@pytest.mark.parametrize("data, status", [(b"\xff", 400), (b'{"general": null}', 422)])
def test_bad_upload_keeps_active(active, data, status):
    before = active.read_bytes()
    file = UploadFile(filename="config.json", file=io.BytesIO(data))
    with pytest.raises(HTTPException) as error:
        asyncio.run(config.config_import(file))
    assert error.value.status_code == status
    assert active.read_bytes() == before
    assert not config_api.has_backup()
