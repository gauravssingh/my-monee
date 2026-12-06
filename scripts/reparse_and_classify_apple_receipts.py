"""Backfill Apple UPI VPA mapping, persistent Apple classification rules, and clean re-parse.

Safe by default (--dry-run); pass --apply to persist changes in SQLite.

Usage:
    .venv/bin/python scripts/reparse_and_classify_apple_receipts.py          # dry-run
    .venv/bin/python scripts/reparse_and_classify_apple_receipts.py --apply  # apply
"""

from __future__ import annotations

import argparse

from sqlalchemy import select
from sqlalchemy.orm import Session

from mymonee.config import get_settings
from mymonee.db.models import (
    Account,
    Category,
    ClassificationRule,
    DataIssueFlag,
    Email,
    StatementTransaction,
    Subcategory,
    Transaction,
    TransactionLink,
    utcnow,
)
from mymonee.db.session import init_engine
from mymonee.domain.enums import DataIssueStatus, EmailParseStatus
from mymonee.ingestion.gmail.client import GmailMessage
from mymonee.ingestion.pipeline import PipelineResult, _persist_parsed
from mymonee.parsers.apple import AppleReceiptParser
from mymonee.parsers.base import EmailContext
from mymonee.services.ledger import calculate_ledger_balances

APPLE_RULE_SPECS: list[tuple[str, str, str]] = [
    ("Apple One", "subscriptions", "software"),
    ("Apple iCloud+", "subscriptions", "software"),
    ("Apple Services", "subscriptions", "software"),
    ("Apple TV", "entertainment", "movies"),
]


def _email_to_context_and_message(email: Email) -> tuple[EmailContext, GmailMessage]:
    ctx = EmailContext(
        message_id=email.id,
        thread_id=email.thread_id,
        sender=email.sender,
        subject=email.subject,
        received_at=email.received_at,
        body_text=email.body_text or "",
        body_html=email.body_html,
        headers=email.headers_json or {},
        labels=email.label_ids_json or [],
    )
    msg = GmailMessage(
        id=email.id,
        thread_id=email.thread_id,
        sender=email.sender,
        subject=email.subject,
        snippet=email.snippet,
        received_at=email.received_at,
        label_ids=email.label_ids_json or [],
        headers=email.headers_json or {},
        body_text=email.body_text or "",
        body_html=email.body_html,
    )
    return ctx, msg


def _ensure_classification_rules(
    session: Session, *, dry_run: bool
) -> dict[str, tuple[str, str | None]]:
    cats = {c.slug: c for c in session.scalars(select(Category)).all()}
    rule_targets: dict[str, tuple[str, str | None]] = {}

    for merchant_name, cat_slug, sub_slug in APPLE_RULE_SPECS:
        cat = cats.get(cat_slug)
        if cat is None:
            continue
        sub = session.scalar(
            select(Subcategory).where(
                Subcategory.category_id == cat.id,
                Subcategory.slug == sub_slug,
            )
        )
        sub_id = sub.id if sub else None
        rule_targets[merchant_name] = (cat.id, sub_id)

        existing = session.scalar(
            select(ClassificationRule).where(
                ClassificationRule.merchant_normalized.ilike(merchant_name)
            )
        )
        if existing:
            action = "keep/update"
            if not dry_run:
                existing.category_id = cat.id
                existing.subcategory_id = sub_id
                existing.priority = 100
                existing.source = "user"
                existing.is_active = True
                existing.updated_at = utcnow()
        else:
            action = "create"
            if not dry_run:
                session.add(
                    ClassificationRule(
                        name=f"{merchant_name} -> {cat.name}",
                        priority=100,
                        is_active=True,
                        merchant_normalized=merchant_name,
                        category_id=cat.id,
                        subcategory_id=sub_id,
                        source="user",
                        hit_count=1,
                        created_at=utcnow(),
                        updated_at=utcnow(),
                    )
                )
        print(f"  Rule [{action}]: {merchant_name!r} -> {cat_slug}/{sub_slug}")
    if not dry_run:
        session.flush()
    return rule_targets


def _balances(session: Session) -> dict[str, str]:
    summary = calculate_ledger_balances(session)
    return {a.name: str(a.current_balance) for a in summary.accounts}


