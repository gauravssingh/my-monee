"""User-reported data-extraction issue flags.

Flagging is purely additive — it never mutates the transaction. The point is
to let a data-quality problem (wrong amount, wrong date, an email parsed as a
transaction when it isn't, ...) be recorded in a few seconds without stopping
to fix it, then triaged later in bulk once the same root cause (a parser bug
for one bank, a bad merchant match) has been found across many flags.

Resolving a flag is the other half: for a field-level correction (wrong amount,
date, merchant or direction) the user's `suggested_value` is written onto the
transaction, so the ledger and every aggregate built on it agree with what the
user confirmed.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from dateutil import parser as date_parser
from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from mymonee.db.models import DataIssueFlag, Email, StatementTransaction, Transaction, utcnow
from mymonee.domain.enums import DataIssueStatus, DataIssueType, EmailParseStatus, TransactionType
from mymonee.merchants.normalize import normalize_merchant
from mymonee.services.ledger import sync_transaction_postings

VALID_ISSUE_TYPES = {member.value for member in DataIssueType}
VALID_STATUSES = {member.value for member in DataIssueStatus}

# Whitelist of transaction fields that can be pointed at by a flag — keeps
# `reported_value` snapshots meaningful and prevents flagging internal/relationship
# attributes.
FLAGGABLE_FIELDS = {
    "amount",
    "currency",
    "direction",
    "transaction_date",
    "merchant_raw",
    "merchant_normalized",
    "description",
    "account",
    "card",
    "upi_id",
    "reference_number",
    "category_id",
}


def serialize_issue(issue: DataIssueFlag) -> dict[str, Any]:
    tx = issue.transaction
    return {
        "id": issue.id,
        "transaction_id": issue.transaction_id,
        "issue_type": issue.issue_type,
        "field_name": issue.field_name,
        "reported_value": issue.reported_value,
        "suggested_value": issue.suggested_value,
        "note": issue.note,
        "status": issue.status,
        "source": issue.source,
        "merchant_normalized": issue.merchant_normalized,
        "created_at": issue.created_at.isoformat() if issue.created_at else None,
        "resolved_at": issue.resolved_at.isoformat() if issue.resolved_at else None,
        "resolved_note": issue.resolved_note,
        "transaction": None
        if tx is None
        else {
            "id": tx.id,
            "merchant": tx.merchant_normalized or tx.merchant_raw,
            "amount": float(tx.amount) if tx.amount is not None else None,
            "currency": tx.currency,
            "transaction_date": tx.transaction_date.isoformat() if tx.transaction_date else None,
            "source_email_id": tx.source_email_id,
        },
    }


def flag_transaction_issue(
    session: Session,
    transaction_id: str,
    *,
    issue_type: str,
    field_name: str | None = None,
    suggested_value: str | None = None,
    note: str | None = None,
) -> DataIssueFlag:
    if issue_type not in VALID_ISSUE_TYPES:
        raise HTTPException(status_code=400, detail=f"Unknown issue_type: {issue_type}")
    if field_name is not None and field_name not in FLAGGABLE_FIELDS:
        raise HTTPException(status_code=400, detail=f"Unknown field_name: {field_name}")

    tx = session.get(Transaction, transaction_id)
    if tx is None:
        raise HTTPException(status_code=404, detail="Transaction not found")

    reported_value: str | None = None
    if field_name:
        value = getattr(tx, field_name)
        reported_value = None if value is None else str(value)

    issue = DataIssueFlag(
        transaction_id=tx.id,
        issue_type=issue_type,
        field_name=field_name,
        reported_value=reported_value,
        suggested_value=suggested_value,
        note=note,
        status=DataIssueStatus.OPEN,
        source=tx.source,
        merchant_normalized=tx.merchant_normalized,
    )
    session.add(issue)
    session.flush()
    session.refresh(issue, attribute_names=["transaction"])
    return issue


def _normalize_transaction_ids(transaction_ids: list[str]) -> list[str]:
    ids = [tid.strip() for tid in transaction_ids if tid and tid.strip()]
    if not ids:
        raise HTTPException(status_code=400, detail="No transactions selected")
    if len(ids) > 200:
        raise HTTPException(status_code=400, detail="Too many transactions (max 200)")
    return ids


def flag_transactions_bulk(
    session: Session,
    *,
    transaction_ids: list[str],
    issue_type: str,
    field_name: str | None = None,
    suggested_value: str | None = None,
    note: str | None = None,
) -> list[DataIssueFlag]:
    """Flag the same issue on many transactions — each still gets its own live field snapshot."""
    ids = _normalize_transaction_ids(transaction_ids)
    return [
        flag_transaction_issue(
            session,
            tid,
            issue_type=issue_type,
            field_name=field_name,
            suggested_value=suggested_value,
            note=note,
        )
        for tid in ids
    ]


def list_data_issues(
    session: Session,
    *,
    status: str | None = None,
    issue_type: str | None = None,
    source: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    stmt = select(DataIssueFlag).order_by(DataIssueFlag.created_at.desc())
    if status:
        stmt = stmt.where(DataIssueFlag.status == status)
    if issue_type:
        stmt = stmt.where(DataIssueFlag.issue_type == issue_type)
    if source:
        stmt = stmt.where(DataIssueFlag.source == source)

    total = len(session.execute(stmt).unique().scalars().all())
    rows = session.execute(stmt.limit(limit).offset(offset)).unique().scalars().all()
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "items": [serialize_issue(row) for row in rows],
    }


def summarize_data_issues(session: Session, *, status: str | None = "open") -> list[dict[str, Any]]:
    """Group flags by (issue_type, source) so a shared root cause reads as one row."""
    stmt = (
        select(
            DataIssueFlag.issue_type,
            DataIssueFlag.source,
            func.count(DataIssueFlag.id).label("count"),
            func.max(DataIssueFlag.created_at).label("latest"),
        )
        .group_by(DataIssueFlag.issue_type, DataIssueFlag.source)
        .order_by(func.count(DataIssueFlag.id).desc())
    )
    if status:
        stmt = stmt.where(DataIssueFlag.status == status)
    rows = session.execute(stmt).all()
    return [
        {
            "issue_type": row.issue_type,
            "source": row.source,
            "count": row.count,
            "latest": row.latest.isoformat() if row.latest else None,
        }
        for row in rows
    ]


def _normalize_issue_ids(issue_ids: list[str]) -> list[str]:
    ids = [iid.strip() for iid in issue_ids if iid and iid.strip()]
    if not ids:
        raise HTTPException(status_code=400, detail="No issues selected")
    if len(ids) > 500:
        raise HTTPException(status_code=400, detail="Too many issues (max 500)")
    return ids


def _unlink_statement_matches(session: Session, transaction_id: str) -> None:
    """Detach any statement match pointing at an excluded non-transaction or duplicate row."""
    stmt_matches = session.scalars(
        select(StatementTransaction).where(
            StatementTransaction.matched_transaction_id == transaction_id
        )
    ).all()
    for st in stmt_matches:
        st.matched_transaction_id = None
        st.match_status = "UNMATCHED"
        st.match_confidence = None
        st.match_reason = None


def _suggested_amount(raw: str) -> Decimal:
    cleaned = raw.replace(",", "").replace("₹", "")
    cleaned = re.sub(r"(?i)\b(?:inr|rs\.?)\b", "", cleaned).strip()
    try:
        value = Decimal(cleaned)
    except InvalidOperation as exc:
        raise HTTPException(
            status_code=400, detail=f"suggested_value is not a valid amount: {raw!r}"
        ) from exc
    if not value.is_finite() or value <= 0:
        raise HTTPException(status_code=400, detail=f"amount must be positive: {raw!r}")
    return value


def _suggested_date(raw: str, current: datetime) -> datetime:
    text = raw.strip()
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = date_parser.parse(text, dayfirst=True)
        except (ValueError, OverflowError) as exc:
            raise HTTPException(
                status_code=400, detail=f"suggested_value is not a valid date: {raw!r}"
            ) from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=current.tzinfo or UTC)
    if (parsed.hour, parsed.minute, parsed.second) == (0, 0, 0):
        # A bare date keeps the row's original time of day, so ordering within the day
        # does not silently change when only the calendar date was corrected.
        parsed = parsed.replace(hour=current.hour, minute=current.minute, second=current.second)
    return parsed


def _apply_suggested_value(tx: Transaction, issue: DataIssueFlag) -> bool:
    """Write the user's suggested value onto the transaction.

    Only the field-level issue types are applied. `not_a_transaction` and `duplicate`
    carry their own side effects in `resolve_data_issues_bulk`.
    """
    raw = (issue.suggested_value or "").strip()
    if not raw:
        return False

    if issue.issue_type == DataIssueType.WRONG_AMOUNT.value:
        tx.amount = _suggested_amount(raw)
    elif issue.issue_type == DataIssueType.WRONG_DATE.value:
        tx.transaction_date = _suggested_date(raw, tx.transaction_date)
    elif issue.issue_type == DataIssueType.WRONG_MERCHANT.value:
        tx.merchant_raw = raw
        tx.merchant_normalized = normalize_merchant(raw)
    elif issue.issue_type == DataIssueType.WRONG_DIRECTION.value:
        direction = raw.lower()
        if direction not in {"debit", "credit"}:
            raise HTTPException(
                status_code=400, detail=f"direction must be debit or credit: {raw!r}"
            )
        tx.direction = direction
    else:
        return False

    tx.updated_at = utcnow()
    return True


def resolve_data_issues_bulk(
    session: Session,
    *,
    issue_ids: list[str],
    status: str = DataIssueStatus.RESOLVED,
    resolved_note: str | None = None,
) -> list[DataIssueFlag]:
    if status not in VALID_STATUSES:
        raise HTTPException(status_code=400, detail=f"Unknown status: {status}")
    ids = _normalize_issue_ids(issue_ids)

    updated: list[DataIssueFlag] = []
    for iid in ids:
        issue = session.get(DataIssueFlag, iid)
        if issue is None:
            continue

        tx = (
            session.get(Transaction, issue.transaction_id)
            if status == DataIssueStatus.RESOLVED
            else None
        )
        # Apply before touching the flag: an invalid suggestion aborts the request (the
        # route rolls back), rather than leaving a resolved flag over an unfixed row.
        applied = _apply_suggested_value(tx, issue) if tx is not None else False

        issue.status = status
        issue.resolved_at = utcnow() if status != DataIssueStatus.OPEN else None
        if resolved_note is not None:
            issue.resolved_note = resolved_note

        # When resolving, ensure the underlying transaction reflects the confirmed status
        if status == DataIssueStatus.RESOLVED:
            if tx is not None:
                if applied:
                    tx.user_verified = True
                    tx.needs_review = False
                    sync_transaction_postings(session, tx)
                if issue.issue_type == DataIssueType.NOT_A_TRANSACTION.value:
                    tx.category_id = None
                    tx.subcategory_id = None
                    tx.transaction_type = TransactionType.NOT_A_TRANSACTION
                    tx.is_transfer = False
                    tx.is_refund = False
                    tx.excludes_from_spending = True
                    tx.needs_review = False
                    tx.user_verified = True
                    tx.classification_source = "user"
                    extra = dict(tx.extra_json or {})
                    extra["not_a_transaction"] = True
                    tx.extra_json = extra
                    sync_transaction_postings(session, tx)
                    tx.updated_at = utcnow()
                    _unlink_statement_matches(session, tx.id)
                    if tx.source_email_id:
                        email = session.get(Email, tx.source_email_id)
                        if email is not None:
                            email.parse_status = EmailParseStatus.SKIPPED
                            email.parse_error = "Marked by user as not a transaction email"
                            email.updated_at = utcnow()
                elif issue.issue_type == DataIssueType.DUPLICATE.value:
                    tx.is_duplicate = True
                    tx.excludes_from_spending = True
                    tx.needs_review = False
                    tx.user_verified = True
                    tx.updated_at = utcnow()
                    _unlink_statement_matches(session, tx.id)

        updated.append(issue)

    session.flush()
    for issue in updated:
        session.refresh(issue, attribute_names=["transaction"])
    return updated
