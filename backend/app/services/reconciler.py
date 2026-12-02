"""Weighted 0-100 expense <-> email reconciliation engine."""

from __future__ import annotations

import json
import sqlite3
import time
from datetime import date
from difflib import SequenceMatcher
from typing import Any

from app.core.errors import AppError
from app.core.time_utils import now_iso
from app.db.database import Database
from app.db.seed import DEFAULT_MATCHING_RULES, normalize_alias_key
from app.models.schemas import (
    EmailRecordDTO,
    ExpenseDTO,
    MatchingRulesDTO,
    ReconciliationDTO,
    ReconciliationListResponse,
    ReconciliationPairDTO,
    ReconciliationRunResponse,
    ReconciliationSummary,
    ScoreBreakdown,
)
from app.services.analytics_service import get_expense_row
from app.services.email_parser import load_alias_map, resolve_merchant_canonical


def get_matching_rules(db: Database) -> MatchingRulesDTO:
    raw = db.get_setting("matching_rules", DEFAULT_MATCHING_RULES)
    if not isinstance(raw, dict):
        raw = dict(DEFAULT_MATCHING_RULES)
    merged = dict(DEFAULT_MATCHING_RULES)
    merged.update(raw)
    return MatchingRulesDTO.model_validate(merged)


def update_matching_rules(db: Database, patch: dict[str, Any]) -> MatchingRulesDTO:
    current = get_matching_rules(db).model_dump(by_alias=True)
    for k, v in patch.items():
        if v is not None:
            current[k] = v
    validated = MatchingRulesDTO.model_validate(current)
    db.set_setting("matching_rules", validated.model_dump(by_alias=True))
    return validated


def _parse_iso_date_safe(val: str | None) -> date | None:
    if not val or len(val) < 10:
        return None
    try:
        return date.fromisoformat(val[:10])
    except ValueError:
        return None


def _compute_merchant_score(
    expense_item: str,
    expense_note: str,
    email_merchant_raw: str,
    email_merchant_norm: str,
    email_subject: str,
    alias_map: dict[str, str],
) -> tuple[float, str | None]:
    exp_text = f"{expense_item} {expense_note}".strip()
    if not exp_text:
        return 0.0, None
    exp_norm = resolve_merchant_canonical(exp_text, alias_map)
    em_norm = email_merchant_norm or resolve_merchant_canonical(
        f"{email_merchant_raw} {email_subject}", alias_map
    )

    if exp_norm and em_norm and exp_norm == em_norm:
        return 20.0, f"商家別名完全相符 ({em_norm})"

    exp_clean = normalize_alias_key(exp_text)
    em_clean = normalize_alias_key(email_merchant_raw or email_merchant_norm or "")
    if not em_clean:
        return 0.0, None

    if em_clean in exp_clean or exp_clean in em_clean:
        return 16.0, "商家名稱部分相符"

    ratio = SequenceMatcher(None, exp_clean, em_clean).ratio()
    if ratio >= 0.75:
        return round(20.0 * ratio, 1), f"商家名稱高度相似 ({int(ratio * 100)}%)"
    if ratio >= 0.45:
        return round(14.0 * ratio, 1), f"商家名稱相似 ({int(ratio * 100)}%)"
    return 0.0, None


def _compute_payment_score(expense_payment: str, email_payment_hint: str | None) -> tuple[float, str | None]:
    if not expense_payment or expense_payment == "未填寫" or not email_payment_hint:
        return 0.0, None
    if expense_payment == email_payment_hint:
        return 10.0, f"支付方式相符 ({expense_payment})"
    if expense_payment in ("信用卡", "金融卡") and email_payment_hint in ("信用卡", "金融卡", "行動支付"):
        return 4.0, "支付方式相近"
    return 0.0, None


