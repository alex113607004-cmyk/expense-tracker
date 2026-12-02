"""Asia/Taipei timezone helpers, Excel serial converters, ROC date parser, and date range validation."""

from __future__ import annotations

import math
import re
import unicodedata
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from app.core.errors import AppError

TAIPEI_TZ = ZoneInfo("Asia/Taipei")
EXCEL_EPOCH_NAIVE = datetime(1899, 12, 30, 0, 0, 0)
# 1899-12-30 + 2958465 days = 9999-12-31 (Python datetime.max boundary)
MAX_EXCEL_SERIAL = 2958465
_MIN_UNPREFIXED_EXTRACT_ROC_YEAR = 70

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

# Matches ROC dates in either:
# - CJK format: (中華民國|民國|ROC)? YYY年MM月DD(日)?
# - Delimited format: (中華民國|民國|ROC)? YYY/MM/DD (or '-' / '.' with matching delimiter)
# Negative lookbehind (?<!\d) and lookahead (?!\d) prevent matching Gregorian 4-digit years
# such as "2026/11/24" as ROC year 026. (?<!\d\.) and (?!\.\d) prevent matching IPv4 octets
# such as "100.12.25.1".
_ROC_DATE_RE = re.compile(
    r"(?P<prefix>(?:中華)?民國\s*|\bROC\s*)?"
    r"(?<!\d)(?<!\d\.)(?P<year>\d{1,3})\s*"
    r"(?:"
    r"(?P<cjk>年)\s*(?P<cjk_month>\d{1,2})\s*月\s*(?P<cjk_day>\d{1,2})(?!\d)\s*日?"
    r"|"
    r"(?P<sep>[\/\-\.])\s*(?P<sep_month>\d{1,2})\s*(?P=sep)\s*(?P<sep_day>\d{1,2})(?!\d)(?!\.\d)"
    r")",
    re.IGNORECASE,
)


def now_taipei() -> datetime:
    """Return the current timezone-aware datetime in Asia/Taipei (UTC+8)."""
    return datetime.now(TAIPEI_TZ)


def today_taipei() -> date:
    """Return today's date in Asia/Taipei."""
    return now_taipei().date()


def today_iso() -> str:
    """Return today's date as YYYY-MM-DD in Asia/Taipei."""
    return today_taipei().isoformat()


def format_iso_datetime(dt: datetime, *, timespec: str = "seconds") -> str:
    """Format a datetime as ISO-8601 in Asia/Taipei (naive treated as Asia/Taipei)."""
    aware = dt.replace(tzinfo=TAIPEI_TZ) if dt.tzinfo is None else dt.astimezone(TAIPEI_TZ)
    return aware.isoformat(timespec=timespec)


def now_iso(*, timespec: str = "seconds") -> str:
    """Return current Asia/Taipei timestamp as ISO-8601 string."""
    return format_iso_datetime(now_taipei(), timespec=timespec)


def parse_iso_date(value: str) -> date:
    """Strictly parse a YYYY-MM-DD string into a calendar date.

    Rejects compact ISO forms like '20261105' that Python 3.12's date.fromisoformat allows.
    """
    if not isinstance(value, str):
        raise TypeError(f"Expected ISO date string, got {type(value).__name__}")
    trimmed = value.strip()
    if not _ISO_DATE_RE.fullmatch(trimmed):
        raise ValueError(f"Invalid ISO date format (expected YYYY-MM-DD): {value!r}")
    return date.fromisoformat(trimmed)


def excel_serial_to_datetime(serial: float) -> datetime:
    """Convert an Excel serial date/datetime (epoch 1899-12-30) to Asia/Taipei datetime.

    Rounds fractional-day seconds to the nearest whole second with clean midnight rollover,
    preventing floating-point off-by-one-second truncation (e.g. 46357.62050925926 -> 14:53:32).
    """
    if isinstance(serial, bool) or not isinstance(serial, (int, float)):
        raise TypeError(f"Invalid Excel serial value: {serial!r}")
    if math.isnan(serial) or math.isinf(serial) or serial < 0 or serial >= MAX_EXCEL_SERIAL + 1:
        raise ValueError(f"Out-of-range Excel serial value: {serial!r}")

    whole_days = math.floor(serial)
    frac_days = serial - whole_days
    total_seconds = round(frac_days * 86400)
    if total_seconds >= 86400:
        whole_days += 1
        total_seconds -= 86400

    if whole_days > MAX_EXCEL_SERIAL:
        raise ValueError(f"Out-of-range Excel serial value: {serial!r}")

    try:
        naive = EXCEL_EPOCH_NAIVE + timedelta(days=whole_days, seconds=total_seconds)
    except OverflowError as exc:
        raise ValueError(f"Out-of-range Excel serial value: {serial!r}") from exc
    return naive.replace(tzinfo=TAIPEI_TZ)


def excel_serial_to_date(serial: float) -> date:
    """Convert an Excel serial date to a Python date."""
    return excel_serial_to_datetime(serial).date()


def excel_serial_to_iso_date(serial: float) -> str:
    """Convert an Excel serial date to YYYY-MM-DD."""
    return excel_serial_to_date(serial).isoformat()


