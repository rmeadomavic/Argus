"""config_api must import and write on both POSIX (fcntl) and Windows (msvcrt)."""

import configparser

from argus import config_api
from argus.web import app_state


def test_config_api_imports_and_is_enabled():
    assert app_state.HAS_CONFIG_API is True
    assert app_state.CONFIG_API_IMPORT_ERROR is None


def test_write_config_locks_and_writes(tmp_path):
    ini = tmp_path / "argus.ini"
    ini.write_text("[general]\nhostname = argus-pi-01\ncallsign = ARGUS-01\n")
    old = config_api._config_path
    try:
        config_api.set_config_path(ini)
        config_api.write_config({"general": {"callsign": "ARGUS-07"}})
    finally:
        config_api._config_path = old
    cfg = configparser.ConfigParser()
    cfg.read(ini)
    assert cfg.get("general", "callsign") == "ARGUS-07"


def test_exclusive_lock_is_reentrant_across_calls(tmp_path):
    target = tmp_path / "x.ini"
    target.write_text("")
    for _ in range(3):
        with config_api._exclusive_lock(target):
            target.write_text("[a]\nb = 1\n")
    assert "b = 1" in target.read_text()
