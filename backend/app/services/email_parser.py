"""Taiwan e-invoice, digital receipt, and bank payment notification parser."""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime
from email.utils import parsedate_to_datetime
from typing import Any

from bs4 import BeautifulSoup

from app.core.time_utils import TAIPEI_TZ, extract_roc_date, format_iso_datetime
from app.db.database import Database
from app.db.seed import normalize_alias_key

TAIWAN_BANKS: tuple[str, ...] = (
    "國泰世華",
    "中國信託",
    "玉山銀行",
    "台新銀行",
    "台北富邦",
    "富邦銀行",
    "永豐銀行",
    "第一銀行",
    "華南銀行",
    "兆豐銀行",
    "合作金庫",
    "聯邦銀行",
    "星展銀行",
    "花旗銀行",
    "渣打銀行",
    "凱基銀行",
    "遠東商銀",
    "新光銀行",
    "將來銀行",
    "LINE Bank",
    "樂天銀行",
    "中華郵政",
    "彰銀",
    "彰化銀行",
    "台灣銀行",
    "臺灣銀行",
    "土地銀行",
    "台企銀",
    "上海商銀",
    "陽信銀行",
    "元大銀行",
)

INVOICE_NO_RE = re.compile(r"\b([A-Z]{2})[-\s]?(\d{8})\b")
TAX_ID_RE = re.compile(r"(?:賣方統一編號|賣方統編|統一編號|統編)\s*[:：#]?\s*(\d{8})")
CARD_LAST4_RE = re.compile(
    r"(?:卡號末四碼|卡號後四碼|末四碼|後四碼|卡號\s*[*xX•\-]+|[*xX•]{4}[-\s]?)\s*[:：]?\s*(\d{4})\b"
)
ORDER_ID_RE = re.compile(
    r"(?:訂單編號|訂單號碼|交易編號|交易序號|Order\s*(?:ID|No\.?|Number|#)|Receipt\s*(?:No\.?|#))\s*[:：#]?\s*([A-Za-z0-9][A-Za-z0-9\-_]{3,31})",
    re.IGNORECASE,
)
MERCHANT_LABEL_RE = re.compile(
    r"(?:特約商店|特店名稱|消費商店|消費地點|商店名稱|商家名稱|賣方名稱|賣家名稱|店家名稱|商店|店家|Merchant|Store)\s*[:：]\s*([^\r\n,，;；|]{2,60})",
    re.IGNORECASE,
)

ISO_DATE_RE = re.compile(r"(20\d{2})\s*[-/年.]\s*(\d{1,2})\s*[-/月.]\s*(\d{1,2})\s*日?")
LABELED_DATE_RE = re.compile(
    r"(?:交易日期|消費日期|開立日期|發票日期|付款日期|刷卡日期|訂購日期|日期|Date)\s*[:：]?\s*([^\r\n]{6,25})",
    re.IGNORECASE,
)
EN_MONTH_DATE_RE = re.compile(
    r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+(\d{1,2}),?\s+(20\d{2})\b",
    re.IGNORECASE,
)
_EN_MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}

# TWD amount patterns (ordered from highest to lowest specificity)
TWD_LABELED_RE = re.compile(
    r"(?:消費金額|交易金額|刷卡金額|扣款金額|發票金額|實付金額|應付金額|付款金額|訂單金額|總金額|總計|合計|金額|折合新台幣|折合臺幣|新台幣|新臺幣|臺幣|台幣)\s*[:：]?\s*(?:NT\$|NTD|TWD|\$)?\s*([\d,]+(?:\.\d{1,2})?)\s*元?",
    re.IGNORECASE,
)
TWD_SYMBOL_RE = re.compile(
    r"(?:NT\$|NTD|TWD)\s*([\d,]+(?:\.\d{1,2})?)",
    re.IGNORECASE,
)
TWD_YUAN_RE = re.compile(r"([\d,]+(?:\.\d{1,2})?)\s*元")

