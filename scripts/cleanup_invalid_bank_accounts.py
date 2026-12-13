"""Safely reassign postings/transactions from invalid auto-created bank/UPI accounts and delete them.

Usage:
    .venv/bin/python scripts/cleanup_invalid_bank_accounts.py --dry-run
    .venv/bin/python scripts/cleanup_invalid_bank_accounts.py --execute
"""

from __future__ import annotations

import argparse
import re
import sys

from sqlalchemy import select
from sqlalchemy.orm import Session

from mymonee.config import get_settings
from mymonee.db.models import (
    Account,
    CreditCardStatement,
    IncomeSource,
    PasswordProfile,
    Posting,
    RecurringTransaction,
    StatementAccount,
    Transaction,
)
from mymonee.db.session import get_session_factory, init_db

INVALID_MASKED_ACCOUNT_RE = re.compile(r"^\*{4}\d{4}\s+Account$")


def _format_tx_account(acc: Account) -> str:
    if acc.card_last4:
        return f"{acc.name} (XX{acc.card_last4})"
    if acc.account_number_masked:
        num = acc.account_number_masked
        num_str = f"XX{num}" if not num.startswith("XX") else num
        return f"{acc.name} ({num_str})"
    return acc.name


def is_invalid_auto_account(acc: Account) -> bool:
    """Identify auto-created UPI / bogus masked BANK accounts."""
    if acc.account_type.upper() != "BANK":
        return False
    if acc.name.startswith("UPI ") or acc.name.strip().lower() == "upi account":
        return True
    return bool(INVALID_MASKED_ACCOUNT_RE.match(acc.name))


def _pick_target_account(
    acc: Account,
    tx: Transaction | None,
    *,
    default_cash: Account,
    fastag_wallet: Account | None,
    icici_bank: Account | None,
) -> Account:
    desc = f"{(tx.description or '') if tx else ''} {(tx.merchant_raw or '') if tx else ''}".lower()
    if fastag_wallet and ("wallet" in desc or "fastag" in desc or acc.name == "****9630 Account"):
        return fastag_wallet
    if icici_bank and "icici bank savings account xx143" in desc:
        return icici_bank
    return default_cash


def cleanup_invalid_accounts(session: Session, *, execute: bool = False) -> dict[str, int]:
    all_accounts = session.scalars(select(Account).order_by(Account.name)).all()
    by_name = {a.name: a for a in all_accounts}

    default_cash = by_name.get("Default Cash Account")
    if not default_cash:
        raise RuntimeError("Canonical 'Default Cash Account' not found; aborting.")

    fastag_wallet = by_name.get("FASTag Wallet")
    icici_bank = by_name.get("ICICI Bank")

    invalid_accounts = [a for a in all_accounts if is_invalid_auto_account(a)]
    if not invalid_accounts:
        print("No invalid auto-created BANK/UPI accounts found.")
        return {"accounts_deleted": 0, "postings_moved": 0, "transactions_updated": 0}

    print(f"Found {len(invalid_accounts)} invalid auto-created account(s):")
    postings_moved = 0
    transactions_updated = 0
    accounts_deleted = 0

    for acc in invalid_accounts:
        postings = session.scalars(select(Posting).where(Posting.account_id == acc.id)).all()
        fk_refs = sum(
            session.query(model).filter(getattr(model, attr) == acc.id).count()
            for model, attr in [
                (IncomeSource, "account_id"),
                (RecurringTransaction, "account_id"),
                (CreditCardStatement, "account_id"),
                (StatementAccount, "linked_account_id"),
                (PasswordProfile, "account_id"),
            ]
        )
        print(
            f"  - {acc.name!r} (id={acc.id[:8]}, type={acc.account_type}, postings={len(postings)}, fk_refs={fk_refs})"
        )
        if fk_refs > 0:
            print(
                f"    Skipping deletion of {acc.name!r} because it has {fk_refs} foreign-key reference(s)."
            )
            continue

        for posting in postings:
            tx = session.scalar(
                select(Transaction).where(Transaction.financial_event_id == posting.event_id)
            )
            target = _pick_target_account(
                acc,
                tx,
                default_cash=default_cash,
                fastag_wallet=fastag_wallet,
                icici_bank=icici_bank,
            )
            target_tx_account = _format_tx_account(target)
            print(
                f"      posting {posting.id[:8]} -> {target.name!r} "
                f"(tx={(tx.id[:8] if tx else 'none')}, desc={(tx.description or '')[:45] if tx else ''!r})"
            )
            if execute:
                posting.account_id = target.id
                if tx is not None:
                    tx.account = target_tx_account
                    # Clear truncated email addresses falsely saved as upi_id and bogus wallet card '9630'
                    if (
                        acc.name.startswith("UPI ")
                        and tx.upi_id
                        and acc.upi_identifier_masked == tx.upi_id
                    ):
                        tx.upi_id = None
                    if acc.name == "****9630 Account" and tx.card == "9630":
                        tx.card = None
                    transactions_updated += 1
            postings_moved += 1

        if execute:
            session.flush()
            session.delete(acc)
            accounts_deleted += 1

    if execute:
        session.commit()
        print(
            f"\nCleanup complete: deleted {accounts_deleted} account(s), "
            f"moved {postings_moved} posting(s), updated {transactions_updated} transaction(s)."
        )
    else:
        print(
            f"\n[DRY RUN] Would delete {len(invalid_accounts)} account(s) and move "
            f"{postings_moved} posting(s). Re-run with --execute to apply."
        )

    return {
        "accounts_deleted": accounts_deleted,
        "postings_moved": postings_moved,
        "transactions_updated": transactions_updated,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Clean up invalid auto-created BANK/UPI accounts.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview changes without modifying the database (default).",
    )
    group.add_argument(
        "--execute", action="store_true", help="Apply changes to the SQLite database."
    )
    args = parser.parse_args()

    settings = get_settings()
    init_db(settings)
    session_factory = get_session_factory()
    with session_factory() as session:
        cleanup_invalid_accounts(session, execute=bool(args.execute))
    return 0


if __name__ == "__main__":
    sys.exit(main())