def score_pair(
    expense: sqlite3.Row | dict[str, Any],
    email: sqlite3.Row | dict[str, Any],
    rules: MatchingRulesDTO,
    alias_map: dict[str, str],
) -> tuple[float, ScoreBreakdown, float | None, int | None, str | None, str | None]:
    """Compute 0-100 match score and classify as suggested / discrepancy / None.

    Returns (score, breakdown, amount_delta, date_delta_days, status, discrepancy_reason).
    """
    notes: list[str] = []
    exp_amount = float(expense["amount"])
    em_amount = float(email["amount"]) if email["amount"] is not None else None
    em_currency = str(email["currency"] or "TWD").upper()

    # 1. Amount score (0-45)
    amount_score = 0.0
    amount_delta: float | None = None
    is_amount_discrepancy = False
    discrepancy_reason: str | None = None

    if em_amount is not None:
        if em_currency == "TWD":
            amount_delta = round(em_amount - exp_amount, 2)
            abs_delta = abs(amount_delta)
            pct_tol = abs(exp_amount) * (rules.amount_tolerance_pct / 100.0)
            tolerance = max(rules.amount_tolerance_fixed, pct_tol)
            if abs_delta < 0.01:
                amount_score = 45.0
                notes.append("金額完全相符")
            elif abs_delta <= tolerance and tolerance > 0:
                amount_score = round(max(15.0, 40.0 * (1.0 - abs_delta / (tolerance * 1.5))), 1)
                is_amount_discrepancy = True
                discrepancy_reason = f"金額差異 NT${amount_delta:+,.0f}（記帳 NT${exp_amount:,.0f} vs 憑證 NT${em_amount:,.0f}）"
                notes.append(discrepancy_reason)
            else:
                is_amount_discrepancy = True
                discrepancy_reason = f"金額差異較大 NT${amount_delta:+,.0f}"
        else:
            # Foreign currency receipt without TWD conversion — give partial score if merchant+date match
            amount_score = 20.0
            notes.append(f"外幣憑證 ({em_currency} {em_amount:,.2f})")

    # 2. Date score (0-25)
    date_score = 0.0
    date_delta_days: int | None = None
    exp_d = _parse_iso_date_safe(expense["expense_date"])
    em_d = _parse_iso_date_safe(email["tx_date"])
    if exp_d and em_d:
        date_delta_days = (em_d - exp_d).days
        abs_days = abs(date_delta_days)
        window = max(0, rules.date_window_days)
        if abs_days == 0:
            date_score = 25.0
            notes.append("日期完全相符")
        elif abs_days <= window:
            date_score = round(25.0 * (1.0 - abs_days / (window + 1.0)), 1)
            notes.append(f"日期相差 {abs_days} 天")
        elif abs_days <= window + 2:
            date_score = 5.0
            notes.append(f"日期略超視窗 ({abs_days} 天)")
        else:
            # Outside reasonable window
            return (
                0.0,
                ScoreBreakdown(notes=["日期超出比對視窗"]),
                amount_delta,
                date_delta_days,
                None,
                None,
            )

    # 3. Merchant score (0-20)
    merchant_score, m_note = _compute_merchant_score(
        str(expense["item"] or ""),
        str(expense["note"] or ""),
        str(email["merchant_raw"] or ""),
        str(email["merchant_norm"] or ""),
        str(email["subject"] or ""),
        alias_map,
    )
    if m_note:
        notes.append(m_note)

    # 4. Payment channel score (0-10)
    payment_score, p_note = _compute_payment_score(
        str(expense["payment_method"] or ""),
        email["payment_hint"],
    )
    if p_note:
        notes.append(p_note)

    total = round(min(100.0, amount_score + date_score + merchant_score + payment_score), 1)
    breakdown = ScoreBreakdown(
        amount_score=amount_score,
        date_score=date_score,
        merchant_score=merchant_score,
        payment_score=payment_score,
        notes=notes,
    )

    status: str | None = None
    if is_amount_discrepancy:
        if total >= rules.discrepancy_min_score or (
            date_score >= 15.0 and merchant_score >= 15.0 and amount_score >= 15.0
        ):
            status = "discrepancy"
    elif total >= rules.auto_suggest_min_score:
        status = "suggested"

    return total, breakdown, amount_delta, date_delta_days, status, discrepancy_reason


def compute_email_status(db: Database, email_id: int, is_ignored: bool) -> str:
    if is_ignored:
        return "ignored"
    rows = db.fetch_all(
        "SELECT status FROM reconciliations WHERE email_id = ?",
        (email_id,),
    )
    statuses = {r["status"] for r in rows}
    if "matched" in statuses:
        return "matched"
    if "discrepancy" in statuses:
        return "discrepancy"
    if "suggested" in statuses:
        return "suggested"
    return "unmatched"


