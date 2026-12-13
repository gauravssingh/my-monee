"""Dedicated parser for Apple India Tax Invoice and renewal receipt emails."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from decimal import Decimal

from mymonee.parsers.base import EmailContext, ParsedTransaction
from mymonee.parsers.extract import combined_text, extract_card, extract_upi_id

APPLE_SENDER = re.compile(r"@email\.apple\.com\b", re.IGNORECASE)
APPLE_RECEIPT_SUBJECT = re.compile(r"Your\s+(?:invoice|receipt)\s+from\s+Apple", re.IGNORECASE)
APPLE_REMINDER_PATTERN = re.compile(
    r"You\s+will\s+be\s+charged\s+for\s+your\s+.*?\bin\s+\d+\s+days?|before\s+each\s+renewal\s+date",
    re.IGNORECASE,
)

INVOICE_DATE_MAIN = re.compile(r"\bTax\s+Invoice\s+(\d{1,2}\s+[A-Za-z]+\s+\d{4})\b", re.IGNORECASE)
INVOICE_DATE_LEGACY = re.compile(
    r"\bINVOICE\s+DATE\s+(\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})\b", re.IGNORECASE
)

AMOUNT_TOKEN = r"(?:₹|INR|Rs\.?)\s*([0-9,]+(?:\.[0-9]+)?)"
TOTAL_EXPLICIT_RE = re.compile(rf"\bTOTAL\s*{AMOUNT_TOKEN}")
PAYMENT_LINE_AMOUNT_RE = re.compile(
    rf"(?:[a-z0-9._-]+@[a-z0-9.-]+|\bUPI\b|\bVisa\b|\bMasterCard\b|\bRuPay\b|\bAmex\b)\s*{AMOUNT_TOKEN}",
    re.IGNORECASE,
)
PLAN_SECTION_AMOUNT_RE = re.compile(
    rf"(?:Apple\s+One|iCloud\+?|Apple\s+TV|Apple\s+Music|Apple\s+Arcade).*?{AMOUNT_TOKEN}",
    re.IGNORECASE | re.DOTALL,
)

ORDER_ID_RE = re.compile(r"\bORDER\s+ID[:\s]+([A-Z0-9]{6,20})\b", re.IGNORECASE)
DOCUMENT_ID_RE = re.compile(r"\bDOCUMENT(?:\s+NO\.?)?[:\s]+(\d{6,20})\b", re.IGNORECASE)
SEQUENCE_RE = re.compile(r"\bSEQUENCE(?:\s+NO\.?)?[:\s]+([0-9-]+)\b", re.IGNORECASE)

PLAN_LABEL_RE = re.compile(
    r"(Apple\s+One(?:\s+(?:Individual|Family|Premier))?(?:\s*\((?:Monthly|Yearly|Annual)\))?|"
    r"iCloud\+?\s+with\s+\d+\s*(?:GB|TB)(?:\s*\((?:Monthly|Yearly|Annual)\))?|"
    r"Apple\s+TV(?:\s+[A-Za-z0-9':& -]{3,60})?|"
    r"Apple\s+(?:Music|Arcade)(?:\s*\((?:Monthly|Yearly|Annual)\))?)",
    re.IGNORECASE,
)


def _parse_apple_date(text: str, received_at: datetime | None) -> datetime | None:
    for pattern in (INVOICE_DATE_MAIN, INVOICE_DATE_LEGACY):
        m = pattern.search(text)
        if not m:
            continue
        raw_date = " ".join(m.group(1).split())
        for fmt in ("%d %B %Y", "%d %b %Y"):
            try:
                return datetime.strptime(raw_date, fmt).replace(tzinfo=UTC)
            except ValueError:
                continue
    return received_at


def _extract_total_amount(text: str) -> Decimal | None:
    for pattern in (TOTAL_EXPLICIT_RE, PAYMENT_LINE_AMOUNT_RE):
        matches = pattern.findall(text)
        if matches:
            return Decimal(matches[-1].replace(",", ""))
    m_plan = PLAN_SECTION_AMOUNT_RE.search(text)
    if m_plan:
        return Decimal(m_plan.group(1).replace(",", ""))
    return None


def _classify_plan(text: str) -> tuple[str, str, str, str]:
    """Return (merchant_raw, plan_label, category_slug, subcategory_slug)."""
    m_plan = PLAN_LABEL_RE.search(text)
    raw_plan = " ".join(m_plan.group(1).split()) if m_plan else ""
    lower = text.lower()
    if "apple one" in lower:
        return "Apple One", raw_plan or "Apple One Subscription", "subscriptions", "software"
    if "icloud" in lower:
        clean_plan = re.sub(r"\biCloud\s+iCloud\+", "iCloud+", raw_plan, flags=re.IGNORECASE)
        return "Apple iCloud+", clean_plan or "iCloud+ Storage", "subscriptions", "software"
    if "apple tv" in lower:
        return "Apple TV", raw_plan or "Apple TV", "entertainment", "movies"
    return "Apple Services", raw_plan or "Apple Digital Service", "subscriptions", "software"


class AppleReceiptParser:
    """Dedicated parser for Apple India Tax Invoices / subscription renewal receipts."""

    name = "apple_receipt"
    priority = 88

    def can_parse(self, email: EmailContext) -> float:
        sender = email.sender or ""
        subject = email.subject or ""
        text = combined_text(subject, email.body_text, email.body_html)

        is_apple = bool(APPLE_SENDER.search(sender) or APPLE_RECEIPT_SUBJECT.search(subject))
        if not is_apple:
            return 0.0
        if APPLE_REMINDER_PATTERN.search(subject) or APPLE_REMINDER_PATTERN.search(text):
            return 0.97  # Suppress advance reminders before Generic/Rule parsers see them
        if APPLE_RECEIPT_SUBJECT.search(subject):
            return 0.98
        if "tax invoice" in text.lower() and ORDER_ID_RE.search(text):
            return 0.97
        return 0.0

    def parse(self, email: EmailContext) -> list[ParsedTransaction]:
        subject = email.subject or ""
        text = combined_text(subject, email.body_text, email.body_html)

        # Advance renewal notices ("You will be charged ... in 1/7 days") are non-transactions.
        if APPLE_REMINDER_PATTERN.search(subject) or APPLE_REMINDER_PATTERN.search(text):
            return []

        amount = _extract_total_amount(text)
        if amount is None or amount <= 0:
            return []

        tx_date = _parse_apple_date(text, email.received_at)
        if tx_date is None:
            return []

        merchant_raw, plan_label, category_slug, subcategory_slug = _classify_plan(text)
        order_match = ORDER_ID_RE.search(text)
        doc_match = DOCUMENT_ID_RE.search(text)
        seq_match = SEQUENCE_RE.search(text)

        order_id = order_match.group(1) if order_match else None
        document_id = doc_match.group(1) if doc_match else None
        sequence = seq_match.group(1) if seq_match else None

        upi_id = extract_upi_id(text)
        card = extract_card(text)
        if upi_id or re.search(r"\bUPI\b", text, re.IGNORECASE):
            payment_method: str | None = "upi"
        elif card or re.search(r"\b(?:Visa|MasterCard|RuPay|Amex)\b", text, re.IGNORECASE):
            payment_method = "credit_card"
        else:
            payment_method = None

        desc = f"{plan_label} · Order {order_id}" if order_id else plan_label

        return [
            ParsedTransaction(
                amount=amount,
                currency="INR",
                direction="debit",
                transaction_date=tx_date,
                transaction_type="purchase",
                merchant_raw=merchant_raw,
                payment_method=payment_method,
                account=None,
                card=card,
                upi_id=upi_id,
                reference_number=order_id,
                bank_reference=document_id or sequence,
                description=desc[:500],
                extra={
                    "parser": self.name,
                    "plan": plan_label,
                    "order_id": order_id,
                    "document_id": document_id,
                    "sequence": sequence,
                    "category_slug": category_slug,
                    "subcategory_slug": subcategory_slug,
                    "classification_source": "parser_rule",
                    "classification_confidence": 0.95,
                    "classification_signals": {
                        "rule": "apple_receipt_plan",
                        "plan": plan_label,
                        "category_slug": category_slug,
                        "subcategory_slug": subcategory_slug,
                    },
                    "needs_review": False,
                    "is_transfer": False,
                    "is_refund": False,
                    "excludes_from_spending": False,
                },
            )
        ]
