"""Config schema -- typed validation for argus.ini with plain-English errors.

Validates every section and field in the Argus configuration file so that
problems surface as clear messages ("LTE APN is blank -- set it to your
carrier's APN") instead of cryptic Python tracebacks.
"""

from __future__ import annotations

import configparser
import logging
import math
import re
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


class FieldType(Enum):
    BOOL = "bool"
    INT = "int"
    FLOAT = "float"
    STRING = "string"
    ENUM = "enum"


@dataclass
class FieldSpec:
    """Specification for a single config field."""

    type: FieldType
    required: bool = False
    default: Any = None
    min_val: float | None = None
    max_val: float | None = None
    choices: list[str] | None = None  # for ENUM type
    description: str = ""


@dataclass
class ValidationResult:
    """Result of config validation."""

    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return len(self.errors) == 0


# ---------------------------------------------------------------------------
# Schema definition -- every config key with type, range, and description.
# Descriptions are written in plain language for operators.
# ---------------------------------------------------------------------------

SCHEMA: dict[str, dict[str, FieldSpec]] = {
    "general": {
        "hostname": FieldSpec(
            FieldType.STRING,
            required=True,
            default="argus-pi-01",
            description=(
                "mDNS hostname -- this is how you reach the Pi on the "
                "network (e.g. argus-pi-01.local)"
            ),
        ),
        "callsign": FieldSpec(
            FieldType.STRING,
            required=True,
            default="ARGUS-01",
            description="Identifier shown on the multi-device overview console",
        ),
    },
    "lte": {
        "apn": FieldSpec(
            FieldType.STRING,
            required=False,
            default="",
            description=(
                "Carrier APN for the SIM card. Common values:\n"
                "  T-Mobile:  b2b.static\n"
                "  AT&T:      broadband\n"
                "  Verizon:   vzwinternet\n"
                "  FirstNet:  firstnet\n"
                "Leave blank to be prompted during setup."
            ),
        ),
        "connection_name": FieldSpec(
            FieldType.STRING,
            default="argus-lte",
            description="NetworkManager connection name for the LTE link",
        ),
        "dns": FieldSpec(
            FieldType.STRING,
            default="8.8.8.8,1.1.1.1",
            description="DNS servers, comma-separated (e.g. 8.8.8.8,1.1.1.1)",
        ),
    },
    "gps": {
        "serial_port": FieldSpec(
            FieldType.STRING,
            required=True,
            default="/dev/ttyUSB1",
            description="GPS NMEA serial port (usually /dev/ttyUSB1 on the LTE modem)",
        ),
        "serial_baud": FieldSpec(
            FieldType.INT,
            min_val=300,
            max_val=115200,
            default=9600,
            description="GPS serial baud rate (9600 for most NMEA devices)",
        ),
        "at_port": FieldSpec(
            FieldType.STRING,
            required=True,
            default="/dev/ttyUSB2",
            description="AT command port for modem control (usually /dev/ttyUSB2)",
        ),
        "at_baud": FieldSpec(
            FieldType.INT,
            min_val=300,
            max_val=921600,
            default=115200,
            description="AT command port baud rate",
        ),
    },
    "kismet": {
        "user": FieldSpec(
            FieldType.STRING,
            required=True,
            default="kismet",
            description="Kismet web UI username",
        ),
        "pass": FieldSpec(
            FieldType.STRING,
            required=True,
            default="kismet",
            description="Kismet web UI password (change from default before field use!)",
        ),
        "port": FieldSpec(
            FieldType.INT,
            min_val=1,
            max_val=65535,
            default=2501,
            description="Kismet REST API port",
        ),
        "source_bluetooth": FieldSpec(
            FieldType.STRING,
            default="hci0",
            description="Bluetooth source interface (hci0 is built into the RPi 4)",
        ),
        "source_wifi": FieldSpec(
            FieldType.STRING,
            default="",
            description=(
                "WiFi monitor-mode adapter (e.g. wlan0). "
                "Leave blank if no external WiFi adapter is connected."
            ),
        ),
        "source_rtl433": FieldSpec(
            FieldType.STRING,
            default="",
            description=(
                "RTL-433 SDR source (e.g. rtl433-0:channel=433000000). "
                "Leave blank if no SDR dongle is connected."
            ),
        ),
        "source_adsb": FieldSpec(
            FieldType.STRING,
            default="",
            description=(
                "ADS-B SDR source (e.g. rtladsb-00000001). "
                "Leave blank if not using ADS-B."
            ),
        ),
        "log_dir": FieldSpec(
            FieldType.STRING,
            default="/opt/argus/output_data",
            description="Directory where Kismet stores capture data",
        ),
    },
    "dashboard": {
        "host": FieldSpec(
            FieldType.STRING,
            default="0.0.0.0",
            description=(
                "Dashboard bind address. 0.0.0.0 means it listens on all "
                "network interfaces (LTE, WiFi, Tailscale)."
            ),
        ),
        "port": FieldSpec(
            FieldType.INT,
            min_val=1,
            max_val=65535,
            default=8080,
            description="Dashboard web port -- open this in your browser",
        ),
        "password": FieldSpec(
            FieldType.STRING,
            required=False,
            default="",
            description=(
                "Password for web dashboard access. "
                "Leave blank to disable password protection (not recommended "
                "on open networks)."
            ),
        ),
        "session_timeout_min": FieldSpec(
            FieldType.INT,
            min_val=5,
            max_val=1440,
            default=480,
            description="Login session timeout in minutes (default 8 hours)",
        ),
    },
    "tailscale": {
        "enabled": FieldSpec(
            FieldType.BOOL,
            default=True,
            description="Install and enable Tailscale VPN for remote access",
        ),
        "ssh": FieldSpec(
            FieldType.BOOL,
            default=True,
            description="Allow SSH connections through Tailscale",
        ),
    },
    "pisugar": {
        "enabled": FieldSpec(
            FieldType.BOOL,
            default=True,
            description="Install PiSugar battery manager software",
        ),
    },
    "wifi": {
        "ssid": FieldSpec(
            FieldType.STRING,
            default="",
            description=(
                "WiFi network name to auto-connect on boot (useful for "
                "headless setup). Leave blank to skip."
            ),
        ),
        "password": FieldSpec(
            FieldType.STRING,
            default="",
            description="WiFi password for the SSID above",
        ),
        "country_code": FieldSpec(
            FieldType.STRING,
            default="US",
            description=(
                "WiFi regulatory country code (2-letter ISO 3166). "
                "Controls allowed channels and transmit power. "
                "Common: US, GB, DE, JP."
            ),
        ),
    },
    "recon_tools": {
        "enabled": FieldSpec(
            FieldType.BOOL,
            default=True,
            description=(
                "Install reconnaissance tools: gr-gsm, kalibrate, "
                "IMSI-catcher, and GQRX"
            ),
        ),
    },
}


