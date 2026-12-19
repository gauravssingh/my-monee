"""Credit card payment classifier, statement-due matcher, and balance reconciliation."""

from __future__ import annotations

import calendar
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from mymonee.classification.enrichment import resolve_category_ids
from mymonee.db.models import (
    Account,
    Category,
    CreditCardStatement,
    FinancialEvent,
    Posting,
    StatementAccount,
    StatementSummary,
    StatementTransaction,
    Subcategory,
    Transaction,
    TransactionLink,
    utcnow,
)
from mymonee.domain.enums import LinkKind, TransactionType

_CARD_DIGITS_RE = re.compile(
    r"(?:xx|\*{2,}|ending\s*(?:in)?|card\s*(?:no\.?|#)?)\s*(\d{4})\b", re.IGNORECASE
)
_BANK_CC_PAYMENT_RE = re.compile(
    r"(?:credit\s*card\s*payment|creditcard\s*payment|cc[- ]?payment|ccbill|billdesk|"
    r"\bscapia\b|\bthe\s+federal\s+bank\b|\bfederal\s+bank\b|\bcred(?:\s+app|\s+club)?\b)",
    re.IGNORECASE,
)
_CARD_RECEIPT_RE = re.compile(
    r"(?:bill\s*payment\s*successful|credit\s*card\s*bill\s*payment|"
    r"payment\s*received\s*towards\s*your.*card)",
    re.IGNORECASE,
)
_BILL_PAYMENT_LINE_RE = re.compile(
    r"(?:mb\s*payment|bbps\s*payment|bill\s*payment|payment\s*received|autopay|"
    r"neft\s*payment|imps\s*payment|rtgs\s*payment|netbanking\s*payment)",
    re.IGNORECASE,
)
_PAYMENT_REF_RE = re.compile(r"(?:#|ref#?\s*|-\s*)([A-Z0-9]{8,})\b", re.IGNORECASE)


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


@dataclass(frozen=True)
class MatchedCCPayment:
    transaction_id: str
    account_id: str | None
    account_name: str | None
    amount: Decimal
    transaction_date: datetime
    direction: str
    description: str | None
    merchant_raw: str | None
    match_reason: str
    confidence: float
    source_kind: str = "transaction"
    reference_number: str | None = None


@dataclass
class StatementDueRecord:
    statement_id: str
    account_id: str
    issuer: str
    card_last4: str | None
    statement_date: datetime
    payment_due_date: datetime | None
    due_amount: Decimal
    next_statement_payments: Decimal | None = None
    in_cycle_credits: Decimal = Decimal(0)
    next_statement_payment_lines: list[dict[str, Any]] = field(default_factory=list)
    matched_debits: list[MatchedCCPayment] = field(default_factory=list)
    matched_credits: list[MatchedCCPayment] = field(default_factory=list)

    @property
    def paid_amount(self) -> Decimal:
        # Deduplicate bank debit vs card receipt pairs so one payment isn't counted twice
        if self.matched_debits:
            total = sum((p.amount for p in self.matched_debits), Decimal(0))
            for cred in self.matched_credits:
                has_pair = any(
                    abs(cred.amount - deb.amount) <= Decimal("1.00")
                    and abs((_as_utc(cred.transaction_date) - _as_utc(deb.transaction_date)).days)
                    <= 4
                    for deb in self.matched_debits
                )
                if not has_pair:
                    total += cred.amount
            return total
        return sum((p.amount for p in self.matched_credits), Decimal(0))

    @property
    def payment_status(self) -> str:
        if self.due_amount <= Decimal(0):
            return "NO_DUE"
        paid = self.paid_amount
        if paid <= Decimal(0):
            return "UNPAID"
        if paid + Decimal("1.00") >= self.due_amount:
            return "PAID"
        if (
            self.next_statement_payments is not None
            and paid + Decimal("1.00") >= self.next_statement_payments
            and paid + self.in_cycle_credits + Decimal("1.00") >= self.due_amount
        ):
            return "PAID"
        if (
            self.next_statement_payments is not None
            and self.next_statement_payments + self.in_cycle_credits + Decimal("1.00")
            >= self.due_amount
            and len(self.all_matched_payments) > 0
        ):
            return "PAID"
        return "PARTIAL"

    @property
    def all_matched_payments(self) -> list[MatchedCCPayment]:
        return self.matched_debits + self.matched_credits


@dataclass
class CCReconciliationResult:
    statements: list[StatementDueRecord]
    statements_by_id: dict[str, StatementDueRecord]
    statements_by_account: dict[str, list[StatementDueRecord]]
    classified_transactions: list[dict[str, Any]]
    bank_payments_by_card: dict[str, list[tuple[str, datetime, Decimal, str | None, str]]]


def _resolve_cc_accounts(
    session: Session,
) -> tuple[dict[str, Account], dict[str, Account], dict[str, str]]:
    """Return (cc_by_id, cc_by_last4, secondary_to_primary_card_id)."""
    all_accounts = session.scalars(select(Account)).all()
    cc_by_id: dict[str, Account] = {}
    cc_by_last4: dict[str, Account] = {}
    secondary_to_primary: dict[str, str] = {}

    for acc in all_accounts:
        if acc.is_liability or acc.account_type.upper() == "CREDIT_CARD":
            cc_by_id[acc.id] = acc
            if acc.card_last4:
                cc_by_last4[acc.card_last4.strip()] = acc

    for acc in cc_by_id.values():
        primary_id = (acc.metadata_json or {}).get("primary_card_account_id")
        if primary_id and primary_id in cc_by_id and primary_id != acc.id:
            secondary_to_primary[acc.id] = primary_id

    return cc_by_id, cc_by_last4, secondary_to_primary


def _resolve_statement_card_account(
    stmt: CreditCardStatement,
    stmt_accounts: list[StatementAccount],
    cc_by_id: dict[str, Account],
    cc_by_last4: dict[str, Account],
    secondary_to_primary: dict[str, str],
) -> tuple[str | None, str | None]:
    # 1. Explicit StatementAccount link / identifier pointing to a CC account
    for s_acc in stmt_accounts:
        if s_acc.linked_account_id and s_acc.linked_account_id in cc_by_id:
            acc_id = secondary_to_primary.get(s_acc.linked_account_id, s_acc.linked_account_id)
            return acc_id, cc_by_id[acc_id].card_last4 or s_acc.account_identifier
        if s_acc.account_identifier and s_acc.account_identifier.strip() in cc_by_last4:
            acc = cc_by_last4[s_acc.account_identifier.strip()]
            acc_id = secondary_to_primary.get(acc.id, acc.id)
            return acc_id, cc_by_id[acc_id].card_last4

    # 2. Direct statement.account_id if it's a CC account
    if stmt.account_id and stmt.account_id in cc_by_id:
        acc_id = secondary_to_primary.get(stmt.account_id, stmt.account_id)
        return acc_id, cc_by_id[acc_id].card_last4 or stmt.card_last4

    # 3. Direct statement.card_last4
    if stmt.card_last4 and stmt.card_last4.strip() in cc_by_last4:
        acc = cc_by_last4[stmt.card_last4.strip()]
        acc_id = secondary_to_primary.get(acc.id, acc.id)
        return acc_id, cc_by_id[acc_id].card_last4

    return None, stmt.card_last4


def _load_statement_due_records(
    session: Session,
    cc_by_id: dict[str, Account],
    cc_by_last4: dict[str, Account],
    secondary_to_primary: dict[str, str],
) -> list[StatementDueRecord]:
    stmts = session.scalars(
        select(CreditCardStatement).where(CreditCardStatement.statement_type == "CREDIT_CARD")
    ).all()
    if not stmts:
        return []

    stmt_ids = [s.id for s in stmts]
    summaries = {
        sm.statement_id: sm
        for sm in session.scalars(
            select(StatementSummary).where(StatementSummary.statement_id.in_(stmt_ids))
        ).all()
    }
    stmt_accounts_map: dict[str, list[StatementAccount]] = {}
    for sa in session.scalars(
        select(StatementAccount).where(StatementAccount.statement_id.in_(stmt_ids))
    ).all():
        stmt_accounts_map.setdefault(sa.statement_id, []).append(sa)

    records: list[StatementDueRecord] = []
    for stmt in stmts:
        if stmt.status in ("INVALID_PDF", "NOT_A_STATEMENT"):
            continue
        acc_id, card4 = _resolve_statement_card_account(
            stmt,
            stmt_accounts_map.get(stmt.id, []),
            cc_by_id,
            cc_by_last4,
            secondary_to_primary,
        )
        if not acc_id:
            continue
        anchor_dt = stmt.statement_period_end or stmt.statement_date
        if anchor_dt is None:
            continue
        sm = summaries.get(stmt.id)
        raw_due = sm.total_due if (sm and sm.total_due is not None) else stmt.total_amount_due
        if raw_due is None:
            continue
        due_amt = Decimal(str(raw_due))
        records.append(
            StatementDueRecord(
                statement_id=stmt.id,
                account_id=acc_id,
                issuer=(stmt.issuer or "").upper(),
                card_last4=card4,
                statement_date=_as_utc(anchor_dt),
                payment_due_date=_as_utc(stmt.payment_due_date) if stmt.payment_due_date else None,
                due_amount=due_amt,
            )
        )

    # Populate next_statement_payments, next_statement_payment_lines & in_cycle_credits per card
    cc_stmt_txs_by_stmt: dict[str, list[StatementTransaction]] = {}
    for stx in session.scalars(
        select(StatementTransaction).where(StatementTransaction.statement_id.in_(stmt_ids))
    ).all():
        cc_stmt_txs_by_stmt.setdefault(stx.statement_id, []).append(stx)

    by_card: dict[str, list[StatementDueRecord]] = {}
    for rec in records:
        by_card.setdefault(rec.account_id, []).append(rec)

    for card_recs in by_card.values():
        card_recs.sort(key=lambda r: r.statement_date)
        for idx in range(len(card_recs) - 1):
            rec = card_recs[idx]
            next_rec = card_recs[idx + 1]
            next_sm = summaries.get(next_rec.statement_id)
            if next_sm and next_sm.payments is not None and Decimal(str(next_sm.payments)) != 0:
                rec.next_statement_payments = abs(Decimal(str(next_sm.payments)))

            next_txs = cc_stmt_txs_by_stmt.get(next_rec.statement_id, [])
            bill_lines: list[dict[str, Any]] = []
            bill_line_ids: set[str] = set()
            for stx in next_txs:
                amt = abs(Decimal(str(stx.credit_amount or stx.amount or 0)))
                if amt <= 0:
                    continue
                is_payment_type = (stx.transaction_type or "").upper() == "PAYMENT"
                desc = stx.description or ""
                matches_bill_kw = bool(_BILL_PAYMENT_LINE_RE.search(desc))
                matches_amt = abs(amt - rec.due_amount) <= Decimal("1.00") or (
                    rec.next_statement_payments is not None
                    and abs(amt - rec.next_statement_payments) <= Decimal("1.00")
                )
                if is_payment_type and (matches_bill_kw or matches_amt):
                    ref_m = _PAYMENT_REF_RE.search(desc)
                    ref_val = stx.reference_number or (ref_m.group(1) if ref_m else None)
                    bill_lines.append(
                        {
                            "id": stx.id,
                            "transaction_date": _as_utc(stx.transaction_date),
                            "amount": amt,
                            "description": desc,
                            "reference_number": ref_val,
                        }
                    )
                    bill_line_ids.add(stx.id)

            rec.next_statement_payment_lines = bill_lines
            last_pay_dt = max((b["transaction_date"] for b in bill_lines), default=None)

            credits_sum = Decimal(0)
            for stx in next_txs:
                if stx.id in bill_line_ids:
                    continue
                st_type = (stx.transaction_type or "").upper()
                credit_val = (
                    Decimal(str(stx.credit_amount))
                    if stx.credit_amount is not None and stx.credit_amount > 0
                    else (
                        abs(Decimal(str(stx.amount)))
                        if st_type in ("REFUND", "FEE_REVERSAL", "CREDIT")
                        else Decimal(0)
                    )
                )
                if credit_val <= 0:
                    continue
                stx_dt = _as_utc(stx.transaction_date)
                if last_pay_dt is None or stx_dt <= last_pay_dt:
                    credits_sum += credit_val
            rec.in_cycle_credits = credits_sum

    return sorted(records, key=lambda r: r.statement_date, reverse=True)


