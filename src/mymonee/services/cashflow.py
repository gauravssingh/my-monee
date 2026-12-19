"""Cashflow runway, staggered credit-card alignment, and operating-vs-savings reserve analytics."""

from __future__ import annotations

import calendar
import re
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from statistics import median
from typing import Any, Literal

from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from mymonee.db.models import (
    Account,
    Bill,
    Email,
    Posting,
    RecurringTransaction,
    Subscription,
    Transaction,
    TransactionRecurringLink,
)
from mymonee.services.credit_cards import (
    compute_credit_card_cycle_metrics,
    compute_statement_release_schedules,
    reconcile_credit_card_payments,
)
from mymonee.services.dashboard import (
    IST,
    _as_float,
    _shift_month,
    income_for_pay_period,
    salary_pay_period,
)
from mymonee.services.ledger import calculate_ledger_balances

BANK_LIKE_TYPES = {"bank", "checking", "savings"}
_CHEQUE_DEPOSIT_RE = re.compile(r"deposited\s+in\s+a/?c", re.IGNORECASE)


def resolve_account_cash_role(account: Account) -> Literal["operating", "savings"] | None:
    """Resolve an active asset account's cashflow role ('operating', 'savings', or None if non-bank/excluded)."""
    if not account.is_asset or account.is_liability or (account.status or "active") == "closed":
        return None
    explicit = (account.cash_role or "").strip().lower()
    if explicit in ("operating", "savings"):
        return explicit  # type: ignore[return-value]
    atype = (account.account_type or "").strip().lower()
    if atype == "savings":
        return "savings"
    if atype in ("bank", "checking"):
        return "operating"
    return None


def _as_ist(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=IST)
    return dt.astimezone(IST)


def _last_weekday_of_month(year: int, month: int) -> datetime:
    last_dom = calendar.monthrange(year, month)[1]
    dt = datetime(year, month, last_dom, 23, 59, 59, tzinfo=IST)
    while dt.weekday() >= 5:  # Sat=5, Sun=6 -> step back to Friday
        dt -= timedelta(days=1)
    return dt


def _clamped_ist_date(year: int, month: int, day: int, *, end_of_day: bool = False) -> datetime:
    last_dom = calendar.monthrange(year, month)[1]
    c_day = max(1, min(day, last_dom))
    if end_of_day:
        return datetime(year, month, c_day, 23, 59, 59, tzinfo=IST)
    return datetime(year, month, c_day, 0, 0, 0, tzinfo=IST)


