"""Analytics, expense listing/export and exemption logic (F11).

Reconciliation state keys (``ExpenseDTO.reconciliation_state`` / ``reconciliationStates`` filter):

``unmatched | suggested | matched | discrepancy | exempt``

Derivation (computed in SQL, see :data:`STATE_SQL`):

* ``expenses.is_exempt = 1``                      -> ``exempt``
* else any non-rejected ``reconciliations`` row:
  ``matched`` > ``discrepancy`` > ``suggested`` (priority order)
* else                                            -> ``unmatched``

Soft-deleted expenses (``is_deleted = 1``) are never included. Week/month bucketing uses the
``expense_date`` calendar date, which is already an Asia/Taipei date (see ``time_utils``).
"""

from __future__ import annotations

import csv
import io
import json
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any

from app.core.errors import AppError
from app.core.time_utils import TAIPEI_TZ, now_iso, now_taipei, validate_date_range
from app.db.database import Database
from app.models.schemas import (
    AnalyticsFacets,
    AnalyticsKpis,
    AnalyticsSummaryResponse,
    BreakdownItem,
    EmailRecordDTO,
    ExpenseCandidateItem,
    ExpenseDetailResponse,
    ExpenseDTO,
    ExpenseLinkItem,
    ExpenseListResponse,
    LinkedEmailSummary,
    MaxExpenseSummary,
    ReconciliationDTO,
    ScoreBreakdown,
    StatusCounts,
    TimeSeriesPoint,
)

VALID_STATES: tuple[str, ...] = ("unmatched", "suggested", "matched", "discrepancy", "exempt")
STATE_LABELS_ZH: dict[str, str] = {
    "unmatched": "未核對",
    "suggested": "待確認",
    "matched": "已核對",
    "discrepancy": "有差異",
    "exempt": "免核對",
}
CSV_HEADER: tuple[str, ...] = (
    "支出日期",
    "支出類型",
    "品項",
    "金額(元)",
    "支付方式",
    "備註說明",
    "核對狀態",
    "表單提交時間",
)

STATE_SQL = """(CASE
    WHEN e.is_exempt = 1 THEN 'exempt'
    WHEN EXISTS (SELECT 1 FROM reconciliations r WHERE r.expense_id = e.id AND r.status = 'matched')
        THEN 'matched'
    WHEN EXISTS (SELECT 1 FROM reconciliations r WHERE r.expense_id = e.id AND r.status = 'discrepancy')
        THEN 'discrepancy'
    WHEN EXISTS (SELECT 1 FROM reconciliations r WHERE r.expense_id = e.id AND r.status = 'suggested')
        THEN 'suggested'
    ELSE 'unmatched' END)"""

SORT_COLUMNS: dict[str, str] = {
    "expenseDate": "e.expense_date",
    "amount": "e.amount",
    "category": "e.category",
    "paymentMethod": "e.payment_method",
    "reconciliationState": "reconciliation_state",
}

_EXPENSE_SELECT = f"""SELECT e.*, {STATE_SQL} AS reconciliation_state FROM expenses e"""


# ---------------------------------------------------------------------------
# Filters
# ---------------------------------------------------------------------------
def split_multi(values: Sequence[str] | None) -> list[str]:
    """Flatten repeatable and comma-separated query values, dropping blanks and duplicates."""
    out: list[str] = []
    for raw in values or []:
        for part in raw.split(","):
            item = part.strip()
            if item and item not in out:
                out.append(item)
    return out


