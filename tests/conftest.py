"""Isolate Argus tests to this checkout and prevent writes outside tmp_path."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
os.environ.setdefault("ARGUS_LOG_DIR", "")


@pytest.fixture(autouse=True)
def _isolate_event_logs(tmp_path, monkeypatch):
    log_dir = tmp_path / "argus-logs"
    monkeypatch.setenv("ARGUS_LOG_DIR", str(log_dir))
    from argus.web.event_logger import events

    monkeypatch.setattr(events, "log_dir", log_dir)
    monkeypatch.setattr(events, "_current_date", "")
    monkeypatch.setattr(events, "_file_path", None)
    monkeypatch.setattr(events, "_prev_hash", "genesis")
