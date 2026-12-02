"""Standardized Traditional Chinese (zh-TW) API error envelope and exception handlers."""

from __future__ import annotations

import logging
import math
import re
import sys
from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)

_HTTP_STATUS_DEFAULTS: dict[int, tuple[str, str]] = {
    400: ("BAD_REQUEST", "請求參數不正確"),
    401: ("UNAUTHORIZED", "未經授權的存取"),
    403: ("FORBIDDEN", "沒有權限執行此操作"),
    404: ("NOT_FOUND", "找不到指定的資源"),
    405: ("METHOD_NOT_ALLOWED", "不支援此 HTTP 請求方法"),
    409: ("CONFLICT", "資料狀態衝突"),
    413: ("PAYLOAD_TOO_LARGE", "上傳檔案超過大小限制"),
    422: ("VALIDATION_ERROR", "輸入資料格式有誤，請檢查欄位內容"),
    429: ("TOO_MANY_REQUESTS", "請求過於頻繁，請稍後再試"),
}

_GENERIC_STARLETTE_MESSAGES: frozenset[str] = frozenset(
    {
        "Bad Request",
        "Unauthorized",
        "Forbidden",
        "Not Found",
        "Method Not Allowed",
        "Conflict",
        "Request Entity Too Large",
        "Content Too Large",
        "Unprocessable Entity",
        "Unprocessable Content",
        "Too Many Requests",
        "Internal Server Error",
    }
)


class AppError(Exception):
    """Domain/application error rendered into the canonical JSON error envelope."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details: dict[str, Any] = details if details is not None else {}


def build_error_payload(
    code: str,
    message: str,
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Construct the canonical ``{"error": {"code", "message", "details"}}`` envelope."""
    return {
        "error": {
            "code": _safe_str(code),
            "message": _safe_str(message),
            "details": details if details is not None else {},
        }
    }


_SURROGATE_RE = re.compile(r"[\ud800-\udfff]")


def _sanitize_str(text: str) -> str:
    """Replace lone UTF-16 surrogates with U+FFFD so JSONResponse UTF-8 encoding can never fail."""
    plain = text if type(text) is str else str.__str__(text)
    if plain.isascii():
        return plain
    return _SURROGATE_RE.sub("\ufffd", plain)


def _encode_int(value: int) -> int | str:
    """Return int if within Python's str-digit limit, otherwise a bounded bit-length summary."""
    plain = value if type(value) is int else int(value)
    max_digits = sys.get_int_max_str_digits()
    if max_digits > 0:
        bit_len = plain.bit_length()
        if bit_len > int(max_digits * 3.35) + 4:
            return f"<int:{bit_len}bits>"
        if bit_len > int(max_digits * 3.3):
            try:
                str(plain)
            except ValueError:
                return f"<int:{bit_len}bits>"
    return plain


def _safe_str(value: Any) -> str:
    """Convert any value to a UTF-8-safe string without ever raising."""
    if isinstance(value, str):
        return _sanitize_str(value)
    if isinstance(value, int) and not isinstance(value, bool):
        try:
            encoded = _encode_int(value)
            return encoded if isinstance(encoded, str) else str(encoded)
        except Exception:  # noqa: BLE001
            return _sanitize_str(f"<unprintable {type(value).__name__}>")
    try:
        return _sanitize_str(str(value))
    except Exception:  # noqa: BLE001
        return _sanitize_str(f"<unprintable {type(value).__name__}>")


def _decode_bytes(value: bytes | bytearray | memoryview) -> str:
    try:
        return bytes(value).decode("utf-8", errors="replace")
    except Exception:  # noqa: BLE001
        return _safe_str(value)


def _encode_decimal(value: Decimal) -> int | float | str:
    if not value.is_finite():
        return _safe_str(value)
    if value == value.to_integral_value():
        if value == 0:
            return 0
        adjusted = value.adjusted()
        max_digits = sys.get_int_max_str_digits()
        if adjusted > 4000 or (max_digits > 0 and adjusted >= max_digits):
            return _safe_str(value)
        try:
            as_int = int(value)
        except (ValueError, OverflowError):
            return _safe_str(value)
        encoded_int = _encode_int(as_int)
        return encoded_int if isinstance(encoded_int, int) else _safe_str(value)
    as_float = float(value)
    return as_float if math.isfinite(as_float) else _safe_str(value)


def _sanitize_key(key: Any) -> str:
    if isinstance(key, str):
        return _sanitize_str(key)
    if isinstance(key, (bytes, bytearray, memoryview)):
        return _decode_bytes(key)
    return _safe_str(key)


