from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from mymonee.db.models import (
    Account,
    Bill,
    Category,
    CreditCardStatement,
    Email,
    FinancialEvent,
    Posting,
    RecurringTransaction,
    StatementAccount,
    StatementSummary,
    Subcategory,
    Subscription,
    Transaction,
    TransactionRecurringLink,
)
from mymonee.db.session import _migrate_columns
from mymonee.services.cashflow import compute_cashflow_runway
from mymonee.services.ledger import calculate_ledger_balances


def test_bank_statement_anchor_when_opening_matches_closing_snapshot(db_session: Session) -> None:
    """Statement closing snapshot anchor should beat pre-statement debits when opening_balance equals closing."""
    icici = Account(
        name="ICICI Bank",
        account_type="bank",
        is_asset=True,
        is_liability=False,
        opening_balance=117596.0,
        opening_date=None,
        cash_role="savings",
        status="active",
    )
    db_session.add(icici)
    db_session.flush()

    ev = FinancialEvent(
        event_type="transfer",
        event_date=datetime(2026, 9, 12, tzinfo=UTC),
        description="Earlier debit before Oct statement",
    )
    db_session.add(ev)
    db_session.flush()
    db_session.add(
        Posting(
            event_id=ev.id,
            account_id=icici.id,
            amount=100000.0,
            direction="debit",
            posting_type="asset_decrease",
        )
    )

    stmt = CreditCardStatement(
        account_id=icici.id,
        issuer="ICICI",
        statement_type="BANK_ACCOUNT",
        statement_date=datetime(2026, 10, 31, tzinfo=UTC),
        statement_period_end=datetime(2026, 10, 31, tzinfo=UTC),
        original_filename="icici_oct.pdf",
        status="VALIDATED",
    )
    db_session.add(stmt)
    db_session.flush()
    db_session.add(
        StatementAccount(
            statement_id=stmt.id,
            linked_account_id=icici.id,
            account_type="BANK",
            institution="ICICI",
            closing_balance=117596.02,
        )
    )
    db_session.commit()

    summary = calculate_ledger_balances(db_session)
    by_name = {a.name: a for a in summary.accounts}
    assert by_name["ICICI Bank"].current_balance == Decimal("117596.02")


def test_account_cash_role_crud_and_validation(client: TestClient, db_session: Session) -> None:
    """Creating, updating, and patching cash_role persists and validates cleanly."""
    create_resp = client.post(
        "/api/accounts",
        json={
            "name": "Reserve Savings Bank",
            "account_type": "BANK",
            "is_asset": True,
            "is_liability": False,
            "opening_balance": 120000.0,
            "cash_role": "savings",
        },
    )
    assert create_resp.status_code == 200
    acc_id = create_resp.json()["id"]

    list_resp = client.get("/api/accounts")
    assert list_resp.status_code == 200
    acc = next(a for a in list_resp.json()["accounts"] if a["id"] == acc_id)
    assert acc["cash_role"] == "savings"
    assert acc["resolved_cash_role"] == "savings"

    patch_resp = client.patch(f"/api/accounts/{acc_id}/cash-role", json={"cash_role": "operating"})
    assert patch_resp.status_code == 200
    assert patch_resp.json()["cash_role"] == "operating"
    assert patch_resp.json()["resolved_cash_role"] == "operating"

    bad_resp = client.patch(f"/api/accounts/{acc_id}/cash-role", json={"cash_role": "crypto"})
    assert bad_resp.status_code == 422


def test_migrate_columns_adds_cash_role_to_legacy_db(tmp_path: Path) -> None:
    """Legacy databases without accounts.cash_role receive it via additive migration."""
    db_file = tmp_path / "legacy_cash_role.db"
    engine = create_engine(f"sqlite:///{db_file}", future=True)
    with engine.begin() as conn:
        conn.exec_driver_sql(
            "CREATE TABLE accounts (id VARCHAR(36) PRIMARY KEY, name VARCHAR(255), account_type VARCHAR(64))"
        )
    _migrate_columns(engine)
    with engine.begin() as conn:
        cols = {row[1] for row in conn.exec_driver_sql("PRAGMA table_info(accounts)").fetchall()}
    assert "cash_role" in cols