def _issuer_compatible(tx_text: str, issuer: str, card_name: str) -> bool:
    """Return False only if the transaction text explicitly names a different issuer."""
    lower = tx_text.lower()
    if "scapia" in lower or "federal bank" in lower:
        return "SCAPIA" in issuer or "scapia" in card_name.lower() or "federal" in card_name.lower()
    if "axis" in lower and ("credit" in lower or "magnus" in lower or "rewards" in lower):
        return "AXIS" in issuer or "axis" in card_name.lower()
    return True


def _extract_card_digits_hint(tx: Transaction) -> str | None:
    if tx.card and len(tx.card.strip()) == 4 and tx.card.strip().isdigit():
        return tx.card.strip()
    text = f"{tx.description or ''} {tx.merchant_raw or ''} {tx.reference_number or ''}"
    m = _CARD_DIGITS_RE.search(text)
    return m.group(1) if m else None


def _is_cc_payment_signal(tx: Transaction, cc_subcat_id: str | None) -> bool:
    if cc_subcat_id and tx.subcategory_id == cc_subcat_id:
        return True
    text = f"{tx.description or ''} {tx.merchant_raw or ''} {tx.reference_number or ''}"
    if tx.direction == "debit":
        return bool(_BANK_CC_PAYMENT_RE.search(text))
    return bool(_CARD_RECEIPT_RE.search(text))


def _infer_cc_payment_channel(desc: str, issuer: str) -> str:
    upper = (desc or "").upper()
    if "MB PAYMENT" in upper and "AXIS" in issuer:
        return "Axis Bank (Mobile Banking)"
    if "BBPS" in upper:
        return "BBPS / Bill Pay"
    return "Statement Bill Payment"


def _match_statement_history_payments(
    session: Session,
    statements: list[StatementDueRecord],
    cc_by_id: dict[str, Account],
    cc_by_last4: dict[str, Account],
    all_accounts_by_id: dict[str, Account],
) -> None:
    """Fallback matching for historical statements missing live Gmail transactions.

    Searches BANK_ACCOUNT StatementTransaction debits first (to pinpoint the paying
    bank account), then falls back to payment lines/summaries on the next CC statement.
    """
    unpaid_stmts = [
        s
        for s in sorted(statements, key=lambda r: r.statement_date)
        if s.due_amount > Decimal(0) and s.paid_amount <= Decimal(0)
    ]
    if not unpaid_stmts:
        return

    bank_rows = session.execute(
        select(StatementTransaction, CreditCardStatement)
        .join(CreditCardStatement, CreditCardStatement.id == StatementTransaction.statement_id)
        .where(
            CreditCardStatement.statement_type != "CREDIT_CARD",
            CreditCardStatement.status.notin_(["INVALID_PDF", "NOT_A_STATEMENT"]),
        )
        .order_by(StatementTransaction.transaction_date.asc())
    ).all()

    candidate_bank_debits: list[tuple[StatementTransaction, CreditCardStatement]] = []
    for stx, bstmt in bank_rows:
        st_type = (stx.transaction_type or "").upper()
        is_debit = (stx.debit_amount is not None and stx.debit_amount > 0) or (
            (stx.credit_amount is None or stx.credit_amount == 0)
            and stx.amount is not None
            and stx.amount > 0
            and st_type not in ("CREDIT", "REFUND", "DEPOSIT", "INTEREST")
        )
        if is_debit:
            candidate_bank_debits.append((stx, bstmt))

    used_bank_st_ids: set[str] = set()

    for stmt in unpaid_stmts:
        card_acc = cc_by_id[stmt.account_id]
        bill_lines = stmt.next_statement_payment_lines
        pay_refs = {
            str(b["reference_number"]).upper(): b for b in bill_lines if b.get("reference_number")
        }

        expected_targets: list[tuple[Decimal, str]] = [(stmt.due_amount, "bank_statement_due")]
        if stmt.next_statement_payments is not None and abs(
            stmt.next_statement_payments - stmt.due_amount
        ) > Decimal("1.00"):
            expected_targets.append(
                (stmt.next_statement_payments, "bank_statement_reported_payment")
            )

        matched_bank = False
        for stx, bstmt in candidate_bank_debits:
            if stx.id in used_bank_st_ids:
                continue
            if not _within_statement_window(stx.transaction_date, stmt):
                continue

            desc = stx.description or ""
            upper_desc = desc.upper()
            if not _issuer_compatible(desc, stmt.issuer, card_acc.name):
                continue

            hint_m = _CARD_DIGITS_RE.search(desc)
            if (
                hint_m
                and stmt.card_last4
                and hint_m.group(1) != stmt.card_last4
                and hint_m.group(1) in cc_by_last4
            ):
                continue

            raw_amt = Decimal(
                str(stx.debit_amount if (stx.debit_amount and stx.debit_amount > 0) else stx.amount)
            )
            match_reason: str | None = None
            matched_ref: str | None = None
            effective_amt = raw_amt

            # Tier 1: Exact payment reference token match (e.g. VYVTNPHT77CYGK in bank ref#)
            for ref_tok, bl in pay_refs.items():
                if ref_tok in upper_desc:
                    match_reason = "bank_statement_ref_match"
                    matched_ref = ref_tok
                    if stx.debit_amount is None and abs(raw_amt - bl["amount"]) > Decimal("100.00"):
                        effective_amt = bl["amount"]
                    break

            # Tier 2: Amount match within Rs 1 with explicit CC payment signal OR date match with next CC payment line
            if not match_reason:
                has_bank_signal = bool(_BANK_CC_PAYMENT_RE.search(desc)) or bool(
                    stmt.card_last4 and stmt.card_last4 in desc
                )
                stx_utc = _as_utc(stx.transaction_date)
                date_near_bill = any(
                    abs((stx_utc - bl["transaction_date"]).days) <= 3 for bl in bill_lines
                )
                for target_amt, reason in expected_targets:
                    if abs(raw_amt - target_amt) <= Decimal("1.00") and (
                        has_bank_signal or date_near_bill
                    ):
                        match_reason = reason
                        break

            # Tier 3: BBPS/CRED discount/rewards difference (up to Rs 50) on exact bill payment date
            if not match_reason and bill_lines:
                stx_utc = _as_utc(stx.transaction_date)
                date_near_bill = any(
                    abs((stx_utc - bl["transaction_date"]).days) <= 2 for bl in bill_lines
                )
                is_bill_pay_app = any(
                    kw in desc.lower() for kw in ("cred", "bbps", "creditcard", "credit card")
                )
                if date_near_bill and is_bill_pay_app:
                    for target_amt, _ in expected_targets:
                        if Decimal(0) < (target_amt - raw_amt) <= Decimal("50.00"):
                            match_reason = "bank_statement_bbps_payment"
                            break

            if not match_reason:
                continue

            bank_acc = all_accounts_by_id.get(bstmt.account_id) if bstmt.account_id else None
            stmt.matched_debits.append(
                MatchedCCPayment(
                    transaction_id=stx.id,
                    account_id=bank_acc.id if bank_acc else bstmt.account_id,
                    account_name=bank_acc.name if bank_acc else (bstmt.issuer or "Bank Statement"),
                    amount=effective_amt,
                    transaction_date=_as_utc(stx.transaction_date),
                    direction="debit",
                    description=desc,
                    merchant_raw=desc,
                    match_reason=match_reason,
                    confidence=0.95,
                    source_kind="bank_statement",
                    reference_number=matched_ref or stx.reference_number,
                )
            )
            used_bank_st_ids.add(stx.id)
            matched_bank = True
            break

        if not matched_bank:
            if bill_lines:
                for bl in bill_lines:
                    channel = _infer_cc_payment_channel(bl["description"], stmt.issuer)
                    stmt.matched_credits.append(
                        MatchedCCPayment(
                            transaction_id=bl["id"],
                            account_id=None,
                            account_name=channel,
                            amount=bl["amount"],
                            transaction_date=bl["transaction_date"],
                            direction="credit",
                            description=bl["description"],
                            merchant_raw=channel,
                            match_reason="cc_statement_payment_line",
                            confidence=0.90,
                            source_kind="cc_statement",
                            reference_number=bl.get("reference_number"),
                        )
                    )
            elif (
                stmt.next_statement_payments is not None
                and stmt.next_statement_payments > Decimal(0)
            ):
                stmt.matched_credits.append(
                    MatchedCCPayment(
                        transaction_id=f"summary:{stmt.statement_id}",
                        account_id=None,
                        account_name="Next Statement Summary",
                        amount=stmt.next_statement_payments,
                        transaction_date=stmt.statement_date,
                        direction="credit",
                        description="Payment confirmed by next cycle statement summary",
                        merchant_raw=None,
                        match_reason="statement_summary_payments",
                        confidence=0.85,
                        source_kind="cc_statement",
                    )
                )


