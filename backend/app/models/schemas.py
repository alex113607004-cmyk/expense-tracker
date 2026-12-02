"""Canonical Pydantic v2 domain models and camelCase API DTOs."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pydantic.alias_generators import to_camel

_MISSING = object()


class CamelModel(BaseModel):
    """Canonical base DTO: camelCase JSON serialization + snake/camel input."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        populate_by_name=True,
        from_attributes=True,
        serialize_by_alias=True,
        allow_inf_nan=False,
    )

    @model_validator(mode="before")
    @classmethod
    def _coerce_sqlite_row(cls, data: Any) -> Any:
        if isinstance(data, sqlite3.Row):
            return dict(data)
        return data


# =============================================================================
# Canonical Domain Enums (Literals)
# =============================================================================
ReconciliationState = Literal[
    "unmatched", "suggested", "matched", "discrepancy", "exempt"
]
ReconciliationLinkStatus = Literal[
    "suggested", "matched", "discrepancy", "rejected"
]
MatchSource = Literal["auto", "manual"]

EmailDocType = Literal[
    "e_invoice", "receipt", "bank_notification", "unknown"
]
EmailIngestSource = Literal[
    "imap", "gmail", "upload_eml", "upload_mbox", "upload_file", "paste", "json_import"
]
EmailReconciliationStatus = Literal[
    "matched", "suggested", "discrepancy", "unmatched", "ignored"
]

SyncSourceType = Literal["google_sheet", "imap", "gmail", "manual_import"]
SyncTrigger = Literal["auto", "manual", "startup"]
SyncRunStatus = Literal["running", "success", "no_change", "error"]
SyncEngineState = Literal["idle", "syncing", "error"]

Granularity = Literal["day", "week", "month"]
ExpenseSortBy = Literal[
    "expenseDate", "amount", "category", "paymentMethod", "reconciliationState"
]
SortDir = Literal["asc", "desc"]
SseEventType = Literal[
    "connected", "sync_started", "sync_completed", "sync_error", "reconciliation_updated"
]


# =============================================================================
# A. Error Envelope
# =============================================================================
class ErrorDetail(CamelModel):
    code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


class ErrorResponse(CamelModel):
    error: ErrorDetail


# =============================================================================
# B. Health
# =============================================================================
class HealthResponse(CamelModel):
    ok: bool
    db_ok: bool
    gdrive_logged_in: bool
    gmail_connected: bool
    version: str


# =============================================================================
# C. Core Leaf Entities
# =============================================================================
class ScoreBreakdown(CamelModel):
    amount_score: float = 0.0
    date_score: float = 0.0
    merchant_score: float = 0.0
    payment_score: float = 0.0
    notes: list[str] = Field(default_factory=list)


class LinkedEmailSummary(CamelModel):
    reconciliation_id: int
    email_id: int
    status: ReconciliationLinkStatus
    match_source: MatchSource
    score: float = 0.0
    doc_type: EmailDocType = "unknown"
    merchant_raw: str = ""
    merchant_norm: str = ""
    amount: float | None = None
    tx_date: str | None = None
    invoice_number: str | None = None
    bank_name: str | None = None
    card_last4: str | None = None
    discrepancy_reason: str | None = None


class ExpenseDTO(CamelModel):
    id: int
    source_key: str
    sheet_row_number: int | None = None
    submitted_at: str | None = None
    expense_date: str
    category: str
    item: str
    amount: float
    currency: str = "TWD"
    payment_method: str = "未填寫"
    note: str = ""
    is_exempt: bool = False
    exempt_reason: str | None = None
    needs_review: bool = False
    reconciliation_state: ReconciliationState = "unmatched"
    linked_emails: list[LinkedEmailSummary] = Field(default_factory=list)
    is_newly_synced: bool = False
    first_synced_at: str | None = None
    last_synced_at: str | None = None


