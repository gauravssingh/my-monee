from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy.orm import Session

from mymonee.db.models import Account, Category, Institution, Subcategory, Transaction
from mymonee.ingestion.pipeline import _get_or_create_account
from mymonee.parsers.base import ParsedTransaction
from mymonee.services.transactions import _apply_category_side_effects


def test_category_side_effects_transfers() -> None:
    tx = Transaction(
        amount=Decimal("5000.00"),
        direction="debit",
        transaction_type="purchase",
        is_transfer=False,
        excludes_from_spending=False,
    )
    cat_transfers = Category(id="cat-t", name="Transfers", slug="transfers")
    subcat_cc = Subcategory(
        id="sub-cc", name="Credit Card Payment", slug="credit-card-payment", category_id="cat-t"
    )

    # Moving to transfers
    _apply_category_side_effects(tx, cat_transfers, subcat_cc)
    assert tx.is_transfer is True
    assert tx.excludes_from_spending is True
    assert tx.transaction_type == "transfer"

    # Moving out of transfers to Food & Dining
    cat_food = Category(id="cat-f", name="Food & Dining", slug="food-dining")
    subcat_dining = Subcategory(
        id="sub-d", name="Restaurants", slug="restaurants", category_id="cat-f"
    )

    _apply_category_side_effects(tx, cat_food, subcat_dining)
    assert tx.is_transfer is False
    assert tx.excludes_from_spending is False
    assert tx.transaction_type == "purchase"


def test_category_side_effects_income_and_refund() -> None:
    tx = Transaction(
        amount=Decimal("250.00"),
        direction="credit",
        transaction_type="income",
        is_transfer=False,
        is_refund=False,
        excludes_from_spending=True,
    )
    cat_income = Category(id="cat-inc", name="Income", slug="income")
    subcat_refund = Subcategory(id="sub-ref", name="Refund", slug="refund", category_id="cat-inc")

    _apply_category_side_effects(tx, cat_income, subcat_refund)
    assert tx.is_refund is True
    assert tx.transaction_type == "refund"
    assert tx.excludes_from_spending is True


def test_get_or_create_account_ambiguous_last4(db_session: Session) -> None:
    inst = Institution(name="Axis Bank", institution_type="BANK")
    db_session.add(inst)
    db_session.flush()

    # Both bank account and credit card share last4 digits "4821" in their masked strings
    bank_acc = Account(
        name="Axis Bank Savings",
        institution_id=inst.id,
        account_type="BANK",
        account_number_masked="4821",
        card_last4=None,
    )
    card_acc = Account(
        name="Axis Bank Credit Card",
        institution_id=inst.id,
        account_type="CREDIT_CARD",
        account_number_masked="4821",
        card_last4="7315",
    )
    db_session.add_all([bank_acc, card_acc])
    db_session.commit()

    # 1. ParsedTransaction with account="4821" (no card) should unambiguously pick the BANK account
    parsed_bank = ParsedTransaction(
        amount=500.0,
        currency="INR",
        transaction_date=datetime(2026, 8, 1, tzinfo=UTC),
        direction="debit",
        account="4821",
        merchant_raw="Swiggy",
    )
    resolved = _get_or_create_account(db_session, parsed_bank)
    assert resolved.id == bank_acc.id
    assert resolved.account_type == "BANK"

    # 2. ParsedTransaction with card="7315" should unambiguously pick the CREDIT_CARD account
    parsed_card = ParsedTransaction(
        amount=1200.0,
        currency="INR",
        transaction_date=datetime(2026, 8, 1, tzinfo=UTC),
        direction="debit",
        card="7315",
        merchant_raw="Amazon",
    )
    resolved_card = _get_or_create_account(db_session, parsed_card)
    assert resolved_card.id == card_acc.id
    assert resolved_card.account_type == "CREDIT_CARD"

    # 3. A credit-card payment alert names both accounts; the bank account owns the debit
    parsed_payment = ParsedTransaction(
        amount=1200.0,
        currency="INR",
        transaction_date=datetime(2026, 8, 1, tzinfo=UTC),
        direction="debit",
        account="****4821",
        card="7315",
        transaction_type="transfer",
        merchant_raw="Credit card payment",
        extra={"subcategory_slug": "credit-card-payment", "is_transfer": True},
    )
    resolved_payment = _get_or_create_account(db_session, parsed_payment)
    assert resolved_payment.id == bank_acc.id
    assert resolved_payment.account_type == "BANK"


