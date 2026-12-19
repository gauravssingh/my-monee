from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy.orm import Session

from mymonee.db.models import (
    Category,
    CreditCardStatement,
    Email,
    FinancialEvent,
    Posting,
    StatementTransaction,
    Transaction,
)
from mymonee.domain.enums import DataIssueStatus, EmailParseStatus, TransactionType
from mymonee.services.data_issues import (
    flag_transaction_issue,
    flag_transactions_bulk,
    list_data_issues,
    resolve_data_issues_bulk,
    summarize_data_issues,
)
from mymonee.statements.reconciliation import (
    match_statement_transaction,
    reconcile_statement_in_db,
)


def test_data_issues_lifecycle(db_session: Session) -> None:
    # 1. Create a dummy transaction
    tx = Transaction(
        amount=Decimal("1500.00"),
        currency="INR",
        direction="debit",
        transaction_date=datetime(2026, 8, 15, 12, 0, 0, tzinfo=UTC),
        merchant_raw="TEST MERCHANT",
        merchant_normalized="Test Merchant",
        source="gmail:test",
    )
    db_session.add(tx)
    db_session.commit()

    # 2. Flag an issue
    issue = flag_transaction_issue(
        db_session,
        tx.id,
        issue_type="duplicate",
        field_name="amount",
        suggested_value="1200",
        note="Possible duplicate charge",
    )
    assert issue.id is not None
    assert issue.status == DataIssueStatus.OPEN
    assert issue.reported_value == "1500.0000"

    # 3. List data issues
    issues_list = list_data_issues(db_session, status="open")
    assert issues_list["total"] >= 1
    found = any(item["id"] == issue.id for item in issues_list["items"])
    assert found is True

    # 4. Summarize data issues
    summary = summarize_data_issues(db_session, status="open")
    assert len(summary) >= 1
    assert any(s["issue_type"] == "duplicate" for s in summary)

    # 5. Resolve data issue
    resolved = resolve_data_issues_bulk(
        db_session,
        issue_ids=[issue.id],
        status=DataIssueStatus.RESOLVED,
        resolved_note="Verified not a duplicate",
    )
    assert len(resolved) == 1
    assert resolved[0].status == DataIssueStatus.RESOLVED
    assert resolved[0].resolved_at is not None

    # Only field-level flags write back; a duplicate flag's suggested amount stays inert.
    db_session.refresh(tx)
    assert tx.amount == Decimal("1500.00")

    # Verify open count decreased
    open_issues = list_data_issues(db_session, status="open")
    assert not any(item["id"] == issue.id for item in open_issues["items"])


def test_resolving_wrong_amount_applies_the_suggested_value(db_session: Session) -> None:
    tx = Transaction(
        amount=Decimal("1103269.04"),
        currency="INR",
        direction="debit",
        transaction_date=datetime(2026, 10, 19, tzinfo=UTC),
        merchant_raw="OPENROUTER,",
        merchant_normalized="Openrouter,",
        needs_review=True,
        source="gmail:test",
    )
    db_session.add(tx)
    db_session.commit()

    issue = flag_transaction_issue(
        db_session,
        tx.id,
        issue_type="wrong_amount",
        field_name="amount",
        suggested_value="₹2,457.63",
        note="Credit limit was parsed as the amount",
    )
    resolve_data_issues_bulk(
        db_session,
        issue_ids=[issue.id],
        status=DataIssueStatus.RESOLVED,
    )

    db_session.refresh(tx)
    assert tx.amount == Decimal("2457.63")
    assert tx.needs_review is False
    assert tx.user_verified is True


def test_resolving_with_an_invalid_amount_leaves_the_ledger_untouched(
    db_session: Session,
) -> None:
    tx = Transaction(
        amount=Decimal("1500.00"),
        currency="INR",
        direction="debit",
        transaction_date=datetime(2026, 8, 15, tzinfo=UTC),
        source="gmail:test",
    )
    db_session.add(tx)
    db_session.commit()
    issue = flag_transaction_issue(
        db_session,
        tx.id,
        issue_type="wrong_amount",
        field_name="amount",
        suggested_value="about 2k",
    )

    with pytest.raises(HTTPException) as excinfo:
        resolve_data_issues_bulk(
            db_session,
            issue_ids=[issue.id],
            status=DataIssueStatus.RESOLVED,
        )

    assert excinfo.value.status_code == 400
    db_session.refresh(tx)
    db_session.refresh(issue)
    assert tx.amount == Decimal("1500.00")
    assert issue.status == DataIssueStatus.OPEN


