import calendar
import uuid
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from mymonee.api.deps import db_session
from mymonee.db.models import (
    Bill,
    RecurringTransaction,
    Subscription,
    Transaction,
    TransactionRecurringLink,
)
from mymonee.services.credit_cards import (
    compute_credit_card_recurring_bills,
    compute_statement_release_schedules,
)


class SubscriptionCreate(BaseModel):
    name: str
    amount: float
    billing_frequency: str = "monthly"
    expected_day: int | None = None
    date_tolerance_days: int | None = 4
    annual_cost: float | None = None
    merchant_id: str | None = None
    category_id: str | None = None
    transaction_id: str | None = None


class BillCreate(BaseModel):
    name: str
    expected_amount: float
    frequency: str = "monthly"
    bill_type: str = "OTHER"
    autopay: bool = False
    expected_day: int | None = None
    date_tolerance_days: int | None = 4
    merchant_id: str | None = None
    category_id: str | None = None
    transaction_id: str | None = None


class RecurringUpdate(BaseModel):
    name: str | None = None
    expected_amount: float | None = None
    frequency: str | None = None
    expected_day: int | None = None
    status: str | None = None


router = APIRouter(prefix="/api/recurring", tags=["recurring"])


def _add_months_clamped(dt: datetime, months: int, preferred_day: int | None = None) -> datetime:
    month_idx = (dt.month - 1) + months
    year = dt.year + month_idx // 12
    month = (month_idx % 12) + 1
    last_day = calendar.monthrange(year, month)[1]
    day = min(preferred_day or dt.day, last_day)
    return datetime(year, month, day, tzinfo=dt.tzinfo or UTC)


def _frequency_step_months(freq: str | None) -> int:
    normalized = (freq or "monthly").strip().lower()
    if normalized == "yearly":
        return 12
    if normalized in ("half_yearly", "semi_annual", "biannual"):
        return 6
    if normalized == "quarterly":
        return 3
    return 1


