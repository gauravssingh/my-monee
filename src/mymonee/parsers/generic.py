"""Generic heuristic parser for transaction notification emails."""

from __future__ import annotations

import re

from mymonee.parsers.base import EmailContext, ParsedTransaction
from mymonee.parsers.extract import (
    combined_text,
    extract_account,
    extract_card,
    extract_merchant,
    extract_reference,
    extract_upi_id,
    infer_direction,
    infer_transaction_type,
    parse_all_amounts,
    parse_date_near_amount,
)

NON_TX_NOISE_PATTERNS = re.compile(
    r"(?:"
    r"will be charged\b.*\bin\s+\d+\s+days?|"
    r"before each renewal date|"
    r"final chance to renew|still thinking about your deal|"
    r"(?:cr|crore)\s+cover|100%\s+premiums\s+back|long-term wealth|"
    r"important\s+(?:update|information)\s+regarding|"
    r"new international contactless limit|tap more abroad|coming soon|"
    r"conversion initiated|update on applicable charges|"
    r"service agreement\b|docusign|"
    r"redeemed your .{0,60}reward points|"
    r"(?:order|package|shipment)\s+(?:was\s+)?(?:successfully\s+)?delivered|"
    r"drop-off initiated|return for order"
    r")",
    re.IGNORECASE,
)
TX_ACTION_HINTS = re.compile(
    r"\b(?:debited|credited|spent|paid|payment|purchase|withdrawn|"
    r"refund(?:ed)?|reversed|reversal|invoice|receipt|txn|upi|ref(?:erence)?)\b",
    re.IGNORECASE,
)


class GenericHeuristicParser:
    name = "generic_heuristic"
    priority = 10

    def can_parse(self, email: EmailContext) -> float:
        sender = email.sender or ""
        subject = email.subject or ""
        if (
            re.search(r"statements@|cc\.statements@", sender, re.IGNORECASE)
            or "statement" in subject.lower()
        ):
            return 0.0  # Handled exclusively by Statement Vault, never as raw email txs
        if re.search(
            r"docusign\.net|axismaxlife\.info|instamart\.in|edgerewards@",
            sender,
            re.IGNORECASE,
        ):
            return 0.0
        text = combined_text(email.subject, email.body_text, email.body_html)
        if NON_TX_NOISE_PATTERNS.search(subject) or NON_TX_NOISE_PATTERNS.search(text):
            return 0.0
        amounts = parse_all_amounts(text)
        if not amounts:
            return 0.0
        if not TX_ACTION_HINTS.search(text):
            return 0.0
        directionish = infer_direction(text)
        score = 0.55
        if extract_reference(text):
            score += 0.15
        if extract_merchant(text):
            score += 0.1
        if directionish:
            score += 0.05
        return min(score, 0.85)

    def parse(self, email: EmailContext) -> list[ParsedTransaction]:
        text = combined_text(email.subject, email.body_text, email.body_html)
        amounts = parse_all_amounts(text)
        if not amounts:
            return []

        # Prefer the first typical notification amount (usually the transaction amount, not the balance)
        amount = amounts[0]
        direction = infer_direction(text)
        tx_type = infer_transaction_type(text, direction)
        tx_date = parse_date_near_amount(text, email.received_at)
        if tx_date is None:
            return []

        return [
            ParsedTransaction(
                amount=amount,
                currency="INR",
                direction=direction,
                transaction_date=tx_date,
                transaction_type=tx_type,
                merchant_raw=extract_merchant(text),
                payment_method="upi"
                if extract_upi_id(text) or re.search(r"\bupi\b", text, re.IGNORECASE)
                else None,
                account=extract_account(text),
                card=extract_card(text),
                upi_id=extract_upi_id(text),
                reference_number=extract_reference(text),
                description=(email.subject or "")[:500] or None,
                extra={"parser": self.name, "amount_candidates": [str(a) for a in amounts]},
            )
        ]