def _resolve_salary_window(
    session: Session,
    year: int,
    month: int,
    as_of: datetime,
) -> dict[str, Any]:
    """Infer current pay-period start/reset boundaries and expected next salary."""
    lookback_start = _as_ist(as_of) - timedelta(days=460)
    all_income = list(
        session.scalars(
            select(Transaction)
            .options(joinedload(Transaction.subcategory))
            .where(
                Transaction.is_duplicate.is_(False),
                Transaction.transaction_type == "income",
                Transaction.transaction_date >= lookback_start,
            )
            .order_by(Transaction.transaction_date.asc())
        ).all()
    )

    salary_txs = [t for t in all_income if t.subcategory and t.subcategory.slug == "salary"]
    if not salary_txs:
        salary_txs = all_income

    by_period: dict[tuple[int, int], list[Transaction]] = {}
    for tx in salary_txs:
        if tx.transaction_date is None:
            continue
        py, pm = salary_pay_period(tx.transaction_date)
        by_period.setdefault((py, pm), []).append(tx)

    curr_txs = by_period.get((year, month), [])
    next_y, next_m = _shift_month(year, month, 1)
    next_txs = by_period.get((next_y, next_m), [])

    recent_amounts = [
        sum(float(t.amount or 0) for t in by_period[k])
        for k in sorted(by_period.keys())[-6:]
        if sum(float(t.amount or 0) for t in by_period[k]) > 0
    ]
    med_salary = float(median(recent_amounts)) if recent_amounts else 0.0
    last_salary = recent_amounts[-1] if recent_amounts else 0.0

    current_period_salary = (
        sum(float(t.amount or 0) for t in curr_txs)
        if curr_txs
        else income_for_pay_period(session, year, month)
    )
    if curr_txs:
        cycle_start = min(_as_ist(t.transaction_date) for t in curr_txs)
        inflow_date = cycle_start
    else:
        prev_y, prev_m = _shift_month(year, month, -1)
        # Estimate typical inflow from past salary day patterns
        inflow_days = [_as_ist(t.transaction_date).day for t in salary_txs[-6:]]
        if inflow_days and median(inflow_days) >= 27:
            inflow_date = _last_weekday_of_month(prev_y, prev_m).replace(hour=0, minute=0, second=0)
        else:
            est_day = round(median(inflow_days)) if inflow_days else 1
            inflow_date = _clamped_ist_date(year, month, est_day)
        cycle_start = datetime(year, month, 1, 0, 0, 0, tzinfo=IST)

    # Next salary reset date & expected amount
    if next_txs:
        next_salary_date = min(_as_ist(t.transaction_date) for t in next_txs)
        expected_next_salary = sum(float(t.amount or 0) for t in next_txs)
    else:
        sal_days = [_as_ist(t.transaction_date).day for t in salary_txs[-6:]]
        if not sal_days or median(sal_days) >= 27:
            next_salary_date = _last_weekday_of_month(year, month)
        elif median(sal_days) <= 5:
            next_salary_date = _clamped_ist_date(next_y, next_m, round(median(sal_days)))
        else:
            next_salary_date = _clamped_ist_date(year, month, round(median(sal_days)))

        if last_salary > 0 and med_salary > 0:
            ratio = abs(last_salary - med_salary) / med_salary
            expected_next_salary = last_salary if ratio <= 0.15 else med_salary
        else:
            expected_next_salary = current_period_salary or med_salary

    return {
        "cycle_start": cycle_start,
        "inflow_date": inflow_date,
        "next_salary_date": next_salary_date,
        "current_period_salary": current_period_salary,
        "expected_next_salary": expected_next_salary,
        "median_salary": med_salary,
    }


