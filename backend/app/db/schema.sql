-- Canonical 7-table SQLite schema for Expense Tracker & Receipt Reconciliation Web App
-- Safe to execute idempotently via CREATE TABLE IF NOT EXISTS / CREATE INDEX IF NOT EXISTS.
-- Note: PRAGMA foreign_keys and PRAGMA busy_timeout are per-connection and are also
-- enforced on every opened sqlite3.Connection in backend/app/db/database.py.

PRAGMA foreign_keys = ON;

-- =============================================================================
-- 1. sync_runs — Sync execution history (Google Sheets, IMAP, Gmail, manual)
--    Created first because expenses.last_sync_run_id references sync_runs(id).
-- =============================================================================
CREATE TABLE IF NOT EXISTS sync_runs (
    id                   INTEGER PRIMARY KEY AUTOINCREMENT,
    source_type          TEXT    NOT NULL CHECK (source_type IN ('google_sheet', 'imap', 'gmail', 'manual_import')),
    trigger              TEXT    NOT NULL CHECK (trigger IN ('auto', 'manual', 'startup')),
    status               TEXT    NOT NULL CHECK (status IN ('running', 'success', 'no_change', 'error')),
    remote_modified_time TEXT,
    rows_total           INTEGER NOT NULL DEFAULT 0 CHECK (rows_total >= 0),
    rows_added           INTEGER NOT NULL DEFAULT 0 CHECK (rows_added >= 0),
    rows_updated         INTEGER NOT NULL DEFAULT 0 CHECK (rows_updated >= 0),
    rows_deleted         INTEGER NOT NULL DEFAULT 0 CHECK (rows_deleted >= 0),
    error_message        TEXT,
    started_at           TEXT    NOT NULL,
    finished_at          TEXT
);

