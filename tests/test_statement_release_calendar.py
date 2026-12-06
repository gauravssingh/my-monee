from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from mymonee.db.models import (
    Account,
    CreditCardStatement,
    FinancialEvent,
    Posting,
    StatementAccount,
    StatementSummary,
    StatementTransaction,
    Transaction,
)
from mymonee.db.session import _migrate_columns
from mymonee.services.credit_cards import (
    resolve_billing_cycle_window,
    sync_credit_card_core_records,
)


def test_recurring_endpoint_includes_typical_statement_release_dates(
    client: TestClient, db_session: Session
) -> None:
    axis_card = Account(
        name="Axis Bank Rewards Credit Card",
        account_type="CREDIT_CARD",
        is_asset=False,
        is_liability=True,
        card_last4="7315",
        status="active",
    )
    scapia_primary = Account(
        name="Scapia VISA Credit Card",
        account_type="CREDIT_CARD",
        is_asset=False,
        is_liability=True,
        card_last4="6402",
        status="active",
    )
    month_end_card = Account(
        name="Month End Card",
        account_type="CREDIT_CARD",
        is_asset=False,
        is_liability=True,
        card_last4="9999",
        status="active",
    )
    closed_card = Account(
        name="Closed Card",
        account_type="CREDIT_CARD",
        is_asset=False,
        is_liability=True,
        card_last4="0000",
        status="closed",
    )
    db_session.add_all([axis_card, scapia_primary, month_end_card, closed_card])
    db_session.flush()

    scapia_secondary = Account(
        name="Scapia RuPay Credit Card",
        account_type="CREDIT_CARD",
        is_asset=False,
        is_liability=True,
        card_last4="5287",
        status="active",
        metadata_json={"primary_card_account_id": scapia_primary.id},
    )
    db_session.add(scapia_secondary)
    db_session.flush()

    axis_oct = CreditCardStatement(
        account_id=axis_card.id,
        issuer="AXIS",
        statement_type="CREDIT_CARD",
        card_last4="7315",
        statement_date=datetime(2026, 10, 10, tzinfo=UTC),
        email_received_at=datetime(2026, 10, 12, 9, 0, tzinfo=UTC),
        original_filename="axis_oct.pdf",
        status="VALIDATED",
    )
    axis_nov = CreditCardStatement(
        account_id=axis_card.id,
        issuer="AXIS",
        statement_type="CREDIT_CARD",
        card_last4="7315",
        statement_date=datetime(2026, 11, 10, tzinfo=UTC),
        email_received_at=datetime(2026, 11, 12, 9, 0, tzinfo=UTC),
        original_filename="axis_nov.pdf",
        status="VALIDATED",
        total_amount_due=Decimal("14250.50"),
    )
    axis_sep_outlier = CreditCardStatement(
        account_id=axis_card.id,
        issuer="AXIS",
        statement_type="CREDIT_CARD",
        card_last4="7315",
        statement_date=datetime(2026, 9, 9, tzinfo=UTC),
        email_received_at=datetime(2026, 9, 11, 9, 0, tzinfo=UTC),
        original_filename="axis_sep.pdf",
        status="VALIDATED",
    )
    # Secondary card statement resolves to primary Scapia VISA account
    scapia_nov = CreditCardStatement(
        account_id=scapia_secondary.id,
        issuer="SCAPIA",
        statement_type="CREDIT_CARD",
        card_last4="5287",
        statement_date=datetime(2026, 11, 21, tzinfo=UTC),
        email_received_at=datetime(2026, 11, 21, 6, 0, tzinfo=UTC),
        original_filename="scapia_nov.pdf",
        status="VALIDATED",
    )
    # Month-end card (31st) clamps to 28 in Feb
    month_end_jan = CreditCardStatement(
        account_id=month_end_card.id,
        issuer="HDFC",
        statement_type="CREDIT_CARD",
        card_last4="9999",
        statement_date=datetime(2026, 1, 31, tzinfo=UTC),
        original_filename="hdfc_jan.pdf",
        status="VALIDATED",
    )
    # Excluded records: bank statement, closed card, NOT_A_STATEMENT, unlinked unknown
    bank_stmt = CreditCardStatement(
        issuer="AXIS",
        statement_type="BANK_ACCOUNT",
        statement_date=datetime(2026, 11, 15, tzinfo=UTC),
        original_filename="bank_nov.pdf",
        status="VALIDATED",
    )
    closed_stmt = CreditCardStatement(
        account_id=closed_card.id,
        issuer="OLD",
        statement_type="CREDIT_CARD",
        card_last4="0000",
        statement_date=datetime(2026, 11, 5, tzinfo=UTC),
        original_filename="closed.pdf",
        status="VALIDATED",
    )
    dismissed_stmt = CreditCardStatement(
        account_id=axis_card.id,
        issuer="AXIS",
        statement_type="CREDIT_CARD",
        card_last4="7315",
        statement_date=datetime(2026, 11, 25, tzinfo=UTC),
        original_filename="promo.pdf",
        status="NOT_A_STATEMENT",
    )
    unknown_stmt = CreditCardStatement(
        issuer="UNKNOWN",
        statement_type="CREDIT_CARD",
        statement_date=datetime(2026, 11, 30, tzinfo=UTC),
        original_filename="unknown.pdf",
        status="VALIDATED",
    )

    db_session.add_all(
        [
            axis_oct,
            axis_nov,
            axis_sep_outlier,
            scapia_nov,
            month_end_jan,
            bank_stmt,
            closed_stmt,
            dismissed_stmt,
            unknown_stmt,
        ]
    )
    db_session.flush()
    db_session.add(
        StatementSummary(
            statement_id=scapia_nov.id,
            total_due=Decimal("8120.00"),
            statement_date=datetime(2026, 11, 21, tzinfo=UTC),
        )
    )
    db_session.commit()

    # Future / current month (Dec 2026): projected typical dates, not yet released
    res_dec = client.get("/api/recurring?year=2026&month=12")
    assert res_dec.status_code == 200
    releases_dec = res_dec.json()["statement_releases"]
    assert [r["account_name"] for r in releases_dec] == [
        "Axis Bank Rewards Credit Card",
        "Scapia VISA Credit Card",
        "Month End Card",
    ]

    axis_dec = releases_dec[0]
    assert axis_dec["typical_day"] == 10
    assert axis_dec["typical_email_day"] == 12
    assert axis_dec["expected_day"] == 10
    assert axis_dec["statement_count"] == 3
    assert axis_dec["released_in_period"] is False
    assert axis_dec["total_due"] is None

    scapia_dec = releases_dec[1]
    assert scapia_dec["account_id"] == scapia_primary.id
    assert scapia_dec["typical_day"] == 21
    assert scapia_dec["expected_day"] == 21
    assert scapia_dec["released_in_period"] is False

    # Past month with statements (Nov 2026): marked as released with due amounts
    res_nov = client.get("/api/recurring?year=2026&month=11")
    assert res_nov.status_code == 200
    by_name_nov = {r["account_name"]: r for r in res_nov.json()["statement_releases"]}
    assert by_name_nov["Axis Bank Rewards Credit Card"]["released_in_period"] is True
    assert by_name_nov["Axis Bank Rewards Credit Card"]["actual_day"] == 10
    assert by_name_nov["Axis Bank Rewards Credit Card"]["total_due"] == 14250.5
    assert by_name_nov["Scapia VISA Credit Card"]["released_in_period"] is True
    assert by_name_nov["Scapia VISA Credit Card"]["total_due"] == 8120.0

    # February 2026: day 31 clamps to day 28
    res_feb = client.get("/api/recurring?year=2026&month=2")
    assert res_feb.status_code == 200
    by_name_feb = {r["account_name"]: r for r in res_feb.json()["statement_releases"]}
    assert by_name_feb["Month End Card"]["typical_day"] == 31
    assert by_name_feb["Month End Card"]["expected_day"] == 28
    assert by_name_feb["Month End Card"]["expected_date"].startswith("2026-02-28")