@dataclass(frozen=True)
class ExpenseFilters:
    """Normalised filter set shared by summary, list and export."""

    start_date: str | None = None
    end_date: str | None = None
    categories: list[str] = field(default_factory=list)
    payment_methods: list[str] = field(default_factory=list)
    reconciliation_states: list[str] = field(default_factory=list)
    search: str = ""

    @classmethod
    def build(
        cls,
        start_date: str | None,
        end_date: str | None,
        categories: Sequence[str] | None,
        payment_methods: Sequence[str] | None,
        reconciliation_states: Sequence[str] | None,
        search: str | None,
    ) -> ExpenseFilters:
        start, end = validate_date_range(start_date, end_date)
        states = split_multi(reconciliation_states)
        bad = [s for s in states if s not in VALID_STATES]
        if bad:
            raise AppError(
                422,
                "VALIDATION_ERROR",
                "輸入資料格式有誤，請檢查欄位內容",
                details={"field": "reconciliationStates", "invalid": bad},
            )
        return cls(
            start_date=start,
            end_date=end,
            categories=split_multi(categories),
            payment_methods=split_multi(payment_methods),
            reconciliation_states=states,
            search=(search or "").strip(),
        )

    def with_dates(self, start: str | None, end: str | None) -> ExpenseFilters:
        return ExpenseFilters(
            start, end, self.categories, self.payment_methods, self.reconciliation_states, self.search
        )


def _escape_like(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _where(f: ExpenseFilters) -> tuple[str, list[Any]]:
    clauses = ["e.is_deleted = 0"]
    params: list[Any] = []
    if f.start_date:
        clauses.append("e.expense_date >= ?")
        params.append(f.start_date)
    if f.end_date:
        clauses.append("e.expense_date <= ?")
        params.append(f.end_date)
    if f.categories:
        clauses.append(f"e.category IN ({','.join('?' * len(f.categories))})")
        params.extend(f.categories)
    if f.payment_methods:
        clauses.append(f"e.payment_method IN ({','.join('?' * len(f.payment_methods))})")
        params.extend(f.payment_methods)
    if f.reconciliation_states:
        clauses.append(f"{STATE_SQL} IN ({','.join('?' * len(f.reconciliation_states))})")
        params.extend(f.reconciliation_states)
    if f.search:
        like = f"%{_escape_like(f.search)}%"
        clauses.append(
            "(e.item LIKE ? ESCAPE '\\' OR e.note LIKE ? ESCAPE '\\' OR e.category LIKE ? ESCAPE '\\'"
            " OR e.payment_method LIKE ? ESCAPE '\\' OR CAST(e.amount AS TEXT) LIKE ? ESCAPE '\\')"
        )
        params.extend([like] * 5)
    return " AND ".join(clauses), params


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _num(value: float) -> float:
    return round(float(value), 2)


def _percentages(amounts: list[float]) -> list[float]:
    """Percent shares (2 dp) via largest remainder so they sum to exactly 100.00."""
    total = sum(amounts)
    if total <= 0 or not amounts:
        return [0.0] * len(amounts)
    raw = [a / total * 10000 for a in amounts]
    floors = [int(r) for r in raw]
    remaining = 10000 - sum(floors)
    order = sorted(range(len(raw)), key=lambda i: raw[i] - floors[i], reverse=True)
    for i in order[: max(remaining, 0)]:
        floors[i] += 1
    return [v / 100 for v in floors]


def _bucket(expense_date: str, granularity: str) -> str:
    if granularity == "month":
        return expense_date[:7]
    if granularity == "week":
        d = date.fromisoformat(expense_date)
        return (d - timedelta(days=d.weekday())).isoformat()
    return expense_date


def _breakdown(rows: list[tuple[str, float, int]]) -> list[BreakdownItem]:
    rows = sorted(rows, key=lambda r: (-r[1], r[0]))
    pcts = _percentages([r[1] for r in rows])
    return [
        BreakdownItem(label=label, amount=_num(amount), percentage=pct, count=count)
        for (label, amount, count), pct in zip(rows, pcts, strict=True)
    ]


def _in_last_24h(ts: str | None) -> bool:
    if not ts:
        return False
    try:
        dt = datetime.fromisoformat(ts)
    except ValueError:
        return False
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TAIPEI_TZ)
    return now_taipei() - dt <= timedelta(hours=24)


# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------
def _total(db: Database, f: ExpenseFilters) -> float:
    where, params = _where(f)
    row = db.fetch_one(f"SELECT COALESCE(SUM(e.amount), 0) AS t FROM expenses e WHERE {where}", params)
    return float(row["t"]) if row else 0.0