def test_resolving_wrong_date_and_merchant_updates_the_row(db_session: Session) -> None:
    tx = Transaction(
        amount=Decimal("99.00"),
        currency="INR",
        direction="debit",
        transaction_date=datetime(2026, 8, 15, 18, 30, tzinfo=UTC),
        merchant_raw="PYU*SWIGGY",
        merchant_normalized="Pyu*Swiggy",
        source="gmail:test",
    )
    db_session.add(tx)
    db_session.commit()

    date_issue = flag_transaction_issue(
        db_session,
        tx.id,
        issue_type="wrong_date",
        field_name="transaction_date",
        suggested_value="2026-08-12",
    )
    merchant_issue = flag_transaction_issue(
        db_session,
        tx.id,
        issue_type="wrong_merchant",
        field_name="merchant_raw",
        suggested_value="Swiggy",
    )
    resolve_data_issues_bulk(
        db_session,
        issue_ids=[date_issue.id, merchant_issue.id],
        status=DataIssueStatus.RESOLVED,
    )

    db_session.refresh(tx)
    assert tx.transaction_date.date().isoformat() == "2026-08-12"
    # A corrected calendar date keeps the original time of day.
    assert (tx.transaction_date.hour, tx.transaction_date.minute) == (18, 30)
    assert tx.merchant_raw == "Swiggy"
    assert tx.merchant_normalized == "Swiggy"


def test_flag_transactions_bulk(db_session: Session) -> None:
    tx1 = Transaction(
        amount=Decimal("200.00"),
        currency="INR",
        direction="debit",
        transaction_date=datetime(2026, 8, 1, tzinfo=UTC),
        source="gmail:test",
    )
    tx2 = Transaction(
        amount=Decimal("300.00"),
        currency="INR",
        direction="debit",
        transaction_date=datetime(2026, 8, 2, tzinfo=UTC),
        source="gmail:test",
    )
    db_session.add_all([tx1, tx2])
    db_session.commit()

    issues = flag_transactions_bulk(
        db_session,
        transaction_ids=[tx1.id, tx2.id],
        issue_type="not_a_transaction",
        note="Bulk OTP alert",
    )
    assert len(issues) == 2
    assert {i.transaction_id for i in issues} == {tx1.id, tx2.id}


def test_reconciliation_exact_upi_rrn_match(db_session: Session) -> None:
    # Statement tx with UPI RRN
    stmt_tx = StatementTransaction(
        statement_id="stmt-1",
        transaction_date=datetime(2026, 8, 10, tzinfo=UTC),
        description="UPI/P2M/800000000001/Swiggy Bangalore",
        amount=Decimal("450.00"),
    )

    # Ledger tx with matching RRN in reference
    ledger_tx = Transaction(
        amount=Decimal("450.00"),
        currency="INR",
        direction="debit",
        transaction_date=datetime(2026, 8, 10, tzinfo=UTC),
        merchant_raw="Swiggy",
        reference_number="800000000001",
    )

    result = match_statement_transaction(stmt_tx, [ledger_tx])
    assert result.status == "MATCHED"
    assert result.matched_transaction_id == ledger_tx.id
    assert result.score == 1.0
    assert "Exact UPI RRN match" in result.reason


def test_reconciliation_liability_payment_detection() -> None:
    stmt_tx = StatementTransaction(
        statement_id="stmt-1",
        transaction_date=datetime(2026, 8, 15, tzinfo=UTC),
        description="Scapia Credit Card Bill Payment",
        amount=Decimal("15000.00"),
        credit_amount=Decimal("15000.00"),
    )

    ledger_tx = Transaction(
        amount=Decimal("15000.00"),
        currency="INR",
        direction="credit",
        transaction_date=datetime(2026, 8, 15, tzinfo=UTC),
        merchant_raw="Scapia Billdesk",
        source="gmail:axis",
    )

    result = match_statement_transaction(stmt_tx, [ledger_tx])
    assert result.status == "LIABILITY_PAYMENT"
    assert result.matched_transaction_id == ledger_tx.id


