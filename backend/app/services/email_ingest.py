"""Multi-format email ingestion (.eml, .mbox, .html, .txt, .json, raw paste) with deduplication."""

from __future__ import annotations

import email
import email.policy
import hashlib
import json
import mailbox
import os
import tempfile
from pathlib import Path
from typing import Any

from app.core.errors import AppError
from app.core.time_utils import now_iso
from app.db.database import Database
from app.models.schemas import (
    EmailImportFailedItem,
    EmailImportFilesResponse,
    EmailPasteResponse,
    EmailRecordDTO,
    ParsedEmailPreview,
)
from app.services.email_parser import (
    ParsedEmail,
    load_alias_map,
    parse_email_content,
)
from app.services.reconciler import email_row_to_dto, run_reconciliation

SUPPORTED_EXTENSIONS = {".eml", ".mbox", ".html", ".htm", ".txt", ".json"}


def _compute_dedup_key(
    *,
    message_id: str | None,
    sender: str,
    subject: str,
    received_at: str | None,
    raw_text: str,
    raw_html: str,
) -> str:
    if message_id and message_id.strip():
        cleaned = message_id.strip().lower()
        return f"msgid:{cleaned}"
    basis = "|".join(
        [
            sender.strip().lower(),
            subject.strip().lower(),
            (received_at or "").strip(),
            raw_text.strip()[:2000],
            raw_html.strip()[:2000],
        ]
    )
    digest = hashlib.sha256(basis.encode("utf-8", errors="ignore")).hexdigest()
    return f"sha256:{digest}"


def _extract_eml_parts(msg: email.message.Message) -> tuple[str, str, str, str | None, str | None, str]:
    subject = str(msg.get("Subject", "") or "")
    sender = str(msg.get("From", "") or "")
    received_at = str(msg.get("Date", "") or "") or None
    message_id = str(msg.get("Message-ID", "") or "").strip() or None

    text_parts: list[str] = []
    html_parts: list[str] = []

    if msg.is_multipart():
        for part in msg.walk():
            ctype = (part.get_content_type() or "").lower()
            disp = str(part.get("Content-Disposition") or "").lower()
            if "attachment" in disp:
                continue
            try:
                payload = part.get_payload(decode=True)
            except Exception:
                payload = None
            if payload is None:
                continue
            charset = part.get_content_charset() or "utf-8"
            try:
                decoded = payload.decode(charset, errors="replace")
            except LookupError:
                decoded = payload.decode("utf-8", errors="replace")
            if ctype == "text/plain":
                text_parts.append(decoded)
            elif ctype == "text/html":
                html_parts.append(decoded)
    else:
        ctype = (msg.get_content_type() or "").lower()
        payload = msg.get_payload(decode=True)
        if isinstance(payload, bytes):
            charset = msg.get_content_charset() or "utf-8"
            try:
                decoded = payload.decode(charset, errors="replace")
            except LookupError:
                decoded = payload.decode("utf-8", errors="replace")
        else:
            decoded = str(msg.get_payload() or "")
        if ctype == "text/html":
            html_parts.append(decoded)
        else:
            text_parts.append(decoded)

    return subject, sender, "\n".join(text_parts), received_at, message_id, "\n".join(html_parts)


def _save_parsed_email(
    db: Database,
    parsed: ParsedEmail,
    *,
    ingest_source: str,
    source_filename: str | None,
    message_id: str | None,
) -> tuple[EmailRecordDTO | None, bool]:
    """Insert a ParsedEmail into email_records. Returns (dto, is_duplicate)."""
    dedup_key = _compute_dedup_key(
        message_id=message_id,
        sender=parsed.sender,
        subject=parsed.subject,
        received_at=parsed.received_at,
        raw_text=parsed.raw_text,
        raw_html=parsed.raw_html,
    )
    existing = db.fetch_one("SELECT id FROM email_records WHERE dedup_key = ?", (dedup_key,))
    if existing is not None:
        return None, True

    ts = now_iso()
    with db.transaction() as conn:
        cur = conn.execute(
            """
            INSERT INTO email_records (
                dedup_key, ingest_source, source_filename, message_id,
                sender, subject, received_at, doc_type, tx_date,
                amount, currency, original_amount, original_currency,
                merchant_raw, merchant_norm, invoice_number, seller_tax_id,
                bank_name, card_last4, payment_hint, order_id,
                parse_confidence, extracted_json, raw_text, raw_html,
                is_ignored, manually_edited, created_at, updated_at
            ) VALUES (
                ?, ?, ?, ?,
                ?, ?, ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?, ?, ?,
                ?, ?, ?, ?,
                0, 0, ?, ?
            )
            """,
            (
                dedup_key,
                ingest_source,
                source_filename,
                message_id,
                parsed.sender,
                parsed.subject,
                parsed.received_at,
                parsed.doc_type,
                parsed.tx_date,
                parsed.amount,
                parsed.currency,
                parsed.original_amount,
                parsed.original_currency,
                parsed.merchant_raw,
                parsed.merchant_norm,
                parsed.invoice_number,
                parsed.seller_tax_id,
                parsed.bank_name,
                parsed.card_last4,
                parsed.payment_hint,
                parsed.order_id,
                parsed.parse_confidence,
                parsed.extracted_json,
                parsed.raw_text,
                parsed.raw_html,
                ts,
                ts,
            ),
        )
        new_id = int(cur.lastrowid)
        row = conn.execute("SELECT * FROM email_records WHERE id = ?", (new_id,)).fetchone()
    assert row is not None
    return email_row_to_dto(db, row), False