def _sync_recurring_cycle(
    session: Session,
    rt: RecurringTransaction,
    target_year: int,
    target_month: int,
    *,
    month_candidates: list[Transaction] | None = None,
) -> dict[str, Any]:
    """Resolve payments linked to a RecurringTransaction and compute status for (target_year, target_month)."""
    links = session.scalars(
        select(TransactionRecurringLink).where(
            TransactionRecurringLink.recurring_transaction_id == rt.id
        )
    ).all()
    linked_ids = {link.transaction_id for link in links}
    linked_txs: list[Transaction] = []
    if linked_ids:
        linked_txs = list(
            session.scalars(
                select(Transaction).where(
                    Transaction.id.in_(linked_ids),
                    Transaction.transaction_type.notin_(["not_a_transaction", "declined"]),
                    Transaction.is_duplicate.is_(False),
                )
            ).all()
        )

    expected_amt = float(rt.expected_amount) if rt.expected_amount else 0.0
    hist_merchant_ids = {tx.merchant_entity_id for tx in linked_txs if tx.merchant_entity_id}
    if rt.merchant_id:
        hist_merchant_ids.add(rt.merchant_id)
    # Historical merchant names, excluding broad generic marketplace wrappers unless amount tightly matches
    generic_names = {"amazon pay", "amazon india", "amazon bill pay", "amazon util", "amazon"}
    hist_merchant_norms = {
        tx.merchant_normalized.strip().lower()
        for tx in linked_txs
        if tx.merchant_normalized and tx.merchant_normalized.strip().lower() not in generic_names
    }

    # Auto-link unlinked transactions in target month matching same merchant & expected amount tolerance
    month_start = datetime(target_year, target_month, 1, tzinfo=UTC)
    last_dom = calendar.monthrange(target_year, target_month)[1]
    month_end = datetime(target_year, target_month, last_dom, 23, 59, 59, tzinfo=UTC)
    if month_candidates is None:
        month_candidates = list(
            session.scalars(
                select(Transaction).where(
                    Transaction.direction == "debit",
                    Transaction.transaction_date >= month_start,
                    Transaction.transaction_date <= month_end,
                    Transaction.transaction_type.notin_(["not_a_transaction", "declined"]),
                    Transaction.is_duplicate.is_(False),
                )
            ).all()
        )

    for cand in month_candidates:
        if cand.id in linked_ids:
            continue
        amt = float(cand.amount or 0)
        m_norm = (cand.merchant_normalized or "").strip().lower()
        rt_lower = rt.name.lower()
        same_merchant_id = bool(
            cand.merchant_entity_id and cand.merchant_entity_id in hist_merchant_ids
        )
        same_norm = bool(m_norm and m_norm in hist_merchant_norms)
        hdfc_loan_alias = (
            "home loan" in rt_lower
            and "hdfc" in rt_lower
            and ("ach-dr-hdfc" in m_norm or "hdfc bank ltd" in m_norm)
            and expected_amt > 0
            and amt >= expected_amt * 0.5
        )
        nobroker_alias = (
            "nobroker" in rt_lower
            and ("no broker" in m_norm or "nobroker" in m_norm)
            and expected_amt > 0
            and abs(amt - expected_amt) <= expected_amt * 0.25
        )
        broadband_alias = (
            "act" in rt_lower
            and ("broadband" in rt_lower or "act" in rt_lower)
            and (
                "act " in m_norm
                or "actcorp" in (cand.description or "").lower()
                or (
                    m_norm in {"amazon util", "amazon bill pay"}
                    and expected_amt > 0
                    and abs(amt - expected_amt) / expected_amt <= 0.05
                )
            )
        )
        if not (
            same_merchant_id or same_norm or hdfc_loan_alias or nobroker_alias or broadband_alias
        ):
            continue
        if (
            expected_amt > 0
            and not (hdfc_loan_alias or broadband_alias)
            and not (
                (same_norm or same_merchant_id or nobroker_alias)
                and abs(amt - expected_amt) <= max(500.0, expected_amt * 0.25)
            )
        ):
            continue

        link = TransactionRecurringLink(
            id=str(uuid.uuid4()),
            transaction_id=cand.id,
            recurring_transaction_id=rt.id,
            match_type="auto",
        )
        session.add(link)
        linked_ids.add(cand.id)
        linked_txs.append(cand)

    linked_txs.sort(key=lambda t: t.transaction_date, reverse=True)
    in_month = [
        tx
        for tx in linked_txs
        if tx.transaction_date.year == target_year and tx.transaction_date.month == target_month
    ]
    latest_tx = linked_txs[0] if linked_txs else None
    preferred_day = rt.expected_day or (latest_tx.transaction_date.day if latest_tx else None)

    if rt.expected_day is None and preferred_day is not None:
        rt.expected_day = preferred_day

    paid_in_period = len(in_month) > 0
    paid_date = max(tx.transaction_date for tx in in_month) if in_month else None
    paid_amount = float(sum(float(tx.amount or 0) for tx in in_month)) if in_month else None

    freq = (rt.frequency or "monthly").lower()
    step_months = _frequency_step_months(freq)

    if paid_in_period and paid_date is not None:
        next_due = _add_months_clamped(paid_date, step_months, preferred_day)
        if rt.next_expected_date is None or rt.next_expected_date.replace(
            tzinfo=UTC
        ) <= paid_date.replace(tzinfo=UTC):
            rt.next_expected_date = next_due
    elif rt.next_expected_date is None and preferred_day is not None:
        last_dom = calendar.monthrange(target_year, target_month)[1]
        rt.next_expected_date = datetime(
            target_year, target_month, min(preferred_day, last_dom), tzinfo=UTC
        )

    effective_due: datetime | None = rt.next_expected_date
    if not paid_in_period and preferred_day is not None and freq == "monthly":
        last_dom = calendar.monthrange(target_year, target_month)[1]
        effective_due = datetime(
            target_year, target_month, min(preferred_day, last_dom), tzinfo=UTC
        )
    elif not paid_in_period and step_months > 1 and rt.next_expected_date is not None:
        target_ym = target_year * 12 + (target_month - 1)
        base_ym = rt.next_expected_date.year * 12 + (rt.next_expected_date.month - 1)
        diff_months = target_ym - base_ym
        if diff_months > 0 and diff_months % step_months == 0:
            effective_due = _add_months_clamped(rt.next_expected_date, diff_months, preferred_day)

    return {
        "expected_day": preferred_day,
        "paid_in_period": paid_in_period,
        "paid_date": paid_date.isoformat() if paid_date else None,
        "paid_amount": paid_amount,
        "last_paid_date": latest_tx.transaction_date.isoformat() if latest_tx else None,
        "effective_due": effective_due.isoformat() if effective_due else None,
    }