def excel_serial_to_iso_datetime(serial: float) -> str:
    """Convert an Excel serial datetime to Asia/Taipei ISO-8601 string."""
    return format_iso_datetime(excel_serial_to_datetime(serial))


def normalize_excel_date(value: float | date | datetime | str) -> str:
    """Normalize an openpyxl cell value (serial, date, datetime, or ISO string) to YYYY-MM-DD."""
    if isinstance(value, datetime):
        dt = value.astimezone(TAIPEI_TZ) if value.tzinfo is not None else value
        return dt.date().isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return excel_serial_to_iso_date(value)
    if isinstance(value, str):
        return parse_iso_date(value).isoformat()
    raise ValueError(f"Unsupported Excel date value: {value!r}")


def normalize_excel_datetime(value: float | datetime) -> str:
    """Normalize an openpyxl datetime cell value (serial or datetime) to Asia/Taipei ISO-8601."""
    if isinstance(value, datetime):
        return format_iso_datetime(value)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return excel_serial_to_iso_datetime(value)
    raise ValueError(f"Unsupported Excel datetime value: {value!r}")


def _match_to_iso_date(
    match: re.Match[str],
    *,
    min_unprefixed_year: int = 1,
) -> str | None:
    roc_year = int(match.group("year"))
    if not (1 <= roc_year <= 250):
        return None
    has_prefix = bool(match.group("prefix"))
    is_cjk = match.group("cjk") is not None
    if not has_prefix and not is_cjk:
        if roc_year < min_unprefixed_year:
            return None
        year_start = match.start("year")
        if year_start > 0:
            prev_char = match.string[year_start - 1]
            if prev_char.isascii() and prev_char.isalpha():
                return None
    if is_cjk:
        month = int(match.group("cjk_month"))
        day = int(match.group("cjk_day"))
    else:
        month = int(match.group("sep_month"))
        day = int(match.group("sep_day"))
    try:
        return date(roc_year + 1911, month, day).isoformat()
    except ValueError:
        return None


def parse_roc_date(value: str) -> str:
    """Strictly parse a Taiwan ROC calendar date string into Gregorian ``YYYY-MM-DD``.

    Supports formats such as ``115/11/24``, ``115年11月24日``, ``民國115年1月5日``,
    ``115-11-24``, ``115.11.24``, and full-width equivalents (``１１５／１１／２４``).
    Rejects Gregorian 4-digit years and invalid calendar dates with ``ValueError``.
    """
    if not isinstance(value, str):
        raise TypeError(f"Invalid ROC date value: {value!r}")
    normalized = unicodedata.normalize("NFKC", value).strip()
    match = _ROC_DATE_RE.fullmatch(normalized)
    if match is None:
        raise ValueError(f"Invalid ROC date format: {value!r}")
    iso = _match_to_iso_date(match, min_unprefixed_year=1)
    if iso is None:
        raise ValueError(f"Invalid ROC calendar date: {value!r}")
    return iso


def extract_roc_date(text: str) -> str | None:
    """Search free-form text (e.g. Taiwan e-invoice / bank email) for the first valid ROC date."""
    if not isinstance(text, str) or not text:
        return None
    normalized = unicodedata.normalize("NFKC", text)
    for match in _ROC_DATE_RE.finditer(normalized):
        iso = _match_to_iso_date(match, min_unprefixed_year=_MIN_UNPREFIXED_EXTRACT_ROC_YEAR)
        if iso is not None:
            return iso
    return None


def _coerce_optional_date(value: str | date | None, field_name: str) -> date | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value.astimezone(TAIPEI_TZ) if value.tzinfo is not None else value
        return dt.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        trimmed = value.strip()
        if not trimmed:
            return None
        try:
            return parse_iso_date(trimmed)
        except ValueError as exc:
            raise AppError(
                400,
                "INVALID_DATE_FORMAT",
                "日期格式不正確，請使用 YYYY-MM-DD 格式",
                details={"field": field_name, "value": value},
            ) from exc
    raise AppError(
        400,
        "INVALID_DATE_FORMAT",
        "日期格式不正確，請使用 YYYY-MM-DD 格式",
        details={"field": field_name, "value": str(value)},
    )


def validate_date_range(
    start_date: str | date | None,
    end_date: str | date | None,
) -> tuple[str | None, str | None]:
    """Validate optional start/end dates and enforce ``start_date <= end_date``.

    Raises ``AppError(400, "INVALID_DATE_RANGE", "開始日期不可晚於結束日期")`` when reversed.
    """
    parsed_start = _coerce_optional_date(start_date, "startDate")
    parsed_end = _coerce_optional_date(end_date, "endDate")

    if parsed_start is not None and parsed_end is not None and parsed_start > parsed_end:
        raise AppError(
            400,
            "INVALID_DATE_RANGE",
            "開始日期不可晚於結束日期",
            details={
                "startDate": parsed_start.isoformat(),
                "endDate": parsed_end.isoformat(),
            },
        )

    return (
        parsed_start.isoformat() if parsed_start is not None else None,
        parsed_end.isoformat() if parsed_end is not None else None,
    )
