"""Comprehensive M1 foundation test suite (F1 & F2)."""

from __future__ import annotations

import asyncio
import base64
import importlib
import importlib.machinery
import importlib.util
import json
import os
import sqlite3
import stat
import subprocess
import sys
import threading
import time
import types
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError, field_validator
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.config import (
    DEFAULT_SHEET_ID,
    DEFAULT_TARGET_TAB,
    Settings,
    is_gmail_connected,
    load_settings,
)
from app.core.crypto import (
    CryptoError,
    SecretBox,
    decrypt_secret,
    encrypt_secret,
    load_or_create_key,
    mask_secret,
)
from app.core.errors import AppError
from app.core.time_utils import (
    TAIPEI_TZ,
    excel_serial_to_date,
    excel_serial_to_datetime,
    excel_serial_to_iso_date,
    excel_serial_to_iso_datetime,
    extract_roc_date,
    format_iso_datetime,
    normalize_excel_date,
    now_iso,
    now_taipei,
    parse_iso_date,
    parse_roc_date,
    validate_date_range,
)
from app.db.database import Database
from app.db.seed import BUILTIN_MERCHANT_ALIASES, normalize_alias_key, seed_defaults
from app.main import create_app
from app.models.schemas import (
    AnalyticsFacets,
    AnalyticsKpis,
    AnalyticsSummaryResponse,
    BreakdownItem,
    CamelModel,
    EmailPasteRequest,
    EmailRecordDTO,
    ErrorDetail,
    ErrorResponse,
    ExpenseBatchExemptRequest,
    ExpenseDTO,
    ExpenseExemptRequest,
    HealthResponse,
    ImapAccountCreateRequest,
    ImapAccountDTO,
    MatchingRulesDTO,
    MatchingRulesPatchRequest,
    MerchantAliasDTO,
    ReconciliationDTO,
    ReconciliationPairRequest,
    StatusCounts,
    SyncConfigPatchRequest,
    SyncStatusResponse,
    TimeSeriesPoint,
)
from app.routers.health import check_gdrive_logged_in
from tests.conftest import assert_error_envelope


# =============================================================================
# Group 1 — SQLite Schema, WAL, Foreign Keys, Cascades & Constraints
# =============================================================================
def test_all_seven_tables_and_indexes_exist(test_db: Database) -> None:
    tables = {
        row["name"]
        for row in test_db.fetch_all(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )
    }
    expected_tables = {
        "sync_runs",
        "expenses",
        "email_records",
        "reconciliations",
        "merchant_aliases",
        "imap_accounts",
        "app_settings",
        "schema_migrations",
    }
    assert tables == expected_tables

    indexes = {
        row["name"]
        for row in test_db.fetch_all(
            "SELECT name FROM sqlite_master WHERE type='index' AND name NOT LIKE 'sqlite_%'"
        )
    }
    expected_indexes = {
        "idx_sync_runs_source_started",
        "idx_sync_runs_started",
        "idx_expenses_date",
        "idx_expenses_category",
        "idx_expenses_payment",
        "idx_expenses_is_deleted",
        "idx_expenses_last_sync_run",
        "idx_emails_tx_date",
        "idx_emails_amount",
        "idx_emails_doc_type",
        "idx_emails_is_ignored",
        "idx_emails_invoice_number",
        "idx_recon_expense_status",
        "idx_recon_email_status",
        "idx_recon_status_updated",
        "idx_merchant_aliases_canonical",
        "idx_imap_accounts_enabled",
    }
    assert expected_indexes.issubset(indexes)

    migrations = test_db.fetch_all("SELECT version, name FROM schema_migrations")
    assert [(m["version"], m["name"]) for m in migrations] == [(1, "001_initial_schema")]


def test_wal_mode_pragmas_and_foreign_keys(test_db: Database) -> None:
    with test_db.connection() as conn:
        journal_mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
        foreign_keys = conn.execute("PRAGMA foreign_keys;").fetchone()[0]
        busy_timeout = conn.execute("PRAGMA busy_timeout;").fetchone()[0]
        row = conn.execute("SELECT 1 AS answer").fetchone()

    assert str(journal_mode).lower() == "wal"
    assert foreign_keys == 1
    assert busy_timeout == 5000
    assert isinstance(row, sqlite3.Row)
    assert row["answer"] == 1

    # Foreign key enforcement on invalid parent references
    ts = now_iso()
    with pytest.raises(sqlite3.IntegrityError), test_db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO reconciliations (
                expense_id, email_id, status, match_source, created_at, updated_at
            ) VALUES (99999, 99999, 'suggested', 'auto', ?, ?)
            """,
            (ts, ts),
        )

    with pytest.raises(sqlite3.IntegrityError), test_db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO expenses (
                source_key, expense_date, category, item, amount, content_hash,
                first_synced_at, last_synced_at, last_sync_run_id
            ) VALUES ('ts:bad-fk', '2026-11-24', '飲食', '咖啡', 120, 'h1', ?, ?, 99999)
            """,
            (ts, ts),
        )


def test_unique_check_constraints_defaults_and_cascades(test_db: Database) -> None:
    ts = now_iso()

    with test_db.transaction() as conn:
        run_id = conn.execute(
            """
            INSERT INTO sync_runs (source_type, trigger, status, started_at)
            VALUES ('google_sheet', 'manual', 'success', ?)
            """,
            (ts,),
        ).lastrowid
        exp_id = conn.execute(
            """
            INSERT INTO expenses (
                source_key, expense_date, category, item, amount, content_hash,
                first_synced_at, last_synced_at, last_sync_run_id
            ) VALUES ('ts:2026-11-24T12:00:00+08:00', '2026-11-24', '飲食', '午餐', 180, 'hash1', ?, ?, ?)
            """,
            (ts, ts, run_id),
        ).lastrowid
        email_id = conn.execute(
            """
            INSERT INTO email_records (
                dedup_key, ingest_source, created_at, updated_at
            ) VALUES ('msg:1', 'paste', ?, ?)
            """,
            (ts, ts),
        ).lastrowid
        recon_id = conn.execute(
            """
            INSERT INTO reconciliations (
                expense_id, email_id, status, match_source, score, created_at, updated_at
            ) VALUES (?, ?, 'matched', 'auto', 92.5, ?, ?)
            """,
            (exp_id, email_id, ts, ts),
        ).lastrowid
        imap_id = conn.execute(
            """
            INSERT INTO imap_accounts (
                label, host, username, password_encrypted, created_at, updated_at
            ) VALUES ('Gmail', 'imap.gmail.com', 'user@example.com', 'v1:enc', ?, ?)
            """,
            (ts, ts),
        ).lastrowid

    # Verify defaults
    exp = test_db.fetch_one("SELECT * FROM expenses WHERE id = ?", (exp_id,))
    assert exp["currency"] == "TWD"
    assert exp["payment_method"] == "未填寫"
    assert exp["note"] == ""
    assert exp["is_exempt"] == 0
    assert exp["needs_review"] == 0
    assert exp["is_deleted"] == 0

    email = test_db.fetch_one("SELECT * FROM email_records WHERE id = ?", (email_id,))
    assert email["doc_type"] == "unknown"
    assert email["is_ignored"] == 0
    assert email["manually_edited"] == 0

    imap = test_db.fetch_one("SELECT * FROM imap_accounts WHERE id = ?", (imap_id,))
    assert imap["port"] == 993
    assert imap["secure"] == 1
    assert imap["folders_json"] == '["INBOX"]'
    assert imap["lookback_days"] == 60

    # UNIQUE violations
    with pytest.raises(sqlite3.IntegrityError), test_db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO expenses (
                source_key, expense_date, category, item, amount, content_hash,
                first_synced_at, last_synced_at
            ) VALUES ('ts:2026-11-24T12:00:00+08:00', '2026-11-24', '飲食', '重複', 100, 'h2', ?, ?)
            """,
            (ts, ts),
        )

    with pytest.raises(sqlite3.IntegrityError), test_db.transaction() as conn:
        conn.execute(
            "INSERT INTO email_records (dedup_key, ingest_source, created_at, updated_at) VALUES ('msg:1', 'paste', ?, ?)",
            (ts, ts),
        )

    with pytest.raises(sqlite3.IntegrityError), test_db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO reconciliations (expense_id, email_id, status, match_source, created_at, updated_at)
            VALUES (?, ?, 'suggested', 'manual', ?, ?)
            """,
            (exp_id, email_id, ts, ts),
        )

    with pytest.raises(sqlite3.IntegrityError), test_db.transaction() as conn:
        conn.execute("INSERT INTO merchant_aliases (canonical, alias) VALUES ('foodpanda', '熊貓')")

    with pytest.raises(sqlite3.IntegrityError), test_db.transaction() as conn:
        conn.execute(
            "INSERT INTO app_settings (key, value_json, updated_at) VALUES ('sheet_id', '\"x\"', ?)",
            (ts,),
        )

    # CHECK violations
    bad_statements = [
        (
            "INSERT INTO sync_runs (source_type, trigger, status, started_at) VALUES ('invalid', 'manual', 'success', ?)",
            (ts,),
        ),
        (
            "INSERT INTO sync_runs (source_type, trigger, status, started_at) VALUES ('google_sheet', 'cron', 'success', ?)",
            (ts,),
        ),
        (
            "INSERT INTO sync_runs (source_type, trigger, status, started_at) VALUES ('google_sheet', 'manual', 'ok', ?)",
            (ts,),
        ),
        (
            "INSERT INTO email_records (dedup_key, ingest_source, created_at, updated_at) VALUES ('msg:bad1', 'ftp', ?, ?)",
            (ts, ts),
        ),
        (
            "INSERT INTO email_records (dedup_key, ingest_source, doc_type, created_at, updated_at) VALUES ('msg:bad2', 'paste', 'pdf', ?, ?)",
            (ts, ts),
        ),
        (
            "INSERT INTO reconciliations (expense_id, email_id, status, match_source, score, created_at, updated_at) VALUES (?, ?, 'confirmed', 'auto', 50, ?, ?)",
            (exp_id, email_id, ts, ts),
        ),
        (
            "INSERT INTO reconciliations (expense_id, email_id, status, match_source, score, created_at, updated_at) VALUES (?, ?, 'suggested', 'ai', 50, ?, ?)",
            (exp_id, email_id, ts, ts),
        ),
        (
            "UPDATE reconciliations SET score = 150 WHERE id = ?",
            (recon_id,),
        ),
    ]
    for sql, params in bad_statements:
        with pytest.raises(sqlite3.IntegrityError), test_db.transaction() as conn:
            conn.execute(sql, params)

    # FK ON DELETE SET NULL: deleting sync_run preserves expense and clears last_sync_run_id
    with test_db.transaction() as conn:
        conn.execute("DELETE FROM sync_runs WHERE id = ?", (run_id,))
    exp_after_run_del = test_db.fetch_one("SELECT last_sync_run_id FROM expenses WHERE id = ?", (exp_id,))
    assert exp_after_run_del is not None
    assert exp_after_run_del["last_sync_run_id"] is None

    # FK ON DELETE CASCADE: deleting email_record cascades to reconciliations
    with test_db.transaction() as conn:
        conn.execute("DELETE FROM email_records WHERE id = ?", (email_id,))
    assert test_db.fetch_one("SELECT * FROM reconciliations WHERE id = ?", (recon_id,)) is None

    # FK ON DELETE CASCADE: deleting expense cascades to reconciliations
    with test_db.transaction() as conn:
        email2_id = conn.execute(
            "INSERT INTO email_records (dedup_key, ingest_source, created_at, updated_at) VALUES ('msg:2', 'paste', ?, ?)",
            (ts, ts),
        ).lastrowid
        recon2_id = conn.execute(
            "INSERT INTO reconciliations (expense_id, email_id, status, match_source, created_at, updated_at) VALUES (?, ?, 'suggested', 'auto', ?, ?)",
            (exp_id, email2_id, ts, ts),
        ).lastrowid
        conn.execute("DELETE FROM expenses WHERE id = ?", (exp_id,))
    assert test_db.fetch_one("SELECT * FROM reconciliations WHERE id = ?", (recon2_id,)) is None


