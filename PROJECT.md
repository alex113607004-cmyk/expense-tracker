# Project: 記帳試算表網站與憑證核對系統 (Expense Tracker & Receipt Reconciliation Web App)

## Overview
A full-stack Traditional Chinese (`zh-TW`) personal expense analytics and receipt reconciliation web application backed by the user's private Google Sheet `記帳表單 (回覆)` (`10Y_jQZeyHsoNWCSexd7DzaZ6ABEEKMYdq22uoOlJcMQ`, authoritative tab `表單回覆 1`).

Core capabilities:
1. **Multi-dimensional Expense Analytics Website**: Filter by date range (custom + quick presets), payment method, category/type, reconciliation status, and search keyword to view total spending (`NT$`), percentages, trends, and sortable expense ledger.
2. **Automatic Real-Time Sync with Google Sheets**: Automatically polls and ingests new/updated/deleted rows from `表單回覆 1` via authenticated `gdrive` XLSX export, persists to SQLite with stable row identity, and pushes live updates to open browsers over Server-Sent Events (SSE) without page reload.
3. **Email Receipt / E-Invoice / Bank Payment Notification Reconciliation**: Ingests emails via direct file upload (`.eml`, `.mbox`, `.html`, `.txt`, `.json`), raw email paste, standard IMAP mailbox sync (encrypted credentials), and an optional `GmailAdapter` (activated only when the `gmail` plugin is connected). Parses Taiwan e-invoices (`AB-12345678`, ROC dates), digital receipts, and Taiwan bank/card notifications, and runs a weighted reconciliation engine with an interactive side-by-side verification UI.

---

## Architecture

### Tech Stack
- **Backend**: Python 3.12 (`uv` managed `.venv` at `/home/antigravity/backend/.venv`), FastAPI, Uvicorn, Pydantic v2, SQLite3 (WAL mode), `openpyxl`, `cryptography` (AES-256-GCM), `beautifulsoup4`, `python-multipart`.
- **Frontend**: Node.js 22 (`pnpm`), Vite, React 19 (or 18), TypeScript, Tailwind CSS, Recharts, Lucide icons, DOMPurify.
- **Serving**: Single-port production deployment — FastAPI serves `/api/*` and the compiled Vite SPA (`frontend/dist`) on `http://0.0.0.0:8000` (configurable via `PORT` / `HOST` env vars; `VITE_API_BASE` proxy supported during dev).
- **Timezone Discipline**: All date presets (`本月`, `上月`, `近30天`, `近90天`, `今年`, `全部`) and Excel serial date conversions evaluate in **`Asia/Taipei` (`UTC+8`)**.
- **Google Sheet Transport**: Authenticated `/opt/antigravity/bin/gdrive` CLI (`readonly info --json` + `readonly export <file_id> <tmp.xlsx> --format xlsx`). Public export URLs return HTTP 401 and `gdrive readonly export --format csv` exports only Tab 1 (`篩選總覽`, pre-filtered), so **XLSX export targeting Tab 2 (`表單回覆 1` / table `Form_Responses`) is mandatory**.
- **Plugin Safety Constraint**: ONLY `gdrive` is connected by default. Unconnected plugin CLIs (e.g., `gmail`, `gsheets`) MUST NEVER be invoked unless explicitly connected (`GMAIL_TOKEN_FILE` present and verified).

### Live Sheet Ground-Truth & Parser Invariants (Verified 2026-12-01)
- **File ID**: `10Y_jQZeyHsoNWCSexd7DzaZ6ABEEKMYdq22uoOlJcMQ` (`記帳表單 (回覆)`)
- **Authoritative Tab**: `表單回覆 1` (Excel Table `Form_Responses`, columns `A:G`, frozen header Row 1):
  - `A`: `時間戳記` (Excel serial datetime, epoch `1899-12-30`, `Asia/Taipei`, strictly unique across form rows → canonical `source_key = "ts:" + isoTimestamp`)
  - `B`: `支出日期` (Excel serial date → `YYYY-MM-DD`, canonical filter date; unsorted due to retroactive logging)
  - `C`: `支出類型` (`飲食`, `購物`, `生活用品`, `交通`, dynamically extensible)
  - `D`: `品項` (free-text item description)
  - `E`: `金額(元)` (numeric TWD)
  - `F`: `支付方式` (`現金`, `信用卡`, `金融卡`, blank → MUST normalize to `"未填寫"`)
  - `G`: `備註說明` (merchant/platform notes; optional)
