from datetime import UTC, date, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from mymonee.api.deps import db_session
from mymonee.db.models import Account
from mymonee.services.cashflow import resolve_account_cash_role

router = APIRouter(prefix="/api/accounts", tags=["accounts"])


def _normalize_cash_role(value: Any) -> Literal["operating", "savings"] | None:
    if value is None:
        return None
    if isinstance(value, str):
        cleaned = value.strip().lower()
        if not cleaned or cleaned == "default":
            return None
        if cleaned in ("operating", "savings"):
            return cleaned  # type: ignore[return-value]
    raise ValueError("cash_role must be 'operating', 'savings', or null")


class AccountCreate(BaseModel):
    name: str
    account_type: str
    is_asset: bool
    is_liability: bool
    currency: str = "INR"
    account_number_masked: str | None = None
    card_last4: str | None = None
    upi_identifier_masked: str | None = None
    credit_limit: float | None = None
    opening_balance: float = 0.0
    status: str = "active"
    cash_role: Literal["operating", "savings"] | None = None
    billing_cycle_start_day: int | None = Field(default=None, ge=1, le=31)
    billing_cycle_end_day: int | None = Field(default=None, ge=1, le=31)
    statement_release_day: int | None = Field(default=None, ge=1, le=31)
    payment_due_day: int | None = Field(default=None, ge=1, le=31)
    last_payment_date: datetime | None = None

    @field_validator("cash_role", mode="before")
    @classmethod
    def _validate_cash_role(cls, value: Any) -> Literal["operating", "savings"] | None:
        return _normalize_cash_role(value)

    @field_validator("last_payment_date", mode="before")
    @classmethod
    def _parse_last_payment_date(cls, value: Any) -> datetime | None:
        if value is None or value == "":
            return None
        if isinstance(value, datetime):
            return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        if isinstance(value, date):
            return datetime(value.year, value.month, value.day, tzinfo=UTC)
        if isinstance(value, str):
            trimmed = value.strip()
            if not trimmed:
                return None
            if len(trimmed) == 10 and trimmed[4] == "-" and trimmed[7] == "-":
                parsed_date = date.fromisoformat(trimmed)
                return datetime(parsed_date.year, parsed_date.month, parsed_date.day, tzinfo=UTC)
            parsed_dt = datetime.fromisoformat(trimmed)
            return parsed_dt if parsed_dt.tzinfo is not None else parsed_dt.replace(tzinfo=UTC)
        return value


class AccountUpdate(AccountCreate):
    pass


class CashRoleUpdate(BaseModel):
    cash_role: Literal["operating", "savings"] | None = None

    @field_validator("cash_role", mode="before")
    @classmethod
    def _validate_role(cls, value: Any) -> Literal["operating", "savings"] | None:
        return _normalize_cash_role(value)


@router.get("")
def list_accounts(session: Annotated[Session, Depends(db_session)]) -> dict[str, Any]:
    from mymonee.services.ledger import calculate_ledger_balances

    summary = calculate_ledger_balances(session)
    accounts_by_id = {a.id: a for a in session.scalars(select(Account)).all()}

    items = []
    for proj in summary.accounts:
        acc = accounts_by_id.get(proj.account_id)
        if not acc:
            continue
        items.append(
            {
                "id": acc.id,
                "name": acc.name,
                "account_type": acc.account_type,
                "is_asset": acc.is_asset,
                "is_liability": acc.is_liability,
                "balance": float(proj.current_balance),
                "raw_balance": float(proj.raw_balance),
                "currency": acc.currency,
                "account_number_masked": acc.account_number_masked,
                "card_last4": acc.card_last4,
                "upi_identifier_masked": acc.upi_identifier_masked,
                "credit_limit": float(acc.credit_limit) if acc.credit_limit else None,
                "opening_balance": float(acc.opening_balance),
                "status": proj.status,
                "cash_role": acc.cash_role,
                "resolved_cash_role": resolve_account_cash_role(acc),
                "statement_due": float(proj.statement_due)
                if proj.statement_due is not None
                else None,
                "statement_date": proj.statement_date.isoformat() if proj.statement_date else None,
                "statement_payment_status": proj.statement_payment_status,
                "statement_paid_amount": (
                    float(proj.statement_paid_amount)
                    if proj.statement_paid_amount is not None
                    else None
                ),
                "unbilled_spend": (
                    float(proj.unbilled_spend) if proj.unbilled_spend is not None else None
                ),
                "cycle_spend": (float(proj.cycle_spend) if proj.cycle_spend is not None else None),
                "cycle_start": proj.cycle_start.isoformat() if proj.cycle_start else None,
                "cycle_end": proj.cycle_end.isoformat() if proj.cycle_end else None,
                "cycle_tx_count": proj.cycle_tx_count,
                "cycle_configured": proj.cycle_configured,
                "billing_cycle_start_day": acc.billing_cycle_start_day,
                "billing_cycle_end_day": acc.billing_cycle_end_day,
                "statement_release_day": acc.statement_release_day,
                "payment_due_day": acc.payment_due_day,
                "last_payment_date": (
                    acc.last_payment_date.isoformat() if acc.last_payment_date else None
                ),
            }
        )

    return {
        "net_worth": float(summary.net_worth),
        "assets": float(summary.total_assets),
        "liabilities": float(summary.total_liabilities),
        "accounts": items,
    }