@router.get("")
def list_recurring(
    session: Annotated[Session, Depends(db_session)],
    year: int | None = Query(default=None, ge=2000, le=2100),
    month: int | None = Query(default=None, ge=1, le=12),
    include_credit_cards: bool = Query(default=True),
    include_statement_releases: bool = Query(default=True),
) -> dict[str, Any]:
    now = datetime.now(UTC)
    target_year = year or now.year
    target_month = month or now.month

    subscriptions = session.execute(
        select(Subscription, RecurringTransaction).join(
            RecurringTransaction, Subscription.recurring_transaction_id == RecurringTransaction.id
        )
    ).all()

    bills = session.execute(
        select(Bill, RecurringTransaction).join(
            RecurringTransaction, Bill.recurring_transaction_id == RecurringTransaction.id
        )
    ).all()

    month_start = datetime(target_year, target_month, 1, tzinfo=UTC)
    last_dom = calendar.monthrange(target_year, target_month)[1]
    month_end = datetime(target_year, target_month, last_dom, 23, 59, 59, tzinfo=UTC)
    month_candidates = list(
        session.scalars(
            select(Transaction).where(
                Transaction.direction == "debit",
                Transaction.transaction_date >= month_start,
                Transaction.transaction_date <= month_end,
                Transaction.transaction_type.notin_(["not_a_transaction", "declined"]),
                Transaction.is_duplicate.is_(False),
            )
        ).all()
    )

    cycle_cache: dict[str, dict[str, Any]] = {}
    for _, rt in [*subscriptions, *bills]:
        if rt.id not in cycle_cache:
            cycle_cache[rt.id] = _sync_recurring_cycle(
                session,
                rt,
                target_year,
                target_month,
                month_candidates=month_candidates,
            )
    session.commit()

    sub_items = []
    for s, rt in subscriptions:
        amount = float(s.amount) if s.amount else 0.0
        freq = rt.frequency if rt.frequency else "monthly"
        step = _frequency_step_months(freq)
        annual = float(s.annual_cost) if s.annual_cost else amount * (12 / step)
        meta = cycle_cache[rt.id]
        sub_items.append(
            {
                "id": s.id,
                "name": s.name,
                "amount": amount,
                "billing_frequency": freq,
                "next_billing_date": meta["effective_due"]
                or (rt.next_expected_date.isoformat() if rt.next_expected_date else None),
                "status": s.status,
                "annual_cost": annual,
                "recurring_transaction_id": rt.id,
                "expected_day": meta["expected_day"],
                "paid_in_period": meta["paid_in_period"],
                "paid_date": meta["paid_date"],
                "paid_amount": meta["paid_amount"],
                "last_paid_date": meta["last_paid_date"],
            }
        )

    bill_items = []
    for b, rt in bills:
        meta = cycle_cache[rt.id]
        bill_items.append(
            {
                "id": b.id,
                "name": b.name,
                "expected_amount": float(rt.expected_amount) if rt.expected_amount else 0.0,
                "due_date": meta["effective_due"]
                or (rt.next_expected_date.isoformat() if rt.next_expected_date else None),
                "frequency": rt.frequency if rt.frequency else "monthly",
                "status": b.status,
                "recurring_transaction_id": rt.id,
                "expected_day": meta["expected_day"],
                "paid_in_period": meta["paid_in_period"],
                "paid_date": meta["paid_date"],
                "paid_amount": meta["paid_amount"],
                "last_paid_date": meta["last_paid_date"],
            }
        )

    if include_credit_cards:
        existing_bill_names = {b.name for b, _ in bills}
        cc_bill_items = compute_credit_card_recurring_bills(
            session,
            target_year,
            target_month,
            existing_bill_names=existing_bill_names,
        )
        bill_items.extend(cc_bill_items)
    bill_items.sort(key=lambda b: (b.get("due_date") or "9999-12-31", b["name"].lower()))

    statement_releases = (
        compute_statement_release_schedules(session, target_year, target_month)
        if include_statement_releases
        else []
    )

    return {
        "subscriptions": sub_items,
        "bills": bill_items,
        "statement_releases": statement_releases,
        "detected": [],
    }