def test_accounts_api_records_credit_card_cycle_and_payment_dates(client: TestClient) -> None:
    create_res = client.post(
        "/api/accounts",
        json={
            "name": "Axis Bank Magnus Credit Card",
            "account_type": "CREDIT_CARD",
            "is_asset": False,
            "is_liability": True,
            "card_last4": "8104",
            "credit_limit": 800000.0,
            "billing_cycle_start_day": 16,
            "billing_cycle_end_day": 15,
            "statement_release_day": 16,
            "payment_due_day": 5,
            "last_payment_date": "2026-11-30",
        },
    )
    assert create_res.status_code == 200
    card_id = create_res.json()["id"]

    list_res = client.get("/api/accounts")
    assert list_res.status_code == 200
    card = next(a for a in list_res.json()["accounts"] if a["id"] == card_id)
    assert card["billing_cycle_start_day"] == 16
    assert card["billing_cycle_end_day"] == 15
    assert card["statement_release_day"] == 16
    assert card["payment_due_day"] == 5
    assert card["last_payment_date"].startswith("2026-11-30")

    # Card with statement_release_day configured appears in calendar even with 0 statements
    rec_res = client.get("/api/recurring?year=2026&month=12")
    assert rec_res.status_code == 200
    releases = rec_res.json()["statement_releases"]
    assert len(releases) == 1
    assert releases[0]["account_id"] == card_id
    assert releases[0]["typical_day"] == 16
    assert releases[0]["expected_day"] == 16
    assert releases[0]["statement_count"] == 0
    assert releases[0]["billing_cycle_start_day"] == 16
    assert releases[0]["billing_cycle_end_day"] == 15
    assert releases[0]["payment_due_day"] == 5

    # Update core fields via PATCH
    patch_res = client.patch(
        f"/api/accounts/{card_id}",
        json={
            "name": "Axis Bank Magnus Credit Card",
            "account_type": "CREDIT_CARD",
            "is_asset": False,
            "is_liability": True,
            "card_last4": "8104",
            "credit_limit": 800000.0,
            "billing_cycle_start_day": 18,
            "billing_cycle_end_day": 17,
            "statement_release_day": 18,
            "payment_due_day": 7,
            "last_payment_date": "2026-12-03T10:00:00+00:00",
        },
    )
    assert patch_res.status_code == 200
    after = next(a for a in client.get("/api/accounts").json()["accounts"] if a["id"] == card_id)
    assert after["billing_cycle_start_day"] == 18
    assert after["billing_cycle_end_day"] == 17
    assert after["statement_release_day"] == 18
    assert after["payment_due_day"] == 7
    assert after["last_payment_date"].startswith("2026-12-03")

    # Reject invalid day of month
    bad_res = client.patch(
        f"/api/accounts/{card_id}",
        json={
            "name": "Axis Bank Magnus Credit Card",
            "account_type": "CREDIT_CARD",
            "is_asset": False,
            "is_liability": True,
            "statement_release_day": 32,
        },
    )
    assert bad_res.status_code == 422


