"""Exercise the settings HTTP boundary in-process, without service startup."""

import json
import secrets
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from fastapi.templating import Jinja2Templates

from argus import config_api
from argus.web import app_state
from argus.web.middleware.auth import AuthMiddleware
from argus.web.routers import auth, config


@pytest.fixture
def settings(tmp_path, monkeypatch):
    active = tmp_path / "argus.ini"
    factory = Path(__file__).resolve().parents[1] / "config/argus.ini.factory"
    active.write_bytes(factory.read_bytes())
    monkeypatch.setattr(config_api, "_config_path", active)
    config_api._backup_path().write_bytes(b"[general]\nhostname = prior\n")
    monkeypatch.setattr(config.events, "log", lambda *args, **kwargs: None)
    monkeypatch.setattr(app_state, "web_password", secrets.token_hex(16))
    monkeypatch.setattr(app_state, "session_secret", secrets.token_bytes(32))
    monkeypatch.setattr(app_state, "auth_failures", {})

    app = FastAPI()
    monkeypatch.setattr(
        auth, "_templates", Jinja2Templates(directory=str(app_state.TEMPLATE_DIR)),
        raising=False,
    )
    app.add_middleware(AuthMiddleware)
    app.include_router(auth.router)
    app.include_router(config.router)
    return app


def test_sign_in_and_settings_templates(settings):
    with TestClient(settings) as client:
        page = client.get("/login")
        assert page.status_code == 200
        assert 'id="login-password"' in page.text
        assert "<footer" not in page.text
        login(client)
        dashboard = client.get("/")
        assert "footer-classification" not in dashboard.text
        assert "footer-classification" not in client.get("/overview").text
        assert dashboard.status_code == 200
        assert 'id="btn-config-check"' in dashboard.text


def login(client):
    assert client.get("/api/config/full").status_code == 401
    response = client.post("/api/login", json={"password": app_state.web_password})
    assert response.status_code == 200
    assert client.cookies.get("argus_session")


def file_state():
    state = {}
    for path in (config_api.get_config_path(), config_api._backup_path()):
        info = path.stat()
        state[path] = (info.st_ino, info.st_mtime_ns, path.read_bytes())
    return state


def test_validation_reads_only_saved_settings(settings, monkeypatch):
    def unexpected_write(*args, **kwargs):
        pytest.fail("validation attempted to write settings")

    monkeypatch.setattr(app_state, "write_config", unexpected_write)
    with TestClient(settings) as client:
        login(client)
        before = file_state()
        response = client.get("/api/config/validate")
        assert response.status_code == 200
        assert response.json()["ok"] is True
        assert file_state() == before


def test_rejected_multipart_import_preserves_active_and_backup(settings):
    with TestClient(settings) as client:
        login(client)
        before = file_state()
        response = client.post(
            "/api/config/import",
            files={"file": ("bad.json", b'{"dashboard":{"port":"70000"}}', "application/json")},
        )
        assert response.status_code == 422
        assert response.json()["detail"]["errors"]
        assert file_state() == before


def post_display_name(client, endpoint, value):
    payload = {"general": {"callsign": value}}
    if endpoint == "full":
        return client.post("/api/config/full", json=payload)
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    return client.post(
        "/api/config/import",
        files={"file": ("display.json", body, "application/json")},
    )


@pytest.mark.parametrize("endpoint", ["full", "import"])
@pytest.mark.parametrize("value", ["Demo #2", " extra ", "50%", "a ; comment", "a\nb"])
def test_lossy_display_name_is_rejected_before_write(settings, endpoint, value):
    with TestClient(settings) as client:
        login(client)
        before = file_state()
        response = post_display_name(client, endpoint, value)
        assert response.status_code == 422
        assert response.json()["detail"]
        assert value.strip() not in response.text
        assert file_state() == before


@pytest.mark.parametrize("endpoint", ["full", "import"])
def test_unicode_display_name_round_trips(settings, endpoint):
    value = "Café 北#2"
    with TestClient(settings) as client:
        login(client)
        response = post_display_name(client, endpoint, value)
        assert response.status_code == 200
        assert client.get("/api/config/full").json()["general"]["callsign"] == value