FX_BEFORE_RE = re.compile(
    r"\b(USD|US\$|EUR|JPY|CNY|RMB|HKD|GBP|KRW|SGD|AUD)\s*\$?\s*([\d,]+(?:\.\d{1,2})?)",
    re.IGNORECASE,
)
FX_AFTER_RE = re.compile(
    r"\$\s*([\d,]+(?:\.\d{1,2})?)\s*(USD|EUR|JPY|CNY|RMB|HKD|GBP|KRW|SGD|AUD)\b",
    re.IGNORECASE,
)

EINVOICE_KEYWORDS = ("電子發票", "發票號碼", "統一發票", "開立通知", "統一編號", "載具", "隨機碼")
BANK_KEYWORDS = (
    "消費通知",
    "刷卡通知",
    "交易通知",
    "授權通知",
    "信用卡消費",
    "簽帳金融卡",
    "末四碼",
    "卡號末四碼",
    "扣款通知",
    "即時消費",
)
RECEIPT_KEYWORDS = (
    "收據",
    "訂單確認",
    "付款成功",
    "付款完成",
    "交易明細",
    "購物明細",
    "receipt",
    "invoice",
    "order confirmation",
    "payment confirmation",
    "your receipt",
    "thank you for your order",
)


@dataclass
class ParsedEmail:
    sender: str = ""
    subject: str = ""
    received_at: str | None = None
    doc_type: str = "unknown"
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
    extracted_json: str = "{}"
    raw_text: str = ""
    raw_html: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


def load_alias_map(db: Database) -> dict[str, str]:
    """Load alias -> canonical mapping from merchant_aliases table."""
    rows = db.fetch_all("SELECT canonical, alias FROM merchant_aliases")
    return {
        normalize_alias_key(str(r["alias"])): normalize_alias_key(str(r["canonical"]))
        for r in rows
        if r["alias"] and r["canonical"]
    }


def html_to_text(html: str) -> str:
    if not html:
        return ""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "head"]):
        tag.decompose()
    text = soup.get_text(separator="\n")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return "\n".join(lines)


def _normalize_text(text: str) -> str:
    return unicodedata.normalize("NFKC", text or "")


def _parse_number(raw: str) -> float | None:
    cleaned = raw.replace(",", "").strip()
    try:
        val = float(cleaned)
    except ValueError:
        return None
    if val <= 0 or val > 10_000_000:
        return None
    return round(val, 2)


def _parse_date_candidate(text: str) -> str | None:
    m = ISO_DATE_RE.search(text)
    if m:
        try:
            d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            if 2015 <= d.year <= 2035:
                return d.isoformat()
        except ValueError:
            pass
    roc = extract_roc_date(text)
    if roc:
        return roc
    en = EN_MONTH_DATE_RE.search(text)
    if en:
        month = _EN_MONTHS.get(en.group(1)[:3].lower())
        if month:
            try:
                d = date(int(en.group(3)), month, int(en.group(2)))
                if 2015 <= d.year <= 2035:
                    return d.isoformat()
            except ValueError:
                pass
    return None


def _normalize_received_at(received_at: str | None) -> str | None:
    if not received_at or not received_at.strip():
        return None
    raw = received_at.strip()
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=TAIPEI_TZ)
        else:
            dt = dt.astimezone(TAIPEI_TZ)
        return format_iso_datetime(dt)
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=TAIPEI_TZ)
        else:
            dt = dt.astimezone(TAIPEI_TZ)
        return format_iso_datetime(dt)
    except (TypeError, ValueError):
        return raw


def _detect_bank(text: str) -> str | None:
    for bank in TAIWAN_BANKS:
        if bank.lower() in text.lower():
            return bank
    return None


def _detect_payment_hint(text: str, bank_name: str | None, card_last4: str | None) -> str | None:
    lower = text.lower()
    if any(k in lower for k in ("簽帳金融卡", "金融卡", "debit card", "debit")):
        return "金融卡"
    if any(k in lower for k in ("line pay", "街口", "悠遊付", "apple pay", "google pay", "全支付")):
        return "行動支付"
    if any(k in lower for k in ("信用卡", "刷卡", "credit card", "visa", "mastercard", "jcb")) or card_last4:
        return "信用卡"
    if any(k in lower for k in ("轉帳", "匯款", "atm")):
        return "轉帳"
    if bank_name:
        return "信用卡"
    return None