def test_reconcile_syncs_credit_card_core_records_without_overwriting_manual(
    client: TestClient, db_session: Session
) -> None:
    bank = Account(
        name="Axis Bank",
        account_type="BANK",
        is_asset=True,
        is_liability=False,
        opening_balance=Decimal("100000.00"),
    )
    scapia = Account(
        name="Scapia VISA Credit Card",
        account_type="CREDIT_CARD",
        is_asset=False,
        is_liability=True,
        card_last4="6402",
        billing_cycle_start_day=22,  # User-recorded override should not be overwritten
    )
    db_session.add_all([bank, scapia])
    db_session.flush()
    scapia_rupay = Account(
        name="Scapia RuPay Credit Card",
        account_type="CREDIT_CARD",
        is_asset=False,
        is_liability=True,
        card_last4="5287",
        metadata_json={"primary_card_account_id": scapia.id},
    )
    db_session.add(scapia_rupay)
    db_session.flush()

    stmt = CreditCardStatement(
        account_id=scapia.id,
        issuer="SCAPIA",
        statement_type="CREDIT_CARD",
        card_last4="6402",
        statement_period_start=datetime(2026, 10, 21, tzinfo=UTC),
        statement_period_end=datetime(2026, 11, 20, tzinfo=UTC),
        statement_date=datetime(2026, 11, 21, tzinfo=UTC),
        payment_due_date=datetime(2026, 12, 9, tzinfo=UTC),
        total_amount_due=Decimal("12500.00"),
        original_filename="scapia_nov.pdf",
        status="VALIDATED",
    )
    db_session.add(stmt)
    db_session.flush()
    db_session.add(
        StatementAccount(
            statement_id=stmt.id,
            linked_account_id=scapia_rupay.id,
            account_type="CREDIT_CARD",
            institution="SCAPIA",
            account_identifier="5287",
        )
    )
    db_session.add(
        StatementTransaction(
            statement_id=stmt.id,
            transaction_date=datetime(2026, 11, 25, tzinfo=UTC),
            description="BBPS PAYMENT RECEIVED",
            transaction_type="PAYMENT",
            amount=Decimal("12500.00"),
            credit_amount=Decimal("12500.00"),
        )
    )
    db_session.add(
        Transaction(
            source="gmail:axis_alerts",
            transaction_date=datetime(2026, 11, 26, tzinfo=UTC),
            amount=Decimal("12500.00"),
            direction="debit",
            transaction_type="purchase",
            description="CC PAYMENT SCAPIA 6402",
            account="Axis Bank",
        )
    )
    db_session.commit()

    res = client.post("/api/accounts/credit-cards/reconcile")
    assert res.status_code == 200
    assert res.json()["core_records_updated"] == 2

    acc = next(a for a in client.get("/api/accounts").json()["accounts"] if a["id"] == scapia.id)
    assert acc["billing_cycle_start_day"] == 22  # preserved manual entry
    assert acc["billing_cycle_end_day"] == 20
    assert acc["statement_release_day"] == 21
    assert acc["payment_due_day"] == 9
    assert acc["last_payment_date"].startswith("2026-11-26")

    rupay = next(
        a for a in client.get("/api/accounts").json()["accounts"] if a["id"] == scapia_rupay.id
    )
    assert rupay["billing_cycle_start_day"] == 21
    assert rupay["billing_cycle_end_day"] == 20
    assert rupay["statement_release_day"] == 21
    assert rupay["payment_due_day"] == 9
    assert rupay["last_payment_date"].startswith("2026-11-26")


