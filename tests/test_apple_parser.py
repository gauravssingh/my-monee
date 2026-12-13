"""Tests for AppleReceiptParser, classification rules, and operating UPI account routing."""

from __future__ import annotations

from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from mymonee.db.models import (
    Account,
    Category,
    ClassificationRule,
    Email,
    FinancialEvent,
    Institution,
    Posting,
    Subcategory,
    Transaction,
)
from mymonee.domain.enums import EmailParseStatus
from mymonee.ingestion.gmail.client import GmailMessage
from mymonee.ingestion.pipeline import PipelineResult, _persist_parsed
from mymonee.parsers.apple import AppleReceiptParser
from mymonee.parsers.base import EmailContext
from mymonee.parsers.bootstrap import bootstrap_parsers
from mymonee.parsers.registry import registry


def test_apple_one_receipt_parsing() -> None:
    parser = AppleReceiptParser()
    body = """
Apple
Tax Invoice
9 November 2026
Sequence:3-772085467
Order ID:ABCD123456
Document:111111111111
Apple Account:jane.doe.86@example.com
Apple One
Individual (Monthly)
SAC: 998439
Renews 10 December 2026
₹195.00
Billing and Payment
Jane Doe
Flat 12, Example Residency
Subtotal
₹165.25
IGST charged at 18%
₹29.75
UPI
₹195.00
You can turn off renewal receipts to stop getting emails for each subscription renewal or payment.
View your receipts at any time in App Store settings > Purchase History.
    """
    ctx = EmailContext(
        message_id="apple-one-1",
        thread_id="th-1",
        sender="Apple <no_reply@email.apple.com>",
        subject="Your receipt from Apple.",
        received_at=datetime(2026, 11, 10, 11, 12, tzinfo=UTC),
        body_text=body,
    )
    assert parser.can_parse(ctx) >= 0.95
    items = parser.parse(ctx)
    assert len(items) == 1
    tx = items[0]
    assert tx.amount == Decimal("195.00")
    assert tx.direction == "debit"
    assert tx.transaction_type == "purchase"
    assert tx.transaction_date == datetime(2026, 11, 9, 0, 0, tzinfo=UTC)
    assert tx.merchant_raw == "Apple One"
    assert tx.payment_method == "upi"
    assert tx.reference_number == "ABCD123456"
    assert tx.bank_reference == "111111111111"
    assert tx.extra["category_slug"] == "subscriptions"
    assert tx.extra["subcategory_slug"] == "software"
    assert tx.extra["needs_review"] is False


def test_apple_icloud_invoice_with_okaxis_vpa() -> None:
    parser = AppleReceiptParser()
    body = """
Tax Invoice
23 November 2026
Sequence: 3-781344284
Order ID: ABCD123457
Document: 222222222222
Apple Account: jane.doe.86@example.com
iCloud iCloud+ with 200 GB (Monthly)
SAC: 998315
Renews 24 December 2026
₹219.00
Subtotal ₹185.59
IGST charged at 18% ₹33.41
jane.doe.86-1@okaxis ₹219.00
View your receipts at any time in App Store settings > Purchase History.
    """
    ctx = EmailContext(
        message_id="apple-icloud-1",
        thread_id="th-2",
        sender="Apple <no_reply@email.apple.com>",
        subject="Your invoice from Apple.",
        received_at=datetime(2026, 11, 24, 9, 25, tzinfo=UTC),
        body_text=body,
    )
    items = parser.parse(ctx)
    assert len(items) == 1
    tx = items[0]
    assert tx.amount == Decimal("219.00")
    assert tx.transaction_date == datetime(2026, 11, 23, 0, 0, tzinfo=UTC)
    assert tx.merchant_raw == "Apple iCloud+"
    assert tx.upi_id == "jane.doe.86-1@okaxis"
    assert tx.payment_method == "upi"
    assert tx.extra["category_slug"] == "subscriptions"


def test_apple_legacy_invoice_and_reminder_suppression() -> None:
    parser = AppleReceiptParser()
    legacy_ctx = EmailContext(
        message_id="apple-tv-1",
        thread_id="th-3",
        sender="Apple <no_reply@email.apple.com>",
        subject="Your invoice from Apple.",
        received_at=datetime(2026, 4, 6, 12, 0, tzinfo=UTC),
        body_text=(
            "Tax Invoice BILLED TO UPI INVOICE DATE 06 Apr 2026 ORDER ID ABCD123458 "
            "Apple TV The Pursuit of Happyness Subtotal ₹ 109 IGST ₹ 20 TOTAL ₹ 129"
        ),
    )
    items = parser.parse(legacy_ctx)
    assert len(items) == 1
    assert items[0].amount == Decimal(129)
    assert items[0].merchant_raw == "Apple TV"
    assert items[0].extra["category_slug"] == "entertainment"
    assert items[0].extra["subcategory_slug"] == "movies"

    reminder_ctx = EmailContext(
        message_id="apple-rem-1",
        thread_id="th-4",
        sender="iTunes Store <do_not_reply@email.apple.com>",
        subject="You will be charged for your iCloud+ plan in 7 days",
        received_at=datetime(2026, 11, 17, 7, 19, tzinfo=UTC),
        body_text="Your 200 GB storage plan automatically renews monthly for ₹ 219.",
    )
    bootstrap_parsers(force=True)
    plugin, score = registry.choose(reminder_ctx)
    assert plugin is not None and plugin.name == "apple_receipt"
    assert score >= 0.95
    assert plugin.parse(reminder_ctx) == []