def test_get_or_create_account_fallback_populates_identifiers(db_session: Session) -> None:
    # ParsedTransaction for a completely new card
    parsed_new = ParsedTransaction(
        amount=350.0,
        currency="INR",
        transaction_date=datetime(2026, 8, 2, tzinfo=UTC),
        direction="debit",
        card="9988",
        merchant_raw="Uber",
    )
    created = _get_or_create_account(db_session, parsed_new)
    assert created.card_last4 == "9988"
    assert created.account_type == "CREDIT_CARD"

    # Subsequent transaction matching "9988" reuses this newly created account
    resolved_again = _get_or_create_account(db_session, parsed_new)
    assert resolved_again.id == created.id


def test_get_or_create_account_skips_closed_account_for_upi_and_prefers_active(
    db_session: Session,
) -> None:
    closed_bank = Account(
        name="Standard Chartered Bank",
        account_type="BANK",
        is_asset=True,
        is_liability=False,
        account_number_masked="3918",
        upi_identifier_masked="janedoe12@axl",
        status="closed",
    )
    active_bank = Account(
        name="Axis Bank Savings",
        account_type="BANK",
        is_asset=True,
        is_liability=False,
        account_number_masked="3918",
        status="active",
    )
    db_session.add_all([closed_bank, active_bank])
    db_session.commit()

    # Account number fallback prefers the active bank account over the closed one
    parsed_acct = ParsedTransaction(
        amount=Decimal("250.00"),
        currency="INR",
        transaction_date=datetime(2026, 12, 1, tzinfo=UTC),
        direction="debit",
        account="3918",
        merchant_raw="Swiggy",
    )
    assert _get_or_create_account(db_session, parsed_acct).id == active_bank.id

    # UPI handle on a closed account must not hijack new UPI transactions
    parsed_upi = ParsedTransaction(
        amount=Decimal("100.00"),
        currency="INR",
        transaction_date=datetime(2026, 12, 1, tzinfo=UTC),
        direction="debit",
        upi_id="janedoe12@axl",
        merchant_raw="Tea Shop",
    )
    resolved_upi = _get_or_create_account(db_session, parsed_upi)
    assert resolved_upi.id != closed_bank.id


def test_accounts_api_preserves_and_updates_status(client) -> None:
    create_res = client.post(
        "/api/accounts",
        json={
            "name": "Legacy Bank",
            "account_type": "BANK",
            "is_asset": True,
            "is_liability": False,
            "opening_balance": 2500.0,
            "status": "closed",
        },
    )
    assert create_res.status_code == 200
    account_id = create_res.json()["id"]

    list_res = client.get("/api/accounts")
    assert list_res.status_code == 200
    payload = list_res.json()
    legacy = next(a for a in payload["accounts"] if a["id"] == account_id)
    assert legacy["status"] == "closed"
    assert payload["assets"] == 0.0

    patch_res = client.patch(
        f"/api/accounts/{account_id}",
        json={
            "name": "Legacy Bank",
            "account_type": "BANK",
            "is_asset": True,
            "is_liability": False,
            "opening_balance": 2500.0,
            "status": "active",
        },
    )
    assert patch_res.status_code == 200
    after_res = client.get("/api/accounts").json()
    reopened = next(a for a in after_res["accounts"] if a["id"] == account_id)
    assert reopened["status"] == "active"
    assert after_res["assets"] == 2500.0


def test_recurring_cycle_marks_paid_in_period_and_advances_next_due(
    db_session: Session, client
) -> None:
    from mymonee.db.models import Merchant, RecurringTransaction, Subscription

    merchant = Merchant(
        display_name="Family Member",
        canonical_name="Family Member",
        normalized_key="family member",
    )
    db_session.add(merchant)
    db_session.flush()

    rt = RecurringTransaction(
        name="Family Member",
        merchant_id=merchant.id,
        expected_amount=Decimal("20000.00"),
        frequency="monthly",
        expected_day=1,
        status="active",
    )
    db_session.add(rt)
    db_session.flush()

    sub = Subscription(
        recurring_transaction_id=rt.id,
        name="Family Member",
        amount=Decimal("20000.00"),
        status="active",
    )
    db_session.add(sub)
    db_session.add(
        Transaction(
            source="gmail:axis_alerts",
            transaction_date=datetime(2026, 12, 1, 10, 0, tzinfo=UTC),
            amount=Decimal("20000.00"),
            direction="debit",
            transaction_type="purchase",
            merchant_raw="FAMILY MEMBER",
            merchant_normalized="Family Member",
            merchant_entity_id=merchant.id,
        )
    )
    db_session.commit()

    res = client.get("/api/recurring?year=2026&month=12")
    assert res.status_code == 200
    item = next(s for s in res.json()["subscriptions"] if s["name"] == "Family Member")
    assert item["paid_in_period"] is True
    assert item["paid_date"].startswith("2026-12-01")
    assert item["next_billing_date"].startswith("2027-01-01")


