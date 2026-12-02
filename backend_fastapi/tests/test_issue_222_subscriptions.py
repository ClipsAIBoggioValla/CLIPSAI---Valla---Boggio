from __future__ import annotations

import uuid

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from backend_fastapi.app.database import Base
from backend_fastapi.app.models import CreditTransaction, Subscription, Usuario
from backend_fastapi.app.services import mercadopago_service, stripe_service
from backend_fastapi.app.services.subscription_service import (
    find_by_external,
    grant_subscription_credits,
    upsert_subscription,
)


@pytest.fixture()
def db():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    with Session(engine, expire_on_commit=False) as session:
        yield session
    engine.dispose()


def _user(db: Session, balance: int = 0) -> Usuario:
    user = Usuario(
        id=uuid.uuid4(), email=f"{uuid.uuid4()}@example.com",
        hashed_password="hash", credits_balance=balance,
    )
    db.add(user)
    db.commit()
    return user


def test_upsert_subscription_actualiza_sin_duplicar(db: Session) -> None:
    user = _user(db)
    first = upsert_subscription(
        db, user_id=user.id, provider="stripe", plan="creator",
        status="active", external_id="sub_1", external_customer_id="cus_1",
    )
    db.commit()
    second = upsert_subscription(
        db, user_id=user.id, provider="stripe", plan="pro",
        status="past_due", external_id="sub_1",
    )
    db.commit()
    assert first.id == second.id
    assert db.scalar(select(func.count()).select_from(Subscription)) == 1
    assert second.plan == "pro" and second.status == "past_due"


def test_grant_subscription_credits_es_idempotente(db: Session) -> None:
    user = _user(db)
    subscription = upsert_subscription(
        db, user_id=user.id, provider="stripe", plan="creator",
        status="active", external_id="sub_1",
    )
    db.commit()
    assert grant_subscription_credits(db, subscription, "in_1") is True
    db.commit()
    assert grant_subscription_credits(db, subscription, "in_1") is False
    db.commit()
    db.refresh(user)
    assert user.credits_balance == 150
    assert db.scalar(select(func.count()).select_from(CreditTransaction)) == 1


def test_checkout_e_invoice_paid_crean_y_acreditan(db: Session) -> None:
    user = _user(db)
    checkout = {
        "type": "checkout.session.completed",
        "data": {"object": {
            "id": "cs_1", "subscription": "sub_1", "customer": "cus_1",
            "client_reference_id": str(user.id), "metadata": {"plan": "creator"},
        }},
    }
    assert stripe_service.handle_subscription_event(db, checkout)["plan"] == "creator"
    invoice = {
        "type": "invoice.paid",
        "data": {"object": {"id": "in_1", "subscription": "sub_1", "current_period_end": 1800000000}},
    }
    assert stripe_service.handle_subscription_event(db, invoice)["credited"] is True
    subscription = find_by_external(db, "stripe", "sub_1")
    assert subscription is not None and subscription.status == "active"
    assert subscription.current_period_end is not None
    db.refresh(user)
    assert user.credits_balance == 150


def test_subscription_deleted_marca_canceled(db: Session) -> None:
    user = _user(db)
    upsert_subscription(
        db, user_id=user.id, provider="stripe", plan="creator",
        status="active", external_id="sub_1",
    )
    db.commit()
    event = {"type": "customer.subscription.deleted", "data": {"object": {"id": "sub_1"}}}
    assert stripe_service.handle_subscription_event(db, event)["status"] == "canceled"
    assert find_by_external(db, "stripe", "sub_1").status == "canceled"


def test_preapproval_y_pago_autorizado_mercadopago(db: Session) -> None:
    user = _user(db)
    preapproval = {
        "id": "pre_1", "status": "authorized", "external_reference": str(user.id),
        "metadata": {"plan": "creator"}, "payer_id": "payer_1",
    }
    assert mercadopago_service._handle_preapproval(db, preapproval)["status"] == "active"
    payment = {"id": "ap_1", "preapproval_id": "pre_1", "status": "approved"}
    assert mercadopago_service._handle_authorized_payment(db, payment)["credited"] is True
    db.refresh(user)
    assert user.credits_balance == 150