@router.get("/credit-cards")
def list_recurring_credit_card_bills(
    session: Annotated[Session, Depends(db_session)],
    year: int | None = Query(default=None, ge=2000, le=2100),
    month: int | None = Query(default=None, ge=1, le=12),
) -> dict[str, Any]:
    """Return live credit-card running-tally bills separately for progressive loading."""
    now = datetime.now(UTC)
    target_year = year or now.year
    target_month = month or now.month
    existing_bill_names = set(session.scalars(select(Bill.name)).all())
    cc_bill_items = compute_credit_card_recurring_bills(
        session,
        target_year,
        target_month,
        existing_bill_names=existing_bill_names,
    )
    return {"credit_card_bills": cc_bill_items}


@router.get("/{id}")
def get_recurring(id: str, session: Annotated[Session, Depends(db_session)]):
    rt = session.get(RecurringTransaction, id)
    if not rt:
        raise HTTPException(status_code=404, detail="Recurring transaction not found")
    sub = session.scalars(
        select(Subscription).where(Subscription.recurring_transaction_id == id)
    ).first()
    bill = session.scalars(select(Bill).where(Bill.recurring_transaction_id == id)).first()

    return {
        "id": rt.id,
        "name": rt.name,
        "expected_amount": float(rt.expected_amount) if rt.expected_amount else None,
        "frequency": rt.frequency,
        "status": rt.status,
        "type": "subscription" if sub else "bill" if bill else "unknown",
        "subscription": sub,
        "bill": bill,
    }


@router.post("/detect")
def detect_recurring():
    return {"detected": []}


@router.post("/subscriptions")
def create_subscription(body: SubscriptionCreate, session: Annotated[Session, Depends(db_session)]):
    m_id = body.merchant_id.strip() if body.merchant_id and body.merchant_id.strip() else None
    c_id = body.category_id.strip() if body.category_id and body.category_id.strip() else None

    rt = RecurringTransaction(
        id=str(uuid.uuid4()),
        name=body.name,
        expected_amount=body.amount,
        frequency=body.billing_frequency,
        expected_day=body.expected_day,
        date_tolerance_days=body.date_tolerance_days,
        merchant_id=m_id,
        category_id=c_id,
        status="active",
    )
    session.add(rt)
    session.flush()

    sub = Subscription(
        id=str(uuid.uuid4()),
        recurring_transaction_id=rt.id,
        name=body.name,
        amount=body.amount,
        annual_cost=body.annual_cost,
        status="active",
    )
    session.add(sub)

    if body.transaction_id:
        tx = session.get(Transaction, body.transaction_id)
        if tx:
            link = TransactionRecurringLink(
                id=str(uuid.uuid4()),
                transaction_id=body.transaction_id,
                recurring_transaction_id=rt.id,
                match_type="manual",
            )
            session.add(link)

    session.commit()
    return {"id": rt.id, "subscription_id": sub.id}