def test_cashflow_runway_separates_savings_and_aligns_staggered_cards(
    client: TestClient, db_session: Session
) -> None:
    """Verify operating vs savings split, observed CC pay lags, uncertain card carryover, and HTTP contract."""
    axis = Account(
        name="Axis Bank",
        account_type="bank",
        is_asset=True,
        is_liability=False,
        opening_balance=0.0,
        cash_role="operating",
    )
    icici = Account(
        name="ICICI Bank",
        account_type="bank",
        is_asset=True,
        is_liability=False,
        opening_balance=117596.0,
        cash_role="savings",
    )
    unassigned = Account(
        name="Unassigned Online Account",
        account_type="OTHER",
        is_asset=True,
        is_liability=False,
        opening_balance=93408.0,
    )
    rewards = Account(
        name="Axis Bank Rewards Credit Card",
        account_type="CREDIT_CARD",
        is_asset=False,
        is_liability=True,
        card_last4="7315",
    )
    scapia = Account(
        name="Scapia VISA Credit Card",
        account_type="CREDIT_CARD",
        is_asset=False,
        is_liability=True,
        card_last4="6402",
    )
    magnus = Account(
        name="Axis Bank Magnus Credit Card",
        account_type="CREDIT_CARD",
        is_asset=False,
        is_liability=True,
        card_last4="8104",
    )
    db_session.add_all([axis, icici, unassigned, rewards, scapia, magnus])
    db_session.flush()

    salary_sub = db_session.scalar(select(Subcategory).where(Subcategory.slug == "salary"))
    assert salary_sub is not None
    income_cat = db_session.get(Category, salary_sub.category_id)
    assert income_cat is not None

    # Anchor Axis Sep 30 at 82,469 + Nov 30 salary 289,710 - Dec 5 loan 63,075 = 309,104
    axis_stmt = CreditCardStatement(
        account_id=axis.id,
        issuer="AXIS",
        statement_type="BANK_ACCOUNT",
        statement_date=datetime(2026, 9, 30, tzinfo=UTC),
        statement_period_end=datetime(2026, 9, 30, tzinfo=UTC),
        original_filename="axis_sep.pdf",
        status="VALIDATED",
    )
    db_session.add(axis_stmt)
    db_session.flush()
    db_session.add(
        StatementAccount(
            statement_id=axis_stmt.id,
            linked_account_id=axis.id,
            account_type="BANK",
            institution="AXIS",
            closing_balance=82469.0,
        )
    )

    def _add_tx(
        acc: Account,
        dt: datetime,
        amt: float,
        direction: str,
        tx_type: str,
        merchant: str,
        *,
        cat_id: str | None = None,
        sub_id: str | None = None,
        desc: str | None = None,
    ) -> Transaction:
        ev = FinancialEvent(event_type=tx_type, event_date=dt, description=desc or merchant)
        db_session.add(ev)
        db_session.flush()
        p_dir = "debit" if direction == "debit" else "credit"
        db_session.add(
            Posting(
                event_id=ev.id,
                account_id=acc.id,
                amount=amt,
                direction=p_dir,
                posting_type="asset_increase" if p_dir == "credit" else "asset_decrease",
            )
        )
        tx = Transaction(
            financial_event_id=ev.id,
            source="test",
            transaction_date=dt,
            amount=amt,
            direction=direction,
            transaction_type=tx_type,
            merchant_normalized=merchant,
            description=desc or merchant,
            category_id=cat_id,
            subcategory_id=sub_id,
        )
        db_session.add(tx)
        db_session.flush()
        return tx

    # Nov 30 salary for Dec pay period
    _add_tx(
        axis,
        datetime(2026, 11, 29, 22, 0, tzinfo=UTC),  # Nov 30 03:30 IST
        289710.0,
        "credit",
        "income",
        "Salary",
        cat_id=income_cat.id,
        sub_id=salary_sub.id,
    )
    # Dec 5 HDFC Home Loan paid
    loan_tx = _add_tx(
        axis,
        datetime(2026, 12, 5, 3, 0, tzinfo=UTC),
        63075.0,
        "debit",
        "purchase",
        "HDFC Home Loan",
    )

    # Recurring: Home Loan (already paid Dec 5) + SBI Car Loan (pending Dec 10)
    rt_home = RecurringTransaction(
        name="HDFC Home Loan",
        expected_amount=63075.0,
        frequency="monthly",
        expected_day=5,
        status="active",
    )
    rt_car = RecurringTransaction(
        name="SBI Car Loan",
        expected_amount=32720.0,
        frequency="monthly",
        expected_day=10,
        status="active",
    )
    db_session.add_all([rt_home, rt_car])
    db_session.flush()
    db_session.add_all(
        [
            Subscription(
                recurring_transaction_id=rt_home.id,
                name="HDFC Home Loan",
                amount=63075.0,
                status="active",
            ),
            Bill(
                recurring_transaction_id=rt_car.id,
                name="SBI Car Loan",
                bill_type="LOAN",
                next_expected_amount=32720.0,
                status="active",
            ),
            TransactionRecurringLink(
                transaction_id=loan_tx.id, recurring_transaction_id=rt_home.id
            ),
        ]
    )

    # Rewards statement Nov 10 paid Nov 11 (+1d lag), plus Nov 20 unbilled spend 49,050
    rew_stmt = CreditCardStatement(
        account_id=rewards.id,
        issuer="AXIS",
        statement_type="CREDIT_CARD",
        card_last4="7315",
        statement_date=datetime(2026, 11, 10, tzinfo=UTC),
        statement_period_start=datetime(2026, 10, 12, tzinfo=UTC),
        statement_period_end=datetime(2026, 11, 10, tzinfo=UTC),
        total_amount_due=100000.0,
        original_filename="rew_nov.pdf",
        status="VALIDATED",
    )
    db_session.add(rew_stmt)
    db_session.flush()
    db_session.add(StatementSummary(statement_id=rew_stmt.id, total_due=Decimal("100000.00")))
    _add_tx(
        axis,
        datetime(2026, 11, 11, 10, 0, tzinfo=UTC),
        100000.0,
        "debit",
        "transfer",
        "Credit Card Payment",
        desc="CreditCard Payment XX 7315",
    )
    _add_tx(
        rewards,
        datetime(2026, 11, 20, 8, 0, tzinfo=UTC),
        49050.0,
        "debit",
        "purchase",
        "Amazon Pay",
    )

    # Scapia statement Nov 20 (formal due Dec 9) paid Nov 21 (+1d lag), plus Nov 24 spend 3,168
    sca_stmt = CreditCardStatement(
        account_id=scapia.id,
        issuer="FEDERAL",
        statement_type="CREDIT_CARD",
        card_last4="6402",
        statement_date=datetime(2026, 11, 20, tzinfo=UTC),
        statement_period_start=datetime(2026, 10, 21, tzinfo=UTC),
        statement_period_end=datetime(2026, 11, 20, tzinfo=UTC),
        payment_due_date=datetime(2026, 12, 9, tzinfo=UTC),
        total_amount_due=50000.0,
        original_filename="sca_nov.pdf",
        status="VALIDATED",
    )
    db_session.add(sca_stmt)
    db_session.flush()
    db_session.add(StatementSummary(statement_id=sca_stmt.id, total_due=Decimal("50000.00")))
    _add_tx(
        axis,
        datetime(2026, 11, 21, 10, 0, tzinfo=UTC),
        50000.0,
        "debit",
        "transfer",
        "Scapia",
        desc="The Federal Bank Scapia",
    )
    _add_tx(scapia, datetime(2026, 11, 24, 8, 0, tzinfo=UTC), 3168.0, "debit", "purchase", "Zepto")

    # Magnus (0 statements) with Dec 2+6 spends totaling 177,556
    _add_tx(
        magnus, datetime(2026, 12, 2, 8, 0, tzinfo=UTC), 58000.0, "debit", "emi", "Abhaya School"
    )
    _add_tx(magnus, datetime(2026, 12, 6, 8, 0, tzinfo=UTC), 119556.0, "debit", "purchase", "LIC")
    db_session.commit()

    # Axis balance = 82,469 + 289,710 - 63,075 - 100,000 - 50,000 = 159,104
    now = datetime(2026, 12, 6, 11, 0, tzinfo=UTC)
    result = compute_cashflow_runway(db_session, year=2026, month=12, now=now)

    assert result["balances"]["operating_cash"] == 159104.0
    assert result["balances"]["savings_reserve"] == 117596.0
    assert result["salary_cycle"]["days_remaining"] == 25
    assert result["commitments"]["paid_in_cycle"] == 63075.0
    assert result["commitments"]["remaining_fixed_due"] == 32720.0
    # Rewards (Dec 11) + Scapia habit (Dec 21) = 49,050 + 3,168 = 52,218 pre-salary CC due
    assert result["commitments"]["pre_salary_cc_due"] == 52218.0
    assert result["commitments"]["post_salary_cc_carryover"] == 177556.0

    routes = {r["account_name"]: r for r in result["card_routes"]}
    assert routes["Axis Bank Rewards Credit Card"]["default_hits_pre_salary"] is True
    assert routes["Axis Bank Rewards Credit Card"]["observed_pay_lag_days"] == 1
    assert routes["Scapia VISA Credit Card"]["default_hits_pre_salary"] is True
    assert routes["Scapia VISA Credit Card"]["formal_due_hits_pre_salary"] is False
    assert routes["Scapia VISA Credit Card"]["habit_differs_from_due"] is True
    assert routes["Axis Bank Magnus Credit Card"]["timing_uncertain"] is True
    assert routes["Axis Bank Magnus Credit Card"]["default_hits_pre_salary"] is False

    # Cash-only Dec safe = 159,104 - (32,720 + 52,218) = 74,166
    assert result["runway"]["cash_only_safe"] == 74166.0
    # Two-month free = (159,104 + 289,710) - (84,938 + 95,795 + 177,556) = 90,525
    assert result["runway"]["free_two_months"] == 90525.0
    assert result["runway"]["carryover_holdback"] > 0
    assert result["runway"]["carryover_safe"] < result["runway"]["cash_only_safe"]

    resp = client.get("/api/overview/cashflow-runway?year=2026&month=12")
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["balances"]["savings_reserve"] == 117596.0