def test_extractors_ignore_emails_promo_numbers_and_bank_account_masks() -> None:
    from mymonee.parsers.base import EmailContext
    from mymonee.parsers.extract import extract_account, extract_card, extract_upi_id
    from mymonee.parsers.generic import GenericHeuristicParser

    # Email addresses must never be treated as UPI IDs
    assert extract_upi_id("Contact support@openrouter.ai or jane.doe.86@example.com") is None
    assert extract_upi_id("Reply to info@robu.in for invoice") is None
    # Real Indian UPI VPAs still match (including before trailing sentence punctuation)
    assert extract_upi_id("Paid to merchant@okaxis for order") == "merchant@okaxis"
    assert extract_upi_id("Sent via user@upi.") == "user@upi"

    # Unrelated numbers far from 'account' must not be captured
    assert (
        extract_account(
            "Exclusive offers on your ICICI Bank Salaried Account! Get 29% off with offer code 3654."
        )
        is None
    )
    assert extract_account("Your Axis Bank Wallet A/c recharge is successful for Rs 90") is None
    # Valid masked and short bank account references still match
    assert extract_account("Your A/c no. XX4821 has been debited") == "****4821"
    assert extract_account("ICICI Bank Savings Account XX143") == "XX143"
    assert extract_account("Bank Account : XXXX804821") == "****4821"

    # Bank/Wallet account masks must not be misread as 4-digit credit card numbers
    assert extract_card("Your A/c no. XX4821 has been debited") is None
    assert extract_card("Your Axis Bank Wallet A/c XX9630 recharge is successful") is None
    assert extract_card("INR 2058.77 spent on credit card no. XX7315") == "7315"
    assert extract_card("Transaction on card ending in 6402") == "6402"
    assert (
        extract_card(
            "Redeemed EDGE Reward Points for Customer ID XXXXX1596. Your credit card terms apply."
        )
        is None
    )
    assert (
        extract_card(
            "Customer ID XXXXX1596. Spent INR 100 on credit card no. XX7315 at TravelEdge."
        )
        == "7315"
    )

    # Substring 'upi' inside unrelated words like 'Jupiter' must not force payment_method='upi'
    parser = GenericHeuristicParser()
    parsed = parser.parse(
        EmailContext(
            message_id="msg-jupiter",
            thread_id="th-jupiter",
            sender="billing@example.com",
            subject="Your Jupiter subscription receipt",
            received_at=datetime(2026, 11, 1, tzinfo=UTC),
            body_text="Paid INR 500.00 on 2026-11-01. Contact support@example.com.",
        )
    )
    assert len(parsed) == 1
    assert parsed[0].upi_id is None
    assert parsed[0].payment_method is None


def test_get_or_create_account_never_creates_bank_from_upi_and_routes_wallets(
    db_session: Session,
) -> None:
    wallet = Account(
        name="FASTag Wallet",
        account_type="WALLET",
        is_asset=True,
        is_liability=False,
        status="active",
    )
    db_session.add(wallet)
    db_session.commit()

    # Unmatched UPI ID or electronic email must NOT create BANK rows OR misclassify as Cash
    acc_upi = _get_or_create_account(
        db_session,
        ParsedTransaction(
            amount=Decimal("500.00"),
            currency="INR",
            transaction_date=datetime(2026, 12, 1, tzinfo=UTC),
            direction="debit",
            upi_id="merchant@okaxis",
            payment_method="upi",
            merchant_raw="OpenRouter",
        ),
    )
    assert acc_upi.account_type == "OTHER"
    assert acc_upi.name == "Unassigned Online Account"

    acc_pm = _get_or_create_account(
        db_session,
        ParsedTransaction(
            amount=Decimal("352.00"),
            currency="INR",
            transaction_date=datetime(2026, 12, 1, tzinfo=UTC),
            direction="debit",
            payment_method="upi",
            merchant_raw="Airtel",
        ),
    )
    assert acc_pm.id == acc_upi.id
    assert db_session.query(Account).filter(Account.account_type == "BANK").count() == 0
    assert db_session.query(Account).filter(Account.account_type == "CASH").count() == 0

    # Explicit cash / ATM cash withdrawal still resolves to Default Cash Account
    acc_cash = _get_or_create_account(
        db_session,
        ParsedTransaction(
            amount=Decimal("2500.00"),
            currency="INR",
            transaction_date=datetime(2026, 12, 1, tzinfo=UTC),
            direction="debit",
            transaction_type="cash_withdrawal",
            merchant_raw="ATM Withdrawal",
        ),
    )
    assert acc_cash.account_type == "CASH"
    assert acc_cash.name == "Default Cash Account"

    # Wallet recharge alert routes to existing WALLET account instead of creating '****9630 Account'
    acc_wallet = _get_or_create_account(
        db_session,
        ParsedTransaction(
            amount=Decimal("90.00"),
            currency="INR",
            transaction_date=datetime(2026, 12, 1, tzinfo=UTC),
            direction="debit",
            account="****9630",
            description="Your Axis Bank Wallet A/c recharge is successful",
        ),
    )
    assert acc_wallet.id == wallet.id