@router.post("/bills")
def create_bill(body: BillCreate, session: Annotated[Session, Depends(db_session)]):
    m_id = body.merchant_id.strip() if body.merchant_id and body.merchant_id.strip() else None
    c_id = body.category_id.strip() if body.category_id and body.category_id.strip() else None

    rt = RecurringTransaction(
        id=str(uuid.uuid4()),
        name=body.name,
        expected_amount=body.expected_amount,
        frequency=body.frequency,
        expected_day=body.expected_day,
        date_tolerance_days=body.date_tolerance_days,
        merchant_id=m_id,
        category_id=c_id,
        status="active",
    )
    session.add(rt)
    session.flush()

    bill = Bill(
        id=str(uuid.uuid4()),
        recurring_transaction_id=rt.id,
        name=body.name,
        bill_type=body.bill_type,
        autopay=body.autopay,
        status="active",
    )
    session.add(bill)

    if body.transaction_id:
        tx = session.get(Transaction, body.transaction_id)
        if tx:
            link = TransactionRecurringLink(
                id=str(uuid.uuid4()),
                transaction_id=body.transaction_id,
                recurring_transaction_id=rt.id,
                match_type="manual",
            )
            session.add(link)

    session.commit()
    return {"id": rt.id, "bill_id": bill.id}


@router.post("/{id}/confirm")
def confirm_recurring(id: str, session: Annotated[Session, Depends(db_session)]):
    rt = session.get(RecurringTransaction, id)
    if not rt:
        raise HTTPException(status_code=404)
    rt.status = "active"
    sub = session.scalars(
        select(Subscription).where(Subscription.recurring_transaction_id == id)
    ).first()
    if sub:
        sub.status = "active"
    bill = session.scalars(select(Bill).where(Bill.recurring_transaction_id == id)).first()
    if bill:
        bill.status = "active"
    session.commit()
    return {"status": "ok"}


@router.post("/{id}/ignore")
def ignore_recurring(id: str, session: Annotated[Session, Depends(db_session)]):
    rt = session.get(RecurringTransaction, id)
    if not rt:
        raise HTTPException(status_code=404)
    rt.status = "ignored"
    sub = session.scalars(
        select(Subscription).where(Subscription.recurring_transaction_id == id)
    ).first()
    if sub:
        sub.status = "ignored"
    bill = session.scalars(select(Bill).where(Bill.recurring_transaction_id == id)).first()
    if bill:
        bill.status = "ignored"
    session.commit()
    return {"status": "ok"}


@router.patch("/{id}")
def update_recurring(
    id: str, body: RecurringUpdate, session: Annotated[Session, Depends(db_session)]
):
    rt = session.get(RecurringTransaction, id)
    if not rt:
        raise HTTPException(status_code=404)
    if body.name is not None:
        rt.name = body.name
    if body.expected_amount is not None:
        rt.expected_amount = body.expected_amount
    if body.frequency is not None:
        rt.frequency = body.frequency
    if body.expected_day is not None:
        rt.expected_day = body.expected_day
    if body.status is not None:
        rt.status = body.status
    session.commit()
    return {"status": "ok"}


@router.delete("/{id}")
def delete_recurring(id: str, session: Annotated[Session, Depends(db_session)]):
    rt = session.get(RecurringTransaction, id)
    if not rt:
        raise HTTPException(status_code=404)
    session.execute(
        TransactionRecurringLink.__table__.delete().where(
            TransactionRecurringLink.recurring_transaction_id == id
        )
    )
    session.execute(
        Subscription.__table__.delete().where(Subscription.recurring_transaction_id == id)
    )
    session.execute(Bill.__table__.delete().where(Bill.recurring_transaction_id == id))
    session.delete(rt)
    session.commit()
    return {"status": "ok"}


@router.get("/{id}/transactions")
def get_recurring_transactions(id: str, session: Annotated[Session, Depends(db_session)]):
    links = session.scalars(
        select(TransactionRecurringLink).where(
            TransactionRecurringLink.recurring_transaction_id == id
        )
    ).all()
    tx_ids = [l.transaction_id for l in links]
    if not tx_ids:
        return {"items": []}
    transactions = session.scalars(select(Transaction).where(Transaction.id.in_(tx_ids))).all()
    return {"items": transactions}