class EmailRecordDTO(CamelModel):
    id: int
    ingest_source: EmailIngestSource
    source_filename: str | None = None
    message_id: str | None = None
    sender: str = ""
    subject: str = ""
    received_at: str | None = None
    doc_type: EmailDocType = "unknown"
    tx_date: str | None = None
    amount: float | None = None
    currency: str = "TWD"
    original_amount: float | None = None
    original_currency: str | None = None
    merchant_raw: str = ""
    merchant_norm: str = ""
    invoice_number: str | None = None
    seller_tax_id: str | None = None
    bank_name: str | None = None
    card_last4: str | None = None
    payment_hint: str | None = None
    order_id: str | None = None
    parse_confidence: float = 0.0
    is_ignored: bool = False
    manually_edited: bool = False
    reconciliation_status: EmailReconciliationStatus = "unmatched"
    created_at: str | None = None
    updated_at: str | None = None


class ReconciliationDTO(CamelModel):
    id: int
    expense_id: int
    email_id: int
    status: ReconciliationLinkStatus
    match_source: MatchSource
    score: float = 0.0
    score_breakdown: ScoreBreakdown = Field(default_factory=ScoreBreakdown)
    amount_delta: float | None = 0.0
    date_delta_days: int | None = 0
    discrepancy_reason: str | None = None
    user_note: str | None = None
    created_at: str
    updated_at: str

    @field_validator("score_breakdown", mode="before")
    @classmethod
    def _parse_score_breakdown(cls, value: Any) -> Any:
        if value is None or value == "":
            return {}
        if isinstance(value, str):
            try:
                parsed = json.loads(value)
                return parsed if isinstance(parsed, dict) else {}
            except json.JSONDecodeError:
                return {}
        return value


# =============================================================================
# D. Expenses & Analytics Endpoint DTOs
# =============================================================================
class ExpenseListResponse(CamelModel):
    items: list[ExpenseDTO]
    total: int
    page: int
    page_size: int


class ExpenseLinkItem(CamelModel):
    reconciliation: ReconciliationDTO
    email: EmailRecordDTO


class ExpenseCandidateItem(CamelModel):
    email: EmailRecordDTO
    score: float
    score_breakdown: ScoreBreakdown = Field(default_factory=ScoreBreakdown)
    amount_delta: float | None = None
    date_delta_days: int | None = None
    discrepancy_reason: str | None = None


class ExpenseDetailResponse(CamelModel):
    expense: ExpenseDTO
    links: list[ExpenseLinkItem] = Field(default_factory=list)
    candidates: list[ExpenseCandidateItem] = Field(default_factory=list)


class ExpenseExemptRequest(CamelModel):
    is_exempt: bool
    reason: str | None = None


class ExpenseSingleResponse(CamelModel):
    expense: ExpenseDTO


class ExpenseBatchExemptRequest(CamelModel):
    expense_ids: list[int] = Field(min_length=1)
    reason: str | None = None


class BatchExemptResponse(CamelModel):
    updated_count: int


class MaxExpenseSummary(CamelModel):
    id: int
    item: str
    amount: float
    expense_date: str


class StatusCounts(CamelModel):
    matched: int = 0
    suggested: int = 0
    unmatched: int = 0
    discrepancy: int = 0
    exempt: int = 0
    unmatched_emails: int = 0


class AnalyticsKpis(CamelModel):
    filtered_total: float
    all_time_total: float
    share_of_all_time_pct: float
    count: int
    average_amount: float
    max_expense: MaxExpenseSummary | None = None
    previous_period_total: float | None = None
    period_change_pct: float | None = None
    reconciliation_rate_pct: float
    status_counts: StatusCounts = Field(default_factory=StatusCounts)


class BreakdownItem(CamelModel):
    label: str
    amount: float
    percentage: float
    count: int


class TimeSeriesPoint(CamelModel):
    bucket: str
    total: float
    count: int
    by_category: dict[str, float] = Field(default_factory=dict)
    by_payment_method: dict[str, float] = Field(default_factory=dict)


class AnalyticsFacets(CamelModel):
    all_categories: list[str] = Field(default_factory=list)
    all_payment_methods: list[str] = Field(default_factory=list)
    min_date: str | None = None
    max_date: str | None = None


class AnalyticsSummaryResponse(CamelModel):
    kpis: AnalyticsKpis
    by_category: list[BreakdownItem]
    by_payment_method: list[BreakdownItem]
    time_series: list[TimeSeriesPoint]
    facets: AnalyticsFacets