def test_cashflow_runway_detects_clearing_cheque_deposit_as_debit_audit_note(
    db_session: Session,
) -> None:
    """Inward clearing cheque ingested as debit should surface an explanatory audit note without mutating rows."""
    axis = Account(
        name="Axis Bank",
        account_type="bank",
        is_asset=True,
        is_liability=False,
        opening_balance=100000.0,
        cash_role="operating",
    )
    db_session.add(axis)
    db_session.flush()

    em = Email(
        id="em-cheque-1",
        subject="Deposition of CTS Outward Clearing Cheque ",
        snippet="cheque number 100234 for INR 62683.00, deposited in A/c no. XX4821",
        received_at=datetime(2026, 11, 13, 8, 14, tzinfo=UTC),
    )
    db_session.add(em)
    ev = FinancialEvent(
        event_type="purchase",
        event_date=datetime(2026, 11, 13, 0, 0, tzinfo=UTC),
        description="Clearing cheque",
    )
    db_session.add(ev)
    db_session.flush()
    db_session.add(
        Posting(
            event_id=ev.id,
            account_id=axis.id,
            amount=62683.0,
            direction="debit",
            posting_type="asset_decrease",
        )
    )
    db_session.add(
        Transaction(
            financial_event_id=ev.id,
            source="gmail:axis_alerts",
            source_email_id=em.id,
            transaction_date=datetime(2026, 11, 13, 0, 0, tzinfo=UTC),
            amount=62683.0,
            direction="debit",
            transaction_type="purchase",
            description="Deposited in A/c no. XX4821",
        )
    )
    db_session.commit()

    res = compute_cashflow_runway(
        db_session, year=2026, month=12, now=datetime(2026, 12, 6, 11, 0, tzinfo=UTC)
    )
    assert len(res["audit_notes"]) == 1
    assert res["audit_notes"][0]["amount"] == 62683.0
    assert res["audit_notes"][0]["balance_impact"] == 125366.0


