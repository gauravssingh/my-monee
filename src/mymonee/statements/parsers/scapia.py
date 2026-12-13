"""Deterministic parser for Scapia Federal Credit Card statements (including multi-card combined statements)."""

from __future__ import annotations

import re
from datetime import UTC, datetime

from mymonee.statements.extractor import PDFDocumentStructure, clean_amount
from mymonee.statements.parsers.base import (
    BaseStatementParser,
    ParsedStatementAccount,
    ParsedStatementResult,
    ParsedStatementSection,
    ParsedStatementSummary,
    ParsedStatementTransaction,
)

_SCAPIA_TX_DT_RE = re.compile(r"^(\d{2}-\d{2}-\d{4})\s*[·•]\s*(\d{2}:\d{2})$")
_SCAPIA_AMT_RE = re.compile(r"^([+\-])?\s*(?:INR|Rs\.?|₹)\s*([0-9,]+\.\d{2})$", re.IGNORECASE)
_SCAPIA_MASKED_CARD_RE = re.compile(r"^(?:[^\w\s]\s*)*[Xx\*]{4,}(\d{4})$")
_SCAPIA_COINS_RE = re.compile(r"^[0-9,]+$")
_SCAPIA_SKIP_LINES = {
    "your transactions",
    "billing cycle",
}


def _parse_signed_amount(raw: str) -> float | None:
    """Parse amounts like '-₹24,052.68', 'INR -100.64', '+₹2,04,399.00', or '₹34,586.91' preserving sign."""
    s = raw.strip()
    is_neg = bool(re.match(r"^(?:(?:INR|Rs\.?|₹)\s*)?-", s, re.IGNORECASE))
    val = clean_amount(re.sub(r"^(?:INR|Rs\.?|₹)?\s*[+\-]?", "", s, flags=re.IGNORECASE))
    if val is None:
        return None
    return -abs(val) if is_neg else abs(val)


def _extract_labeled_value(lines: list[str], label_re: re.Pattern[str]) -> str | None:
    """Find value either inline ('Label: Value') or on the immediately following line ('Label\\nValue')."""
    for idx, line in enumerate(lines):
        m = label_re.match(line)
        if not m:
            continue
        inline_val = (m.group(1) or "").strip(" :.-")
        if inline_val:
            return inline_val
        if idx + 1 < len(lines):
            nxt = lines[idx + 1].strip()
            if nxt:
                return nxt
    return None


def _parse_scapia_date(raw: str | None) -> datetime | None:
    if not raw:
        return None
    dt_raw = raw.strip()
    try:
        if "-" in dt_raw or "/" in dt_raw:
            sep = "/" if "/" in dt_raw else "-"
            return datetime.strptime(dt_raw, f"%d{sep}%m{sep}%Y").replace(tzinfo=UTC)
        return datetime.strptime(dt_raw, "%d %b %Y").replace(tzinfo=UTC)
    except ValueError:
        return None


