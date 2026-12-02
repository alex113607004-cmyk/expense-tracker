"""Health check router (`GET /api/health`) with DB, gdrive auth, and safe Gmail checks."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import signal
import sqlite3
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, Request

from app.core.config import Settings, get_settings, is_gmail_connected
from app.db.database import Database
from app.models.schemas import HealthResponse

router = APIRouter(prefix="/api", tags=["health"])


def _resolve_gdrive_bin(gdrive_bin: str) -> str | None:
    """Resolve an explicit gdrive path or bare executable name on PATH without invoking it."""
    if not gdrive_bin or not gdrive_bin.strip():
        return None
    trimmed = gdrive_bin.strip()
    has_sep = os.sep in trimmed or (os.altsep is not None and os.altsep in trimmed)
    if has_sep:
        candidate = Path(trimmed)
        try:
            if not candidate.is_file():
                return None
        except OSError:
            return None
        return str(candidate)
    return shutil.which(trimmed)


def _check_db_path_readonly(db_path: Path) -> bool:
    """Check SQLite readiness read-only without creating directories or empty database files."""
    conn: sqlite3.Connection | None = None
    try:
        raw_path = str(db_path)
        if raw_path == ":memory:":
            conn = sqlite3.connect(":memory:", timeout=1.0)
        else:
            if not db_path.is_file():
                return False
            uri = f"{db_path.resolve().as_uri()}?mode=ro"
            conn = sqlite3.connect(uri, uri=True, timeout=1.0)
        conn.execute("PRAGMA schema_version;").fetchone()
        row = conn.execute("SELECT 1").fetchone()
        return bool(row and row[0] == 1)
    except (sqlite3.Error, OSError):
        return False
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass


async def _kill_process_group(proc: asyncio.subprocess.Process) -> None:
    """Force-terminate a subprocess's process group and reap it with a bounded wait."""
    if proc.returncode is None:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError, OSError):
            try:
                proc.kill()
            except (ProcessLookupError, OSError):
                pass
    try:
        await asyncio.wait_for(proc.wait(), timeout=1.0)
    except (TimeoutError, ProcessLookupError, OSError, asyncio.CancelledError):
        pass


async def check_gdrive_logged_in(gdrive_bin: str, timeout_sec: float = 3.0) -> bool:
    """Check whether the connected ``gdrive`` CLI reports an authenticated, non-expired token."""
    resolved_bin = _resolve_gdrive_bin(gdrive_bin)
    if resolved_bin is None:
        return False

    try:
        proc = await asyncio.create_subprocess_exec(
            resolved_bin,
            "auth",
            "status",
            "--json",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            start_new_session=True,
        )
    except OSError:
        return False

    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout_sec)
    except asyncio.CancelledError:
        await _kill_process_group(proc)
        raise
    except TimeoutError:
        await _kill_process_group(proc)
        return False
    except OSError:
        await _kill_process_group(proc)
        return False

    if proc.returncode != 0:
        return False

    text = stdout.decode("utf-8", errors="replace").strip()
    if not text:
        return False

    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        lowered = text.lower()
        return (
            "logged in" in lowered
            and "not logged in" not in lowered
            and "expired" not in lowered
            and "revoked" not in lowered
        )

    if isinstance(payload, dict):
        return bool(payload.get("authenticated") is True and payload.get("is_expired") is not True)
    return False


@router.get("/health", response_model=HealthResponse)
async def get_health(
    request: Request,
    settings: Annotated[Settings, Depends(get_settings)],
) -> HealthResponse:
    """Return service health, SQLite readiness, gdrive auth status, and Gmail connection flag."""
    db: Database | None = getattr(request.app.state, "db", None)
    if db is not None:
        try:
            db_ok = db.check_health()
        except (sqlite3.Error, OSError):
            db_ok = False
    else:
        db_ok = _check_db_path_readonly(settings.db_path)

    gdrive_logged_in = await check_gdrive_logged_in(
        settings.gdrive_bin,
        timeout_sec=settings.gdrive_health_timeout_sec,
    )
    gmail_connected = is_gmail_connected()

    return HealthResponse(
        ok=db_ok,
        db_ok=db_ok,
        gdrive_logged_in=gdrive_logged_in,
        gmail_connected=gmail_connected,
        version=settings.app_version,
    )
