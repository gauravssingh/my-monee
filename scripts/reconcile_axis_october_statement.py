"""Reprocess the October Axis statement and reconcile the user-confirmed balance.

The script is intentionally specific to the October 2026 Axis savings statement
and the balance confirmed by the user on December 6, 2026. It defaults to a
read-only preview. Applying it preserves transaction history and records the
unreconciled movement as a separate, excluded-from-spending ledger adjustment.

Usage:
    .venv/bin/python scripts/reconcile_axis_october_statement.py
    .venv/bin/python scripts/reconcile_axis_october_statement.py --apply
"""

from __future__ import annotations

import argparse
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from mymonee.config import get_settings
from mymonee.db.models import (
    Account,
    Category,
    CreditCardStatement,
    FinancialEvent,
    Posting,
    StatementAccount,
    StatementProcessingEvent,
    Transaction,
    new_id,
)
from mymonee.db.session import init_engine
from mymonee.mcp.readonly_db import get_readonly_session
from mymonee.services.ledger import verify_event_double_entry
from mymonee.statements.extractor import load_pdf_structure
from mymonee.statements.parsers.axis_bank import AxisBankParser
from mymonee.statements.service import extract_and_validate_statement
from mymonee.statements.validator import StatementValidator

STATEMENT_ID = "7a9e2740-eb53-476d-bcf2-b79dc963e74b"
ACCOUNT_NAME = "Axis Bank"
EXPECTED_LAST4 = "4821"
EXPECTED_PERIOD_END = datetime(2026, 10, 31, tzinfo=UTC)
AS_OF = datetime(2026, 12, 6, 12, tzinfo=UTC)
CONFIRMED_BALANCE = Decimal("225502.00")
ADJUSTMENT_REFERENCE = "user-confirmed-axis-balance:2026-12-06"


def _statement_and_account(session: Session) -> tuple[CreditCardStatement, Account]:
    statement = session.get(CreditCardStatement, STATEMENT_ID)
    account = session.scalar(select(Account).where(Account.name == ACCOUNT_NAME))
    if statement is None or account is None:
        raise RuntimeError("Axis statement or account record is missing")
    if (
        statement.issuer.upper() != "AXIS"
        or statement.statement_type != "BANK_ACCOUNT"
        or statement.statement_period_end is None
        or statement.statement_period_end.date() != EXPECTED_PERIOD_END.date()
    ):
        raise RuntimeError("The target statement no longer matches October 2026 Axis BANK_ACCOUNT")
    return statement, account


def _parsed_statement(statement: CreditCardStatement):
    pdf_path = statement.unlocked_file_path or statement.original_file_path
    if not pdf_path or not Path(pdf_path).is_file():
        raise RuntimeError("The saved October Axis PDF is missing")
    result = AxisBankParser().parse(load_pdf_structure(pdf_path))
    report = StatementValidator().validate(result)
    account = result.accounts[0] if result.accounts else None
    if (
        account is None
        or not account.masked_identifier.endswith(EXPECTED_LAST4)
        or result.summary is None
        or result.summary.period_end is None
        or result.summary.period_end.date() != EXPECTED_PERIOD_END.date()
    ):
        raise RuntimeError("The PDF does not identify the expected Axis account and period")
    if report.status != "VALIDATED" or not result.transactions:
        raise RuntimeError(
            f"Statement extraction did not validate: {report.status}; "
            f"transactions={len(result.transactions)}"
        )
    return result, report


def _latest_eligible_anchor(session: Session, account_id: str) -> tuple[datetime, Decimal] | None:
    row = session.execute(
        select(
            func.coalesce(
                CreditCardStatement.statement_period_end,
                CreditCardStatement.statement_date,
            ),
            StatementAccount.closing_balance,
        )
        .join(CreditCardStatement, CreditCardStatement.id == StatementAccount.statement_id)
        .where(
            StatementAccount.linked_account_id == account_id,
            StatementAccount.closing_balance.is_not(None),
            CreditCardStatement.statement_type == "BANK_ACCOUNT",
            CreditCardStatement.status.notin_(["INVALID_PDF", "NOT_A_STATEMENT"]),
        )
        .order_by(
            func.coalesce(
                CreditCardStatement.statement_period_end,
                CreditCardStatement.statement_date,
            ).desc(),
            CreditCardStatement.created_at.desc(),
        )
        .limit(1)
    ).first()
    if not row or row[0] is None or row[1] is None:
        return None
    return row[0], Decimal(str(row[1]))