def _within_statement_window(tx_dt: datetime, stmt: StatementDueRecord) -> bool:
    tx_utc = _as_utc(tx_dt)
    start = stmt.statement_date - timedelta(days=2)
    end = (
        stmt.payment_due_date + timedelta(days=15)
        if stmt.payment_due_date
        else stmt.statement_date + timedelta(days=45)
    )
    return start <= tx_utc <= end


def reconcile_credit_card_payments(
    session: Session,
    *,
    apply_classification: bool = False,
) -> CCReconciliationResult:
    """Classify credit card bill payment transactions and match them against statement due amounts."""
    cc_by_id, cc_by_last4, secondary_to_primary = _resolve_cc_accounts(session)
    statements = _load_statement_due_records(session, cc_by_id, cc_by_last4, secondary_to_primary)
    statements_by_id = {s.statement_id: s for s in statements}
    statements_by_account: dict[str, list[StatementDueRecord]] = {}
    for s in statements:
        statements_by_account.setdefault(s.account_id, []).append(s)

    cc_subcat = session.scalar(select(Subcategory).where(Subcategory.slug == "credit-card-payment"))
    cc_subcat_id = cc_subcat.id if cc_subcat else None

    # Map financial_event_id -> source account(s)
    event_accounts: dict[str, list[Account]] = {}
    all_accounts_by_id = {a.id: a for a in session.scalars(select(Account)).all()}
    for ev_id, acc_id in session.execute(
        select(Posting.event_id, Posting.account_id).where(Posting.account_id.is_not(None))
    ).all():
        acc = all_accounts_by_id.get(acc_id)
        if acc:
            event_accounts.setdefault(ev_id, []).append(acc)

    candidate_txs = session.scalars(
        select(Transaction)
        .where(
            Transaction.is_duplicate.is_(False),
            Transaction.transaction_type.notin_(["not_a_transaction", "declined"]),
        )
        .order_by(Transaction.transaction_date.asc())
    ).all()

    # Load existing transfer links so we don't duplicate TransactionLink rows when applying
    existing_links = session.scalars(
        select(TransactionLink).where(
            TransactionLink.kind.in_([LinkKind.TRANSFER.value, "transfer_to"])
        )
    ).all()
    linked_pairs = {(lnk.from_transaction_id, lnk.to_transaction_id) for lnk in existing_links}

    classified_transactions: list[dict[str, Any]] = []
    bank_payments_by_card: dict[str, list[tuple[str, datetime, Decimal, str | None, str]]] = {}

    # Track which bank debits and card credits have already been matched to a statement
    matched_debit_ids: set[str] = set()
    matched_credit_ids: set[str] = set()

    # Pass 1: Match statements (oldest -> newest) against candidate payment transactions
    for stmt in sorted(statements, key=lambda s: s.statement_date):
        if stmt.due_amount <= Decimal(0):
            continue
        card_acc = cc_by_id[stmt.account_id]
        expected_amounts: list[tuple[Decimal, str]] = [(stmt.due_amount, "exact_statement_due")]
        if stmt.next_statement_payments is not None and abs(
            stmt.next_statement_payments - stmt.due_amount
        ) > Decimal("1.00"):
            expected_amounts.append((stmt.next_statement_payments, "statement_reported_payment"))

        for tx in candidate_txs:
            tx_accs = event_accounts.get(tx.financial_event_id or "", [])
            tx_acc = tx_accs[0] if tx_accs else None
            tx_is_on_cc = any(a.id in cc_by_id for a in tx_accs)

            if tx.direction == "debit":
                if tx.id in matched_debit_ids or tx_is_on_cc:
                    continue
            elif tx.direction == "credit":
                if tx.id in matched_credit_ids:
                    continue
                if not tx_is_on_cc and not _is_cc_payment_signal(tx, cc_subcat_id):
                    continue
            else:
                continue

            if not _within_statement_window(tx.transaction_date, stmt):
                continue

            tx_text = f"{tx.description or ''} {tx.merchant_raw or ''} {tx.reference_number or ''}"
            if not _issuer_compatible(tx_text, stmt.issuer, card_acc.name):
                continue

            card_hint = _extract_card_digits_hint(tx)
            if (
                card_hint
                and stmt.card_last4
                and card_hint != stmt.card_last4
                and card_hint in cc_by_last4
            ):
                # Avoid mismatched card digits when the hint is a credit card last4
                continue

            tx_amt = Decimal(str(tx.amount))
            has_signal = _is_cc_payment_signal(tx, cc_subcat_id)
            matched_reason: str | None = None
            for target_amt, reason in expected_amounts:
                if abs(tx_amt - target_amt) <= Decimal("1.00"):
                    # Avoid false positives on small unrelated debits with no CC payment signal
                    if (
                        not has_signal
                        and tx.transaction_type != "transfer"
                        and target_amt < Decimal(1000)
                    ):
                        continue
                    matched_reason = reason
                    break

            if not matched_reason:
                continue

            confidence = 0.98 if _is_cc_payment_signal(tx, cc_subcat_id) else 0.92
            payment = MatchedCCPayment(
                transaction_id=tx.id,
                account_id=tx_acc.id if tx_acc else None,
                account_name=tx_acc.name if tx_acc else tx.account,
                amount=tx_amt,
                transaction_date=_as_utc(tx.transaction_date),
                direction=tx.direction,
                description=tx.description,
                merchant_raw=tx.merchant_raw,
                match_reason=matched_reason,
                confidence=confidence,
            )
            if tx.direction == "debit":
                stmt.matched_debits.append(payment)
                matched_debit_ids.add(tx.id)
                bank_payments_by_card.setdefault(stmt.account_id, []).append(
                    (
                        tx.id,
                        _as_utc(tx.transaction_date),
                        tx_amt,
                        stmt.statement_id,
                        tx.financial_event_id or "",
                    )
                )
            else:
                stmt.matched_credits.append(payment)
                matched_credit_ids.add(tx.id)

            classified_transactions.append(
                {
                    "transaction": tx,
                    "target_card_account_id": stmt.account_id,
                    "target_card_last4": stmt.card_last4,
                    "matched_statement_id": stmt.statement_id,
                    "match_reason": matched_reason,
                    "confidence": confidence,
                }
            )

    # Pass 2: Any remaining explicit CC-payment transactions (e.g. partial payments or payments
    # before the first statement / after latest statement with explicit card digits or issuer hint)
    for tx in candidate_txs:
        if tx.direction == "debit" and tx.id in matched_debit_ids:
            continue
        if tx.direction == "credit" and tx.id in matched_credit_ids:
            continue
        if not _is_cc_payment_signal(tx, cc_subcat_id):
            continue

        tx_accs = event_accounts.get(tx.financial_event_id or "", [])
        tx_is_on_cc = any(a.id in cc_by_id for a in tx_accs)
        if tx.direction == "debit" and tx_is_on_cc:
            continue

        target_card: Account | None = None
        card_hint = _extract_card_digits_hint(tx)
        if card_hint and card_hint in cc_by_last4:
            cand_id = secondary_to_primary.get(cc_by_last4[card_hint].id, cc_by_last4[card_hint].id)
            target_card = cc_by_id.get(cand_id)
        else:
            tx_text = f"{tx.description or ''} {tx.merchant_raw or ''}".lower()
            if "scapia" in tx_text or "federal bank" in tx_text:
                scapia_cards = [
                    a
                    for a in cc_by_id.values()
                    if a.id not in secondary_to_primary and "scapia" in a.name.lower()
                ]
                if len(scapia_cards) == 1:
                    target_card = scapia_cards[0]
            elif "magnus" in tx_text:
                magnus_cards = [a for a in cc_by_id.values() if "magnus" in a.name.lower()]
                if len(magnus_cards) == 1:
                    target_card = magnus_cards[0]
            elif "axis" in tx_text:
                axis_cards = [a for a in cc_by_id.values() if "axis" in a.name.lower()]
                if len(axis_cards) == 1:
                    target_card = axis_cards[0]

        if not target_card:
            continue

        tx_acc = tx_accs[0] if tx_accs else None
        tx_amt = Decimal(str(tx.amount))

        # Match explicit card-targeted payments (including partial payments or small cashback/rounding
        # variances > Rs 1) against the oldest open statement on that card within window.
        matched_stmt: StatementDueRecord | None = None
        for cand_stmt in sorted(
            statements_by_account.get(target_card.id, []), key=lambda s: s.statement_date
        ):
            if cand_stmt.payment_status not in ("UNPAID", "PARTIAL"):
                continue
            if not _within_statement_window(tx.transaction_date, cand_stmt):
                continue
            if (
                card_hint
                and cand_stmt.card_last4
                and card_hint != cand_stmt.card_last4
                and card_hint in cc_by_last4
            ):
                continue
            remaining_due = max(
                Decimal(0),
                cand_stmt.due_amount - cand_stmt.paid_amount - cand_stmt.in_cycle_credits,
            )
            if remaining_due <= Decimal(0) or tx_amt > remaining_due + Decimal("1.00"):
                continue
            matched_stmt = cand_stmt
            break

        matched_stmt_id = matched_stmt.statement_id if matched_stmt else None
        if matched_stmt is not None:
            remaining_before = max(
                Decimal(0),
                matched_stmt.due_amount - matched_stmt.paid_amount - matched_stmt.in_cycle_credits,
            )
            reason = (
                "explicit_card_payment_partial"
                if tx_amt + Decimal("1.00") < remaining_before
                else "explicit_card_payment_matched"
            )
            payment_rec = MatchedCCPayment(
                transaction_id=tx.id,
                account_id=tx_acc.id if tx_acc else None,
                account_name=tx_acc.name if tx_acc else tx.account,
                amount=tx_amt,
                transaction_date=_as_utc(tx.transaction_date),
                direction=tx.direction,
                description=tx.description,
                merchant_raw=tx.merchant_raw,
                match_reason=reason,
                confidence=0.94,
            )
            if tx.direction == "debit":
                matched_stmt.matched_debits.append(payment_rec)
            else:
                matched_stmt.matched_credits.append(payment_rec)
        else:
            reason = "explicit_card_payment_signal"

        if tx.direction == "debit":
            bank_payments_by_card.setdefault(target_card.id, []).append(
                (
                    tx.id,
                    _as_utc(tx.transaction_date),
                    tx_amt,
                    matched_stmt_id,
                    tx.financial_event_id or "",
                )
            )
            matched_debit_ids.add(tx.id)
        else:
            matched_credit_ids.add(tx.id)

        classified_transactions.append(
            {
                "transaction": tx,
                "target_card_account_id": target_card.id,
                "target_card_last4": target_card.card_last4,
                "matched_statement_id": matched_stmt_id,
                "match_reason": reason,
                "confidence": 0.94 if matched_stmt_id else 0.90,
            }
        )

    # Fallback Pass 3: Find historical payment sources across BANK_ACCOUNT statements & next CC statement
    _match_statement_history_payments(
        session=session,
        statements=statements,
        cc_by_id=cc_by_id,
        cc_by_last4=cc_by_last4,
        all_accounts_by_id=all_accounts_by_id,
    )

    if apply_classification:
        cat_id, sub_id = resolve_category_ids(
            session, category_slug="transfers", subcategory_slug="credit-card-payment"
        )
        for item in classified_transactions:
            tx: Transaction = item["transaction"]
            tx.is_transfer = True
            tx.excludes_from_spending = True
            tx.transaction_type = TransactionType.TRANSFER.value
            if cat_id and not tx.user_verified:
                tx.category_id = cat_id
                tx.subcategory_id = sub_id
                tx.classification_source = "rule"
                tx.classification_confidence = float(item["confidence"])
                tx.needs_review = False
            elif cat_id and tx.category_id is None:
                tx.category_id = cat_id
                tx.subcategory_id = sub_id

            signals = dict(tx.classification_signals or {})
            signals.update(
                {
                    "cc_payment_classifier": item["match_reason"],
                    "target_card_account_id": item["target_card_account_id"],
                    "target_card_last4": item["target_card_last4"],
                    "matched_statement_id": item["matched_statement_id"],
                }
            )
            tx.classification_signals = signals
            extra = dict(tx.extra_json or {})
            extra["target_card_account_id"] = item["target_card_account_id"]
            extra["matched_statement_id"] = item["matched_statement_id"]
            tx.extra_json = extra
            tx.updated_at = utcnow()

            # Relink unmatched-bucket card payment receipts (e.g. Scapia "Bill payment successful!"
            # on Default Cash Account) onto the target credit card account for visibility.
            if tx.direction == "credit" and tx.financial_event_id:
                target_card = cc_by_id.get(item["target_card_account_id"])
                if target_card:
                    acc_postings = session.scalars(
                        select(Posting).where(
                            Posting.event_id == tx.financial_event_id,
                            Posting.account_id.is_not(None),
                        )
                    ).all()
                    for p in acc_postings:
                        curr_acc = all_accounts_by_id.get(p.account_id)
                        if curr_acc and curr_acc.account_type.upper() == "CASH":
                            p.account_id = target_card.id
                            tx.card = target_card.card_last4
                            tx.account = (
                                f"{target_card.name} (XX{target_card.card_last4})"
                                if target_card.card_last4
                                else target_card.name
                            )

        # Pair bank debit <-> card receipt for the same statement when both exist in transactions table
        for stmt in statements:
            for deb in stmt.matched_debits:
                if deb.source_kind != "transaction":
                    continue
                for cred in stmt.matched_credits:
                    if cred.source_kind != "transaction":
                        continue
                    if (
                        abs(deb.amount - cred.amount) <= Decimal("1.00")
                        and abs((deb.transaction_date - cred.transaction_date).days) <= 4
                        and (deb.transaction_id, cred.transaction_id) not in linked_pairs
                    ):
                        session.add(
                            TransactionLink(
                                from_transaction_id=deb.transaction_id,
                                to_transaction_id=cred.transaction_id,
                                kind=LinkKind.TRANSFER.value,
                                confidence=0.98,
                                notes=(
                                    f"Matched CC payment ₹{deb.amount:,.2f} "
                                    f"for statement {stmt.statement_date.date()}"
                                ),
                            )
                        )
                        linked_pairs.add((deb.transaction_id, cred.transaction_id))
        session.flush()

    return CCReconciliationResult(
        statements=statements,
        statements_by_id=statements_by_id,
        statements_by_account=statements_by_account,
        classified_transactions=classified_transactions,
        bank_payments_by_card=bank_payments_by_card,
    )


