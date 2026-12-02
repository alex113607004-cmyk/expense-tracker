"""Reconciliation queue, auto-match trigger, manual pairing, confirm, reject, and unpair endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Body, Depends, Query, Request

from app.core.time_utils import now_iso
from app.db.database import Database, get_db
from app.models.schemas import (
    DeleteResponse,
    ReconciliationConfirmRequest,
    ReconciliationListResponse,
    ReconciliationPairRequest,
    ReconciliationRunResponse,
    ReconciliationSingleResponse,
)
from app.services.analytics_service import validate_date_range
from app.services.reconciler import (
    confirm_reconciliation,
    delete_reconciliation,
    list_reconciliations,
    manual_pair,
    reject_reconciliation,
    run_reconciliation,
)
from app.services.sheets_sync import get_hub

router = APIRouter(prefix="/api/reconciliations", tags=["reconciliations"])


def _broadcast_recon_update(request: Request, db: Database) -> None:
    try:
        hub = get_hub(request.app)
        summary = list_reconciliations(db).summary
        hub.publish(
            "reconciliation_updated",
            {
                "suggested": summary.suggested,
                "matched": summary.matched,
                "discrepancy": summary.discrepancy,
                "updatedAt": now_iso(),
            },
        )
    except Exception:
        pass


@router.get("", response_model=ReconciliationListResponse)
def get_reconciliations(
    status: str | None = Query(default=None),
    start_date: str | None = Query(default=None, alias="startDate"),
    end_date: str | None = Query(default=None, alias="endDate"),
    search: str | None = Query(default=None),
    db: Database = Depends(get_db),
) -> ReconciliationListResponse:
    s_date, e_date = validate_date_range(start_date, end_date)
    return list_reconciliations(
        db,
        status=status,
        start_date=s_date,
        end_date=e_date,
        search=(search or "").strip() or None,
    )


@router.post("/run", response_model=ReconciliationRunResponse)
def post_reconciliations_run(
    request: Request,
    db: Database = Depends(get_db),
) -> ReconciliationRunResponse:
    res = run_reconciliation(db)
    _broadcast_recon_update(request, db)
    return res


@router.post("/pair", response_model=ReconciliationSingleResponse)
def post_reconciliation_pair(
    request: Request,
    payload: ReconciliationPairRequest,
    db: Database = Depends(get_db),
) -> ReconciliationSingleResponse:
    recon = manual_pair(db, payload.expense_id, payload.email_id, payload.user_note)
    _broadcast_recon_update(request, db)
    return ReconciliationSingleResponse(reconciliation=recon)


@router.post("/{recon_id}/confirm", response_model=ReconciliationSingleResponse)
def post_reconciliation_confirm(
    request: Request,
    recon_id: int,
    payload: ReconciliationConfirmRequest | None = Body(default=None),
    db: Database = Depends(get_db),
) -> ReconciliationSingleResponse:
    note = payload.user_note if payload is not None else None
    recon = confirm_reconciliation(db, recon_id, user_note=note)
    _broadcast_recon_update(request, db)
    return ReconciliationSingleResponse(reconciliation=recon)


@router.post("/{recon_id}/reject", response_model=ReconciliationSingleResponse)
def post_reconciliation_reject(
    request: Request,
    recon_id: int,
    db: Database = Depends(get_db),
) -> ReconciliationSingleResponse:
    recon = reject_reconciliation(db, recon_id)
    _broadcast_recon_update(request, db)
    return ReconciliationSingleResponse(reconciliation=recon)


@router.delete("/{recon_id}", response_model=DeleteResponse)
def delete_reconciliation_link(
    request: Request,
    recon_id: int,
    db: Database = Depends(get_db),
) -> DeleteResponse:
    delete_reconciliation(db, recon_id)
    _broadcast_recon_update(request, db)
    return DeleteResponse(deleted=True)
