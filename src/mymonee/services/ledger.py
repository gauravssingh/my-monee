"""Canonical Ledger domain service — double-entry invariant verification and account balance projections."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from mymonee.db.models import (
    Account,
    CreditCardStatement,
    FinancialEvent,
    Posting,
    StatementAccount,
    Transaction,
)


@dataclass(frozen=True)
class AccountBalanceProjection:
    account_id: str
    name: str
    account_type: str
    is_asset: bool
    is_liability: bool
    normal_balance: str  # "debit" for assets, "credit" for liabilities
    opening_balance: Decimal
    total_debits: Decimal
    total_credits: Decimal
    current_balance: Decimal
    raw_balance: Decimal = Decimal(0)
    status: str = "active"
    statement_due: Decimal | None = None
    statement_date: datetime | None = None
    statement_payment_status: str | None = None
    statement_paid_amount: Decimal | None = None
    unbilled_spend: Decimal | None = None
    cycle_spend: Decimal | None = None
    cycle_start: datetime | None = None
    cycle_end: datetime | None = None
    cycle_tx_count: int | None = None
    cycle_configured: bool = False


@dataclass(frozen=True)
class LedgerSummary:
    total_assets: Decimal
    total_liabilities: Decimal
    net_worth: Decimal
    accounts: list[AccountBalanceProjection]


def _derive_raw_balance(
    *,
    is_liability: bool,
    opening_balance: Decimal,
    total_debits: Decimal,
    total_credits: Decimal,
) -> Decimal:
    """Compute signed ledger balance before asset non-negativity guard."""
    if is_liability:
        return opening_balance + (total_debits - total_credits)
    return opening_balance + (total_credits - total_debits)


def derive_account_balance(
    *,
    is_asset: bool,
    is_liability: bool,
    opening_balance: Decimal,
    total_debits: Decimal,
    total_credits: Decimal,
) -> Decimal:
    """Derive account balance from normal balance semantics.

    - Assets: Debit normal -> Opening + (Credits - Debits), floored at 0 (bank/cash accounts cannot be negative)
    - Liabilities: Credit normal -> Opening + (Debits - Credits)
    """
    raw = _derive_raw_balance(
        is_liability=is_liability,
        opening_balance=opening_balance,
        total_debits=total_debits,
        total_credits=total_credits,
    )
    if is_asset and not is_liability:
        return max(Decimal(0), raw)
    return raw


def _latest_bank_statement_anchors(session: Session) -> dict[str, tuple[datetime, Decimal]]:
    """Return latest (anchor_date, closing_balance) per asset account from parsed BANK_ACCOUNT statements."""
    rows = session.execute(
        select(
            StatementAccount.linked_account_id,
            CreditCardStatement.statement_period_end,
            CreditCardStatement.statement_date,
            StatementAccount.closing_balance,
        )
        .join(CreditCardStatement, CreditCardStatement.id == StatementAccount.statement_id)
        .where(
            StatementAccount.linked_account_id.is_not(None),
            StatementAccount.closing_balance.is_not(None),
            CreditCardStatement.statement_type == "BANK_ACCOUNT",
            CreditCardStatement.status == "VALIDATED",
        )
        .order_by(
            func.coalesce(
                CreditCardStatement.statement_period_end,
                CreditCardStatement.statement_date,
            ).desc(),
            CreditCardStatement.created_at.desc(),
        )
    ).all()

    anchors: dict[str, tuple[datetime, Decimal]] = {}
    for acc_id, period_end, stmt_date, closing_bal in rows:
        anchor_dt = period_end or stmt_date
        if not acc_id or acc_id in anchors or anchor_dt is None or closing_bal is None:
            continue
        anchors[acc_id] = (anchor_dt, Decimal(str(closing_bal)))
    return anchors


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _superseded_reconciliation_event_ids(
    session: Session,
    account_id: str,
    anchor_dt: datetime,
) -> set[str]:
    """Return balance_reconciliation event IDs already covered by a validated statement anchor.

    Prevents pending-statement bridge entries from double-counting once the pending period's
    statement arrives and advances the bank statement anchor, even if the bridge was dated
    on the day the user confirmed their balance (after period end).
    """
    anchor_utc = _as_utc(anchor_dt)
    anchor_date_str = anchor_utc.date().isoformat()
    anchor_ym = anchor_utc.strftime("%Y-%m")

    rows = session.execute(
        select(FinancialEvent.id, FinancialEvent.metadata_json)
        .join(Posting, Posting.event_id == FinancialEvent.id)
        .where(
            Posting.account_id == account_id,
            FinancialEvent.event_type == "balance_reconciliation",
        )
    ).all()

    superseded: set[str] = set()
    for ev_id, meta in rows:
        if not isinstance(meta, dict):
            continue
        pending_ym = meta.get("pending_statement_period")
        bridge_anchor = meta.get("anchor_date")
        if (isinstance(pending_ym, str) and len(pending_ym) == 7 and anchor_ym >= pending_ym) or (
            isinstance(bridge_anchor, str)
            and len(bridge_anchor) >= 10
            and anchor_date_str > bridge_anchor[:10]
        ):
            superseded.add(ev_id)
    return superseded


def _unmatched_bank_payments_total(
    bank_payments: list[tuple[str, datetime, Decimal, str | None, str]],
    card_credit_events: list[tuple[str, datetime, Decimal]],
    *,
    anchor_stmt_id: str | None = None,
    cutoff: datetime | None = None,
) -> Decimal:
    """Sum bank-side CC payments that do not already have a matching credit posting on the card."""
    total = Decimal(0)
    used_credit_indices: set[int] = set()
    for _tx_id, pay_dt, pay_amt, matched_stmt_id, pay_event_id in bank_payments:
        if cutoff is not None and matched_stmt_id != anchor_stmt_id and pay_dt < cutoff:
            continue
        matched_idx: int | None = None
        for idx, (cred_ev_id, cred_dt, cred_amt) in enumerate(card_credit_events):
            if idx in used_credit_indices:
                continue
            if pay_event_id and cred_ev_id == pay_event_id:
                matched_idx = idx
                break
            if (
                abs(cred_amt - pay_amt) <= Decimal("1.00")
                and abs((_as_utc(cred_dt) - _as_utc(pay_dt)).days) <= 4
            ):
                matched_idx = idx
                break
        if matched_idx is not None:
            used_credit_indices.add(matched_idx)
            continue
        total += pay_amt
    return total


def calculate_ledger_balances(
    session: Session,
    *,
    recon: Any = None,
    cycle_metrics: dict[str, Any] | None = None,
) -> LedgerSummary:
    """Calculate canonical balance projections from ledger postings."""
    from mymonee.services.credit_cards import (
        _resolve_cc_accounts,
        compute_credit_card_cycle_metrics,
        reconcile_credit_card_payments,
    )

    accounts = session.scalars(select(Account).order_by(Account.name)).all()
    anchors = _latest_bank_statement_anchors(session)
    cc_recon = (
        recon
        if recon is not None
        else reconcile_credit_card_payments(session, apply_classification=False)
    )
    cc_cycle_metrics = (
        cycle_metrics
        if cycle_metrics is not None
        else compute_credit_card_cycle_metrics(session, recon=cc_recon)
    )
    _, _, secondary_to_primary = _resolve_cc_accounts(session)
    primary_to_secondaries: dict[str, list[str]] = {}
    for sec_id, prim_id in secondary_to_primary.items():
        primary_to_secondaries.setdefault(prim_id, []).append(sec_id)

    # Aggregate postings by account_id and direction, excluding non-transaction / declined / duplicate events
    excluded_events = select(Transaction.financial_event_id).where(
        Transaction.financial_event_id.is_not(None),
        or_(
            Transaction.transaction_type.in_(["not_a_transaction", "declined"]),
            Transaction.is_duplicate.is_(True),
        ),
    )
    postings_query = session.execute(
        select(
            Posting.account_id,
            Posting.direction,
            func.coalesce(func.sum(Posting.amount), 0),
        )
        .where(
            Posting.account_id.is_not(None),
            Posting.event_id.not_in(excluded_events),
        )
        .group_by(Posting.account_id, Posting.direction)
    ).all()

    totals: dict[str, dict[str, Decimal]] = {}
    for acc_id, direction, amt in postings_query:
        if acc_id not in totals:
            totals[acc_id] = {"debit": Decimal(0), "credit": Decimal(0)}
        dir_key = str(direction).lower()
        totals[acc_id][dir_key] = Decimal(str(amt))

    # Load all credit postings on liability accounts for double-count protection vs bank payments
    liability_ids = [a.id for a in accounts if a.is_liability]
    card_credits_by_acc: dict[str, list[tuple[str, datetime, Decimal]]] = {}
    if liability_ids:
        credit_rows = session.execute(
            select(
                Posting.account_id,
                Posting.event_id,
                FinancialEvent.event_date,
                Posting.amount,
            )
            .join(FinancialEvent, FinancialEvent.id == Posting.event_id)
            .where(
                Posting.account_id.in_(liability_ids),
                Posting.direction == "credit",
                Posting.event_id.not_in(excluded_events),
            )
        ).all()
        for acc_id, ev_id, ev_dt, amt in credit_rows:
            card_credits_by_acc.setdefault(acc_id, []).append(
                (ev_id, _as_utc(ev_dt), Decimal(str(amt)))
            )

    projections: list[AccountBalanceProjection] = []
    total_assets = Decimal(0)
    total_liabilities = Decimal(0)

    for acc in accounts:
        acc_totals = totals.get(acc.id, {"debit": Decimal(0), "credit": Decimal(0)})
        debits = acc_totals["debit"]
        credits = acc_totals["credit"]
        opening = Decimal(str(acc.opening_balance or 0))
        effective_opening = opening
        effective_debits = debits
        effective_credits = credits
        stmt_due: Decimal | None = None
        stmt_date: datetime | None = None
        stmt_pay_status: str | None = None
        stmt_paid_amt: Decimal | None = None
        unbilled_spend: Decimal | None = None
        cycle_spend: Decimal | None = None
        cycle_start: datetime | None = None
        cycle_end: datetime | None = None
        cycle_tx_count: int | None = None
        cycle_configured = False

        # Anchor bank asset accounts to their latest PDF closing balance when:
        # - opening_balance is uninitialized (0),
        # - the statement closes on or after an explicit opening_date, or
        # - opening_balance was snapshotted directly from that closing balance without an opening_date.
        use_bank_anchor = (
            acc.is_asset
            and not acc.is_liability
            and acc.id in anchors
            and (
                opening == 0
                or (
                    acc.opening_date is not None
                    and _as_utc(anchors[acc.id][0]) >= _as_utc(acc.opening_date)
                )
                or (
                    acc.opening_date is None
                    and abs(opening - anchors[acc.id][1]) <= Decimal("5.00")
                )
            )
        )
        if use_bank_anchor:
            anchor_dt, anchor_closing = anchors[acc.id]
            cutoff = datetime(
                anchor_dt.year, anchor_dt.month, anchor_dt.day, tzinfo=UTC
            ) + timedelta(days=1)
            superseded_bridges = _superseded_reconciliation_event_ids(session, acc.id, anchor_dt)
            post_filters = [
                Posting.account_id == acc.id,
                Posting.event_id.not_in(excluded_events),
                FinancialEvent.event_date >= cutoff,
            ]
            if superseded_bridges:
                post_filters.append(Posting.event_id.not_in(superseded_bridges))
            post_rows = session.execute(
                select(
                    Posting.direction,
                    func.coalesce(func.sum(Posting.amount), 0),
                )
                .join(FinancialEvent, FinancialEvent.id == Posting.event_id)
                .where(*post_filters)
                .group_by(Posting.direction)
            ).all()
            effective_opening = anchor_closing
            effective_debits = Decimal(0)
            effective_credits = Decimal(0)
            for direction, amt in post_rows:
                if str(direction).lower() == "debit":
                    effective_debits = Decimal(str(amt))
                else:
                    effective_credits = Decimal(str(amt))

        # Reworked Credit Card liability balance calculation:
        # 1. Secondary/co-billed cards sharing statements with a primary card defer billed balance to primary.
        # 2. Statement-anchored cards compute: latest_due - matched_payments + post_statement_spends - post_statement_credits.
        # 3. Unanchored cards compute: opening + debits - credits - unmatched_bank_payments.
        if acc.is_liability:
            primary_id = secondary_to_primary.get(acc.id)
            primary_stmts = cc_recon.statements_by_account.get(primary_id, []) if primary_id else []
            if primary_id and primary_stmts:
                effective_opening = Decimal(0)
                effective_debits = Decimal(0)
                effective_credits = Decimal(0)
                latest_primary = primary_stmts[0]
                stmt_due = Decimal(0)
                stmt_date = latest_primary.statement_date
                stmt_pay_status = latest_primary.payment_status
                stmt_paid_amt = Decimal(0)
                unbilled_spend = Decimal(0)
                cycle_spend = Decimal(0)
            else:
                covered_ids = [acc.id] + primary_to_secondaries.get(acc.id, [])
                card_stmts = cc_recon.statements_by_account.get(acc.id, [])
                bank_payments = cc_recon.bank_payments_by_card.get(acc.id, [])
                cycle_info = cc_cycle_metrics.get(acc.id)
                if cycle_info is not None:
                    cycle_spend = cycle_info["cycle_spend"]
                    cycle_start = cycle_info["cycle_start"]
                    cycle_end = cycle_info["cycle_end"]
                    cycle_tx_count = cycle_info["cycle_tx_count"]
                    cycle_configured = bool(cycle_info["cycle_configured"])
                covered_credits: list[tuple[str, datetime, Decimal]] = []
                for cid in covered_ids:
                    covered_credits.extend(card_credits_by_acc.get(cid, []))

                if card_stmts and opening == 0:
                    latest_stmt = card_stmts[0]
                    anchor_dt = latest_stmt.statement_date
                    cutoff = datetime(
                        anchor_dt.year, anchor_dt.month, anchor_dt.day, tzinfo=UTC
                    ) + timedelta(days=1)
                    post_rows = session.execute(
                        select(
                            Posting.direction,
                            func.coalesce(func.sum(Posting.amount), 0),
                        )
                        .join(FinancialEvent, FinancialEvent.id == Posting.event_id)
                        .where(
                            Posting.account_id.in_(covered_ids),
                            Posting.event_id.not_in(excluded_events),
                            FinancialEvent.event_date >= cutoff,
                        )
                        .group_by(Posting.direction)
                    ).all()
                    post_debits = Decimal(0)
                    post_credits = Decimal(0)
                    for direction, amt in post_rows:
                        if str(direction).lower() == "debit":
                            post_debits = Decimal(str(amt))
                        else:
                            post_credits = Decimal(str(amt))

                    post_credit_events = [ev for ev in covered_credits if ev[1] >= cutoff]
                    unmatched_paid = _unmatched_bank_payments_total(
                        bank_payments,
                        post_credit_events,
                        anchor_stmt_id=latest_stmt.statement_id,
                        cutoff=cutoff,
                    )
                    effective_opening = latest_stmt.due_amount
                    effective_debits = post_debits
                    effective_credits = post_credits + unmatched_paid
                    stmt_due = latest_stmt.due_amount
                    stmt_date = latest_stmt.statement_date
                    stmt_pay_status = latest_stmt.payment_status
                    stmt_paid_amt = latest_stmt.paid_amount
                    unbilled_spend = max(Decimal(0), post_debits - post_credits)
                else:
                    unmatched_paid = _unmatched_bank_payments_total(
                        bank_payments,
                        covered_credits,
                    )
                    effective_credits = credits + unmatched_paid

        normal = "credit" if acc.is_liability else "debit"
        raw_bal = _derive_raw_balance(
            is_liability=acc.is_liability,
            opening_balance=effective_opening,
            total_debits=effective_debits,
            total_credits=effective_credits,
        )
        current_bal = (
            max(Decimal(0), raw_bal) if (acc.is_asset and not acc.is_liability) else raw_bal
        )

        status = getattr(acc, "status", None) or "active"
        proj = AccountBalanceProjection(
            account_id=acc.id,
            name=acc.name,
            account_type=acc.account_type,
            is_asset=acc.is_asset,
            is_liability=acc.is_liability,
            normal_balance=normal,
            opening_balance=opening,
            total_debits=debits,
            total_credits=credits,
            current_balance=current_bal,
            raw_balance=raw_bal,
            status=status,
            statement_due=stmt_due,
            statement_date=stmt_date,
            statement_payment_status=stmt_pay_status,
            statement_paid_amount=stmt_paid_amt,
            unbilled_spend=unbilled_spend,
            cycle_spend=cycle_spend,
            cycle_start=cycle_start,
            cycle_end=cycle_end,
            cycle_tx_count=cycle_tx_count,
            cycle_configured=cycle_configured,
        )
        projections.append(proj)

        if status != "closed":
            if acc.is_asset:
                total_assets += current_bal
            elif acc.is_liability:
                total_liabilities += current_bal

    net_worth = total_assets - total_liabilities

    return LedgerSummary(
        total_assets=total_assets,
        total_liabilities=total_liabilities,
        net_worth=net_worth,
        accounts=projections,
    )


def verify_event_double_entry(session: Session, event_id: str) -> tuple[bool, Decimal, Decimal]:
    """Verify that a specific FinancialEvent has balanced postings (sum debits == sum credits)."""
    postings = session.scalars(select(Posting).where(Posting.event_id == event_id)).all()
    if not postings:
        return True, Decimal(0), Decimal(0)

    sum_debits = sum(
        (Decimal(str(p.amount)) for p in postings if p.direction == "debit"), Decimal(0)
    )
    sum_credits = sum(
        (Decimal(str(p.amount)) for p in postings if p.direction == "credit"), Decimal(0)
    )

    is_balanced = sum_debits == sum_credits
    return is_balanced, sum_debits, sum_credits


def sync_transaction_postings(session: Session, tx: Transaction) -> None:
    """Synchronize double-entry Postings for a transaction's FinancialEvent.

    1. If tx has no financial_event_id, no-op.
    2. Query existing category posting:
       select(Posting).where(Posting.event_id == tx.financial_event_id, Posting.category_id.is_not(None))
    3. If tx.category_id is set and tx.transaction_type != "not_a_transaction":
       - If category posting exists: update category_id, amount, direction, and posting_type in-place.
       - If no category posting exists: insert balancing Posting.
    4. If tx.category_id is None or tx.transaction_type == "not_a_transaction":
       - If category posting exists: delete it so stale/excluded postings do not corrupt the double-entry ledger.
    5. Also ensure account posting (Posting.account_id.is_not(None)) amount stays synchronized with tx.amount.
    """
    if not tx.financial_event_id:
        return

    cat_posting = session.scalar(
        select(Posting).where(
            Posting.event_id == tx.financial_event_id,
            Posting.category_id.is_not(None),
        )
    )

    if tx.category_id and tx.transaction_type != "not_a_transaction":
        cat_dir = "credit" if tx.direction == "debit" else "debit"
        cat_type = (
            "expense"
            if tx.direction == "debit"
            else ("transfer" if tx.transaction_type == "transfer" else "income")
        )
        if cat_posting:
            cat_posting.category_id = tx.category_id
            cat_posting.amount = tx.amount
            cat_posting.direction = cat_dir
            cat_posting.posting_type = cat_type
        else:
            session.add(
                Posting(
                    event_id=tx.financial_event_id,
                    category_id=tx.category_id,
                    amount=tx.amount,
                    direction=cat_dir,
                    posting_type=cat_type,
                )
            )
    elif cat_posting:
        session.delete(cat_posting)

    # Keep account posting amount in sync
    acc_posting = session.scalar(
        select(Posting).where(
            Posting.event_id == tx.financial_event_id,
            Posting.account_id.is_not(None),
        )
    )
    if acc_posting:
        acc_posting.amount = tx.amount
        acc_posting.direction = tx.direction
