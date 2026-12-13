"""Argus — Structured event logger for operator actions and system state changes.

Writes JSONL files with timestamps, event types, and optional payloads.
Each line is a self-contained JSON record. Files are named by date and callsign.
Designed for post-session audit and operator review.

Usage:
    from argus.web.event_logger import events
    events.log("hunt_started", target="AA:BB:CC:DD:EE:FF", mode="mac")
    events.log("mode_switched", profile="bt-survey")
    events.log("wifi_capture_enabled")
    events.log("export_generated", format="kml", device_count=42)
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)
_HASH16 = re.compile(r"[0-9a-f]{16}")

# Default log directory — matches boot service mkdir; override via ARGUS_LOG_DIR
DEFAULT_LOG_DIR = "/opt/argus/logs"


def _unique_object(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


class EventLogger:
    """Append-only JSONL event logger with SHA-256 hash chain."""

    def __init__(self, log_dir: str | Path | None = None, callsign: str = "ARGUS-01"):
        resolved = log_dir if log_dir is not None else os.environ.get("ARGUS_LOG_DIR", DEFAULT_LOG_DIR)
        self.log_dir = Path(resolved)
        self.callsign = callsign
        self._prev_hash = "genesis"
        self._lock = threading.Lock()
        self._file_path: Path | None = None
        self._current_date: str = ""
        # Resolve directory lazily on first write so importing modules never mutates disk.

    def _ensure_dir(self) -> bool:
        try:
            self.log_dir.mkdir(parents=True, exist_ok=True)
            return True
        except OSError as e:
            log.warning("Cannot create event log directory %s: %s", self.log_dir, e)
            return False

    def _rotate_file(self):
        """Open or rotate log file based on current date and log_dir."""
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        expected_path = self.log_dir / f"events-{self.callsign}-{today}.jsonl"
        if today != self._current_date or self._file_path != expected_path:
            self._current_date = today
            self._file_path = expected_path
            self._prev_hash = "genesis"
            # Resume hash chain if file already has entries
            if self._file_path.exists():
                try:
                    with open(self._file_path, encoding="utf-8") as f:
                        for line in f:
                            line = line.strip()
                            if line:
                                record = json.loads(line)
                                if isinstance(record, dict):
                                    self._prev_hash = record.get("chain_hash", self._prev_hash)
                except Exception:
                    pass

    def log(self, event_type: str, **kwargs: Any):
        """Log a structured event with hash chain integrity.

        Args:
            event_type: Event name (e.g., "hunt_started", "mode_switched")
            **kwargs: Arbitrary key-value payload for the event
        """
        if not self._ensure_dir():
            return
        self._rotate_file()
        if not self._file_path:
            return

        now = datetime.now(timezone.utc)
        record: dict[str, Any] = {
            "ts": now.isoformat(),
            "epoch": time.time(),
            "callsign": self.callsign,
            "event": event_type,
        }
        record.update(kwargs)

        # SHA-256 hash chain — lock protects _prev_hash across concurrent requests
        with self._lock:
            record_json = json.dumps(record, sort_keys=True, allow_nan=False)
            chain_hash = hashlib.sha256((record_json + self._prev_hash).encode()).hexdigest()[:16]
            record["chain_hash"] = chain_hash

            try:
                with open(self._file_path, "a", encoding="utf-8") as f:
                    f.write(json.dumps(record, allow_nan=False) + "\n")
                self._prev_hash = chain_hash  # only advance after successful write
            except OSError as e:
                log.warning("Failed to write event: %s", e)

    def get_recent(self, n: int = 50) -> list[dict]:
        """Read the last N events from today's log file."""
        self._rotate_file()
        if not self._file_path or not self._file_path.exists():
            return []
        try:
            with open(self._file_path) as f:
                lines = f.readlines()
            events = []
            for line in lines[-n:]:
                line = line.strip()
                if line:
                    events.append(json.loads(line))
            return events
        except Exception:
            return []


def verify_chain(filepath: str | Path, *, strict: bool = False) -> tuple[bool, int, str]:
    """Verify the SHA-256 hash chain of an event log file.

    Returns:
        (valid, verified_count_or_failing_record, message)
    """
    prev_hash = "genesis"
    count = 0
    try:
        with Path(filepath).open("rb") as stream:
            for raw in stream:
                if not raw.strip():
                    continue
                number = count + 1
                try:
                    line = raw.decode("utf-8").strip()
                    record = json.loads(line, object_pairs_hook=_unique_object)
                    if not isinstance(record, dict):
                        return False, number, f"Line {number}: expected JSON object"
                    stored_hash = record.pop("chain_hash", None)
                    if stored_hash is None:
                        return False, number, f"Line {number}: missing chain_hash"
                    if not isinstance(stored_hash, str) or not _HASH16.fullmatch(stored_hash):
                        return False, number, f"Line {number}: invalid chain_hash"
                    record_json = json.dumps(record, sort_keys=True, allow_nan=False)
                except json.JSONDecodeError as e:
                    possible_cut = line.startswith("{") and (
                        e.pos == len(line) or e.msg.startswith("Unterminated string")
                    )
                    if (
                        not strict
                        and count > 0
                        and possible_cut
                        and not any(rest.strip() for rest in stream)
                    ):
                        return True, count, f"Truncated at line {number} (power loss tolerated)"
                    return False, number, f"Line {number}: invalid JSON: {e.msg}"
                except (ValueError, RecursionError):
                    return False, number, f"Line {number}: invalid JSON or encoding"

                expected = hashlib.sha256((record_json + prev_hash).encode()).hexdigest()[:16]
                if stored_hash != expected:
                    return False, number, f"Line {number}: hash mismatch (tampering or corruption)"
                prev_hash = stored_hash
                count = number
    except FileNotFoundError:
        return False, 0, "File not found"
    except OSError as e:
        return False, count, f"Read failed after {count} records: {e.strerror}"

    if strict and count == 0:
        return False, 0, "No records to verify"
    return True, count, "Chain verified"


# Singleton instance — initialized by server.py with actual callsign
events = EventLogger()