def _validate_field_value(
    section: str, key: str, raw_value: Any, spec: FieldSpec
) -> str | None:
    """Validate one field value against its FieldSpec. Returns an error string or None."""
    if isinstance(raw_value, bool) and spec.type != FieldType.BOOL:
        return f"[{section}] {key} cannot be a boolean value."

    if isinstance(raw_value, bool):
        raw = "true" if raw_value else "false"
    elif isinstance(raw_value, str):
        raw = raw_value.strip()
    else:
        raw = str(raw_value).strip()

    if not raw and not spec.required:
        return None
    if not raw and spec.required:
        return (
            f"[{section}] '{key}' is blank but it must have a value "
            f"-- {spec.description}"
        )

    try:
        if spec.type == FieldType.BOOL:
            if raw.lower() not in (
                "true", "false", "yes", "no", "1", "0", "on", "off",
            ):
                return (
                    f"[{section}] {key} should be true or false, "
                    f'but it says "{raw}".'
                )

        elif spec.type == FieldType.INT:
            val = int(raw)
            if spec.min_val is not None and val < spec.min_val:
                return (
                    f"[{section}] {key} must be at least "
                    f"{int(spec.min_val)}, but it is set to {val}."
                )
            if spec.max_val is not None and val > spec.max_val:
                return (
                    f"[{section}] {key} must be at most "
                    f"{int(spec.max_val)}, but it is set to {val}."
                )

        elif spec.type == FieldType.FLOAT:
            val = float(raw)
            if not math.isfinite(val):
                raise ValueError("non-finite float")
            if spec.min_val is not None and val < spec.min_val:
                return (
                    f"[{section}] {key} must be at least "
                    f"{spec.min_val}, but it is set to {val}."
                )
            if spec.max_val is not None and val > spec.max_val:
                return (
                    f"[{section}] {key} must be at most "
                    f"{spec.max_val}, but it is set to {val}."
                )

        elif spec.type == FieldType.ENUM:
            if spec.choices and raw.lower() not in [
                c.lower() for c in spec.choices
            ]:
                return (
                    f"[{section}] {key} must be one of "
                    f'{spec.choices}, but it says "{raw}".'
                )

        elif spec.type == FieldType.STRING:
            if section == "wifi" and key == "country_code":
                if not re.fullmatch(r"[A-Za-z]{2}", raw):
                    return (
                        f"[wifi] country_code must be a 2-letter ISO 3166 code "
                        f'(e.g. US), but it says "{raw}".'
                    )

    except ValueError:
        if spec.type == FieldType.INT:
            return (
                f"[{section}] {key} must be a whole number, "
                f'but it says "{raw}".'
            )
        if spec.type == FieldType.FLOAT:
            return (
                f"[{section}] {key} must be a finite number, "
                f'but it says "{raw}".'
            )
        return f'[{section}] {key} has an invalid value: "{raw}".'

    return None