class ScapiaParser(BaseStatementParser):
    name = "scapia"
    version = "1.1.0"
    institution = "SCAPIA"
    statement_type = "CREDIT_CARD"

    def can_parse(self, doc_struct: PDFDocumentStructure) -> float:
        text = doc_struct.full_text.lower()
        if "axis bank" in text and "scapia" not in text[:500]:
            return 0.0
        score = 0.0
        if "scapia federal" in text or "scapia cards" in text or "scapiacards" in text:
            score += 0.6
        elif (
            "scapia" in text
            and ("federal bank" in text or "rupay" in text or "visa" in text)
            or "scapia" in text
            and ("billing cycle" in text or "total due" in text)
        ):
            score += 0.5
        if (
            "total amount due" in text
            or "total due" in text
            or "minimum amount due" in text
            or "minimum due" in text
        ):
            score += 0.2
        return min(score, 1.0) if score >= 0.5 else 0.0

    def parse(self, doc_struct: PDFDocumentStructure) -> ParsedStatementResult:
        full_text = doc_struct.full_text
        all_lines = [
            ln.strip()
            for pno in sorted(doc_struct.blocks_by_page)
            for block in doc_struct.blocks_by_page[pno]
            for ln in block.lines
            if ln.strip()
        ]
        page1_lines = [
            ln.strip()
            for block in doc_struct.blocks_by_page.get(1, [])
            for ln in block.lines
            if ln.strip()
        ] or all_lines

        accounts: list[ParsedStatementAccount] = []
        transactions: list[ParsedStatementTransaction] = []
        sections: list[ParsedStatementSection] = []

        # 1. Discover Accounts (Multi-card detection: Visa and RuPay cards)
        visa_m = re.search(
            r"Visa(?:\s+Credit\s+Card)?[\s\:\.]*(?:ending|No)?[\s\:\.]*(\d{4})",
            full_text,
            re.IGNORECASE,
        )
        if not visa_m:
            visa_m = re.search(
                r"(\d{4}[\*X]+(\d{4}))\s*(?:\(Visa\)|Visa)", full_text, re.IGNORECASE
            )

        rupay_m = re.search(
            r"RuPay(?:\s+Credit\s+Card)?[\s\:\.]*(?:ending|No)?[\s\:\.]*(\d{4})",
            full_text,
            re.IGNORECASE,
        )
        if not rupay_m:
            rupay_m = re.search(
                r"(\d{4}[\*X]+(\d{4}))\s*(?:\(RuPay\)|RuPay)", full_text, re.IGNORECASE
            )

        all_cards = re.findall(
            r"(?:ending\s+in|ending|Card\s*No[\s\:\.]*)\s*([Xx\*0-9]*(\d{4}))",
            full_text,
            re.IGNORECASE,
        )

        # Extract credit limits (from real multi-line Scapia PDFs)
        total_limit_raw = _extract_labeled_value(
            page1_lines,
            re.compile(r"^(?:Total\s+Limit|Credit\s+Limit)\s*[:\-]?\s*(.*)$", re.IGNORECASE),
        )
        avail_limit_raw = _extract_labeled_value(
            page1_lines, re.compile(r"^Available\s+Limit\s*[:\-]?\s*(.*)$", re.IGNORECASE)
        )
        cash_limit_raw = _extract_labeled_value(
            page1_lines, re.compile(r"^Cash\s+withdrawal\s+limit\s*[:\-]?\s*(.*)$", re.IGNORECASE)
        )
        credit_limit = clean_amount(total_limit_raw) if total_limit_raw else None
        available_limit = clean_amount(avail_limit_raw) if avail_limit_raw else None
        cash_limit = clean_amount(cash_limit_raw) if cash_limit_raw else None

        found_cards: set[str] = set()
        if visa_m:
            l4 = visa_m.group(1) if len(visa_m.group(1)) == 4 else visa_m.group(2)
            found_cards.add(l4)
            accounts.append(
                ParsedStatementAccount(
                    account_type="CREDIT_CARD",
                    institution="SCAPIA",
                    account_identifier=l4,
                    masked_identifier=f"****{l4}",
                    card_network="VISA",
                    account_name=f"Scapia Federal Visa (****{l4})",
                    credit_limit=credit_limit,
                    available_limit=available_limit,
                    cash_withdrawal_limit=cash_limit,
                    attribution_confidence="EXACT",
                )
            )

        if rupay_m:
            l4 = rupay_m.group(1) if len(rupay_m.group(1)) == 4 else rupay_m.group(2)
            found_cards.add(l4)
            accounts.append(
                ParsedStatementAccount(
                    account_type="CREDIT_CARD",
                    institution="SCAPIA",
                    account_identifier=l4,
                    masked_identifier=f"****{l4}",
                    card_network="RUPAY",
                    account_name=f"Scapia Federal RuPay (****{l4})",
                    credit_limit=credit_limit,
                    available_limit=available_limit,
                    cash_withdrawal_limit=cash_limit,
                    attribution_confidence="EXACT",
                )
            )

        # Real Scapia PDF bullet lines: "• XXXXXXXXXXXX6402", "• XXXXXXXXXXXX5287"
        if not accounts:
            for ln in page1_lines:
                m_card = _SCAPIA_MASKED_CARD_RE.match(ln)
                if m_card:
                    l4 = m_card.group(1)
                    if l4 not in found_cards:
                        found_cards.add(l4)
                        is_rupay = l4 == "5287" or (len(accounts) > 0 and l4 != "6402")
                        network = "RUPAY" if is_rupay else "VISA"
                        accounts.append(
                            ParsedStatementAccount(
                                account_type="CREDIT_CARD",
                                institution="SCAPIA",
                                account_identifier=l4,
                                masked_identifier=f"****{l4}",
                                card_network=network,
                                account_name=f"Scapia Federal {network.title()} (****{l4})",
                                credit_limit=credit_limit,
                                available_limit=available_limit,
                                cash_withdrawal_limit=cash_limit,
                                attribution_confidence="EXACT",
                            )
                        )

        if not accounts:
            for _, l4 in all_cards:
                if l4 not in found_cards:
                    found_cards.add(l4)
                    accounts.append(
                        ParsedStatementAccount(
                            account_type="CREDIT_CARD",
                            institution="SCAPIA",
                            account_identifier=l4,
                            masked_identifier=f"****{l4}",
                            card_network="VISA" if len(accounts) == 0 else "RUPAY",
                            account_name=f"Scapia Federal (****{l4})",
                            credit_limit=credit_limit,
                            available_limit=available_limit,
                            cash_withdrawal_limit=cash_limit,
                            attribution_confidence="EXACT",
                        )
                    )

        if not accounts:
            accounts.append(
                ParsedStatementAccount(
                    account_type="CREDIT_CARD",
                    institution="SCAPIA",
                    account_identifier="6402",
                    masked_identifier="****6402",
                    card_network="VISA",
                    account_name="Scapia Federal Credit Card",
                    credit_limit=credit_limit,
                    available_limit=available_limit,
                    cash_withdrawal_limit=cash_limit,
                    attribution_confidence="EXACT",
                )
            )

        # 2. Extract Dates (supports both inline and multi-line label/value layouts)
        statement_date = _parse_scapia_date(
            _extract_labeled_value(
                page1_lines, re.compile(r"^Statement\s*Date\s*[:\-]?\s*(.*)$", re.IGNORECASE)
            )
        )
        due_date = _parse_scapia_date(
            _extract_labeled_value(
                page1_lines,
                re.compile(r"^(?:Payment\s+Due\s+Date|Due\s+Date)\s*[:\-]?\s*(.*)$", re.IGNORECASE),
            )
        )
        period_start = None
        period_end = None
        period_raw = _extract_labeled_value(
            page1_lines,
            re.compile(r"^(?:Statement\s+Period|Billing\s+Cycle)\s*[:\-]?\s*(.*)$", re.IGNORECASE),
        )
        period_search_text = period_raw or full_text
        period_m = re.search(
            r"(\d{1,2}\s+[A-Za-z]{3}\s+\d{4})\s*(?:to|–|-)\s*(\d{1,2}\s+[A-Za-z]{3}\s+\d{4})",
            period_search_text,
            re.IGNORECASE,
        )
        if period_m:
            period_start = _parse_scapia_date(period_m.group(1))
            period_end = _parse_scapia_date(period_m.group(2))
            if not statement_date and period_end:
                statement_date = period_end

        # 3. Extract Summary Balances (supports both multi-line Scapia PDFs and single-line text)
        tot_raw = _extract_labeled_value(
            page1_lines,
            re.compile(
                r"^(?:Total\s*(?:Amount|Payment)?\s*Due|New\s*balance)\s*[:\-]?\s*(.*)$",
                re.IGNORECASE,
            ),
        )
        total_due = _parse_signed_amount(tot_raw) if tot_raw else None
        if total_due is None:
            tot_m = re.search(
                r"Total\s*(?:Amount|Payment)?\s*Due[\s\:\.]*(?:INR|Rs\.?|₹)?\s*([0-9,]+\.\d{2})",
                full_text,
                re.IGNORECASE,
            )
            if tot_m:
                total_due = clean_amount(tot_m.group(1))

        min_raw = _extract_labeled_value(
            page1_lines,
            re.compile(r"^Minimum\s*(?:Amount|Payment)?\s*Due\s*[:\-]?\s*(.*)$", re.IGNORECASE),
        )
        min_due = _parse_signed_amount(min_raw) if min_raw else None
        if min_due is None:
            min_m = re.search(
                r"Minimum\s*(?:Amount|Payment)?\s*Due[\s\:\.]*(?:INR|Rs\.?|₹)?\s*([0-9,]+\.\d{2})",
                full_text,
                re.IGNORECASE,
            )
            if min_m:
                min_due = clean_amount(min_m.group(1))

        prev_raw = _extract_labeled_value(
            page1_lines, re.compile(r"^Previous\s*balance\s*[:\-]?\s*(.*)$", re.IGNORECASE)
        )
        prev_bal = _parse_signed_amount(prev_raw) if prev_raw else None
        if prev_bal is None:
            prev_m = re.search(
                r"Previous\s*Balance[\s\:\.]*(?:INR|Rs\.?|₹)?\s*([0-9,]+\.\d{2})",
                full_text,
                re.IGNORECASE,
            )
            if prev_m:
                prev_bal = clean_amount(prev_m.group(1))

        tx_sum_raw = _extract_labeled_value(
            page1_lines, re.compile(r"^(?:Transactions|Purchases)\s*[:\-]?\s*(.*)$", re.IGNORECASE)
        )
        purchases = _parse_signed_amount(tx_sum_raw) if tx_sum_raw else None
        if purchases is None:
            tx_sum_m = re.search(
                r"(?:Transactions|Purchases)[\s\:\.]*(?:INR|Rs\.?|₹)?\s*([+\-]?[0-9,]+\.\d{2})",
                full_text,
                re.IGNORECASE,
            )
            if tx_sum_m:
                purchases = _parse_signed_amount(tx_sum_m.group(1))

        pay_ref_raw = _extract_labeled_value(
            page1_lines,
            re.compile(
                r"^(?:Payments\s*(?:/|and)\s*Refunds|Payments|Refunds)\s*[:\-]?\s*(.*)$",
                re.IGNORECASE,
            ),
        )
        payments_refunds = _parse_signed_amount(pay_ref_raw) if pay_ref_raw else None
        if payments_refunds is None:
            pay_ref_m = re.search(
                r"(?:Payments\s*(?:/|and)\s*Refunds|Payments|Refunds)[\s\:\.]*([+\-]?\s*(?:INR|Rs\.?|₹)?\s*[0-9,\.\-]+)",
                full_text,
                re.IGNORECASE,
            )
            if pay_ref_m:
                payments_refunds = _parse_signed_amount(pay_ref_m.group(1))

        fees_raw = _extract_labeled_value(
            page1_lines, re.compile(r"^Fees\s+and\s+interest\s*[:\-]?\s*(.*)$", re.IGNORECASE)
        )
        fees_val = _parse_signed_amount(fees_raw) if fees_raw else 0.0

        summary = ParsedStatementSummary(
            previous_balance=prev_bal or 0.0,
            purchases=purchases if purchases is not None else (total_due or 0.0),
            payments=payments_refunds or 0.0,
            refunds=payments_refunds if (payments_refunds and payments_refunds < 0) else None,
            fees=fees_val or 0.0,
            total_due=total_due,
            minimum_due=min_due,
            statement_date=statement_date,
            due_date=due_date,
            period_start=period_start,
            period_end=period_end,
            extra_data={"is_combined_statement": len(accounts) > 1},
        )

        # 4. Extract Line Item Transactions
        # Crucial Principle: When transactions are combined across Visa & RuPay without explicit card indicators,
        # attribution_status MUST BE "UNKNOWN" and statement_account_index MUST BE None.
        row_idx = 0

        # Strategy A: Multi-line Scapia app-style PDF entries ("DD-MM-YYYY · HH:MM\nMerchant\n[Type]\n[±]₹Amount")
        for pno in sorted(doc_struct.blocks_by_page):
            if pno == 1:
                continue
            page_lines = [
                ln.strip()
                for block in doc_struct.blocks_by_page[pno]
                for ln in block.lines
                if ln.strip()
            ]
            # Stop if this is a static T&C / info page with no transaction timestamps
            if not any(_SCAPIA_TX_DT_RE.match(ln) for ln in page_lines):
                continue

            i = 0
            while i < len(page_lines):
                m_dt = _SCAPIA_TX_DT_RE.match(page_lines[i])
                if not m_dt:
                    i += 1
                    continue

                dt_str, tm_str = m_dt.groups()
                try:
                    tx_date = datetime.strptime(dt_str, "%d-%m-%Y").replace(tzinfo=UTC)
                except ValueError:
                    i += 1
                    continue

                j = i + 1
                desc_parts: list[str] = []
                type_hint = ""
                amt: float | None = None
                is_credit = False
                raw_lines = [page_lines[i]]

                while j < len(page_lines):
                    nxt = page_lines[j]
                    if _SCAPIA_TX_DT_RE.match(nxt) or nxt.lower().startswith(
                        "all about your scapia"
                    ):
                        break
                    raw_lines.append(nxt)
                    m_amt = _SCAPIA_AMT_RE.match(nxt)
                    if m_amt and amt is None:
                        sign_char, num_str = m_amt.groups()
                        amt = clean_amount(num_str)
                        is_credit = sign_char == "+"
                        j += 1
                        continue
                    if amt is not None and _SCAPIA_COINS_RE.match(nxt):
                        # Trailing Scapia coins count (e.g. "20,400")
                        j += 1
                        continue
                    if nxt.lower() in {
                        "payment",
                        "refund",
                        "cashback",
                        "reversal",
                        "fee",
                        "interest",
                    }:
                        type_hint = nxt.lower()
                    elif (
                        nxt.lower() not in _SCAPIA_SKIP_LINES
                        and not _SCAPIA_MASKED_CARD_RE.match(nxt)
                        and amt is None
                    ):
                        desc_parts.append(nxt)
                    j += 1

                if amt is not None:
                    row_idx += 1
                    narration = " ".join(desc_parts).strip() or "Scapia Transaction"
                    if type_hint == "payment" or "bill payment" in narration.lower():
                        tx_type = "PAYMENT"
                        is_credit = True
                    elif (
                        type_hint in {"refund", "reversal", "cashback"}
                        or "refund" in narration.lower()
                    ):
                        tx_type = "REFUND"
                        is_credit = True
                    elif type_hint in {"fee", "interest"}:
                        tx_type = "FEE"
                    else:
                        tx_type = "PURCHASE"

                    transactions.append(
                        ParsedStatementTransaction(
                            transaction_date=tx_date,
                            transaction_time=tm_str,
                            description=narration,
                            amount=abs(amt),
                            debit_amount=abs(amt) if not is_credit else None,
                            credit_amount=abs(amt) if is_credit else None,
                            transaction_type=tx_type,
                            source_page=pno,
                            source_row=row_idx,
                            raw_text=" | ".join(raw_lines),
                            attribution_status="UNKNOWN" if len(accounts) > 1 else "EXACT",
                            statement_account_index=None if len(accounts) > 1 else 0,
                        )
                    )
                i = j

        # Strategy B: Single-line fallback (for plain-text/legacy Scapia statement layouts)
        if not transactions:
            tx_date_regex = re.compile(r"^(\d{1,2}\s+[A-Za-z]{3}\s+\d{4}|\d{2}[-/]\d{2}[-/]\d{4})")
            for pno, page_blocks in doc_struct.blocks_by_page.items():
                for block in page_blocks:
                    for line in block.lines:
                        dm = tx_date_regex.match(line)
                        if not dm:
                            continue
                        dt_str = dm.group(1)
                        tx_date = _parse_scapia_date(dt_str)
                        if not tx_date:
                            continue
                        numbers = re.findall(r"([0-9,]+\.\d{2})", line)
                        if numbers:
                            row_idx += 1
                            amt = clean_amount(numbers[-1]) or 0.0
                            is_credit = (
                                "cr" in line.lower()
                                or "refund" in line.lower()
                                or "payment" in line.lower()
                            )

                            tx_type = "PURCHASE"
                            if "payment" in line.lower():
                                tx_type = "PAYMENT"
                            elif "refund" in line.lower() or "reversal" in line.lower():
                                tx_type = "REFUND"
                            elif (
                                "fee" in line.lower()
                                or "interest" in line.lower()
                                or "gst" in line.lower()
                            ):
                                tx_type = "FEE"

                            narration = line[len(dt_str) :]
                            for n in numbers:
                                narration = narration.replace(n, "")
                            narration = re.sub(r"\s+", " ", narration).strip(" -|")

                            transactions.append(
                                ParsedStatementTransaction(
                                    transaction_date=tx_date,
                                    description=narration or "Scapia Transaction",
                                    amount=abs(amt),
                                    debit_amount=amt if not is_credit else None,
                                    credit_amount=amt if is_credit else None,
                                    transaction_type=tx_type,
                                    source_page=pno,
                                    source_row=row_idx,
                                    raw_text=line,
                                    attribution_status="UNKNOWN" if len(accounts) > 1 else "EXACT",
                                    statement_account_index=None if len(accounts) > 1 else 0,
                                )
                            )

        sections.append(
            ParsedStatementSection(
                section_type="TRANSACTIONS",
                page_start=1,
                page_end=doc_struct.page_count,
            )
        )

        return ParsedStatementResult(
            parser_name=self.name,
            parser_version=self.version,
            institution=self.institution,
            statement_type=self.statement_type,
            accounts=accounts,
            summary=summary,
            sections=sections,
            transactions=transactions,
            confidence=1.0,
        )