def resolve_merchant_canonical(merchant_text: str, alias_map: dict[str, str]) -> str:
    """Resolve a merchant string to its canonical alias key if any alias matches."""
    if not merchant_text:
        return ""
    norm = normalize_alias_key(merchant_text)
    if norm in alias_map:
        return alias_map[norm]
    # Longest-alias substring match
    sorted_aliases = sorted(alias_map.keys(), key=len, reverse=True)
    for alias in sorted_aliases:
        if len(alias) >= 2 and alias in norm:
            # For short ASCII tokens (<=3 chars like '21' or 'cpc'), require non-alnum boundary
            if alias.isascii() and len(alias) <= 3:
                if re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", norm):
                    return alias_map[alias]
            else:
                return alias_map[alias]
    return norm


def _extract_merchant(
    subject: str,
    sender: str,
    body: str,
    alias_map: dict[str, str],
) -> tuple[str, str]:
    combined = f"{subject}\n{body}"
    m = MERCHANT_LABEL_RE.search(combined)
    if m:
        raw = m.group(1).strip(" \t-—:：。.")
        if raw:
            norm = resolve_merchant_canonical(raw, alias_map)
            return raw, norm

    # Scan subject + sender + body for known merchant aliases (longest first)
    haystack = normalize_alias_key(f"{subject} {sender} {body[:1500]}")
    sorted_aliases = sorted(alias_map.keys(), key=len, reverse=True)
    for alias in sorted_aliases:
        if len(alias) < 2:
            continue
        if alias.isascii() and len(alias) <= 3:
            if re.search(rf"(?<![a-z0-9]){re.escape(alias)}(?![a-z0-9])", haystack):
                return alias, alias_map[alias]
        elif alias in haystack:
            return alias, alias_map[alias]

    # Fallback: extract display name or domain from sender
    if sender:
        display_m = re.match(r'^"?([^"<@]+)"?\s*<', sender.strip())
        if display_m and display_m.group(1).strip():
            raw = display_m.group(1).strip()
            return raw, resolve_merchant_canonical(raw, alias_map)
        domain_m = re.search(r"@([A-Za-z0-9\-]+)\.", sender)
        if domain_m:
            raw = domain_m.group(1)
            return raw, resolve_merchant_canonical(raw, alias_map)

    return "", ""


