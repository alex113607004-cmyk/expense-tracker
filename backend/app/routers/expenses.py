"""Expense ledger, detail, CSV export, and exemption endpoints."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Response

from app.db.database import Database, get_db
from app.models.schemas import (
    BatchExemptResponse,
    ExpenseBatchExemptRequest,
    ExpenseDetailResponse,
    ExpenseExemptRequest,
    ExpenseListResponse,
    ExpenseSingleResponse,
    ExpenseSortBy,
    SortDir,
)
from app.services.analytics_service import (
    ExpenseFilters,
    batch_exempt,
    export_csv,
    get_expense_detail,
    list_expenses,
    set_exempt,
    split_multi,
    validate_date_range,
)

router = APIRouter(prefix="/api/expenses", tags=["expenses"])


def _build_filters(
    start_date: str | None,
    end_date: str | None,
    categories: list[str] | None,
    payment_methods: list[str] | None,
    reconciliation_states: list[str] | None,
    search: str | None,
) -> ExpenseFilters:
    s_date, e_date = validate_date_range(start_date, end_date)
    return ExpenseFilters(
        start_date=s_date,
        end_date=e_date,
        categories=split_multi(categories),
        payment_methods=split_multi(payment_methods),
        reconciliation_states=split_multi(reconciliation_states),
        search=(search or "").strip(),
    )


@router.get("", response_model=ExpenseListResponse)
def get_expenses(
    start_date: str | None = Query(default=None, alias="startDate"),
    end_date: str | None = Query(default=None, alias="endDate"),
    categories: list[str] | None = Query(default=None),
    payment_methods: list[str] | None = Query(default=None, alias="paymentMethods"),
    reconciliation_states: list[str] | None = Query(default=None, alias="reconciliationStates"),
    search: str | None = Query(default=None),
    sort_by: ExpenseSortBy = Query(default="expenseDate", alias="sortBy"),
    sort_dir: SortDir = Query(default="desc", alias="sortDir"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=500, alias="pageSize"),
    db: Database = Depends(get_db),
) -> ExpenseListResponse:
    filters = _build_filters(
        start_date, end_date, categories, payment_methods, reconciliation_states, search
    )
    return list_expenses(db, filters, sort_by=sort_by, sort_dir=sort_dir, page=page, page_size=page_size)


@router.get("/export.csv")
def export_expenses_csv(
    start_date: str | None = Query(default=None, alias="startDate"),
    end_date: str | None = Query(default=None, alias="endDate"),
    categories: list[str] | None = Query(default=None),
    payment_methods: list[str] | None = Query(default=None, alias="paymentMethods"),
    reconciliation_states: list[str] | None = Query(default=None, alias="reconciliationStates"),
    search: str | None = Query(default=None),
    sort_by: ExpenseSortBy = Query(default="expenseDate", alias="sortBy"),
    sort_dir: SortDir = Query(default="desc", alias="sortDir"),
    db: Database = Depends(get_db),
) -> Response:
    filters = _build_filters(
        start_date, end_date, categories, payment_methods, reconciliation_states, search
    )
    csv_text = export_csv(db, filters, sort_by=sort_by, sort_dir=sort_dir)
    return Response(
        content=csv_text.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": 'attachment; filename="expenses.csv"',
        },
    )


@router.post("/batch-exempt", response_model=BatchExemptResponse)
def post_batch_exempt(
    payload: ExpenseBatchExemptRequest,
    db: Database = Depends(get_db),
) -> BatchExemptResponse:
    updated = batch_exempt(db, payload.expense_ids, payload.reason)
    return BatchExemptResponse(updated_count=updated)


@router.get("/{expense_id}", response_model=ExpenseDetailResponse)
def get_expense(
    expense_id: int,
    db: Database = Depends(get_db),
) -> ExpenseDetailResponse:
    return get_expense_detail(db, expense_id)


@router.patch("/{expense_id}/exempt", response_model=ExpenseSingleResponse)
def patch_expense_exempt(
    expense_id: int,
    payload: ExpenseExemptRequest,
    db: Database = Depends(get_db),
) -> ExpenseSingleResponse:
    expense = set_exempt(db, expense_id, payload.is_exempt, payload.reason)
    return ExpenseSingleResponse(expense=expense)
