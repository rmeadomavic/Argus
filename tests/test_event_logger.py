"""Tests for Argus event_logger lazy initialization, hash chain, and schema edge cases."""

from __future__ import annotations

import pytest

from argus.config_schema import FieldSpec, FieldType, _validate_field_value, validate
from argus.web.event_logger import EventLogger, verify_chain


def test_event_logger_does_not_create_dir_until_first_write(tmp_path):
    log_dir = tmp_path / "lazy-logs"
    logger = EventLogger(log_dir=log_dir, callsign="TEST-01")
    assert not log_dir.exists()
    logger.log("session_started", profile="wifi-survey")
    assert log_dir.exists()
    files = list(log_dir.glob("events-TEST-01-*.jsonl"))
    assert len(files) == 1
    assert verify_chain(files[0], strict=True)[:2] == (True, 1)


def test_verify_chain_rejects_midfile_corruption_and_malformed_lines(tmp_path):
    log_dir = tmp_path / "logs"
    logger = EventLogger(log_dir=log_dir, callsign="TEST-02")
    logger.log("first", n=1)
    logger.log("second", n=2)
    log_file = next(log_dir.glob("*.jsonl"))
    lines = log_file.read_bytes().splitlines(keepends=True)
    assert len(lines) == 2

    # Mid-file garbage followed by a valid line must NEVER pass as power-loss truncation
    mid_bad = tmp_path / "mid_bad.jsonl"
    mid_bad.write_bytes(lines[0] + b'{"truncated":\n' + lines[1])
    assert verify_chain(mid_bad)[0] is False
    assert verify_chain(mid_bad, strict=True)[0] is False

    # Trailing incomplete JSON object: tolerated in compatibility mode, rejected in strict mode
    tail_cut = tmp_path / "tail_cut.jsonl"
    tail_cut.write_bytes(lines[0] + lines[1][:18])
    assert verify_chain(tail_cut)[:2] == (True, 1)
    assert verify_chain(tail_cut, strict=True)[:2] == (False, 2)

    # Duplicate JSON key, non-object JSON, invalid UTF-8, and empty strict log
    dup = tmp_path / "dup.jsonl"
    dup.write_text(lines[0].decode().replace('"n": 1', '"n": 0, "n": 1'), encoding="utf-8")
    assert verify_chain(dup)[:2] == (False, 1)

    arr = tmp_path / "arr.jsonl"
    arr.write_bytes(lines[0] + b"[]\n")
    assert verify_chain(arr)[:2] == (False, 2)

    bad_utf8 = tmp_path / "utf8.jsonl"
    bad_utf8.write_bytes(lines[0] + b"\xff\n")
    assert verify_chain(bad_utf8)[:2] == (False, 2)

    empty = tmp_path / "empty.jsonl"
    empty.write_bytes(b"")
    assert verify_chain(empty)[:2] == (True, 0)
    assert verify_chain(empty, strict=True)[:2] == (False, 0)


@pytest.mark.parametrize("bad_float", ["nan", "inf", "-inf", "NaN", "Infinity"])
def test_schema_float_rejects_non_finite_values(bad_float):
    spec = FieldSpec(FieldType.FLOAT, min_val=0.0, max_val=100.0)
    err = _validate_field_value("sensor", "gain", bad_float, spec)
    assert err is not None and "finite" in err


def test_schema_validates_country_code_and_malformed_utf8_file(tmp_path):
    spec = FieldSpec(FieldType.STRING)
    assert _validate_field_value("wifi", "country_code", "US", spec) is None
    assert _validate_field_value("wifi", "country_code", "de", spec) is None
    assert _validate_field_value("wifi", "country_code", "123", spec) is not None

    bad_ini = tmp_path / "bad.ini"
    bad_ini.write_bytes(b"\xff\xfe[general]\n")
    vr = validate(bad_ini)
    assert not vr.ok
    assert any("malformed" in e.lower() for e in vr.errors)
