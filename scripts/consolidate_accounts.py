"""Consolidate accounts and clean up junk/artifact accounts in SQLite ledger safely."""

from __future__ import annotations

import argparse

from sqlalchemy import select, update

from mymonee.db.models import Account, Posting, RecurringTransaction, Transaction
from mymonee.db.session import get_session_factory


def consolidate_accounts(*, apply: bool = False) -> None:
    SessionLocal = get_session_factory()
    with SessionLocal() as session:
        # 1. Fetch all accounts
        all_accounts = session.scalars(select(Account)).all()
        acc_by_name = {a.name: a for a in all_accounts}

        # Canonical mapping targeting existing account objects to preserve PKs
        # (name, new_name, type, last4_card, masked_num, is_asset, is_liab)
        target_mappings = [
            ("Axis Bank", "Axis Bank (XX4821)", "BANK", None, "****4821", True, False),
            (
                "Standard Chartered",
                "Standard Chartered Bank (XX3918)",
                "BANK",
                None,
                "****3918",
                True,
                False,
            ),
            ("XXXX43 Account", "ICICI Bank (XX2746)", "BANK", None, "****2746", True, False),
            (
                "Credit Card 7315",
                "Axis Bank Credit Card (XX7315)",
                "CREDIT_CARD",
                "7315",
                None,
                False,
                True,
            ),
            (
                "Credit Card 6402",
                "Scapia VISA Credit Card (XX6402)",
                "CREDIT_CARD",
                "6402",
                None,
                False,
                True,
            ),
            (
                "Credit Card 5287",
                "Scapia RuPay Credit Card (XX5287)",
                "CREDIT_CARD",
                "5287",
                None,
                False,
                True,
            ),
            ("Credit Card 1323", "Credit Card (XX1323)", "CREDIT_CARD", "1323", None, False, True),
            ("FASTag Wallet", "FASTag Wallet", "WALLET", None, None, True, False),
            ("Default Cash Account", "Default Cash Account", "CASH", None, None, True, False),
        ]

        canonical_accounts: dict[str, Account] = {}

        for old_key, new_name, acc_type, card4, num_masked, is_asset, is_liab in target_mappings:
            acc = acc_by_name.get(old_key) or acc_by_name.get(new_name)
            if not acc:
                acc = Account(
                    name=new_name,
                    account_type=acc_type,
                    account_number_masked=num_masked,
                    card_last4=card4,
                    is_asset=is_asset,
                    is_liability=is_liab,
                    currency="INR",
                )
                if apply:
                    session.add(acc)
                    session.flush()
            else:
                if apply:
                    acc.name = new_name
                    acc.account_type = acc_type
                    acc.account_number_masked = num_masked
                    acc.card_last4 = card4
                    acc.is_asset = is_asset
                    acc.is_liability = is_liab
            canonical_accounts[new_name] = acc

        canonical_ids = {a.id for a in canonical_accounts.values()}

        # 2. Relink transactions
        all_txs = session.scalars(select(Transaction)).all()
        relinked_tx_count = 0

        for tx in all_txs:
            old_acc = tx.account
            old_card = tx.card
            desc = tx.description or ""

            # Axis Bank (XX4821)
            if (
                old_acc
                in [
                    "****4821",
                    "XX4821",
                    "Axis Bank",
                    "****3527",
                    "XXXX000",
                    "XXXX111",
                    "****4093",
                    "Axis Bank (XX4821)",
                ]
                or "A/c no. XX4821" in desc
                or "Axis Bank A/c" in desc
            ):
                new_acc = "Axis Bank (XX4821)"
                if tx.account != new_acc:
                    if apply:
                        tx.account = new_acc
                    relinked_tx_count += 1

            # Standard Chartered Bank (XX3918)
            elif (
                old_acc
                in [
                    "****3918",
                    "Standard Chartered",
                    "Standard Chartered Bank",
                    "Standard Chartered Bank (XX3918)",
                ]
                or "Standard Chartered" in desc
            ):
                new_acc = "Standard Chartered Bank (XX3918)"
                if tx.account != new_acc:
                    if apply:
                        tx.account = new_acc
                    relinked_tx_count += 1

            # ICICI Bank (XX2746)
            elif (
                old_acc in ["XXXX43", "XX143", "****2746", "2746", "ICICI Bank (XX2746)"]
                or "ICICI Bank account" in desc
                or "ICICI Bank debit card" in desc
                or "Account XX143" in desc
            ):
                new_acc = "ICICI Bank (XX2746)"
                if tx.account != new_acc:
                    if apply:
                        tx.account = new_acc
                    relinked_tx_count += 1

            # Axis Bank Credit Card (XX7315)
            if (
                old_card in ["7315", "XX7315", "1234", "1391"]
                or "XX7315" in desc
                or "Rewards Credit Card ending XX51" in desc
                or (old_acc == "****1234")
            ):
                if apply:
                    tx.card = "7315"
                    tx.account = "Axis Bank Credit Card (XX7315)"
                relinked_tx_count += 1

            # Scapia VISA Credit Card (XX6402)
            elif old_card in ["6402", "XX6402"] or "ending in 6402" in desc or "XX6402" in desc:
                if apply:
                    tx.card = "6402"
                    tx.account = "Scapia VISA Credit Card (XX6402)"
                relinked_tx_count += 1

            # Scapia RuPay Credit Card (XX5287)
            elif old_card in ["5287", "XX5287"] or "ending in 5287" in desc or "XX5287" in desc:
                if apply:
                    tx.card = "5287"
                    tx.account = "Scapia RuPay Credit Card (XX5287)"
                relinked_tx_count += 1

            # Credit Card (XX1323)
            elif old_card in ["1323", "XX1323"] or "XX1323" in desc:
                if apply:
                    tx.card = "1323"
                    tx.account = "Credit Card (XX1323)"
                relinked_tx_count += 1

            # FASTag
            elif "FASTag" in desc:
                if apply:
                    tx.account = "FASTag Wallet"
                relinked_tx_count += 1

        # 3. Re-map Postings & Recurring Transactions pointing to non-canonical accounts
        axis_acc = canonical_accounts["Axis Bank (XX4821)"]

        # Default non-canonical postings to primary Axis account
        if apply:
            session.execute(
                update(Posting)
                .where(Posting.account_id.notin_(canonical_ids))
                .values(account_id=axis_acc.id)
            )
            session.execute(
                update(RecurringTransaction)
                .where(RecurringTransaction.account_id.notin_(canonical_ids))
                .values(account_id=axis_acc.id)
            )

        # 4. Safely delete orphan non-canonical accounts
        purged_count = 0
        for acc in all_accounts:
            if acc.id not in canonical_ids:
                purged_count += 1
                if apply:
                    session.delete(acc)

        if apply:
            session.commit()
            print("Successfully consolidated accounts!")
            print(f"  - Canonical accounts active (9): {list(canonical_accounts.keys())}")
            print(f"  - Purged junk/artifact accounts: {purged_count}")
            print(f"  - Relinked transactions: {relinked_tx_count}")
        else:
            print("[DRY-RUN] Consolidation Plan:")
            print(f"  - Canonical accounts to keep/rename (9): {list(canonical_accounts.keys())}")
            print(f"  - Junk accounts to purge: {purged_count}")
            print(f"  - Transactions to relink: {relinked_tx_count}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Consolidate accounts safely.")
    parser.add_argument("--apply", action="store_true", help="Apply consolidation.")
    args = parser.parse_args()
    consolidate_accounts(apply=args.apply)