# =============================================================================
# E. Sync & SSE Endpoint DTOs
# =============================================================================
class SyncRunDTO(CamelModel):
    id: int
    source_type: SyncSourceType
    trigger: SyncTrigger
    status: SyncRunStatus
    remote_modified_time: str | None = None
    rows_total: int = 0
    rows_added: int = 0
    rows_updated: int = 0
    rows_deleted: int = 0
    error_message: str | None = None
    started_at: str
    finished_at: str | None = None


class SyncStatusResponse(CamelModel):
    sheet_id: str
    sheet_name: str
    target_tab: str
    auto_sync_enabled: bool
    poll_interval_sec: int
    state: SyncEngineState
    last_sync_at: str | None = None
    last_modified_time: str | None = None
    total_expenses: int = 0
    last_error: str | None = None
    recent_runs: list[SyncRunDTO] = Field(default_factory=list)


class SyncTriggerRequest(CamelModel):
    force: bool = False


class SyncTriggerResponse(CamelModel):
    run: SyncRunDTO
    added_ids: list[int] = Field(default_factory=list)
    updated_ids: list[int] = Field(default_factory=list)
    deleted_ids: list[int] = Field(default_factory=list)


class SyncConfigPatchRequest(CamelModel):
    auto_sync_enabled: bool | None = None
    poll_interval_sec: int | None = Field(default=None, ge=5, le=3600)
    sheet_id: str | None = Field(default=None, min_length=1)
    target_tab: str | None = Field(default=None, min_length=1)


class SseConnectedData(CamelModel):
    server_time: str
    last_sync_at: str | None = None


class SseSyncStartedData(CamelModel):
    trigger: SyncTrigger
    started_at: str


class SseSyncCompletedData(CamelModel):
    run_id: int
    rows_total: int = 0
    rows_added: int = 0
    rows_updated: int = 0
    rows_deleted: int = 0
    added_ids: list[int] = Field(default_factory=list)
    updated_ids: list[int] = Field(default_factory=list)
    deleted_ids: list[int] = Field(default_factory=list)
    finished_at: str


class SseSyncErrorData(CamelModel):
    message: str
    occurred_at: str


class SseReconciliationUpdatedData(CamelModel):
    suggested: int = 0
    matched: int = 0
    discrepancy: int = 0
    updated_at: str


class SseEventPayload(CamelModel):
    event: SseEventType
    data: dict[str, Any] = Field(default_factory=dict)
    timestamp: str | None = None


# =============================================================================
# F. Emails Endpoint DTOs
# =============================================================================
class EmailListResponse(CamelModel):
    items: list[EmailRecordDTO]
    total: int
    page: int = 1
    page_size: int = 50


class EmailLinkItem(CamelModel):
    reconciliation: ReconciliationDTO
    expense: ExpenseDTO


class EmailDetailResponse(CamelModel):
    email: EmailRecordDTO
    raw_text: str = ""
    raw_html: str = ""
    links: list[EmailLinkItem] = Field(default_factory=list)


class EmailPatchRequest(CamelModel):
    tx_date: str | None = None
    amount: float | None = None
    currency: str | None = None
    merchant_raw: str | None = None
    doc_type: EmailDocType | None = None
    invoice_number: str | None = None
    seller_tax_id: str | None = None
    bank_name: str | None = None
    card_last4: str | None = None
    payment_hint: str | None = None
    order_id: str | None = None
    is_ignored: bool | None = None


class EmailPatchResponse(CamelModel):
    email: EmailRecordDTO
    recomputed_suggestions: int = 0


class EmailImportFailedItem(CamelModel):
    filename: str
    error: str


class EmailImportFilesResponse(CamelModel):
    imported: int = 0
    duplicates_skipped: int = 0
    failed: int = 0
    failed_files: list[EmailImportFailedItem] = Field(default_factory=list)
    emails: list[EmailRecordDTO] = Field(default_factory=list)
    new_suggestions_count: int = 0