def test_balance_reconciliation_bridge_retires_when_pending_statement_validates(
    db_session: Session,
) -> None:
    """Pending-month balance bridge must be superseded automatically once that month's PDF anchors."""
    from mymonee.services.ledger import calculate_ledger_balances

    axis = Account(
        name="Axis Bank",
        account_type="bank",
        is_asset=True,
        is_liability=False,
        account_number_masked="4821",
        cash_role="operating",
    )
    db_session.add(axis)
    db_session.flush()

    oct_stmt = CreditCardStatement(
        account_id=axis.id,
        issuer="AXIS",
        statement_type="BANK_ACCOUNT",
        statement_date=datetime(2026, 10, 31, tzinfo=UTC),
        statement_period_end=datetime(2026, 10, 31, tzinfo=UTC),
        original_filename="axis_oct.pdf",
        status="VALIDATED",
    )
    db_session.add(oct_stmt)
    db_session.flush()
    db_session.add(
        StatementAccount(
            statement_id=oct_stmt.id,
            linked_account_id=axis.id,
            account_type="BANK",
            institution="AXIS",
            closing_balance=421459.72,
        )
    )

    bridge_ev = FinancialEvent(
        event_type="balance_reconciliation",
        event_date=datetime(2026, 12, 6, 12, 0, tzinfo=UTC),
        description="Pending Nov gap",
        metadata_json={
            "account_id": axis.id,
            "anchor_date": "2026-10-31",
            "pending_statement_period": "2026-11",
        },
    )
    db_session.add(bridge_ev)
    db_session.flush()
    db_session.add(
        Posting(
            event_id=bridge_ev.id,
            account_id=axis.id,
            amount=3271.99,
            direction="debit",
            posting_type="asset_decrease",
        )
    )
    db_session.add(
        Transaction(
            financial_event_id=bridge_ev.id,
            source="manual",
            transaction_date=datetime(2026, 12, 6, 12, 0, tzinfo=UTC),
            amount=3271.99,
            direction="debit",
            transaction_type="other",
            excludes_from_spending=True,
        )
    )
    db_session.commit()

    # Before Nov PDF arrives: bridge adjusts Oct 31 anchor (421459.72 - 3271.99 = 418187.73)
    before = calculate_ledger_balances(db_session)
    axis_before = next(a for a in before.accounts if a.name == "Axis Bank")
    assert float(axis_before.current_balance) == 418187.73

    # When Nov 30 PDF arrives & anchors at 225502.00, bridge is superseded even though dated Dec 6
    nov_stmt = CreditCardStatement(
        account_id=axis.id,
        issuer="AXIS",
        statement_type="BANK_ACCOUNT",
        statement_date=datetime(2026, 11, 30, tzinfo=UTC),
        statement_period_end=datetime(2026, 11, 30, tzinfo=UTC),
        original_filename="axis_nov.pdf",
        status="VALIDATED",
    )
    db_session.add(nov_stmt)
    db_session.flush()
    db_session.add(
        StatementAccount(
            statement_id=nov_stmt.id,
            linked_account_id=axis.id,
            account_type="BANK",
            institution="AXIS",
            closing_balance=225502.00,
        )
    )
    db_session.commit()

    after = calculate_ledger_balances(db_session)
    axis_after = next(a for a in after.accounts if a.name == "Axis Bank")
    assert float(axis_after.current_balance) == 225502.00