def test_transaction_rollback_and_memory_savepoints(test_db: Database) -> None:
    with pytest.raises(RuntimeError, match="abort tx"), test_db.transaction() as conn:
        conn.execute(
            "INSERT INTO merchant_aliases (canonical, alias, is_builtin) VALUES ('custom_shop', 'rollback_alias', 0)"
        )
        raise RuntimeError("abort tx")

    assert test_db.fetch_one("SELECT * FROM merchant_aliases WHERE alias = 'rollback_alias'") is None

    # Verify :memory: Database works with nested transactions via SAVEPOINT
    mem_db = Database(":memory:")
    mem_db.initialize(run_seed=True)
    try:
        with mem_db.transaction() as outer:
            outer.execute("INSERT INTO merchant_aliases (canonical, alias, is_builtin) VALUES ('outer', 'outer_alias', 0)")
            with pytest.raises(ValueError), mem_db.transaction() as inner:
                inner.execute("INSERT INTO merchant_aliases (canonical, alias, is_builtin) VALUES ('inner', 'inner_alias', 0)")
                raise ValueError("inner rollback")
        assert mem_db.fetch_one("SELECT * FROM merchant_aliases WHERE alias = 'outer_alias'") is not None
        assert mem_db.fetch_one("SELECT * FROM merchant_aliases WHERE alias = 'inner_alias'") is None
    finally:
        mem_db.close()


def test_file_db_nested_transactions_savepoints_and_helpers_without_deadlock(
    test_db: Database,
) -> None:
    """File-based SQLite DB must reuse active per-thread tx connection for SAVEPOINTs and helpers."""
    assert not test_db.is_memory

    t0 = time.monotonic()
    with test_db.transaction() as outer:
        outer.execute(
            "INSERT INTO merchant_aliases (canonical, alias, is_builtin) "
            "VALUES ('file_outer', 'file_outer_alias', 0)"
        )
        # Same-thread read helpers see uncommitted writes inside active transaction
        visible = test_db.fetch_one(
            "SELECT canonical FROM merchant_aliases WHERE alias = 'file_outer_alias'"
        )
        assert visible is not None
        assert visible["canonical"] == "file_outer"

        # Calling db.set_setting() inside outer tx enters SAVEPOINT without deadlocking
        test_db.set_setting("poll_interval_sec", 45)
        assert test_db.get_setting("poll_interval_sec") == 45
        assert test_db.check_health() is True

        # Nested inner transaction rolls back ONLY its own savepoint on exception
        with pytest.raises(ValueError, match="inner file rollback"), test_db.transaction() as inner:
            assert inner is outer
            inner.execute(
                "INSERT INTO merchant_aliases (canonical, alias, is_builtin) "
                "VALUES ('file_inner', 'file_inner_alias', 0)"
            )
            raise ValueError("inner file rollback")

    elapsed = time.monotonic() - t0
    assert elapsed < 1.5, f"Nested file-DB transaction stalled for {elapsed:.2f}s"

    # Outer commit & set_setting preserved; inner savepoint rolled back
    assert test_db.fetch_one("SELECT * FROM merchant_aliases WHERE alias = 'file_outer_alias'") is not None
    assert test_db.fetch_one("SELECT * FROM merchant_aliases WHERE alias = 'file_inner_alias'") is None
    assert test_db.get_setting("poll_interval_sec") == 45
    assert test_db.check_health() is True

    # Outer rollback also rolls back nested set_setting() atomically
    with pytest.raises(RuntimeError, match="abort outer"), test_db.transaction():
        test_db.set_setting("poll_interval_sec", 99)
        assert test_db.get_setting("poll_interval_sec") == 99
        raise RuntimeError("abort outer")
    assert test_db.get_setting("poll_interval_sec") == 45

    # Concurrent threads maintain isolated per-thread transaction connections under WAL
    barrier = threading.Barrier(6)

    def _worker(idx: int) -> None:
        barrier.wait(timeout=5.0)
        with test_db.transaction() as tx:
            tx.execute(
                "INSERT INTO merchant_aliases (canonical, alias, is_builtin) VALUES (?, ?, 0)",
                (f"mt_canon_{idx}", f"mt_alias_{idx}"),
            )
            with pytest.raises(ValueError), test_db.transaction() as nested:
                nested.execute(
                    "INSERT INTO merchant_aliases (canonical, alias, is_builtin) VALUES (?, ?, 0)",
                    (f"mt_bad_{idx}", f"mt_bad_alias_{idx}"),
                )
                raise ValueError("nested rollback")
            assert (
                test_db.fetch_one(
                    "SELECT canonical FROM merchant_aliases WHERE alias = ?",
                    (f"mt_alias_{idx}",),
                )
                is not None
            )

    with ThreadPoolExecutor(max_workers=6) as pool:
        futures = [pool.submit(_worker, i) for i in range(6)]
        for fut in futures:
            fut.result(timeout=10.0)

    for i in range(6):
        assert test_db.fetch_one("SELECT 1 FROM merchant_aliases WHERE alias = ?", (f"mt_alias_{i}",)) is not None
        assert test_db.fetch_one("SELECT 1 FROM merchant_aliases WHERE alias = ?", (f"mt_bad_alias_{i}",)) is None


# =============================================================================
# Group 2 — Idempotent Initialization & Seeding
# =============================================================================
def test_seed_defaults_content_and_idempotency(test_db: Database) -> None:
    # Verify zero duplicate normalized aliases inside BUILTIN_MERCHANT_ALIASES definition
    seen: set[str] = set()
    for aliases in BUILTIN_MERCHANT_ALIASES.values():
        for raw_alias in aliases:
            norm = normalize_alias_key(raw_alias)
            assert norm, f"Empty alias found for {raw_alias!r}"
            assert norm not in seen, f"Duplicate built-in alias: {norm!r}"
            seen.add(norm)

    assert normalize_alias_key("  ７－１１  ") == "7-11"
    assert normalize_alias_key("ＯｐｅｎＡＩ   LLC") == "openai llc"

    # Verify default app_settings
    all_settings = test_db.get_all_settings()
    assert all_settings["sheet_id"] == DEFAULT_SHEET_ID
    assert all_settings["target_tab"] == DEFAULT_TARGET_TAB
    assert all_settings["auto_sync_enabled"] is True
    assert all_settings["poll_interval_sec"] == 30
    assert set(all_settings["matching_rules"].keys()) == {
        "dateWindowDays",
        "amountToleranceFixed",
        "amountTolerancePct",
        "autoSuggestMinScore",
        "discrepancyMinScore",
    }

    # Verify required user sheet merchants + common Taiwan merchants are seeded as is_builtin=1
    expected_alias_map = {
        "熊貓": "foodpanda",
        "蝦皮": "shopee",
        "7-11": "7-11",
        "麥當勞": "mcdonalds",
        "中油": "cpc",
        "openai": "openai",
        "21": "21plus",
        "costco": "costco",
        "迪卡儂": "decathlon",
        "貳樓": "second_floor",
        "淘寶": "taobao",
        "麻古": "macu",
        "ispo": "ispo",
        "八方雲集": "bafang",
        "全家": "familymart",
        "全聯": "pxmart",
        "uber eats": "ubereats",
        "星巴克": "starbucks",
        "屈臣氏": "watsons",
        "康是美": "cosmed",
        "line pay": "linepay",
        "街口": "jkopay",
        "momo": "momo",
        "pchome": "pchome",
        "博客來": "books",
        "台灣高鐵": "thsr",
        "台鐵": "tra",
        "悠遊卡": "easycard",
    }
    for alias, expected_canonical in expected_alias_map.items():
        row = test_db.fetch_one(
            "SELECT canonical, is_builtin FROM merchant_aliases WHERE alias = ?",
            (normalize_alias_key(alias),),
        )
        assert row is not None, f"Missing built-in alias: {alias}"
        assert row["canonical"] == expected_canonical
        assert row["is_builtin"] == 1

    initial_alias_count = test_db.fetch_one("SELECT COUNT(*) AS cnt FROM merchant_aliases")["cnt"]
    assert initial_alias_count == len(seen)

    # Modify setting & insert custom alias, then re-run initialize() and seed_defaults()
    test_db.set_setting("poll_interval_sec", 120)
    with test_db.transaction() as conn:
        conn.execute(
            "INSERT INTO merchant_aliases (canonical, alias, is_builtin) VALUES ('my_cafe', '樓下咖啡', 0)"
        )

    test_db.initialize(run_seed=True)
    result = seed_defaults(test_db)
    assert result == {"settings_inserted": 0, "aliases_inserted": 0}
    assert test_db.get_setting("poll_interval_sec") == 120
    assert (
        test_db.fetch_one("SELECT COUNT(*) AS cnt FROM merchant_aliases")["cnt"]
        == initial_alias_count + 1
    )
    assert test_db.fetch_one("SELECT * FROM merchant_aliases WHERE alias = '樓下咖啡'") is not None