@pytest.mark.parametrize(
    "payload",
    [
        [],
        {"general": []},
        {"general": {"callsign": {"value": "Demo"}}},
        {"general": {"callsign": ["Demo"]}},
        {"general": {"callsign": None}},
    ],
    ids=["array", "section-array", "object-value", "array-value", "null-value"],
)
def test_invalid_save_shape_preserves_both_files(settings, payload):
    with TestClient(settings) as client:
        login(client)
        before = file_state()
        response = client.post("/api/config/full", json=payload)
        assert response.status_code == 422
        assert response.json()["detail"]
        assert file_state() == before


@pytest.mark.parametrize("body, status", [
    (b"{", 400),
    (b'{"general":{"callsign":NaN}}', 422),
    (b'{"general":{"callsign":"\\ud800"}}', 422),
])
def test_malformed_json_does_not_modify_settings(settings, body, status):
    with TestClient(settings) as client:
        login(client)
        before = file_state()
        response = client.post("/api/config/full", content=body, headers={"Content-Type": "application/json"})
        assert response.status_code == status
        assert file_state() == before


def test_concurrent_sessions_keep_both_edits(settings, monkeypatch):
    # Synchronize after HTTP parsing, immediately before the real transaction.
    ready = Barrier(2, timeout=10)
    write = app_state.write_config

    def simultaneous_write(*args, **kwargs):
        ready.wait()
        return write(*args, **kwargs)

    monkeypatch.setattr(app_state, "write_config", simultaneous_write)
    with TestClient(settings) as first, TestClient(settings) as second:
        login(first)
        login(second)
        assert first.cookies["argus_session"] != second.cookies["argus_session"]
        edits = {"hostname": "test-studio", "callsign": "TEST-02"}
        with ThreadPoolExecutor(max_workers=2) as pool:
            requests = [
                pool.submit(client.post, "/api/config/full", json={"general": {key: value}})
                for client, (key, value) in zip((first, second), edits.items())
            ]
            for request in requests:
                response = request.result(timeout=15)
                assert response.status_code == 200
                assert response.json()["skipped"] == []
        saved = first.get("/api/config/full").json()["general"]
        assert edits.items() <= saved.items()


@pytest.mark.parametrize(
    "payload",
    [
        {"dashboard": {"port": "70000"}},
        {"kismet": {"port": 0}},
        {"gps": {"serial_baud": "not-an-int"}},
        {"general": {"hostname": ""}},
        {"general": {"callsign": ""}},
        {"tailscale": {"enabled": "maybe"}},
        {"wifi": {"country_code": "123"}},
        {"general": {"hostname": True}},
    ],
)
def test_schema_invalid_save_rejected_before_write(settings, payload):
    with TestClient(settings) as client:
        login(client)
        before = file_state()
        response = client.post("/api/config/full", json=payload)
        assert response.status_code == 422
        assert response.json()["detail"]["errors"]
        assert file_state() == before


def test_boolean_json_save_round_trips_lowercase(settings):
    with TestClient(settings) as client:
        login(client)
        response = client.post("/api/config/full", json={"tailscale": {"enabled": False}})
        assert response.status_code == 200
        assert client.get("/api/config/full").json()["tailscale"]["enabled"] == "false"
        response = client.post("/api/config/full", json={"tailscale": {"enabled": True}})
        assert response.status_code == 200
        assert client.get("/api/config/full").json()["tailscale"]["enabled"] == "true"


def test_corrupt_active_config_reports_422_and_recovers_via_restore_backup(settings):
    with TestClient(settings) as client:
        login(client)
        config_api.get_config_path().write_bytes(b"[broken\n")
        for route in ("/api/config/full", "/api/config/export"):
            resp = client.get(route)
            assert resp.status_code == 422
            assert "Restore from backup" in resp.json()["detail"]
        restored = client.post("/api/config/restore-backup")
        assert restored.status_code == 200
        assert client.get("/api/config/full").json()["general"]["hostname"] == "prior"


def test_auth_lockout_and_logout_lifecycle(settings):
    with TestClient(settings) as client:
        for _ in range(app_state.AUTH_MAX_FAILURES):
            resp = client.post("/api/login", json={"password": "wrong-password"})
            assert resp.status_code == 401
        locked = client.post("/api/login", json={"password": app_state.web_password})
        assert locked.status_code == 429
        app_state.auth_failures.clear()
        login(client)
        assert client.post("/api/logout").status_code == 200
        assert client.get("/api/config/full").status_code == 401