def test_near_full_cc_payment_reduces_statement_due_and_carryover_safe_to_spend(
    db_session: Session,
) -> None:
    """Explicit card-targeted payments slightly below statement due must reconcile against the open
    statement so Safe-to-Spend does not double-count cash outflow + full statement due."""
    from mymonee.services.credit_cards import reconcile_credit_card_payments

    income_cat_id = db_session.scalar(select(Category.id).where(Category.slug == "income"))
    salary_sub_id = db_session.scalar(select(Subcategory.id).where(Subcategory.slug == "salary"))

    axis = Account(
        name="Axis Bank",
        account_type="bank",
        is_asset=True,
        is_liability=False,
        opening_balance=160000.0,
        cash_role="operating",
    )
    magnus = Account(
        name="Axis Bank Magnus Credit Card",
        account_type="credit_card",
        is_asset=False,
        is_liability=True,
        card_last4="7357",
        billing_cycle_start_day=24,
        billing_cycle_end_day=18,
        statement_release_day=18,
        payment_due_day=7,
    )
    db_session.add_all([axis, magnus])
    db_session.flush()

    stmt = CreditCardStatement(
        account_id=magnus.id,
        issuer="AXIS",
        statement_type="CREDIT_CARD",
        card_last4="7357",
        statement_date=datetime(2026, 12, 18, tzinfo=UTC),
        statement_period_start=datetime(2026, 11, 24, tzinfo=UTC),
        statement_period_end=datetime(2026, 12, 18, tzinfo=UTC),
        payment_due_date=datetime(2027, 1, 7, tzinfo=UTC),
        total_amount_due=145593.66,
        original_filename="magnus_dec.pdf",
        status="VALIDATED",
    )
    db_session.add(stmt)
    db_session.flush()
    db_session.add(StatementSummary(statement_id=stmt.id, total_due=Decimal("145593.66")))

    def _add_post(
        acc: Account,
        dt: datetime,
        amt: float,
        direction: str,
        tx_type: str,
        desc: str,
        *,
        cat_id: str | None = None,
        sub_id: str | None = None,
    ):
        ev = FinancialEvent(event_type="transaction", event_date=dt, description=desc)
        db_session.add(ev)
        db_session.flush()
        db_session.add(
            Posting(
                event_id=ev.id,
                account_id=acc.id,
                amount=amt,
                direction=direction,
                posting_type="asset_decrease" if acc.is_asset else "liability_increase",
            )
        )
        db_session.add(
            Transaction(
                financial_event_id=ev.id,
                source="gmail",
                transaction_date=dt,
                amount=amt,
                direction=direction,
                transaction_type=tx_type,
                merchant_raw=desc,
                merchant_normalized=desc,
                description=desc,
                category_id=cat_id,
                subcategory_id=sub_id,
                is_transfer=(tx_type == "transfer"),
                excludes_from_spending=(tx_type == "transfer"),
            )
        )

    # Income anchor so salary cycle resolves cleanly
    _add_post(
        axis,
        datetime(2026, 11, 29, 22, 0, tzinfo=UTC),
        289710.0,
        "credit",
        "income",
        "Salary",
        cat_id=income_cat_id,
        sub_id=salary_sub_id,
    )
    # Near-full payment (-38.48 difference vs statement due) + new post-statement spend
    _add_post(
        axis,
        datetime(2026, 12, 19, 13, 0, tzinfo=UTC),
        145555.18,
        "debit",
        "transfer",
        "CreditCard Payment XX 7357",
    )
    _add_post(
        magnus,
        datetime(2026, 12, 19, 18, 0, tzinfo=UTC),
        570.0,
        "debit",
        "purchase",
        "M S Aparna",
    )
    db_session.commit()

    recon = reconcile_credit_card_payments(db_session, apply_classification=False)
    stmt_rec = recon.statements_by_id[stmt.id]
    assert stmt_rec.paid_amount == Decimal("145555.18")
    assert stmt_rec.payment_status == "PARTIAL"

    rw = compute_cashflow_runway(
        db_session, year=2026, month=12, now=datetime(2026, 12, 19, 21, 0, tzinfo=UTC)
    )
    magnus_route = next(
        r for r in rw["card_routes"] if r["account_name"] == "Axis Bank Magnus Credit Card"
    )
    assert magnus_route["unpaid_statement_due"] == 38.48
    assert magnus_route["current_balance"] == 608.48
    assert magnus_route["expected_cash_amount"] == 608.48
    assert rw["commitments"]["post_salary_cc_carryover"] == 608.48
    assert rw["runway"]["carryover_safe"] > 150000.0
    assert rw["runway"]["free_two_months"] > 150000.0


