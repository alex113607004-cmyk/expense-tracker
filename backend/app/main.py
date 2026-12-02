"""FastAPI application factory, lifespan management, and dynamic router discovery."""

from __future__ import annotations

import importlib
import importlib.util
import inspect
import logging
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from types import ModuleType

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import Settings, load_settings
from app.core.errors import register_exception_handlers
from app.db.database import Database
from app.routers import health

logger = logging.getLogger(__name__)

OPTIONAL_ROUTER_MODULES: tuple[str, ...] = (
    "app.routers.sync",
    "app.routers.events",
    "app.routers.emails",
    "app.routers.reconciliations",
    "app.routers.settings",
    "app.routers.analytics",
    "app.routers.expenses",
)

POLLER_MODULE_NAME = "app.services.sheets_sync"


def _load_optional_module(module_name: str) -> ModuleType | None:
    """Load an optional module if present without swallowing real import/syntax errors inside it.

    Supports both real modules on disk (checked via ``importlib.util.find_spec`` across parent
    prefixes) and test-injected modules in ``sys.modules``.
    """
    if module_name in sys.modules:
        return sys.modules[module_name]

    parts = module_name.split(".")
    for idx in range(1, len(parts) + 1):
        prefix = ".".join(parts[:idx])
        if prefix in sys.modules:
            continue
        if importlib.util.find_spec(prefix) is None:
            logger.debug("Optional module %s not present yet (missing %s); skipping", module_name, prefix)
            return None

    # Module spec exists on disk: import without catching errors so broken implementations surface.
    return importlib.import_module(module_name)


def _include_optional_routers(app: FastAPI) -> None:
    for module_name in OPTIONAL_ROUTER_MODULES:
        module = _load_optional_module(module_name)
        if module is None:
            continue
        router = getattr(module, "router", None)
        if router is None:
            raise RuntimeError(f"Router module '{module_name}' exists but does not export 'router'")
        app.include_router(router)


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    settings.db_path.parent.mkdir(parents=True, exist_ok=True)

    db = Database(settings.db_path)
    poller_module: ModuleType | None = None
    poller_started = False
    try:
        db.initialize(run_seed=True, settings=settings)
        app.state.db = db

        if settings.enable_poller:
            poller_module = _load_optional_module(POLLER_MODULE_NAME)
            if poller_module is not None:
                start_fn = getattr(poller_module, "start_poller", None)
                if callable(start_fn):
                    result = start_fn(app)
                    if inspect.isawaitable(result):
                        await result
                    poller_started = True

        yield
    finally:
        try:
            if poller_started and poller_module is not None:
                stop_fn = getattr(poller_module, "stop_poller", None)
                if callable(stop_fn):
                    result = stop_fn(app)
                    if inspect.isawaitable(result):
                        await result
        finally:
            db.close()


def create_app(settings: Settings | None = None) -> FastAPI:
    """Create a FastAPI application instance.

    Side-effect free: directory creation, SQLite schema/seed initialization, and optional
    background poller startup happen exclusively inside the ASGI lifespan context.
    """
    resolved_settings = settings if settings is not None else load_settings()

    fastapi_app = FastAPI(
        title="記帳試算表網站與憑證核對系統 API",
        version=resolved_settings.app_version,
        lifespan=_lifespan,
    )
    fastapi_app.state.settings = resolved_settings

    fastapi_app.add_middleware(
        CORSMiddleware,
        allow_origins=list(resolved_settings.cors_origins),
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    register_exception_handlers(fastapi_app)

    fastapi_app.include_router(health.router)
    _include_optional_routers(fastapi_app)
    _mount_spa(fastapi_app, resolved_settings)

    return fastapi_app


def _mount_spa(app: FastAPI, settings: Settings) -> None:
    """Serve the built Vite SPA from frontend/dist when present, never intercepting /api/*."""
    from fastapi.responses import FileResponse
    from fastapi.staticfiles import StaticFiles

    dist_dir = settings.frontend_dist_dir
    index_html = dist_dir / "index.html"
    if not index_html.is_file():
        return

    assets_dir = dist_dir / "assets"
    if assets_dir.is_dir():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="spa-assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def spa_fallback(full_path: str):
        if full_path == "api" or full_path.startswith("api/"):
            from app.core.errors import AppError

            raise AppError(status_code=404, code="NOT_FOUND", message="找不到指定的 API 端點")

        candidate = (dist_dir / full_path).resolve()
        try:
            candidate.relative_to(dist_dir.resolve())
        except ValueError:
            candidate = index_html
        if full_path and candidate.is_file():
            return FileResponse(candidate)
        return FileResponse(index_html)


app = create_app()
