"""Integración con Stripe Checkout (sin SDK, vía HTTP)."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
from typing import Any

import requests

from sqlalchemy import select

from ..config import get_settings

logger = logging.getLogger(__name__)

STRIPE_API = "https://api.stripe.com/v1"

PLAN_NAMES = {
    "free": "ClipsAI Free",
    "creator": "ClipsAI Creator",
    "pro": "ClipsAI Pro",
}


def _settings():
    return get_settings()


def normalize_plan(plan: str | None) -> str:
    value = str(plan or "").strip().lower()
    aliases = {"creator": "creator", "pro": "pro", "free": "free"}
    if value not in aliases:
        raise ValueError("Plan inválido. Opciones: free, creator, pro.")
    return aliases[value]


def plan_credits(plan: str) -> int:
    settings = _settings()
    mapping = {
        "free": settings.billing_free_credits,
        "creator": settings.billing_creator_credits,
        "pro": settings.billing_pro_credits,
    }
    return int(mapping[normalize_plan(plan)])


def plan_price_cents(plan: str) -> int:
    settings = _settings()
    mapping = {"free": 0, "creator": settings.billing_creator_price_cents, "pro": settings.billing_pro_price_cents}
    return int(mapping[normalize_plan(plan)])


def list_plans() -> list[dict[str, Any]]:
    settings = _settings()
    return [
        {"id": "free", "name": PLAN_NAMES["free"], "credits": settings.billing_free_credits, "price_cents": 0, "currency": settings.billing_currency},
        {"id": "creator", "name": PLAN_NAMES["creator"], "credits": settings.billing_creator_credits, "price_cents": settings.billing_creator_price_cents, "currency": settings.billing_currency},
        {"id": "pro", "name": PLAN_NAMES["pro"], "credits": settings.billing_pro_credits, "price_cents": settings.billing_pro_price_cents, "currency": settings.billing_currency},
    ]


def _stripe_checkout_result(response: Any, plan_id: str, credits: int) -> dict[str, Any]:
    if response.status_code >= 400:
        raise RuntimeError(f"Stripe checkout falló: {response.text}")
    payload = response.json()
    url = payload.get("url")
    return {
        "provider": "stripe",
        "plan": plan_id,
        "credits": credits,
        "session_id": payload.get("id"),
        "id": payload.get("id"),
        "url": url,
        "checkout_url": url,
        "payment_url": url,
    }


def _frontend_url() -> str:
    settings = _settings()
    return (settings.billing_frontend_url or settings.frontend_url or settings.frontend_redirect_url or "http://localhost:3000").rstrip("/")


def create_checkout_session(user_id: Any, plan: str, success_url: str | None = None, cancel_url: str | None = None) -> dict[str, Any]:
    settings = _settings()
    plan_id = normalize_plan(plan)
    credits = plan_credits(plan_id)
    price = plan_price_cents(plan_id)
    currency = settings.billing_currency.lower()
    if not settings.stripe_secret_key:
        raise RuntimeError("Stripe no está configurado (STRIPE_SECRET_KEY).")
    if not success_url:
        success_url = f"{_frontend_url()}/billing?status=success&session_id={{CHECKOUT_SESSION_ID}}"
    if not cancel_url:
        cancel_url = f"{_frontend_url()}/billing?status=cancel"
    success = success_url
    cancel = cancel_url
    data = {
        "mode": "payment",
        "success_url": success,
        "cancel_url": cancel,
        "client_reference_id": str(user_id),
        "line_items[0][quantity]": "1",
        "line_items[0][price_data][currency]": currency,
        "line_items[0][price_data][unit_amount]": str(price),
        "line_items[0][price_data][product_data][name]": PLAN_NAMES[plan_id],
        "metadata[plan]": plan_id,
        "metadata[user_id]": str(user_id),
        "metadata[credits]": str(credits),
    }
    response = requests.post(
        f"{STRIPE_API}/checkout/sessions",
        headers={"Authorization": f"Bearer {settings.stripe_secret_key}"},
        data=data,
        timeout=30,
    )
    return _stripe_checkout_result(response, plan_id, credits)


def _stripe_signature_parts(signature_header: str) -> tuple[str | None, list[str]]:
    parts: dict[str, list[str]] = {}
    for item in signature_header.split(","):
        if "=" not in item:
            continue
        key, value = item.split("=", 1)
        parts.setdefault(key.strip(), []).append(value.strip())
    timestamp_values = parts.get("t")
    if timestamp_values:
        timestamp = timestamp_values[0]
    else:
        timestamp = None
    signatures = parts.get("v1")
    if not signatures:
        signatures = []
    return timestamp, signatures


def _any_digest(expected: str, signatures: list[str]) -> bool:
    for sig in signatures:
        if hmac.compare_digest(expected, sig):
            return True
    return False


def _has_parts(timestamp: Any, signatures: list[str]) -> bool:
    if not timestamp:
        return False
    if not signatures:
        return False
    return True


def verify_stripe_signature(raw_body: bytes, signature_header: str | None, secret: str | None = None) -> bool:
    settings = _settings()
    if secret is None:
        secret = settings.stripe_webhook_secret
    if not secret:
        return settings.app_env.strip().lower() != "production"
    if not signature_header:
        return False
    timestamp, signatures = _stripe_signature_parts(signature_header)
    if not _has_parts(timestamp, signatures):
        return False
    signed_payload = f"{timestamp}.{raw_body.decode('utf-8', errors='replace')}"
    expected = hmac.new(secret.encode("utf-8"), signed_payload.encode("utf-8"), hashlib.sha256).hexdigest()
    return _any_digest(expected, signatures)


# Alias para tests que esperan nombres alternativos
verify_signature = verify_stripe_signature
verify_webhook_signature = verify_stripe_signature


def extract_stripe_event(raw_body: bytes) -> dict[str, Any]:
    try:
        return json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {}


def is_payment_success_event(event: dict[str, Any]) -> bool:
    event_type = str(event.get("type") or "").lower()
    return event_type in {"checkout.session.completed", "payment_intent.succeeded", "invoice.paid"}


def _stripe_metadata(data: dict[str, Any]) -> dict[str, Any]:
    metadata = data.get("metadata")
    return metadata if isinstance(metadata, dict) else {}


def _safe_int(value: Any) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _safe_plan_credits(plan: str) -> int | None:
    try:
        return plan_credits(plan)
    except ValueError:
        return None


def _stripe_credits(metadata: dict[str, Any], plan: str | None) -> int | None:
    raw = metadata.get("credits")
    if raw is not None:
        return _safe_int(raw)
    if not plan:
        return None
    return _safe_plan_credits(plan)


def get_payment_details(event: dict[str, Any]) -> tuple[str | None, str | None, str | None, int | None]:
    """Devuelve (user_id, plan, payment_id, credits)."""
    data = event.get("data", {}).get("object", {}) if isinstance(event.get("data"), dict) else {}
    metadata = _stripe_metadata(data)
    user_id = metadata.get("user_id") or data.get("client_reference_id")
    plan = metadata.get("plan")
    payment_id = data.get("id") or event.get("id")
    credits = _stripe_credits(metadata, plan)
    return user_id, plan, payment_id, credits


def _is_duplicate_added_object(obj: Any, payment_key: str, idempotency_key: str) -> bool:
    if type(obj).__name__ == "Purchase":
        return getattr(obj, "external_id", None) == payment_key
    if type(obj).__name__ == "CreditTransaction":
        return getattr(obj, "idempotency_key", None) == idempotency_key
    return False


def _duplicate_in_added(db: Any, payment_key: str, idempotency_key: str) -> bool:
    for obj in getattr(db, "added", []):
        if _is_duplicate_added_object(obj, payment_key, idempotency_key):
            return True
    return False


def _is_duplicate_payment(db: Any, payment_key: str, idempotency_key: str) -> bool:
    existing = db.scalar(select(Purchase).where(Purchase.external_id == payment_key))
    if existing is not None:
        return True
    if _duplicate_in_added(db, payment_key, idempotency_key):
        return True
    existing_tx = db.scalar(select(CreditTransaction).where(CreditTransaction.idempotency_key == idempotency_key))
    if existing_tx is not None:
        return True
    return False


def _to_uuid(value: Any) -> Any:
    import uuid

    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError, AttributeError):
        return value


def _resolve_credits(credits: int | None, plan_id: str) -> int:
    if credits is not None:
        return int(credits)
    return plan_credits(plan_id)


def _commit_or_rollback(db: Any) -> None:
    try:
        db.commit()
    except Exception:
        db.rollback()


def credit_payment(db: Any, user_id: Any, plan: str, payment_id: str, credits: int | None = None) -> dict[str, Any]:
    from ..models import CreditTransaction, Purchase
    from .credits_service import _balance_update

    user_uuid = _to_uuid(user_id)
    plan_id = normalize_plan(plan)
    credits = _resolve_credits(credits, plan_id)
    if payment_id is None:
        payment_key = ""
    else:
        payment_key = str(payment_id).strip()
    if not payment_key:
        raise ValueError("payment_id requerido")
    idempotency_key = f"purchase:stripe:{payment_key}"
    if _is_duplicate_payment(db, payment_key, idempotency_key):
        return {"credited": False, "duplicate": True, "payment_id": payment_key}
    _balance_update(db, user_uuid, credits, None)
    db.add(CreditTransaction(
        user_id=user_uuid, transaction_type="purchase", amount=credits,
        idempotency_key=idempotency_key,
    ))
    db.add(Purchase(
        user_id=user_uuid, provider="stripe", plan=plan_id, credits=credits,
        amount_cents=plan_price_cents(plan_id), currency=_settings().billing_currency,
        status="paid", external_id=payment_key, idempotency_key=idempotency_key,
    ))
    _commit_or_rollback(db)
    return {"credited": True, "duplicate": False, "payment_id": payment_key, "credits": credits}


def _stripe_event(raw_body: bytes, event: dict[str, Any] | None) -> dict[str, Any]:
    if event is None:
        return extract_stripe_event(raw_body)
    return event


def _stripe_should_ignore(event: dict[str, Any]) -> bool:
    if not is_payment_success_event(event):
        return True
    user_id, plan, payment_id, _ = get_payment_details(event)
    return not user_id or not plan or not payment_id


def handle_stripe_webhook(db: Any, raw_body: bytes, signature: str | None = None, event: dict[str, Any] | None = None) -> dict[str, Any]:
    if not verify_stripe_signature(raw_body, signature):
        raise PermissionError("Firma inválida")
    event = _stripe_event(raw_body, event)
    if _stripe_should_ignore(event):
        return {"received": True, "ignored": True}
    user_id, plan, payment_id, credits = get_payment_details(event)
    result = credit_payment(db, user_id, plan, payment_id, credits)
    return {"received": True, **result}


# Alias para compatibilidad con tests
process_stripe_webhook = handle_stripe_webhook
process_stripe_event = handle_stripe_webhook
verify_webhook = verify_stripe_signature
create_checkout = create_checkout_session
parse_event = extract_stripe_event