def get_summary(db: Database, f: ExpenseFilters, granularity: str = "day") -> AnalyticsSummaryResponse:
    where, params = _where(f)
    rows = db.fetch_all(
        f"SELECT e.id, e.item, e.amount, e.expense_date, e.category, e.payment_method,"
        f" {STATE_SQL} AS state FROM expenses e WHERE {where}",
        params,
    )

    total = sum(float(r["amount"]) for r in rows)
    count = len(rows)

    cat: dict[str, list[float]] = defaultdict(lambda: [0.0, 0])
    pay: dict[str, list[float]] = defaultdict(lambda: [0.0, 0])
    series: dict[str, dict[str, Any]] = {}
    state_counts = {s: 0 for s in VALID_STATES}
    max_row = None
    for r in rows:
        amt = float(r["amount"])
        cat[r["category"]][0] += amt
        cat[r["category"]][1] += 1
        pay[r["payment_method"]][0] += amt
        pay[r["payment_method"]][1] += 1
        key = _bucket(r["expense_date"], granularity)
        b = series.setdefault(key, {"total": 0.0, "count": 0, "cat": defaultdict(float), "pay": defaultdict(float)})
        b["total"] += amt
        b["count"] += 1
        b["cat"][r["category"]] += amt
        b["pay"][r["payment_method"]] += amt
        state_counts[r["state"]] += 1
        if max_row is None or amt > float(max_row["amount"]):
            max_row = r

    all_row = db.fetch_one("SELECT COALESCE(SUM(amount), 0) AS t FROM expenses WHERE is_deleted = 0")
    all_total = float(all_row["t"]) if all_row else 0.0
    facets_row = db.fetch_one(
        "SELECT MIN(expense_date) AS mn, MAX(expense_date) AS mx FROM expenses WHERE is_deleted = 0"
    )
    min_date = facets_row["mn"] if facets_row else None
    max_date = facets_row["mx"] if facets_row else None

    prev_total: float | None = None
    change_pct: float | None = None
    if f.start_date:
        start = date.fromisoformat(f.start_date)
        end_str = f.end_date or max_date
        if end_str and end_str >= f.start_date:
            span = (date.fromisoformat(end_str) - start).days + 1
            prev_end = start - timedelta(days=1)
            prev_start = prev_end - timedelta(days=span - 1)
            prev_total = _num(_total(db, f.with_dates(prev_start.isoformat(), prev_end.isoformat())))
            if prev_total > 0:
                change_pct = round((total - prev_total) / prev_total * 100, 2)

    non_exempt = count - state_counts["exempt"]
    rate = round(state_counts["matched"] / non_exempt * 100, 2) if non_exempt > 0 else 0.0
    unmatched_emails = db.fetch_one(
        "SELECT COUNT(*) AS c FROM email_records m WHERE m.is_ignored = 0 AND NOT EXISTS ("
        "SELECT 1 FROM reconciliations r WHERE r.email_id = m.id AND r.status != 'rejected')"
    )

    kpis = AnalyticsKpis(
        filtered_total=_num(total),
        all_time_total=_num(all_total),
        share_of_all_time_pct=round(total / all_total * 100, 2) if all_total > 0 else 0.0,
        count=count,
        average_amount=_num(total / count) if count else 0.0,
        max_expense=(
            MaxExpenseSummary(
                id=max_row["id"],
                item=max_row["item"],
                amount=float(max_row["amount"]),
                expense_date=max_row["expense_date"],
            )
            if max_row is not None
            else None
        ),
        previous_period_total=prev_total,
        period_change_pct=change_pct,
        reconciliation_rate_pct=rate,
        status_counts=StatusCounts(**state_counts, unmatched_emails=int(unmatched_emails["c"])),
    )

    time_series = [
        TimeSeriesPoint(
            bucket=k,
            total=_num(v["total"]),
            count=v["count"],
            by_category={c: _num(a) for c, a in v["cat"].items()},
            by_payment_method={p: _num(a) for p, a in v["pay"].items()},
        )
        for k, v in sorted(series.items())
    ]

    cats = [r["category"] for r in db.fetch_all(
        "SELECT DISTINCT category FROM expenses WHERE is_deleted = 0 ORDER BY category")]
    pays = [r["payment_method"] for r in db.fetch_all(
        "SELECT DISTINCT payment_method FROM expenses WHERE is_deleted = 0 ORDER BY payment_method")]

    return AnalyticsSummaryResponse(
        kpis=kpis,
        by_category=_breakdown([(k, v[0], int(v[1])) for k, v in cat.items()]),
        by_payment_method=_breakdown([(k, v[0], int(v[1])) for k, v in pay.items()]),
        time_series=time_series,
        facets=AnalyticsFacets(
            all_categories=cats, all_payment_methods=pays, min_date=min_date, max_date=max_date
        ),
    )