def _collect_readonly_recurring_status(
    session: Session,
    year: int,
    month: int,
    next_salary_date: datetime,
    accounts_by_id: dict[str, Account],
) -> tuple[list[dict[str, Any]], float]:
    """Inspect active non-CC subscriptions and bills without mutating the database."""
    subs = session.execute(
        select(Subscription, RecurringTransaction).join(
            RecurringTransaction, Subscription.recurring_transaction_id == RecurringTransaction.id
        )
    ).all()
    bills = session.execute(
        select(Bill, RecurringTransaction).join(
            RecurringTransaction, Bill.recurring_transaction_id == RecurringTransaction.id
        )
    ).all()

    month_start = datetime(year, month, 1, 0, 0, 0, tzinfo=IST)
    last_dom = calendar.monthrange(year, month)[1]
    month_end = datetime(year, month, last_dom, 23, 59, 59, tzinfo=IST)

    entries: list[tuple[RecurringTransaction, float, str]] = []
    for s, rt in subs:
        if (s.status or "active").lower() in ("cancelled", "paused", "ignored"):
            continue
        amt = _as_float(s.amount or rt.expected_amount)
        entries.append((rt, amt, "subscription"))

    for b, rt in bills:
        if (b.status or "active").lower() in ("cancelled", "paused", "ignored"):
            continue
        if (b.bill_type or "").upper() == "CREDIT_CARD":
            continue
        amt = _as_float(rt.expected_amount or b.next_expected_amount or b.average_amount)
        entries.append((rt, amt, "bill"))

    # Batch fetch links + transactions for all active recurring items
    rt_ids = [rt.id for rt, _, _ in entries]
    links_by_rt: dict[str, list[str]] = {}
    all_linked_tx_ids: set[str] = set()
    if rt_ids:
        for link in session.scalars(
            select(TransactionRecurringLink).where(
                TransactionRecurringLink.recurring_transaction_id.in_(rt_ids)
            )
        ).all():
            links_by_rt.setdefault(link.recurring_transaction_id, []).append(link.transaction_id)
            all_linked_tx_ids.add(link.transaction_id)

    tx_by_id: dict[str, Transaction] = {}
    if all_linked_tx_ids:
        for tx in session.scalars(
            select(Transaction).where(
                Transaction.id.in_(all_linked_tx_ids),
                Transaction.is_duplicate.is_(False),
                Transaction.transaction_type.notin_(["not_a_transaction", "declined"]),
            )
        ).all():
            tx_by_id[tx.id] = tx

    # Fetch month debits once (read-only fallback for recurring bills not yet auto-linked in target month)
    month_debits = list(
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
    generic_names = {"amazon pay", "amazon india", "amazon bill pay", "amazon util", "amazon"}

    # Map transactions -> account_id via Posting
    tx_ev_ids = {
        t.financial_event_id for t in [*tx_by_id.values(), *month_debits] if t.financial_event_id
    }
    ev_acc_map: dict[str, str] = {}
    if tx_ev_ids:
        for ev_id, acc_id in session.execute(
            select(Posting.event_id, Posting.account_id).where(
                Posting.event_id.in_(tx_ev_ids), Posting.account_id.is_not(None)
            )
        ).all():
            ev_acc_map[ev_id] = acc_id

    upcoming_fixed: list[dict[str, Any]] = []
    monthly_baseline = 0.0

    for rt, amt, kind in entries:
        freq = (rt.frequency or "monthly").lower()
        if freq == "monthly":
            monthly_baseline += amt
        elif freq == "quarterly":
            monthly_baseline += amt / 3.0
        elif freq in ("half_yearly", "semi_annual", "biannual"):
            monthly_baseline += amt / 6.0
        elif freq == "yearly":
            monthly_baseline += amt / 12.0

        linked = [tx_by_id[tid] for tid in links_by_rt.get(rt.id, []) if tid in tx_by_id]
        linked.sort(key=lambda t: t.transaction_date, reverse=True)
        in_period = [t for t in linked if month_start <= _as_ist(t.transaction_date) <= month_end]

        if not in_period:
            hist_mids = {t.merchant_entity_id for t in linked if t.merchant_entity_id}
            if rt.merchant_id:
                hist_mids.add(rt.merchant_id)
            hist_norms = {
                t.merchant_normalized.strip().lower()
                for t in linked
                if t.merchant_normalized
                and t.merchant_normalized.strip().lower() not in generic_names
            }
            for cand in month_debits:
                c_amt = float(cand.amount or 0)
                m_norm = (cand.merchant_normalized or "").strip().lower()
                same_id = bool(cand.merchant_entity_id and cand.merchant_entity_id in hist_mids)
                same_norm = bool(m_norm and m_norm in hist_norms)
                if (same_id or same_norm) and (
                    amt <= 0 or abs(c_amt - amt) <= max(500.0, amt * 0.25)
                ):
                    in_period.append(cand)

        paid_in_period = len(in_period) > 0

        exp_day = rt.expected_day
        if exp_day is None and linked:
            exp_day = _as_ist(linked[0].transaction_date).day

        # Check if due in target month
        if freq != "monthly":
            if rt.next_expected_date is None:
                continue
            nxt = _as_ist(rt.next_expected_date)
            step = (
                12
                if freq == "yearly"
                else (6 if freq in ("half_yearly", "semi_annual", "biannual") else 3)
            )
            diff_months = (year * 12 + month) - (nxt.year * 12 + nxt.month)
            if diff_months < 0 or diff_months % step != 0:
                continue
            if diff_months:
                target_y, target_m = _shift_month(nxt.year, nxt.month, diff_months)
                due_dt = _clamped_ist_date(target_y, target_m, exp_day or nxt.day)
            else:
                due_dt = nxt
        elif exp_day is not None:
            due_dt = _clamped_ist_date(year, month, exp_day)
        elif rt.next_expected_date is not None:
            due_dt = _as_ist(rt.next_expected_date)
        else:
            due_dt = month_end

        if paid_in_period:
            continue
        if due_dt > next_salary_date and due_dt.date() > next_salary_date.date():
            continue

        last_acc_name: str | None = None
        last_paid_via_cc = False
        if linked and linked[0].financial_event_id:
            acc_id = ev_acc_map.get(linked[0].financial_event_id)
            if acc_id and acc_id in accounts_by_id:
                last_acc = accounts_by_id[acc_id]
                last_acc_name = last_acc.name
                last_paid_via_cc = bool(last_acc.is_liability)

        upcoming_fixed.append(
            {
                "id": rt.id,
                "name": rt.name,
                "kind": kind,
                "amount": amt,
                "expected_day": due_dt.day,
                "due_date": due_dt.isoformat(),
                "paid_via_cc": last_paid_via_cc,
                "via_account_name": last_acc_name,
            }
        )

    upcoming_fixed.sort(key=lambda x: (x["expected_day"] or 99, x["name"].lower()))
    return upcoming_fixed, monthly_baseline


def _detect_cheque_audit_notes(
    session: Session,
    operating_ids: list[str],
    as_of: datetime,
) -> list[dict[str, Any]]:
    """Detect recent bank debits whose email text indicates an inward clearing cheque deposit."""
    if not operating_ids:
        return []
    lookback = as_of - timedelta(days=120)
    rows = session.execute(
        select(Transaction, Email)
        .join(Posting, Posting.event_id == Transaction.financial_event_id)
        .join(Email, Email.id == Transaction.source_email_id)
        .where(
            Posting.account_id.in_(operating_ids),
            Transaction.direction == "debit",
            Transaction.is_duplicate.is_(False),
            Transaction.transaction_type.notin_(["not_a_transaction", "declined"]),
            Transaction.transaction_date >= lookback,
            Email.subject.ilike("%clearing cheque%"),
        )
        .order_by(Transaction.transaction_date.desc())
    ).all()

    notes: list[dict[str, Any]] = []
    for tx, em in rows:
        body = f"{em.subject or ''} {em.snippet or ''} {tx.description or ''}"
        if _CHEQUE_DEPOSIT_RE.search(body):
            amt = _as_float(tx.amount)
            notes.append(
                {
                    "id": f"cheque-dir-{tx.id}",
                    "transaction_id": tx.id,
                    "date": _as_ist(tx.transaction_date).date().isoformat(),
                    "amount": amt,
                    "balance_impact": amt * 2.0,
                    "title": "Suspected inward clearing cheque recorded as debit",
                    "detail": (
                        f"{_as_ist(tx.transaction_date).strftime('%d %b')}: "
                        f"cheque deposit of ₹{amt:,.0f} recorded as debit (adds +₹{amt * 2:,.0f} to operating balance if reversed)."
                    ),
                }
            )
    return notes


def compute_cashflow_runway(
    session: Session,
    *,
    year: int | None = None,
    month: int | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Compute operating cash runway until next salary, separating untouched savings reserve and aligning staggered CC cycles."""
    now_ist = _as_ist(now) if now is not None else datetime.now(IST)
    target_year = int(year or now_ist.year)
    target_month = int(month or now_ist.month)
    is_current_month = target_year == now_ist.year and target_month == now_ist.month
    last_dom = calendar.monthrange(target_year, target_month)[1]

    if is_current_month:
        effective_as_of = now_ist
    elif (target_year, target_month) > (now_ist.year, now_ist.month):
        effective_as_of = datetime(target_year, target_month, 1, 0, 0, 0, tzinfo=IST)
    else:
        effective_as_of = datetime(target_year, target_month, last_dom, 23, 59, 59, tzinfo=IST)

    # 1. Salary cycle timeline
    sal = _resolve_salary_window(session, target_year, target_month, effective_as_of)
    cycle_start: datetime = sal["cycle_start"]
    next_salary_date: datetime = sal["next_salary_date"]
    days_left = max(0, (next_salary_date.date() - effective_as_of.date()).days)
    next_y, next_m = _shift_month(target_year, target_month, 1)
    days_next_month = calendar.monthrange(next_y, next_m)[1]

    # 2. Precompute CC reconciliation & cycle metrics once, then compute ledger balances
    recon = reconcile_credit_card_payments(session, apply_classification=False)
    as_of_utc = effective_as_of.astimezone(UTC)
    metrics_by_card = compute_credit_card_cycle_metrics(session, as_of=as_of_utc, recon=recon)
    ledger = calculate_ledger_balances(
        session,
        recon=recon,
        cycle_metrics=metrics_by_card if is_current_month else None,
    )
    accounts_by_id = {a.id: a for a in session.scalars(select(Account)).all()}
    proj_by_id = {p.account_id: p for p in ledger.accounts}

    operating_accounts: list[dict[str, Any]] = []
    savings_accounts: list[dict[str, Any]] = []
    other_asset_accounts: list[dict[str, Any]] = []

    for proj in ledger.accounts:
        acc = accounts_by_id.get(proj.account_id)
        if not acc or proj.is_liability or not proj.is_asset or proj.status == "closed":
            continue
        role = resolve_account_cash_role(acc)
        bal = float(proj.current_balance)
        item = {
            "id": acc.id,
            "name": acc.name,
            "account_type": acc.account_type,
            "balance": bal,
            "currency": acc.currency,
            "account_number_masked": acc.account_number_masked,
            "cash_role": acc.cash_role,
            "resolved_cash_role": role,
        }
        if role == "operating":
            operating_accounts.append(item)
        elif role == "savings":
            savings_accounts.append(item)
        else:
            other_asset_accounts.append(item)

    operating_cash = sum(a["balance"] for a in operating_accounts)
    savings_reserve = sum(a["balance"] for a in savings_accounts)
    operating_ids = [a["id"] for a in operating_accounts]

    # 3. Operating cash already paid inside [cycle_start, min(effective_as_of, next_salary_date)]
    paid_in_cycle = 0.0
    if operating_ids:
        paid_end = min(effective_as_of, next_salary_date)
        paid_rows = session.execute(
            select(Posting.amount)
            .join(Transaction, Transaction.financial_event_id == Posting.event_id)
            .where(
                Posting.account_id.in_(operating_ids),
                Posting.direction == "debit",
                Transaction.direction == "debit",
                Transaction.is_duplicate.is_(False),
                Transaction.transaction_type.notin_(["not_a_transaction", "declined"]),
                Transaction.transaction_date >= cycle_start,
                Transaction.transaction_date <= paid_end,
            )
        ).all()
        paid_in_cycle = sum(float(amt or 0) for (amt,) in paid_rows)

    # 4. Fixed recurring bills due before next salary (read-only)
    upcoming_fixed, next_month_fixed_baseline = _collect_readonly_recurring_status(
        session,
        target_year,
        target_month,
        next_salary_date,
        accounts_by_id,
    )
    remaining_fixed_due = sum(float(b["amount"]) for b in upcoming_fixed if not b["paid_via_cc"])

    # 5. Credit Card alignment & cash-hit timing (reusing recon & metrics_by_card)
    schedules = {
        s["account_id"]: s
        for s in compute_statement_release_schedules(session, target_year, target_month)
    }

    card_routes: list[dict[str, Any]] = []
    for acc_id, info in metrics_by_card.items():
        acc: Account = info["account"]
        proj = proj_by_id.get(acc_id)
        current_bal = float(proj.current_balance) if proj else 0.0
        cycle_spend = float(info["cycle_spend"])
        due_recs = info["due_recs"]
        eff_start_day: int | None = info["effective_start_day"]
        eff_end_day: int | None = info["effective_end_day"]
        eff_release_day: int | None = info["effective_release_day"]
        eff_due_day: int | None = info["effective_due_day"]
        stmt_count = len(due_recs)

        # Skip completely idle cards with 0 balance, 0 cycle spend, and 0 statements
        if (
            current_bal <= 0
            and cycle_spend <= 0
            and stmt_count == 0
            and not info["cycle_configured"]
        ):
            continue

        # Compute observed median lag (payment_date - statement_date) in days from historical statements
        pay_lags: list[int] = []
        for r in due_recs[:8]:
            if r.all_matched_payments and r.payment_status == "PAID":
                pdt = max(_as_ist(p.transaction_date) for p in r.all_matched_payments)
                sdt = _as_ist(r.statement_date)
                lag = (pdt.date() - sdt.date()).days
                if 0 <= lag <= 45:
                    pay_lags.append(lag)
        observed_lag_days: int | None = round(median(pay_lags)) if pay_lags else None

        # Check unpaid already-billed statement due
        unpaid_stmt_due = 0.0
        unpaid_stmt_due_date: datetime | None = None
        for r in due_recs:
            if r.payment_status in ("UNPAID", "PARTIAL") and r.due_amount > 0:
                rem = float(max(Decimal(0), r.due_amount - r.paid_amount - r.in_cycle_credits))
                if rem > 0:
                    unpaid_stmt_due += rem
                    if r.payment_due_date:
                        unpaid_stmt_due_date = _as_ist(r.payment_due_date)

        # Statement EMIs provide a deterministic baseline for the next cycle when
        # no exact unpaid statement amount already covers those installments.
        projected_emi_due = 0.0
        if unpaid_stmt_due <= 0 and (target_year, target_month) >= (now_ist.year, now_ist.month):
            projected_emi_due = float(info.get("projected_emi_amount", Decimal(0)))

        # Unbilled fuel surcharge / rebate projection applies to accruing post-statement spend.
        projected_fuel_surcharge = 0.0
        projected_fuel_rebate = 0.0
        projected_fuel_net = 0.0
        projected_fuel_tx_count = 0
        if (target_year, target_month) >= (now_ist.year, now_ist.month):
            projected_fuel_surcharge = float(info.get("projected_fuel_surcharge", Decimal(0)))
            projected_fuel_rebate = float(info.get("projected_fuel_rebate", Decimal(0)))
            projected_fuel_net = float(info.get("projected_fuel_net_adjustment", Decimal(0)))
            projected_fuel_tx_count = int(info.get("projected_fuel_tx_count", 0))

        sched = schedules.get(acc_id)
        cycle_known = (
            eff_end_day is not None
            and eff_release_day is not None
            and (stmt_count > 0 or acc.statement_release_day is not None)
        )

        # Next statement close date in or after target month
        next_release_date: datetime | None = None
        if sched and sched.get("expected_date"):
            rel_dt = _as_ist(datetime.fromisoformat(sched["expected_date"]))
            if rel_dt.date() >= effective_as_of.date() or not sched.get("released_in_period"):
                next_release_date = rel_dt
            else:
                next_release_date = _clamped_ist_date(next_y, next_m, eff_release_day or rel_dt.day)

        # Formal contractual due date for next closing statement
        formal_due_date: datetime | None = None
        if next_release_date is not None and eff_due_day is not None:
            if eff_due_day >= next_release_date.day:
                formal_due_date = _clamped_ist_date(
                    next_release_date.year, next_release_date.month, eff_due_day
                )
            else:
                dy, dm = _shift_month(next_release_date.year, next_release_date.month, 1)
                formal_due_date = _clamped_ist_date(dy, dm, eff_due_day)

        # Observed habit payment date
        habit_pay_date: datetime | None = None
        if next_release_date is not None:
            if observed_lag_days is not None:
                habit_pay_date = next_release_date + timedelta(days=observed_lag_days)
            elif formal_due_date is not None:
                habit_pay_date = formal_due_date

        # Default timing classification relative to next_salary_date
        if not cycle_known and unpaid_stmt_due <= 0:
            default_hits_pre_salary = False
            timing_uncertain = True
        elif unpaid_stmt_due > 0:
            due_ref = unpaid_stmt_due_date or effective_as_of
            default_hits_pre_salary = due_ref.date() <= next_salary_date.date()
            timing_uncertain = False
        else:
            pay_ref = habit_pay_date or formal_due_date or next_release_date
            default_hits_pre_salary = bool(
                pay_ref is not None and pay_ref.date() <= next_salary_date.date()
            )
            timing_uncertain = False

        # Effective accrued balance hitting cash: include post-statement balance for carryover cards
        # so partial statement payments don't drop newly accrued unbilled charges.
        if unpaid_stmt_due > 0:
            if default_hits_pre_salary:
                active_due_amt = unpaid_stmt_due
                projected_fuel_surcharge = 0.0
                projected_fuel_rebate = 0.0
                projected_fuel_net = 0.0
                projected_fuel_tx_count = 0
            else:
                active_due_amt = max(unpaid_stmt_due, current_bal + projected_fuel_net)
                if active_due_amt <= unpaid_stmt_due:
                    projected_fuel_surcharge = 0.0
                    projected_fuel_rebate = 0.0
                    projected_fuel_net = 0.0
                    projected_fuel_tx_count = 0
        else:
            active_due_amt = max(current_bal, cycle_spend) + projected_emi_due + projected_fuel_net

        formal_due_hits_pre_salary = bool(
            formal_due_date is not None and formal_due_date.date() <= next_salary_date.date()
        )
        habit_differs_from_due = (
            habit_pay_date is not None
            and formal_due_date is not None
            and (habit_pay_date.date() <= next_salary_date.date())
            != (formal_due_date.date() <= next_salary_date.date())
        )

        # Determine if an unpaid statement is already closed before today's accrual
        current_bill_already_paid = due_recs[0].payment_status == "PAID" if due_recs else False
        cycle_label = (
            f"{eff_start_day}–{eff_end_day}"
            if (eff_start_day is not None and eff_end_day is not None)
            else None
        )

        card_routes.append(
            {
                "account_id": acc.id,
                "account_name": acc.name,
                "card_last4": acc.card_last4,
                "cycle_known": cycle_known,
                "timing_uncertain": timing_uncertain,
                "billing_cycle_label": cycle_label,
                "billing_cycle_start_day": eff_start_day,
                "billing_cycle_end_day": eff_end_day,
                "statement_release_day": eff_release_day,
                "payment_due_day": eff_due_day,
                "observed_pay_lag_days": observed_lag_days,
                "current_balance": current_bal,
                "cycle_spend": cycle_spend,
                "unpaid_statement_due": unpaid_stmt_due,
                "projected_emi_amount": projected_emi_due,
                "projected_emi_count": info.get("projected_emi_count", 0)
                if projected_emi_due > 0
                else 0,
                "projected_fuel_surcharge": projected_fuel_surcharge,
                "projected_fuel_rebate": projected_fuel_rebate,
                "projected_fuel_net_adjustment": projected_fuel_net,
                "projected_fuel_tx_count": projected_fuel_tx_count,
                "expected_cash_amount": active_due_amt,
                "current_bill_already_paid": current_bill_already_paid,
                "next_release_date": next_release_date.date().isoformat()
                if next_release_date
                else None,
                "habit_pay_date": habit_pay_date.date().isoformat() if habit_pay_date else None,
                "formal_due_date": formal_due_date.date().isoformat() if formal_due_date else None,
                "default_hits_pre_salary": default_hits_pre_salary,
                "formal_due_hits_pre_salary": formal_due_hits_pre_salary,
                "habit_differs_from_due": habit_differs_from_due,
            }
        )

    card_routes.sort(
        key=lambda c: (
            0 if c["default_hits_pre_salary"] else 1,
            c["statement_release_day"] or 99,
            c["account_name"].lower(),
        )
    )

    # 6. Compute headline Runway metrics (under default card routing)
    pre_salary_cc_due = sum(
        c["expected_cash_amount"] for c in card_routes if c["default_hits_pre_salary"]
    )
    post_salary_cc_carry = sum(
        c["expected_cash_amount"] for c in card_routes if not c["default_hits_pre_salary"]
    )
    projected_emi_due = sum(c["projected_emi_amount"] for c in card_routes)
    projected_fuel_rebate_due = sum(c["projected_fuel_rebate"] for c in card_routes)
    projected_fuel_net_due = sum(c["projected_fuel_net_adjustment"] for c in card_routes)
    remaining_pre_salary_due = remaining_fixed_due + pre_salary_cc_due
    cash_only_safe = operating_cash - remaining_pre_salary_due

    # Next-month bridge & carryover holdback
    expected_next_salary = float(sal["expected_next_salary"])
    next_cycle_margin = expected_next_salary - next_month_fixed_baseline - post_salary_cc_carry
    two_month_pool = operating_cash + expected_next_salary
    two_month_obligations = (
        remaining_pre_salary_due + next_month_fixed_baseline + post_salary_cc_carry
    )
    free_two_months = two_month_pool - two_month_obligations

    horizon_days = max(1, days_left + days_next_month)
    if days_left <= 0:
        carryover_holdback = max(0.0, -next_cycle_margin)
        carryover_safe = cash_only_safe - carryover_holdback
    elif free_two_months <= 0:
        carryover_holdback = max(0.0, cash_only_safe - free_two_months)
        carryover_safe = free_two_months
    else:
        proportional_this_cycle = free_two_months * (days_left / horizon_days)
        carryover_safe = min(cash_only_safe, round(proportional_this_cycle))
        carryover_holdback = max(0.0, cash_only_safe - carryover_safe)

    daily_safe_carryover = (carryover_safe / max(1, days_left)) if days_left > 0 else carryover_safe
    daily_safe_cashonly = (cash_only_safe / max(1, days_left)) if days_left > 0 else cash_only_safe

    audit_notes = _detect_cheque_audit_notes(session, operating_ids, effective_as_of)

    return {
        "period": {"year": target_year, "month": target_month},
        "as_of": effective_as_of.isoformat(),
        "currency": "INR",
        "salary_cycle": {
            "inflow_date": sal["inflow_date"].date().isoformat(),
            "cycle_start": cycle_start.isoformat(),
            "next_salary_date": next_salary_date.date().isoformat(),
            "days_remaining": days_left,
            "current_period_salary": float(sal["current_period_salary"]),
            "expected_next_salary": expected_next_salary,
        },
        "balances": {
            "operating_cash": operating_cash,
            "savings_reserve": savings_reserve,
            "combined_bank_cash": operating_cash + savings_reserve,
            "operating_accounts": operating_accounts,
            "savings_accounts": savings_accounts,
            "other_asset_accounts": other_asset_accounts,
        },
        "commitments": {
            "paid_in_cycle": paid_in_cycle,
            "remaining_fixed_due": remaining_fixed_due,
            "pre_salary_cc_due": pre_salary_cc_due,
            "remaining_pre_salary_due": remaining_pre_salary_due,
            "post_salary_cc_carryover": post_salary_cc_carry,
            "projected_emi_due": projected_emi_due,
            "projected_fuel_rebate_due": projected_fuel_rebate_due,
            "projected_fuel_net_due": projected_fuel_net_due,
            "next_month_fixed_baseline": next_month_fixed_baseline,
            "upcoming_fixed_bills": upcoming_fixed,
        },
        "runway": {
            "cash_only_safe": cash_only_safe,
            "carryover_holdback": carryover_holdback,
            "carryover_safe": carryover_safe,
            "daily_safe_carryover": daily_safe_carryover,
            "daily_safe_cashonly": daily_safe_cashonly,
            "next_cycle_margin": next_cycle_margin,
            "two_month_pool": two_month_pool,
            "two_month_obligations": two_month_obligations,
            "free_two_months": free_two_months,
            "horizon_days": horizon_days,
        },
        "card_routes": card_routes,
        "audit_notes": audit_notes,
    }
