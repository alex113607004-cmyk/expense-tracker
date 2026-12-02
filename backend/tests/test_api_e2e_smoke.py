"""Integration tests covering email parsing, ingestion, reconciliation, analytics, and Gmail safety."""

from __future__ import annotations

import os
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import load_settings
from app.main import create_app


def _make_client(tmp_path: Path) -> TestClient:
    settings = load_settings(
        data_dir=tmp_path / "data",
        enable_poller=False,
    )
    app = create_app(settings)
    return TestClient(app)


def test_email_paste_and_reconcile_end_to_end(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.delenv("GMAIL_TOKEN_FILE", raising=False)
    with _make_client(tmp_path) as client:
        # 1. Seed two expenses directly into DB
        db = client.app.state.db
        with db.transaction() as conn:
            conn.execute(
                """
                INSERT INTO expenses (
                    source_key, sheet_row_number, submitted_at, expense_date,
                    category, item, amount, currency, payment_method, note,
                    content_hash, first_synced_at, last_synced_at
                ) VALUES
                ('ts:2026-11-20T12:00:00+08:00', 2, '2026-11-20T12:00:00+08:00', '2026-11-20',
                 '飲食', '熊貓外送午餐', 350, 'TWD', '信用卡', 'foodpanda', 'h1',
                 '2026-11-20T12:01:00+08:00', '2026-11-20T12:01:00+08:00'),
                ('ts:2026-11-21T09:00:00+08:00', 3, '2026-11-21T09:00:00+08:00', '2026-11-21',
                 '飲食', '咖啡', 85, 'TWD', '現金', '7-11', 'h2',
                 '2026-11-21T09:01:00+08:00', '2026-11-21T09:01:00+08:00')
                """
            )

        # 2. Analytics summary & date range validation
        bad = client.get("/api/analytics/summary?startDate=2026-11-25&endDate=2026-11-20")
        assert bad.status_code == 400
        assert bad.json()["error"]["code"] == "INVALID_DATE_RANGE"

        summary = client.get("/api/analytics/summary")
        assert summary.status_code == 200
        sdata = summary.json()
        assert sdata["kpis"]["filteredTotal"] == 435.0
        assert sdata["kpis"]["count"] == 2

        # 3. Paste a Taiwan e-invoice / receipt for foodpanda
        paste = client.post(
            "/api/emails/import/paste",
            json={
                "subject": "富胖達股份有限公司 電子發票開立通知",
                "sender": "invoice@foodpanda.tw",
                "content": "發票號碼：AB-12345678\n開立日期：115/11/20\n統一編號：53798123\n總計：NT$ 350 元\n信用卡末四碼：4321",
                "dryRun": False,
            },
        )
        assert paste.status_code == 200
        pdata = paste.json()
        assert pdata["parsed"]["docType"] == "e_invoice"
        assert pdata["parsed"]["invoiceNumber"] == "AB-12345678"
        assert pdata["parsed"]["txDate"] == "2026-11-20"
        assert pdata["parsed"]["amount"] == 350.0
        assert pdata["parsed"]["merchantNorm"] == "foodpanda"
        assert pdata["newSuggestionsCount"] >= 1

        # 4. Confirm the suggested reconciliation
        recons = client.get("/api/reconciliations").json()
        assert len(recons["pairs"]) >= 1
        recon_id = recons["pairs"][0]["reconciliation"]["id"]
        assert recons["pairs"][0]["reconciliation"]["score"] >= 80

        confirmed = client.post(f"/api/reconciliations/{recon_id}/confirm")
        assert confirmed.status_code == 200
        assert confirmed.json()["reconciliation"]["status"] == "matched"

        # 5. CSV export includes UTF-8 BOM
        csv_res = client.get("/api/expenses/export.csv")
        assert csv_res.status_code == 200
        assert csv_res.content.startswith(b"\xef\xbb\xbf")
        assert "熊貓外送午餐" in csv_res.text

        # 6. Gmail disconnected safety gate
        gm_status = client.get("/api/settings/gmail/status")
        assert gm_status.status_code == 200
        assert gm_status.json()["connected"] is False

        gm_sync = client.post("/api/settings/gmail/sync")
        assert gm_sync.status_code == 400
        assert gm_sync.json()["error"]["code"] == "GMAIL_NOT_CONNECTED"