def test_extract_statement_metadata_handles_unformatted_six_digit_and_entities() -> None:
    from mymonee.statements.discovery import extract_statement_metadata

    meta1 = extract_statement_metadata(
        subject="Your Scapia Federal credit card statement for November, 2026",
        snippet="Statement Date: 21 Nov 2026 Due Date: 09 Dec 2026 Total Amount Due ₹204391.00",
        body="Total Amount Due &#8202; ₹204,391.00 Minimum Amount Due ₹10,219.55",
    )
    assert meta1["total_amount_due"] == 204391.0

    meta2 = extract_statement_metadata(
        subject="Your Scapia Federal credit card statement for September, 2026",
        snippet="Total Amount Due ₹17858.82 Minimum Amount",
    )
    assert meta2["total_amount_due"] == 17858.82


def test_cc_payment_classifier_statement_matching_and_balance_recalculation(
    db_session: Session, client
) -> None:
    from sqlalchemy import select

    from mymonee.db.models import (
        Account,
        Category,
        CreditCardStatement,
        FinancialEvent,
        Posting,
        StatementSummary,
        Subcategory,
        Transaction,
    )
    from mymonee.services.credit_cards import reconcile_credit_card_payments
    from mymonee.services.ledger import calculate_ledger_balances

    cat_transfers = db_session.scalar(select(Category).where(Category.slug == "transfers"))
    if not cat_transfers:
        cat_transfers = Category(name="Transfers", slug="transfers")
        db_session.add(cat_transfers)
        db_session.flush()
    sub_cc_pay = db_session.scalar(
        select(Subcategory).where(
            Subcategory.category_id == cat_transfers.id,
            Subcategory.slug == "credit-card-payment",
        )
    )
    if not sub_cc_pay:
        sub_cc_pay = Subcategory(
            category_id=cat_transfers.id,
            name="Credit Card Payment",
            slug="credit-card-payment",
        )
        db_session.add(sub_cc_pay)
        db_session.flush()

    bank = Account(
        name="Axis Bank",
        account_type="bank",
        is_asset=True,
        is_liability=False,
        opening_balance=500000.0,
    )
    scapia_visa = Account(
        name="Scapia VISA Credit Card",
        account_type="credit_card",
        is_asset=False,
        is_liability=True,
        card_last4="6402",
        opening_balance=0.0,
    )
    db_session.add(scapia_visa)
    db_session.flush()

    scapia_rupay = Account(
        name="Scapia RuPay Credit Card",
        account_type="credit_card",
        is_asset=False,
        is_liability=True,
        card_last4="5287",
        opening_balance=0.0,
        metadata_json={"primary_card_account_id": scapia_visa.id},
    )
    db_session.add_all([bank, scapia_rupay])
    db_session.flush()

    # Historical spends before latest statement (should NOT inflate balance once statement anchors)
    for acc, amt in [(scapia_visa, 100000.0), (scapia_rupay, 13000.0)]:
        ev = FinancialEvent(
            event_type="purchase",
            event_date=datetime(2026, 10, 25, 10, 0, tzinfo=UTC),
            description="Historical CC spend",
        )
        db_session.add(ev)
        db_session.flush()
        db_session.add(
            Posting(
                event_id=ev.id,
                account_id=acc.id,
                amount=amt,
                direction="debit",
                posting_type="liability_increase",
            )
        )
        db_session.add(
            Transaction(
                source="gmail:scapia_federal",
                financial_event_id=ev.id,
                transaction_date=datetime(2026, 10, 25, 10, 0, tzinfo=UTC),
                amount=Decimal(str(amt)),
                direction="debit",
                transaction_type="purchase",
                card=acc.card_last4,
            )
        )

    # Latest statement for 21 Oct - 20 Nov 2026 with ₹204,391.00 due
    stmt = CreditCardStatement(
        account_id=scapia_visa.id,
        issuer="SCAPIA",
        statement_type="CREDIT_CARD",
        card_last4="6402",
        statement_period_start=datetime(2026, 10, 21, tzinfo=UTC),
        statement_period_end=datetime(2026, 11, 20, tzinfo=UTC),
        statement_date=datetime(2026, 11, 21, tzinfo=UTC),
        payment_due_date=datetime(2026, 12, 9, tzinfo=UTC),
        total_amount_due=204391.00,
        original_filename="scapia_nov.pdf",
        status="PASSWORD_FAILED",
    )
    db_session.add(stmt)
    db_session.flush()
    db_session.add(
        StatementSummary(
            statement_id=stmt.id,
            total_due=204391.00,
            statement_date=datetime(2026, 11, 21, tzinfo=UTC),
        )
    )

    # Bank debit payment matching statement due on 21 Nov 2026 (initially unclassified 'purchase')
    ev_pay = FinancialEvent(
        event_type="purchase",
        event_date=datetime(2026, 11, 21, 14, 0, tzinfo=UTC),
        description="THE FEDERAL BANK LI",
    )
    db_session.add(ev_pay)
    db_session.flush()
    db_session.add(
        Posting(
            event_id=ev_pay.id,
            account_id=bank.id,
            amount=204391.00,
            direction="debit",
            posting_type="asset_decrease",
        )
    )
    pay_tx = Transaction(
        source="gmail:axis_alerts",
        financial_event_id=ev_pay.id,
        transaction_date=datetime(2026, 11, 21, 14, 0, tzinfo=UTC),
        amount=Decimal("204391.00"),
        direction="debit",
        transaction_type="purchase",
        merchant_raw="THE FEDERAL BANK LI",
        description="INR 204391.00 was debited from your A/c no. XX4821.",
    )
    db_session.add(pay_tx)

    # Post-statement spend on 22 Nov 2026
    ev_post = FinancialEvent(
        event_type="purchase",
        event_date=datetime(2026, 11, 22, 12, 0, tzinfo=UTC),
        description="Zepto",
    )
    db_session.add(ev_post)
    db_session.flush()
    db_session.add(
        Posting(
            event_id=ev_post.id,
            account_id=scapia_visa.id,
            amount=770.00,
            direction="debit",
            posting_type="liability_increase",
        )
    )
    db_session.add(
        Transaction(
            source="gmail:scapia_federal",
            financial_event_id=ev_post.id,
            transaction_date=datetime(2026, 11, 22, 12, 0, tzinfo=UTC),
            amount=Decimal("770.00"),
            direction="debit",
            transaction_type="purchase",
            card="6402",
            merchant_raw="Zepto",
        )
    )
    db_session.commit()

    recon = reconcile_credit_card_payments(db_session, apply_classification=True)
    db_session.commit()

    assert len(recon.statements) == 1
    assert recon.statements[0].payment_status == "PAID"
    assert recon.statements[0].paid_amount == Decimal("204391.00")

    db_session.refresh(pay_tx)
    assert pay_tx.transaction_type == "transfer"
    assert pay_tx.is_transfer is True
    assert pay_tx.excludes_from_spending is True
    assert pay_tx.subcategory_id == sub_cc_pay.id
    assert pay_tx.classification_signals["matched_statement_id"] == stmt.id

    summary = calculate_ledger_balances(db_session)
    by_name = {a.name: a for a in summary.accounts}
    # 204,391 due - 204,391 paid + 770 unbilled post-statement spend = 770
    assert by_name["Scapia VISA Credit Card"].current_balance == Decimal("770.00")
    assert by_name["Scapia VISA Credit Card"].statement_payment_status == "PAID"
    # Secondary RuPay card defers billed balance to primary Scapia VISA card
    assert by_name["Scapia RuPay Credit Card"].current_balance == Decimal(0)

    # Verify API endpoints surface payment status and due fields
    acc_res = client.get("/api/accounts")
    assert acc_res.status_code == 200
    visa_api = next(a for a in acc_res.json()["accounts"] if a["name"] == "Scapia VISA Credit Card")
    assert visa_api["balance"] == 770.0
    assert visa_api["statement_payment_status"] == "PAID"
    assert visa_api["statement_due"] == 204391.0

    stmt_res = client.get("/api/statements")
    assert stmt_res.status_code == 200
    stmt_api = stmt_res.json()["statements"][0]
    assert stmt_api["payment_status"] == "PAID"
    assert stmt_api["paid_amount"] == 204391.0
    assert len(stmt_api["matched_payments"]) == 1


