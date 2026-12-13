from __future__ import annotations

import configparser
import json
import math
from typing import Annotated, Any

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import Response

from argus.web import app_state
from argus.web.event_logger import events

router = APIRouter()


def _validate_updates(updates: Any) -> None:
    """Reject values the INI reader would silently change, before any write."""
    if not isinstance(updates, dict):
        raise HTTPException(422, "Expected an object keyed by section name.")
    for section, fields in updates.items():
        if not isinstance(fields, dict):
            raise HTTPException(422, "Each config section must be an object.")
        for key, value in fields.items():
            if not isinstance(value, (str, int, float)) or (
                isinstance(value, float) and not math.isfinite(value)
            ):
                raise HTTPException(422, "Use text, a finite number or a boolean for each setting.")
            if section == "dashboard" and key == "password" and not isinstance(value, str):
                raise HTTPException(422, "The password must be text.")
            if not isinstance(value, str):
                continue
            # Use the same comment and interpolation rules as the config reader.
            parser = configparser.ConfigParser(inline_comment_prefixes=(";", "#"))
            try:
                if any(char in value for char in "\r\n\0"):
                    raise ValueError
                value.encode("utf-8")
                parser.read_string("[check]\nvalue = " + value)
                if parser.get("check", "value") != value:
                    raise ValueError
            except (ValueError, configparser.Error):
                raise HTTPException(
                    422,
                    "A setting cannot be stored exactly. Check surrounding spaces, "
                    "line breaks, percent signs and inline comments.",
                ) from None


@router.get("/api/config/full")
async def config_read():
    if not app_state.HAS_CONFIG_API:
        raise HTTPException(status_code=501, detail="Config API module not available")
    try:
        return app_state.read_config()
    except (configparser.Error, UnicodeError, OSError):
        raise HTTPException(
            status_code=422,
            detail="Saved configuration is unreadable. Restore from backup or reset to factory defaults.",
        ) from None


@router.get("/api/config/schema")
async def config_schema():
    from argus.config_schema import SCHEMA
    sections: dict[str, dict[str, dict[str, Any]]] = {}
    for section, fields in SCHEMA.items():
        sections[section] = {k: {"type": spec.type.value, "required": spec.required} for k, spec in fields.items()}
    return {"sections": sections}


@router.post("/api/config/full")
async def config_write(request: Request):
    if not app_state.HAS_CONFIG_API:
        raise HTTPException(status_code=501, detail="Config API module not available")
    try:
        updates = await request.json()
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise HTTPException(400, "Invalid settings JSON.") from None
    _validate_updates(updates)
    from argus.config_api import REDACTED_FIELDS
    from argus.config_schema import validate, validate_updates

    schema_errors = validate_updates(updates, REDACTED_FIELDS, app_state.REDACTED_VALUE)
    if schema_errors:
        raise HTTPException(
            status_code=422,
            detail={"message": "Settings failed schema validation.", "errors": schema_errors},
        )
    write_result = app_state.write_config(updates)
    events.log("config_updated", sections=list(updates.keys()) if isinstance(updates, dict) else [])
    dash = updates.get("dashboard", {}) if isinstance(updates, dict) else {}
    if isinstance(dash, dict) and "password" in dash:
        pw = dash["password"]
        if pw and pw != app_state.REDACTED_VALUE:
            app_state.configure_web_password(pw, app_state.session_timeout_sec // 60)
    vr = validate(str(app_state.get_config_path()))
    result: dict[str, Any] = {"status": "ok", "restart_required": write_result.get("restart_required", []), "skipped": write_result.get("skipped", [])}
    if vr.errors:
        result["validation_errors"] = vr.errors
        result["status"] = "warn"
    if vr.warnings:
        result["validation_warnings"] = vr.warnings
    return result


@router.post("/api/config/import")
async def config_import(file: Annotated[UploadFile, File()]):
    if not app_state.HAS_CONFIG_API:
        raise HTTPException(status_code=501, detail="Config API module not available")
    raw = await file.read()
    try:
        updates = json.loads(raw)
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=400, detail="Invalid config text encoding.") from exc
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail=f"Invalid JSON in uploaded config file at line {exc.lineno}, column {exc.colno}: {exc.msg}")
    _validate_updates(updates)
    write_result = app_state.write_config(updates, validate_import=True)
    vr = write_result["validation"]
    if vr.errors:
        raise HTTPException(status_code=422, detail={"message": "Config import failed schema validation.", "errors": vr.errors, "warnings": vr.warnings, "skipped": write_result.get("skipped", [])})
    result: dict[str, Any] = {"status": "ok", "detail": "Config imported successfully", "skipped": write_result.get("skipped", [])}
    if vr.warnings:
        result["validation_warnings"] = vr.warnings
    return result


@router.get("/api/config/export")
async def config_export():
    if not app_state.HAS_CONFIG_API:
        raise HTTPException(status_code=501, detail="Config API module not available")
    try:
        cfg = app_state.read_config()
    except (configparser.Error, UnicodeError, OSError):
        raise HTTPException(
            status_code=422,
            detail="Saved configuration is unreadable. Restore from backup or reset to factory defaults.",
        ) from None
    return Response(content=json.dumps(cfg, indent=2), media_type="application/json", headers={"Content-Disposition": "attachment; filename=argus-config.json"})


@router.post('/api/config/restore-backup')
async def config_restore_backup():
    if not app_state.has_backup():
        raise HTTPException(status_code=404, detail='No backup file found')
    if not app_state.restore_backup():
        raise HTTPException(status_code=422, detail='Backup is missing or unreadable')
    return {'status': 'ok', 'detail': 'Restored from backup'}


@router.post('/api/config/factory-reset')
async def config_factory_reset():
    if not app_state.has_factory():
        raise HTTPException(status_code=404, detail='No factory defaults file found')
    if not app_state.restore_factory():
        raise HTTPException(status_code=422, detail='Factory config is missing or unreadable')
    return {'status': 'ok', 'detail': 'Restored factory defaults'}


@router.get('/api/config/validate')
async def config_validate():
    from argus.config_schema import validate
    vr = validate(str(app_state.get_config_path()))
    return {'ok': vr.ok, 'errors': vr.errors, 'warnings': vr.warnings}