def _typical_day_of_month(dates: list[datetime]) -> int:
    """Return the modal day-of-month across chronological dates, breaking ties by most recent."""
    counts = Counter(dt.day for dt in dates)
    best_count = max(counts.values())
    # dates are sorted newest-first, so first occurrence of a tied day is most recent
    for dt in dates:
        if counts[dt.day] == best_count:
            return dt.day
    return dates[0].day


def _collect_cc_statements_by_card(
    session: Session,
    cc_by_id: dict[str, Account],
    cc_by_last4: dict[str, Account],
    secondary_to_primary: dict[str, str],
) -> tuple[
    dict[str, dict[tuple[int, int], tuple[CreditCardStatement, datetime, str | None]]],
    dict[str, StatementSummary],
]:
    """Group non-excluded CREDIT_CARD statements by primary card account_id and (year, month)."""
    stmts = session.scalars(
        select(CreditCardStatement).where(
            CreditCardStatement.statement_type == "CREDIT_CARD",
            CreditCardStatement.status.notin_(["INVALID_PDF", "NOT_A_STATEMENT"]),
        )
    ).all()
    if not stmts:
        return {}, {}

    stmt_ids = [s.id for s in stmts]
    stmt_accounts_map: dict[str, list[StatementAccount]] = {}
    for sa in session.scalars(
        select(StatementAccount).where(StatementAccount.statement_id.in_(stmt_ids))
    ).all():
        stmt_accounts_map.setdefault(sa.statement_id, []).append(sa)

    summaries: dict[str, StatementSummary] = {
        sm.statement_id: sm
        for sm in session.scalars(
            select(StatementSummary).where(StatementSummary.statement_id.in_(stmt_ids))
        ).all()
    }

    by_card_month: dict[
        str, dict[tuple[int, int], tuple[CreditCardStatement, datetime, str | None]]
    ] = {}
    for stmt in stmts:
        acc_id, card4 = _resolve_statement_card_account(
            stmt,
            stmt_accounts_map.get(stmt.id, []),
            cc_by_id,
            cc_by_last4,
            secondary_to_primary,
        )
        if not acc_id:
            continue
        acc = cc_by_id.get(acc_id)
        if not acc or (acc.status or "active") == "closed":
            continue
        anchor_dt = stmt.statement_date or stmt.statement_period_end or stmt.email_received_at
        if anchor_dt is None:
            continue
        anchor_utc = _as_utc(anchor_dt)
        ym = (anchor_utc.year, anchor_utc.month)
        card_months = by_card_month.setdefault(acc_id, {})
        existing = card_months.get(ym)
        if existing is None or (existing[0].status != "VALIDATED" and stmt.status == "VALIDATED"):
            card_months[ym] = (stmt, anchor_utc, card4)

    return by_card_month, summaries


_CYCLE_METADATA_SOURCE_KEY = "statement_inferred_cycle_fields"


def _sync_statement_inferred_cycle_fields(
    account: Account,
    records: list[tuple[CreditCardStatement, datetime, str | None]],
    *,
    overwrite: bool,
) -> bool:
    """Refresh statement-derived cycle fields without overwriting manual account settings."""
    if not records:
        return False

    start_dates = [
        _as_utc(stmt.statement_period_start)
        for stmt, _, _ in records
        if stmt.statement_period_start
    ]
    end_dates = [
        _as_utc(stmt.statement_period_end) for stmt, _, _ in records if stmt.statement_period_end
    ]
    release_dates = [anchor for _, anchor, _ in records]
    due_dates = [_as_utc(stmt.payment_due_date) for stmt, _, _ in records if stmt.payment_due_date]
    inferred = (
        ("billing_cycle_start_day", _typical_day_of_month(start_dates) if start_dates else None),
        ("billing_cycle_end_day", _typical_day_of_month(end_dates) if end_dates else None),
        ("statement_release_day", _typical_day_of_month(release_dates) if release_dates else None),
        ("payment_due_day", _typical_day_of_month(due_dates) if due_dates else None),
    )

    metadata = dict(account.metadata_json or {})
    inferred_sources = dict(metadata.get(_CYCLE_METADATA_SOURCE_KEY) or {})
    metadata_changed = False
    changed = False
    for field_name, value in inferred:
        if value is None:
            continue
        current = getattr(account, field_name)
        previous_inferred = inferred_sources.get(field_name)
        is_auto_managed = previous_inferred is not None and current == previous_inferred

        if current is not None and not overwrite and not is_auto_managed:
            if previous_inferred is not None:
                inferred_sources.pop(field_name, None)
                metadata_changed = True
            continue

        if current != value:
            setattr(account, field_name, value)
            changed = True
        if inferred_sources.get(field_name) != value:
            inferred_sources[field_name] = value
            metadata_changed = True

    if inferred_sources:
        metadata[_CYCLE_METADATA_SOURCE_KEY] = inferred_sources
    elif _CYCLE_METADATA_SOURCE_KEY in metadata:
        metadata.pop(_CYCLE_METADATA_SOURCE_KEY)
        metadata_changed = True
    if metadata_changed:
        account.metadata_json = metadata
        changed = True
    return changed