def test_reconciliation_db_integration(db_session: Session) -> None:
    stmt = CreditCardStatement(
        issuer="Axis Bank Credit Card",
        card_last4="7315",
        original_filename="statement.pdf",
        statement_date=datetime(2026, 8, 20, tzinfo=UTC),
        statement_period_start=datetime(2026, 7, 20, tzinfo=UTC),
        statement_period_end=datetime(2026, 8, 19, tzinfo=UTC),
    )
    db_session.add(stmt)
    db_session.flush()

    # Create 2 statement txs
    st1 = StatementTransaction(
        statement_id=stmt.id,
        transaction_date=datetime(2026, 8, 5, tzinfo=UTC),
        description="AMAZON INDIA BANGALORE",
        amount=Decimal("2499.00"),
    )
    st2 = StatementTransaction(
        statement_id=stmt.id,
        transaction_date=datetime(2026, 8, 8, tzinfo=UTC),
        description="UNKNOWN UNMATCHED VENDOR",
        amount=Decimal("999.00"),
    )
    db_session.add_all([st1, st2])

    # Create 1 matching ledger tx
    lt1 = Transaction(
        amount=Decimal("2499.00"),
        currency="INR",
        direction="debit",
        transaction_date=datetime(2026, 8, 5, tzinfo=UTC),
        merchant_raw="AMAZON INDIA",
        merchant_normalized="Amazon",
    )
    db_session.add(lt1)
    db_session.commit()

    recon_summary = reconcile_statement_in_db(db_session, stmt.id)
    assert recon_summary["total_transactions"] == 2
    assert recon_summary["matched"] == 1
    assert recon_summary["unmatched"] == 1

    # Reload statement transactions
    db_session.refresh(st1)
    db_session.refresh(st2)
    assert st1.match_status == "MATCHED"
    assert st1.matched_transaction_id == lt1.id
    assert st2.match_status == "UNMATCHED"


def test_resolve_not_a_transaction_clears_flags_postings_and_statement_links(
    db_session: Session,
) -> None:
    cat = Category(name="Test Promo Cat", slug="test-promo-cat")
    email = Email(
        id="email-promo-1",
        thread_id="thread-1",
        sender="promo@example.com",
        subject="Special Offer",
        received_at=datetime(2026, 11, 20, tzinfo=UTC),
        parse_status=EmailParseStatus.PARSED,
    )
    event = FinancialEvent(event_type="expense", event_date=datetime(2026, 11, 20, tzinfo=UTC))
    stmt = CreditCardStatement(
        issuer="Axis Bank",
        statement_type="BANK_ACCOUNT",
        original_filename="stmt.pdf",
        statement_date=datetime(2026, 11, 30, tzinfo=UTC),
    )
    db_session.add_all([cat, email, event, stmt])
    db_session.flush()

    tx = Transaction(
        amount=Decimal("64.00"),
        currency="INR",
        direction="debit",
        transaction_type=TransactionType.REFUND,
        transaction_date=datetime(2026, 11, 20, tzinfo=UTC),
        merchant_raw="PROMO TAX",
        source="gmail:unknown",
        source_email_id=email.id,
        category_id=cat.id,
        is_refund=True,
        financial_event_id=event.id,
    )
    db_session.add(tx)
    db_session.flush()

    cat_posting = Posting(
        event_id=event.id,
        category_id=cat.id,
        amount=Decimal("64.00"),
        direction="credit",
        posting_type="expense",
    )
    st = StatementTransaction(
        statement_id=stmt.id,
        transaction_date=datetime(2026, 11, 20, tzinfo=UTC),
        description="SOME STATEMENT LINE",
        amount=Decimal("64.00"),
        matched_transaction_id=tx.id,
        match_status="POSSIBLE_MATCH",
        match_confidence=0.6,
        match_reason="Amount match",
    )
    db_session.add_all([cat_posting, st])
    db_session.commit()

    issue = flag_transaction_issue(
        db_session,
        tx.id,
        issue_type="not_a_transaction",
        note="Marketing promo",
    )
    resolved = resolve_data_issues_bulk(
        db_session,
        issue_ids=[issue.id],
        status=DataIssueStatus.RESOLVED,
        resolved_note="Confirmed marketing email",
    )
    db_session.commit()

    db_session.refresh(tx)
    db_session.refresh(email)
    db_session.refresh(st)
    assert len(resolved) == 1
    assert tx.transaction_type == TransactionType.NOT_A_TRANSACTION
    assert tx.excludes_from_spending is True
    assert tx.is_refund is False
    assert tx.category_id is None
    assert (tx.extra_json or {}).get("not_a_transaction") is True
    assert email.parse_status == EmailParseStatus.SKIPPED
    assert st.matched_transaction_id is None
    assert st.match_status == "UNMATCHED"
    remaining_cat_postings = (
        db_session.query(Posting)
        .filter(Posting.event_id == event.id, Posting.category_id.is_not(None))
        .count()
    )
    assert remaining_cat_postings == 0
