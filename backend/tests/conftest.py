"""Shared isolated pytest fixtures for backend unit and API tests."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.config import Settings, load_settings
from app.db.database import Database
from app.main import create_app


@pytest.fixture
def tmp_data_dir(tmp_path: Path) -> Path:
    """Isolated temporary data directory per test (never touches /home/antigravity/data)."""
    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch: pytest.MonkeyPatch, tmp_data_dir: Path) -> None:
    """Ensure environment variables never leak into production paths or live plugin tokens."""
    monkeypatch.delenv("GMAIL_TOKEN_FILE", raising=False)
    monkeypatch.delenv("GSHEETS_TOKEN_FILE", raising=False)
    monkeypatch.setenv("DATA_DIR", str(tmp_data_dir))
    monkeypatch.setenv("DB_PATH", str(tmp_data_dir / "test.db"))
    monkeypatch.setenv("ENABLE_POLLER", "false")


@pytest.fixture
def test_settings(tmp_data_dir: Path, isolated_env: None) -> Settings:
    """Isolated Settings pointing to tmp_data_dir with background poller disabled."""
    return load_settings(
        data_dir=tmp_data_dir,
        db_path=tmp_data_dir / "test.db",
        enable_poller=False,
    )


@pytest.fixture
def test_db(test_settings: Settings) -> Iterator[Database]:
    """Initialized and seeded WAL-mode SQLite Database in tmp_data_dir."""
    db = Database(test_settings.db_path)
    db.initialize(run_seed=True, settings=test_settings)
    try:
        yield db
    finally:
        db.close()


@pytest.fixture
def app(test_settings: Settings) -> FastAPI:
    """Isolated FastAPI application bound to test_settings."""
    return create_app(settings=test_settings)


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    """Synchronous FastAPI TestClient executing full ASGI lifespan."""
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def client_no_raise(app: FastAPI) -> Iterator[TestClient]:
    """TestClient with raise_server_exceptions=False for testing HTTP 500 error envelopes."""
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


@pytest.fixture
async def async_client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    """Async httpx client against the isolated FastAPI app with lifespan executed."""
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as ac:
            yield ac


def assert_error_envelope(
    response: Any,
    expected_status: int,
    expected_code: str,
) -> dict[str, Any]:
    """Assert that an HTTP response conforms to the canonical JSON error envelope."""
    assert response.status_code == expected_status, (
        f"Expected status {expected_status}, got {response.status_code}: {response.text}"
    )
    payload = response.json()
    assert set(payload.keys()) == {"error"}
    err = payload["error"]
    assert err["code"] == expected_code
    assert isinstance(err["message"], str) and len(err["message"]) > 0
    assert isinstance(err["details"], dict)
    return err