def ingest_eml_bytes(
    db: Database,
    raw_bytes: bytes,
    *,
    ingest_source: str = "upload_eml",
    source_filename: str | None = None,
    alias_map: dict[str, str] | None = None,
) -> tuple[EmailRecordDTO | None, bool]:
    aliases = alias_map if alias_map is not None else load_alias_map(db)
    msg = email.message_from_bytes(raw_bytes, policy=email.policy.default)
    subject, sender, raw_text, received_at, message_id, raw_html = _extract_eml_parts(msg)
    parsed = parse_email_content(
        subject=subject,
        sender=sender,
        received_at=received_at,
        raw_text=raw_text,
        raw_html=raw_html,
        alias_map=aliases,
    )
    return _save_parsed_email(
        db,
        parsed,
        ingest_source=ingest_source,
        source_filename=source_filename,
        message_id=message_id,
    )


def _ingest_single_file(
    db: Database,
    filename: str,
    content: bytes,
    alias_map: dict[str, str],
) -> tuple[list[EmailRecordDTO], int]:
    ext = Path(filename).suffix.lower()
    if ext not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"不支援的檔案格式：{ext or '(無副檔名)'}")

    saved: list[EmailRecordDTO] = []
    dups = 0

    if ext == ".eml":
        dto, is_dup = ingest_eml_bytes(
            db, content, ingest_source="upload_eml", source_filename=filename, alias_map=alias_map
        )
        if is_dup:
            dups += 1
        elif dto:
            saved.append(dto)
        return saved, dups

    if ext == ".mbox":
        with tempfile.NamedTemporaryFile(suffix=".mbox", delete=False) as tmp:
            tmp.write(content)
            tmp_path = tmp.name
        try:
            mb = mailbox.mbox(tmp_path)
            try:
                for msg in mb:
                    dto, is_dup = ingest_eml_bytes(
                        db,
                        msg.as_bytes(),
                        ingest_source="upload_mbox",
                        source_filename=filename,
                        alias_map=alias_map,
                    )
                    if is_dup:
                        dups += 1
                    elif dto:
                        saved.append(dto)
            finally:
                mb.close()
        finally:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        return saved, dups

    text_content = content.decode("utf-8", errors="replace")

    if ext in (".html", ".htm"):
        parsed = parse_email_content(
            subject=Path(filename).stem,
            raw_html=text_content,
            alias_map=alias_map,
        )
        dto, is_dup = _save_parsed_email(
            db, parsed, ingest_source="upload_file", source_filename=filename, message_id=None
        )
        if is_dup:
            dups += 1
        elif dto:
            saved.append(dto)
        return saved, dups

    if ext == ".txt":
        parsed = parse_email_content(
            subject=Path(filename).stem,
            raw_text=text_content,
            alias_map=alias_map,
        )
        dto, is_dup = _save_parsed_email(
            db, parsed, ingest_source="upload_file", source_filename=filename, message_id=None
        )
        if is_dup:
            dups += 1
        elif dto:
            saved.append(dto)
        return saved, dups

    if ext == ".json":
        try:
            data = json.loads(text_content)
        except json.JSONDecodeError as exc:
            raise ValueError(f"JSON 格式錯誤：{exc}") from exc
        records: list[dict[str, Any]]
        if isinstance(data, list):
            records = [item for item in data if isinstance(item, dict)]
        elif isinstance(data, dict):
            if isinstance(data.get("emails"), list):
                records = [item for item in data["emails"] if isinstance(item, dict)]
            else:
                records = [data]
        else:
            raise ValueError("JSON 內容須為物件或物件陣列")

        for item in records:
            subject = str(item.get("subject") or "")
            sender = str(item.get("sender") or item.get("from") or "")
            received_at = item.get("receivedAt") or item.get("received_at") or item.get("date")
            raw_text = str(item.get("rawText") or item.get("raw_text") or item.get("text") or item.get("body") or item.get("content") or "")
            raw_html = str(item.get("rawHtml") or item.get("raw_html") or item.get("html") or "")
            message_id = item.get("messageId") or item.get("message_id")
            parsed = parse_email_content(
                subject=subject,
                sender=sender,
                received_at=str(received_at) if received_at else None,
                raw_text=raw_text,
                raw_html=raw_html,
                alias_map=alias_map,
            )
            dto, is_dup = _save_parsed_email(
                db,
                parsed,
                ingest_source="json_import",
                source_filename=filename,
                message_id=str(message_id) if message_id else None,
            )
            if is_dup:
                dups += 1
            elif dto:
                saved.append(dto)
        return saved, dups

    raise ValueError(f"不支援的檔案格式：{ext}")