# =============================================================================
# Group 3 — AES-256-GCM Secret Encryption (core/crypto.py)
# =============================================================================
def test_crypto_roundtrip_ascii_empty_unicode(tmp_data_dir: Path) -> None:
    box = SecretBox(tmp_data_dir)
    samples = [
        "my-gmail-app-password-16ch",
        "",
        "台灣密碼!@#🔒測試🎉",
    ]
    for plaintext in samples:
        token = box.encrypt(plaintext)
        assert token.startswith("v1:")
        assert len(token.split(":")) == 4
        if plaintext:
            assert plaintext not in token
        assert box.decrypt(token) == plaintext

    # Convenience wrappers & repr / mask
    wrapped = encrypt_secret("wrapper-secret", tmp_data_dir)
    assert decrypt_secret(wrapped, tmp_data_dir) == "wrapper-secret"
    assert repr(box) == f"SecretBox(key_path={tmp_data_dir / '.secret.key'})"
    assert mask_secret("abc") == "••••••••"
    assert mask_secret("") == ""
    assert mask_secret(None) == ""


def test_crypto_random_nonce_and_tamper_detection(tmp_data_dir: Path) -> None:
    box = SecretBox(tmp_data_dir)
    plaintext = "imap-super-secret"
    ct1 = box.encrypt(plaintext)
    ct2 = box.encrypt(plaintext)
    assert ct1 != ct2
    assert box.decrypt(ct1) == plaintext
    assert box.decrypt(ct2) == plaintext

    version, nonce_b64, tag_b64, body_b64 = ct1.split(":")

    # Tamper ciphertext body
    raw_body = bytearray(base64.b64decode(body_b64))
    raw_body[0] ^= 0xFF
    tampered_body = f"{version}:{nonce_b64}:{tag_b64}:{base64.b64encode(bytes(raw_body)).decode('ascii')}"
    with pytest.raises(CryptoError) as exc_info:
        box.decrypt(tampered_body)
    assert plaintext not in str(exc_info.value)

    # Tamper GCM auth tag
    raw_tag = bytearray(base64.b64decode(tag_b64))
    raw_tag[0] ^= 0x01
    tampered_tag = f"{version}:{nonce_b64}:{base64.b64encode(bytes(raw_tag)).decode('ascii')}:{body_b64}"
    with pytest.raises(CryptoError):
        box.decrypt(tampered_tag)

    # Malformed / truncated / wrong version tokens
    for bad_token in [
        "",
        "not-a-valid-token",
        f"v2:{nonce_b64}:{tag_b64}:{body_b64}",
        f"v1:short:{tag_b64}:{body_b64}",
        f"v1:{nonce_b64}:short:{body_b64}",
        f"v1:{nonce_b64}:{tag_b64}:!!!not-base64!!!",
    ]:
        with pytest.raises(CryptoError):
            box.decrypt(bad_token)


def test_crypto_key_file_permissions_persistence_and_isolation(tmp_data_dir: Path) -> None:
    box1 = SecretBox(tmp_data_dir)
    key_path = tmp_data_dir / ".secret.key"
    assert key_path.is_file()
    assert len(key_path.read_bytes()) == 32
    assert stat.S_IMODE(key_path.stat().st_mode) == 0o600

    # Relaxing permissions is automatically repaired on next key load
    os.chmod(key_path, 0o644)
    assert stat.S_IMODE(key_path.stat().st_mode) == 0o644
    reloaded = load_or_create_key(tmp_data_dir)
    assert len(reloaded) == 32
    assert stat.S_IMODE(key_path.stat().st_mode) == 0o600

    # Second instance with same key decrypts first instance's token
    token = box1.encrypt("persisted-secret")
    box2 = SecretBox(tmp_data_dir)
    assert box2.decrypt(token) == "persisted-secret"

    # Separate key file cannot decrypt first key's token
    other_box = SecretBox(key_path=tmp_data_dir / ".other.key")
    with pytest.raises(CryptoError):
        other_box.decrypt(token)

    # Corrupted key file length raises CryptoError
    bad_key_path = tmp_data_dir / ".bad.key"
    bad_key_path.write_bytes(b"too-short")
    with pytest.raises(CryptoError):
        SecretBox(key_path=bad_key_path)


# =============================================================================
# Group 4 — Timezone, Excel Serial, ROC Date & Date Range Utilities
# =============================================================================
def test_taipei_timezone_helpers() -> None:
    current = now_taipei()
    assert current.tzinfo == TAIPEI_TZ
    assert current.utcoffset() == timedelta(hours=8)
    assert now_iso().endswith("+08:00")

    utc_dt = datetime(2026, 12, 1, 6, 53, 32, tzinfo=ZoneInfo("UTC"))
    assert format_iso_datetime(utc_dt) == "2026-12-01T14:53:32+08:00"
    assert format_iso_datetime(datetime(2026, 12, 1, 14, 53, 32)) == "2026-12-01T14:53:32+08:00"


def test_excel_serial_date_and_datetime_conversion() -> None:
    assert excel_serial_to_date(46214.0) == date(2026, 7, 11)
    assert excel_serial_to_iso_date(46331.0) == "2026-11-05"
    assert excel_serial_to_date(61.0) == date(1900, 3, 1)

    # Verified ground-truth Row 83 & Row 82 timestamps (no off-by-one-second bug)
    assert excel_serial_to_datetime(46357.62050925926) == datetime(
        2026, 12, 1, 14, 53, 32, tzinfo=TAIPEI_TZ
    )
    assert excel_serial_to_iso_datetime(46357.62050925926) == "2026-12-01T14:53:32+08:00"
    assert excel_serial_to_iso_datetime(46357.01461805555) == "2026-12-01T00:21:03+08:00"

    # Near-midnight fractional rollover
    assert excel_serial_to_iso_datetime(46357 + 86399.9 / 86400) == "2026-12-02T00:00:00+08:00"

    # Reject invalid / overflowing serials with ValueError (never OverflowError)
    for bad in [-1.0, float("nan"), float("inf"), float("-inf"), 1e15, 2958465.999999, 2958466]:
        with pytest.raises(ValueError):
            excel_serial_to_datetime(bad)
    assert excel_serial_to_iso_date(2958465.0) == "9999-12-31"
    assert excel_serial_to_datetime(2958465.5) == datetime(
        9999, 12, 31, 12, 0, 0, tzinfo=TAIPEI_TZ
    )
    with pytest.raises(TypeError):
        excel_serial_to_datetime(True)

    # tz-aware UTC datetime converts to Asia/Taipei before extracting calendar date
    utc_late = datetime(2026, 11, 30, 20, 0, tzinfo=UTC)
    assert normalize_excel_date(utc_late) == "2026-12-01"
    assert normalize_excel_date(datetime(2026, 11, 30, 20, 0)) == "2026-11-30"