def test_statement_ingest_deduplicates_by_email_and_filename(db_session: Session) -> None:
    from mymonee.db.models import CreditCardStatement
    from mymonee.statements.discovery import DiscoveredStatementCandidate
    from mymonee.statements.service import ingest_candidate

    existing = CreditCardStatement(
        source_email_id="email-2019-jul",
        source_attachment_id="old-att-id",
        issuer="ICICI",
        statement_type="CREDIT_CARD",
        statement_date=datetime(2019, 7, 31, tzinfo=UTC),
        original_filename="Statement_2019MTH07_049537075.pdf",
        status="VALIDATED",
    )
    db_session.add(existing)
    db_session.commit()

    # Re-discovering the same email with a refreshed Gmail attachmentId must return the existing row
    cand = DiscoveredStatementCandidate(
        source_email_id="email-2019-jul",
        source_attachment_id="new-ephemeral-att-id",
        issuer="ICICI",
        card_last4=None,
        statement_date=datetime(2019, 7, 31, tzinfo=UTC),
        statement_period_start=datetime(2019, 7, 1, tzinfo=UTC),
        statement_period_end=datetime(2019, 7, 31, tzinfo=UTC),
        original_filename="Statement_2019MTH07_049537075.pdf",
    )
    resolved = ingest_candidate(db_session, cand, source=None, attachment_bytes=None)
    assert resolved.id == existing.id
    assert db_session.query(CreditCardStatement).count() == 1