def parse_email_content(
    *,
    subject: str = "",
    sender: str = "",
    received_at: str | None = None,
    raw_text: str = "",
    raw_html: str = "",
    alias_map: dict[str, str] | None = None,
) -> ParsedEmail:
    """Parse an email's headers and body into structured transaction fields."""
    aliases = alias_map or {}
    text_body = raw_text.strip()
    if not text_body and raw_html:
        text_body = html_to_text(raw_html)
    elif raw_html and len(text_body) < 40:
        html_txt = html_to_text(raw_html)
        if len(html_txt) > len(text_body):
            text_body = html_txt

    norm_subject = _normalize_text(subject)
    norm_sender = _normalize_text(sender)
    norm_body = _normalize_text(text_body)
    combined = f"{norm_subject}\n{norm_sender}\n{norm_body}"
    combined_lower = combined.lower()

    # 1. Invoice number & tax ID
    inv_m = INVOICE_NO_RE.search(combined)
    invoice_number = f"{inv_m.group(1)}-{inv_m.group(2)}" if inv_m else None
    tax_m = TAX_ID_RE.search(combined)
    seller_tax_id = tax_m.group(1) if tax_m else None

    # 2. Bank & card info
    bank_name = _detect_bank(combined)
    card_m = CARD_LAST4_RE.search(combined)
    card_last4 = card_m.group(1) if card_m else None
    payment_hint = _detect_payment_hint(combined, bank_name, card_last4)

    # 3. Order ID
    order_m = ORDER_ID_RE.search(combined)
    order_id = order_m.group(1) if order_m else None

    # 4. Document type classification
    has_einvoice_kw = any(k in combined for k in EINVOICE_KEYWORDS)
    has_bank_kw = any(k in combined for k in BANK_KEYWORDS)
    has_receipt_kw = any(k in combined_lower for k in RECEIPT_KEYWORDS)

    if invoice_number or (has_einvoice_kw and not (bank_name and card_last4)):
        doc_type = "e_invoice"
    elif (bank_name and (has_bank_kw or card_last4)) or (has_bank_kw and card_last4):
        doc_type = "bank_notification"
    elif has_receipt_kw or order_id:
        doc_type = "receipt"
    elif bank_name:
        doc_type = "bank_notification"
    else:
        doc_type = "unknown"

    # 5. Date extraction
    tx_date: str | None = None
    for lm in LABELED_DATE_RE.finditer(combined):
        tx_date = _parse_date_candidate(lm.group(1))
        if tx_date:
            break
    if not tx_date:
        tx_date = _parse_date_candidate(f"{norm_subject}\n{norm_body}")

    norm_received_at = _normalize_received_at(received_at)
    if not tx_date and norm_received_at and len(norm_received_at) >= 10:
        cand = norm_received_at[:10]
        if re.match(r"^\d{4}-\d{2}-\d{2}$", cand):
            tx_date = cand

    # 6. Amount & currency extraction
    amount: float | None = None
    currency = "TWD"
    original_amount: float | None = None
    original_currency: str | None = None

    # Check FX first so we preserve original currency info
    fx_m = FX_BEFORE_RE.search(combined)
    if fx_m:
        fx_code = fx_m.group(1).upper().replace("US$", "USD").replace("RMB", "CNY")
        fx_val = _parse_number(fx_m.group(2))
        if fx_val is not None:
            original_amount = fx_val
            original_currency = fx_code
    else:
        fx_m2 = FX_AFTER_RE.search(combined)
        if fx_m2:
            fx_val = _parse_number(fx_m2.group(1))
            fx_code = fx_m2.group(2).upper().replace("RMB", "CNY")
            if fx_val is not None:
                original_amount = fx_val
                original_currency = fx_code

    # Look for TWD amount
    for pat in (TWD_LABELED_RE, TWD_SYMBOL_RE, TWD_YUAN_RE):
        m = pat.search(f"{norm_subject}\n{norm_body}")
        if m:
            val = _parse_number(m.group(1))
            if val is not None:
                amount = val
                currency = "TWD"
                break

    if amount is None and original_amount is not None:
        amount = original_amount
        currency = original_currency or "TWD"

    # 7. Merchant extraction
    merchant_raw, merchant_norm = _extract_merchant(norm_subject, norm_sender, norm_body, aliases)

    # 8. Confidence score
    conf = 0.0
    if doc_type != "unknown":
        conf += 0.25
    if amount is not None:
        conf += 0.30
    if tx_date is not None:
        conf += 0.20
    if merchant_norm or merchant_raw:
        conf += 0.15
    if invoice_number or card_last4 or order_id or bank_name:
        conf += 0.10
    parse_confidence = round(min(1.0, conf), 2)

    extracted = {
        "docType": doc_type,
        "txDate": tx_date,
        "amount": amount,
        "currency": currency,
        "originalAmount": original_amount,
        "originalCurrency": original_currency,
        "merchantRaw": merchant_raw,
        "merchantNorm": merchant_norm,
        "invoiceNumber": invoice_number,
        "sellerTaxId": seller_tax_id,
        "bankName": bank_name,
        "cardLast4": card_last4,
        "paymentHint": payment_hint,
        "orderId": order_id,
    }

    return ParsedEmail(
        sender=sender.strip(),
        subject=subject.strip(),
        received_at=norm_received_at,
        doc_type=doc_type,
        tx_date=tx_date,
        amount=amount,
        currency=currency,
        original_amount=original_amount,
        original_currency=original_currency,
        merchant_raw=merchant_raw,
        merchant_norm=merchant_norm,
        invoice_number=invoice_number,
        seller_tax_id=seller_tax_id,
        bank_name=bank_name,
        card_last4=card_last4,
        payment_hint=payment_hint,
        order_id=order_id,
        parse_confidence=parse_confidence,
        extracted_json=json.dumps(extracted, ensure_ascii=False),
        raw_text=text_body,
        raw_html=raw_html or "",
    )