def test_cashflow_runway_projects_axis_fuel_rebate_and_slab_limits(db_session):
    from mymonee.db.models import Category, Subcategory
    from mymonee.services.credit_cards import compute_credit_card_recurring_bills

    axis_bank = Account(
        name="Axis Bank",
        account_type="bank",
        is_asset=True,
        is_liability=False,
        cash_role="operating",
        opening_balance=100000.0,
    )
    rewards = Account(
        name="Axis Bank Rewards Credit Card",
        account_type="credit_card",
        card_last4="4951",
        is_asset=False,
        is_liability=True,
        billing_cycle_start_day=12,
        billing_cycle_end_day=10,
        statement_release_day=10,
        payment_due_day=30,
    )
    db_session.add_all([axis_bank, rewards])
    db_session.flush()

    fuel_cat = db_session.scalar(select(Category).where(Category.slug == "fuel"))
    income_cat = db_session.scalar(select(Category).where(Category.slug == "income"))
    salary_sub = db_session.scalar(select(Subcategory).where(Subcategory.slug == "salary"))

    def _add_post(
        acc: Account,
        dt: datetime,
        amt: float,
        direction: str,
        tx_type: str,
        desc: str,
        *,
        cat_id=None,
        sub_id=None,
    ):
        ev = FinancialEvent(event_date=dt, event_type=tx_type, status="confirmed", source="gmail")
        db_session.add(ev)
        db_session.flush()
        db_session.add(
            Posting(
                event_id=ev.id,
                account_id=acc.id,
                direction=direction,
                amount=amt,
                posting_type=(
                    "asset_increase"
                    if (acc.is_asset and direction == "credit")
                    else (
                        "asset_decrease"
                        if acc.is_asset
                        else (
                            "liability_decrease" if direction == "credit" else "liability_increase"
                        )
                    )
                ),
            )
        )
        db_session.add(
            Transaction(
                financial_event_id=ev.id,
                source="gmail",
                transaction_date=dt,
                amount=amt,
                direction=direction,
                transaction_type=tx_type,
                merchant_raw=desc,
                merchant_normalized=desc,
                description=desc,
                category_id=cat_id,
                subcategory_id=sub_id,
                is_transfer=(tx_type == "transfer"),
                excludes_from_spending=(tx_type == "transfer"),
            )
        )

    _add_post(
        axis_bank,
        datetime(2026, 11, 30, 10, 0, tzinfo=UTC),
        250000.0,
        "credit",
        "income",
        "Salary",
        cat_id=income_cat.id if income_cat else None,
        sub_id=salary_sub.id if salary_sub else None,
    )
    # Eligible fill: ₹3,845.54 POS -> +1.18% surcharge ₹45.38 -> est billed ₹3,890.92 -> 0.98901% rebate ₹38.48 (net +₹6.90)
    _add_post(
        rewards,
        datetime(2026, 12, 15, 10, 0, tzinfo=UTC),
        3845.54,
        "debit",
        "purchase",
        "ELITE FUEL",
        cat_id=fuel_cat.id if fuel_cat else None,
    )
    # Out-of-slab fill (< ₹400): ₹366.74 POS -> +1.18% surcharge ₹4.33, ₹0.00 rebate (net +₹4.33)
    _add_post(
        rewards,
        datetime(2026, 12, 16, 10, 0, tzinfo=UTC),
        366.74,
        "debit",
        "purchase",
        "ELITE FUEL",
        cat_id=fuel_cat.id if fuel_cat else None,
    )
    # Out-of-slab fill (> ₹4,000): ₹5,232.24 POS -> +1.18% surcharge ₹61.74, ₹0.00 rebate (net +₹61.74)
    _add_post(
        rewards,
        datetime(2026, 12, 17, 10, 0, tzinfo=UTC),
        5232.24,
        "debit",
        "purchase",
        "SANDHYA FUEL",
        cat_id=fuel_cat.id if fuel_cat else None,
    )
    db_session.commit()

    rw = compute_cashflow_runway(
        db_session, year=2026, month=12, now=datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
    )
    route = next(
        r for r in rw["card_routes"] if r["account_name"] == "Axis Bank Rewards Credit Card"
    )
    assert route["projected_fuel_tx_count"] == 3
    assert route["projected_fuel_surcharge"] == pytest.approx(111.45, abs=0.02)
    assert route["projected_fuel_rebate"] == pytest.approx(38.48, abs=0.02)
    assert route["projected_fuel_net_adjustment"] == pytest.approx(72.97, abs=0.02)
    assert route["expected_cash_amount"] == pytest.approx(9444.52 + 72.97, abs=0.02)

    bills = compute_credit_card_recurring_bills(db_session, 2026, 12)
    bill = next(b for b in bills if b["account_id"] == rewards.id)
    assert bill["projected_fuel_rebate"] == pytest.approx(38.48, abs=0.02)
    assert bill["projected_fuel_net_adjustment"] == pytest.approx(72.97, abs=0.02)
    assert bill["expected_amount"] == pytest.approx(9444.52 + 72.97, abs=0.02)