# ---------------------------------------------------------------------------
# Expense listing / DTOs
# ---------------------------------------------------------------------------
def _order_by(sort_by: str, sort_dir: str) -> str:
    col = SORT_COLUMNS.get(sort_by)
    if col is None:
        raise AppError(422, "VALIDATION_ERROR", "輸入資料格式有誤，請檢查欄位內容", {"field": "sortBy"})
    direction = "ASC" if sort_dir == "asc" else "DESC"
    secondary = "" if sort_by == "expenseDate" else f", e.expense_date {direction}"
    return f"{col} {direction}{secondary}, e.id {direction}"


def _links_for(db: Database, expense_ids: list[int]) -> dict[int, list[LinkedEmailSummary]]:
    out: dict[int, list[LinkedEmailSummary]] = defaultdict(list)
    if not expense_ids:
        return out
    rows = db.fetch_all(
        f"""SELECT r.id AS reconciliation_id, r.expense_id, r.email_id, r.status, r.match_source, r.score,
                   r.discrepancy_reason, m.doc_type, m.merchant_raw, m.merchant_norm, m.amount,
                   m.tx_date, m.invoice_number, m.bank_name, m.card_last4
            FROM reconciliations r JOIN email_records m ON m.id = r.email_id
            WHERE r.status != 'rejected' AND r.expense_id IN ({','.join('?' * len(expense_ids))})
            ORDER BY r.id""",
        expense_ids,
    )
    for r in rows:
        d = dict(r)
        eid = d.pop("expense_id")
        d["score"] = d["score"] or 0.0
        d["merchant_raw"] = d["merchant_raw"] or ""
        d["merchant_norm"] = d["merchant_norm"] or ""
        out[eid].append(LinkedEmailSummary.model_validate(d))
    return out


def _to_dtos(db: Database, rows: list[Any]) -> list[ExpenseDTO]:
    links = _links_for(db, [r["id"] for r in rows])
    items: list[ExpenseDTO] = []
    for r in rows:
        items.append(
            ExpenseDTO(
                id=r["id"],
                source_key=r["source_key"],
                sheet_row_number=r["sheet_row_number"],
                submitted_at=r["submitted_at"],
                expense_date=r["expense_date"],
                category=r["category"],
                item=r["item"],
                amount=float(r["amount"]),
                currency=r["currency"] or "TWD",
                payment_method=r["payment_method"] or "未填寫",
                note=r["note"] or "",
                is_exempt=bool(r["is_exempt"]),
                exempt_reason=r["exempt_reason"],
                needs_review=bool(r["needs_review"]),
                reconciliation_state=r["reconciliation_state"],
                linked_emails=links.get(r["id"], []),
                is_newly_synced=_in_last_24h(r["first_synced_at"]),
                first_synced_at=r["first_synced_at"],
                last_synced_at=r["last_synced_at"],
            )
        )
    return items


def list_expenses(
    db: Database, f: ExpenseFilters, sort_by: str, sort_dir: str, page: int, page_size: int
) -> ExpenseListResponse:
    where, params = _where(f)
    total_row = db.fetch_one(f"SELECT COUNT(*) AS c FROM expenses e WHERE {where}", params)
    rows = db.fetch_all(
        f"{_EXPENSE_SELECT} WHERE {where} ORDER BY {_order_by(sort_by, sort_dir)} LIMIT ? OFFSET ?",
        [*params, page_size, (page - 1) * page_size],
    )
    return ExpenseListResponse(
        items=_to_dtos(db, rows), total=int(total_row["c"]), page=page, page_size=page_size
    )