def sync_credit_card_core_records(
    session: Session,
    *,
    account_ids: set[str] | None = None,
    overwrite: bool = False,
    recon: CCReconciliationResult | None = None,
) -> int:
    """Refresh card cycle metadata from statements and last-payment dates from matched payments."""
    cc_by_id, cc_by_last4, secondary_to_primary = _resolve_cc_accounts(session)
    if not cc_by_id:
        return 0

    by_card_month, _ = _collect_cc_statements_by_card(
        session, cc_by_id, cc_by_last4, secondary_to_primary
    )
    if recon is None:
        recon = reconcile_credit_card_payments(session, apply_classification=False)

    cc_subcat = session.scalar(select(Subcategory).where(Subcategory.slug == "credit-card-payment"))
    cc_subcat_id = cc_subcat.id if cc_subcat else None

    primary_to_secondaries: dict[str, list[str]] = defaultdict(list)
    for sec_id, prim_id in secondary_to_primary.items():
        primary_to_secondaries[prim_id].append(sec_id)

    # A combined statement can explicitly cover supplementary cards. Keep those cards'
    # edit fields in sync with the statement while keeping release-calendar schedules
    # grouped under the primary account.
    statement_records = {
        stmt.id: (primary_id, record)
        for primary_id, month_map in by_card_month.items()
        for record in month_map.values()
        for stmt in [record[0]]
    }
    secondary_statement_ids: dict[str, set[str]] = defaultdict(set)
    if statement_records:
        statement_accounts = session.scalars(
            select(StatementAccount).where(
                StatementAccount.statement_id.in_(list(statement_records))
            )
        ).all()
        for statement_account in statement_accounts:
            linked_id = statement_account.linked_account_id
            if linked_id not in cc_by_id and statement_account.account_identifier:
                linked = cc_by_last4.get(statement_account.account_identifier.strip())
                linked_id = linked.id if linked else None
            if linked_id in secondary_to_primary:
                secondary_statement_ids[linked_id].add(statement_account.statement_id)

    target_primary_ids = (
        {secondary_to_primary.get(account_id, account_id) for account_id in account_ids}
        if account_ids is not None
        else None
    )

    # Also check direct credit card payment transactions posted to each card
    card_credit_dates: dict[str, list[datetime]] = {}
    credit_rows = session.execute(
        select(Posting.account_id, Transaction)
        .join(Transaction, Transaction.financial_event_id == Posting.event_id)
        .where(
            Posting.account_id.in_(list(cc_by_id.keys())),
            Posting.direction == "credit",
            Transaction.direction == "credit",
            Transaction.transaction_type.notin_(["not_a_transaction", "declined"]),
            Transaction.is_duplicate.is_(False),
        )
    ).all()
    for p_acc_id, tx in credit_rows:
        if (
            tx.transaction_type == "transfer"
            or (cc_subcat_id and tx.subcategory_id == cc_subcat_id)
            or _is_cc_payment_signal(tx, cc_subcat_id)
        ):
            prim_id = secondary_to_primary.get(p_acc_id, p_acc_id)
            card_credit_dates.setdefault(prim_id, []).append(_as_utc(tx.transaction_date))

    updated_count = 0
    for acc_id, acc in cc_by_id.items():
        if acc_id in secondary_to_primary:
            continue
        if (acc.status or "active") == "closed":
            continue
        if target_primary_ids is not None and acc_id not in target_primary_ids:
            continue

        changed = False
        month_map = by_card_month.get(acc_id, {})
        records = sorted(month_map.values(), key=lambda item: item[1], reverse=True)
        changed |= _sync_statement_inferred_cycle_fields(acc, records, overwrite=overwrite)

        payment_dates: list[datetime] = list(card_credit_dates.get(acc_id, []))
        for st_rec in recon.statements_by_account.get(acc_id, []):
            for pay in st_rec.all_matched_payments:
                payment_dates.append(_as_utc(pay.transaction_date))
            for line in st_rec.next_statement_payment_lines:
                if line.get("transaction_date"):
                    payment_dates.append(_as_utc(line["transaction_date"]))
        for _, bp_dt, _, _, _ in recon.bank_payments_by_card.get(acc_id, []):
            payment_dates.append(_as_utc(bp_dt))

        latest_pay_dt = max(payment_dates, default=None)
        if latest_pay_dt is not None:
            current_last_pay = _as_utc(acc.last_payment_date) if acc.last_payment_date else None
            if (
                overwrite or current_last_pay is None or latest_pay_dt > current_last_pay
            ) and current_last_pay != latest_pay_dt:
                acc.last_payment_date = latest_pay_dt
                changed = True

        if changed:
            updated_count += 1

        for secondary_id in primary_to_secondaries.get(acc_id, []):
            secondary = cc_by_id[secondary_id]
            if (secondary.status or "active") == "closed":
                continue
            shared_statement_ids = secondary_statement_ids.get(secondary_id, set())
            if not shared_statement_ids:
                continue
            shared_records = [record for record in records if record[0].id in shared_statement_ids]
            if not shared_records:
                continue

            secondary_changed = _sync_statement_inferred_cycle_fields(
                secondary, shared_records, overwrite=overwrite
            )
            secondary_payment_dates: list[datetime] = []
            for st_rec in recon.statements_by_account.get(acc_id, []):
                if st_rec.statement_id not in shared_statement_ids:
                    continue
                secondary_payment_dates.extend(
                    _as_utc(payment.transaction_date) for payment in st_rec.all_matched_payments
                )
                secondary_payment_dates.extend(
                    _as_utc(line["transaction_date"])
                    for line in st_rec.next_statement_payment_lines
                    if line.get("transaction_date")
                )
            for _, payment_date, _, statement_id, _ in recon.bank_payments_by_card.get(acc_id, []):
                if statement_id in shared_statement_ids:
                    secondary_payment_dates.append(_as_utc(payment_date))

            latest_secondary_payment = max(secondary_payment_dates, default=None)
            if latest_secondary_payment is not None:
                current_last_payment = (
                    _as_utc(secondary.last_payment_date) if secondary.last_payment_date else None
                )
                if (
                    overwrite
                    or current_last_payment is None
                    or latest_secondary_payment > current_last_payment
                ) and current_last_payment != latest_secondary_payment:
                    secondary.last_payment_date = latest_secondary_payment
                    secondary_changed = True
            if secondary_changed:
                updated_count += 1

    return updated_count


def compute_statement_release_schedules(
    session: Session,
    target_year: int,
    target_month: int,
) -> list[dict[str, Any]]:
    """Infer each active credit card's typical monthly statement release day and status for (target_year, target_month)."""
    cc_by_id, cc_by_last4, secondary_to_primary = _resolve_cc_accounts(session)
    if not cc_by_id:
        return []

    by_card_month, summaries = _collect_cc_statements_by_card(
        session, cc_by_id, cc_by_last4, secondary_to_primary
    )

    candidate_ids = set(by_card_month.keys())
    for acc_id, acc in cc_by_id.items():
        if acc_id in secondary_to_primary:
            continue
        if (acc.status or "active") == "closed":
            continue
        if acc.statement_release_day is not None:
            candidate_ids.add(acc_id)

    if not candidate_ids:
        return []

    last_dom = calendar.monthrange(target_year, target_month)[1]
    schedules: list[dict[str, Any]] = []

    for acc_id in candidate_ids:
        acc = cc_by_id[acc_id]
        month_map = by_card_month.get(acc_id, {})
        records = sorted(month_map.values(), key=lambda item: item[1], reverse=True)
        anchor_dates = [item[1] for item in records]
        inferred_day = _typical_day_of_month(anchor_dates) if anchor_dates else None
        typical_day = acc.statement_release_day or inferred_day
        if typical_day is None:
            continue

        email_dates = [
            _as_utc(item[0].email_received_at)
            for item in records
            if item[0].email_received_at is not None
        ]
        typical_email_day = _typical_day_of_month(email_dates) if email_dates else None

        expected_day = min(typical_day, last_dom)
        expected_date = datetime(target_year, target_month, expected_day, tzinfo=UTC)

        latest_stmt = records[0][0] if records else None
        latest_dt = records[0][1] if records else None
        latest_card4 = records[0][2] if records else None
        period_entry = month_map.get((target_year, target_month))
        period_stmt = period_entry[0] if period_entry else None
        period_dt = period_entry[1] if period_entry else None

        total_due: float | None = None
        if period_stmt is not None:
            sm = summaries.get(period_stmt.id)
            raw_due = (
                sm.total_due if (sm and sm.total_due is not None) else period_stmt.total_amount_due
            )
            if raw_due is not None:
                total_due = float(raw_due)

        schedules.append(
            {
                "account_id": acc.id,
                "account_name": acc.name,
                "issuer": (latest_stmt.issuer or "").upper() if latest_stmt else "",
                "card_last4": acc.card_last4 or latest_card4,
                "typical_day": typical_day,
                "typical_email_day": typical_email_day,
                "expected_day": expected_day,
                "expected_date": expected_date.isoformat(),
                "statement_count": len(records),
                "released_in_period": period_stmt is not None,
                "statement_id": period_stmt.id if period_stmt else None,
                "actual_date": period_dt.isoformat() if period_dt else None,
                "actual_day": period_dt.day if period_dt else None,
                "email_received_date": (
                    _as_utc(period_stmt.email_received_at).isoformat()
                    if (period_stmt and period_stmt.email_received_at)
                    else None
                ),
                "total_due": total_due,
                "last_statement_date": latest_dt.isoformat() if latest_dt else None,
                "billing_cycle_start_day": acc.billing_cycle_start_day,
                "billing_cycle_end_day": acc.billing_cycle_end_day,
                "payment_due_day": acc.payment_due_day,
                "last_payment_date": (
                    _as_utc(acc.last_payment_date).isoformat() if acc.last_payment_date else None
                ),
            }
        )

    schedules.sort(key=lambda item: (item["expected_day"], item["account_name"].lower()))
    return schedules


def _shift_year_month(year: int, month: int, delta_months: int) -> tuple[int, int]:
    idx = (year * 12 + (month - 1)) + delta_months
    return idx // 12, (idx % 12) + 1


def resolve_billing_cycle_window(
    start_day: int | None,
    end_day: int | None,
    as_of: date | datetime,
) -> tuple[datetime, datetime, bool]:
    """Return (cycle_start, cycle_end, cycle_configured) in UTC for a card's billing cycle as of `as_of`."""
    ref = as_of.date() if isinstance(as_of, datetime) else as_of
    configured = start_day is not None or end_day is not None

    if start_day is None and end_day is None:
        s_day = 1
        e_day = 31
    elif start_day is not None and end_day is None:
        s_day = start_day
        e_day = 31 if start_day == 1 else start_day - 1
    elif start_day is None and end_day is not None:
        e_day = end_day
        s_day = 1 if end_day >= 28 else end_day + 1
    else:
        assert start_day is not None and end_day is not None
        s_day = start_day
        e_day = end_day

    if s_day <= e_day:
        y, m = ref.year, ref.month
        cur_last = calendar.monthrange(y, m)[1]
        clamped_start = min(s_day, cur_last)
        clamped_end = min(e_day, cur_last)
        if ref.day < clamped_start:
            y, m = _shift_year_month(y, m, -1)
        elif ref.day > clamped_end:
            y, m = _shift_year_month(y, m, 1)
        last_dom = calendar.monthrange(y, m)[1]
        c_start = datetime(y, m, min(s_day, last_dom), 0, 0, 0, tzinfo=UTC)
        c_end = datetime(y, m, min(e_day, last_dom), 23, 59, 59, tzinfo=UTC)
        return c_start, c_end, configured

    # Wrap-around cycle across month boundary (e.g. 12th -> 10th, or 21st -> 20th)
    if ref.day <= e_day:
        sy, sm = _shift_year_month(ref.year, ref.month, -1)
        ey, em = ref.year, ref.month
    else:
        sy, sm = ref.year, ref.month
        ey, em = _shift_year_month(ref.year, ref.month, 1)

    s_last = calendar.monthrange(sy, sm)[1]
    e_last = calendar.monthrange(ey, em)[1]
    c_start = datetime(sy, sm, min(s_day, s_last), 0, 0, 0, tzinfo=UTC)
    c_end = datetime(ey, em, min(e_day, e_last), 23, 59, 59, tzinfo=UTC)
    return c_start, c_end, configured