def test_apple_receipt_pipeline_routes_to_operating_bank_and_updates_on_reparse(
    db_session: Session,
) -> None:
    inst = Institution(name="Axis Bank", institution_type="BANK")
    db_session.add(inst)
    db_session.flush()

    axis_acc = Account(
        name="Axis Bank",
        institution_id=inst.id,
        account_type="BANK",
        is_asset=True,
        is_liability=False,
        account_number_masked="4821",
        upi_identifier_masked="jane.doe.86-1@okaxis",
        cash_role="operating",
    )
    cash_acc = Account(
        name="Default Cash Account",
        institution_id=inst.id,
        account_type="CASH",
        is_asset=True,
        is_liability=False,
    )
    sub_cat = db_session.scalar(select(Category).where(Category.slug == "subscriptions"))
    if sub_cat is None:
        sub_cat = Category(name="Subscriptions", slug="subscriptions")
        db_session.add(sub_cat)
        db_session.flush()
    soft_sub = db_session.scalar(
        select(Subcategory).where(
            Subcategory.category_id == sub_cat.id,
            Subcategory.slug == "software",
        )
    )
    if soft_sub is None:
        soft_sub = Subcategory(category_id=sub_cat.id, name="Software", slug="software")
        db_session.add(soft_sub)
        db_session.flush()

    rule = ClassificationRule(
        name="Apple One -> Subscriptions",
        priority=100,
        is_active=True,
        merchant_normalized="Apple One",
        category_id=sub_cat.id,
        subcategory_id=soft_sub.id,
        source="user",
    )
    email = Email(
        id="email-apple-one-reparse",
        thread_id="th-ap-1",
        sender="Apple <no_reply@email.apple.com>",
        subject="Your receipt from Apple.",
        received_at=datetime(2026, 11, 10, 11, 12, tzinfo=UTC),
        parse_status=EmailParseStatus.PARSED,
        body_text=(
            "Tax Invoice 9 November 2026 Order ID: ABCD123456 Document: 111111111111 "
            "Apple One Individual (Monthly) ₹195.00 Subtotal ₹165.25 IGST ₹29.75 UPI ₹195.00"
        ),
    )
    event = FinancialEvent(event_type="purchase", event_date=datetime(2026, 11, 10, tzinfo=UTC))
    db_session.add_all([axis_acc, cash_acc, rule, email, event])
    db_session.flush()

    broken_tx = Transaction(
        source="gmail:unknown",
        source_email_id=email.id,
        amount=Decimal("195.00"),
        currency="INR",
        direction="debit",
        transaction_date=datetime(2026, 11, 9, tzinfo=UTC),
        transaction_type="tax",
        merchant_raw="any time in App Store settings",
        merchant_normalized="Any Time In App Store Settings",
        account="Default Cash Account",
        financial_event_id=event.id,
        needs_review=True,
    )
    db_session.add(broken_tx)
    db_session.flush()
    db_session.add(
        Posting(
            event_id=event.id,
            account_id=cash_acc.id,
            amount=Decimal("195.00"),
            direction="debit",
            posting_type="asset_decrease",
        )
    )
    db_session.commit()

    bootstrap_parsers(force=True)
    ctx = EmailContext(
        message_id=email.id,
        thread_id=email.thread_id,
        sender=email.sender,
        subject=email.subject,
        received_at=email.received_at,
        body_text=email.body_text or "",
    )
    plugin, _ = registry.choose(ctx)
    assert plugin is not None and plugin.name == "apple_receipt"
    parsed = plugin.parse(ctx)[0]

    msg = GmailMessage(
        id=email.id,
        thread_id=email.thread_id,
        sender=email.sender,
        subject=email.subject,
        snippet=None,
        received_at=email.received_at,
        label_ids=[],
        headers={},
        body_text=email.body_text or "",
        body_html=None,
    )
    res = PipelineResult(run_id="test", status="running")
    _persist_parsed(
        db_session,
        message=msg,
        parsed=parsed,
        provider_hint="apple_receipt",
        result=res,
        force_update=True,
    )
    db_session.commit()

    db_session.refresh(broken_tx)
    assert broken_tx.merchant_normalized == "Apple One"
    assert broken_tx.transaction_type == "purchase"
    assert broken_tx.account == "Axis Bank (XX4821)"
    assert broken_tx.category_id == sub_cat.id
    assert broken_tx.subcategory_id == soft_sub.id
    assert broken_tx.classification_source == "user"
    assert broken_tx.needs_review is False

    acc_posting = db_session.scalar(
        select(Posting).where(Posting.event_id == event.id, Posting.account_id.is_not(None))
    )
    assert acc_posting is not None and acc_posting.account_id == axis_acc.id
    cat_posting = db_session.scalar(
        select(Posting).where(Posting.event_id == event.id, Posting.category_id.is_not(None))
    )
    assert cat_posting is not None and cat_posting.category_id == sub_cat.id