- **Mandatory Defensive Parsing Rules**:
  1. Read ONLY columns `A:G` from `表單回覆 1` (fallback: sheet containing `Form_Responses` or headers `時間戳記` + `支出日期` + `金額(元)`).
  2. Skip rows where `B`/`D`/`E` are all empty (ignores ghost helper formula rows `I85:J92`).
  3. Inspect XLSX cell `number_format` on text column `G`: if numeric with `m-d` date format (e.g., `G4` = `46214.0` from typing `"7-11"`), convert back to `"{month}-{day}"` (`"7-11"`); if integer-valued float (e.g., `G69` = `21.0`), render as integer string (`"21"`).
  4. Blank `F` (`支付方式`) → `"未填寫"`.
  5. Baseline dataset as of `2026-12-01T06:53:32Z`: **82 rows**, total **`NT$ 22,041`**; filtered `expense_date >= 2026-11-05`: **47 rows**, **`NT$ 13,285`** (`飲食` 53.8%, `信用卡` 57.5%).

---

## Code Layout

```
/home/antigravity/
├── PROJECT.md                        # Global architecture, milestones, contracts (this file)
├── TEST_INFRA.md                     # E2E testing methodology & architecture (E2E Track)
├── TEST_READY.md                     # E2E test suite readiness signal (E2E Track)
├── backend/
│   ├── pyproject.toml                # Python dependencies (uv / pytest / ruff)
│   ├── app/
│   │   ├── __init__.py
│   │   ├── main.py                   # FastAPI entrypoint, lifespan (sync poller), static SPA mount
│   │   ├── core/
│   │   │   ├── config.py             # Env & default config (DB path, sheet ID, port, Asia/Taipei)
│   │   │   ├── crypto.py             # AES-256-GCM encryption for IMAP secrets (0600 key file)
│   │   │   ├── errors.py             # Standard {error: {code, message, details}} exception handlers
│   │   │   └── time_utils.py         # Asia/Taipei date helpers, Excel serial & ROC date conversion
│   │   ├── db/
│   │   │   ├── database.py           # SQLite WAL connection manager & migration runner
│   │   │   ├── schema.sql            # Canonical 7-table schema
│   │   │   └── seed.py               # Built-in Taiwan merchant aliases & default app_settings
│   │   ├── models/
│   │   │   └── schemas.py            # Pydantic v2 DTOs matching Interface Contracts
│   │   ├── services/
│   │   │   ├── sheets_parser.py      # M2: XLSX Tab 2 parser with G4/G69/F2/ghost-row handling
│   │   │   ├── sheets_sync.py        # M2: gdrive CLI adapter, two-tier poller, upsert/soft-delete
│   │   │   ├── sse_hub.py            # M2: Async SSE client broadcaster & heartbeat
│   │   │   ├── email_ingest.py       # M3: .eml/.mbox/.html/.txt/.json & paste ingestion + dedup
│   │   │   ├── email_parser.py       # M3: Taiwan e-invoice, receipt & bank alert parser chain
│   │   │   ├── imap_sync.py          # M3: IMAP SSL client, test connection & incremental fetch
│   │   │   ├── gmail_adapter.py      # M3: Pluggable Gmail CLI adapter (strictly gated on connection)
│   │   │   ├── reconciler.py         # M3: Weighted 0-100 scoring, discrepancy, rejection & 1-to-many
│   │   │   └── analytics_service.py  # M4: Filtered KPI, breakdown, time-series & CSV export engine
│   │   └── routers/
│   │       ├── health.py             # M1: GET /api/health
│   │       ├── sync.py               # M2: /api/sync/*
│   │       ├── events.py             # M2: GET /api/events (SSE)
│   │       ├── emails.py             # M3: /api/emails/*
│   │       ├── reconciliations.py    # M3: /api/reconciliations/*
│   │       ├── settings.py           # M3: /api/settings/*
│   │       ├── analytics.py          # M4: GET /api/analytics/summary
│   │       └── expenses.py           # M4: /api/expenses/*
│   └── tests/                        # Backend unit & API integration tests (pytest)
│       ├── conftest.py
│       ├── test_foundation.py        # M1
│       ├── test_sheets_sync.py       # M2
│       ├── test_email_reconcile.py   # M3
│       └── test_analytics_api.py     # M4
├── frontend/
│   ├── package.json                  # pnpm + Vite + React + TypeScript + Tailwind + Recharts
│   ├── tsconfig.json
│   ├── vite.config.ts
│   ├── index.html
│   └── src/
│       ├── main.tsx
│       ├── App.tsx                   # App shell, navigation tabs, SSE provider, global toasts
│       ├── types/api.ts              # TypeScript interfaces matching backend DTOs
│       ├── api/client.ts             # Typed fetch client + EventSource SSE hook
│       ├── utils/format.ts           # NT$ currency, percentage, Asia/Taipei date presets
│       ├── components/
│       │   ├── layout/               # Header, SyncStatusWidget, NavigationTabs, ToastContainer
│       │   ├── dashboard/            # FilterBar, KpiCards, BreakdownCharts, TrendChart, ExpenseLedger, ExpenseDetailDrawer
│       │   ├── reconciliation/       # M5: StatusStrip, PairComparisonCard, ImportEmailModal, ManualPairModal, UnmatchedEmailsTab, EditEmailModal
│       │   └── settings/             # M5: SheetSyncSettings, ImapAccountsPanel, MerchantAliasPanel, MatchingRulesPanel
│       └── pages/
│           ├── DashboardPage.tsx     # M4
│           ├── ReconciliationPage.tsx# M5
│           └── SettingsPage.tsx      # M5
├── tests/
│   └── e2e/                          # E2E Testing Track (opaque-box Playwright + API tests, Tiers 1-5)
├── data/                             # Runtime SQLite DB & local encryption key (gitignored)
└── scripts/
    └── start.sh                      # Production build/start helper script
```