def _make_json_safe(
    value: Any,
    *,
    _depth: int = 0,
    _seen: frozenset[int] = frozenset(),
) -> Any:
    """Recursively convert arbitrary values into strictly JSON-compliant structures."""
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str):
        return _sanitize_str(value)
    if isinstance(value, int):
        try:
            return _encode_int(value)
        except Exception:  # noqa: BLE001
            return _safe_str(value)
    if isinstance(value, float):
        return value if math.isfinite(value) else _safe_str(value)
    if isinstance(value, Decimal):
        return _encode_decimal(value)
    if isinstance(value, (bytes, bytearray, memoryview)):
        return _decode_bytes(value)
    if isinstance(value, BaseException):
        return _safe_str(value)
    if _depth >= 32:
        return _safe_str(value)

    if isinstance(value, Mapping):
        obj_id = id(value)
        if obj_id in _seen:
            return "<circular reference>"
        next_seen = _seen | {obj_id}
        try:
            items = list(value.items())
        except Exception:  # noqa: BLE001
            return _safe_str(value)
        return {
            _sanitize_key(k): _make_json_safe(v, _depth=_depth + 1, _seen=next_seen)
            for k, v in items
        }

    if isinstance(value, (list, tuple, set, frozenset)):
        obj_id = id(value)
        if obj_id in _seen:
            return "<circular reference>"
        next_seen = _seen | {obj_id}
        try:
            elements = list(value)
        except Exception:  # noqa: BLE001
            return _safe_str(value)
        return [
            _make_json_safe(item, _depth=_depth + 1, _seen=next_seen)
            for item in elements
        ]

    obj_id = id(value)
    if obj_id in _seen:
        return "<circular reference>"
    next_seen = _seen | {obj_id}

    try:
        encoded = jsonable_encoder(
            value,
            custom_encoder={
                BaseException: _safe_str,
                bytes: _decode_bytes,
                bytearray: _decode_bytes,
                memoryview: _decode_bytes,
                Decimal: _encode_decimal,
            },
        )
    except Exception:  # noqa: BLE001
        return _safe_str(value)

    if encoded is value:
        return _safe_str(value)
    return _make_json_safe(encoded, _depth=_depth + 1, _seen=next_seen)


def _sanitize_validation_errors(errors: Any) -> list[dict[str, Any]]:
    """Safely convert Pydantic v2 validation errors (including raw Exception ctx & NaN) to JSON."""
    return [_make_json_safe(dict(err)) for err in errors]


def register_exception_handlers(app: FastAPI) -> None:
    """Attach canonical JSON exception handlers to the FastAPI application."""

    @app.exception_handler(AppError)
    async def _handle_app_error(_request: Request, exc: AppError) -> JSONResponse:
        encoded_details = _make_json_safe(exc.details)
        return JSONResponse(
            status_code=exc.status_code,
            content=build_error_payload(exc.code, exc.message, encoded_details),
        )

    @app.exception_handler(RequestValidationError)
    async def _handle_validation_error(
        _request: Request,
        exc: RequestValidationError,
    ) -> JSONResponse:
        details = {"errors": _sanitize_validation_errors(exc.errors())}
        return JSONResponse(
            status_code=422,
            content=build_error_payload(
                "VALIDATION_ERROR",
                "輸入資料格式有誤，請檢查欄位內容",
                details,
            ),
        )

    @app.exception_handler(StarletteHTTPException)
    async def _handle_http_exception(
        _request: Request,
        exc: StarletteHTTPException,
    ) -> JSONResponse:
        default_code, default_message = _HTTP_STATUS_DEFAULTS.get(
            exc.status_code,
            (f"HTTP_{exc.status_code}", "請求處理失敗"),
        )
        code = default_code
        message = default_message
        details: dict[str, Any] = {}

        if isinstance(exc.detail, dict):
            code = _safe_str(exc.detail.get("code") or default_code)
            message = _safe_str(exc.detail.get("message") or default_message)
            raw_details = exc.detail.get("details")
            if isinstance(raw_details, dict):
                details = raw_details
        elif (
            isinstance(exc.detail, str)
            and exc.detail.strip()
            and exc.detail not in _GENERIC_STARLETTE_MESSAGES
        ):
            message = _sanitize_str(exc.detail)

        encoded_details = _make_json_safe(details)
        return JSONResponse(
            status_code=exc.status_code,
            content=build_error_payload(code, message, encoded_details),
            headers=exc.headers,
        )

    @app.exception_handler(Exception)
    async def _handle_unhandled_exception(
        request: Request,
        _exc: Exception,
    ) -> JSONResponse:
        logger.exception("Unhandled exception on %s %s", request.method, request.url.path)
        return JSONResponse(
            status_code=500,
            content=build_error_payload(
                "INTERNAL_SERVER_ERROR",
                "系統發生未預期錯誤，請稍後再試",
                {},
            ),
        )
