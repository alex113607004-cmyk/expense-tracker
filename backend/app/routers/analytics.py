"""Filtered expense analytics summary endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query

from app.db.database import Database, get_db
from app.models.schemas import AnalyticsSummaryResponse, Granularity
from app.services.analytics_service import (
    ExpenseFilters,
    get_summary,
    split_multi,
    validate_date_range,
)

router = APIRouter(prefix="/api/analytics", tags=["analytics"])


@router.get("/summary", response_model=AnalyticsSummaryResponse)
def analytics_summary(
    start_date: str | None = Query(default=None, alias="startDate"),
    end_date: str | None = Query(default=None, alias="endDate"),
    categories: list[str] | None = Query(default=None),
    payment_methods: list[str] | None = Query(default=None, alias="paymentMethods"),
    reconciliation_states: list[str] | None = Query(default=None, alias="reconciliationStates"),
    search: str | None = Query(default=None),
    granularity: Granularity = Query(default="day"),
    db: Database = Depends(get_db),
) -> AnalyticsSummaryResponse:
    s_date, e_date = validate_date_range(start_date, end_date)
    filters = ExpenseFilters(
        start_date=s_date,
        end_date=e_date,
        categories=split_multi(categories),
        payment_methods=split_multi(payment_methods),
        reconciliation_states=split_multi(reconciliation_states),
        search=(search or "").strip(),
    )
    return get_summary(db, filters, granularity=granularity)
