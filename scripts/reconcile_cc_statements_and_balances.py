"""Repair credit card statement metadata/links, classify CC payments, and verify balances.

Usage:
    .venv/bin/python scripts/reconcile_cc_statements_and_balances.py --dry-run
    .venv/bin/python scripts/reconcile_cc_statements_and_balances.py --execute
"""

from __future__ import annotations

import argparse
import sys

from sqlalchemy import select
from sqlalchemy.orm import Session

from mymonee.config import get_settings
from mymonee.db.models import Account, CreditCardStatement, Email, StatementAccount
from mymonee.db.session import get_session_factory, init_db
from mymonee.services.credit_cards import reconcile_credit_card_payments
from mymonee.services.ledger import calculate_ledger_balances
from mymonee.statements.discovery import extract_statement_metadata


def run_repair(session: Session, *, execute: bool = False) -> None:
    all_accounts = {a.id: a for a in session.scalars(select(Account)).all()}
    by_name = {a.name: a for a in all_accounts.values()}

    # 0. Remove duplicate DOWNLOAD_FAILED statements when another record exists for same email+filename
    failed_stmts = session.scalars(
        select(CreditCardStatement).where(CreditCardStatement.status == "DOWNLOAD_FAILED")
    ).all()
    dup_failed_removed = 0
    for f_stmt in failed_stmts:
        if not f_stmt.source_email_id or not f_stmt.original_filename:
            continue
        real_copy = session.scalars(
            select(CreditCardStatement).where(
                CreditCardStatement.id != f_stmt.id,
                CreditCardStatement.source_email_id == f_stmt.source_email_id,
                CreditCardStatement.original_filename == f_stmt.original_filename,
                CreditCardStatement.status != "DOWNLOAD_FAILED",
            )
        ).first()
        if real_copy:
            print(
                f"  [Dup Failed Stmt] Removing {f_stmt.original_filename!r} ({f_stmt.id[:8]}, DOWNLOAD_FAILED) "
                f"— superseded by {real_copy.id[:8]} ({real_copy.status})"
            )
            if execute:
                session.delete(f_stmt)
            dup_failed_removed += 1

    # 1. Fix Scapia truncated email total_amount_due values (e.g. 204 -> 204391.00)
    scapia_stmts = session.scalars(
        select(CreditCardStatement).where(
            CreditCardStatement.issuer == "SCAPIA",
            CreditCardStatement.statement_type == "CREDIT_CARD",
        )
    ).all()
    due_fixes = 0
    for stmt in scapia_stmts:
        if not stmt.source_email_id:
            continue
        email = session.get(Email, stmt.source_email_id)
        if not email:
            continue
        meta = extract_statement_metadata(
            email.subject or "",
            email.snippet or "",
            email.body_text or "",
            email.received_at,
        )
        new_due = meta.get("total_amount_due")
        if new_due is not None and (
            stmt.total_amount_due is None or abs(float(stmt.total_amount_due) - new_due) > 1.0
        ):
            print(
                f"  [Due Fix] {stmt.issuer} {stmt.statement_date.date() if stmt.statement_date else ''} "
                f"{stmt.id[:8]}: {stmt.total_amount_due} -> {new_due}"
            )
            if execute:
                stmt.total_amount_due = new_due
            due_fixes += 1

    # 2. Backfill mislinked CREDIT_CARD statement account_id / card_last4 from StatementAccount
    cc_stmts = session.scalars(
        select(CreditCardStatement).where(CreditCardStatement.statement_type == "CREDIT_CARD")
    ).all()
    link_fixes = 0
    for stmt in cc_stmts:
        if (stmt.issuer or "").upper() not in ("AXIS", "SCAPIA"):
            continue
        s_accs = session.scalars(
            select(StatementAccount).where(StatementAccount.statement_id == stmt.id)
        ).all()
        for sa in s_accs:
            if sa.linked_account_id and sa.linked_account_id in all_accounts:
                target_acc = all_accounts[sa.linked_account_id]
                if target_acc.is_liability and (
                    stmt.account_id != target_acc.id
                    or (sa.account_identifier and stmt.card_last4 != sa.account_identifier[:4])
                ):
                    print(
                        f"  [Link Fix] {stmt.issuer} {stmt.statement_date.date() if stmt.statement_date else ''} "
                        f"{stmt.id[:8]}: account={stmt.account_id} -> {target_acc.name!r} "
                        f"(card_last4={sa.account_identifier})"
                    )
                    if execute:
                        stmt.account_id = target_acc.id
                        if sa.account_identifier and len(sa.account_identifier) >= 4:
                            stmt.card_last4 = sa.account_identifier[:4]
                    link_fixes += 1
                break

    # 3. Link Scapia RuPay (5287) co-billed virtual card to Scapia VISA (6402)
    scapia_visa = by_name.get("Scapia VISA Credit Card")
    scapia_rupay = by_name.get("Scapia RuPay Credit Card")
    if scapia_visa and scapia_rupay:
        meta = dict(scapia_rupay.metadata_json or {})
        if meta.get("primary_card_account_id") != scapia_visa.id:
            print(
                f"  [Co-Billed Link] {scapia_rupay.name!r} (5287) -> primary {scapia_visa.name!r} (6402)"
            )
            if execute:
                meta["primary_card_account_id"] = scapia_visa.id
                scapia_rupay.metadata_json = meta

    if execute:
        session.flush()

    # 4. Run CC payment classifier & statement-due matcher
    recon = reconcile_credit_card_payments(session, apply_classification=execute)
    print(
        f"\nEvaluated {len(recon.statements)} CC statement(s); "
        f"classified {len(recon.classified_transactions)} payment transaction(s)."
    )
    for s in recon.statements[:16]:
        card_name = (
            all_accounts[s.account_id].name if s.account_id in all_accounts else s.account_id
        )
        print(
            f"  {s.statement_date.date()} | {card_name:30s} | "
            f"Due: {s.due_amount:>10,.2f} | Paid: {s.paid_amount:>10,.2f} | {s.payment_status}"
        )

    if execute:
        session.commit()
        summary = calculate_ledger_balances(session)
        print("\nRecalculated Credit Card Balances:")
        for proj in summary.accounts:
            if proj.is_liability:
                print(
                    f"  {proj.name:32s}: ₹{proj.current_balance:>10,.2f} "
                    f"(last_due={proj.statement_due}, status={proj.statement_payment_status}, "
                    f"unbilled={proj.unbilled_spend})"
                )
        print(f"Total Liabilities: ₹{summary.total_liabilities:,.2f}")
    else:
        print(
            f"\n[DRY RUN] Would remove {dup_failed_removed} duplicate failed statement(s), "
            f"fix {due_fixes} due amount(s), {link_fixes} statement link(s), "
            f"and classify {len(recon.classified_transactions)} payment(s). Re-run with --execute to apply."
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="Repair CC statements and reconcile CC payments.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--dry-run", action="store_true", help="Preview changes (default).")
    group.add_argument("--execute", action="store_true", help="Apply changes to SQLite DB.")
    args = parser.parse_args()

    settings = get_settings()
    init_db(settings)
    session_factory = get_session_factory()
    with session_factory() as session:
        run_repair(session, execute=bool(args.execute))
    return 0


if __name__ == "__main__":
    sys.exit(main())