def compute_card_cycle_spend(
    session: Session,
    *,
    account_ids: list[str],
    cycle_start: datetime,
    cycle_end: datetime,
) -> tuple[Decimal, int]:
    """Compute net credit card purchase spend (debits minus refunds, excluding bill payments) in [cycle_start, cycle_end]."""
    from mymonee.db.models import FinancialEvent

    if not account_ids:
        return Decimal(0), 0

    rows = session.execute(
        select(
            Posting.event_id,
            Posting.direction,
            Posting.amount,
            Transaction.transaction_type,
            Transaction.is_refund,
        )
        .join(FinancialEvent, FinancialEvent.id == Posting.event_id)
        .join(Transaction, Transaction.financial_event_id == Posting.event_id)
        .where(
            Posting.account_id.in_(account_ids),
            FinancialEvent.event_date >= cycle_start,
            FinancialEvent.event_date <= cycle_end,
            Transaction.transaction_type.notin_(["not_a_transaction", "declined", "transfer"]),
            Transaction.is_duplicate.is_(False),
        )
    ).all()

    debits = Decimal(0)
    refunds = Decimal(0)
    debit_events: set[str] = set()

    for ev_id, p_dir, p_amt, tx_type, is_refund in rows:
        amt = abs(Decimal(str(p_amt or 0)))
        if amt <= 0:
            continue
        direction = str(p_dir).lower()
        t_type = str(tx_type or "").lower()
        if direction == "debit" and t_type not in ("refund", "reversal"):
            debits += amt
            debit_events.add(ev_id)
        elif direction == "credit" and (is_refund or t_type in ("refund", "reversal")):
            refunds += amt

    return max(Decimal(0), debits - refunds), len(debit_events)


def _project_statement_emi_amount(
    session: Session,
    *,
    records: list[tuple[CreditCardStatement, datetime, str | None]],
    account_ids: list[str],
    cycle_start: datetime,
    cycle_end: datetime,
    as_of: datetime,
) -> tuple[Decimal, int]:
    """Estimate unposted next-cycle EMI installments from the latest parsed statement."""
    from mymonee.statements.emi import parse_emi_details

    latest_statement_rows: list[StatementTransaction] = []
    for statement, anchor, _ in records:
        if anchor > as_of:
            continue
        rows = session.scalars(
            select(StatementTransaction)
            .where(StatementTransaction.statement_id == statement.id)
            .order_by(StatementTransaction.transaction_date.asc())
        ).all()
        if rows:
            latest_statement_rows = rows
            break

    if not latest_statement_rows:
        return Decimal(0), 0

    # Only use plans observed in this card's latest parsed statement. Older incomplete
    # statement history is not enough evidence that another installment is still due.
    plans: dict[str, dict[str, Any]] = {}
    for row in latest_statement_rows:
        emi = parse_emi_details(row.description)
        if not emi:
            continue
        reference = str(emi["ref_id"] or "").strip().upper()
        merchant = str(emi["merchant"] or "").strip().lower()
        tenure = int(emi["tenure"])
        plan_key = f"{reference or merchant}:{tenure}"
        installment = int(emi["installment"])
        plan = plans.get(plan_key)
        if plan is None or installment > plan["installment"]:
            plan = {
                "installment": installment,
                "tenure": tenure,
                "reference": reference,
                "merchant": merchant,
                "principal": Decimal(0),
                "interest": Decimal(0),
            }
            plans[plan_key] = plan
        if installment != plan["installment"]:
            continue
        amount = Decimal(str(row.amount or 0))
        if emi["type"] == "PRINCIPAL":
            plan["principal"] = amount
        elif emi["type"] == "INTEREST":
            plan["interest"] = amount

    expected_by_plan: dict[str, dict[str, Any]] = {}
    for plan_key, plan in plans.items():
        if plan["installment"] >= plan["tenure"]:
            continue
        amount = plan["principal"] + plan["interest"]
        if amount <= 0:
            continue
        expected_by_plan[plan_key] = {
            "installment": plan["installment"] + 1,
            "tenure": plan["tenure"],
            "amount": amount,
            "principal": Decimal(0),
            "interest": Decimal(0),
        }

    if not expected_by_plan:
        return Decimal(0), 0

    current_cycle_transactions = session.scalars(
        select(Transaction)
        .distinct()
        .join(FinancialEvent, FinancialEvent.id == Transaction.financial_event_id)
        .join(Posting, Posting.event_id == FinancialEvent.id)
        .where(
            Posting.account_id.in_(account_ids),
            Posting.direction == "debit",
            FinancialEvent.event_date >= cycle_start,
            FinancialEvent.event_date <= cycle_end,
            Transaction.direction == "debit",
            Transaction.is_duplicate.is_(False),
            Transaction.transaction_type.notin_(["not_a_transaction", "declined", "transfer"]),
        )
    ).all()

    for transaction in current_cycle_transactions:
        emi = parse_emi_details(transaction.description or "")
        if not emi:
            continue
        reference = str(emi["ref_id"] or "").strip().upper()
        merchant = str(emi["merchant"] or "").strip().lower()
        plan_key = f"{reference or merchant}:{int(emi['tenure'])}"
        expected = expected_by_plan.get(plan_key)
        if not expected or int(emi["installment"]) != expected["installment"]:
            continue
        amount = Decimal(str(transaction.amount or 0))
        if emi["type"] == "PRINCIPAL":
            expected["principal"] = amount
        elif emi["type"] == "INTEREST":
            expected["interest"] = amount

    forecast = Decimal(0)
    forecast_count = 0
    for expected in expected_by_plan.values():
        posted_amount = expected["principal"] + expected["interest"]
        missing_amount = max(Decimal(0), expected["amount"] - posted_amount)
        if missing_amount > 0:
            forecast += missing_amount
            forecast_count += 1
    return forecast, forecast_count


_FUEL_MERCHANT_RE = re.compile(
    r"\b(?:fuel|fuels|petrol|petroleum|hpcl|iocl|bpcl|indian\s*oil|bharat\s*petro|filling|shell|nayara|green\s*gas)\b",
    re.IGNORECASE,
)
_FUEL_WAIVER_TEXT_RE = re.compile(
    r"(?:fuel.*(?:rebate|waiver|surcharge)|(?:surcharge|rebate).*waiver)",
    re.IGNORECASE,
)
_TWO_DEC = Decimal("0.01")


