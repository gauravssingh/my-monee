#!/usr/bin/env python3
"""Add a half-yearly insurance policy premium bill to recurring bills.

All policy-specific values come from the command line so this script carries no
personal account or policy data.

Usage:
    .venv/bin/python scripts/add_lic_policy_bill.py \\
        --policy-number 000000000 --amount 50000 --expected-day 5 \\
        --next-due 2027-01-05 --tx-id <transaction-uuid>
"""

from __future__ import annotations

import argparse
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path

# Add project root to sys.path
PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from sqlalchemy import select

from mymonee.config import load_settings
from mymonee.db.models import (
    Bill,
    Category,
    Merchant,
    RecurringTransaction,
    Transaction,
    TransactionRecurringLink,
    utcnow,
)
from mymonee.db.session import get_session_factory


def _parse_date(value: str) -> datetime:
    return datetime.fromisoformat(value).replace(tzinfo=UTC)


def add_policy_bill(args: argparse.Namespace) -> None:
    """Create a half-yearly recurring bill and link matching historical debits."""
    load_settings()
    SessionFactory = get_session_factory()

    hist_txs = []
    with SessionFactory() as session:
        if args.tx_id:
            hist_txs = session.scalars(
                select(Transaction)
                .where(
                    Transaction.id.in_(args.tx_id),
                    Transaction.transaction_type != "not_a_transaction",
                )
                .order_by(Transaction.transaction_date.desc())
            ).all()
        latest_tx = hist_txs[0] if hist_txs else None
        bill_name = f"LIC Policy {args.policy_number}"
        next_due = _parse_date(args.next_due) if args.next_due else None

        existing = session.scalars(
            select(Bill).where(Bill.name.ilike(f"%{args.policy_number}%"))
        ).first()
        if existing:
            rt = session.get(RecurringTransaction, existing.recurring_transaction_id)
            linked_added = 0
            for tx in hist_txs:
                already_linked = session.scalars(
                    select(TransactionRecurringLink).where(
                        TransactionRecurringLink.transaction_id == tx.id,
                        TransactionRecurringLink.recurring_transaction_id
                        == existing.recurring_transaction_id,
                    )
                ).first()
                if not already_linked:
                    session.add(
                        TransactionRecurringLink(
                            id=str(uuid.uuid4()),
                            transaction_id=tx.id,
                            recurring_transaction_id=existing.recurring_transaction_id,
                            match_type="manual",
                            confidence=1.0,
                        )
                    )
                    linked_added += 1
            if latest_tx and existing.last_paid_date is None:
                existing.last_paid_date = latest_tx.transaction_date
                existing.last_paid_amount = float(latest_tx.amount)
            session.commit()
            total_links = session.scalars(
                select(TransactionRecurringLink).where(
                    TransactionRecurringLink.recurring_transaction_id
                    == existing.recurring_transaction_id
                )
            ).all()
            print(
                f"Bill already exists: {existing.name} (Bill ID: {existing.id}, "
                f"RT ID: {existing.recurring_transaction_id}, freq={rt.frequency if rt else '?'}, "
                f"next_due={rt.next_expected_date.date().isoformat() if rt and rt.next_expected_date else None}, "
                f"last_paid={existing.last_paid_date}, links={len(total_links)}, newly_linked={linked_added})"
            )
            return

        merchant = (
            session.scalars(
                select(Merchant).where(Merchant.normalized_key == "lic_insurance")
            ).first()
            or session.scalars(select(Merchant).where(Merchant.display_name.ilike("%lic%"))).first()
        )

        category = (
            session.scalars(select(Category).where(Category.name.ilike("%insurance%"))).first()
            or session.scalars(select(Category).where(Category.name == "Family")).first()
            or session.scalars(select(Category).where(Category.name == "Other")).first()
        )

        rt_id = str(uuid.uuid4())
        bill_id = str(uuid.uuid4())

        rt = RecurringTransaction(
            id=rt_id,
            name=bill_name,
            expected_amount=args.amount,
            frequency="half_yearly",
            interval_days=182,
            expected_day=args.expected_day,
            date_tolerance_days=15,
            merchant_id=merchant.id if merchant else None,
            category_id=category.id if category else None,
            status="active",
            confidence=1.0,
            next_expected_date=next_due,
            created_at=utcnow(),
            updated_at=utcnow(),
        )
        session.add(rt)
        session.flush()

        bill = Bill(
            id=bill_id,
            recurring_transaction_id=rt.id,
            name=bill_name,
            bill_type="INSURANCE",
            autopay=False,
            minimum_amount=args.min_amount if args.min_amount is not None else args.amount,
            max_amount=args.max_amount if args.max_amount is not None else args.amount,
            average_amount=args.amount,
            last_paid_date=latest_tx.transaction_date if latest_tx else None,
            last_paid_amount=float(latest_tx.amount) if latest_tx else args.amount,
            next_expected_amount=args.amount,
            status="active",
        )
        session.add(bill)
        session.flush()

        linked_count = 0
        for tx in hist_txs:
            already_linked = session.scalars(
                select(TransactionRecurringLink).where(
                    TransactionRecurringLink.transaction_id == tx.id,
                    TransactionRecurringLink.recurring_transaction_id == rt.id,
                )
            ).first()
            if already_linked:
                continue
            session.add(
                TransactionRecurringLink(
                    id=str(uuid.uuid4()),
                    transaction_id=tx.id,
                    recurring_transaction_id=rt.id,
                    match_type="manual",
                    confidence=1.0,
                )
            )
            linked_count += 1

        session.commit()

        print(f"Created bill: {bill.name} (Bill ID: {bill.id}, RT ID: {rt.id})")
        print(
            f"  bill_type={bill.bill_type}, frequency={rt.frequency}, expected_day={rt.expected_day}"
        )
        print(
            f"  expected_amount={rt.expected_amount}, next_expected_date={rt.next_expected_date.date().isoformat() if rt.next_expected_date else None}"
        )
        print(
            f"  category={category.name if category else None}, merchant={merchant.display_name if merchant else None}"
        )
        print(
            f"  linked_transactions={linked_count} ({[str(tx.transaction_date.date()) for tx in hist_txs]})"
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Add a half-yearly insurance policy bill.")
    parser.add_argument(
        "--policy-number", required=True, help="Policy number used in the bill name."
    )
    parser.add_argument("--amount", required=True, type=float, help="Expected premium amount.")
    parser.add_argument("--min-amount", type=float, default=None)
    parser.add_argument("--max-amount", type=float, default=None)
    parser.add_argument("--expected-day", type=int, default=1)
    parser.add_argument("--next-due", default=None, help="Next due date, YYYY-MM-DD.")
    parser.add_argument(
        "--tx-id",
        action="append",
        default=[],
        help="Historical transaction UUID to link (repeatable).",
    )
    add_policy_bill(parser.parse_args())


if __name__ == "__main__":
    main()
