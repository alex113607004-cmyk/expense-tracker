"""Defensive XLSX parser for the Google Form responses tab (``表單回覆 1``, columns A:G)."""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

from openpyxl import load_workbook
from openpyxl.utils.datetime import from_excel

from app.core.time_utils import (
    TAIPEI_TZ,
    excel_serial_to_datetime,
    format_iso_datetime,
)

DEFAULT_TAB = "表單回覆 1"
FALLBACK_TABLE_NAME = "Form_Responses"
MISSING_PAYMENT = "未填寫"
HEADER_TIMESTAMP = "時間戳記"
HEADER_DATE = "支出日期"
HEADER_AMOUNT = "金額(元)"
MAX_COLUMNS = 7  # A:G only

_MONTH_DAY_FORMAT = re.compile(r"^\s*(?:\[[^\]]*\])?\s*(?:m{1,2}\s*[-/.]\s*d{1,2}|d{1,2}\s*[-/.]\s*m{1,2})")


class SheetParseError(Exception):
    """Raised when the workbook cannot be interpreted as the expense form-responses sheet."""


@dataclass(frozen=True)
class ParsedExpense:
    row_number: int
    source_key: str
    submitted_at: str | None
    expense_date: str
    category: str
    item: str
    amount: float
    payment_method: str
    note: str
    content_hash: str


@dataclass
class ParseResult:
    sheet_name: str
    rows: list[ParsedExpense] = field(default_factory=list)
    skipped: list[tuple[int, str]] = field(default_factory=list)  # (row_number, reason)


def _is_blank(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _to_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, float):
        if math.isfinite(value) and value == int(value):
            return str(int(value))
        return repr(value)
    return str(value).strip()


def _datetime_taipei(value: Any) -> datetime | None:
    """Coerce an openpyxl timestamp cell (datetime / serial / ISO text) to Taipei datetime."""
    if isinstance(value, datetime):
        return value.astimezone(TAIPEI_TZ) if value.tzinfo is not None else value.replace(
            tzinfo=TAIPEI_TZ
        )
    if isinstance(value, date):
        return datetime(value.year, value.month, value.day, tzinfo=TAIPEI_TZ)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        try:
            return excel_serial_to_datetime(float(value))
        except (ValueError, TypeError):
            return None
    if isinstance(value, str) and value.strip():
        text = value.strip().replace("/", "-")
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
        return parsed.astimezone(TAIPEI_TZ) if parsed.tzinfo else parsed.replace(tzinfo=TAIPEI_TZ)
    return None


def _date_iso(value: Any) -> str | None:
    dt = _datetime_taipei(value)
    return dt.date().isoformat() if dt is not None else None


def _parse_amount(value: Any) -> float | None:
    if _is_blank(value):
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value) if math.isfinite(float(value)) else None
    cleaned = re.sub(r"[,\s]|NT\$|\$|元", "", str(value))
    try:
        number = float(cleaned)
    except ValueError:
        return None
    return number if math.isfinite(number) else None


def _is_month_day_format(number_format: str | None) -> bool:
    if not number_format:
        return False
    return bool(_MONTH_DAY_FORMAT.match(number_format.lower()))


def _note_text(cell: Any) -> str:
    """Render column G (備註說明), undoing Sheets' accidental number/date coercion."""
    value = cell.value
    if _is_blank(value):
        return ""
    fmt = getattr(cell, "number_format", "") or ""
    if isinstance(value, (datetime, date)):
        # openpyxl auto-converted a date-formatted serial (e.g. typing "7-11").
        return f"{value.month}-{value.day}"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if _is_month_day_format(fmt):
            try:
                converted = from_excel(float(value))
            except (ValueError, TypeError, OverflowError):
                converted = None
            if isinstance(converted, (datetime, date)):
                return f"{converted.month}-{converted.day}"
        return _to_text(value)
    return _to_text(value)


def _select_sheet(workbook: Any, target_tab: str) -> Any:
    names: list[str] = list(workbook.sheetnames)
    if target_tab in workbook.sheetnames:
        return workbook[target_tab]
    for name in names:  # table named Form_Responses
        ws = workbook[name]
        tables = getattr(ws, "tables", {}) or {}
        if any(
            FALLBACK_TABLE_NAME in str(key) or FALLBACK_TABLE_NAME in str(getattr(tbl, "name", ""))
            for key, tbl in tables.items()
        ):
            return ws
    for name in names:  # header signature
        ws = workbook[name]
        header = [_to_text(c.value) for c in next(ws.iter_rows(min_row=1, max_row=1), [])]
        if HEADER_TIMESTAMP in header and HEADER_DATE in header and HEADER_AMOUNT in header:
            return ws
    raise SheetParseError(
        f"找不到分頁「{target_tab}」，也找不到含有 {FALLBACK_TABLE_NAME} 或標準欄位的分頁"
    )


def _content_hash(parts: list[str]) -> str:
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()


def parse_workbook(path: str | Path, target_tab: str = DEFAULT_TAB) -> ParseResult:
    """Parse the XLSX export at ``path`` into normalized expense rows."""
    try:
        workbook = load_workbook(filename=str(path), data_only=True, read_only=False)
    except Exception as exc:  # noqa: BLE001 - openpyxl raises many types for corrupt files
        raise SheetParseError(f"無法讀取 XLSX 檔案：{exc}") from exc
    try:
        ws = _select_sheet(workbook, target_tab)
        result = ParseResult(sheet_name=ws.title)
        seen_keys: dict[str, int] = {}

        for row_idx, cells in enumerate(
            ws.iter_rows(min_row=2, max_col=MAX_COLUMNS), start=2
        ):
            cells = list(cells) + [None] * (MAX_COLUMNS - len(cells))
            a, b, c, d, e, f, g = cells[:MAX_COLUMNS]
            # Ghost rows (e.g. helper formulas beside the table): B/D/E all empty.
            if _is_blank(b.value) and _is_blank(d.value) and _is_blank(e.value):
                continue

            submitted_dt = _datetime_taipei(a.value)
            expense_date = _date_iso(b.value)
            if expense_date is None and submitted_dt is not None:
                expense_date = submitted_dt.date().isoformat()
            if expense_date is None:
                result.skipped.append((row_idx, "支出日期無法解析"))
                continue

            amount = _parse_amount(e.value)
            if amount is None:
                if _is_blank(e.value):
                    amount = 0.0
                else:
                    result.skipped.append((row_idx, "金額無法解析"))
                    continue

            category = _to_text(c.value) or "其他"
            item = _to_text(d.value)
            payment = _to_text(f.value) or MISSING_PAYMENT
            note = _note_text(g)

            content_hash = _content_hash(
                [expense_date, category, item, f"{amount:.6f}", payment, note]
            )
            if submitted_dt is not None:
                submitted_iso: str | None = format_iso_datetime(submitted_dt)
                key = f"ts:{submitted_iso}"
            else:
                submitted_iso = None
                key = f"hash:{content_hash}"
            # Guarantee uniqueness for pathological duplicates (same ts / identical rows).
            count = seen_keys.get(key, 0) + 1
            seen_keys[key] = count
            if count > 1:
                key = f"{key}#{count}"

            result.rows.append(
                ParsedExpense(
                    row_number=row_idx,
                    source_key=key,
                    submitted_at=submitted_iso,
                    expense_date=expense_date,
                    category=category,
                    item=item,
                    amount=amount,
                    payment_method=payment,
                    note=note,
                    content_hash=content_hash,
                )
            )
        return result
    finally:
        workbook.close()
