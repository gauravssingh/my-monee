"""Credit card payment classifier, statement-due matcher, and balance reconciliation."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from mymonee.classification.enrichment import resolve_category_ids
from mymonee.db.models import (
    Account,
    CreditCardStatement,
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

_CARD_DIGITS_RE = re.compile(r"(?:xx|\*{2,}|ending\s*(?:in)?|card\s*(?:no\.?|#)?)\s*(\d{4})\b", re.IGNORECASE)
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
                    and abs((_as_utc(cred.transaction_date) - _as_utc(deb.transaction_date)).days) <= 4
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


def _resolve_cc_accounts(session: Session) -> tuple[dict[str, Account], dict[str, Account], dict[str, str]]:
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
            str(b["reference_number"]).upper(): b
            for b in bill_lines
            if b.get("reference_number")
        }

        expected_targets: list[tuple[Decimal, str]] = [(stmt.due_amount, "bank_statement_due")]
        if (
            stmt.next_statement_payments is not None
            and abs(stmt.next_statement_payments - stmt.due_amount) > Decimal("1.00")
        ):
            expected_targets.append((stmt.next_statement_payments, "bank_statement_reported_payment"))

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

            raw_amt = Decimal(str(stx.debit_amount if (stx.debit_amount and stx.debit_amount > 0) else stx.amount))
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
            elif stmt.next_statement_payments is not None and stmt.next_statement_payments > Decimal(0):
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
    statements = _load_statement_due_records(
        session, cc_by_id, cc_by_last4, secondary_to_primary
    )
    statements_by_id = {s.statement_id: s for s in statements}
    statements_by_account: dict[str, list[StatementDueRecord]] = {}
    for s in statements:
        statements_by_account.setdefault(s.account_id, []).append(s)

    cc_subcat = session.scalar(
        select(Subcategory).where(Subcategory.slug == "credit-card-payment")
    )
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
        if (
            stmt.next_statement_payments is not None
            and abs(stmt.next_statement_payments - stmt.due_amount) > Decimal("1.00")
        ):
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
                    if not has_signal and tx.transaction_type != "transfer" and target_amt < Decimal(1000):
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

        tx_amt = Decimal(str(tx.amount))
        if tx.direction == "debit":
            bank_payments_by_card.setdefault(target_card.id, []).append(
                (
                    tx.id,
                    _as_utc(tx.transaction_date),
                    tx_amt,
                    None,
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
                "matched_statement_id": None,
                "match_reason": "explicit_card_payment_signal",
                "confidence": 0.90,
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
