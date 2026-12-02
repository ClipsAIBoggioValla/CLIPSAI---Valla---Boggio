"""Altas, cambios y bajas idempotentes de suscripciones recurrentes."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import select

from ..models import CreditTransaction, Subscription


def to_uuid(value: Any) -> Any:
    """Convierte un id externo a UUID sin romper si no tiene ese formato."""
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return value


def find_by_external(db: Any, provider: str, external_id: str) -> Any:
    return db.scalar(select(Subscription).where(
        Subscription.provider == provider,
        Subscription.external_id == external_id,
    ))


def find_by_user(db: Any, user_id: Any) -> Any:
    return db.scalar(
        select(Subscription)
        .where(Subscription.user_id == user_id)
        .order_by(Subscription.created_at.desc())
    )


def get_active_subscription(db: Any, user_id: Any) -> Any:
    return db.scalar(
        select(Subscription)
        .where(
            Subscription.user_id == user_id,
            Subscription.status.in_(("active", "trialing", "past_due")),
        )
        .order_by(Subscription.created_at.desc())
    )


def upsert_subscription(
    db: Any,
    *,
    user_id: Any,
    provider: str,
    plan: str,
    status: str,
    external_id: str,
    external_customer_id: str | None = None,
    current_period_end: datetime | None = None,
    cancel_at_period_end: bool = False,
) -> Any:
    """Crea o actualiza la suscripción sin duplicar filas por usuario/proveedor."""
    user_uuid = to_uuid(user_id)
    subscription = find_by_external(db, provider, external_id) or find_by_user(db, user_uuid)
    if subscription is None:
        subscription = Subscription(user_id=user_uuid, provider=provider, external_id=external_id)
        db.add(subscription)
    subscription.provider = provider
    subscription.user_id = user_uuid
    subscription.plan = plan
    subscription.status = status
    subscription.external_id = external_id
    if external_customer_id:
        subscription.external_customer_id = external_customer_id
    subscription.current_period_end = current_period_end
    subscription.cancel_at_period_end = cancel_at_period_end
    return subscription


def grant_subscription_credits(db: Any, subscription: Any, payment_id: str | None) -> bool:
    """Acredita los minutos del plan una sola vez por cobro externo."""
    if not payment_id:
        return False
    key = f"subscription:{subscription.provider}:{subscription.external_id}:{payment_id}"
    existing = db.scalar(select(CreditTransaction).where(CreditTransaction.idempotency_key == key))
    if existing is not None:
        return False
    from .credits_service import _balance_update
    from .stripe_service import plan_credits

    credits = plan_credits(subscription.plan)
    _balance_update(db, subscription.user_id, credits, None)
    db.add(CreditTransaction(
        user_id=subscription.user_id,
        transaction_type="purchase",
        amount=credits,
        idempotency_key=key,
    ))
    return True