def test_roc_date_conversion_and_extraction() -> None:
    valid_cases = {
        "115/11/24": "2026-11-24",
        "115年11月24日": "2026-11-24",
        "115年 11月 24日": "2026-11-24",
        "民國115年1月5日": "2026-01-05",
        "中華民國115年11月24日": "2026-11-24",
        "ROC 115-11-24": "2026-11-24",
        "roc 115/11/24": "2026-11-24",
        "115-11-24": "2026-11-24",
        "115.11.24": "2026-11-24",
        "１１５／１１／２４": "2026-11-24",
        "113/02/29": "2024-02-29",  # valid leap year
        "50/01/05": "1961-01-05",  # parse_roc_date continues supporting valid ROC years >= 1
        "民國1年1月1日": "1912-01-01",  # valid 1-digit ROC year
        "ROC 1/1/1": "1912-01-01",
        "民國9年5月3日": "1920-05-03",
    }
    for raw, expected in valid_cases.items():
        assert parse_roc_date(raw) == expected

    invalid_cases = [
        "115/02/29",  # 2026 is not a leap year
        "115/13/01",
        "115/00/10",
        "0/01/01",
        "00/01/01",
        "2026/11/24",  # Gregorian 4-digit year must NOT match as ROC year 026
        "2026-11-24",
        "115/11-24",  # mismatched delimiters
        "not-a-date",
    ]
    for raw in invalid_cases:
        with pytest.raises(ValueError):
            parse_roc_date(raw)

    # Free-text extraction must skip Gregorian dates, IPv4 octets, phone/US/version strings,
    # and ASCII-letter-prefixed version/token strings (e.g. v115.11.24, prefix115/11/24)
    assert extract_roc_date("交易日期：2026/11/24 金額 NT$350") is None
    assert extract_roc_date("伺服器 IP 100.12.25.1 與 192.115.11.24 與 10.115.11.24") is None
    assert extract_roc_date("客服電話 02-11-24，版本 12.1.5，美式 11/12/26") is None
    assert extract_roc_date("v115.11.24") is None
    assert extract_roc_date("prefix115/11/24") is None
    assert extract_roc_date("v1.11.24 0/01/01") is None
    assert extract_roc_date("來源 100.12.25.1 電話 02-11-24 發票日 115/11/24.") == "2026-11-24"
    assert extract_roc_date("發票日期115/11/24 金額 350") == "2026-11-24"
    assert extract_roc_date("發票日期：中華民國115年11月24日 金額 NT$350") == "2026-11-24"
    assert extract_roc_date("民國115/11/24 憑證") == "2026-11-24"
    assert extract_roc_date("訂單 2026/11/20，開立日 １１５／１１／２４") == "2026-11-24"
    assert extract_roc_date("日期 roc 115/11/24") == "2026-11-24"
    # Explicitly prefixed or CJK dates support 1-digit and 2-digit ROC years >= 1
    assert extract_roc_date("建國紀念日 民國1年1月1日 快樂") == "1912-01-01"
    assert extract_roc_date("民國50年1月5日成立") == "1961-01-05"
    assert extract_roc_date("ROC 50/01/05") == "1961-01-05"
    assert extract_roc_date("50年1月5日") == "1961-01-05"


def test_validate_date_range_and_strict_iso_date() -> None:
    assert validate_date_range("2026-11-01", "2026-11-30") == ("2026-11-01", "2026-11-30")
    assert validate_date_range("2026-11-15", "2026-11-15") == ("2026-11-15", "2026-11-15")
    assert validate_date_range(None, "2026-11-30") == (None, "2026-11-30")
    assert validate_date_range("2026-11-01", None) == ("2026-11-01", None)
    assert validate_date_range("", "   ") == (None, None)

    # tz-aware UTC datetime evaluates in Asia/Taipei (2026-11-30T20:00Z == 2026-12-01T04:00+08:00)
    utc_dt = datetime(2026, 11, 30, 20, 0, tzinfo=UTC)
    assert validate_date_range(utc_dt, "2026-12-01") == ("2026-12-01", "2026-12-01")

    with pytest.raises(AppError) as exc_info:
        validate_date_range("2026-12-01", "2026-11-01")
    assert exc_info.value.status_code == 400
    assert exc_info.value.code == "INVALID_DATE_RANGE"
    assert exc_info.value.message == "開始日期不可晚於結束日期"

    # Strict YYYY-MM-DD rejects compact ISO ("20261105") and impossible dates
    for bad in ["20261105", "2026-02-30", "2026/11/01", "2026-13-01"]:
        with pytest.raises(ValueError):
            parse_iso_date(bad)
        with pytest.raises(AppError) as fmt_exc:
            validate_date_range(bad, None)
        assert fmt_exc.value.status_code == 400
        assert fmt_exc.value.code == "INVALID_DATE_FORMAT"


# =============================================================================
# Group 5 — Standardized Error Envelope (core/errors.py)
# =============================================================================
def test_error_envelopes_app_validation_404_405_500(
    app: FastAPI,
    client_no_raise: TestClient,
) -> None:
    class _StrictBody(CamelModel):
        value: str

        @field_validator("value")
        @classmethod
        def _must_be_ok(cls, v: str) -> str:
            if v != "ok":
                raise ValueError("custom validator error object")
            return v

    @app.get("/api/_test/app-error")
    def _route_app_error() -> dict[str, str]:
        raise AppError(
            status_code=400,
            code="INVALID_DATE_RANGE",
            message="開始日期不可晚於結束日期",
            details={"startDate": "2026-12-01", "endDate": "2026-11-01"},
        )

    @app.get("/api/_test/validate")
    def _route_validate(count: int) -> dict[str, int]:
        return {"count": count}

    @app.post("/api/_test/validate-body")
    def _route_validate_body(body: _StrictBody) -> dict[str, str]:
        return {"value": body.value}

    @app.get("/api/_test/app-error-date")
    def _route_app_error_date() -> dict[str, str]:
        raise AppError(
            status_code=400,
            code="INVALID_DATE",
            message="日期參數錯誤",
            details={"badDate": date(2026, 11, 24)},
        )

    @app.get("/api/_test/http-422")
    def _route_http_422() -> dict[str, str]:
        raise StarletteHTTPException(status_code=422)

    @app.get("/api/_test/boom")
    def _route_boom() -> dict[str, str]:
        raise RuntimeError("secret internal failure")

    # 400 AppError
    r_app = client_no_raise.get("/api/_test/app-error")
    err_app = assert_error_envelope(r_app, 400, "INVALID_DATE_RANGE")
    assert err_app["message"] == "開始日期不可晚於結束日期"
    assert err_app["details"] == {"startDate": "2026-12-01", "endDate": "2026-11-01"}

    # 400 AppError with non-JSON-native date in details serializes cleanly (no 500)
    r_app_date = client_no_raise.get("/api/_test/app-error-date")
    err_app_date = assert_error_envelope(r_app_date, 400, "INVALID_DATE")
    assert err_app_date["details"] == {"badDate": "2026-11-24"}

    # 422 StarletteHTTPException returns Traditional Chinese default message
    r_http_422 = client_no_raise.get("/api/_test/http-422")
    err_http_422 = assert_error_envelope(r_http_422, 422, "VALIDATION_ERROR")
    assert err_http_422["message"] == "輸入資料格式有誤，請檢查欄位內容"

    # 422 RequestValidationError (query + custom ValueError in ctx)
    r_val = client_no_raise.get("/api/_test/validate?count=abc")
    err_val = assert_error_envelope(r_val, 422, "VALIDATION_ERROR")
    assert isinstance(err_val["details"].get("errors"), list)
    assert len(err_val["details"]["errors"]) >= 1

    r_val_ctx = client_no_raise.post("/api/_test/validate-body", json={"value": "bad"})
    err_val_ctx = assert_error_envelope(r_val_ctx, 422, "VALIDATION_ERROR")
    assert isinstance(err_val_ctx["details"].get("errors"), list)

    # 404 StarletteHTTPException
    r_404 = client_no_raise.get("/api/nonexistent-route-xyz")
    assert_error_envelope(r_404, 404, "NOT_FOUND")

    # 405 StarletteHTTPException
    r_405 = client_no_raise.post("/api/health")
    assert_error_envelope(r_405, 405, "METHOD_NOT_ALLOWED")

    # 500 unhandled exception (no secret or traceback leakage)
    r_500 = client_no_raise.get("/api/_test/boom")
    err_500 = assert_error_envelope(r_500, 500, "INTERNAL_SERVER_ERROR")
    assert "secret internal failure" not in err_500["message"]
    assert "Traceback" not in r_500.text


def test_error_handlers_sanitize_non_finite_floats_and_non_utf8_bytes(
    app: FastAPI,
    client_no_raise: TestClient,
) -> None:
    """Non-finite floats (NaN/Infinity), non-UTF-8 bytes, and Decimal('NaN') never crash with 500."""

    @app.patch("/api/_test/matching-rules")
    def _route_patch_matching(body: MatchingRulesPatchRequest) -> dict[str, float | None]:
        return {"amountToleranceFixed": body.amount_tolerance_fixed}

    @app.get("/api/_test/app-error-hostile-details")
    def _route_app_error_hostile() -> dict[str, str]:
        raise AppError(
            status_code=400,
            code="HOSTILE_DETAILS",
            message="內容包含非標準資料",
            details={
                "rawBytes": b"\xff\xfe",
                "rawBytearray": bytearray(b"\x80\x81"),
                "nanVal": float("nan"),
                "infVal": float("inf"),
                "negInfVal": float("-inf"),
                "decNan": Decimal("NaN"),
                "decInf": Decimal("Infinity"),
                "nested": [float("nan"), b"\xff\xfe", Path("/tmp/sample.eml"), {1, 2}],
                "exc": ValueError("inner err"),
            },
        )

    @app.get("/api/_test/http-exc-hostile-details")
    def _route_http_exc_hostile() -> dict[str, str]:
        raise StarletteHTTPException(
            status_code=400,
            detail={
                "code": "HTTP_HOSTILE",
                "message": "HTTP 錯誤明細測試",
                "details": {"raw": b"\xff\xfe", "val": float("nan")},
            },
        )

    # 1. Raw JSON NaN / Infinity / -Infinity to CamelModel PATCH -> HTTP 422 VALIDATION_ERROR
    for raw_payload in (
        '{"amountToleranceFixed": NaN}',
        '{"amountToleranceFixed": Infinity}',
        '{"amountToleranceFixed": -Infinity}',
    ):
        resp = client_no_raise.patch(
            "/api/_test/matching-rules",
            content=raw_payload,
            headers={"Content-Type": "application/json"},
        )
        err = assert_error_envelope(resp, 422, "VALIDATION_ERROR")
        assert isinstance(err["details"].get("errors"), list)
        assert len(err["details"]["errors"]) >= 1

    # 2. AppError with non-UTF-8 bytes, NaN/Inf floats, Decimal("NaN"), Path, set, Exception -> HTTP 400
    r_hostile = client_no_raise.get("/api/_test/app-error-hostile-details")
    err_hostile = assert_error_envelope(r_hostile, 400, "HOSTILE_DETAILS")
    details = err_hostile["details"]
    assert details["rawBytes"] == "\ufffd\ufffd"
    assert details["rawBytearray"] == "\ufffd\ufffd"
    assert details["nanVal"] == "nan"
    assert details["infVal"] == "inf"
    assert details["negInfVal"] == "-inf"
    assert details["decNan"] == "NaN"
    assert details["decInf"] == "Infinity"
    assert details["nested"][0] == "nan"
    assert details["nested"][1] == "\ufffd\ufffd"
    assert details["nested"][2] == "/tmp/sample.eml"
    assert sorted(details["nested"][3]) == [1, 2]
    assert details["exc"] == "inner err"

    # 3. StarletteHTTPException with non-UTF-8 bytes & NaN in detail["details"] -> HTTP 400
    r_http = client_no_raise.get("/api/_test/http-exc-hostile-details")
    err_http = assert_error_envelope(r_http, 400, "HTTP_HOSTILE")
    assert err_http["details"] == {"raw": "\ufffd\ufffd", "val": "nan"}


