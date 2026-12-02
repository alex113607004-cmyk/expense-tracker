"""Settings endpoints: IMAP accounts, Gmail adapter status/sync, merchant aliases, matching rules."""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends

from app.core.config import Settings, get_settings
from app.core.errors import AppError
from app.db.database import Database, get_db
from app.db.seed import normalize_alias_key
from app.models.schemas import (
    DeleteResponse,
    GmailStatusResponse,
    ImapAccountCreateRequest,
    ImapAccountListResponse,
    ImapAccountPatchRequest,
    ImapAccountSingleResponse,
    ImapSyncResponse,
    ImapTestResponse,
    MatchingRulesDTO,
    MatchingRulesPatchRequest,
    MerchantAliasCreateRequest,
    MerchantAliasDTO,
    MerchantAliasListResponse,
    MerchantAliasSingleResponse,
)
from app.services.gmail_adapter import get_gmail_status, sync_gmail
from app.services.imap_sync import (
    create_imap_account,
    delete_imap_account,
    list_imap_accounts,
    sync_imap_account,
    test_imap_account,
    update_imap_account,
)
from app.services.reconciler import get_matching_rules, update_matching_rules

router = APIRouter(prefix="/api/settings", tags=["settings"])


# --- IMAP ---
@router.get("/imap", response_model=ImapAccountListResponse)
def get_imap_accounts(db: Database = Depends(get_db)) -> ImapAccountListResponse:
    return ImapAccountListResponse(accounts=list_imap_accounts(db))


@router.post("/imap", response_model=ImapAccountSingleResponse)
def post_imap_account(
    payload: ImapAccountCreateRequest,
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> ImapAccountSingleResponse:
    acc = create_imap_account(db, settings.secret_key_path, payload)
    return ImapAccountSingleResponse(account=acc)


@router.patch("/imap/{account_id}", response_model=ImapAccountSingleResponse)
def patch_imap_account(
    account_id: int,
    payload: ImapAccountPatchRequest,
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> ImapAccountSingleResponse:
    acc = update_imap_account(db, settings.secret_key_path, account_id, payload)
    return ImapAccountSingleResponse(account=acc)


@router.delete("/imap/{account_id}", response_model=DeleteResponse)
def remove_imap_account(
    account_id: int,
    db: Database = Depends(get_db),
) -> DeleteResponse:
    delete_imap_account(db, account_id)
    return DeleteResponse(deleted=True)


@router.post("/imap/{account_id}/test", response_model=ImapTestResponse)
def post_imap_test(
    account_id: int,
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> ImapTestResponse:
    return test_imap_account(db, settings.secret_key_path, account_id)


@router.post("/imap/{account_id}/sync", response_model=ImapSyncResponse)
def post_imap_sync(
    account_id: int,
    db: Database = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> ImapSyncResponse:
    return sync_imap_account(db, settings.secret_key_path, account_id)


# --- Gmail ---
@router.get("/gmail/status", response_model=GmailStatusResponse)
def gmail_status() -> GmailStatusResponse:
    return get_gmail_status()


@router.post("/gmail/sync", response_model=ImapSyncResponse)
def gmail_sync(db: Database = Depends(get_db)) -> ImapSyncResponse:
    return sync_gmail(db)


# --- Merchant Aliases ---
@router.get("/aliases", response_model=MerchantAliasListResponse)
def list_aliases(db: Database = Depends(get_db)) -> MerchantAliasListResponse:
    rows = db.fetch_all("SELECT * FROM merchant_aliases ORDER BY is_builtin ASC, canonical ASC, alias ASC")
    return MerchantAliasListResponse(
        aliases=[
            MerchantAliasDTO(
                id=int(r["id"]),
                canonical=str(r["canonical"]),
                alias=str(r["alias"]),
                is_builtin=bool(r["is_builtin"]),
            )
            for r in rows
        ]
    )


@router.post("/aliases", response_model=MerchantAliasSingleResponse)
def create_alias(
    payload: MerchantAliasCreateRequest,
    db: Database = Depends(get_db),
) -> MerchantAliasSingleResponse:
    canonical = normalize_alias_key(payload.canonical)
    alias = normalize_alias_key(payload.alias)
    if not canonical or not alias:
        raise AppError(status_code=400, code="INVALID_ALIAS", message="標準商家名稱與別名不可為空")
    try:
        with db.transaction() as conn:
            cur = conn.execute(
                "INSERT INTO merchant_aliases (canonical, alias, is_builtin) VALUES (?, ?, 0)",
                (canonical, alias),
            )
            new_id = int(cur.lastrowid)
            row = conn.execute("SELECT * FROM merchant_aliases WHERE id = ?", (new_id,)).fetchone()
    except sqlite3.IntegrityError as exc:
        raise AppError(status_code=409, code="ALIAS_ALREADY_EXISTS", message=f"別名「{alias}」已存在") from exc

    assert row is not None
    return MerchantAliasSingleResponse(
        alias=MerchantAliasDTO(
            id=int(row["id"]),
            canonical=str(row["canonical"]),
            alias=str(row["alias"]),
            is_builtin=bool(row["is_builtin"]),
        )
    )


@router.delete("/aliases/{alias_id}", response_model=DeleteResponse)
def delete_alias(alias_id: int, db: Database = Depends(get_db)) -> DeleteResponse:
    existing = db.fetch_one("SELECT id FROM merchant_aliases WHERE id = ?", (alias_id,))
    if existing is None:
        raise AppError(status_code=404, code="ALIAS_NOT_FOUND", message="找不到指定的商家別名")
    with db.transaction() as conn:
        conn.execute("DELETE FROM merchant_aliases WHERE id = ?", (alias_id,))
    return DeleteResponse(deleted=True)


# --- Matching Rules ---
@router.get("/matching", response_model=MatchingRulesDTO)
def get_matching(db: Database = Depends(get_db)) -> MatchingRulesDTO:
    return get_matching_rules(db)


@router.patch("/matching", response_model=MatchingRulesDTO)
def patch_matching(
    payload: MatchingRulesPatchRequest,
    db: Database = Depends(get_db),
) -> MatchingRulesDTO:
    patch_dict = payload.model_dump(by_alias=True, exclude_none=True)
    return update_matching_rules(db, patch_dict)
