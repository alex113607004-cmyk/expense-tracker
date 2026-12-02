"""Idempotent seed data for default app_settings and Taiwan merchant_aliases."""

from __future__ import annotations

import json
import unicodedata
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from app.core.config import DEFAULT_POLL_INTERVAL_SEC, DEFAULT_SHEET_ID, DEFAULT_TARGET_TAB
from app.core.time_utils import now_iso

if TYPE_CHECKING:
    from app.core.config import Settings
    from app.db.database import Database


def normalize_alias_key(value: str) -> str:
    """Normalize merchant alias/canonical token: NFKC, trim, lowercase, collapse spaces."""
    normalized = unicodedata.normalize("NFKC", value).strip().lower()
    return " ".join(normalized.split())


DEFAULT_MATCHING_RULES: dict[str, int | float] = {
    "dateWindowDays": 3,
    "amountToleranceFixed": 50,
    "amountTolerancePct": 5.0,
    "autoSuggestMinScore": 65,
    "discrepancyMinScore": 55,
}

DEFAULT_APP_SETTINGS: dict[str, Any] = {
    "sheet_id": DEFAULT_SHEET_ID,
    "sheet_name": "記帳表單 (回覆)",
    "target_tab": DEFAULT_TARGET_TAB,
    "auto_sync_enabled": True,
    "poll_interval_sec": DEFAULT_POLL_INTERVAL_SEC,
    "matching_rules": dict(DEFAULT_MATCHING_RULES),
}

# Built-in Taiwan merchant aliases covering all user sheet merchants + common Taiwan stores/platforms.
BUILTIN_MERCHANT_ALIASES: dict[str, tuple[str, ...]] = {
    # 1. User's Google Sheet merchants
    "foodpanda": (
        "foodpanda",
        "熊貓",
        "富胖達",
        "富胖達股份有限公司",
        "foodpanda taiwan",
        "foodpanda tw",
    ),
    "shopee": (
        "shopee",
        "蝦皮",
        "蝦皮購物",
        "樂購蝦皮",
        "樂購蝦皮股份有限公司",
        "shopee tw",
        "蝦皮超市",
        "蝦皮店到店",
    ),
    "7-11": (
        "7-11",
        "7-eleven",
        "7eleven",
        "統一超商",
        "統一超商股份有限公司",
        "小七",
        "seven eleven",
        "seven-eleven",
    ),
    "mcdonalds": (
        "mcdonalds",
        "mcdonald",
        "mcdonald's",
        "麥當勞",
        "台灣麥當勞",
        "和德昌",
        "和德昌股份有限公司",
    ),
    "cpc": (
        "cpc",
        "中油",
        "台灣中油",
        "台灣中油股份有限公司",
        "中油加油站",
        "cpc corporation",
    ),
    "openai": (
        "openai",
        "open ai",
        "chatgpt",
        "chatgpt plus",
        "openai.com",
        "openai llc",
    ),
    "21plus": (
        "21plus",
        "21",
        "21 plus",
        "21世紀",
        "21風味館",
        "21世紀風味館",
        "二十一世紀",
        "二十一世紀生活事業",
    ),
    "costco": (
        "costco",
        "好市多",
        "好市多股份有限公司",
        "costco taiwan",
        "costco wholesale",
    ),
    "decathlon": (
        "decathlon",
        "迪卡儂",
        "台灣迪卡儂",
        "台灣迪卡儂有限公司",
    ),
    "second_floor": (
        "second_floor",
        "貳樓",
        "貳樓餐廳",
        "貳樓餐飲",
        "貳樓餐飲股份有限公司",
        "second floor",
        "second floor cafe",
    ),
    "taobao": (
        "taobao",
        "淘寶",
        "淘寶網",
        "淘寶台灣",
        "天貓",
        "tmall",
        "alipay",
        "支付寶",
    ),
    "macu": (
        "macu",
        "麻古",
        "麻古茶坊",
        "麻古茶坊股份有限公司",
        "macu tea",
    ),
    "ispo": (
        "ispo",
        "ispo+",
        "ispo gregory",
        "伊仕柏",
        "摩曼頓",
        "星裕國際",
    ),
    "bafang": (
        "bafang",
        "八方雲集",
        "八方",
        "八方雲集國際",
    ),
    # 2. Common Taiwan merchants, convenience stores, e-commerce, transit & payment platforms
    "familymart": (
        "familymart",
        "全家",
        "全家便利商店",
        "全家便利商店股份有限公司",
        "family mart",
        "fami",
    ),
    "pxmart": (
        "pxmart",
        "全聯",
        "全聯福利中心",
        "全聯實業",
        "全聯實業股份有限公司",
        "px mart",
        "px pay",
    ),
    "ubereats": (
        "ubereats",
        "uber eats",
        "優食",
        "優食台灣",
        "優步外送",
    ),
    "uber": (
        "uber",
        "uber trip",
        "uber taiwan",
        "優步",
    ),
    "starbucks": (
        "starbucks",
        "星巴克",
        "悠旅生活",
        "悠旅生活事業",
        "starbucks taiwan",
    ),
    "watsons": (
        "watsons",
        "屈臣氏",
        "台灣屈臣氏",
        "watsons taiwan",
    ),
    "cosmed": (
        "cosmed",
        "康是美",
        "統一生活事業",
    ),
    "linepay": (
        "linepay",
        "line pay",
        "連加網路",
        "連加網路商業",
    ),
    "jkopay": (
        "jkopay",
        "街口",
        "街口支付",
        "街口電子支付",
        "jko pay",
    ),
    "momo": (
        "momo",
        "momo購物",
        "momo購物網",
        "富邦媒體",
        "富邦媒體科技",
    ),
    "pchome": (
        "pchome",
        "pchome 24h",
        "pchome24h",
        "網路家庭",
        "網路家庭國際資訊",
    ),
    "books": (
        "books",
        "博客來",
        "博客來數位科技",
        "books.com.tw",
    ),
    "thsr": (
        "thsr",
        "台灣高鐵",
        "高鐵",
        "台灣高速鐵路",
        "thsrc",
    ),
    "tra": (
        "tra",
        "台鐵",
        "臺鐵",
        "台灣鐵路",
        "臺灣鐵路",
        "台鐵局",
    ),
    "easycard": (
        "easycard",
        "悠遊卡",
        "悠遊付",
        "悠遊卡股份有限公司",
        "easy wallet",
    ),
    "hilife": (
        "hilife",
        "萊爾富",
        "萊爾富國際",
        "hi-life",
    ),
    "okmart": (
        "okmart",
        "ok超商",
        "ok mart",
        "來來超商",
    ),
    "carrefour": (
        "carrefour",
        "家樂福",
        "家福股份有限公司",
    ),
    "poya": (
        "poya",
        "寶雅",
        "寶雅國際",
    ),
    "kfc": (
        "kfc",
        "肯德基",
        "富利餐飲",
    ),
    "mos_burger": (
        "mos_burger",
        "摩斯",
        "摩斯漢堡",
        "安心食品",
        "mos burger",
        "mosburger",
    ),
    "louisa": (
        "louisa",
        "路易莎",
        "路易莎咖啡",
        "louisa coffee",
    ),
    "apple": (
        "apple",
        "apple.com",
        "apple.com/bill",
        "app store",
        "itunes",
        "apple taiwan",
    ),
    "google": (
        "google",
        "google play",
        "google one",
        "google cloud",
        "youtube",
        "google taiwan",
    ),
    "formosa_petro": (
        "formosa_petro",
        "台塑",
        "台塑石油",
        "全國加油站",
        "formosa petro",
    ),
    "taipei_metro": (
        "taipei_metro",
        "北捷",
        "台北捷運",
        "臺北捷運",
        "metro taipei",
    ),
}


