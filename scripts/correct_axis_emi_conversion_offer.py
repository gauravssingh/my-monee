"""Correct a card purchase misread as an EMI conversion offer.

Defaults to a read-only preview. Applying changes only the transaction selected
by ID after verifying it is an Axis card alert whose source email says the
transaction can be converted into EMI. Its existing category and all other
transaction fields are preserved.

Usage:
    .venv/bin/python scripts/correct_axis_emi_conversion_offer.py TRANSACTION_ID
    .venv/bin/python scripts/correct_axis_emi_conversion_offer.py TRANSACTION_ID --apply
"""

from __future__ import annotations

import argparse
import re
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from mymonee.db.models import Category, Email, Subcategory, Transaction
from mymonee.db.session import get_session_factory

CONVERSION_OFFER = re.compile(
    r"\bto\s+convert\s+(?:this|the)\s+transaction\s+into\s+emi\b", re.IGNORECASE
)


def _find_target(session: Session, transaction_id: str) -> tuple[Transaction, Email, str | None]:
    transaction = session.get(Transaction, transaction_id)
    if transaction is None:
        raise RuntimeError("The selected transaction was not found")
    if (
        transaction.source != "gmail:axis_alerts"
        or "axis bank rewards credit card" not in (transaction.account or "").lower()
    ):
        raise RuntimeError("The selected transaction is not an Axis Rewards card alert")
    if transaction.source_email_id is None:
        raise RuntimeError("The transaction has no source email to validate")
    email = session.get(Email, transaction.source_email_id)
    if email is None:
        raise RuntimeError("The transaction's source email is missing")
    evidence = f"{email.subject or ''}\n{email.body_text or ''}\n{email.body_html or ''}"
    if not CONVERSION_OFFER.search(evidence):
        raise RuntimeError("The source email no longer contains the EMI conversion offer")

    category = session.get(Category, transaction.category_id) if transaction.category_id else None
    subcategory = (
        session.get(Subcategory, transaction.subcategory_id) if transaction.subcategory_id else None
    )
    category_label = (
        "/".join(
            value
            for value in (
                category.name if category else None,
                subcategory.name if subcategory else None,
            )
            if value
        )
        or None
    )
    return transaction, email, category_label


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("transaction_id", help="ID of the transaction to inspect and correct")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="change the transaction type from emi to purchase and save an audit note",
    )
    args = parser.parse_args()

    session = get_session_factory()()
    try:
        transaction, email, category_label = _find_target(session, args.transaction_id)
        if transaction.transaction_type == "purchase":
            print("Transaction type is already purchase; no change needed.")
            return 0
        if transaction.transaction_type != "emi":
            raise RuntimeError(
                f"Expected transaction_type 'emi', found {transaction.transaction_type!r}"
            )

        print(
            f"Target: Axis Rewards ••{transaction.card or 'unknown'}, "
            f"{transaction.transaction_date.date().isoformat()}, INR {transaction.amount}; "
            f"transaction type emi -> purchase; category preserved: {category_label or 'none'}; "
            f"source email: {email.subject or '(no subject)'}."
        )
        if not args.apply:
            print("Preview only. Re-run with --apply to save this correction.")
            return 0

        extra = dict(transaction.extra_json or {})
        extra["manual_transaction_type_correction"] = {
            "previous": "emi",
            "current": "purchase",
            "reason": "Source alert offered to convert the transaction into EMI; it did not confirm an EMI charge.",
            "corrected_at": datetime.now(UTC).isoformat(),
        }
        transaction.transaction_type = "purchase"
        transaction.extra_json = extra
        transaction.updated_at = datetime.now(UTC)
        session.commit()
        print("Correction saved; the user-selected category and other fields were preserved.")
        return 0
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


if __name__ == "__main__":
    raise SystemExit(main())