def _balance_from_anchor(
    session: Session,
    account: Account,
    anchor: tuple[datetime, Decimal],
) -> Decimal:
    anchor_date, closing_balance = anchor
    cutoff = datetime(anchor_date.year, anchor_date.month, anchor_date.day, tzinfo=UTC) + timedelta(
        days=1
    )
    excluded_events = select(Transaction.financial_event_id).where(
        Transaction.financial_event_id.is_not(None),
        or_(
            Transaction.transaction_type.in_(["not_a_transaction", "declined"]),
            Transaction.is_duplicate.is_(True),
        ),
    )
    rows = session.execute(
        select(Posting.direction, func.coalesce(func.sum(Posting.amount), 0))
        .join(FinancialEvent, FinancialEvent.id == Posting.event_id)
        .where(
            Posting.account_id == account.id,
            Posting.event_id.not_in(excluded_events),
            FinancialEvent.event_date >= cutoff,
        )
        .group_by(Posting.direction)
    ).all()
    debits = Decimal(0)
    credits = Decimal(0)
    for direction, amount in rows:
        if str(direction).lower() == "debit":
            debits = Decimal(str(amount))
        else:
            credits = Decimal(str(amount))
    return closing_balance + credits - debits


def _has_november_statement(session: Session, account_id: str) -> bool:
    count = session.scalar(
        select(func.count())
        .select_from(StatementAccount)
        .join(CreditCardStatement, CreditCardStatement.id == StatementAccount.statement_id)
        .where(
            StatementAccount.linked_account_id == account_id,
            CreditCardStatement.issuer == "AXIS",
            CreditCardStatement.statement_type == "BANK_ACCOUNT",
            CreditCardStatement.statement_period_end >= datetime(2026, 11, 1, tzinfo=UTC),
            CreditCardStatement.statement_period_end < datetime(2026, 12, 1, tzinfo=UTC),
            CreditCardStatement.status.notin_(["INVALID_PDF", "NOT_A_STATEMENT"]),
        )
    )
    return bool(count)


def preview(session: Session) -> tuple[CreditCardStatement, Account, Decimal]:
    statement, account = _statement_and_account(session)
    parsed, report = _parsed_statement(statement)
    anchor = _latest_eligible_anchor(session, account.id)
    if anchor is None:
        raise RuntimeError("No eligible Axis bank statement anchor exists")
    balance_before = _balance_from_anchor(session, account, anchor)
    october_anchor = (EXPECTED_PERIOD_END, Decimal(str(parsed.accounts[0].closing_balance)))
    projected_from_october = _balance_from_anchor(session, account, october_anchor)
    adjustment = CONFIRMED_BALANCE - projected_from_october
    print(f"Statement status: {statement.status}")
    print(f"October statement transactions: {len(parsed.transactions)}")
    print(f"October statement validation: {report.status}")
    print(f"October closing balance: ₹{october_anchor[1]:,.2f}")
    print(f"Current projection from latest eligible statement: ₹{balance_before:,.2f}")
    print(f"Projection from October statement through December 6: ₹{projected_from_october:,.2f}")
    print(f"User-confirmed December 6 balance: ₹{CONFIRMED_BALANCE:,.2f}")
    print(f"Pending-statement reconciliation bridge: ₹{adjustment:,.2f}")
    print(f"November Axis bank statement present: {_has_november_statement(session, account.id)}")
    return statement, account, adjustment


def _record_statement_event(
    session: Session,
    statement_id: str,
    *,
    stage: str,
    status: str,
    message: str,
    metadata: dict[str, object],
) -> None:
    session.add(
        StatementProcessingEvent(
            id=new_id(),
            statement_id=statement_id,
            stage=stage,
            status=status,
            message=message,
            metadata_json=metadata,
            started_at=AS_OF,
            completed_at=AS_OF,
        )
    )