def test_error_handlers_surrogates_bad_str_cycles_and_huge_numbers(
    app: FastAPI,
    client_no_raise: TestClient,
) -> None:
    """Lone UTF-16 surrogates, raising __str__, branching cycles, and >4300-digit numbers never 500 or hang."""

    class _SlottedBadStr:
        __slots__ = ("val",)

        def __init__(self) -> None:
            self.val = 1

        def __str__(self) -> str:
            raise RuntimeError("boom in slotted __str__")

    class _NonJsonableBadStr:
        def __init__(self) -> None:
            self.x = object()

        def __str__(self) -> str:
            raise RuntimeError("boom in non-jsonable __str__")

    class _BadStrKey:
        def __str__(self) -> str:
            raise RuntimeError("boom in key __str__")

    class _BrokenStrException(BaseException):
        def __str__(self) -> str:
            raise RuntimeError("boom in BaseException __str__")

    @app.post("/api/_test/email-paste")
    def _route_email_paste(body: EmailPasteRequest) -> dict[str, str]:
        return {"content": body.content}

    @app.patch("/api/_test/matching-rules-surrogate")
    def _route_matching_surrogate(body: MatchingRulesPatchRequest) -> dict[str, float | None]:
        return {"amountToleranceFixed": body.amount_tolerance_fixed}

    @app.get("/api/_test/app-error-surrogate")
    def _route_app_error_surrogate() -> dict[str, str]:
        raise AppError(
            status_code=400,
            code="SURROGATE_TEST",
            message="測試\ud800訊息",
            details={
                "s": "hello\ud800world",
                "k\ud83d": "emoji\ud83dcut",
            },
        )

    @app.get("/api/_test/app-error-adversarial")
    def _route_app_error_adversarial() -> dict[str, str]:
        branching_cycle: list[object] = []
        branching_cycle.append(branching_cycle)
        branching_cycle.append(branching_cycle)

        shared = {"k": 1}

        raise AppError(
            status_code=400,
            code="ADVERSARIAL_TEST",
            message="極端資料測試",
            details={
                "slotted": _SlottedBadStr(),
                "nonJsonable": _NonJsonableBadStr(),
                "badKeyMap": {_BadStrKey(): "val"},
                "badExc": _BrokenStrException("hi"),
                "cycle": branching_cycle,
                "sharedA": shared,
                "sharedB": shared,
                "hugeDec": Decimal("1e5000"),
                "negHugeDec": Decimal("-1e5000"),
                "zeroNegExpDec": Decimal("0E-5000"),
                "normalDec": Decimal("42.00"),
                "hugeInt": 10**5000,
                "negHugeInt": -(10**5000),
                "hugeIntKeyMap": {10**5000: "huge-key"},
            },
        )

    @app.get("/api/_test/http-exc-adversarial")
    def _route_http_exc_adversarial() -> dict[str, str]:
        branching_cycle: list[object] = []
        branching_cycle.append(branching_cycle)
        branching_cycle.append(branching_cycle)
        raise StarletteHTTPException(
            status_code=400,
            detail={
                "code": "HTTP_ADVERSARIAL",
                "message": "HTTP\ud800錯誤",
                "details": {
                    "slotted": _SlottedBadStr(),
                    "nonJsonable": _NonJsonableBadStr(),
                    "badKeyMap": {_BadStrKey(): "val"},
                    "badExc": _BrokenStrException("hi"),
                    "cycle": branching_cycle,
                    "hugeDec": Decimal("1e5000"),
                    "hugeInt": 10**5000,
                },
            },
        )

    # 1. Lone UTF-16 surrogates via raw HTTP JSON -> HTTP 422 VALIDATION_ERROR (never 500)
    for method, url, raw_body in (
        ("POST", "/api/_test/email-paste", b'{"content": "\\ud800"}'),
        ("POST", "/api/_test/email-paste", b'{"content": "emoji\\ud83dcut"}'),
        ("PATCH", "/api/_test/matching-rules-surrogate", b'{"amountToleranceFixed": "\\ud800"}'),
        ("PATCH", "/api/_test/matching-rules-surrogate", b'{"dateWindowDays": "\\ud800"}'),
    ):
        resp = client_no_raise.request(
            method,
            url,
            content=raw_body,
            headers={"Content-Type": "application/json"},
        )
        err = assert_error_envelope(resp, 422, "VALIDATION_ERROR")
        assert isinstance(err["details"].get("errors"), list)
        assert len(err["details"]["errors"]) >= 1

    # 2. AppError with lone surrogates in message, dict key, and dict value -> HTTP 400
    r_surr = client_no_raise.get("/api/_test/app-error-surrogate")
    err_surr = assert_error_envelope(r_surr, 400, "SURROGATE_TEST")
    assert err_surr["message"] == "測試\ufffd訊息"
    assert err_surr["details"]["s"] == "hello\ufffdworld"
    assert err_surr["details"]["k\ufffd"] == "emoji\ufffdcut"

    # 3. AppError with raising __str__, branching cycles, shared sibling refs, huge Decimal & int -> fast HTTP 400
    t0 = time.monotonic()
    r_adv = client_no_raise.get("/api/_test/app-error-adversarial")
    elapsed = time.monotonic() - t0
    assert elapsed < 0.5, f"Adversarial error sanitization stalled for {elapsed:.3f}s"

    err_adv = assert_error_envelope(r_adv, 400, "ADVERSARIAL_TEST")
    d = err_adv["details"]
    assert d["slotted"] == "<unprintable _SlottedBadStr>"
    assert d["nonJsonable"] == "<unprintable _NonJsonableBadStr>"
    assert d["badKeyMap"] == {"<unprintable _BadStrKey>": "val"}
    assert d["badExc"] == "<unprintable _BrokenStrException>"
    assert d["cycle"] == ["<circular reference>", "<circular reference>"]
    assert d["sharedA"] == {"k": 1}
    assert d["sharedB"] == {"k": 1}
    assert d["hugeDec"] == "1E+5000"
    assert d["negHugeDec"] == "-1E+5000"
    assert d["zeroNegExpDec"] == 0
    assert d["normalDec"] == 42
    assert isinstance(d["hugeInt"], str) and d["hugeInt"].startswith("<int:")
    assert isinstance(d["negHugeInt"], str) and d["negHugeInt"].startswith("<int:")
    assert list(d["hugeIntKeyMap"].values()) == ["huge-key"]

    # 4. StarletteHTTPException with the same adversarial payload -> fast HTTP 400
    t1 = time.monotonic()
    r_http_adv = client_no_raise.get("/api/_test/http-exc-adversarial")
    elapsed_http = time.monotonic() - t1
    assert elapsed_http < 0.5, f"HTTPException adversarial sanitization stalled for {elapsed_http:.3f}s"

    err_http_adv = assert_error_envelope(r_http_adv, 400, "HTTP_ADVERSARIAL")
    assert err_http_adv["message"] == "HTTP\ufffd錯誤"
    hd = err_http_adv["details"]
    assert hd["slotted"] == "<unprintable _SlottedBadStr>"
    assert hd["nonJsonable"] == "<unprintable _NonJsonableBadStr>"
    assert hd["badKeyMap"] == {"<unprintable _BadStrKey>": "val"}
    assert hd["badExc"] == "<unprintable _BrokenStrException>"
    assert hd["cycle"] == ["<circular reference>", "<circular reference>"]
    assert hd["hugeDec"] == "1E+5000"
    assert isinstance(hd["hugeInt"], str) and hd["hugeInt"].startswith("<int:")