@router.post("/credit-cards/reconcile")
def reconcile_credit_cards_route(
    session: Annotated[Session, Depends(db_session)],
) -> dict[str, Any]:
    from mymonee.services.credit_cards import (
        reconcile_credit_card_payments,
        sync_credit_card_core_records,
    )
    from mymonee.services.ledger import calculate_ledger_balances

    recon = reconcile_credit_card_payments(session, apply_classification=True)
    core_records_updated = sync_credit_card_core_records(session, recon=recon)
    session.commit()
    summary = calculate_ledger_balances(session)

    return {
        "classified_payments_count": len(recon.classified_transactions),
        "statements_evaluated": len(recon.statements),
        "statements_paid": sum(1 for s in recon.statements if s.payment_status == "PAID"),
        "statements_partial": sum(1 for s in recon.statements if s.payment_status == "PARTIAL"),
        "statements_unpaid": sum(1 for s in recon.statements if s.payment_status == "UNPAID"),
        "core_records_updated": core_records_updated,
        "total_liabilities": float(summary.total_liabilities),
    }


@router.post("")
def create_account(
    body: AccountCreate,
    session: Annotated[Session, Depends(db_session)],
) -> dict[str, Any]:
    acc = Account(
        name=body.name,
        account_type=body.account_type,
        is_asset=body.is_asset,
        is_liability=body.is_liability,
        currency=body.currency,
        account_number_masked=body.account_number_masked,
        card_last4=body.card_last4,
        upi_identifier_masked=body.upi_identifier_masked,
        credit_limit=body.credit_limit,
        opening_balance=body.opening_balance,
        current_balance=body.opening_balance,
        status=body.status,
        cash_role=body.cash_role,
        billing_cycle_start_day=body.billing_cycle_start_day,
        billing_cycle_end_day=body.billing_cycle_end_day,
        statement_release_day=body.statement_release_day,
        payment_due_day=body.payment_due_day,
        last_payment_date=body.last_payment_date,
    )
    session.add(acc)
    session.commit()
    return {"id": acc.id, "status": acc.status}


@router.patch("/{account_id}")
def update_account(
    account_id: str,
    body: AccountUpdate,
    session: Annotated[Session, Depends(db_session)],
) -> dict[str, Any]:
    acc = session.get(Account, account_id)
    if not acc:
        raise HTTPException(status_code=404, detail="Account not found")

    acc.name = body.name
    acc.account_type = body.account_type
    acc.is_asset = body.is_asset
    acc.is_liability = body.is_liability
    acc.currency = body.currency
    acc.account_number_masked = body.account_number_masked
    acc.card_last4 = body.card_last4
    acc.upi_identifier_masked = body.upi_identifier_masked
    acc.credit_limit = body.credit_limit
    acc.opening_balance = body.opening_balance
    acc.status = body.status
    acc.cash_role = body.cash_role
    acc.billing_cycle_start_day = body.billing_cycle_start_day
    acc.billing_cycle_end_day = body.billing_cycle_end_day
    acc.statement_release_day = body.statement_release_day
    acc.payment_due_day = body.payment_due_day
    acc.last_payment_date = body.last_payment_date

    session.commit()
    return {"id": acc.id}


@router.patch("/{account_id}/cash-role")
def update_account_cash_role(
    account_id: str,
    body: CashRoleUpdate,
    session: Annotated[Session, Depends(db_session)],
) -> dict[str, Any]:
    acc = session.get(Account, account_id)
    if not acc:
        raise HTTPException(status_code=404, detail="Account not found")
    acc.cash_role = body.cash_role
    session.commit()
    return {
        "id": acc.id,
        "cash_role": acc.cash_role,
        "resolved_cash_role": resolve_account_cash_role(acc),
    }


@router.delete("/{account_id}")
def delete_account(
    account_id: str,
    session: Annotated[Session, Depends(db_session)],
) -> dict[str, Any]:
    acc = session.get(Account, account_id)
    if not acc:
        raise HTTPException(status_code=404, detail="Account not found")

    from sqlalchemy.exc import IntegrityError

    try:
        session.delete(acc)
        session.commit()
    except IntegrityError:
        session.rollback()
        raise HTTPException(
            status_code=400,
            detail="Cannot delete this account because it has linked transactions or recurring bills. Please reassign or delete them first.",
        )
    return {"deleted": True}
