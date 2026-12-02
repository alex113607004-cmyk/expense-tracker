"""Environment-driven application configuration and plugin connection helpers."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from fastapi import Request

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_DATA_DIR = REPO_ROOT / "data"
DEFAULT_FRONTEND_DIST_DIR = REPO_ROOT / "frontend" / "dist"
DEFAULT_SHEET_ID = "10Y_jQZeyHsoNWCSexd7DzaZ6ABEEKMYdq22uoOlJcMQ"
DEFAULT_TARGET_TAB = "表單回覆 1"
DEFAULT_GDRIVE_BIN = "/opt/antigravity/bin/gdrive"
DEFAULT_POLL_INTERVAL_SEC = 30
DEFAULT_PORT = 8000
DEFAULT_HOST = "0.0.0.0"
DEFAULT_TZ = "Asia/Taipei"
DEFAULT_APP_VERSION = "0.1.0"
DEFAULT_GDRIVE_HEALTH_TIMEOUT_SEC = 3.0
DEFAULT_CORS_ORIGINS: tuple[str, ...] = (
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:8000",
    "http://127.0.0.1:8000",
    "http://localhost:3000",
    "http://127.0.0.1:3000",
)

_TRUTHY = {"1", "true", "yes", "on"}
_FALSY = {"0", "false", "no", "off", ""}


def _parse_bool(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    raw = str(value).strip().lower()
    if raw in _TRUTHY:
        return True
    if raw in _FALSY:
        return False
    raise ValueError(f"Invalid boolean setting value: {value!r}")


def _parse_int(value: Any, default: int, *, minimum: int | None = None, maximum: int | None = None) -> int:
    if value is None or (isinstance(value, str) and not value.strip()):
        result = default
    elif isinstance(value, bool):
        raise ValueError(f"Invalid integer setting value: {value!r}")
    else:
        result = int(value)
    if minimum is not None and result < minimum:
        raise ValueError(f"Integer setting must be >= {minimum}, got {result}")
    if maximum is not None and result > maximum:
        raise ValueError(f"Integer setting must be <= {maximum}, got {result}")
    return result


def _parse_float(value: Any, default: float, *, minimum: float | None = None) -> float:
    if value is None or (isinstance(value, str) and not value.strip()):
        result = default
    elif isinstance(value, bool):
        raise ValueError(f"Invalid float setting value: {value!r}")
    else:
        result = float(value)
    if minimum is not None and result < minimum:
        raise ValueError(f"Float setting must be >= {minimum}, got {result}")
    return result


def _parse_cors_origins(value: Any) -> tuple[str, ...]:
    if value is None:
        return DEFAULT_CORS_ORIGINS
    if isinstance(value, (list, tuple)):
        return tuple(str(item).strip() for item in value if str(item).strip())
    raw = str(value).strip()
    if not raw:
        return DEFAULT_CORS_ORIGINS
    return tuple(part.strip() for part in raw.split(",") if part.strip())


@dataclass(frozen=True)
class Settings:
    """Immutable application configuration. Side-effect free on instantiation."""

    data_dir: Path = DEFAULT_DATA_DIR
    db_path: Path = DEFAULT_DATA_DIR / "expenses.db"
    sheet_id: str = DEFAULT_SHEET_ID
    target_tab: str = DEFAULT_TARGET_TAB
    gdrive_bin: str = DEFAULT_GDRIVE_BIN
    poll_interval_sec: int = DEFAULT_POLL_INTERVAL_SEC
    port: int = DEFAULT_PORT
    host: str = DEFAULT_HOST
    tz: str = DEFAULT_TZ
    enable_poller: bool = True
    app_version: str = DEFAULT_APP_VERSION
    cors_origins: tuple[str, ...] = DEFAULT_CORS_ORIGINS
    frontend_dist_dir: Path = DEFAULT_FRONTEND_DIST_DIR
    gdrive_health_timeout_sec: float = DEFAULT_GDRIVE_HEALTH_TIMEOUT_SEC

    @property
    def secret_key_path(self) -> Path:
        """Path to the local AES-256-GCM key file inside data_dir."""
        return self.data_dir / ".secret.key"


def load_settings(**overrides: Any) -> Settings:
    """Build Settings from environment variables with explicit keyword overrides.

    Pure and side-effect free: never creates directories or touches the filesystem.
    When ``data_dir`` is overridden without ``db_path``, ``db_path`` automatically
    derives from ``data_dir / 'expenses.db'`` for clean test isolation.
    """
    env = os.environ

    has_data_dir_override = "data_dir" in overrides and overrides["data_dir"] is not None
    has_db_path_override = "db_path" in overrides and overrides["db_path"] is not None

    if has_data_dir_override:
        data_dir = Path(overrides["data_dir"]).expanduser()
    elif env.get("DATA_DIR", "").strip():
        data_dir = Path(env["DATA_DIR"].strip()).expanduser()
    else:
        data_dir = DEFAULT_DATA_DIR

    if has_db_path_override:
        db_path = Path(overrides["db_path"]).expanduser()
    elif has_data_dir_override:
        db_path = data_dir / "expenses.db"
    elif env.get("DB_PATH", "").strip():
        db_path = Path(env["DB_PATH"].strip()).expanduser()
    else:
        db_path = data_dir / "expenses.db"

    frontend_raw = overrides.get("frontend_dist_dir")
    if frontend_raw is not None:
        frontend_dist_dir = Path(frontend_raw).expanduser()
    elif env.get("FRONTEND_DIST_DIR", "").strip():
        frontend_dist_dir = Path(env["FRONTEND_DIST_DIR"].strip()).expanduser()
    else:
        frontend_dist_dir = DEFAULT_FRONTEND_DIST_DIR

    sheet_id = str(
        overrides["sheet_id"]
        if overrides.get("sheet_id") is not None
        else env.get("SHEET_ID") or DEFAULT_SHEET_ID
    ).strip()
    target_tab = str(
        overrides["target_tab"]
        if overrides.get("target_tab") is not None
        else env.get("TARGET_TAB") or DEFAULT_TARGET_TAB
    ).strip()
    gdrive_bin = str(
        overrides["gdrive_bin"]
        if overrides.get("gdrive_bin") is not None
        else env.get("GDRIVE_BIN") or DEFAULT_GDRIVE_BIN
    ).strip()
    poll_interval_sec = _parse_int(
        overrides.get("poll_interval_sec", env.get("POLL_INTERVAL_SEC")),
        DEFAULT_POLL_INTERVAL_SEC,
        minimum=1,
    )
    port = _parse_int(
        overrides.get("port", env.get("PORT")),
        DEFAULT_PORT,
        minimum=1,
        maximum=65535,
    )
    host = str(
        overrides["host"]
        if overrides.get("host") is not None
        else env.get("HOST") or DEFAULT_HOST
    ).strip()
    tz = str(
        overrides["tz"]
        if overrides.get("tz") is not None
        else env.get("TZ") or DEFAULT_TZ
    ).strip()
    enable_poller = _parse_bool(
        overrides.get("enable_poller", env.get("ENABLE_POLLER")),
        True,
    )
    app_version = str(
        overrides["app_version"]
        if overrides.get("app_version") is not None
        else env.get("APP_VERSION") or DEFAULT_APP_VERSION
    ).strip()
    cors_origins = _parse_cors_origins(
        overrides.get("cors_origins", env.get("CORS_ORIGINS"))
    )
    gdrive_health_timeout_sec = _parse_float(
        overrides.get("gdrive_health_timeout_sec", env.get("GDRIVE_HEALTH_TIMEOUT_SEC")),
        DEFAULT_GDRIVE_HEALTH_TIMEOUT_SEC,
        minimum=0.1,
    )

    return Settings(
        data_dir=data_dir,
        db_path=db_path,
        sheet_id=sheet_id,
        target_tab=target_tab,
        gdrive_bin=gdrive_bin,
        poll_interval_sec=poll_interval_sec,
        port=port,
        host=host,
        tz=tz,
        enable_poller=enable_poller,
        app_version=app_version,
        cors_origins=cors_origins,
        frontend_dist_dir=frontend_dist_dir,
        gdrive_health_timeout_sec=gdrive_health_timeout_sec,
    )


def get_settings(request: Request) -> Settings:
    """FastAPI dependency returning the app-scoped Settings instance."""
    settings: Settings | None = getattr(request.app.state, "settings", None)
    if settings is None:
        raise RuntimeError("Settings are not initialized on app.state.settings")
    return settings


def is_gmail_connected() -> bool:
    """Return True strictly if GMAIL_TOKEN_FILE points to an existing non-empty file.

    Never executes the unconnected ``gmail`` CLI binary.
    """
    token_file = os.environ.get("GMAIL_TOKEN_FILE", "").strip()
    if not token_file:
        return False
    try:
        path = Path(token_file)
        return path.is_file() and path.stat().st_size > 0
    except OSError:
        return False