class ParsedEmailPreview(CamelModel):
    sender: str = ""
    subject: str = ""
    received_at: str | None = None
    doc_type: EmailDocType = "unknown"
    tx_date: str | None = None
    amount: float | None = None
    currency: str = "TWD"
    original_amount: float | None = None
    original_currency: str | None = None
    merchant_raw: str = ""
    merchant_norm: str = ""
    invoice_number: str | None = None
    seller_tax_id: str | None = None
    bank_name: str | None = None
    card_last4: str | None = None
    payment_hint: str | None = None
    order_id: str | None = None
    parse_confidence: float = 0.0


class EmailPasteRequest(CamelModel):
    subject: str | None = None
    sender: str | None = None
    received_at: str | None = None
    content: str = Field(min_length=1)
    dry_run: bool = False

    @field_validator("content")
    @classmethod
    def _reject_blank_content(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("內容不可為空白")
        return value


class EmailPasteResponse(CamelModel):
    parsed: ParsedEmailPreview
    saved_email: EmailRecordDTO | None = None
    duplicate: bool = False
    new_suggestions_count: int = 0


# =============================================================================
# G. Reconciliations Endpoint DTOs
# =============================================================================
class ReconciliationSummary(CamelModel):
    matched: int = 0
    suggested: int = 0
    discrepancy: int = 0
    unmatched_expenses: int = 0
    unmatched_emails: int = 0
    exempt: int = 0
    ignored_emails: int = 0
    reconciliation_rate_pct: float = 0.0


class ReconciliationPairDTO(CamelModel):
    reconciliation: ReconciliationDTO
    expense: ExpenseDTO
    email: EmailRecordDTO


class ReconciliationListResponse(CamelModel):
    summary: ReconciliationSummary
    pairs: list[ReconciliationPairDTO] = Field(default_factory=list)
    unmatched_expenses: list[ExpenseDTO] = Field(default_factory=list)
    unmatched_emails: list[EmailRecordDTO] = Field(default_factory=list)


class ReconciliationRunResponse(CamelModel):
    suggested: int = 0
    discrepancies: int = 0
    duration_ms: int = 0


class ReconciliationPairRequest(CamelModel):
    expense_id: int
    email_id: int
    user_note: str | None = None


class ReconciliationConfirmRequest(CamelModel):
    user_note: str | None = None


class ReconciliationSingleResponse(CamelModel):
    reconciliation: ReconciliationDTO


class DeleteResponse(CamelModel):
    deleted: bool = True


# =============================================================================
# H. Settings Endpoint DTOs
# =============================================================================
class ImapAccountDTO(CamelModel):
    """IMAP account view model — strictly omits plaintext and encrypted passwords."""

    id: int
    label: str
    host: str
    port: int = 993
    secure: bool = True
    username: str
    has_password: bool = True
    folders: list[str] = Field(default_factory=lambda: ["INBOX"])
    lookback_days: int = 60
    subject_keywords: str = ""
    last_uid: int = 0
    last_synced_at: str | None = None
    enabled: bool = True
    created_at: str
    updated_at: str

    @model_validator(mode="before")
    @classmethod
    def _sanitize_and_parse_row(cls, data: Any) -> Any:
        if isinstance(data, ImapAccountDTO):
            return data

        cleaned: dict[str, Any] | None = None
        if isinstance(data, (sqlite3.Row, Mapping)):
            cleaned = dict(data)
        elif data is not None and not isinstance(
            data, (str, bytes, int, float, bool, list, tuple, set)
        ):
            candidate_attrs: list[str] = [
                "folders_json",
                "foldersJson",
                "password_encrypted",
                "passwordEncrypted",
                "password",
            ]
            for field_name, field_info in cls.model_fields.items():
                candidate_attrs.append(field_name)
                if field_info.alias and field_info.alias != field_name:
                    candidate_attrs.append(field_info.alias)

            extracted: dict[str, Any] = {}
            for attr in candidate_attrs:
                val = getattr(data, attr, _MISSING)
                if val is not _MISSING:
                    extracted[attr] = val
            if extracted:
                cleaned = extracted

        if cleaned is None:
            return data

        if "has_password" not in cleaned and "hasPassword" not in cleaned:
            if "password_encrypted" in cleaned:
                cleaned["has_password"] = bool(cleaned["password_encrypted"])
            elif "passwordEncrypted" in cleaned:
                cleaned["has_password"] = bool(cleaned["passwordEncrypted"])
            elif "password" in cleaned:
                cleaned["has_password"] = bool(cleaned["password"])

        cleaned.pop("password", None)
        cleaned.pop("password_encrypted", None)
        cleaned.pop("passwordEncrypted", None)

        raw_folders = cleaned.pop("folders_json", _MISSING)
        if raw_folders is _MISSING:
            raw_folders = cleaned.pop("foldersJson", _MISSING)
        else:
            cleaned.pop("foldersJson", None)

        if "folders" not in cleaned and raw_folders is not _MISSING:
            parsed_folders: Any = None
            if isinstance(raw_folders, str):
                try:
                    parsed_folders = json.loads(raw_folders)
                except json.JSONDecodeError:
                    parsed_folders = None
            elif isinstance(raw_folders, list):
                parsed_folders = raw_folders

            if isinstance(parsed_folders, list):
                valid_folders = [
                    item.strip()
                    for item in parsed_folders
                    if isinstance(item, str) and item.strip()
                ]
                cleaned["folders"] = valid_folders or ["INBOX"]
            else:
                cleaned["folders"] = ["INBOX"]

        return cleaned


class ImapAccountListResponse(CamelModel):
    accounts: list[ImapAccountDTO]


class ImapAccountSingleResponse(CamelModel):
    account: ImapAccountDTO


class ImapAccountCreateRequest(CamelModel):
    label: str = Field(min_length=1)
    host: str = Field(min_length=1)
    port: int = Field(default=993, ge=1, le=65535)
    secure: bool = True
    username: str = Field(min_length=1)
    password: str = Field(min_length=1)
    folders: list[str] = Field(default_factory=lambda: ["INBOX"])
    lookback_days: int = Field(default=60, ge=1, le=3650)
    subject_keywords: str = ""
    enabled: bool = True


class ImapAccountPatchRequest(CamelModel):
    label: str | None = Field(default=None, min_length=1)
    host: str | None = Field(default=None, min_length=1)
    port: int | None = Field(default=None, ge=1, le=65535)
    secure: bool | None = None
    username: str | None = Field(default=None, min_length=1)
    password: str | None = Field(default=None, min_length=1)
    folders: list[str] | None = None
    lookback_days: int | None = Field(default=None, ge=1, le=3650)
    subject_keywords: str | None = None
    enabled: bool | None = None


class ImapTestResponse(CamelModel):
    ok: bool
    folders: list[str] = Field(default_factory=list)
    message_count: int = 0
    error: str | None = None


class ImapSyncResponse(CamelModel):
    fetched: int = 0
    imported: int = 0
    duplicates_skipped: int = 0
    new_suggestions: int = 0


class GmailStatusResponse(CamelModel):
    connected: bool
    message: str


class MerchantAliasDTO(CamelModel):
    id: int
    canonical: str
    alias: str
    is_builtin: bool = False


class MerchantAliasListResponse(CamelModel):
    aliases: list[MerchantAliasDTO]


class MerchantAliasSingleResponse(CamelModel):
    alias: MerchantAliasDTO


class MerchantAliasCreateRequest(CamelModel):
    canonical: str = Field(min_length=1)
    alias: str = Field(min_length=1)

    @field_validator("canonical", "alias", mode="before")
    @classmethod
    def _strip_required_text(cls, value: Any) -> Any:
        if isinstance(value, str):
            return value.strip()
        return value


class MatchingRulesDTO(CamelModel):
    date_window_days: int = Field(default=3, ge=0, le=30)
    amount_tolerance_fixed: float = Field(default=50.0, ge=0)
    amount_tolerance_pct: float = Field(default=5.0, ge=0, le=100)
    auto_suggest_min_score: float = Field(default=65.0, ge=0, le=100)
    discrepancy_min_score: float = Field(default=55.0, ge=0, le=100)


class MatchingRulesPatchRequest(CamelModel):
    date_window_days: int | None = Field(default=None, ge=0, le=30)
    amount_tolerance_fixed: float | None = Field(default=None, ge=0)
    amount_tolerance_pct: float | None = Field(default=None, ge=0, le=100)
    auto_suggest_min_score: float | None = Field(default=None, ge=0, le=100)
    discrepancy_min_score: float | None = Field(default=None, ge=0, le=100)