def test_parsers_reject_promos_reminders_notices_and_false_cash_withdrawals() -> None:
    from mymonee.parsers.axis import AxisBankParser
    from mymonee.parsers.base import EmailContext
    from mymonee.parsers.extract import infer_transaction_type
    from mymonee.parsers.generic import GenericHeuristicParser

    generic = GenericHeuristicParser()
    axis = AxisBankParser()
    now = datetime(2026, 12, 1, tzinfo=UTC)

    noise_emails = [
        EmailContext(
            message_id="n1",
            thread_id="t1",
            sender="do_not_reply@email.apple.com",
            subject="You will be charged for your iCloud+ plan in 7 days",
            received_at=now,
            body_text="Your plan renewal of INR 219.00 will be charged in 7 days before each renewal date.",
        ),
        EmailContext(
            message_id="n2",
            thread_id="t2",
            sender="noreply@axismaxlife.info",
            subject="Protect Your Family with ₹2 Cr Cover @ ₹902/Month",
            received_at=now,
            body_text="Pay for 15 Years, Get 100% Premiums Back! Withdraw benefits cleanly.",
        ),
        EmailContext(
            message_id="n3",
            thread_id="t3",
            sender="noreply@instamart.in",
            subject="Your Instamart order was successfully delivered",
            received_at=now,
            body_text="Order total Rs 322 was delivered to your doorstep.",
        ),
        EmailContext(
            message_id="n4",
            thread_id="t4",
            sender="alerts@axis.bank.in",
            subject="Important information regarding your MAGNUS Credit Card",
            received_at=now,
            body_text="Updated credit limit INR 50,000 for individual Customer ID level.",
        ),
    ]

    for msg in noise_emails:
        assert generic.can_parse(msg) == 0.0, f"GenericHeuristicParser should reject {msg.subject}"
        assert axis.can_parse(msg) == 0.0, f"AxisAlertParser should reject {msg.subject}"

    # Generic 'withdraw' text is not cash_withdrawal; explicit ATM withdrawal still is
    assert (
        infer_transaction_type("Withdraw long-term benefits on Rs 500 plan", "debit")
        != "cash_withdrawal"
    )
    assert (
        infer_transaction_type("INR 2500 withdrawn at an ATM using your debit card", "debit")
        == "cash_withdrawal"
    )