def test_open_connection_closes_conn_when_pragma_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """_open_connection must deterministically close the SQLite connection if PRAGMA setup fails."""
    corrupt_file = tmp_path / "corrupt_pragma.db"
    corrupt_file.write_bytes(b"definitely not a sqlite3 file")

    closed_flags: list[bool] = []
    real_connect = sqlite3.connect

    class _TrackingConn(sqlite3.Connection):
        def close(self) -> None:
            closed_flags.append(True)
            super().close()

    def _connect_spy(*args, **kwargs):
        kwargs["factory"] = _TrackingConn
        return real_connect(*args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", _connect_spy)
    db = Database(corrupt_file)
    with pytest.raises(sqlite3.DatabaseError), db.connection():
        pass
    assert closed_flags == [True]


# =============================================================================
# Group 6 — Pydantic v2 Schemas (models/schemas.py)
# =============================================================================
def test_schemas_camel_case_serialization_and_populate_by_name() -> None:
    health = HealthResponse(
        ok=True,
        db_ok=True,
        gdrive_logged_in=True,
        gmail_connected=False,
        version="0.1.0",
    )
    assert health.model_dump() == {
        "ok": True,
        "dbOk": True,
        "gdriveLoggedIn": True,
        "gmailConnected": False,
        "version": "0.1.0",
    }

    expense = ExpenseDTO(
        id=1,
        source_key="ts:2026-11-24T12:00:00+08:00",
        expense_date="2026-11-24",
        category="飲食",
        item="拉麵",
        amount=260.0,
        payment_method="信用卡",
        reconciliation_state="matched",
    )
    exp_json = json.loads(expense.model_dump_json())
    assert exp_json["sourceKey"] == "ts:2026-11-24T12:00:00+08:00"
    assert exp_json["expenseDate"] == "2026-11-24"
    assert exp_json["paymentMethod"] == "信用卡"
    assert exp_json["reconciliationState"] == "matched"
    assert "expense_date" not in exp_json

    # All 5 canonical ReconciliationState values valid; invalid rejected
    for state in ("unmatched", "suggested", "matched", "discrepancy", "exempt"):
        dto = ExpenseDTO(
            id=1,
            source_key="ts:1",
            expense_date="2026-11-24",
            category="飲食",
            item="測試",
            amount=100,
            reconciliation_state=state,
        )
        assert dto.reconciliation_state == state
    with pytest.raises(ValidationError):
        ExpenseDTO(
            id=1,
            source_key="ts:1",
            expense_date="2026-11-24",
            category="飲食",
            item="測試",
            amount=100,
            reconciliation_state="invalid_state",  # type: ignore[arg-type]
        )

    # ReconciliationDTO parses JSON string score_breakdown from SQLite
    recon = ReconciliationDTO(
        id=10,
        expense_id=1,
        email_id=2,
        status="suggested",
        match_source="auto",
        score=85.0,
        score_breakdown='{"amountScore": 45, "dateScore": 25, "merchantScore": 15}',
        amount_delta=0.0,
        date_delta_days=0,
        created_at="2026-11-24T12:00:00+08:00",
        updated_at="2026-11-24T12:00:00+08:00",
    )
    recon_dump = recon.model_dump()
    assert recon_dump["scoreBreakdown"]["amountScore"] == 45.0
    assert recon_dump["scoreBreakdown"]["dateScore"] == 25.0
    assert recon_dump["scoreBreakdown"]["merchantScore"] == 15.0

    # Analytics, Sync, Email, MatchingRules, ErrorResponse camelCase dumps
    analytics = AnalyticsSummaryResponse(
        kpis=AnalyticsKpis(
            filtered_total=13285,
            all_time_total=22041,
            share_of_all_time_pct=60.27,
            count=47,
            average_amount=282.66,
            reconciliation_rate_pct=42.5,
            status_counts=StatusCounts(matched=20, unmatched=27, unmatched_emails=3),
        ),
        by_category=[BreakdownItem(label="飲食", amount=7147, percentage=53.8, count=25)],
        by_payment_method=[BreakdownItem(label="信用卡", amount=7639, percentage=57.5, count=20)],
        time_series=[TimeSeriesPoint(bucket="2026-11-24", total=500, count=2)],
        facets=AnalyticsFacets(all_categories=["飲食"], all_payment_methods=["信用卡"]),
    )
    analytics_dump = analytics.model_dump()
    assert analytics_dump["kpis"]["filteredTotal"] == 13285
    assert analytics_dump["kpis"]["shareOfAllTimePct"] == 60.27
    assert analytics_dump["kpis"]["statusCounts"]["unmatchedEmails"] == 3
    assert "byCategory" in analytics_dump and "byPaymentMethod" in analytics_dump and "timeSeries" in analytics_dump

    sync_status = SyncStatusResponse(
        sheet_id=DEFAULT_SHEET_ID,
        sheet_name="記帳表單 (回覆)",
        target_tab=DEFAULT_TARGET_TAB,
        auto_sync_enabled=True,
        poll_interval_sec=30,
        state="idle",
    )
    assert sync_status.model_dump()["autoSyncEnabled"] is True
    assert sync_status.model_dump()["pollIntervalSec"] == 30

    email_dto = EmailRecordDTO(
        id=3,
        ingest_source="paste",
        card_last4="4321",
        doc_type="bank_notification",
    )
    assert email_dto.model_dump()["cardLast4"] == "4321"

    rules = MatchingRulesDTO()
    assert rules.model_dump()["dateWindowDays"] == 3
    assert rules.model_dump()["autoSuggestMinScore"] == 65.0

    err_resp = ErrorResponse(error=ErrorDetail(code="TEST", message="測試"))
    assert err_resp.model_dump() == {"error": {"code": "TEST", "message": "測試", "details": {}}}

    # Request DTOs accept both camelCase and snake_case
    assert ExpenseExemptRequest.model_validate({"isExempt": True, "reason": "現金"}).is_exempt is True
    assert ExpenseExemptRequest.model_validate({"is_exempt": False}).is_exempt is False
    assert ExpenseBatchExemptRequest.model_validate({"expenseIds": [1, 2]}).expense_ids == [1, 2]
    assert SyncConfigPatchRequest.model_validate({"pollIntervalSec": 60}).poll_interval_sec == 60
    assert ReconciliationPairRequest.model_validate({"expenseId": 1, "emailId": 2}).email_id == 2
    assert MatchingRulesPatchRequest.model_validate({"dateWindowDays": 5}).date_window_days == 5
    assert EmailPasteRequest.model_validate({"content": "receipt text", "dryRun": True}).dry_run is True
    assert (
        ImapAccountCreateRequest.model_validate(
            {
                "label": "Mail",
                "host": "imap.example.com",
                "username": "a@b.com",
                "password": "pw",
                "lookbackDays": 30,
            }
        ).lookback_days
        == 30
    )

    with pytest.raises(ValidationError):
        EmailPasteRequest.model_validate({"content": "   \n\t  "})


def test_imap_account_dto_never_leaks_password() -> None:
    assert "password" not in ImapAccountDTO.model_fields
    assert "password_encrypted" not in ImapAccountDTO.model_fields

    sqlite_like_row = {
        "id": 1,
        "label": "Gmail IMAP",
        "host": "imap.gmail.com",
        "port": 993,
        "secure": 1,
        "username": "user@gmail.com",
        "password_encrypted": "v1:iv:tag:supersecret",
        "password": "plaintext_secret",
        "folders_json": '["INBOX", "Receipts"]',
        "lookback_days": 60,
        "subject_keywords": "發票,收據",
        "last_uid": 100,
        "last_synced_at": None,
        "enabled": 1,
        "created_at": "2026-12-01T10:00:00+08:00",
        "updated_at": "2026-12-01T10:00:00+08:00",
    }
    dto = ImapAccountDTO.model_validate(sqlite_like_row)
    raw_json = dto.model_dump_json()
    parsed = json.loads(raw_json)

    assert parsed["hasPassword"] is True
    assert parsed["folders"] == ["INBOX", "Receipts"]
    assert parsed["secure"] is True
    assert parsed["enabled"] is True
    assert "password" not in parsed
    assert "passwordEncrypted" not in parsed
    assert "supersecret" not in raw_json
    assert "plaintext_secret" not in raw_json


def test_camel_model_sqlite_row_attribute_object_and_inf_nan_rejection(
    test_db: Database,
) -> None:
    ts = now_iso()
    with test_db.transaction() as conn:
        conn.execute(
            """
            INSERT INTO imap_accounts (
                label, host, username, password_encrypted, folders_json, created_at, updated_at
            ) VALUES ('Bob Mail', 'imap.gmail.com', 'bob@gmail.com', 'v1:aa:bb:SQLITE_SECRET_PW',
                      '["INBOX", "Invoices"]', ?, ?)
            """,
            (ts, ts),
        )
        conn.execute(
            """
            INSERT INTO imap_accounts (
                label, host, username, password_encrypted, folders_json, created_at, updated_at
            ) VALUES ('Empty Pw', 'imap.gmail.com', 'empty@gmail.com', '',
                      '["INBOX"]', ?, ?)
            """,
            (ts, ts),
        )

    # 1. Direct sqlite3.Row validation on ImapAccountDTO (non-empty and empty password)
    imap_row = test_db.fetch_one("SELECT * FROM imap_accounts WHERE username = 'bob@gmail.com'")
    assert isinstance(imap_row, sqlite3.Row)
    imap_dto = ImapAccountDTO.model_validate(imap_row)
    imap_json = imap_dto.model_dump_json()
    imap_data = json.loads(imap_json)
    assert imap_data["folders"] == ["INBOX", "Invoices"]
    assert imap_data["hasPassword"] is True
    assert "password" not in imap_data
    assert "passwordEncrypted" not in imap_data
    assert "SQLITE_SECRET_PW" not in imap_json

    empty_pw_row = test_db.fetch_one("SELECT * FROM imap_accounts WHERE username = 'empty@gmail.com'")
    assert isinstance(empty_pw_row, sqlite3.Row)
    assert ImapAccountDTO.model_validate(empty_pw_row).has_password is False

    # 2. Attribute-based object (SimpleNamespace) on ImapAccountDTO
    attr_obj = SimpleNamespace(
        id=99,
        label="Attr Mail",
        host="imap.example.com",
        port=993,
        secure=True,
        username="attr@example.com",
        password="ATTR_PLAIN_SECRET",
        password_encrypted="",
        folders_json='["INBOX", "Receipts"]',
        lookback_days=30,
        subject_keywords="發票",
        last_uid=5,
        last_synced_at=None,
        enabled=True,
        created_at=ts,
        updated_at=ts,
    )
    attr_dto = ImapAccountDTO.model_validate(attr_obj)
    attr_json = attr_dto.model_dump_json()
    assert attr_dto.folders == ["INBOX", "Receipts"]
    assert attr_dto.has_password is False
    assert "ATTR_PLAIN_SECRET" not in attr_json

    # 3. Direct sqlite3.Row validation on MerchantAliasDTO via CamelModel
    alias_row = test_db.fetch_one("SELECT * FROM merchant_aliases WHERE alias = '7-11'")
    assert isinstance(alias_row, sqlite3.Row)
    alias_dto = MerchantAliasDTO.model_validate(alias_row)
    assert alias_dto.canonical == "7-11"
    assert alias_dto.is_builtin is True

    # 4. Non-finite floats rejected by CamelModel (allow_inf_nan=False)
    for bad_float in (float("inf"), float("-inf"), float("nan")):
        with pytest.raises(ValidationError):
            MatchingRulesDTO(amount_tolerance_fixed=bad_float)

    # 5. ImapAccountDTO tolerates manually corrupted folders_json arrays (non-strings / nulls)
    base_imap = {
        "id": 101,
        "label": "Corrupt Folders",
        "host": "imap.example.com",
        "port": 993,
        "secure": 1,
        "username": "corrupt@example.com",
        "password_encrypted": "v1:aa:bb:cc",
        "lookback_days": 30,
        "subject_keywords": "",
        "last_uid": 0,
        "last_synced_at": None,
        "enabled": 1,
        "created_at": ts,
        "updated_at": ts,
    }
    assert ImapAccountDTO.model_validate({**base_imap, "folders_json": "[1, 2, null]"}).folders == [
        "INBOX"
    ]
    assert ImapAccountDTO.model_validate(
        {**base_imap, "folders_json": '["INBOX", null, 42, "  ", "Receipts"]'}
    ).folders == ["INBOX", "Receipts"]
    assert ImapAccountDTO.model_validate({**base_imap, "folders_json": "[]"}).folders == ["INBOX"]


# =============================================================================
# Group 7 — Side-Effect-Free App Factory & Dynamic Router / Poller Discovery
# =============================================================================
def test_create_app_is_side_effect_free_before_lifespan(tmp_path: Path) -> None:
    fresh_dir = tmp_path / "uncreated_data_dir"
    settings = load_settings(data_dir=fresh_dir, enable_poller=False)
    app_instance = create_app(settings=settings)

    # Creating the app must NOT create the data directory or SQLite database yet
    assert not fresh_dir.exists()
    assert not settings.db_path.exists()

    # Running lifespan initializes directory & SQLite database cleanly
    with TestClient(app_instance) as c:
        resp = c.get("/api/health")
        assert resp.status_code == 200
        assert resp.json()["dbOk"] is True
    assert fresh_dir.is_dir()
    assert settings.db_path.is_file()


def test_create_app_dynamically_mounts_mock_router_and_poller(
    tmp_data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake_router_mod = types.ModuleType("app.routers.sync")
    fake_router = APIRouter(prefix="/api/sync")

    @fake_router.get("/ping")
    def _ping() -> dict[str, bool]:
        return {"pong": True}

    fake_router_mod.router = fake_router  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "app.routers.sync", fake_router_mod)

    events: list[str] = []
    fake_poller_mod = types.ModuleType("app.services.sheets_sync")

    async def _start_poller(_app: FastAPI) -> None:
        events.append("started")

    async def _stop_poller(_app: FastAPI) -> None:
        events.append("stopped")

    fake_poller_mod.start_poller = _start_poller  # type: ignore[attr-defined]
    fake_poller_mod.stop_poller = _stop_poller  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "app.services.sheets_sync", fake_poller_mod)

    # Poller enabled -> start_poller & stop_poller invoked
    settings_enabled = load_settings(
        data_dir=tmp_data_dir,
        db_path=tmp_data_dir / "poller_on.db",
        enable_poller=True,
    )
    app_on = create_app(settings=settings_enabled)
    with TestClient(app_on) as c:
        assert c.get("/api/sync/ping").status_code == 200
        assert c.get("/api/sync/ping").json() == {"pong": True}
        assert events == ["started"]
    assert events == ["started", "stopped"]

    # Poller disabled -> start_poller NOT invoked
    events.clear()
    settings_disabled = load_settings(
        data_dir=tmp_data_dir,
        db_path=tmp_data_dir / "poller_off.db",
        enable_poller=False,
    )
    app_off = create_app(settings=settings_disabled)
    with TestClient(app_off) as c:
        assert c.get("/api/sync/ping").status_code == 200
        assert events == []
    assert events == []