def ingest_files(
    db: Database,
    files: list[tuple[str, bytes]],
) -> EmailImportFilesResponse:
    if not files:
        raise AppError(status_code=400, code="NO_FILES_PROVIDED", message="請至少上傳一個憑證檔案")

    alias_map = load_alias_map(db)
    imported_emails: list[EmailRecordDTO] = []
    duplicates_skipped = 0
    failed_files: list[EmailImportFailedItem] = []

    for filename, content in files:
        try:
            saved, dups = _ingest_single_file(db, filename, content, alias_map)
            imported_emails.extend(saved)
            duplicates_skipped += dups
        except Exception as exc:
            failed_files.append(EmailImportFailedItem(filename=filename, error=str(exc)))

    new_suggestions = 0
    if imported_emails:
        res = run_reconciliation(db, email_ids=[e.id for e in imported_emails])
        new_suggestions = res.suggested + res.discrepancies
        # Refresh statuses on returned DTOs
        refreshed: list[EmailRecordDTO] = []
        for em in imported_emails:
            row = db.fetch_one("SELECT * FROM email_records WHERE id = ?", (em.id,))
            if row is not None:
                refreshed.append(email_row_to_dto(db, row))
        imported_emails = refreshed

    return EmailImportFilesResponse(
        imported=len(imported_emails),
        duplicates_skipped=duplicates_skipped,
        failed=len(failed_files),
        failed_files=failed_files,
        emails=imported_emails,
        new_suggestions_count=new_suggestions,
    )


def ingest_paste(
    db: Database,
    *,
    content: str,
    subject: str | None = None,
    sender: str | None = None,
    received_at: str | None = None,
    dry_run: bool = False,
) -> EmailPasteResponse:
    alias_map = load_alias_map(db)
    is_html = "<html" in content.lower() or "<body" in content.lower() or "<table" in content.lower() or "<div" in content.lower()
    parsed = parse_email_content(
        subject=subject or "",
        sender=sender or "",
        received_at=received_at,
        raw_text="" if is_html else content,
        raw_html=content if is_html else "",
        alias_map=alias_map,
    )
    preview = ParsedEmailPreview(
        sender=parsed.sender,
        subject=parsed.subject,
        received_at=parsed.received_at,
        doc_type=parsed.doc_type,  # type: ignore[arg-type]
        tx_date=parsed.tx_date,
        amount=parsed.amount,
        currency=parsed.currency,
        original_amount=parsed.original_amount,
        original_currency=parsed.original_currency,
        merchant_raw=parsed.merchant_raw,
        merchant_norm=parsed.merchant_norm,
        invoice_number=parsed.invoice_number,
        seller_tax_id=parsed.seller_tax_id,
        bank_name=parsed.bank_name,
        card_last4=parsed.card_last4,
        payment_hint=parsed.payment_hint,
        order_id=parsed.order_id,
        parse_confidence=parsed.parse_confidence,
    )

    if dry_run:
        return EmailPasteResponse(parsed=preview, saved_email=None, duplicate=False, new_suggestions_count=0)

    dto, is_dup = _save_parsed_email(
        db, parsed, ingest_source="paste", source_filename=None, message_id=None
    )
    if is_dup or dto is None:
        return EmailPasteResponse(parsed=preview, saved_email=None, duplicate=True, new_suggestions_count=0)

    res = run_reconciliation(db, email_ids=[dto.id])
    row = db.fetch_one("SELECT * FROM email_records WHERE id = ?", (dto.id,))
    saved_dto = email_row_to_dto(db, row) if row is not None else dto
    return EmailPasteResponse(
        parsed=preview,
        saved_email=saved_dto,
        duplicate=False,
        new_suggestions_count=res.suggested + res.discrepancies,
    )
