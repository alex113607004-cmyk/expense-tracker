"""IMAP SSL mailbox account management, connectivity test, and incremental sync."""

from __future__ import annotations

import imaplib
import json
import re
from datetime import timedelta
from pathlib import Path
from typing import Any

from app.core.crypto import decrypt_secret, encrypt_secret
from app.core.errors import AppError
from app.core.time_utils import now_iso, now_taipei
from app.db.database import Database
from app.models.schemas import (
    ImapAccountCreateRequest,
    ImapAccountDTO,
    ImapAccountPatchRequest,
    ImapSyncResponse,
    ImapTestResponse,
)
from app.services.email_ingest import ingest_eml_bytes
from app.services.email_parser import load_alias_map
from app.services.reconciler import run_reconciliation

IMAP_TIMEOUT_SEC = 15


def list_imap_accounts(db: Database) -> list[ImapAccountDTO]:
    rows = db.fetch_all("SELECT * FROM imap_accounts ORDER BY id DESC")
    return [ImapAccountDTO.model_validate(dict(r)) for r in rows]


def create_imap_account(
    db: Database,
    key_path: Path,
    payload: ImapAccountCreateRequest,
) -> ImapAccountDTO:
    encrypted = encrypt_secret(payload.password, key_path)
    ts = now_iso()
    folders = [f.strip() for f in payload.folders if f.strip()] or ["INBOX"]
    with db.transaction() as conn:
        cur = conn.execute(
            """
            INSERT INTO imap_accounts (
                label, host, port, secure, username, password_encrypted,
                folders_json, lookback_days, subject_keywords,
                last_uid, last_synced_at, enabled, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0, NULL, ?, ?, ?)
            """,
            (
                payload.label.strip(),
                payload.host.strip(),
                payload.port,
                1 if payload.secure else 0,
                payload.username.strip(),
                encrypted,
                json.dumps(folders, ensure_ascii=False),
                payload.lookback_days,
                payload.subject_keywords.strip(),
                1 if payload.enabled else 0,
                ts,
                ts,
            ),
        )
        new_id = int(cur.lastrowid)
        row = conn.execute("SELECT * FROM imap_accounts WHERE id = ?", (new_id,)).fetchone()
    assert row is not None
    return ImapAccountDTO.model_validate(dict(row))


def update_imap_account(
    db: Database,
    key_path: Path,
    account_id: int,
    payload: ImapAccountPatchRequest,
) -> ImapAccountDTO:
    existing = db.fetch_one("SELECT * FROM imap_accounts WHERE id = ?", (account_id,))
    if existing is None:
        raise AppError(status_code=404, code="IMAP_ACCOUNT_NOT_FOUND", message="找不到指定的 IMAP 信箱設定")

    updates: dict[str, Any] = {"updated_at": now_iso()}
    if payload.label is not None:
        updates["label"] = payload.label.strip()
    if payload.host is not None:
        updates["host"] = payload.host.strip()
    if payload.port is not None:
        updates["port"] = payload.port
    if payload.secure is not None:
        updates["secure"] = 1 if payload.secure else 0
    if payload.username is not None:
        updates["username"] = payload.username.strip()
    if payload.password is not None:
        updates["password_encrypted"] = encrypt_secret(payload.password, key_path)
    if payload.folders is not None:
        folders = [f.strip() for f in payload.folders if f.strip()] or ["INBOX"]
        updates["folders_json"] = json.dumps(folders, ensure_ascii=False)
    if payload.lookback_days is not None:
        updates["lookback_days"] = payload.lookback_days
    if payload.subject_keywords is not None:
        updates["subject_keywords"] = payload.subject_keywords.strip()
    if payload.enabled is not None:
        updates["enabled"] = 1 if payload.enabled else 0

    set_clause = ", ".join(f"{k} = ?" for k in updates)
    params = list(updates.values()) + [account_id]
    with db.transaction() as conn:
        conn.execute(f"UPDATE imap_accounts SET {set_clause} WHERE id = ?", params)
        row = conn.execute("SELECT * FROM imap_accounts WHERE id = ?", (account_id,)).fetchone()
    assert row is not None
    return ImapAccountDTO.model_validate(dict(row))


def delete_imap_account(db: Database, account_id: int) -> None:
    existing = db.fetch_one("SELECT id FROM imap_accounts WHERE id = ?", (account_id,))
    if existing is None:
        raise AppError(status_code=404, code="IMAP_ACCOUNT_NOT_FOUND", message="找不到指定的 IMAP 信箱設定")
    with db.transaction() as conn:
        conn.execute("DELETE FROM imap_accounts WHERE id = ?", (account_id,))


def _open_imap(host: str, port: int, secure: bool) -> imaplib.IMAP4:
    if secure:
        return imaplib.IMAP4_SSL(host, port, timeout=IMAP_TIMEOUT_SEC)
    return imaplib.IMAP4(host, port, timeout=IMAP_TIMEOUT_SEC)


def _parse_folder_name(raw_line: bytes | str) -> str | None:
    line = raw_line.decode("utf-8", errors="replace") if isinstance(raw_line, bytes) else raw_line
    m = re.search(r'"([^"]+)"\s*$', line)
    if m:
        return m.group(1)
    parts = line.rsplit(" ", 1)
    return parts[-1].strip('"') if parts else None