def get_builtin_alias_rows() -> list[tuple[str, str]]:
    """Return deduplicated list of ``(canonical, normalized_alias)`` pairs."""
    seen: set[str] = set()
    rows: list[tuple[str, str]] = []
    for canonical_raw, aliases in BUILTIN_MERCHANT_ALIASES.items():
        canonical = normalize_alias_key(canonical_raw)
        for alias_raw in aliases:
            alias = normalize_alias_key(alias_raw)
            if not alias or alias in seen:
                continue
            seen.add(alias)
            rows.append((canonical, alias))
    return rows


def seed_defaults(
    db: Database,
    settings: Settings | None = None,
    *,
    overrides: Mapping[str, Any] | None = None,
) -> dict[str, int]:
    """Idempotently seed default ``app_settings`` and built-in Taiwan ``merchant_aliases``.

    Uses ``INSERT OR IGNORE`` so existing user-customized settings and aliases are never overwritten.
    """
    timestamp = now_iso()
    settings_to_seed: dict[str, Any] = {
        key: (dict(val) if isinstance(val, dict) else val)
        for key, val in DEFAULT_APP_SETTINGS.items()
    }

    if settings is not None:
        settings_to_seed["sheet_id"] = settings.sheet_id
        settings_to_seed["target_tab"] = settings.target_tab
        settings_to_seed["poll_interval_sec"] = settings.poll_interval_sec

    if overrides:
        for key, value in overrides.items():
            if key in settings_to_seed and value is not None:
                settings_to_seed[key] = value

    alias_rows = get_builtin_alias_rows()

    with db.transaction() as conn:
        settings_inserted = 0
        for key, value in settings_to_seed.items():
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO app_settings (key, value_json, updated_at)
                VALUES (?, ?, ?)
                """,
                (key, json.dumps(value, ensure_ascii=False), timestamp),
            )
            settings_inserted += cur.rowcount

        aliases_inserted = 0
        for canonical, alias in alias_rows:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO merchant_aliases (canonical, alias, is_builtin)
                VALUES (?, ?, 1)
                """,
                (canonical, alias),
            )
            aliases_inserted += cur.rowcount

    return {
        "settings_inserted": settings_inserted,
        "aliases_inserted": aliases_inserted,
    }


# Convenience alias matching Explorer 2 naming.
seed_database = seed_defaults
