"""Google Sheets sync status, manual trigger, and configuration endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Body, Request

from app.core.errors import AppError
from app.models.schemas import (
    SyncConfigPatchRequest,
    SyncStatusResponse,
    SyncTriggerRequest,
    SyncTriggerResponse,
)
from app.services.sheets_sync import get_sync_service

router = APIRouter(prefix="/api/sync", tags=["sync"])


@router.get("/status", response_model=SyncStatusResponse)
def sync_status(request: Request) -> SyncStatusResponse:
    svc = get_sync_service(request.app)
    return svc.get_status()


@router.post("/trigger", response_model=SyncTriggerResponse)
async def sync_trigger(
    request: Request,
    payload: SyncTriggerRequest | None = Body(default=None),
) -> SyncTriggerResponse:
    svc = get_sync_service(request.app)
    force = payload.force if payload is not None else False
    outcome = await svc.run_sync(trigger="manual", force=force)
    if outcome.run is None:
        raise AppError(status_code=409, code="SYNC_IN_PROGRESS", message="目前正在同步中，請稍後再試")
    return SyncTriggerResponse(
        run=outcome.run,
        added_ids=outcome.added_ids,
        updated_ids=outcome.updated_ids,
        deleted_ids=outcome.deleted_ids,
    )


@router.patch("/config", response_model=SyncStatusResponse)
def sync_config(
    request: Request,
    payload: SyncConfigPatchRequest,
) -> SyncStatusResponse:
    svc = get_sync_service(request.app)
    svc.update_config(
        auto_sync_enabled=payload.auto_sync_enabled,
        poll_interval_sec=payload.poll_interval_sec,
        sheet_id=payload.sheet_id,
        target_tab=payload.target_tab,
    )
    return svc.get_status()