def email_row_to_dto(db: Database, row: sqlite3.Row) -> EmailRecordDTO:
    data = dict(row)
    data["is_ignored"] = bool(data.get("is_ignored", 0))
    data["manually_edited"] = bool(data.get("manually_edited", 0))
    data["reconciliation_status"] = compute_email_status(db, int(data["id"]), data["is_ignored"])
    return EmailRecordDTO.model_validate(data)


def recon_row_to_dto(row: sqlite3.Row) -> ReconciliationDTO:
    return ReconciliationDTO.model_validate(dict(row))


def run_reconciliation(
    db: Database,
    *,
    email_ids: list[int] | None = None,
    expense_ids: list[int] | None = None,
) -> ReconciliationRunResponse:
    """Recompute auto-suggested and discrepancy links for unconfirmed expenses & emails."""
    started = time.perf_counter()
    rules = get_matching_rules(db)
    alias_map = load_alias_map(db)
    ts = now_iso()

    exp_sql = "SELECT * FROM expenses WHERE is_deleted = 0 AND is_exempt = 0"
    exp_params: list[Any] = []
    if expense_ids:
        ph = ",".join("?" for _ in expense_ids)
        exp_sql += f" AND id IN ({ph})"
        exp_params.extend(expense_ids)
    expenses = db.fetch_all(exp_sql, exp_params)

    em_sql = "SELECT * FROM email_records WHERE is_ignored = 0"
    em_params: list[Any] = []
    if email_ids:
        ph = ",".join("?" for _ in email_ids)
        em_sql += f" AND id IN ({ph})"
        em_params.extend(email_ids)
    emails = db.fetch_all(em_sql, em_params)

    # Fetch existing links so we NEVER overwrite matched/rejected/manual links
    existing_rows = db.fetch_all("SELECT id, expense_id, email_id, status, match_source FROM reconciliations")
    existing_map: dict[tuple[int, int], sqlite3.Row] = {
        (int(r["expense_id"]), int(r["email_id"])): r for r in existing_rows
    }

    suggested_count = 0
    discrepancy_count = 0

    with db.transaction() as conn:
        # Clear stale auto suggested/discrepancy links for targeted scope before recomputing
        if email_ids:
            ph = ",".join("?" for _ in email_ids)
            conn.execute(
                f"DELETE FROM reconciliations WHERE match_source = 'auto' AND status IN ('suggested', 'discrepancy') AND email_id IN ({ph})",
                email_ids,
            )
            for key in [k for k, v in existing_map.items() if k[1] in email_ids and v["match_source"] == "auto" and v["status"] in ("suggested", "discrepancy")]:
                existing_map.pop(key, None)
        elif expense_ids:
            ph = ",".join("?" for _ in expense_ids)
            conn.execute(
                f"DELETE FROM reconciliations WHERE match_source = 'auto' AND status IN ('suggested', 'discrepancy') AND expense_id IN ({ph})",
                expense_ids,
            )
            for key in [k for k, v in existing_map.items() if k[0] in expense_ids and v["match_source"] == "auto" and v["status"] in ("suggested", "discrepancy")]:
                existing_map.pop(key, None)
        else:
            conn.execute(
                "DELETE FROM reconciliations WHERE match_source = 'auto' AND status IN ('suggested', 'discrepancy')"
            )
            for key in [k for k, v in existing_map.items() if v["match_source"] == "auto" and v["status"] in ("suggested", "discrepancy")]:
                existing_map.pop(key, None)

        # For each email, find its best matching expense(s)
        for em in emails:
            em_id = int(em["id"])
            best_candidates: list[tuple[float, int, ScoreBreakdown, float | None, int | None, str, str | None]] = []
            for exp in expenses:
                exp_id = int(exp["id"])
                existing = existing_map.get((exp_id, em_id))
                if existing and (existing["status"] in ("matched", "rejected") or existing["match_source"] == "manual"):
                    continue
                score, breakdown, amt_delta, d_delta, status, disc_reason = score_pair(
                    exp, em, rules, alias_map
                )
                if status in ("suggested", "discrepancy"):
                    best_candidates.append((score, exp_id, breakdown, amt_delta, d_delta, status, disc_reason))

            # Keep top 2 candidates per email so UI stays focused
            best_candidates.sort(key=lambda item: item[0], reverse=True)
            for score, exp_id, breakdown, amt_delta, d_delta, status, disc_reason in best_candidates[:2]:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO reconciliations (
                        expense_id, email_id, status, match_source, score,
                        score_breakdown, amount_delta, date_delta_days,
                        discrepancy_reason, user_note, created_at, updated_at
                    ) VALUES (?, ?, ?, 'auto', ?, ?, ?, ?, ?, NULL, ?, ?)
                    """,
                    (
                        exp_id,
                        em_id,
                        status,
                        score,
                        breakdown.model_dump_json(by_alias=True),
                        amt_delta,
                        d_delta,
                        disc_reason,
                        ts,
                        ts,
                    ),
                )
                if status == "suggested":
                    suggested_count += 1
                else:
                    discrepancy_count += 1

    duration_ms = int((time.perf_counter() - started) * 1000)
    return ReconciliationRunResponse(
        suggested=suggested_count,
        discrepancies=discrepancy_count,
        duration_ms=duration_ms,
    )


def manual_pair(
    db: Database,
    expense_id: int,
    email_id: int,
    user_note: str | None = None,
) -> ReconciliationDTO:
    exp = db.fetch_one("SELECT * FROM expenses WHERE id = ? AND is_deleted = 0", (expense_id,))
    if exp is None:
        raise AppError(status_code=404, code="EXPENSE_NOT_FOUND", message="找不到指定的支出紀錄")
    em = db.fetch_one("SELECT * FROM email_records WHERE id = ?", (email_id,))
    if em is None:
        raise AppError(status_code=404, code="EMAIL_NOT_FOUND", message="找不到指定的憑證郵件")

    rules = get_matching_rules(db)
    alias_map = load_alias_map(db)
    score, breakdown, amt_delta, d_delta, _, disc_reason = score_pair(exp, em, rules, alias_map)
    ts = now_iso()

    with db.transaction() as conn:
        existing = conn.execute(
            "SELECT id FROM reconciliations WHERE expense_id = ? AND email_id = ?",
            (expense_id, email_id),
        ).fetchone()
        if existing:
            conn.execute(
                """
                UPDATE reconciliations
                SET status = 'matched', match_source = 'manual', score = ?,
                    score_breakdown = ?, amount_delta = ?, date_delta_days = ?,
                    discrepancy_reason = ?, user_note = COALESCE(?, user_note),
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    score,
                    breakdown.model_dump_json(by_alias=True),
                    amt_delta,
                    d_delta,
                    disc_reason,
                    user_note,
                    ts,
                    existing["id"],
                ),
            )
            recon_id = int(existing["id"])
        else:
            cur = conn.execute(
                """
                INSERT INTO reconciliations (
                    expense_id, email_id, status, match_source, score,
                    score_breakdown, amount_delta, date_delta_days,
                    discrepancy_reason, user_note, created_at, updated_at
                ) VALUES (?, ?, 'matched', 'manual', ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    expense_id,
                    email_id,
                    score,
                    breakdown.model_dump_json(by_alias=True),
                    amt_delta,
                    d_delta,
                    disc_reason,
                    user_note,
                    ts,
                    ts,
                ),
            )
            recon_id = int(cur.lastrowid)

        # Clear needs_review and is_exempt on matched expense
        conn.execute(
            "UPDATE expenses SET needs_review = 0, is_exempt = 0 WHERE id = ?",
            (expense_id,),
        )
        row = conn.execute("SELECT * FROM reconciliations WHERE id = ?", (recon_id,)).fetchone()

    assert row is not None
    return recon_row_to_dto(row)


def confirm_reconciliation(db: Database, recon_id: int, user_note: str | None = None) -> ReconciliationDTO:
    row = db.fetch_one("SELECT * FROM reconciliations WHERE id = ?", (recon_id,))
    if row is None:
        raise AppError(status_code=404, code="RECONCILIATION_NOT_FOUND", message="找不到指定的核對配對")
    ts = now_iso()
    with db.transaction() as conn:
        conn.execute(
            """
            UPDATE reconciliations
            SET status = 'matched', user_note = COALESCE(?, user_note), updated_at = ?
            WHERE id = ?
            """,
            (user_note, ts, recon_id),
        )
        conn.execute("UPDATE expenses SET needs_review = 0 WHERE id = ?", (row["expense_id"],))
        updated = conn.execute("SELECT * FROM reconciliations WHERE id = ?", (recon_id,)).fetchone()
    assert updated is not None
    return recon_row_to_dto(updated)


def reject_reconciliation(db: Database, recon_id: int) -> ReconciliationDTO:
    row = db.fetch_one("SELECT * FROM reconciliations WHERE id = ?", (recon_id,))
    if row is None:
        raise AppError(status_code=404, code="RECONCILIATION_NOT_FOUND", message="找不到指定的核對配對")
    ts = now_iso()
    with db.transaction() as conn:
        conn.execute(
            "UPDATE reconciliations SET status = 'rejected', updated_at = ? WHERE id = ?",
            (ts, recon_id),
        )
        updated = conn.execute("SELECT * FROM reconciliations WHERE id = ?", (recon_id,)).fetchone()
    assert updated is not None
    return recon_row_to_dto(updated)


def delete_reconciliation(db: Database, recon_id: int) -> None:
    row = db.fetch_one("SELECT id FROM reconciliations WHERE id = ?", (recon_id,))
    if row is None:
        raise AppError(status_code=404, code="RECONCILIATION_NOT_FOUND", message="找不到指定的核對配對")
    with db.transaction() as conn:
        conn.execute("DELETE FROM reconciliations WHERE id = ?", (recon_id,))


def list_reconciliations(
    db: Database,
    *,
    status: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    search: str | None = None,
) -> ReconciliationListResponse:
    """Return summary counts, pairs, unmatched expenses, and unmatched emails."""
    # Summary over all active expenses & emails
    all_expenses = db.fetch_all("SELECT id, is_exempt FROM expenses WHERE is_deleted = 0")
    all_links = db.fetch_all("SELECT expense_id, email_id, status FROM reconciliations")

    exp_statuses: dict[int, set[str]] = {}
    em_statuses: dict[int, set[str]] = {}
    for lk in all_links:
        exp_statuses.setdefault(int(lk["expense_id"]), set()).add(str(lk["status"]))
        em_statuses.setdefault(int(lk["email_id"]), set()).add(str(lk["status"]))

    matched_exp = 0
    suggested_exp = 0
    discrepancy_exp = 0
    unmatched_exp_count = 0
    exempt_exp = 0

    for exp in all_expenses:
        eid = int(exp["id"])
        if exp["is_exempt"]:
            exempt_exp += 1
            continue
        st = exp_statuses.get(eid, set())
        if "matched" in st:
            matched_exp += 1
        elif "discrepancy" in st:
            discrepancy_exp += 1
        elif "suggested" in st:
            suggested_exp += 1
        else:
            unmatched_exp_count += 1

    all_emails = db.fetch_all("SELECT id, is_ignored FROM email_records")
    ignored_emails = 0
    unmatched_emails_count = 0
    for em in all_emails:
        if em["is_ignored"]:
            ignored_emails += 1
            continue
        st = em_statuses.get(int(em["id"]), set())
        if not (st & {"matched", "suggested", "discrepancy"}):
            unmatched_emails_count += 1

    non_exempt_total = len(all_expenses) - exempt_exp
    rate = round((matched_exp / non_exempt_total) * 100.0, 1) if non_exempt_total > 0 else 0.0
    summary = ReconciliationSummary(
        matched=matched_exp,
        suggested=suggested_exp,
        discrepancy=discrepancy_exp,
        unmatched_expenses=unmatched_exp_count,
        unmatched_emails=unmatched_emails_count,
        exempt=exempt_exp,
        ignored_emails=ignored_emails,
        reconciliation_rate_pct=rate,
    )

    # Filter pairs
    pair_where = ["e.is_deleted = 0", "r.status != 'rejected'"]
    pair_params: list[Any] = []
    if status and status in ("suggested", "matched", "discrepancy", "rejected"):
        pair_where = ["e.is_deleted = 0", "r.status = ?"]
        pair_params.append(status)
    if start_date:
        pair_where.append("e.expense_date >= ?")
        pair_params.append(start_date)
    if end_date:
        pair_where.append("e.expense_date <= ?")
        pair_params.append(end_date)
    if search:
        like = f"%{search}%"
        pair_where.append("(e.item LIKE ? OR e.note LIKE ? OR m.merchant_raw LIKE ? OR m.subject LIKE ? OR m.invoice_number LIKE ?)")
        pair_params.extend([like, like, like, like, like])

    pair_rows = db.fetch_all(
        f"""
        SELECT r.*
        FROM reconciliations r
        JOIN expenses e ON e.id = r.expense_id
        JOIN email_records m ON m.id = r.email_id
        WHERE {' AND '.join(pair_where)}
        ORDER BY
            CASE r.status WHEN 'discrepancy' THEN 0 WHEN 'suggested' THEN 1 WHEN 'matched' THEN 2 ELSE 3 END,
            r.score DESC,
            r.updated_at DESC
        """,
        pair_params,
    )

    pairs: list[ReconciliationPairDTO] = []
    for pr in pair_rows:
        exp_dto = get_expense_row(db, int(pr["expense_id"]))
        em_row = db.fetch_one("SELECT * FROM email_records WHERE id = ?", (pr["email_id"],))
        if exp_dto is not None and em_row is not None:
            pairs.append(
                ReconciliationPairDTO(
                    reconciliation=recon_row_to_dto(pr),
                    expense=exp_dto,
                    email=email_row_to_dto(db, em_row),
                )
            )

    # Unmatched expenses
    uexp_where = [
        "e.is_deleted = 0",
        "e.is_exempt = 0",
        "NOT EXISTS (SELECT 1 FROM reconciliations r WHERE r.expense_id = e.id AND r.status IN ('matched', 'suggested', 'discrepancy'))",
    ]
    uexp_params: list[Any] = []
    if start_date:
        uexp_where.append("e.expense_date >= ?")
        uexp_params.append(start_date)
    if end_date:
        uexp_where.append("e.expense_date <= ?")
        uexp_params.append(end_date)
    if search:
        like = f"%{search}%"
        uexp_where.append("(e.item LIKE ? OR e.note LIKE ? OR e.category LIKE ?)")
        uexp_params.extend([like, like, like])

    uexp_rows = db.fetch_all(
        f"SELECT id FROM expenses e WHERE {' AND '.join(uexp_where)} ORDER BY e.expense_date DESC, e.id DESC",
        uexp_params,
    )
    unmatched_expenses: list[ExpenseDTO] = []
    for r in uexp_rows:
        dto = get_expense_row(db, int(r["id"]))
        if dto is not None:
            unmatched_expenses.append(dto)

    # Unmatched emails
    uem_where = [
        "m.is_ignored = 0",
        "NOT EXISTS (SELECT 1 FROM reconciliations r WHERE r.email_id = m.id AND r.status IN ('matched', 'suggested', 'discrepancy'))",
    ]
    uem_params: list[Any] = []
    if start_date:
        uem_where.append("(m.tx_date IS NULL OR m.tx_date >= ?)")
        uem_params.append(start_date)
    if end_date:
        uem_where.append("(m.tx_date IS NULL OR m.tx_date <= ?)")
        uem_params.append(end_date)
    if search:
        like = f"%{search}%"
        uem_where.append("(m.merchant_raw LIKE ? OR m.subject LIKE ? OR m.sender LIKE ? OR m.invoice_number LIKE ?)")
        uem_params.extend([like, like, like, like])

    uem_rows = db.fetch_all(
        f"SELECT * FROM email_records m WHERE {' AND '.join(uem_where)} ORDER BY COALESCE(m.tx_date, m.created_at) DESC, m.id DESC",
        uem_params,
    )
    unmatched_emails = [email_row_to_dto(db, r) for r in uem_rows]

    return ReconciliationListResponse(
        summary=summary,
        pairs=pairs,
        unmatched_expenses=unmatched_expenses,
        unmatched_emails=unmatched_emails,
    )
