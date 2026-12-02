"""Pluggable Gmail CLI adapter — strictly gated on active plugin connection."""

from __future__ import annotations

import json
import subprocess

from app.core.config import is_gmail_connected
from app.core.errors import AppError
from app.core.time_utils import now_iso
from app.db.database import Database
from app.models.schemas import GmailStatusResponse, ImapSyncResponse
from app.services.email_ingest import _save_parsed_email
from app.services.email_parser import load_alias_map, parse_email_content
from app.services.reconciler import run_reconciliation

GMAIL_BIN = "/opt/antigravity/bin/gmail"


def get_gmail_status() -> GmailStatusResponse:
    """Return Gmail connection status without ever invoking the unconnected CLI."""
    if is_gmail_connected():
        return GmailStatusResponse(
            connected=True,
            message="已連接 Gmail 外掛，可直接同步信箱內的收據、發票與銀行通知。",
        )
    return GmailStatusResponse(
        connected=False,
        message="尚未連接 Gmail 外掛。您可使用檔案上傳、貼上信件內容或 IMAP 同步功能；若需直接連接 Gmail，請先在介面啟用 Gmail 外掛。",
    )


def sync_gmail(db: Database) -> ImapSyncResponse:
    """Sync receipt/invoice emails via Gmail CLI ONLY when plugin is connected."""
    if not is_gmail_connected():
        raise AppError(status_code=400, code="GMAIL_NOT_CONNECTED", message="尚未連接 Gmail 外掛，無法執行 Gmail 同步。請先連接 Gmail 外掛，或改用檔案上傳／IMAP 同步。")

    started_at = now_iso()
    with db.transaction() as tx:
        cur = tx.execute(
            "INSERT INTO sync_runs (source_type, trigger, status, started_at) VALUES ('gmail', 'manual', 'running', ?)",
            (started_at,),
        )
        run_id = int(cur.lastrowid)

    try:
        query = "發票 OR 收據 OR 消費通知 OR 刷卡通知 OR receipt OR invoice"
        proc = subprocess.run(
            [GMAIL_BIN, "readonly", "search", query, "--max", "50", "--json"],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.strip() or f"gmail CLI exited with {proc.returncode}")

        payload = json.loads(proc.stdout or "[]")
        items = payload if isinstance(payload, list) else payload.get("messages", [])
        alias_map = load_alias_map(db)
        imported_ids: list[int] = []
        dups = 0

        for item in items:
            if not isinstance(item, dict):
                continue
            parsed = parse_email_content(
                subject=str(item.get("subject") or ""),
                sender=str(item.get("from") or item.get("sender") or ""),
                received_at=item.get("date") or item.get("receivedAt"),
                raw_text=str(item.get("body") or item.get("snippet") or ""),
                raw_html=str(item.get("html") or ""),
                alias_map=alias_map,
            )
            dto, is_dup = _save_parsed_email(
                db,
                parsed,
                ingest_source="gmail",
                source_filename=None,
                message_id=item.get("messageId") or item.get("id"),
            )
            if is_dup:
                dups += 1
            elif dto is not None:
                imported_ids.append(dto.id)

        new_suggestions = 0
        if imported_ids:
            recon = run_reconciliation(db, email_ids=imported_ids)
            new_suggestions = recon.suggested + recon.discrepancies

        finished_at = now_iso()
        with db.transaction() as tx:
            tx.execute(
                "UPDATE sync_runs SET status = ?, rows_total = ?, rows_added = ?, finished_at = ? WHERE id = ?",
                ("success" if imported_ids else "no_change", len(items), len(imported_ids), finished_at, run_id),
            )

        return ImapSyncResponse(
            fetched=len(items),
            imported=len(imported_ids),
            duplicates_skipped=dups,
            new_suggestions=new_suggestions,
        )
    except Exception as exc:
        finished_at = now_iso()
        with db.transaction() as tx:
            tx.execute(
                "UPDATE sync_runs SET status = 'error', error_message = ?, finished_at = ? WHERE id = ?",
                (str(exc), finished_at, run_id),
            )
        raise AppError(status_code=502, code="GMAIL_SYNC_FAILED", message=f"Gmail 同步失敗：{exc}") from exc