def test_imap_account(db: Database, key_path: Path, account_id: int) -> ImapTestResponse:
    row = db.fetch_one("SELECT * FROM imap_accounts WHERE id = ?", (account_id,))
    if row is None:
        raise AppError(status_code=404, code="IMAP_ACCOUNT_NOT_FOUND", message="找不到指定的 IMAP 信箱設定")

    password = decrypt_secret(row["password_encrypted"], key_path)
    conn: imaplib.IMAP4 | None = None
    try:
        conn = _open_imap(row["host"], int(row["port"]), bool(row["secure"]))
        conn.login(row["username"], password)
        status, raw_folders = conn.list()
        folders: list[str] = []
        if status == "OK" and raw_folders:
            for item in raw_folders:
                if item:
                    name = _parse_folder_name(item)
                    if name:
                        folders.append(name)

        msg_count = 0
        sel_status, sel_data = conn.select("INBOX", readonly=True)
        if sel_status == "OK" and sel_data and sel_data[0]:
            try:
                msg_count = int(sel_data[0].decode("ascii", errors="ignore").strip())
            except ValueError:
                msg_count = 0

        return ImapTestResponse(ok=True, folders=folders or ["INBOX"], message_count=msg_count)
    except Exception as exc:
        return ImapTestResponse(ok=False, folders=[], message_count=0, error=f"IMAP 連線失敗：{exc}")
    finally:
        if conn is not None:
            try:
                conn.logout()
            except Exception:
                pass


def sync_imap_account(db: Database, key_path: Path, account_id: int) -> ImapSyncResponse:
    row = db.fetch_one("SELECT * FROM imap_accounts WHERE id = ?", (account_id,))
    if row is None:
        raise AppError(status_code=404, code="IMAP_ACCOUNT_NOT_FOUND", message="找不到指定的 IMAP 信箱設定")

    password = decrypt_secret(row["password_encrypted"], key_path)
    folders = json.loads(row["folders_json"] or '["INBOX"]')
    if not isinstance(folders, list) or not folders:
        folders = ["INBOX"]
    lookback_days = int(row["lookback_days"] or 60)
    last_uid = int(row["last_uid"] or 0)
    keywords = [k.strip().lower() for k in str(row["subject_keywords"] or "").split(",") if k.strip()]

    started_at = now_iso()
    with db.transaction() as tx:
        cur = tx.execute(
            """
            INSERT INTO sync_runs (source_type, trigger, status, started_at)
            VALUES ('imap', 'manual', 'running', ?)
            """,
            (started_at,),
        )
        run_id = int(cur.lastrowid)

    fetched = 0
    imported_ids: list[int] = []
    duplicates_skipped = 0
    max_uid = last_uid
    alias_map = load_alias_map(db)
    conn: imaplib.IMAP4 | None = None

    try:
        conn = _open_imap(row["host"], int(row["port"]), bool(row["secure"]))
        conn.login(row["username"], password)
        since_date = (now_taipei() - timedelta(days=lookback_days)).strftime("%d-%b-%Y")

        for folder in folders:
            sel_status, _ = conn.select(folder, readonly=True)
            if sel_status != "OK":
                continue
            search_criteria = f"(SINCE {since_date})"
            status, data = conn.uid("SEARCH", None, search_criteria)
            if status != "OK" or not data or not data[0]:
                continue
            uid_list = [int(u) for u in data[0].split() if u.isdigit()]
            for uid in uid_list:
                if uid <= last_uid:
                    continue
                f_status, msg_data = conn.uid("FETCH", str(uid), "(RFC822)")
                if f_status != "OK" or not msg_data:
                    continue
                raw_bytes = None
                for part in msg_data:
                    if isinstance(part, tuple) and len(part) >= 2 and isinstance(part[1], bytes):
                        raw_bytes = part[1]
                        break
                if raw_bytes is None:
                    continue
                fetched += 1
                if uid > max_uid:
                    max_uid = uid

                if keywords:
                    header_preview = raw_bytes[:4096].decode("utf-8", errors="ignore").lower()
                    if not any(kw in header_preview for kw in keywords):
                        continue

                dto, is_dup = ingest_eml_bytes(
                    db,
                    raw_bytes,
                    ingest_source="imap",
                    source_filename=f"{folder}:{uid}",
                    alias_map=alias_map,
                )
                if is_dup:
                    duplicates_skipped += 1
                elif dto is not None:
                    imported_ids.append(dto.id)

        new_suggestions = 0
        if imported_ids:
            recon_res = run_reconciliation(db, email_ids=imported_ids)
            new_suggestions = recon_res.suggested + recon_res.discrepancies

        finished_at = now_iso()
        with db.transaction() as tx:
            tx.execute(
                "UPDATE imap_accounts SET last_uid = ?, last_synced_at = ?, updated_at = ? WHERE id = ?",
                (max_uid, finished_at, finished_at, account_id),
            )
            tx.execute(
                """
                UPDATE sync_runs
                SET status = ?, rows_total = ?, rows_added = ?, finished_at = ?
                WHERE id = ?
                """,
                ("success" if imported_ids else "no_change", fetched, len(imported_ids), finished_at, run_id),
            )

        return ImapSyncResponse(
            fetched=fetched,
            imported=len(imported_ids),
            duplicates_skipped=duplicates_skipped,
            new_suggestions=new_suggestions,
        )
    except Exception as exc:
        finished_at = now_iso()
        with db.transaction() as tx:
            tx.execute(
                "UPDATE sync_runs SET status = 'error', error_message = ?, finished_at = ? WHERE id = ?",
                (str(exc), finished_at, run_id),
            )
        raise AppError(status_code=502, code="IMAP_SYNC_FAILED", message=f"IMAP 同步失敗：{exc}") from exc
    finally:
        if conn is not None:
            try:
                conn.logout()
            except Exception:
                pass
