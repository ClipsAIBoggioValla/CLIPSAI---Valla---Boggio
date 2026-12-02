"""Consulta autenticada de saldo e historial de créditos."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select

from fastapi import HTTPException

from ..deps import CurrentUser, DbSession
from ..models import CreditTransaction, Purchase, Subscription
from ..services.credits_policy import is_credits_exempt
from ..services.stripe_service import (
    cancel_stripe_subscription,
    create_portal_session,
    create_subscription_checkout,
    list_plans,
    normalize_plan,
)
from ..services.mercadopago_service import cancel_mercadopago_subscription, create_subscription_preapproval
from ..services.subscription_service import find_by_user

router = APIRouter(prefix="/billing", tags=["billing"])


class CreditTransactionRead(BaseModel):
    id: uuid.UUID
    job_id: uuid.UUID | None
    transaction_type: str
    amount: int
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class CreditsPage(BaseModel):
    balance: int | None
    credits_unlimited: bool
    transactions: list[CreditTransactionRead]
    page: int
    page_size: int
    total: int


def _billing_balance(current_user: CurrentUser, unlimited: bool) -> int | None:
    if unlimited:
        return None
    raw_balance = getattr(current_user, "credits_balance", 0)
    return int(raw_balance or 0)


@router.get("/credits", response_model=CreditsPage, summary="Consultar saldo e historial de créditos")
def get_credits(
    db: DbSession,
    current_user: CurrentUser,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> CreditsPage:
    """Devuelve movimientos del usuario autenticado, más recientes primero."""
    filters = CreditTransaction.user_id == current_user.id
    total_raw = db.scalar(select(func.count()).select_from(CreditTransaction).where(filters))
    total = total_raw if total_raw is not None else 0
    transactions = db.scalars(
        select(CreditTransaction)
        .where(filters)
        .order_by(CreditTransaction.created_at.desc(), CreditTransaction.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    unlimited = bool(current_user.is_admin or is_credits_exempt(current_user))
    balance = _billing_balance(current_user, unlimited)
    return CreditsPage(
        balance=balance,
        credits_unlimited=unlimited,
        transactions=list(transactions),
        page=page,
        page_size=page_size,
        total=int(total),
    )


class CheckoutRequest(BaseModel):
    provider: str | None = None
    payment_provider: str | None = None
    plan: str | None = None
    plan_id: str | None = None
    tier: str | None = None
    success_url: str | None = None
    cancel_url: str | None = None
    failure_url: str | None = None

    model_config = ConfigDict(extra="ignore")


class PlanRead(BaseModel):
    id: str
    name: str
    credits: int
    price_cents: int
    currency: str


class PurchaseRead(BaseModel):
    id: uuid.UUID
    provider: str
    plan: str
    credits: int
    amount_cents: int
    currency: str
    status: str
    external_id: str
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


@router.get("/plans", response_model=list[PlanRead], summary="Listar planes de billing")
def get_plans() -> list[PlanRead]:
    return [PlanRead(**plan) for plan in list_plans()]


def _checkout_provider(payload: CheckoutRequest) -> str:
    return (payload.provider or payload.payment_provider or "stripe").strip().lower()


def _checkout_plan(payload: CheckoutRequest) -> str:
    return payload.plan or payload.plan_id or payload.tier or "creator"


def _run_stripe_checkout(user_id: Any, plan: str, payload: CheckoutRequest) -> dict[str, Any]:
    try:
        return create_subscription_checkout(user_id, plan, payload.success_url, payload.cancel_url)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"No se pudo crear el checkout de Stripe: {exc}") from exc


def _run_mp_checkout(user_id: Any, plan: str, payload: CheckoutRequest) -> dict[str, Any]:
    try:
        return create_subscription_preapproval(user_id, plan, payload.success_url, payload.failure_url)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"No se pudo crear el checkout de MercadoPago: {exc}") from exc


@router.post("/checkout", summary="Crear sesión de suscripción")
def checkout(
    payload: CheckoutRequest,
    db: DbSession,
    current_user: CurrentUser,
) -> dict[str, Any]:
    provider = _checkout_provider(payload)
    try:
        plan = normalize_plan(_checkout_plan(payload))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if plan == "free":
        raise HTTPException(status_code=422, detail="El plan Free no requiere checkout.")
    user_id = getattr(current_user, "id", None)
    if provider == "stripe":
        return _run_stripe_checkout(user_id, plan, payload)
    if provider in {"mercadopago", "mp"}:
        return _run_mp_checkout(user_id, plan, payload)
    raise HTTPException(status_code=422, detail="Proveedor no soportado. Use stripe o mercadopago.")


class SubscriptionRead(BaseModel):
    id: uuid.UUID
    provider: str
    plan: str
    status: str
    current_period_end: datetime | None
    cancel_at_period_end: bool

    model_config = ConfigDict(from_attributes=True)


@router.get("/subscription", response_model=SubscriptionRead | None, summary="Suscripción vigente")
def get_subscription(db: DbSession, current_user: CurrentUser) -> Any:
    return find_by_user(db, current_user.id)


def _require_subscription(db: DbSession, current_user: CurrentUser) -> Subscription:
    subscription = find_by_user(db, current_user.id)
    if subscription is None:
        raise HTTPException(status_code=404, detail="No tenés una suscripción activa.")
    return subscription


@router.post("/portal", summary="Abrir portal de gestión de la suscripción")
def open_portal(db: DbSession, current_user: CurrentUser) -> dict[str, Any]:
    subscription = _require_subscription(db, current_user)
    if subscription.provider != "stripe":
        raise HTTPException(status_code=422, detail="El portal solo aplica a suscripciones de Stripe.")
    try:
        return create_portal_session(subscription.external_customer_id or "")
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"No se pudo abrir el portal: {exc}") from exc


@router.post("/cancel", summary="Cancelar la suscripción al final del período")
def cancel_subscription(db: DbSession, current_user: CurrentUser) -> dict[str, Any]:
    subscription = _require_subscription(db, current_user)
    try:
        if subscription.provider == "stripe":
            result = cancel_stripe_subscription(subscription.external_id)
            subscription.cancel_at_period_end = True
        else:
            result = cancel_mercadopago_subscription(subscription.external_id)
            subscription.status = "canceled"
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"No se pudo cancelar: {exc}") from exc
    db.commit()
    return result


@router.get("/purchases", response_model=list[PurchaseRead], summary="Historial de compras")
def _purchase_rows(db: DbSession, user_id: Any) -> list[Any]:
    from sqlalchemy import select

    if not hasattr(db, "scalars"):
        return []
    rows = db.scalars(select(Purchase).where(Purchase.user_id == user_id).order_by(Purchase.created_at.desc()))
    if hasattr(rows, "all"):
        return list(rows.all())
    return list(rows)


def get_purchases(
    db: DbSession,
    current_user: CurrentUser,
) -> list[PurchaseRead]:
    items = _purchase_rows(db, current_user.id)
    return [PurchaseRead.model_validate(item) for item in items]