def apply(session: Session) -> None:
    statement, account = _statement_and_account(session)
    existing_adjustment = session.scalar(
        select(FinancialEvent).where(FinancialEvent.source_reference == ADJUSTMENT_REFERENCE)
    )
    if existing_adjustment:
        raise RuntimeError("The December 6 Axis balance reconciliation is already recorded")

    parsed, _report = _parsed_statement(statement)
    if statement.status == "NOT_A_STATEMENT":
        statement.status = "REVIEW_REQUIRED"
        statement.error_code = None
        statement.error_message = None
        session.commit()
        statement = extract_and_validate_statement(session, statement)
    elif statement.status != "VALIDATED":
        raise RuntimeError(f"Expected a dismissed or validated statement, found {statement.status}")

    session.refresh(statement)
    if statement.status != "VALIDATED":
        raise RuntimeError(f"Re-extraction ended in {statement.status}; no balance bridge added")

    statement_account = session.scalar(
        select(StatementAccount).where(
            StatementAccount.statement_id == statement.id,
            StatementAccount.linked_account_id == account.id,
        )
    )
    if statement_account is None or statement_account.closing_balance is None:
        raise RuntimeError("Re-extracted statement was not linked to the Axis account")

    anchor = _latest_eligible_anchor(session, account.id)
    if anchor is None or anchor[0].date() != EXPECTED_PERIOD_END.date():
        raise RuntimeError("The October statement did not become the latest eligible anchor")
    projected = _balance_from_anchor(session, account, anchor)
    adjustment = CONFIRMED_BALANCE - projected
    if adjustment == 0:
        raise RuntimeError("No adjustment is needed; refusing to add a zero-amount event")

    other_category = session.scalar(select(Category).where(Category.slug == "other"))
    if other_category is None:
        raise RuntimeError("The Other category is missing; cannot balance the adjustment event")

    description = (
        "User-confirmed Axis balance reconciliation bridge as of 2026-12-06; "
        "November statement pending."
    )
    event = FinancialEvent(
        id=new_id(),
        event_type="balance_reconciliation",
        event_date=AS_OF,
        source="manual",
        source_reference=ADJUSTMENT_REFERENCE,
        description=description,
        status="completed",
        metadata_json={
            "account_id": account.id,
            "anchor_date": anchor[0].date().isoformat(),
            "anchor_closing_balance": str(anchor[1]),
            "projected_balance_before_adjustment": str(projected),
            "user_confirmed_balance": str(CONFIRMED_BALANCE),
            "pending_statement_period": "2026-11",
        },
    )
    session.add(event)
    session.flush()

    direction = "credit" if adjustment > 0 else "debit"
    amount = abs(adjustment)
    transaction = Transaction(
        id=new_id(),
        financial_event_id=event.id,
        source="manual",
        transaction_date=AS_OF,
        amount=amount,
        currency="INR",
        direction=direction,
        transaction_type="other",
        merchant_raw="Balance reconciliation",
        merchant_normalized="Balance reconciliation",
        account=account.name,
        description=description,
        category_id=other_category.id,
        classification_confidence=1.0,
        classification_source="user",
        classification_signals={
            "rule": "user_confirmed_balance_reconciliation",
            "pending_statement_period": "2026-11",
        },
        user_verified=True,
        is_duplicate=False,
        is_refund=False,
        is_transfer=False,
        excludes_from_spending=True,
        needs_review=False,
        extra_json={"balance_reconciliation_reference": ADJUSTMENT_REFERENCE},
    )
    session.add(transaction)
    session.flush()

    session.add_all(
        [
            Posting(
                id=new_id(),
                event_id=event.id,
                account_id=account.id,
                amount=amount,
                direction=direction,
                posting_type="asset_increase" if direction == "credit" else "asset_decrease",
            ),
            Posting(
                id=new_id(),
                event_id=event.id,
                category_id=other_category.id,
                amount=amount,
                direction="debit" if direction == "credit" else "credit",
                posting_type="balance_adjustment",
            ),
        ]
    )
    session.flush()

    balanced, debits, credits = verify_event_double_entry(session, event.id)
    if not balanced:
        raise RuntimeError(
            f"Balance adjustment is not double-entry balanced: {debits} != {credits}"
        )

    _record_statement_event(
        session,
        statement.id,
        stage="MANUAL_REVIEW",
        status="CORRECTED",
        message=(
            "Reclassified the October 2026 Axis relationship PDF as a bank statement after "
            f"review and re-extracted {len(parsed.transactions)} transaction rows."
        ),
        metadata={"prior_status": "NOT_A_STATEMENT", "transaction_count": len(parsed.transactions)},
    )
    if not _has_november_statement(session, account.id):
        _record_statement_event(
            session,
            statement.id,
            stage="STATEMENT_COVERAGE",
            status="WARNING",
            message=(
                "No Axis bank account statement covering November 2026 is present in MyMonee "
                "as of December 6, 2026. The balance bridge is provisional until that statement "
                "can be reconciled."
            ),
            metadata={
                "missing_period": "2026-11",
                "as_of": "2026-12-06",
                "reconciliation_adjustment": str(adjustment),
            },
        )

    session.flush()
    # The newly inserted bridge is already included in the posting projection.
    final_balance = _balance_from_anchor(session, account, anchor)
    if final_balance != CONFIRMED_BALANCE:
        raise RuntimeError(
            f"Projected Axis balance {final_balance} does not equal confirmed {CONFIRMED_BALANCE}"
        )
    session.commit()
    print(f"Re-extracted Axis statement transactions: {len(parsed.transactions)}")
    print(f"Recorded provisional bridge: ₹{adjustment:,.2f}")
    print(f"Axis projected balance after reconciliation: ₹{final_balance:,.2f}")
    print("ICICI account and its statement records were not modified.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Re-extract the statement and record the provisional balance bridge.",
    )
    args = parser.parse_args()
    settings = get_settings()

    if not args.apply:
        with get_readonly_session(settings) as session:
            preview(session)
        print("\n[DRY RUN] No database records were changed. Pass --apply to apply these changes.")
        return 0

    engine = init_engine(settings)
    with Session(engine, autoflush=False, expire_on_commit=False) as session:
        preview(session)
        apply(session)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"Reconciliation stopped: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
