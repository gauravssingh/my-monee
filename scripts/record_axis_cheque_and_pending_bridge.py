"""Record a clearing-cheque transfer and resize a pending-statement balance bridge.

All account identifiers, amounts, dates, and transaction IDs are supplied on the
command line; this file carries no personal banking data.

Usage:
    .venv/bin/python scripts/record_axis_cheque_and_pending_bridge.py \\
        --cheque-tx-id <uuid> --bridge-tx-id <uuid> \\
        --account-name "Axis Bank" --account-label "Axis Bank (XX0000)" \\
        --confirmed-balance 100000.00 --cheque-number 000000 \\
        --drawee-bank "Example Bank" --bridge-date 2026-01-31 \\
        --anchor-date 2026-01-31 --anchor-closing-balance 200000.00
"""

from __future__ import annotations

import argparse
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from mymonee.config import get_settings
from mymonee.db.models import (
    Account,
    Category,
    Email,
    FinancialEvent,
    Merchant,
    Posting,
    Subcategory,
    Transaction,
    utcnow,
)
from mymonee.db.session import init_engine
from mymonee.domain.enums import EmailParseStatus, TransactionType
from mymonee.services.ledger import (
    calculate_ledger_balances,
    sync_transaction_postings,
    verify_event_double_entry,
)


def _axis_balance(session: Session, account_name: str) -> Decimal:
    summary = calculate_ledger_balances(session)
    for acc in summary.accounts:
        if acc.name == account_name:
            return Decimal(str(acc.current_balance))
    raise RuntimeError(f"{account_name} account not found in ledger summary")


