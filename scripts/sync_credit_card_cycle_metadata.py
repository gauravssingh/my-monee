"""Backfill credit-card cycle metadata from saved statements and matched payments.

By default this command previews changes using a read-only database connection. Pass
``--apply`` to write only parsed statement due dates, statement-summary due dates, and
the related account cycle/payment fields. It does not alter transaction amounts or types.

Usage:
    .venv/bin/python scripts/sync_credit_card_cycle_metadata.py
    .venv/bin/python scripts/sync_credit_card_cycle_metadata.py --apply
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from mymonee.config import get_settings
from mymonee.db.models import CreditCardStatement
from mymonee.db.session import init_engine
from mymonee.mcp.readonly_db import get_readonly_session
from mymonee.services.credit_cards import (
    _resolve_cc_accounts,
    reconcile_credit_card_payments,
    sync_credit_card_core_records,
)
from mymonee.statements.extractor import load_pdf_structure
from mymonee.statements.parsers.axis_credit_card import AxisCreditCardParser

CYCLE_FIELDS = (
    "billing_cycle_start_day",
    "billing_cycle_end_day",
    "statement_release_day",
    "payment_due_day",
    "last_payment_date",
)


def _backfill_axis_due_dates(session: Session) -> tuple[int, int]:
    statements = session.scalars(
        select(CreditCardStatement).where(
            CreditCardStatement.statement_type == "CREDIT_CARD",
            CreditCardStatement.issuer == "AXIS",
            CreditCardStatement.status.notin_(["INVALID_PDF", "NOT_A_STATEMENT"]),
        )
    ).all()
    parser = AxisCreditCardParser()
    updated_statements = 0
    conflicts = 0

    for statement in statements:
        path = statement.unlocked_file_path or statement.original_file_path
        if not path or not Path(path).is_file():
            continue
        parsed = parser.parse(load_pdf_structure(path))
        parsed_account = parsed.accounts[0] if parsed.accounts else None
        summary = parsed.summary
        if (
            parsed_account is None
            or not statement.card_last4
            or parsed_account.account_identifier != statement.card_last4
            or summary is None
            or summary.due_date is None
            or summary.period_end is None
            or statement.statement_period_end is None
            or summary.period_end.date() != statement.statement_period_end.date()
        ):
            continue

        if (
            statement.payment_due_date
            and statement.payment_due_date.date() != summary.due_date.date()
        ):
            conflicts += 1
            continue

        if (
            statement.summary is not None
            and statement.summary.due_date is not None
            and statement.summary.due_date.date() != summary.due_date.date()
        ):
            conflicts += 1
            continue

        changed = False
        if statement.payment_due_date is None:
            statement.payment_due_date = summary.due_date
            changed = True
        if statement.summary is not None and statement.summary.due_date is None:
            statement.summary.due_date = summary.due_date
            changed = True

        if changed:
            updated_statements += 1

    return updated_statements, conflicts


def _sync(
    session: Session,
) -> tuple[int, int, list[tuple[str, str, dict[str, object], dict[str, object]]]]:
    cc_by_id, _, _ = _resolve_cc_accounts(session)
    before = {
        account_id: {field: getattr(account, field) for field in CYCLE_FIELDS}
        for account_id, account in cc_by_id.items()
    }
    recon = reconcile_credit_card_payments(session, apply_classification=False)
    updated_accounts = sync_credit_card_core_records(session, recon=recon)
    changes = []
    for account_id, account in cc_by_id.items():
        old = before[account_id]
        new = {field: getattr(account, field) for field in CYCLE_FIELDS}
        if old != new:
            changes.append((account.name, account.card_last4 or "", old, new))
    return updated_accounts, len(cc_by_id), changes


def _report(
    session: Session,
) -> tuple[int, int, list[tuple[str, str, dict[str, object], dict[str, object]]]]:
    due_updates, conflicts = _backfill_axis_due_dates(session)
    updated_accounts, total_accounts, changes = _sync(session)
    print(f"Axis statement due dates recovered from saved PDFs: {due_updates}")
    print(f"Conflicting existing due dates preserved: {conflicts}")
    print(f"Accounts with proposed updates: {updated_accounts} / {total_accounts}")
    for name, last4, before, after in changes:
        print(f"{name} ****{last4}")
        for field in CYCLE_FIELDS:
            if before[field] != after[field]:
                print(f"  {field}: {before[field]} -> {after[field]}")
    return due_updates, updated_accounts, changes


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Persist parsed Axis due dates and inferred card metadata.",
    )
    args = parser.parse_args()
    settings = get_settings()

    if not args.apply:
        with get_readonly_session(settings) as session:
            _report(session)
        print("\n[DRY RUN] No database records were changed. Pass --apply to apply these updates.")
        return 0

    engine = init_engine(settings)
    with Session(engine, autoflush=False, expire_on_commit=False) as session:
        _report(session)
        session.commit()
    print("Credit-card cycle metadata saved.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"Credit-card metadata sync stopped: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