def main() -> None:
    parser_cli = argparse.ArgumentParser(description="Reparse and classify Apple receipts.")
    parser_cli.add_argument("--apply", action="store_true", help="Commit updates to SQLite.")
    parser_cli.add_argument(
        "--upi-id",
        default=None,
        help="UPI VPA to store on the operating bank account when it has none.",
    )
    parser_cli.add_argument(
        "--dedupe-email-tx",
        default=None,
        help="Optional receipt transaction UUID to mark as a duplicate.",
    )
    parser_cli.add_argument(
        "--dedupe-bank-tx",
        default=None,
        help="Optional canonical bank-alert transaction UUID that owns the duplicate.",
    )
    args = parser_cli.parse_args()
    dry_run = not args.apply

    settings = get_settings()
    engine = init_engine(settings)
    print(f"Database: {settings.database_path()}")

    apple_parser = AppleReceiptParser()

    with Session(engine) as session:
        # 1. Inspect the operating bank UPI handle config
        axis_bank = session.scalar(
            select(Account).where(
                Account.account_type.ilike("BANK"),
                Account.cash_role == "operating",
                Account.status != "closed",
            )
        )
        if axis_bank:
            print(
                f"Operating bank: {axis_bank.name} (masked={axis_bank.account_number_masked}, upi={axis_bank.upi_identifier_masked!r})"
            )
            if not axis_bank.upi_identifier_masked and args.upi_id and not dry_run:
                axis_bank.upi_identifier_masked = args.upi_id
                session.flush()

        print("\n1. Classification rules:")
        _ensure_classification_rules(session, dry_run=dry_run)

        # 2. Target active Apple receipt/invoice transactions (exclude previously resolved Jan-Jun history)
        apple_emails = list(
            session.scalars(
                select(Email)
                .where(Email.sender.ilike("%@email.apple.com%"))
                .order_by(Email.received_at.desc())
            ).all()
        )
        print(
            f"\n2. Auditing {len(apple_emails)} @email.apple.com messages with AppleReceiptParser:"
        )
        active_targets: list[tuple[Email, Transaction]] = []
        skipped_reminders = 0
        for em in apple_emails:
            ctx, _ = _email_to_context_and_message(em)
            score = apple_parser.can_parse(ctx)
            parsed = apple_parser.parse(ctx)
            tx = session.scalar(
                select(Transaction).where(Transaction.source_email_id == em.id).limit(1)
            )
            if not parsed:
                skipped_reminders += 1
                continue
            p = parsed[0]
            if tx and tx.transaction_type != "not_a_transaction" and not tx.excludes_from_spending:
                active_targets.append((em, tx))
                print(
                    f"  [REPARSE score={score:.2f}] {p.transaction_date.strftime('%Y-%m-%d')} | ₹{p.amount} | "
                    f"{p.merchant_raw!r} -> {p.extra['category_slug']}/{p.extra['subcategory_slug']} | "
                    f"ref={p.reference_number} | was merchant={tx.merchant_normalized!r} acct={tx.account!r}"
                )

        print(
            f"  (Reminders cleanly returning []: {skipped_reminders}; active receipts queued: {len(active_targets)})"
        )

        if dry_run:
            print(
                "\n[DRY-RUN] Pass --apply to re-parse, classify, optionally deduplicate, and dismiss open Apple flags."
            )
            return

        before = _balances(session)
        result = PipelineResult(run_id="apple_reparse", status="running")

        for em, tx in active_targets:
            ctx, msg = _email_to_context_and_message(em)
            parsed = apple_parser.parse(ctx)[0]
            em.parse_status = EmailParseStatus.PARSED
            em.parse_error = None
            em.provider_hint = "apple_receipt"
            _persist_parsed(
                session,
                message=msg,
                parsed=parsed,
                provider_hint="apple_receipt",
                result=result,
                force_update=True,
            )

        session.flush()

        # 3. Optionally deduplicate a receipt transaction under its canonical bank alert.
        if args.dedupe_email_tx and args.dedupe_bank_tx:
            dup_receipt = session.get(Transaction, args.dedupe_email_tx)
            canonical = session.get(Transaction, args.dedupe_bank_tx)
            if dup_receipt and canonical and not dup_receipt.is_duplicate:
                dup_receipt.is_duplicate = True
                dup_receipt.parent_transaction_id = canonical.id
                dup_receipt.excludes_from_spending = True
                dup_receipt.needs_review = False
                dup_receipt.user_verified = True
                existing_link = session.scalar(
                    select(TransactionLink).where(
                        TransactionLink.from_transaction_id == canonical.id,
                        TransactionLink.to_transaction_id == dup_receipt.id,
                        TransactionLink.kind == "duplicate",
                    )
                )
                if not existing_link:
                    session.add(
                        TransactionLink(
                            from_transaction_id=canonical.id,
                            to_transaction_id=dup_receipt.id,
                            kind="duplicate",
                            confidence=1.0,
                            notes="Merged Apple receipt duplicate with bank alert",
                        )
                    )
                print("Deduplicated Apple receipt under its canonical bank alert.")

        # 4. Dismiss the open DataIssueFlags for verified Apple receipts
        apple_tx_ids = [tx.id for _, tx in active_targets]
        open_apple_flags = list(
            session.scalars(
                select(DataIssueFlag).where(
                    DataIssueFlag.status == DataIssueStatus.OPEN,
                    DataIssueFlag.transaction_id.in_(apple_tx_ids),
                )
            ).all()
        )
        for flag in open_apple_flags:
            flag.status = DataIssueStatus.DISMISSED
            flag.resolved_at = utcnow()
            flag.resolved_note = "Reparsed via AppleReceiptParser onto the operating bank account and classified via Apple rule"
        print(
            f"Dismissed {len(open_apple_flags)} open Data Issue flags on verified Apple transactions."
        )

        # 5. Upgrade POSSIBLE_MATCH APPLE MED ₹219 statement links to MATCHED
        stmt_apple_219 = list(
            session.scalars(
                select(StatementTransaction).where(
                    StatementTransaction.matched_transaction_id.in_(apple_tx_ids),
                    StatementTransaction.description.ilike("%APPLE MED%"),
                )
            ).all()
        )
        for st in stmt_apple_219:
            st.match_status = "MATCHED"
            st.match_confidence = 0.95
            st.match_reason = "Matched Apple iCloud+ UPI mandate invoice to the bank debit"

        session.commit()
        after = _balances(session)
        print("Account balance changes:")
        for name in sorted(set(before) | set(after)):
            if before.get(name) != after.get(name):
                print(f"  - {name}: {before.get(name)} -> {after.get(name)}")


if __name__ == "__main__":
    main()