def validate_updates(
    updates: dict[str, dict[str, Any]],
    redacted_fields: dict[str, set[str]] | None = None,
    redacted_value: str = "***",
) -> list[str]:
    """Validate partial config updates against SCHEMA before writing to disk."""
    errors: list[str] = []
    redacted = redacted_fields or {}
    for section, fields in updates.items():
        if not isinstance(fields, dict):
            continue
        schema_fields = SCHEMA.get(section)
        if not schema_fields:
            continue
        for raw_key, value in fields.items():
            key = raw_key.lower() if isinstance(raw_key, str) else str(raw_key)
            if value == redacted_value and key in redacted.get(section, set()):
                continue
            spec = schema_fields.get(key)
            if spec is None:
                continue
            err = _validate_field_value(section, key, value, spec)
            if err is not None:
                errors.append(err)
    return errors


def validate(config_path: str | Path) -> ValidationResult:
    """Validate an Argus config file against the schema.

    Returns a ValidationResult with plain-English errors and warnings.
    """
    result = ValidationResult()
    path = Path(config_path)

    if not path.exists():
        result.errors.append(
            f"Config file not found at {path}. "
            "Run the setup script or copy argus.ini.factory to argus.ini."
        )
        return result

    cfg = configparser.ConfigParser(inline_comment_prefixes=(";", "#"))
    try:
        with path.open(encoding="utf-8") as handle:
            cfg.read_file(handle)
    except (configparser.Error, UnicodeError, OSError) as exc:
        result.errors.append(
            f"Config file is malformed and cannot be read: {exc}. "
            "Try restoring from the factory file."
        )
        return result

    if not cfg.sections():
        result.errors.append(
            "Config file is empty (no sections found). "
            "It may be corrupted -- restore from factory defaults."
        )
        return result

    for section, fields in SCHEMA.items():
        if not cfg.has_section(section):
            has_required = any(f.required for f in fields.values())
            if has_required:
                result.errors.append(
                    f"Missing required section [{section}] -- "
                    f"add it to your config file."
                )
            else:
                result.warnings.append(
                    f"Section [{section}] is missing. "
                    f"Defaults will be used, but you may want to review it."
                )
            continue

        for key, spec in fields.items():
            if not cfg.has_option(section, key):
                if spec.required:
                    result.errors.append(
                        f"[{section}] is missing the required field '{key}' "
                        f"-- {spec.description}"
                    )
                continue

            err = _validate_field_value(section, key, cfg.get(section, key), spec)
            if err is not None:
                result.errors.append(err)

        # Warn on unknown keys (typo detection)
        for key in cfg.options(section):
            if key not in fields:
                result.warnings.append(
                    f"[{section}] has an unknown field '{key}' "
                    f"-- could be a typo."
                )

    # Warn on unknown sections
    for section in cfg.sections():
        if section not in SCHEMA:
            result.warnings.append(
                f"Unknown section [{section}] in config -- "
                f"could be a typo or leftover from an old version."
            )

    return result