def _fmt_amount(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else f"{value:.2f}".rstrip("0").rstrip(".")


def export_csv(db: Database, f: ExpenseFilters, sort_by: str, sort_dir: str) -> str:
    """Return the CSV text (with leading UTF-8 BOM character) for all filtered expenses."""
    where, params = _where(f)
    rows = db.fetch_all(
        f"{_EXPENSE_SELECT} WHERE {where} ORDER BY {_order_by(sort_by, sort_dir)}", params
    )
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(CSV_HEADER)
    for r in rows:
        writer.writerow(
            [
                r["expense_date"],
                r["category"],
                r["item"],
                _fmt_amount(float(r["amount"])),
                r["payment_method"],
                r["note"] or "",
                STATE_LABELS_ZH[r["reconciliation_state"]],
                r["submitted_at"] or "",
            ]
        )
    return "\ufeff" + buf.getvalue()


# ---------------------------------------------------------------------------
# Detail
# ---------------------------------------------------------------------------
def _email_dto(db: Database, row: Any) -> EmailRecordDTO:
    if row["is_ignored"]:
        status = "ignored"
    else:
        link = db.fetch_all(
            "SELECT status FROM reconciliations WHERE email_id = ? AND status != 'rejected'", (row["id"],)
        )
        statuses = {r["status"] for r in link}
        status = next((s for s in ("matched", "discrepancy", "suggested") if s in statuses), "unmatched")
    return EmailRecordDTO(
        id=row["id"],
        ingest_source=row["ingest_source"],
        source_filename=row["source_filename"],
        message_id=row["message_id"],
        sender=row["sender"] or "",
        subject=row["subject"] or "",
        received_at=row["received_at"],
        doc_type=row["doc_type"] or "unknown",
        tx_date=row["tx_date"],
        amount=row["amount"],
        currency=row["currency"] or "TWD",
        original_amount=row["original_amount"],
        original_currency=row["original_currency"],
        merchant_raw=row["merchant_raw"] or "",
        merchant_norm=row["merchant_norm"] or "",
        invoice_number=row["invoice_number"],
        seller_tax_id=row["seller_tax_id"],
        bank_name=row["bank_name"],
        card_last4=row["card_last4"],
        payment_hint=row["payment_hint"],
        order_id=row["order_id"],
        parse_confidence=row["parse_confidence"] or 0.0,
        is_ignored=bool(row["is_ignored"]),
        manually_edited=bool(row["manually_edited"]),
        reconciliation_status=status,
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


def _candidate_score(expense: Any, email: Any) -> ExpenseCandidateItem | None:
    """Lightweight advisory score (amount 60 / date 25 / merchant 15 -> 0..1) for manual pairing."""
    if email["amount"] is None:
        return None
    amount_delta = round(float(email["amount"]) - float(expense["amount"]), 2)
    tolerance = max(50.0, abs(float(expense["amount"])) * 0.05)
    date_delta: int | None = None
    if email["tx_date"]:
        try:
            date_delta = (
                date.fromisoformat(email["tx_date"]) - date.fromisoformat(expense["expense_date"])
            ).days
        except ValueError:
            date_delta = None
    if abs(amount_delta) > tolerance and (date_delta is None or abs(date_delta) > 3):
        return None
    amount_score = 0.6 if amount_delta == 0 else max(0.0, 0.6 * (1 - abs(amount_delta) / tolerance))
    date_score = 0.0 if date_delta is None else max(0.0, 0.25 * (1 - abs(date_delta) / 4))
    haystack = f"{expense['item']} {expense['note'] or ''}".lower()
    merchants = [m for m in (email["merchant_norm"], email["merchant_raw"]) if m]
    merchant_score = 0.15 if any(m.lower() in haystack for m in merchants) else 0.0
    score = round(amount_score + date_score + merchant_score, 4)
    if score < 0.3:
        return None
    reason = None
    if amount_delta != 0:
        reason = f"金額差異 {_fmt_amount(abs(amount_delta))} 元"
    return ExpenseCandidateItem(
        email=EmailRecordDTO(id=0, ingest_source="paste"),  # replaced by caller
        score=score,
        score_breakdown=ScoreBreakdown(
            amount_score=round(amount_score, 4),
            date_score=round(date_score, 4),
            merchant_score=merchant_score,
        ),
        amount_delta=amount_delta,
        date_delta_days=date_delta,
        discrepancy_reason=reason,
    )


def get_expense_row(db: Database, expense_id: int) -> Any:
    row = db.fetch_one(f"{_EXPENSE_SELECT} WHERE e.id = ? AND e.is_deleted = 0", (expense_id,))
    if row is None:
        raise AppError(404, "EXPENSE_NOT_FOUND", "找不到指定的支出紀錄", {"expenseId": expense_id})
    return row


def get_expense_detail(db: Database, expense_id: int) -> ExpenseDetailResponse:
    row = get_expense_row(db, expense_id)
    dto = _to_dtos(db, [row])[0]

    link_rows = db.fetch_all(
        "SELECT r.*, m.id AS m_id FROM reconciliations r JOIN email_records m ON m.id = r.email_id"
        " WHERE r.expense_id = ? ORDER BY r.id",
        (expense_id,),
    )
    links: list[ExpenseLinkItem] = []
    linked_ids: set[int] = set()
    for lr in link_rows:
        linked_ids.add(lr["email_id"])
        email = db.fetch_one("SELECT * FROM email_records WHERE id = ?", (lr["email_id"],))
        rec = dict(lr)
        rec.pop("m_id", None)
        rec["score_breakdown"] = rec.get("score_breakdown") or {}
        rec["match_source"] = rec.get("match_source") or "auto"
        links.append(
            ExpenseLinkItem(
                reconciliation=ReconciliationDTO.model_validate(rec),
                email=_email_dto(db, email),
            )
        )

    candidates: list[ExpenseCandidateItem] = []
    for em in db.fetch_all("SELECT * FROM email_records WHERE is_ignored = 0 AND amount IS NOT NULL"):
        if em["id"] in linked_ids:
            continue
        cand = _candidate_score(row, em)
        if cand is not None:
            cand.email = _email_dto(db, em)
            candidates.append(cand)
    candidates.sort(key=lambda c: (-c.score, c.email.id))
    return ExpenseDetailResponse(expense=dto, links=links, candidates=candidates[:10])


# ---------------------------------------------------------------------------
# Exemption
# ---------------------------------------------------------------------------
def set_exempt(db: Database, expense_id: int, is_exempt: bool, reason: str | None) -> ExpenseDTO:
    get_expense_row(db, expense_id)
    with db.transaction() as conn:
        conn.execute(
            "UPDATE expenses SET is_exempt = ?, exempt_reason = ? WHERE id = ? AND is_deleted = 0",
            (1 if is_exempt else 0, (reason or None) if is_exempt else None, expense_id),
        )
    return _to_dtos(db, [get_expense_row(db, expense_id)])[0]


def batch_exempt(db: Database, expense_ids: list[int], reason: str | None) -> int:
    ids = list(dict.fromkeys(expense_ids))
    updated = 0
    with db.transaction() as conn:
        for i in range(0, len(ids), 500):
            chunk = ids[i : i + 500]
            cur = conn.execute(
                f"UPDATE expenses SET is_exempt = 1, exempt_reason = ? WHERE is_deleted = 0"
                f" AND id IN ({','.join('?' * len(chunk))})",
                [reason or None, *chunk],
            )
            updated += cur.rowcount
    return updated


__all__ = [
    "ExpenseFilters",
    "STATE_LABELS_ZH",
    "CSV_HEADER",
    "batch_exempt",
    "export_csv",
    "get_expense_detail",
    "get_summary",
    "list_expenses",
    "set_exempt",
    "now_iso",
    "json",
]