def _parse_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Record a clearing-cheque transfer and resize a pending balance bridge."
    )
    parser.add_argument("--cheque-tx-id", required=True)
    parser.add_argument("--bridge-tx-id", required=True)
    parser.add_argument("--account-name", required=True)
    parser.add_argument(
        "--account-label", required=True, help="Display label, e.g. 'Bank (XX0000)'."
    )
    parser.add_argument("--confirmed-balance", required=True, type=Decimal)
    parser.add_argument("--cheque-number", required=True)
    parser.add_argument("--drawee-bank", required=True)
    parser.add_argument("--bridge-date", default=None, help="YYYY-MM-DD; defaults to today.")
    parser.add_argument("--anchor-date", required=True, help="Statement anchor date, YYYY-MM-DD.")
    parser.add_argument("--anchor-closing-balance", required=True, type=Decimal)
    parser.add_argument("--apply", action="store_true", help="Persist updates to SQLite.")
    args = parser.parse_args()

    settings = get_settings()
    engine = init_engine(settings)
    print(f"Database: {settings.database_path()}")

    with Session(engine) as session:
        account = session.scalar(select(Account).where(Account.name == args.account_name))
        cheque_tx = session.get(Transaction, args.cheque_tx_id)
        bridge_tx = session.get(Transaction, args.bridge_tx_id)
        transfers_cat = session.scalar(select(Category).where(Category.slug == "transfers"))
        own_acc_sub = (
            session.scalar(
                select(Subcategory).where(
                    Subcategory.category_id == transfers_cat.id,
                    Subcategory.slug == "own-account",
                )
            )
            if transfers_cat
            else None
        )
        other_cat = session.scalar(select(Category).where(Category.slug == "other"))

        if not all([account, cheque_tx, bridge_tx, transfers_cat, other_cat]):
            raise RuntimeError("Required account, cheque, bridge, or category records are missing.")

        before_bal = _axis_balance(session, args.account_name)
        bridge_signed = (
            Decimal(str(bridge_tx.amount))
            if bridge_tx.direction == "credit"
            else -Decimal(str(bridge_tx.amount))
        )
        cheque_effect = Decimal(0)
        if cheque_tx.transaction_type != TransactionType.NOT_A_TRANSACTION:
            cheque_effect = (
                Decimal(str(cheque_tx.amount))
                if cheque_tx.direction == "credit"
                else -Decimal(str(cheque_tx.amount))
            )

        cheque_amt = Decimal(str(cheque_tx.amount))
        projected_with_cheque = before_bal - bridge_signed - cheque_effect + cheque_amt
        needed_adjustment = args.confirmed_balance - projected_with_cheque

        print(f"Current {args.account_name} balance:        Rs.{before_bal:,.2f}")
        sign = "+" if bridge_signed >= 0 else "-"
        print(
            f"Current bridge tx ({bridge_tx.transaction_date.strftime('%Y-%m-%d')}):  "
            f"{sign}Rs.{abs(bridge_signed):,.2f}"
        )
        print(
            f"Restore cheque #{args.cheque_number}:            +Rs.{cheque_amt:,.2f} "
            f"({args.drawee_bank} -> {args.account_label})"
        )
        print(f"Projected balance with cheque applied:      Rs.{projected_with_cheque:,.2f}")
        print(f"Confirmed balance:                          Rs.{args.confirmed_balance:,.2f}")
        sign_lbl = "+" if needed_adjustment >= 0 else "-"
        print(
            f"Pending statement gap bridge:               {sign_lbl}Rs.{abs(needed_adjustment):,.2f}"
        )

        if not args.apply:
            print("\n[DRY-RUN] Pass --apply to commit.")
            return

        # 1. Record the cheque as an own-account transfer into the destination account.
        drawee_merchant = session.scalar(
            select(Merchant).where(Merchant.normalized_key.ilike(args.drawee_bank))
        )
        cheque_tx.direction = "credit"
        cheque_tx.transaction_type = TransactionType.TRANSFER
        cheque_tx.is_transfer = True
        cheque_tx.is_refund = False
        cheque_tx.is_duplicate = False
        cheque_tx.excludes_from_spending = True
        cheque_tx.needs_review = False
        cheque_tx.user_verified = True
        cheque_tx.merchant_raw = args.drawee_bank
        cheque_tx.merchant_normalized = args.drawee_bank
        cheque_tx.merchant_entity_id = drawee_merchant.id if drawee_merchant else None
        cheque_tx.account = args.account_label
        cheque_tx.payment_method = "cheque"
        cheque_tx.reference_number = args.cheque_number
        cheque_tx.description = (
            f"Outward CTS cheque #{args.cheque_number} transfer from {args.drawee_bank} "
            f"deposited into {args.account_label}"
        )
        cheque_tx.category_id = transfers_cat.id
        cheque_tx.subcategory_id = own_acc_sub.id if own_acc_sub else None
        cheque_tx.classification_source = "user"
        cheque_tx.classification_confidence = 1.0
        cheque_tx.classification_signals = {
            "rule": "cts_clearing_cheque_own_account_transfer",
            "category_slug": "transfers",
            "subcategory_slug": own_acc_sub.slug if own_acc_sub else None,
        }
        cheque_extra = dict(cheque_tx.extra_json or {})
        cheque_extra.pop("not_a_transaction", None)
        cheque_extra["cheque_number"] = args.cheque_number
        cheque_extra["drawee_bank"] = args.drawee_bank
        cheque_tx.extra_json = cheque_extra
        cheque_tx.updated_at = utcnow()

        if cheque_tx.source_email_id:
            em = session.get(Email, cheque_tx.source_email_id)
            if em is not None:
                em.parse_status = EmailParseStatus.PARSED
                em.parse_error = None
                em.updated_at = utcnow()

        if cheque_tx.financial_event_id:
            chev = session.get(FinancialEvent, cheque_tx.financial_event_id)
            if chev is not None:
                chev.event_type = "transfer"
                chev.description = cheque_tx.description
                chev.updated_at = utcnow()
            cheque_acc_post = session.scalar(
                select(Posting).where(
                    Posting.event_id == cheque_tx.financial_event_id,
                    Posting.account_id.is_not(None),
                )
            )
            if cheque_acc_post is not None:
                cheque_acc_post.account_id = account.id
                cheque_acc_post.amount = cheque_amt
                cheque_acc_post.direction = "credit"
                cheque_acc_post.posting_type = "asset_increase"
        sync_transaction_postings(session, cheque_tx)
        session.flush()
        if cheque_tx.financial_event_id:
            balanced, deb, cred = verify_event_double_entry(session, cheque_tx.financial_event_id)
            if not balanced:
                raise RuntimeError(f"Cheque event unbalanced: {deb} != {cred}")

        # 2. Resize the pending-statement bridge to the unexplained gap.
        adj_dir = "credit" if needed_adjustment > 0 else "debit"
        adj_amt = abs(needed_adjustment)
        bridge_date = _parse_datetime(args.bridge_date) if args.bridge_date else datetime.now(UTC)
        desc = (
            f"Pending {args.account_name} statement gap not covered by email alerts; "
            "auto-retires once the statement PDF imports."
        )
        bridge_tx.transaction_date = bridge_date
        bridge_tx.direction = adj_dir
        bridge_tx.amount = adj_amt
        bridge_tx.account = args.account_label
        bridge_tx.description = desc
        bridge_tx.excludes_from_spending = True
        bridge_tx.user_verified = True
        bridge_tx.needs_review = False
        bridge_tx.updated_at = utcnow()

        brev = session.get(FinancialEvent, bridge_tx.financial_event_id)
        if brev is not None:
            brev.event_date = bridge_date
            brev.description = desc
            brev.metadata_json = {
                "account_id": account.id,
                "anchor_date": args.anchor_date,
                "anchor_closing_balance": str(args.anchor_closing_balance),
                "cheque_transfer_recorded": str(cheque_amt),
                "projected_balance_before_adjustment": str(projected_with_cheque),
                "user_confirmed_balance": str(args.confirmed_balance),
                "pending_statement_period": args.anchor_date[:7],
            }
            brev.updated_at = utcnow()

        for p in session.scalars(
            select(Posting).where(Posting.event_id == bridge_tx.financial_event_id)
        ).all():
            if p.account_id is not None:
                p.amount = adj_amt
                p.direction = adj_dir
                p.posting_type = "asset_increase" if adj_dir == "credit" else "asset_decrease"
            else:
                p.amount = adj_amt
                p.direction = "debit" if adj_dir == "credit" else "credit"
                p.posting_type = "balance_adjustment"

        session.flush()
        if bridge_tx.financial_event_id:
            balanced, deb, cred = verify_event_double_entry(session, bridge_tx.financial_event_id)
            if not balanced:
                raise RuntimeError(f"Bridge event unbalanced: {deb} != {cred}")

        session.commit()
        after_bal = _axis_balance(session, args.account_name)
        print(f"\nCommitted cleanly. New {args.account_name} balance: Rs.{after_bal:,.2f}")


if __name__ == "__main__":
    main()
