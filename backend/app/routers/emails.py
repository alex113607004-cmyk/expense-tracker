"""Email records listing, detail, import (files & paste), inline edit, and delete endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, File, Query, Request, UploadFile

from app.core.errors import AppError
from app.core.time_utils import now_iso
from app.db.database import Database, get_db
from app.models.schemas import (
    DeleteResponse,
    EmailDetailResponse,
    EmailImportFilesResponse,
    EmailLinkItem,
    EmailListResponse,
    EmailPasteRequest,
    EmailPasteResponse,
    EmailPatchRequest,
    EmailPatchResponse,
)
from app.services.analytics_service import get_expense_row, validate_date_range
from app.services.email_ingest import ingest_files, ingest_paste
from app.services.email_parser import load_alias_map, resolve_merchant_canonical
from app.services.reconciler import (
    email_row_to_dto,
    list_reconciliations,
    recon_row_to_dto,
    run_reconciliation,
)
from app.services.sheets_sync import get_hub

router = APIRouter(prefix="/api/emails", tags=["emails"])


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


@router.get("", response_model=EmailListResponse)
def list_emails(
    doc_type: str | None = Query(default=None, alias="docType"),
    status: str | None = Query(default=None),
    search: str | None = Query(default=None),
    start_date: str | None = Query(default=None, alias="startDate"),
    end_date: str | None = Query(default=None, alias="endDate"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=500, alias="pageSize"),
    db: Database = Depends(get_db),
) -> EmailListResponse:
    s_date, e_date = validate_date_range(start_date, end_date)
    where: list[str] = ["1=1"]
    params: list[Any] = []

    if doc_type and doc_type != "all":
        where.append("doc_type = ?")
        params.append(doc_type)
    if s_date:
        where.append("(tx_date IS NOT NULL AND tx_date >= ?)")
        params.append(s_date)
    if e_date:
        where.append("(tx_date IS NOT NULL AND tx_date <= ?)")
        params.append(e_date)
    if search and search.strip():
        like = f"%{search.strip()}%"
        where.append("(subject LIKE ? OR sender LIKE ? OR merchant_raw LIKE ? OR merchant_norm LIKE ? OR invoice_number LIKE ? OR bank_name LIKE ?)")
        params.extend([like, like, like, like, like, like])

    rows = db.fetch_all(
        f"SELECT * FROM email_records WHERE {' AND '.join(where)} ORDER BY COALESCE(tx_date, created_at) DESC, id DESC",
        params,
    )
    dtos = [email_row_to_dto(db, r) for r in rows]
    if status and status != "all":
        dtos = [d for d in dtos if d.reconciliation_status == status]

    total = len(dtos)
    start = (page - 1) * page_size
    page_items = dtos[start : start + page_size]
    return EmailListResponse(items=page_items, total=total, page=page, page_size=page_size)


@router.post("/import/files", response_model=EmailImportFilesResponse)
async def import_email_files(
    request: Request,
    files: list[UploadFile] = File(...),
    db: Database = Depends(get_db),
) -> EmailImportFilesResponse:
    loaded: list[tuple[str, bytes]] = []
    for f in files:
        content = await f.read()
        loaded.append((f.filename or "upload.txt", content))
    res = ingest_files(db, loaded)
    if res.imported > 0:
        _broadcast_recon_update(request, db)
    return res


@router.post("/import/paste", response_model=EmailPasteResponse)
def import_email_paste(
    request: Request,
    payload: EmailPasteRequest,
    db: Database = Depends(get_db),
) -> EmailPasteResponse:
    res = ingest_paste(
        db,
        content=payload.content,
        subject=payload.subject,
        sender=payload.sender,
        received_at=payload.received_at,
        dry_run=payload.dry_run,
    )
    if not payload.dry_run and res.saved_email is not None:
        _broadcast_recon_update(request, db)
    return res


@router.get("/{email_id}", response_model=EmailDetailResponse)
def get_email_detail(
    email_id: int,
    db: Database = Depends(get_db),
) -> EmailDetailResponse:
    row = db.fetch_one("SELECT * FROM email_records WHERE id = ?", (email_id,))
    if row is None:
        raise AppError(status_code=404, code="EMAIL_NOT_FOUND", message="找不到指定的憑證郵件")

    link_rows = db.fetch_all(
        "SELECT * FROM reconciliations WHERE email_id = ? ORDER BY updated_at DESC",
        (email_id,),
    )
    links: list[EmailLinkItem] = []
    for lr in link_rows:
        exp_dto = get_expense_row(db, int(lr["expense_id"]))
        if exp_dto is not None:
            links.append(EmailLinkItem(reconciliation=recon_row_to_dto(lr), expense=exp_dto))

    return EmailDetailResponse(
        email=email_row_to_dto(db, row),
        raw_text=str(row["raw_text"] or ""),
        raw_html=str(row["raw_html"] or ""),
        links=links,
    )


@router.patch("/{email_id}", response_model=EmailPatchResponse)
def patch_email(
    request: Request,
    email_id: int,
    payload: EmailPatchRequest,
    db: Database = Depends(get_db),
) -> EmailPatchResponse:
    existing = db.fetch_one("SELECT * FROM email_records WHERE id = ?", (email_id,))
    if existing is None:
        raise AppError(status_code=404, code="EMAIL_NOT_FOUND", message="找不到指定的憑證郵件")

    updates: dict[str, Any] = {"updated_at": now_iso(), "manually_edited": 1}
    fields_set = payload.model_fields_set

    if "tx_date" in fields_set:
        if payload.tx_date is not None:
            validate_date_range(payload.tx_date, payload.tx_date)
        updates["tx_date"] = payload.tx_date
    if "amount" in fields_set:
        updates["amount"] = payload.amount
    if "currency" in fields_set and payload.currency is not None:
        updates["currency"] = payload.currency.upper()
    if "merchant_raw" in fields_set and payload.merchant_raw is not None:
        alias_map = load_alias_map(db)
        updates["merchant_raw"] = payload.merchant_raw.strip()
        updates["merchant_norm"] = resolve_merchant_canonical(payload.merchant_raw.strip(), alias_map)
    if "doc_type" in fields_set and payload.doc_type is not None:
        updates["doc_type"] = payload.doc_type
    if "invoice_number" in fields_set:
        updates["invoice_number"] = payload.invoice_number
    if "seller_tax_id" in fields_set:
        updates["seller_tax_id"] = payload.seller_tax_id
    if "bank_name" in fields_set:
        updates["bank_name"] = payload.bank_name
    if "card_last4" in fields_set:
        updates["card_last4"] = payload.card_last4
    if "payment_hint" in fields_set:
        updates["payment_hint"] = payload.payment_hint
    if "order_id" in fields_set:
        updates["order_id"] = payload.order_id
    if "is_ignored" in fields_set and payload.is_ignored is not None:
        updates["is_ignored"] = 1 if payload.is_ignored else 0

    set_clause = ", ".join(f"{k} = ?" for k in updates)
    params = list(updates.values()) + [email_id]
    with db.transaction() as conn:
        conn.execute(f"UPDATE email_records SET {set_clause} WHERE id = ?", params)
        if updates.get("is_ignored") == 1:
            conn.execute(
                "DELETE FROM reconciliations WHERE email_id = ? AND status IN ('suggested', 'discrepancy')",
                (email_id,),
            )

    recomputed = 0
    if updates.get("is_ignored") != 1:
        res = run_reconciliation(db, email_ids=[email_id])
        recomputed = res.suggested + res.discrepancies

    row = db.fetch_one("SELECT * FROM email_records WHERE id = ?", (email_id,))
    assert row is not None
    _broadcast_recon_update(request, db)
    return EmailPatchResponse(email=email_row_to_dto(db, row), recomputed_suggestions=recomputed)


@router.delete("/{email_id}", response_model=DeleteResponse)
def delete_email(
    request: Request,
    email_id: int,
    db: Database = Depends(get_db),
) -> DeleteResponse:
    existing = db.fetch_one("SELECT id FROM email_records WHERE id = ?", (email_id,))
    if existing is None:
        raise AppError(status_code=404, code="EMAIL_NOT_FOUND", message="找不到指定的憑證郵件")
    with db.transaction() as conn:
        conn.execute("DELETE FROM email_records WHERE id = ?", (email_id,))
    _broadcast_recon_update(request, db)
    return DeleteResponse(deleted=True)