def test_statement_inferred_card_cycle_fields_refresh_and_keep_manual_overrides(
    db_session: Session,
) -> None:
    card = Account(
        name="Cycle Metadata Test Card",
        account_type="CREDIT_CARD",
        is_asset=False,
        is_liability=True,
        card_last4="7777",
    )
    db_session.add(card)
    db_session.flush()
    stmt = CreditCardStatement(
        account_id=card.id,
        issuer="TEST",
        statement_type="CREDIT_CARD",
        card_last4="7777",
        statement_period_start=datetime(2026, 1, 12, tzinfo=UTC),
        statement_period_end=datetime(2026, 2, 10, tzinfo=UTC),
        statement_date=datetime(2026, 2, 10, tzinfo=UTC),
        payment_due_date=datetime(2026, 3, 30, tzinfo=UTC),
        original_filename="cycle-metadata-test.pdf",
        status="VALIDATED",
    )
    db_session.add(stmt)
    db_session.flush()

    assert sync_credit_card_core_records(db_session) == 1
    assert card.billing_cycle_start_day == 12
    assert card.billing_cycle_end_day == 10
    assert card.statement_release_day == 10
    assert card.payment_due_day == 30

    stmt.statement_period_start = datetime(2026, 1, 13, tzinfo=UTC)
    stmt.statement_period_end = datetime(2026, 2, 11, tzinfo=UTC)
    stmt.statement_date = datetime(2026, 2, 11, tzinfo=UTC)
    stmt.payment_due_date = datetime(2026, 3, 31, tzinfo=UTC)
    db_session.flush()
    sync_credit_card_core_records(db_session)
    assert card.billing_cycle_start_day == 13
    assert card.billing_cycle_end_day == 11
    assert card.statement_release_day == 11
    assert card.payment_due_day == 31

    card.billing_cycle_start_day = 22  # A user edit replaces the inferred value.
    stmt.statement_period_start = datetime(2026, 1, 14, tzinfo=UTC)
    db_session.flush()
    sync_credit_card_core_records(db_session)
    assert card.billing_cycle_start_day == 22


