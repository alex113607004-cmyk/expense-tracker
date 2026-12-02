"""Server-Sent Events (SSE) live update stream endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse

from app.services.sheets_sync import get_hub, get_sync_service

router = APIRouter(prefix="/api", tags=["events"])


@router.get("/events")
async def sse_events(request: Request) -> StreamingResponse:
    hub = get_hub(request.app)
    last_sync_at: str | None = None
    try:
        svc = get_sync_service(request.app)
        last_sync_at = svc.get_status().last_sync_at
    except Exception:
        last_sync_at = None

    return StreamingResponse(
        hub.stream(connected_data={"lastSyncAt": last_sync_at}),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