def _q2(value: Decimal) -> Decimal:
    return value.quantize(_TWO_DEC, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class FuelRebatePolicy:
    """Empirically verified credit card fuel surcharge & rebate schedule."""

    name: str
    assumed_surcharge_rate: Decimal
    rebate_rate_of_billed: Decimal
    full_surcharge_waiver: bool = False
    min_billed_amount: Decimal | None = None
    max_billed_amount: Decimal | None = None


_AXIS_FUEL_POLICY = FuelRebatePolicy(
    name="Axis Fuel Rebate (0.989% on ₹400–₹4,000)",
    assumed_surcharge_rate=Decimal("0.0118"),
    rebate_rate_of_billed=Decimal("0.0098901"),
    full_surcharge_waiver=False,
    min_billed_amount=Decimal("400.00"),
    max_billed_amount=Decimal("4000.00"),
)
_SCAPIA_FUEL_POLICY = FuelRebatePolicy(
    name="Scapia Fuel Surcharge Waiver (100%)",
    assumed_surcharge_rate=Decimal("0.0118"),
    rebate_rate_of_billed=Decimal("0.011662"),
    full_surcharge_waiver=True,
)


def resolve_card_fuel_policy(account: Account) -> FuelRebatePolicy | None:
    """Return the issuer fuel surcharge rebate policy for a credit card account, if verified."""
    hint = (account.name or "").lower()
    if "axis" in hint:
        return _AXIS_FUEL_POLICY
    if "scapia" in hint or "federal" in hint:
        return _SCAPIA_FUEL_POLICY
    return None


def _project_fuel_rebate_adjustments(
    session: Session,
    *,
    account: Account,
    account_ids: list[str],
    records: list[tuple[CreditCardStatement, datetime, str | None]],
    cycle_start: datetime,
    cycle_end: datetime,
    as_of: datetime,
) -> dict[str, Any]:
    """Estimate unbilled fuel surcharges minus expected rebates/waivers for unmatched POS fuel debits."""
    zero = {
        "projected_fuel_surcharge": Decimal(0),
        "projected_fuel_rebate": Decimal(0),
        "projected_fuel_net_adjustment": Decimal(0),
        "projected_fuel_tx_count": 0,
    }
    policy = resolve_card_fuel_policy(account)
    if policy is None or not account_ids:
        return zero

    latest_anchor: datetime | None = None
    for _, anchor, _ in records:
        if anchor <= as_of:
            latest_anchor = anchor
            break

    if latest_anchor is not None:
        window_start = datetime(
            latest_anchor.year, latest_anchor.month, latest_anchor.day, tzinfo=UTC
        ) + timedelta(days=1)
    else:
        window_start = cycle_start
    window_end = max(cycle_end, as_of)

    fuel_cat_id = session.scalar(select(Category.id).where(Category.slug == "fuel"))

    rows = session.execute(
        select(Transaction, FinancialEvent.event_date)
        .distinct()
        .join(FinancialEvent, FinancialEvent.id == Transaction.financial_event_id)
        .join(Posting, Posting.event_id == FinancialEvent.id)
        .where(
            Posting.account_id.in_(account_ids),
            Posting.direction == "debit",
            Transaction.direction == "debit",
            Transaction.is_duplicate.is_(False),
            Transaction.source != "statement",
            Transaction.transaction_type.notin_(
                ["not_a_transaction", "declined", "transfer", "refund", "reversal"]
            ),
            FinancialEvent.event_date >= window_start,
            FinancialEvent.event_date <= window_end,
        )
        .order_by(FinancialEvent.event_date.asc())
    ).all()

    candidate_txs: list[tuple[Transaction, datetime]] = []
    for tx, ev_dt in rows:
        is_fuel_cat = bool(fuel_cat_id and tx.category_id == fuel_cat_id)
        text = f"{tx.merchant_raw or ''} {tx.description or ''}"
        is_uncat_fuel = tx.category_id is None and bool(_FUEL_MERCHANT_RE.search(text))
        if is_fuel_cat or is_uncat_fuel:
            candidate_txs.append((tx, _as_utc(ev_dt)))

    if not candidate_txs:
        return zero

    matched_ids = set(
        session.scalars(
            select(StatementTransaction.matched_transaction_id).where(
                StatementTransaction.matched_transaction_id.in_([tx.id for tx, _ in candidate_txs])
            )
        ).all()
    )
    unbilled_fuels = [(tx, dt) for tx, dt in candidate_txs if tx.id not in matched_ids]
    if not unbilled_fuels:
        return zero

    # Collect already-posted fuel rebate/waiver credits in this window (e.g. Scapia waiver emails)
    credit_rows = session.execute(
        select(Transaction, FinancialEvent.event_date)
        .distinct()
        .join(FinancialEvent, FinancialEvent.id == Transaction.financial_event_id)
        .join(Posting, Posting.event_id == FinancialEvent.id)
        .where(
            Posting.account_id.in_(account_ids),
            Posting.direction == "credit",
            Transaction.is_duplicate.is_(False),
            Transaction.transaction_type.notin_(["not_a_transaction", "declined", "transfer"]),
            FinancialEvent.event_date >= window_start,
            FinancialEvent.event_date <= window_end + timedelta(days=6),
        )
        .order_by(FinancialEvent.event_date.asc())
    ).all()

    posted_waivers: list[tuple[datetime, Decimal]] = []
    for cr_tx, cr_dt in credit_rows:
        if not (cr_tx.is_refund or str(cr_tx.transaction_type).lower() in ("refund", "reversal")):
            continue
        cr_text = f"{cr_tx.merchant_raw or ''} {cr_tx.description or ''}"
        if _FUEL_WAIVER_TEXT_RE.search(cr_text):
            posted_waivers.append((_as_utc(cr_dt), abs(Decimal(str(cr_tx.amount or 0)))))

    used_waivers: set[int] = set()
    total_surcharge = Decimal(0)
    total_rebate = Decimal(0)
    total_net = Decimal(0)

    for tx, tx_dt in unbilled_fuels:
        pos_amt = abs(Decimal(str(tx.amount or 0)))
        if pos_amt <= 0:
            continue

        est_surcharge = _q2(pos_amt * policy.assumed_surcharge_rate)
        est_billed = pos_amt + est_surcharge

        eligible = True
        if policy.min_billed_amount is not None and est_billed < policy.min_billed_amount:
            eligible = False
        if policy.max_billed_amount is not None and est_billed > policy.max_billed_amount:
            eligible = False

        if not eligible:
            expected_rebate = Decimal("0.00")
        elif policy.full_surcharge_waiver:
            expected_rebate = est_surcharge
        else:
            expected_rebate = _q2(est_billed * policy.rebate_rate_of_billed)

        already_posted = Decimal("0.00")
        if expected_rebate > 0 and posted_waivers:
            best_idx: int | None = None
            for w_idx, (w_dt, w_amt) in enumerate(posted_waivers):
                if w_idx in used_waivers:
                    continue
                delta_days = (w_dt.date() - tx_dt.date()).days
                if 0 <= delta_days <= 6 and abs(w_amt - expected_rebate) <= max(
                    Decimal("2.00"), expected_rebate * Decimal("0.25")
                ):
                    best_idx = w_idx
                    break
            if best_idx is not None:
                used_waivers.add(best_idx)
                already_posted = posted_waivers[best_idx][1]

        pending_rebate = max(Decimal("0.00"), expected_rebate - already_posted)
        total_surcharge += est_surcharge
        total_rebate += expected_rebate
        total_net += est_surcharge - pending_rebate

    return {
        "projected_fuel_surcharge": total_surcharge,
        "projected_fuel_rebate": total_rebate,
        "projected_fuel_net_adjustment": total_net,
        "projected_fuel_tx_count": len(unbilled_fuels),
    }


def compute_credit_card_cycle_metrics(
    session: Session,
    *,
    as_of: datetime | None = None,
    recon: CCReconciliationResult | None = None,
) -> dict[str, dict[str, Any]]:
    """Compute running billing-cycle spend and effective cycle/release/due metadata per active primary CC account."""
    cc_by_id, cc_by_last4, secondary_to_primary = _resolve_cc_accounts(session)
    if not cc_by_id:
        return {}

    primary_to_secondaries: dict[str, list[str]] = {}
    for sec_id, prim_id in secondary_to_primary.items():
        primary_to_secondaries.setdefault(prim_id, []).append(sec_id)

    by_card_month, _ = _collect_cc_statements_by_card(
        session, cc_by_id, cc_by_last4, secondary_to_primary
    )
    if recon is None:
        recon = reconcile_credit_card_payments(session, apply_classification=False)

    ref_dt = _as_utc(as_of) if as_of is not None else datetime.now(UTC)
    metrics: dict[str, dict[str, Any]] = {}

    for acc_id, acc in cc_by_id.items():
        if acc_id in secondary_to_primary or (acc.status or "active") == "closed":
            continue

        month_map = by_card_month.get(acc_id, {})
        records = sorted(month_map.values(), key=lambda item: item[1], reverse=True)

        start_dates = sorted(
            [_as_utc(s.statement_period_start) for s, _, _ in records if s.statement_period_start],
            reverse=True,
        )
        end_dates = sorted(
            [_as_utc(s.statement_period_end) for s, _, _ in records if s.statement_period_end],
            reverse=True,
        )
        release_dates = [dt for _, dt, _ in records]
        due_dates = sorted(
            [_as_utc(s.payment_due_date) for s, _, _ in records if s.payment_due_date],
            reverse=True,
        )

        eff_start_day = acc.billing_cycle_start_day or (
            _typical_day_of_month(start_dates) if start_dates else None
        )
        eff_end_day = acc.billing_cycle_end_day or (
            _typical_day_of_month(end_dates) if end_dates else None
        )
        eff_release_day = acc.statement_release_day or (
            _typical_day_of_month(release_dates) if release_dates else None
        )
        eff_due_day = acc.payment_due_day or (
            _typical_day_of_month(due_dates) if due_dates else None
        )
        if eff_end_day is None and eff_release_day is not None:
            eff_end_day = eff_release_day - 1 if eff_release_day > 1 else 31

        cycle_start, cycle_end, cycle_configured = resolve_billing_cycle_window(
            eff_start_day, eff_end_day, ref_dt
        )
        covered_ids = [acc_id] + primary_to_secondaries.get(acc_id, [])
        cycle_spend, cycle_tx_count = compute_card_cycle_spend(
            session,
            account_ids=covered_ids,
            cycle_start=cycle_start,
            cycle_end=cycle_end,
        )
        projected_emi_amount, projected_emi_count = _project_statement_emi_amount(
            session,
            records=records,
            account_ids=covered_ids,
            cycle_start=cycle_start,
            cycle_end=cycle_end,
            as_of=ref_dt,
        )
        fuel_proj = _project_fuel_rebate_adjustments(
            session,
            account=acc,
            account_ids=covered_ids,
            records=records,
            cycle_start=cycle_start,
            cycle_end=cycle_end,
            as_of=ref_dt,
        )

        due_recs = recon.statements_by_account.get(acc_id, [])
        avg_due: Decimal | None = None
        due_vals = [r.due_amount for r in due_recs if r.due_amount > 0]
        if due_vals:
            avg_due = sum(due_vals, Decimal(0)) / Decimal(len(due_vals))

        metrics[acc_id] = {
            "account": acc,
            "covered_ids": covered_ids,
            "records": records,
            "due_recs": due_recs,
            "cycle_spend": cycle_spend,
            "cycle_tx_count": cycle_tx_count,
            "projected_emi_amount": projected_emi_amount,
            "projected_emi_count": projected_emi_count,
            "projected_fuel_surcharge": fuel_proj["projected_fuel_surcharge"],
            "projected_fuel_rebate": fuel_proj["projected_fuel_rebate"],
            "projected_fuel_net_adjustment": fuel_proj["projected_fuel_net_adjustment"],
            "projected_fuel_tx_count": fuel_proj["projected_fuel_tx_count"],
            "cycle_start": cycle_start,
            "cycle_end": cycle_end,
            "cycle_configured": cycle_configured,
            "effective_start_day": eff_start_day,
            "effective_end_day": eff_end_day,
            "effective_release_day": eff_release_day,
            "effective_due_day": eff_due_day,
            "avg_due": avg_due,
        }

    return metrics


def _collect_period_cc_payments(
    session: Session,
    *,
    acc_id: str,
    covered_ids: list[str],
    recon: CCReconciliationResult,
    target_year: int,
    target_month: int,
    cc_subcat_id: str | None,
) -> list[tuple[datetime, Decimal]]:
    """Collect deduplicated CC payment (date, amount) pairs for `acc_id` in (target_year, target_month)."""
    debits: list[tuple[datetime, Decimal]] = []
    credits: list[tuple[datetime, Decimal]] = []

    for _, bp_dt, bp_amt, _, _ in recon.bank_payments_by_card.get(acc_id, []):
        dt = _as_utc(bp_dt)
        if dt.year == target_year and dt.month == target_month:
            debits.append((dt, abs(bp_amt)))

    for st_rec in recon.statements_by_account.get(acc_id, []):
        for pay in st_rec.matched_debits:
            dt = _as_utc(pay.transaction_date)
            if dt.year == target_year and dt.month == target_month:
                debits.append((dt, abs(pay.amount)))
        for pay in st_rec.matched_credits:
            dt = _as_utc(pay.transaction_date)
            if dt.year == target_year and dt.month == target_month:
                credits.append((dt, abs(pay.amount)))
        for line in st_rec.next_statement_payment_lines:
            if line.get("transaction_date"):
                dt = _as_utc(line["transaction_date"])
                if dt.year == target_year and dt.month == target_month:
                    credits.append((dt, abs(Decimal(str(line["amount"])))))

    # Also include direct payment credit postings on the card in target month
    direct_rows = session.execute(
        select(Transaction)
        .join(Posting, Posting.event_id == Transaction.financial_event_id)
        .where(
            Posting.account_id.in_(covered_ids),
            Posting.direction == "credit",
            Transaction.direction == "credit",
            Transaction.transaction_type.notin_(["not_a_transaction", "declined"]),
            Transaction.is_duplicate.is_(False),
        )
    ).all()
    for (tx,) in direct_rows:
        dt = _as_utc(tx.transaction_date)
        if dt.year != target_year or dt.month != target_month:
            continue
        if (
            tx.transaction_type == "transfer"
            or (cc_subcat_id and tx.subcategory_id == cc_subcat_id)
            or _is_cc_payment_signal(tx, cc_subcat_id)
        ):
            credits.append((dt, abs(Decimal(str(tx.amount or 0)))))

    # Deduplicate exact/near-identical entries within each side, then pair debits vs credits
    def _dedup_side(entries: list[tuple[datetime, Decimal]]) -> list[tuple[datetime, Decimal]]:
        out: list[tuple[datetime, Decimal]] = []
        for dt, amt in sorted(entries, key=lambda x: x[0]):
            if any(
                abs(amt - o_amt) <= Decimal("1.00") and abs((dt - o_dt).days) <= 1
                for o_dt, o_amt in out
            ):
                continue
            out.append((dt, amt))
        return out

    uniq_debits = _dedup_side(debits)
    uniq_credits = _dedup_side(credits)
    if uniq_debits:
        result = list(uniq_debits)
        for c_dt, c_amt in uniq_credits:
            if not any(
                abs(c_amt - d_amt) <= Decimal("1.00") and abs((c_dt - d_dt).days) <= 4
                for d_dt, d_amt in uniq_debits
            ):
                result.append((c_dt, c_amt))
        return result
    return uniq_credits


def compute_credit_card_recurring_bills(
    session: Session,
    target_year: int,
    target_month: int,
    *,
    existing_bill_names: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Build Variable Bill / Recurring Payment entries for active credit cards in (target_year, target_month)."""
    from mymonee.services.ledger import calculate_ledger_balances

    recon = reconcile_credit_card_payments(session, apply_classification=False)
    last_dom = calendar.monthrange(target_year, target_month)[1]
    now = datetime.now(UTC)
    is_current_or_future = (target_year, target_month) >= (now.year, now.month)
    if is_current_or_future:
        as_of = now
    else:
        as_of = datetime(target_year, target_month, last_dom, 23, 59, 59, tzinfo=UTC)

    metrics_by_card = compute_credit_card_cycle_metrics(session, as_of=as_of, recon=recon)
    if not metrics_by_card:
        return []

    ledger = calculate_ledger_balances(
        session,
        recon=recon,
        cycle_metrics=metrics_by_card if is_current_or_future else None,
    )
    proj_by_id = {p.account_id: p for p in ledger.accounts}

    cc_subcat = session.scalar(select(Subcategory).where(Subcategory.slug == "credit-card-payment"))
    cc_subcat_id = cc_subcat.id if cc_subcat else None
    existing_lower = {n.strip().lower() for n in (existing_bill_names or set()) if n}

    cc_bills: list[dict[str, Any]] = []
    for acc_id, info in metrics_by_card.items():
        acc: Account = info["account"]
        bill_name = f"{acc.name} Bill"
        if acc.name.strip().lower() in existing_lower or bill_name.lower() in existing_lower:
            continue

        due_recs: list[StatementDueRecord] = info["due_recs"]
        records = info["records"]
        cycle_spend: Decimal = info["cycle_spend"]
        projected_emi_amount: Decimal = info.get("projected_emi_amount", Decimal(0))
        projected_emi_count: int = info.get("projected_emi_count", 0)
        projected_fuel_surcharge: Decimal = info.get("projected_fuel_surcharge", Decimal(0))
        projected_fuel_rebate: Decimal = info.get("projected_fuel_rebate", Decimal(0))
        projected_fuel_net_adjustment: Decimal = info.get(
            "projected_fuel_net_adjustment", Decimal(0)
        )
        projected_fuel_tx_count: int = info.get("projected_fuel_tx_count", 0)
        running_tally = sum(
            (
                max(Decimal(0), proj_by_id[cid].current_balance)
                for cid in info["covered_ids"]
                if cid in proj_by_id
            ),
            Decimal(0),
        )
        eff_start_day: int | None = info["effective_start_day"]
        eff_end_day: int | None = info["effective_end_day"]
        eff_release_day: int | None = info["effective_release_day"]
        eff_due_day: int | None = info["effective_due_day"]

        period_due_rec = next(
            (
                r
                for r in due_recs
                if r.payment_due_date
                and r.payment_due_date.year == target_year
                and r.payment_due_date.month == target_month
            ),
            None,
        )
        latest_stmt = due_recs[0] if due_recs else None

        period_payments = _collect_period_cc_payments(
            session,
            acc_id=acc_id,
            covered_ids=info["covered_ids"],
            recon=recon,
            target_year=target_year,
            target_month=target_month,
            cc_subcat_id=cc_subcat_id,
        )

        # Skip dormant cards with no schedule, no statements, no spend, no running tally, and no payments
        if (
            not records
            and eff_release_day is None
            and eff_due_day is None
            and cycle_spend <= 0
            and running_tally <= 0
            and not period_payments
            and not info["cycle_configured"]
        ):
            continue

        if period_due_rec and period_due_rec.payment_due_date is not None:
            effective_due = _as_utc(period_due_rec.payment_due_date)
            expected_day = effective_due.day
        elif eff_due_day is not None:
            expected_day = min(eff_due_day, last_dom)
            effective_due = datetime(target_year, target_month, expected_day, tzinfo=UTC)
        elif eff_release_day is not None:
            expected_day = min(eff_release_day, last_dom)
            effective_due = datetime(target_year, target_month, expected_day, tzinfo=UTC)
        else:
            expected_day = min(eff_end_day or last_dom, last_dom)
            effective_due = datetime(target_year, target_month, expected_day, tzinfo=UTC)

        paid_in_period = False
        paid_date_iso: str | None = None
        paid_amount_val: float | None = None

        if period_due_rec is not None:
            if period_due_rec.payment_status == "PAID" or (
                period_due_rec.payment_status == "NO_DUE" and period_due_rec.due_amount <= 0
            ):
                paid_in_period = True
                if period_payments:
                    paid_date_iso = max(dt for dt, _ in period_payments).isoformat()
                    paid_amount_val = float(sum((amt for _, amt in period_payments), Decimal(0)))
                else:
                    matched_dates = [
                        _as_utc(p.transaction_date) for p in period_due_rec.all_matched_payments
                    ]
                    if matched_dates:
                        paid_date_iso = max(matched_dates).isoformat()
                    paid_amount_val = float(period_due_rec.paid_amount)
        elif period_payments:
            paid_in_period = True
            paid_date_iso = max(dt for dt, _ in period_payments).isoformat()
            paid_amount_val = float(sum((amt for _, amt in period_payments), Decimal(0)))

        included_emi_forecast = Decimal(0)
        included_emi_count = 0
        included_fuel_surcharge = Decimal(0)
        included_fuel_rebate = Decimal(0)
        included_fuel_net = Decimal(0)
        included_fuel_tx_count = 0

        # Expected amount & billing status: use unpaid statement due first, then live running tally
        # (never historical avg_due). When this period's bill is already paid in current month,
        # advance due date to next cycle so the accruing running tally maps to its real upcoming due date.
        if period_due_rec is not None and not paid_in_period:
            remaining = max(
                Decimal(0),
                period_due_rec.due_amount
                - period_due_rec.paid_amount
                - period_due_rec.in_cycle_credits,
            )
            expected_amount = float(remaining if remaining > 0 else period_due_rec.due_amount)
            billing_status = "due"
        elif (
            latest_stmt is not None
            and latest_stmt.payment_status in ("UNPAID", "PARTIAL")
            and not paid_in_period
        ):
            remaining = max(
                Decimal(0),
                latest_stmt.due_amount - latest_stmt.paid_amount - latest_stmt.in_cycle_credits,
            )
            expected_amount = float(remaining if remaining > 0 else latest_stmt.due_amount)
            billing_status = "due"
        elif is_current_or_future:
            accruing_amount = running_tally if running_tally > 0 else cycle_spend
            expected_amount = float(
                accruing_amount + projected_emi_amount + projected_fuel_net_adjustment
            )
            included_emi_forecast = projected_emi_amount
            included_emi_count = projected_emi_count if projected_emi_amount > 0 else 0
            included_fuel_surcharge = projected_fuel_surcharge
            included_fuel_rebate = projected_fuel_rebate
            included_fuel_net = projected_fuel_net_adjustment
            included_fuel_tx_count = projected_fuel_tx_count
            billing_status = (
                "accruing" if expected_amount > 0 else ("paid" if paid_in_period else "accruing")
            )
            if paid_in_period:
                ny, nm = _shift_year_month(effective_due.year, effective_due.month, 1)
                n_last = calendar.monthrange(ny, nm)[1]
                expected_day = min(effective_due.day, n_last)
                effective_due = datetime(ny, nm, expected_day, tzinfo=UTC)
        elif paid_amount_val is not None:
            expected_amount = paid_amount_val
            billing_status = "paid"
        elif cycle_spend > 0:
            expected_amount = float(cycle_spend)
            billing_status = "accruing"
        else:
            expected_amount = 0.0
            billing_status = "paid" if paid_in_period else "accruing"

        last_paid_iso = (
            _as_utc(acc.last_payment_date).isoformat() if acc.last_payment_date else None
        )
        if last_paid_iso is None and due_recs:
            all_pay_dts = [
                _as_utc(p.transaction_date) for r in due_recs for p in r.all_matched_payments
            ]
            if all_pay_dts:
                last_paid_iso = max(all_pay_dts).isoformat()

        cycle_label = (
            f"{eff_start_day}–{eff_end_day}"
            if (eff_start_day is not None and eff_end_day is not None)
            else None
        )

        cc_bills.append(
            {
                "id": f"cc-bill-{acc.id}",
                "name": bill_name,
                "expected_amount": expected_amount,
                "due_date": effective_due.isoformat(),
                "frequency": "monthly",
                "status": "active",
                "recurring_transaction_id": f"cc-bill-{acc.id}",
                "expected_day": expected_day,
                "paid_in_period": paid_in_period,
                "paid_date": paid_date_iso,
                "paid_amount": paid_amount_val,
                "last_paid_date": last_paid_iso,
                "bill_type": "CREDIT_CARD",
                "account_id": acc.id,
                "card_last4": acc.card_last4,
                "cycle_spend": float(cycle_spend),
                "projected_emi_amount": float(included_emi_forecast),
                "projected_emi_count": included_emi_count,
                "projected_fuel_surcharge": float(included_fuel_surcharge),
                "projected_fuel_rebate": float(included_fuel_rebate),
                "projected_fuel_net_adjustment": float(included_fuel_net),
                "projected_fuel_tx_count": included_fuel_tx_count,
                "running_balance": float(running_tally),
                "cycle_tx_count": info["cycle_tx_count"],
                "cycle_start": info["cycle_start"].isoformat(),
                "cycle_end": info["cycle_end"].isoformat(),
                "cycle_configured": info["cycle_configured"],
                "billing_cycle_label": cycle_label,
                "statement_due": (
                    float(period_due_rec.due_amount)
                    if period_due_rec
                    else (float(latest_stmt.due_amount) if latest_stmt else None)
                ),
                "statement_payment_status": (
                    period_due_rec.payment_status
                    if period_due_rec
                    else (latest_stmt.payment_status if latest_stmt else None)
                ),
                "billing_status": billing_status,
            }
        )

    cc_bills.sort(key=lambda b: (b["expected_day"] or 99, b["name"].lower()))
    return cc_bills