def test_migrate_columns_adds_account_credit_card_cycle_fields(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    engine = create_engine(f"sqlite:///{db_path}")
    with engine.begin() as conn:
        conn.exec_driver_sql(
            """
            CREATE TABLE accounts (
                id VARCHAR(36) PRIMARY KEY,
                name VARCHAR(255) NOT NULL,
                account_type VARCHAR(64) NOT NULL,
                currency VARCHAR(8),
                is_asset BOOLEAN,
                is_liability BOOLEAN
            )
            """
        )

    _migrate_columns(engine)

    with engine.begin() as conn:
        cols = {row[1] for row in conn.execute(text("PRAGMA table_info(accounts)")).fetchall()}
    assert {
        "billing_cycle_start_day",
        "billing_cycle_end_day",
        "statement_release_day",
        "payment_due_day",
        "last_payment_date",
    }.issubset(cols)
    engine.dispose()


def _record_card_tx(
    db_session: Session,
    *,
    account: Account,
    tx_date: datetime,
    amount: Decimal,
    direction: str,
    tx_type: str = "purchase",
    is_refund: bool = False,
    description: str = "Card Tx",
) -> Transaction:
    ev = FinancialEvent(
        event_type="card_tx",
        event_date=tx_date,
        source="test",
        description=description,
    )
    db_session.add(ev)
    db_session.flush()
    db_session.add(
        Posting(
            event_id=ev.id,
            account_id=account.id,
            direction=direction,
            amount=amount,
            posting_type="liability",
        )
    )
    tx = Transaction(
        financial_event_id=ev.id,
        source="test",
        transaction_date=tx_date,
        amount=amount,
        direction=direction,
        transaction_type=tx_type,
        is_refund=is_refund,
        description=description,
        account=account.name,
        card=account.card_last4,
    )
    db_session.add(tx)
    db_session.flush()
    return tx


def test_resolve_billing_cycle_window_handles_wrap_and_calendar_cycles() -> None:
    c_start, c_end, configured = resolve_billing_cycle_window(
        12, 10, datetime(2026, 12, 6, tzinfo=UTC)
    )
    assert configured is True
    assert c_start.date().isoformat() == "2026-11-12"
    assert c_end.date().isoformat() == "2026-12-10"

    c_start2, c_end2, _ = resolve_billing_cycle_window(12, 10, datetime(2026, 12, 15, tzinfo=UTC))
    assert c_start2.date().isoformat() == "2026-12-12"
    assert c_end2.date().isoformat() == "2027-01-10"

    m_start, m_end, m_cfg = resolve_billing_cycle_window(
        None, None, datetime(2026, 2, 10, tzinfo=UTC)
    )
    assert m_cfg is False
    assert m_start.date().isoformat() == "2026-02-01"
    assert m_end.date().isoformat() == "2026-02-28"


def test_cycle_spend_and_cc_variable_bills_in_recurring_and_accounts(
    client: TestClient, db_session: Session
) -> None:
    now = datetime.now(UTC)
    # Build a wrap-around cycle containing `now` cleanly: start = 1, end = 28 (calendar-aligned 1..28)
    # and a second card with an unpaid statement due on day 15 of the current month.
    unpaid_card = Account(
        name="Scapia VISA Credit Card",
        account_type="CREDIT_CARD",
        is_asset=False,
        is_liability=True,
        card_last4="6402",
        billing_cycle_start_day=1,
        billing_cycle_end_day=28,
        statement_release_day=28,
        payment_due_day=15,
    )
    accruing_card = Account(
        name="Axis Bank Magnus Credit Card",
        account_type="CREDIT_CARD",
        is_asset=False,
        is_liability=True,
        card_last4="8104",
        billing_cycle_start_day=1,
        billing_cycle_end_day=28,
        statement_release_day=28,
    )
    db_session.add_all([unpaid_card, accruing_card])
    db_session.flush()

    prev_month = now.month - 1 if now.month > 1 else 12
    prev_year = now.year if now.month > 1 else now.year - 1

    # Unpaid statement for Scapia due in current month (day 15)
    scapia_stmt = CreditCardStatement(
        account_id=unpaid_card.id,
        issuer="SCAPIA",
        statement_type="CREDIT_CARD",
        card_last4="6402",
        statement_date=datetime(prev_year, prev_month, 28, tzinfo=UTC),
        payment_due_date=datetime(now.year, now.month, 15, tzinfo=UTC),
        total_amount_due=Decimal("18500.00"),
        original_filename="scapia.pdf",
        status="VALIDATED",
    )
    db_session.add(scapia_stmt)

    # Current-cycle transactions for Magnus: +5000 spend, -500 refund, -12000 CC payment (ignored in spend),
    # plus a previous-month spend outside the 1..28 cycle.
    in_cycle_day = min(now.day, 28)
    in_cycle_dt = datetime(now.year, now.month, in_cycle_day, 10, 0, tzinfo=UTC)
    _record_card_tx(
        db_session,
        account=accruing_card,
        tx_date=in_cycle_dt,
        amount=Decimal("5000.00"),
        direction="debit",
        tx_type="purchase",
        description="Airline Ticket",
    )
    _record_card_tx(
        db_session,
        account=accruing_card,
        tx_date=in_cycle_dt,
        amount=Decimal("500.00"),
        direction="credit",
        tx_type="refund",
        is_refund=True,
        description="Airline Fee Refund",
    )
    _record_card_tx(
        db_session,
        account=accruing_card,
        tx_date=in_cycle_dt,
        amount=Decimal("12000.00"),
        direction="credit",
        tx_type="transfer",
        description="Credit card bill payment received",
    )
    _record_card_tx(
        db_session,
        account=accruing_card,
        tx_date=datetime(prev_year, prev_month, 10, 10, 0, tzinfo=UTC),
        amount=Decimal("9000.00"),
        direction="debit",
        tx_type="purchase",
        description="Previous Cycle Spend",
    )
    db_session.commit()

    acc_res = client.get("/api/accounts")
    assert acc_res.status_code == 200
    magnus_acc = next(a for a in acc_res.json()["accounts"] if a["id"] == accruing_card.id)
    assert magnus_acc["cycle_configured"] is True
    assert magnus_acc["cycle_spend"] == 4500.0
    assert magnus_acc["cycle_tx_count"] == 1

    rec_res = client.get(f"/api/recurring?year={now.year}&month={now.month}")
    assert rec_res.status_code == 200
    bills_by_acc = {
        b.get("account_id"): b
        for b in rec_res.json()["bills"]
        if b.get("bill_type") == "CREDIT_CARD"
    }
    assert unpaid_card.id in bills_by_acc
    scapia_bill = bills_by_acc[unpaid_card.id]
    assert scapia_bill["billing_status"] == "due"
    assert scapia_bill["expected_amount"] == 18500.0
    assert scapia_bill["expected_day"] == 15
    assert scapia_bill["paid_in_period"] is False

    assert accruing_card.id in bills_by_acc
    magnus_bill = bills_by_acc[accruing_card.id]
    assert magnus_bill["paid_in_period"] is True  # 12000 payment occurred in current month
    assert magnus_bill["paid_amount"] == 12000.0
    assert magnus_bill["cycle_spend"] == 4500.0
    assert magnus_bill["expected_day"] == 28

    # Progressive endpoints: fast recurring base vs separated credit card endpoint
    fast_res = client.get(
        f"/api/recurring?year={now.year}&month={now.month}"
        "&include_credit_cards=false&include_statement_releases=false"
    )
    assert fast_res.status_code == 200
    assert fast_res.json()["statement_releases"] == []
    assert all(b.get("bill_type") != "CREDIT_CARD" for b in fast_res.json()["bills"])

    cc_res = client.get(f"/api/recurring/credit-cards?year={now.year}&month={now.month}")
    assert cc_res.status_code == 200
    cc_by_acc = {b.get("account_id"): b for b in cc_res.json()["credit_card_bills"]}
    assert unpaid_card.id in cc_by_acc
    assert accruing_card.id in cc_by_acc
    assert cc_by_acc[unpaid_card.id]["expected_amount"] == scapia_bill["expected_amount"]
    assert cc_by_acc[accruing_card.id]["cycle_spend"] == magnus_bill["cycle_spend"]


def test_half_yearly_recurring_bill_projects_across_six_month_cycles(
    client: TestClient, db_session: Session
) -> None:
    from mymonee.db.models import Bill, Merchant, RecurringTransaction, TransactionRecurringLink
    from mymonee.services.cashflow import compute_cashflow_runway

    merchant = Merchant(
        display_name="LIC Insurance",
        canonical_name="LIC Insurance",
        normalized_key="lic_insurance",
    )
    db_session.add(merchant)
    db_session.flush()

    rt = RecurringTransaction(
        name="LIC Policy 123456789",
        expected_amount=Decimal("93408.00"),
        frequency="half_yearly",
        expected_day=5,
        next_expected_date=None,
        merchant_id=merchant.id,
        status="active",
    )
    db_session.add(rt)
    db_session.flush()

    bill = Bill(
        recurring_transaction_id=rt.id,
        name="LIC Policy 123456789",
        bill_type="INSURANCE",
        status="active",
    )
    db_session.add(bill)

    bank = Account(
        name="ICICI Bank",
        account_type="BANK",
        is_asset=True,
        is_liability=False,
        opening_balance=Decimal("300000.00"),
    )
    db_session.add(bank)
    db_session.flush()

    dec_tx = _record_card_tx(
        db_session,
        account=bank,
        tx_date=datetime(2026, 12, 6, 12, 0, tzinfo=UTC),
        amount=Decimal("93408.00"),
        direction="debit",
        tx_type="purchase",
        description="LIC renewal premium",
    )
    db_session.add(
        TransactionRecurringLink(
            transaction_id=dec_tx.id,
            recurring_transaction_id=rt.id,
            match_type="manual",
        )
    )
    db_session.commit()

    # Dec 2026: paid in period, next due jumps +6 months to 05 Jun 2027
    dec_res = client.get("/api/recurring?year=2026&month=12&include_credit_cards=false")
    assert dec_res.status_code == 200
    dec_lic = next(b for b in dec_res.json()["bills"] if b["name"] == "LIC Policy 123456789")
    assert dec_lic["paid_in_period"] is True
    assert dec_lic["paid_amount"] == 93408.0
    assert dec_lic["due_date"].startswith("2027-06-05")

    # Jun 2027: first upcoming cycle due on 05 Jun 2027
    jun_res = client.get("/api/recurring?year=2027&month=6&include_credit_cards=false")
    assert jun_res.status_code == 200
    jun_lic = next(b for b in jun_res.json()["bills"] if b["name"] == "LIC Policy 123456789")
    assert jun_lic["paid_in_period"] is False
    assert jun_lic["due_date"].startswith("2027-06-05")

    # Dec 2027: second upcoming 6-month cycle projects to 05 Dec 2027 in both recurring & cashflow
    dec27_res = client.get("/api/recurring?year=2027&month=12&include_credit_cards=false")
    assert dec27_res.status_code == 200
    dec27_lic = next(b for b in dec27_res.json()["bills"] if b["name"] == "LIC Policy 123456789")
    assert dec27_lic["paid_in_period"] is False
    assert dec27_lic["due_date"].startswith("2027-12-05")

    runway_dec27 = compute_cashflow_runway(db_session, year=2027, month=12)
    assert any(
        item["name"] == "LIC Policy 123456789" and item["due_date"].startswith("2027-12-05")
        for item in runway_dec27["commitments"]["upcoming_fixed_bills"]
    )