---

## Feature Inventory

Every feature identified during Survey is assigned to an implementation milestone (zero unassigned features):

| # | Feature | Description | Milestone | Source |
|---|---------|-------------|-----------|--------|
| F1 | SQLite Storage & Schema | 7-table WAL-mode SQLite schema (`expenses`, `sync_runs`, `email_records`, `reconciliations`, `merchant_aliases`, `imap_accounts`, `app_settings`) with migrations and seed data | M1 | Survey 2, 3 |
| F2 | Timezone & Security Foundation | `Asia/Taipei` date/Excel/ROC utilities, AES-256-GCM secret encryption (`0600` key), standardized `zh-TW` error envelope, `/api/health` | M1 | Survey 1, 3 |
| F3 | Google Sheets XLSX Ingestion & Defensive Parser | `gdrive readonly export --format xlsx`, Tab 2 (`表單回覆 1` / `Form_Responses`) targeting, `A:G` column bounds, ghost-row skip (`R85:R92`), `G4` (`7-11`) & `G69` (`21`) normalization, blank `支付方式` → `未填寫` | M2 | Survey 1, 3 |
| F4 | Stable Row Identity & Diff/Upsert | `source_key` (`ts:<iso>` + hash fallback), in-place update preserving manual reconciliation links, `needs_review` alert on edited amount/date, soft-delete (`is_deleted=1`) | M2 | Survey 1, 3 |
| F5 | Background Auto-Sync Poller & Manual Trigger | Configurable two-tier background poller (`gdrive readonly info --json` fast check + periodic direct XLSX export to defeat Drive's 24s `modifiedTime` coalescing lag), manual force sync (`/api/sync/trigger`), sync run history, graceful auth/network error retention | M2 | Survey 1, 2, 3 |
| F6 | Real-Time SSE Broadcast Hub | `GET /api/events` (`connected`, `sync_started`, `sync_completed`, `sync_error`, `reconciliation_updated`) with keep-alive heartbeats so browser auto-updates without reload | M2 | Survey 2, 3 |
| F7 | Multi-Mode Email Ingestion & Dedup | Upload `.eml`, `.mbox`, `.html`, `.txt`, `.json` (batch) + raw text/HTML paste (with `dryRun` preview) + deduplication via `Message-ID` / SHA-256 fingerprint | M3 | Survey 2, 3 |
| F8 | Live Email Sync (IMAP + Pluggable Gmail Adapter) | Standard SSL IMAP client (`imaplib`) with encrypted credentials, connection test, incremental UID sync + `GmailAdapter` strictly gated on connected `gmail` plugin (`GMAIL_TOKEN_FILE`) | M3 | Survey 2, 3 |
| F9 | Taiwan E-Invoice, Receipt & Bank Alert Parsers | Specialist parsers for Taiwan e-invoices (`AB-12345678`, ROC dates, tax ID), digital receipts (`foodpanda`, `Shopee`, `Uber`, `OpenAI/Stripe` FX, `Apple`, `LINE Pay`, `街口`, etc.), and Taiwan bank/card alerts (bank name, `末四碼`, card type) + seeded/editable Taiwan merchant alias dictionary | M3 | Survey 1, 3 |
| F10 | Weighted Reconciliation Engine | 0–100 multi-signal scoring (amount +45, date ±3d +25, merchant alias/similarity +20, payment channel +10), `suggested` / `matched` / `discrepancy` / `rejected` / `exempt` states, 1-to-many expense↔email linking, manual pair/confirm/reject/unpair/exempt/ignore APIs, inline email edit & re-match | M3 | Survey 3 |
| F11 | Filtered Analytics & Ledger API | `/api/analytics/summary` (KPIs, share of all-time, previous-period comparison, reconciliation rate, category & payment breakdowns with `%`, day/week/month trend series, dynamic facets), `/api/expenses` (filter/sort/paginate/detail/exempt/batch-exempt), UTF-8 BOM CSV export (`/api/expenses/export.csv`) | M4 | Survey 1, 3 |
| F12 | `zh-TW` Multi-Dimensional Filter Bar | Sticky URL-synced filter bar: custom `開始日期`/`結束日期` with validation (`開始日期不可晚於結束日期`), quick presets (`本月`, `上月`, `近30天`, `近90天`, `今年`, `全部`), dynamic multi-select `支付方式` & `支出類型`, `核對狀態` pills, debounced search, active chips & one-click reset | M4 | Survey 1, 3 |
| F13 | KPI Cards, Interactive Charts & Expense Ledger UI | 4 KPI summary cards, interactive `支出類型佔比` & `支付方式佔比` Doughnut charts + ranked percentage tables (click-to-cross-filter), switchable `每日/每週/每月` stacked/total Trend chart, sortable `支出明細表` with `ExpenseDetailDrawer`, CSV download, empty-state copy, live SSE sync header widget, toast & new-row highlight | M4 | Survey 1, 3 |
| F14 | Reconciliation Center UI (`憑證核對中心`) | Status KPI filter strip, side-by-side Expense vs Email comparison cards with 0–100 score breakdown chips & DOMPurify-sanitized email viewer, one-click Confirm/Reject/Manual Pair/Unpair/Exempt/Batch-Exempt-Cash/Discrepancy resolution, drag-and-drop file upload & raw paste modal with live preview, `有通知未記帳` unmatched email queue, inline parsed-field edit | M5 | Survey 3 |
| F15 | Settings & Configuration UI (`設定`) + Production SPA Serving | Sheet Sync config & history viewer, IMAP account CRUD + test + sync + Gmail adapter status indicator, Merchant Alias Dictionary editor, Reconciliation matching threshold config, FastAPI serving built Vite SPA on single port (`0.0.0.0:8000`) + startup script | M5 | Survey 2, 3 |
| F16 | Opaque-Box E2E Test Suite (Tiers 1–4) & Tier 5 Hardening | Independent requirement-driven Playwright + API E2E suite covering all user features, boundary cases, cross-feature interactions, real-world scenarios, and white-box adversarial coverage hardening | M6 / E2E Track | Project Pattern |

---

## Milestones

| # | Name | Scope | Dependencies | Status | Sub-Orchestrator / Notes |
|---|------|-------|--------------|--------|--------------------------|
| M1 | Backend Foundation, SQLite Storage & Domain Models | `backend/pyproject.toml`, `backend/app/core/*`, `backend/app/db/*`, `backend/app/models/schemas.py`, `backend/app/routers/health.py`, `backend/app/main.py` skeleton, `backend/tests/test_foundation.py` (F1, F2) | none | DONE | `4360e5669d78b4d1c991d9494bd33cee` (`sub_orch_m1_resume`, Iter 4 unanimous 5/5 PASS; 30/30 pytest, ruff clean) |
| M2 | Google Sheets Auto-Sync Engine & SSE Hub | `backend/app/services/sheets_parser.py`, `sheets_sync.py`, `sse_hub.py`, `backend/app/routers/sync.py`, `events.py`, lifespan poller wiring, `backend/tests/test_sheets_sync.py` (F3, F4, F5, F6) | M1 | IN_PROGRESS | `6ee83e4dc7b3565c97af214ce30f36cd` (`sub_orch_m2`, parallel with M3) |
| M3 | Email Ingestion, Parsers, IMAP/Gmail Adapters & Reconciliation Engine | `backend/app/services/email_ingest.py`, `email_parser.py`, `imap_sync.py`, `gmail_adapter.py`, `reconciler.py`, `backend/app/routers/emails.py`, `reconciliations.py`, `settings.py`, `backend/tests/test_email_reconcile.py` (F7, F8, F9, F10) | M1 | IN_PROGRESS | `c57cc056030c8b8f98f5bce4b9a8a704` (`sub_orch_m3`, parallel with M2) |
| M4 | Analytics API & `zh-TW` Dashboard Frontend | `backend/app/services/analytics_service.py`, `backend/app/routers/analytics.py`, `expenses.py`, `backend/tests/test_analytics_api.py`, full `frontend/` scaffold + `DashboardPage` + FilterBar + KPIs + Charts + Ledger + DetailDrawer + Live SSE Header (F11, F12, F13) | M2, M3 | PLANNED | — |
| M5 | Reconciliation UI, Settings UI & Production SPA Integration | `frontend/src/pages/ReconciliationPage.tsx`, `SettingsPage.tsx`, `components/reconciliation/*`, `components/settings/*`, FastAPI static SPA serving + `scripts/start.sh` + live smoke verification (F14, F15) | M3, M4 | PLANNED | — |
| M6 | Final Milestone: E2E Acceptance (Tiers 1–4) & Tier 5 Hardening | Phase 1: Pass 100% E2E Tiers 1–4 sequentially after `TEST_READY.md`; Phase 2: Adversarial Tier 5 coverage hardening (F16) | M5, `TEST_READY.md` | PLANNED | — |
| E2E | E2E Testing Track (Parallel) | Create `TEST_INFRA.md`, build independent opaque-box test harness & Tiers 1–4 tests under `tests/e2e/`, publish `TEST_READY.md` | none (runs parallel) | DONE | `60d5bbe12a05a8e5ee36d8ea8e3f3a89` (`sub_orch_e2e_resume`, Iter 3 unanimous 5/5 PASS; `/home/antigravity/TEST_READY.md` published; 7 self-checks + 85 T1–T4 tests) |

---

## Interface Contracts

### 1. SQLite Schema (`backend/app/db/schema.sql`)
- `PRAGMA journal_mode = WAL; PRAGMA foreign_keys = ON;`
- **Tables**:
  1. `expenses(id PK, source_key UNIQUE, sheet_row_number, submitted_at, expense_date, category, item, amount, currency DEFAULT 'TWD', payment_method DEFAULT '未填寫', note DEFAULT '', content_hash, is_exempt DEFAULT 0, exempt_reason, needs_review DEFAULT 0, is_deleted DEFAULT 0, first_synced_at, last_synced_at, last_sync_run_id FK)`
  2. `sync_runs(id PK, source_type IN ('google_sheet','imap','gmail','manual_import'), trigger IN ('auto','manual','startup'), status IN ('running','success','no_change','error'), remote_modified_time, rows_total, rows_added, rows_updated, rows_deleted, error_message, started_at, finished_at)`
  3. `email_records(id PK, dedup_key UNIQUE, ingest_source IN ('imap','gmail','upload_eml','upload_mbox','upload_file','paste','json_import'), source_filename, message_id, sender, subject, received_at, doc_type IN ('e_invoice','receipt','bank_notification','unknown'), tx_date, amount, currency DEFAULT 'TWD', original_amount, original_currency, merchant_raw, merchant_norm, invoice_number, seller_tax_id, bank_name, card_last4, payment_hint, order_id, parse_confidence, extracted_json, raw_text, raw_html, is_ignored DEFAULT 0, manually_edited DEFAULT 0, created_at, updated_at)`
  4. `reconciliations(id PK, expense_id FK, email_id FK, status IN ('suggested','matched','discrepancy','rejected'), match_source IN ('auto','manual'), score, score_breakdown, amount_delta, date_delta_days, discrepancy_reason, user_note, created_at, updated_at, UNIQUE(expense_id, email_id))`
  5. `merchant_aliases(id PK, canonical, alias UNIQUE, is_builtin DEFAULT 0)`
  6. `imap_accounts(id PK, label, host, port DEFAULT 993, secure DEFAULT 1, username, password_encrypted, folders_json DEFAULT '["INBOX"]', lookback_days DEFAULT 60, subject_keywords DEFAULT '', last_uid DEFAULT 0, last_synced_at, enabled DEFAULT 1, created_at, updated_at)`
  7. `app_settings(key PK, value_json, updated_at)`

### 2. JSON Naming & Error Envelope
- All JSON request/response payloads use **camelCase** keys (Pydantic `alias_generator` / explicit field aliases, with `populate_by_name=True`).
- All non-2xx API responses return:
  ```json
  { "error": { "code": "ERROR_CODE", "message": "使用者友善繁體中文訊息", "details": {} } }
  ```

### 3. REST API Endpoints (`/api/*`)

| Endpoint | Methods | Contract |
|---|---|---|
| `/api/health` | `GET` | `{ ok, dbOk, gdriveLoggedIn, gmailConnected, version }` |
| `/api/analytics/summary` | `GET` | Query: `startDate`, `endDate`, `categories` (repeatable or comma-sep), `paymentMethods`, `reconciliationStates`, `search`, `granularity` (`day`\|`week`\|`month`). Validates `startDate <= endDate` (HTTP 400 `INVALID_DATE_RANGE`, message `開始日期不可晚於結束日期`). Returns `{ kpis, byCategory, byPaymentMethod, timeSeries, facets }`. |
| `/api/expenses` | `GET` | Same filter params + `sortBy` (`expenseDate`\|`amount`\|`category`\|`paymentMethod`\|`reconciliationState`), `sortDir` (`asc`\|`desc`), `page` (default 1), `pageSize` (default 50, max 500) → `{ items: ExpenseDTO[], total, page, pageSize }`. |
| `/api/expenses/export.csv` | `GET` | Same filter params → UTF-8 BOM (`\ufeff`) `text/csv` attachment with `支出日期,支出類型,品項,金額(元),支付方式,備註說明,核對狀態,表單提交時間`. |
| `/api/expenses/{id}` | `GET` | `{ expense, links, candidates }` |
| `/api/expenses/{id}/exempt` | `PATCH` | `{ isExempt: boolean, reason?: string }` → `{ expense }` |
| `/api/expenses/batch-exempt` | `POST` | `{ expenseIds: number[], reason?: string }` → `{ updatedCount }` |
| `/api/sync/status` | `GET` | `{ sheetId, sheetName, targetTab, autoSyncEnabled, pollIntervalSec, state, lastSyncAt, lastModifiedTime, totalExpenses, lastError, recentRuns }` |
| `/api/sync/trigger` | `POST` | `{ force?: boolean }` → `{ run, addedIds, updatedIds, deletedIds }` |
| `/api/sync/config` | `PATCH` | `{ autoSyncEnabled?, pollIntervalSec?, sheetId?, targetTab? }` → `SyncStatusResponse` |
| `/api/events` | `GET` | SSE (`text/event-stream`), heartbeat `: ping\n\n` every 25s. Events: `connected`, `sync_started`, `sync_completed`, `sync_error`, `reconciliation_updated`. |
| `/api/emails` | `GET` | Query: `docType`, `status`, `search`, `startDate`, `endDate`, `page`, `pageSize` → `{ items: EmailRecordDTO[], total }` |
| `/api/emails/{id}` | `GET`, `PATCH`, `DELETE` | `GET` → `{ email, rawText, rawHtml, links }`; `PATCH` updates parsed fields / `isIgnored` & recomputes suggestions; `DELETE` removes email & links. |
| `/api/emails/import/files` | `POST` | Multipart `files` (`.eml`, `.mbox`, `.html`, `.htm`, `.txt`, `.json`) → `{ imported, duplicatesSkipped, failed, emails, newSuggestionsCount }` |
| `/api/emails/import/paste` | `POST` | `{ subject?, sender?, receivedAt?, content, dryRun? }` → `{ parsed, savedEmail?, duplicate?, newSuggestionsCount }` |
| `/api/reconciliations` | `GET` | Query: `status`, `startDate`, `endDate`, `search` → `{ summary, pairs, unmatchedExpenses, unmatchedEmails }` |
| `/api/reconciliations/run` | `POST` | Re-run auto-matching on unconfirmed items → `{ suggested, discrepancies, durationMs }` |
| `/api/reconciliations/pair` | `POST` | `{ expenseId, emailId, userNote? }` → `{ reconciliation }` |
| `/api/reconciliations/{id}/confirm` | `POST` | `{ userNote? }` → `{ reconciliation }` |
| `/api/reconciliations/{id}/reject` | `POST` | → `{ reconciliation }` |
| `/api/reconciliations/{id}` | `DELETE` | Unpair link → `{ deleted: true }` |
| `/api/settings/imap` | `GET`, `POST` | List (passwords masked/omitted) / Create IMAP account |
| `/api/settings/imap/{id}` | `PATCH`, `DELETE` | Update / Delete IMAP account |
| `/api/settings/imap/{id}/test` | `POST` | Test IMAP connectivity → `{ ok, folders, messageCount, error? }` |
| `/api/settings/imap/{id}/sync` | `POST` | Sync emails from IMAP → `{ fetched, imported, duplicatesSkipped, newSuggestions }` |
| `/api/settings/gmail/status` | `GET` | `{ connected: boolean, message: string }` (checks `GMAIL_TOKEN_FILE`, NEVER executes `gmail` CLI when disconnected) |
| `/api/settings/gmail/sync` | `POST` | If connected, syncs via `gmail readonly read`; if disconnected, returns HTTP 400 `GMAIL_NOT_CONNECTED` without running CLI |
| `/api/settings/aliases` | `GET`, `POST` | List / Add merchant alias `{ canonical, alias }` |
| `/api/settings/aliases/{id}` | `DELETE` | Delete merchant alias |
| `/api/settings/matching` | `GET`, `PATCH` | View / update `{ dateWindowDays, amountToleranceFixed, amountTolerancePct, autoSuggestMinScore, discrepancyMinScore }` |

### 4. Canonical Build, Run & Test Commands
- **Backend tests**: `cd /home/antigravity/backend && .venv/bin/pytest -q` (or `uv run pytest -q`)
- **Frontend build**: `cd /home/antigravity/frontend && pnpm build`
- **Frontend typecheck**: `cd /home/antigravity/frontend && pnpm exec tsc --noEmit`
- **Run server (single-port production)**: `cd /home/antigravity/backend && .venv/bin/uvicorn app.main:app --host 0.0.0.0 --port 8000`
- **E2E tests**: Defined in `TEST_READY.md` (run via `pytest` + Playwright against isolated test DB / port).

---

## Write Ownership Matrix (No Concurrent File Conflicts)
- **M1**: `backend/pyproject.toml`, `backend/app/__init__.py`, `backend/app/main.py` (skeleton), `backend/app/core/*`, `backend/app/db/*`, `backend/app/models/schemas.py`, `backend/app/routers/health.py`, `backend/tests/conftest.py`, `backend/tests/test_foundation.py`
- **M2**: `backend/app/services/sheets_parser.py`, `backend/app/services/sheets_sync.py`, `backend/app/services/sse_hub.py`, `backend/app/routers/sync.py`, `backend/app/routers/events.py`, `backend/tests/test_sheets_sync.py` (NOTE: M2 and M3 run in parallel — M2 MUST NOT edit `backend/app/main.py` router registration until M2/M3 merge OR M1 registers optional routers cleanly via a dedicated `register_routers()` hook / M2 owns `sync`+`events` router modules and M4 wires all routers into `main.py`? Better: M1 creates stub router placeholders OR `main.py` imports `sync`, `events`, `emails`, `reconciliations`, `settings`, `analytics`, `expenses` lazily via `importlib` if present, so M2 and M3 NEVER touch `main.py` concurrently!)
  - **CRITICAL CONCURRENCY RULE**: M1's `backend/app/main.py` dynamically loads any existing router modules (`health`, `sync`, `events`, `emails`, `reconciliations`, `settings`, `analytics`, `expenses`) AND lifespan hooks (`sheets_sync.start_poller` if present), so M2 and M3 have **100% disjoint file ownership** and can execute in parallel with zero merge conflicts!
- **M3**: `backend/app/services/email_ingest.py`, `backend/app/services/email_parser.py`, `backend/app/services/imap_sync.py`, `backend/app/services/gmail_adapter.py`, `backend/app/services/reconciler.py`, `backend/app/routers/emails.py`, `backend/app/routers/reconciliations.py`, `backend/app/routers/settings.py`, `backend/tests/test_email_reconcile.py`
- **M4**: `backend/app/services/analytics_service.py`, `backend/app/routers/analytics.py`, `backend/app/routers/expenses.py`, `backend/tests/test_analytics_api.py`, `frontend/*` (except `pages/ReconciliationPage.tsx`, `pages/SettingsPage.tsx`, `components/reconciliation/*`, `components/settings/*` which M4 creates as minimal route placeholders or M5 fills)
- **M5**: `frontend/src/pages/ReconciliationPage.tsx`, `frontend/src/pages/SettingsPage.tsx`, `frontend/src/components/reconciliation/*`, `frontend/src/components/settings/*`, `backend/app/main.py` (final SPA mount & static fallback), `scripts/start.sh`
- **E2E Track**: `TEST_INFRA.md`, `TEST_READY.md`, `tests/e2e/*` (ZERO overlap with Implementation Track!)