CREATE INDEX IF NOT EXISTS idx_sync_runs_source_started
    ON sync_runs(source_type, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_sync_runs_started
    ON sync_runs(started_at DESC);

-- =============================================================================
-- 2. expenses — Canonical expense records synced from Google Sheet ('表單回覆 1')
-- =============================================================================
CREATE TABLE IF NOT EXISTS expenses (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    source_key        TEXT    NOT NULL UNIQUE,             -- "ts:<iso>" or "hash:<sha256>"
    sheet_row_number  INTEGER,                             -- Last observed 1-based row in Tab 2
    submitted_at      TEXT,                                -- ISO-8601 Asia/Taipei (Col A 時間戳記)
    expense_date      TEXT    NOT NULL CHECK (length(expense_date) = 10), -- YYYY-MM-DD (Col B 支出日期)
    category          TEXT    NOT NULL,                    -- Col C 支出類型
    item              TEXT    NOT NULL,                    -- Col D 品項
    amount            REAL    NOT NULL,                    -- Col E 金額(元)
    currency          TEXT    NOT NULL DEFAULT 'TWD',
    payment_method    TEXT    NOT NULL DEFAULT '未填寫',    -- Col F 支付方式 (blank -> '未填寫')
    note              TEXT    NOT NULL DEFAULT '',         -- Col G 備註說明 ('7-11' / '21' preserved)
    content_hash      TEXT    NOT NULL,                    -- SHA-256 of normalized cols B..G
    is_exempt         INTEGER NOT NULL DEFAULT 0 CHECK (is_exempt IN (0, 1)),
    exempt_reason     TEXT,
    needs_review      INTEGER NOT NULL DEFAULT 0 CHECK (needs_review IN (0, 1)),
    is_deleted        INTEGER NOT NULL DEFAULT 0 CHECK (is_deleted IN (0, 1)),
    first_synced_at   TEXT    NOT NULL,
    last_synced_at    TEXT    NOT NULL,
    last_sync_run_id  INTEGER REFERENCES sync_runs(id) ON DELETE SET NULL
);

CREATE INDEX IF NOT EXISTS idx_expenses_date
    ON expenses(expense_date DESC) WHERE is_deleted = 0;
CREATE INDEX IF NOT EXISTS idx_expenses_category
    ON expenses(category, expense_date DESC) WHERE is_deleted = 0;
CREATE INDEX IF NOT EXISTS idx_expenses_payment
    ON expenses(payment_method, expense_date DESC) WHERE is_deleted = 0;
CREATE INDEX IF NOT EXISTS idx_expenses_is_deleted
    ON expenses(is_deleted, expense_date DESC);
CREATE INDEX IF NOT EXISTS idx_expenses_last_sync_run
    ON expenses(last_sync_run_id);

-- =============================================================================
-- 3. email_records — Ingested receipts, Taiwan e-invoices, & bank notifications
-- =============================================================================
CREATE TABLE IF NOT EXISTS email_records (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    dedup_key          TEXT    NOT NULL UNIQUE,            -- RFC Message-ID or SHA-256 fingerprint
    ingest_source      TEXT    NOT NULL CHECK (
                           ingest_source IN (
                               'imap', 'gmail', 'upload_eml', 'upload_mbox',
                               'upload_file', 'paste', 'json_import'
                           )
                       ),
    source_filename    TEXT,
    message_id         TEXT,
    sender             TEXT    NOT NULL DEFAULT '',
    subject            TEXT    NOT NULL DEFAULT '',
    received_at        TEXT,                               -- ISO-8601 Asia/Taipei
    doc_type           TEXT    NOT NULL DEFAULT 'unknown' CHECK (
                           doc_type IN ('e_invoice', 'receipt', 'bank_notification', 'unknown')
                       ),
    tx_date            TEXT    CHECK (tx_date IS NULL OR length(tx_date) = 10), -- YYYY-MM-DD
    amount             REAL,                               -- Extracted TWD amount (if known)
    currency           TEXT    NOT NULL DEFAULT 'TWD',
    original_amount    REAL,                               -- FX original amount (e.g., USD 20.00)
    original_currency  TEXT,                               -- FX ISO code (e.g., 'USD', 'CNY')
    merchant_raw       TEXT    NOT NULL DEFAULT '',
    merchant_norm      TEXT    NOT NULL DEFAULT '',
    invoice_number     TEXT,                               -- e.g., 'AB-12345678'
    seller_tax_id      TEXT,                               -- 8-digit 統一編號
    bank_name          TEXT,                               -- e.g., '國泰世華', '中國信託'
    card_last4         TEXT,                               -- e.g., '4321'
    payment_hint       TEXT,                               -- '信用卡' | '金融卡' | '行動支付' | '轉帳'
    order_id           TEXT,
    parse_confidence   REAL    NOT NULL DEFAULT 0 CHECK (parse_confidence >= 0 AND parse_confidence <= 1),
    extracted_json     TEXT    NOT NULL DEFAULT '{}',
    raw_text           TEXT    NOT NULL DEFAULT '',
    raw_html           TEXT    NOT NULL DEFAULT '',
    is_ignored         INTEGER NOT NULL DEFAULT 0 CHECK (is_ignored IN (0, 1)),
    manually_edited    INTEGER NOT NULL DEFAULT 0 CHECK (manually_edited IN (0, 1)),
    created_at         TEXT    NOT NULL,
    updated_at         TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_emails_tx_date
    ON email_records(tx_date DESC) WHERE is_ignored = 0;
CREATE INDEX IF NOT EXISTS idx_emails_amount
    ON email_records(amount) WHERE is_ignored = 0;
CREATE INDEX IF NOT EXISTS idx_emails_doc_type
    ON email_records(doc_type, is_ignored, tx_date DESC);
CREATE INDEX IF NOT EXISTS idx_emails_is_ignored
    ON email_records(is_ignored, received_at DESC);
CREATE INDEX IF NOT EXISTS idx_emails_invoice_number
    ON email_records(invoice_number) WHERE invoice_number IS NOT NULL;

-- =============================================================================
-- 4. reconciliations — Many-to-many / 1-to-many links between expenses & emails
-- =============================================================================
CREATE TABLE IF NOT EXISTS reconciliations (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    expense_id          INTEGER NOT NULL REFERENCES expenses(id) ON DELETE CASCADE,
    email_id            INTEGER NOT NULL REFERENCES email_records(id) ON DELETE CASCADE,
    status              TEXT    NOT NULL CHECK (status IN ('suggested', 'matched', 'discrepancy', 'rejected')),
    match_source        TEXT    NOT NULL CHECK (match_source IN ('auto', 'manual')),
    score               REAL    NOT NULL DEFAULT 0 CHECK (score >= 0 AND score <= 100),
    score_breakdown     TEXT    NOT NULL DEFAULT '{}',     -- JSON {amountScore, dateScore, merchantScore, paymentScore}
    amount_delta        REAL    DEFAULT 0,                 -- email.amount - expense.amount
    date_delta_days     INTEGER DEFAULT 0,                 -- days(email.tx_date - expense.expense_date)
    discrepancy_reason  TEXT,
    user_note           TEXT,
    created_at          TEXT    NOT NULL,
    updated_at          TEXT    NOT NULL,
    UNIQUE(expense_id, email_id)
);

CREATE INDEX IF NOT EXISTS idx_recon_expense_status
    ON reconciliations(expense_id, status);
CREATE INDEX IF NOT EXISTS idx_recon_email_status
    ON reconciliations(email_id, status);
CREATE INDEX IF NOT EXISTS idx_recon_status_updated
    ON reconciliations(status, updated_at DESC);

-- =============================================================================
-- 5. merchant_aliases — Seeded + user-editable Taiwan merchant alias dictionary
-- =============================================================================
CREATE TABLE IF NOT EXISTS merchant_aliases (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    canonical   TEXT    NOT NULL,                          -- Normalized lowercase canonical key (e.g. 'foodpanda')
    alias       TEXT    NOT NULL UNIQUE,                   -- Normalized lowercase trimmed alias (e.g. '熊貓')
    is_builtin  INTEGER NOT NULL DEFAULT 0 CHECK (is_builtin IN (0, 1))
);

CREATE INDEX IF NOT EXISTS idx_merchant_aliases_canonical
    ON merchant_aliases(canonical);

-- =============================================================================
-- 6. imap_accounts — Encrypted IMAP mailbox configurations
-- =============================================================================
CREATE TABLE IF NOT EXISTS imap_accounts (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    label               TEXT    NOT NULL,
    host                TEXT    NOT NULL,
    port                INTEGER NOT NULL DEFAULT 993 CHECK (port >= 1 AND port <= 65535),
    secure              INTEGER NOT NULL DEFAULT 1 CHECK (secure IN (0, 1)),
    username            TEXT    NOT NULL,
    password_encrypted  TEXT    NOT NULL,                  -- AES-256-GCM ciphertext (from core/crypto.py)
    folders_json        TEXT    NOT NULL DEFAULT '["INBOX"]',
    lookback_days       INTEGER NOT NULL DEFAULT 60 CHECK (lookback_days >= 1 AND lookback_days <= 3650),
    subject_keywords    TEXT    NOT NULL DEFAULT '',
    last_uid            INTEGER NOT NULL DEFAULT 0 CHECK (last_uid >= 0),
    last_synced_at      TEXT,
    enabled             INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    created_at          TEXT    NOT NULL,
    updated_at          TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_imap_accounts_enabled
    ON imap_accounts(enabled);

-- =============================================================================
-- 7. app_settings — Key-value JSON settings store
-- =============================================================================
CREATE TABLE IF NOT EXISTS app_settings (
    key        TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