def test_emi_conversion_offer_is_not_an_emi_transaction() -> None:
    from mymonee.parsers.extract import infer_transaction_type

    conversion_offer = (
        "Transaction amount INR 39764. To convert the Transaction into EMI, Click here."
    )

    assert infer_transaction_type(conversion_offer, "debit") == "purchase"
    assert infer_transaction_type("EMI transaction debit, installment 3/12", "debit") == "emi"


def test_flag_not_a_statement_dismisses_and_excludes_from_lists_and_ledger(
    db_session: Session, client
) -> None:
    from mymonee.db.models import Account, CreditCardStatement, Email, StatementAccount
    from mymonee.services.ledger import calculate_ledger_balances

    card = Account(
        name="Axis Bank Credit Card",
        account_type="credit_card",
        is_asset=False,
        is_liability=True,
        card_last4="7315",
    )
    email = Email(
        id="email-not-stmt",
        sender="alerts@example.com",
        subject="Your yearly summary brochure",
        parse_status="parsed",
    )
    db_session.add_all([card, email])
    db_session.flush()

    stmt = CreditCardStatement(
        account_id=card.id,
        source_email_id=email.id,
        issuer="AXIS",
        statement_type="CREDIT_CARD",
        card_last4="7315",
        statement_date=datetime(2026, 12, 1, tzinfo=UTC),
        total_amount_due=99999.0,
        original_filename="brochure.pdf",
        status="PASSWORD_FAILED",
    )
    db_session.add(stmt)
    db_session.flush()
    db_session.add(
        StatementAccount(
            statement_id=stmt.id,
            linked_account_id=card.id,
            account_type="CREDIT_CARD",
            institution="AXIS",
            account_identifier="7315",
            closing_balance=99999.0,
        )
    )
    db_session.commit()

    res = client.post(f"/api/statements/{stmt.id}/not-a-statement")
    assert res.status_code == 200
    payload = res.json()
    assert payload["success"] is True
    assert payload["status"] == "NOT_A_STATEMENT"

    # Excluded from default /api/statements and /api/accounts/{id}/statements
    list_res = client.get("/api/statements").json()
    assert all(s["id"] != stmt.id for s in list_res["statements"])
    acc_res = client.get(f"/api/accounts/{card.id}/statements").json()
    assert all(s["id"] != stmt.id for s in acc_res["statements"])

    # Opt-in include_dismissed=true still retrieves it for auditability
    dismissed_res = client.get("/api/statements?include_dismissed=true").json()
    assert any(
        s["id"] == stmt.id and s["status"] == "NOT_A_STATEMENT" for s in dismissed_res["statements"]
    )

    # Source email is marked skipped so ingestion won't reprocess it
    db_session.expire_all()
    db_session.refresh(email)
    assert email.parse_status == "skipped"
    assert email.parse_error == "Marked by user as not a statement"

    # Dismissed statement must not anchor card liability balance
    summary = calculate_ledger_balances(db_session)
    card_proj = next(a for a in summary.accounts if a.account_id == card.id)
    assert card_proj.current_balance == Decimal(0)
    assert card_proj.statement_due is None