def test_create_app_surfaces_real_import_error_in_existing_optional_router(
    test_settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If an optional router file exists on disk but fails to import, do NOT swallow the error."""
    real_find_spec = importlib.util.find_spec
    real_import_module = importlib.import_module

    def _fake_find_spec(name: str, package: str | None = None):
        if name == "app.routers.analytics":
            return importlib.machinery.ModuleSpec(name=name, loader=None)
        return real_find_spec(name, package)

    def _fake_import_module(name: str, package: str | None = None):
        if name == "app.routers.analytics":
            raise ImportError("simulated broken dependency inside analytics router")
        return real_import_module(name, package)

    monkeypatch.setattr(importlib.util, "find_spec", _fake_find_spec)
    monkeypatch.setattr(importlib, "import_module", _fake_import_module)

    with pytest.raises(ImportError, match="simulated broken dependency"):
        create_app(settings=test_settings)


# =============================================================================
# Group 8 — GET /api/health Contract & Plugin Safety
# =============================================================================
def test_health_endpoint_gmail_safety_and_gdrive_handling(
    tmp_path: Path,
    tmp_data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    invoked_cmds: list[tuple[str, ...]] = []
    real_create_subprocess_exec = asyncio.create_subprocess_exec
    real_subprocess_run = subprocess.run

    async def _spy_create_subprocess_exec(*args: str, **kwargs):
        invoked_cmds.append(tuple(str(a) for a in args))
        exe_name = Path(str(args[0])).name.lower() if args else ""
        rest = " ".join(str(a).lower() for a in args[1:])
        assert "gmail" not in exe_name and "gmail" not in rest, f"Forbidden gmail CLI invocation: {args}"
        assert "gsheets" not in exe_name and "gsheets" not in rest, f"Forbidden gsheets CLI invocation: {args}"
        return await real_create_subprocess_exec(*args, **kwargs)

    def _spy_subprocess_run(*args, **kwargs):
        raw_cmd = args[0] if args else ""
        exe_name = Path(str(raw_cmd[0] if isinstance(raw_cmd, (list, tuple)) else raw_cmd)).name.lower()
        assert "gmail" not in exe_name
        assert "gsheets" not in exe_name
        return real_subprocess_run(*args, **kwargs)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", _spy_create_subprocess_exec)
    monkeypatch.setattr(subprocess, "run", _spy_subprocess_run)

    # Create a fast mock gdrive binary reporting authenticated=true
    mock_gdrive_ok = tmp_path / "mock_gdrive_ok"
    mock_gdrive_ok.write_text(
        '#!/bin/sh\necho \'{"authenticated": true, "is_expired": false}\'\n',
        encoding="utf-8",
    )
    os.chmod(mock_gdrive_ok, 0o755)

    settings = load_settings(
        data_dir=tmp_data_dir,
        db_path=tmp_data_dir / "health.db",
        gdrive_bin=str(mock_gdrive_ok),
        enable_poller=False,
    )
    app_instance = create_app(settings=settings)

    with TestClient(app_instance) as c:
        # Case 1: GMAIL_TOKEN_FILE unset
        monkeypatch.delenv("GMAIL_TOKEN_FILE", raising=False)
        r1 = c.get("/api/health")
        assert r1.status_code == 200
        body1 = r1.json()
        assert set(body1.keys()) == {"ok", "dbOk", "gdriveLoggedIn", "gmailConnected", "version"}
        assert body1["ok"] is True
        assert body1["dbOk"] is True
        assert body1["gdriveLoggedIn"] is True
        assert body1["gmailConnected"] is False
        assert body1["version"] == settings.app_version

        # Case 2: GMAIL_TOKEN_FILE points to empty 0-byte file
        empty_token = tmp_path / "empty_gmail_token.json"
        empty_token.write_text("", encoding="utf-8")
        monkeypatch.setenv("GMAIL_TOKEN_FILE", str(empty_token))
        assert is_gmail_connected() is False
        assert c.get("/api/health").json()["gmailConnected"] is False

        # Case 3: GMAIL_TOKEN_FILE points to non-empty file
        valid_token = tmp_path / "gmail_token.json"
        valid_token.write_text('{"token": "dummy"}', encoding="utf-8")
        monkeypatch.setenv("GMAIL_TOKEN_FILE", str(valid_token))
        assert is_gmail_connected() is True
        assert c.get("/api/health").json()["gmailConnected"] is True

    assert len(invoked_cmds) == 3
    for cmd in invoked_cmds:
        assert cmd[0] == str(mock_gdrive_ok)


def test_health_handles_missing_failing_and_slow_gdrive(
    tmp_path: Path,
    tmp_data_dir: Path,
) -> None:
    # 1. Missing binary -> gdriveLoggedIn=False, ok=True (DB healthy)
    s_missing = load_settings(
        data_dir=tmp_data_dir,
        db_path=tmp_data_dir / "h_missing.db",
        gdrive_bin=str(tmp_path / "does_not_exist"),
        enable_poller=False,
    )
    with TestClient(create_app(settings=s_missing)) as c:
        body = c.get("/api/health").json()
        assert body["ok"] is True
        assert body["dbOk"] is True
        assert body["gdriveLoggedIn"] is False

    # 2. Failing / expired binary -> gdriveLoggedIn=False
    mock_expired = tmp_path / "mock_gdrive_expired"
    mock_expired.write_text(
        '#!/bin/sh\necho \'{"authenticated": true, "is_expired": true}\'\n',
        encoding="utf-8",
    )
    os.chmod(mock_expired, 0o755)
    s_expired = load_settings(
        data_dir=tmp_data_dir,
        db_path=tmp_data_dir / "h_expired.db",
        gdrive_bin=str(mock_expired),
        enable_poller=False,
    )
    with TestClient(create_app(settings=s_expired)) as c:
        assert c.get("/api/health").json()["gdriveLoggedIn"] is False

    # 3. Slow shell-wrapper binary exceeding timeout -> process group killed cleanly (< 1.5s)
    mock_slow = tmp_path / "mock_gdrive_slow"
    mock_slow.write_text("#!/bin/sh\nsleep 5\n", encoding="utf-8")
    os.chmod(mock_slow, 0o755)
    s_slow = load_settings(
        data_dir=tmp_data_dir,
        db_path=tmp_data_dir / "h_slow.db",
        gdrive_bin=str(mock_slow),
        gdrive_health_timeout_sec=0.15,
        enable_poller=False,
    )
    with TestClient(create_app(settings=s_slow)) as c:
        t0 = time.monotonic()
        body = c.get("/api/health").json()
        elapsed = time.monotonic() - t0
        assert body["ok"] is True
        assert body["gdriveLoggedIn"] is False
        assert elapsed < 1.5, f"Slow gdrive wrapper hung for {elapsed:.2f}s"

    # 4. Non-JSON stdout mentioning "expired" must NOT be treated as logged in
    mock_non_json_expired = tmp_path / "mock_gdrive_text_expired"
    mock_non_json_expired.write_text(
        '#!/bin/sh\necho "Previously logged in, token expired"\n',
        encoding="utf-8",
    )
    os.chmod(mock_non_json_expired, 0o755)
    s_text_exp = load_settings(
        data_dir=tmp_data_dir,
        db_path=tmp_data_dir / "h_text_exp.db",
        gdrive_bin=str(mock_non_json_expired),
        enable_poller=False,
    )
    with TestClient(create_app(settings=s_text_exp)) as c:
        assert c.get("/api/health").json()["gdriveLoggedIn"] is False


def test_health_resolves_bare_gdrive_bin_from_path(
    tmp_path: Path,
    tmp_data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    bin_dir = tmp_path / "custom_bin"
    bin_dir.mkdir()
    mock_bin = bin_dir / "mock_gdrive_bare"
    mock_bin.write_text(
        '#!/bin/sh\necho \'{"authenticated": true, "is_expired": false}\'\n',
        encoding="utf-8",
    )
    os.chmod(mock_bin, 0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}")

    settings = load_settings(
        data_dir=tmp_data_dir,
        db_path=tmp_data_dir / "h_bare.db",
        gdrive_bin="mock_gdrive_bare",
        enable_poller=False,
    )
    with TestClient(create_app(settings=settings)) as c:
        body = c.get("/api/health").json()
        assert body["ok"] is True
        assert body["gdriveLoggedIn"] is True


def test_health_with_unset_db_state_resilience_and_zero_side_effects(
    tmp_path: Path,
) -> None:
    missing_gdrive = str(tmp_path / "no_gdrive")

    # (a) Broken parent path (regular file blocking directory creation) -> HTTP 200, ok=False, dbOk=False
    blocker_file = tmp_path / "blocker_file"
    blocker_file.write_text("not a directory", encoding="utf-8")
    s_broken = load_settings(
        data_dir=tmp_path / "broken_data",
        db_path=blocker_file / "expenses.db",
        gdrive_bin=missing_gdrive,
        enable_poller=False,
    )
    app_broken = create_app(settings=s_broken)
    client_broken = TestClient(app_broken, raise_server_exceptions=False)
    r_broken = client_broken.get("/api/health")
    assert r_broken.status_code == 200
    body_broken = r_broken.json()
    assert body_broken["ok"] is False
    assert body_broken["dbOk"] is False

    # (b) Nonexistent writable db_path -> HTTP 200, ok=False, dbOk=False, ZERO file/dir side effects
    uncreated_dir = tmp_path / "must_not_be_created"
    uncreated_db = uncreated_dir / "expenses.db"
    s_missing_db = load_settings(
        data_dir=uncreated_dir,
        db_path=uncreated_db,
        gdrive_bin=missing_gdrive,
        enable_poller=False,
    )
    app_missing_db = create_app(settings=s_missing_db)
    client_missing_db = TestClient(app_missing_db, raise_server_exceptions=False)
    r_missing = client_missing_db.get("/api/health")
    assert r_missing.status_code == 200
    body_missing = r_missing.json()
    assert body_missing["ok"] is False
    assert body_missing["dbOk"] is False
    assert not uncreated_dir.exists()
    assert not uncreated_db.exists()

    # (c) Corrupt non-SQLite file -> HTTP 200, ok=False, dbOk=False
    corrupt_db = tmp_path / "corrupt.db"
    corrupt_db.write_bytes(b"not a valid sqlite database file!!!")
    s_corrupt = load_settings(
        data_dir=tmp_path,
        db_path=corrupt_db,
        gdrive_bin=missing_gdrive,
        enable_poller=False,
    )
    r_corrupt = TestClient(create_app(settings=s_corrupt), raise_server_exceptions=False).get(
        "/api/health"
    )
    assert r_corrupt.status_code == 200
    assert r_corrupt.json()["dbOk"] is False

    # (d) Valid existing SQLite file with app.state.db unset -> HTTP 200, ok=True, dbOk=True
    valid_db_path = tmp_path / "valid_existing.db"
    valid_db = Database(valid_db_path)
    valid_db.initialize(run_seed=False)
    valid_db.close()
    s_valid = load_settings(
        data_dir=tmp_path,
        db_path=valid_db_path,
        gdrive_bin=missing_gdrive,
        enable_poller=False,
    )
    r_valid = TestClient(create_app(settings=s_valid), raise_server_exceptions=False).get(
        "/api/health"
    )
    assert r_valid.status_code == 200
    assert r_valid.json()["ok"] is True
    assert r_valid.json()["dbOk"] is True


def test_lifespan_closes_db_even_if_poller_hooks_raise(
    tmp_data_dir: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    close_calls: list[str] = []
    real_close = Database.close

    def _spy_close(self: Database) -> None:
        close_calls.append(self.db_path)
        real_close(self)

    monkeypatch.setattr(Database, "close", _spy_close)

    # Case 1: start_poller raises -> db.close() must still run
    bad_start_mod = types.ModuleType("app.services.sheets_sync")

    async def _bad_start(_app: FastAPI) -> None:
        raise RuntimeError("poller start boom")

    bad_start_mod.start_poller = _bad_start  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "app.services.sheets_sync", bad_start_mod)

    s1 = load_settings(data_dir=tmp_data_dir, db_path=tmp_data_dir / "s1.db", enable_poller=True)
    with pytest.raises(RuntimeError, match="poller start boom"), TestClient(create_app(settings=s1)):
        pass
    assert str(s1.db_path) in close_calls

    # Case 2: stop_poller raises -> db.close() must still run
    close_calls.clear()
    bad_stop_mod = types.ModuleType("app.services.sheets_sync")

    async def _ok_start(_app: FastAPI) -> None:
        return None

    async def _bad_stop(_app: FastAPI) -> None:
        raise RuntimeError("poller stop boom")

    bad_stop_mod.start_poller = _ok_start  # type: ignore[attr-defined]
    bad_stop_mod.stop_poller = _bad_stop  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "app.services.sheets_sync", bad_stop_mod)

    s2 = load_settings(data_dir=tmp_data_dir, db_path=tmp_data_dir / "s2.db", enable_poller=True)
    with pytest.raises(RuntimeError, match="poller stop boom"), TestClient(create_app(settings=s2)):
        pass
    assert str(s2.db_path) in close_calls


def test_health_with_connected_real_gdrive_cli(client: TestClient) -> None:
    """Verify /api/health runs cleanly against the connected real /opt/antigravity/bin/gdrive CLI."""
    resp = client.get("/api/health")
    assert resp.status_code == 200
    body = resp.json()
    assert set(body.keys()) == {"ok", "dbOk", "gdriveLoggedIn", "gmailConnected", "version"}
    assert body["ok"] is True
    assert body["dbOk"] is True
    assert body["gdriveLoggedIn"] is True
    assert body["gmailConnected"] is False


def test_check_gdrive_logged_in_kills_process_group_on_cancellation(tmp_path: Path) -> None:
    """Cancelling check_gdrive_logged_in mid-flight must kill the spawned process group cleanly."""
    pid_file = tmp_path / "spawned_pids.txt"
    mock_stalled = tmp_path / "mock_gdrive_stalled"
    mock_stalled.write_text(
        f"#!/bin/sh\n"
        f"sleep 30 &\n"
        f"child=$!\n"
        f"printf '%s %s\\n' \"$$\" \"$child\" > \"{pid_file}\"\n"
        f"wait\n",
        encoding="utf-8",
    )
    os.chmod(mock_stalled, 0o755)

    async def _run_and_cancel() -> list[int]:
        task = asyncio.create_task(check_gdrive_logged_in(str(mock_stalled), timeout_sec=10.0))
        deadline = time.monotonic() + 3.0
        pids: list[int] = []
        while time.monotonic() < deadline:
            if pid_file.exists():
                parts = pid_file.read_text(encoding="utf-8").split()
                if len(parts) == 2:
                    pids = [int(p) for p in parts]
                    break
            await asyncio.sleep(0.02)
        assert len(pids) == 2, "Mock gdrive wrapper did not start within 3s"

        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return pids

    tracked_pids = asyncio.run(_run_and_cancel())

    # Allow brief OS reap window, then verify neither wrapper nor grandchild survives
    deadline = time.monotonic() + 2.0
    alive: list[int] = []
    while time.monotonic() < deadline:
        alive = []
        for pid in tracked_pids:
            try:
                os.kill(pid, 0)
                alive.append(pid)
            except ProcessLookupError:
                pass
        if not alive:
            break
        time.sleep(0.02)
    assert alive == [], f"Orphaned process(es) survived cancellation: {alive}"