def test_cashflow_runway_projects_scapia_full_fuel_waiver_before_and_after_refund(db_session):
    from mymonee.db.models import Category, Subcategory

    axis_bank = Account(
        name="Axis Bank",
        account_type="bank",
        is_asset=True,
        is_liability=False,
        cash_role="operating",
        opening_balance=100000.0,
    )
    scapia = Account(
        name="Scapia VISA Credit Card",
        account_type="credit_card",
        card_last4="0863",
        is_asset=False,
        is_liability=True,
        billing_cycle_start_day=21,
        billing_cycle_end_day=20,
        statement_release_day=21,
        payment_due_day=8,
    )
    db_session.add_all([axis_bank, scapia])
    db_session.flush()

    fuel_cat = db_session.scalar(select(Category).where(Category.slug == "fuel"))
    income_cat = db_session.scalar(select(Category).where(Category.slug == "income"))
    salary_sub = db_session.scalar(select(Subcategory).where(Subcategory.slug == "salary"))

    def _add_post(
        acc: Account,
        dt: datetime,
        amt: float,
        direction: str,
        tx_type: str,
        desc: str,
        *,
        is_refund=False,
        cat_id=None,
        sub_id=None,
    ):
        ev = FinancialEvent(event_date=dt, event_type=tx_type, status="confirmed", source="gmail")
        db_session.add(ev)
        db_session.flush()
        db_session.add(
            Posting(
                event_id=ev.id,
                account_id=acc.id,
                direction=direction,
                amount=amt,
                posting_type=(
                    "asset_increase"
                    if (acc.is_asset and direction == "credit")
                    else (
                        "asset_decrease"
                        if acc.is_asset
                        else (
                            "liability_decrease" if direction == "credit" else "liability_increase"
                        )
                    )
                ),
            )
        )
        db_session.add(
            Transaction(
                financial_event_id=ev.id,
                source="gmail",
                transaction_date=dt,
                amount=amt,
                direction=direction,
                transaction_type=tx_type,
                is_refund=is_refund,
                merchant_raw=desc,
                merchant_normalized=desc,
                description=desc,
                category_id=cat_id,
                subcategory_id=sub_id,
                is_transfer=(tx_type == "transfer"),
                excludes_from_spending=(tx_type == "transfer"),
            )
        )

    _add_post(
        axis_bank,
        datetime(2026, 11, 30, 10, 0, tzinfo=UTC),
        250000.0,
        "credit",
        "income",
        "Salary",
        cat_id=income_cat.id if income_cat else None,
        sub_id=salary_sub.id if salary_sub else None,
    )
    _add_post(
        scapia,
        datetime(2026, 12, 3, 10, 0, tzinfo=UTC),
        3211.93,
        "debit",
        "purchase",
        "M/s Green Gas Hyderabad In",
        cat_id=fuel_cat.id if fuel_cat else None,
    )
    db_session.commit()

    # Before waiver email: +37.90 surcharge - 37.90 expected waiver = 0.0 net adjustment
    rw_before = compute_cashflow_runway(
        db_session, year=2026, month=12, now=datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
    )
    route_before = next(
        r for r in rw_before["card_routes"] if r["account_name"] == "Scapia VISA Credit Card"
    )
    assert route_before["projected_fuel_surcharge"] == pytest.approx(37.90, abs=0.01)
    assert route_before["projected_fuel_rebate"] == pytest.approx(37.90, abs=0.01)
    assert route_before["projected_fuel_net_adjustment"] == pytest.approx(0.0, abs=0.01)
    assert route_before["expected_cash_amount"] == pytest.approx(3211.93, abs=0.01)

    # After waiver email arrives in ledger (reduces ledger balance to 3174.03 while statement still carries +37.90 surcharge)
    _add_post(
        scapia,
        datetime(2026, 12, 5, 10, 0, tzinfo=UTC),
        37.90,
        "credit",
        "refund",
        "You've received a fuel surcharge waiver",
        is_refund=True,
    )
    db_session.commit()

    rw_after = compute_cashflow_runway(
        db_session, year=2026, month=12, now=datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
    )
    route_after = next(
        r for r in rw_after["card_routes"] if r["account_name"] == "Scapia VISA Credit Card"
    )
    assert route_after["current_balance"] == pytest.approx(3174.03, abs=0.01)
    assert route_after["projected_fuel_net_adjustment"] == pytest.approx(37.90, abs=0.01)
    assert route_after["expected_cash_amount"] == pytest.approx(3211.93, abs=0.01)