def test_cc_reconciliation_falls_back_to_bank_and_cc_statement_history(
    db_session: Session,
) -> None:
    from mymonee.db.models import (
        CreditCardStatement,
        StatementSummary,
        StatementTransaction,
    )
    from mymonee.services.credit_cards import reconcile_credit_card_payments

    bank = Account(
        id="acc-hist-axis-bank",
        name="Axis Bank",
        account_type="BANK",
        is_asset=True,
        is_liability=False,
    )
    card = Account(
        id="acc-hist-axis-cc",
        name="Axis Bank Rewards Credit Card",
        account_type="CREDIT_CARD",
        is_asset=False,
        is_liability=True,
        card_last4="7315",
    )
    db_session.add_all([bank, card])
    db_session.flush()

    # Statement 1 (2024-10-10): due 30,295.12, paid 27,998.12 from Axis Bank after 2,297.00 refunds
    cc_stmt_1 = CreditCardStatement(
        id="cc-hist-1",
        account_id=card.id,
        issuer="AXIS",
        statement_type="CREDIT_CARD",
        card_last4="7315",
        statement_date=datetime(2024, 10, 10, tzinfo=UTC),
        total_amount_due=30295.12,
        original_filename="axis_cc_2024_10.pdf",
        status="VALIDATED",
    )
    # Statement 2 (2024-11-10): contains MB PAYMENT for stmt 1 + in-cycle refund/credits,
    # due 90,901.48 with NO bank statement present in DB -> falls back to cc_stmt_3 line
    cc_stmt_2 = CreditCardStatement(
        id="cc-hist-2",
        account_id=card.id,
        issuer="AXIS",
        statement_type="CREDIT_CARD",
        card_last4="7315",
        statement_date=datetime(2024, 11, 10, tzinfo=UTC),
        total_amount_due=90901.48,
        original_filename="axis_cc_2024_11.pdf",
        status="VALIDATED",
    )
    cc_stmt_3 = CreditCardStatement(
        id="cc-hist-3",
        account_id=card.id,
        issuer="AXIS",
        statement_type="CREDIT_CARD",
        card_last4="7315",
        statement_date=datetime(2024, 12, 10, tzinfo=UTC),
        total_amount_due=0.0,
        original_filename="axis_cc_2024_12.pdf",
        status="VALIDATED",
    )
    bank_stmt = CreditCardStatement(
        id="bank-hist-oct",
        account_id=bank.id,
        issuer="AXIS",
        statement_type="BANK_ACCOUNT",
        statement_date=datetime(2024, 10, 31, tzinfo=UTC),
        original_filename="axis_bank_oct24.pdf",
        status="VALIDATED",
    )
    db_session.add_all([cc_stmt_1, cc_stmt_2, cc_stmt_3, bank_stmt])
    db_session.flush()

    db_session.add_all(
        [
            StatementSummary(
                statement_id=cc_stmt_1.id,
                total_due=Decimal("30295.12"),
                statement_date=datetime(2024, 10, 10, tzinfo=UTC),
            ),
            StatementSummary(
                statement_id=cc_stmt_2.id,
                payments=Decimal("27998.12"),
                total_due=Decimal("90901.48"),
                statement_date=datetime(2024, 11, 10, tzinfo=UTC),
            ),
            StatementSummary(
                statement_id=cc_stmt_3.id,
                payments=Decimal("90901.48"),
                total_due=Decimal("0.00"),
                statement_date=datetime(2024, 12, 10, tzinfo=UTC),
            ),
            StatementTransaction(
                statement_id=cc_stmt_2.id,
                transaction_date=datetime(2024, 10, 22, tzinfo=UTC),
                description="AMAZON PAY INDIA REFUND",
                transaction_type="PURCHASE",
                amount=Decimal("2297.00"),
                credit_amount=Decimal("2297.00"),
            ),
            StatementTransaction(
                statement_id=cc_stmt_2.id,
                transaction_date=datetime(2024, 10, 24, tzinfo=UTC),
                description="MB PAYMENT #NHKYOFGH7SI9K7",
                transaction_type="PAYMENT",
                amount=Decimal("27998.12"),
                credit_amount=Decimal("27998.12"),
            ),
            StatementTransaction(
                statement_id=cc_stmt_3.id,
                transaction_date=datetime(2024, 11, 13, tzinfo=UTC),
                description="MB PAYMENT #TNXTEKTIUJEV2L",
                transaction_type="PAYMENT",
                amount=Decimal("90901.48"),
                credit_amount=Decimal("90901.48"),
            ),
            StatementTransaction(
                statement_id=bank_stmt.id,
                transaction_date=datetime(2024, 10, 24, tzinfo=UTC),
                description="CREDITCARD PAYMENT XXXX 7315 REF#NHKYOFGH7SI9K7",
                transaction_type="DEBIT",
                amount=Decimal("27998.12"),
                debit_amount=Decimal("27998.12"),
            ),
        ]
    )
    db_session.commit()

    res = reconcile_credit_card_payments(db_session, apply_classification=True)

    rec1 = res.statements_by_id[cc_stmt_1.id]
    assert rec1.payment_status == "PAID"
    assert rec1.paid_amount == Decimal("27998.12")
    assert rec1.in_cycle_credits == Decimal("2297.00")
    assert len(rec1.all_matched_payments) == 1
    assert rec1.all_matched_payments[0].account_name == "Axis Bank"
    assert rec1.all_matched_payments[0].source_kind == "bank_statement"

    rec2 = res.statements_by_id[cc_stmt_2.id]
    assert rec2.payment_status == "PAID"
    assert rec2.paid_amount == Decimal("90901.48")
    assert len(rec2.all_matched_payments) == 1
    assert rec2.all_matched_payments[0].account_name == "Axis Bank (Mobile Banking)"
    assert rec2.all_matched_payments[0].source_kind == "cc_statement"
