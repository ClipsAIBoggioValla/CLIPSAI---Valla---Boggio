"""Integración con MercadoPago Checkout Pro (sin SDK, vía HTTP)."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
from typing import Any

import requests

from sqlalchemy import select

from ..config import get_settings
from .stripe_service import normalize_plan, plan_credits, plan_price_cents, list_plans

logger = logging.getLogger(__name__)

MP_API = "https://api.mercadopago.com"


def _settings():
    return get_settings()


def _frontend_url() -> str:
    settings = _settings()
    return (settings.billing_frontend_url or settings.frontend_url or settings.frontend_redirect_url or "http://localhost:3000").rstrip("/")


def _mp_checkout_result(response: Any, plan_id: str, credits: int) -> dict[str, Any]:
    if response.status_code >= 400:
        raise RuntimeError(f"MercadoPago preference falló: {response.text}")
    payload = response.json()
    url = payload.get("init_point") or payload.get("sandbox_init_point")
    return {
        "provider": "mercadopago",
        "plan": plan_id,
        "credits": credits,
        "preference_id": payload.get("id"),
        "id": payload.get("id"),
        "url": url,
        "checkout_url": url,
        "payment_url": url,
    }


def _mp_back_urls(success_url: str | None, failure_url: str | None) -> dict[str, str]:
    base = _frontend_url()
    success = success_url if success_url else f"{base}/billing?status=success"
    failure = failure_url if failure_url else f"{base}/billing?status=failure"
    return {"success": success, "failure": failure, "pending": f"{base}/billing?status=pending"}


def create_checkout_preference(user_id: Any, plan: str, success_url: str | None = None, failure_url: str | None = None) -> dict[str, Any]:
    settings = _settings()
    plan_id = normalize_plan(plan)
    credits = plan_credits(plan_id)
    price = plan_price_cents(plan_id)
    currency = settings.billing_currency.upper()
    if not currency:
        currency = "USD"
    if not settings.mercadopago_access_token:
        raise RuntimeError("MercadoPago no está configurado (MERCADOPAGO_ACCESS_TOKEN).")
    # MercadoPago espera monto en unidad monetaria (no centavos)
    if price:
        unit_price = round(price / 100, 2)
    else:
        unit_price = 0
    body = {
        "items": [
            {
                "title": f"ClipsAI {plan_id.capitalize()}",
                "quantity": 1,
                "unit_price": unit_price,
                "currency_id": currency,
            }
        ],
        "external_reference": str(user_id),
        "metadata": {"plan": plan_id, "user_id": str(user_id), "credits": credits},
        "back_urls": _mp_back_urls(success_url, failure_url),
        "auto_return": "approved",
    }
    response = requests.post(
        f"{MP_API}/checkout/preferences",
        headers={"Authorization": f"Bearer {settings.mercadopago_access_token}"},
        json=body,
        timeout=30,
    )
    return _mp_checkout_result(response, plan_id, credits)


def _mp_plan_amount(plan_id: str) -> float:
    settings = _settings()
    mapping = {"creator": settings.mercadopago_creator_amount, "pro": settings.mercadopago_pro_amount}
    return float(mapping[plan_id])


def _mp_preapproval_body(user_id: Any, plan_id: str, success_url: str | None) -> dict[str, Any]:
    base = _frontend_url()
    return {
        "reason": f"ClipsAI {plan_id.capitalize()}",
        "external_reference": str(user_id),
        "back_url": success_url if success_url else f"{base}/billing?status=success",
        "status": "pending",
        "auto_recurring": {
            "frequency": 1,
            "frequency_type": "months",
            "transaction_amount": _mp_plan_amount(plan_id),
            "currency_id": _settings().mercadopago_currency.upper(),
        },
    }


def create_subscription_preapproval(
    user_id: Any, plan: str, success_url: str | None = None, failure_url: str | None = None,
) -> dict[str, Any]:
    settings = _settings()
    plan_id = normalize_plan(plan)
    if plan_id == "free":
        raise RuntimeError("El plan Free no requiere checkout.")
    if not settings.mercadopago_access_token:
        raise RuntimeError("MercadoPago no está configurado (MERCADOPAGO_ACCESS_TOKEN).")
    response = requests.post(
        f"{MP_API}/preapproval",
        headers={"Authorization": f"Bearer {settings.mercadopago_access_token}"},
        json=_mp_preapproval_body(user_id, plan_id, success_url),
        timeout=30,
    )
    if response.status_code >= 400:
        raise RuntimeError(f"MercadoPago preapproval falló: {response.text}")
    payload = response.json()
    url = payload.get("init_point") or payload.get("sandbox_init_point")
    return {
        "provider": "mercadopago",
        "plan": plan_id,
        "credits": plan_credits(plan_id),
        "preapproval_id": payload.get("id"),
        "id": payload.get("id"),
        "url": url,
        "checkout_url": url,
        "payment_url": url,
    }


def cancel_mercadopago_subscription(preapproval_id: str) -> dict[str, Any]:
    settings = _settings()
    if not settings.mercadopago_access_token:
        raise RuntimeError("MercadoPago no está configurado (MERCADOPAGO_ACCESS_TOKEN).")
    if not preapproval_id:
        raise RuntimeError("La suscripción no tiene id externo de MercadoPago.")
    response = requests.put(
        f"{MP_API}/preapproval/{preapproval_id}",
        headers={"Authorization": f"Bearer {settings.mercadopago_access_token}"},
        json={"status": "canceled"},
        timeout=30,
    )
    if response.status_code >= 400:
        raise RuntimeError(f"MercadoPago cancelación falló: {response.text}")
    return {"provider": "mercadopago", "status": "canceled"}


def fetch_preapproval(preapproval_id: str) -> dict[str, Any] | None:
    return _mp_get(f"/preapproval/{preapproval_id}")


def fetch_authorized_payment(payment_id: str) -> dict[str, Any] | None:
    return _mp_get(f"/authorized_payments/{payment_id}")


def _mp_get(path: str) -> dict[str, Any] | None:
    settings = _settings()
    if not settings.mercadopago_access_token:
        return None
    try:
        response = requests.get(
            f"{MP_API}{path}",
            headers={"Authorization": f"Bearer {settings.mercadopago_access_token}"},
            timeout=30,
        )
        return response.json() if response.status_code < 400 else None
    except Exception:
        return None


def _mp_subscription_event_type(payload: dict[str, Any]) -> str:
    return str(payload.get("type") or payload.get("topic") or "").lower()


def _mp_plan_of(obj: dict[str, Any]) -> str | None:
    return _mp_metadata(obj).get("plan") or obj.get("plan")


def _handle_preapproval(db: Any, obj: dict[str, Any]) -> dict[str, Any]:
    from .subscription_service import upsert_subscription

    user_id = obj.get("external_reference") or _mp_metadata(obj).get("user_id")
    plan = _mp_plan_of(obj)
    preapproval_id = obj.get("id")
    if not user_id or not plan or not preapproval_id:
        return {"received": True, "ignored": True}
    status = "active" if str(obj.get("status")).lower() == "authorized" else "pending"
    upsert_subscription(
        db, user_id=user_id, provider="mercadopago", plan=plan, status=status,
        external_id=str(preapproval_id), external_customer_id=obj.get("payer_id"),
    )
    db.commit()
    return {"received": True, "subscription_id": str(preapproval_id), "status": status}


def _handle_authorized_payment(db: Any, obj: dict[str, Any]) -> dict[str, Any]:
    from .subscription_service import find_by_external, grant_subscription_credits

    preapproval_id = obj.get("preapproval_id")
    subscription = find_by_external(db, "mercadopago", str(preapproval_id)) if preapproval_id else None
    if subscription is None or str(obj.get("status")).lower() != "approved":
        return {"received": True, "ignored": True}
    credited = grant_subscription_credits(db, subscription, obj.get("id"))
    db.commit()
    return {"received": True, "credited": credited}


def handle_mercadopago_subscription_event(db: Any, event: dict[str, Any]) -> dict[str, Any]:
    event_type = _mp_subscription_event_type(event)
    if event_type in {"subscription_preapproval", "preapproval"}:
        obj = fetch_preapproval(str(_mp_data_id(event, None))) or {}
        return _handle_preapproval(db, obj)
    if event_type == "subscription_authorized_payment":
        obj = fetch_authorized_payment(str(_mp_data_id(event, None))) or {}
        return _handle_authorized_payment(db, obj)
    return {"received": True, "ignored": True}


def is_subscription_event(payload: dict[str, Any]) -> bool:
    return _mp_subscription_event_type(payload) in {
        "subscription_preapproval", "preapproval", "subscription_authorized_payment",
    }


def _mp_signature_parts(signature_header: str) -> tuple[str | None, str | None]:
    ts = None
    v1 = None
    for part in signature_header.split(","):
        if "=" not in part:
            continue
        key, value = part.split("=", 1)
        key = key.strip().lower()
        value = value.strip()
        if key == "ts":
            ts = value
        if key == "v1":
            v1 = value
    return ts, v1


def _mp_manifest(data_id: str | None, request_id: str | None, ts: str) -> str:
    did = data_id if data_id is not None else ""
    rid = request_id if request_id is not None else ""
    return f"id:{did};request-id:{rid};ts:{ts};"


def verify_mercadopago_signature(raw_body: bytes, signature_header: str | None, request_id: str | None = None, data_id: str | None = None, secret: str | None = None) -> bool:
    settings = _settings()
    if not secret:
        secret = settings.mercadopago_webhook_secret
    if not secret:
        return settings.app_env.strip().lower() != "production"
    if not signature_header:
        return False
    ts, v1 = _mp_signature_parts(signature_header)
    if not ts or not v1:
        return False
    manifest = _mp_manifest(data_id, request_id, ts)
    expected = hmac.new(secret.encode("utf-8"), manifest.encode("utf-8"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, v1)


# Aliases
verify_signature = verify_mercadopago_signature
verify_webhook_signature = verify_mercadopago_signature


def extract_mercadopago_event(raw_body: bytes) -> dict[str, Any]:
    try:
        return json.loads(raw_body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {}


def fetch_payment(payment_id: str) -> dict[str, Any] | None:
    settings = _settings()
    if not settings.mercadopago_access_token:
        return None
    try:
        response = requests.get(
            f"{MP_API}/v1/payments/{payment_id}",
            headers={"Authorization": f"Bearer {settings.mercadopago_access_token}"},
            timeout=30,
        )
        if response.status_code >= 400:
            return None
        return response.json()
    except Exception:
        return None


def _mp_payment_id(payload: dict[str, Any], data: dict[str, Any]) -> Any:
    payment_id = data.get("id") or payload.get("id") or payload.get("resource")
    if not (isinstance(payment_id, str) and "/" in payment_id):
        return payment_id
    return payment_id.rstrip("/").split("/")[-1]


def _mp_metadata(payload: dict[str, Any]) -> dict[str, Any]:
    metadata = payload.get("metadata")
    return metadata if isinstance(metadata, dict) else {}


def _mp_data(payload: dict[str, Any]) -> dict[str, Any]:
    data = payload.get("data")
    if isinstance(data, dict):
        return data
    return {}


def _mp_base_details(payload: dict[str, Any]) -> tuple[Any, Any, Any, dict[str, Any]]:
    data = _mp_data(payload)
    payment_id = _mp_payment_id(payload, data)
    metadata = _mp_metadata(payload)
    user_id = payload.get("user_id")
    if user_id is None:
        user_id = metadata.get("user_id")
    if user_id is None:
        user_id = payload.get("external_reference")
    plan = payload.get("plan")
    if plan is None:
        plan = metadata.get("plan")
    return user_id, plan, payment_id, metadata


def _mp_credits_from_metadata(metadata: dict[str, Any]) -> int | None:
    raw = metadata.get("credits")
    if raw is None:
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        return None


def _mp_apply_fetched_meta(user_id: Any, plan: Any, credits: int | None, fetched: dict[str, Any]) -> tuple[Any, Any, int | None]:
    ext_ref = fetched.get("external_reference")
    if ext_ref:
        user_id = ext_ref
    meta = _mp_metadata(fetched)
    if not plan:
        plan = meta.get("plan")
    fetched_credits = _mp_credits_from_metadata(meta)
    if fetched_credits is not None:
        credits = fetched_credits
    return user_id, plan, credits


def _mp_apply_fetched(user_id: Any, plan: Any, credits: int | None, fetched: dict[str, Any] | None) -> tuple[Any, Any, int | None]:
    if not fetched:
        return user_id, plan, credits
    if not _mp_status_ok(fetched):
        return user_id, plan, None
    return _mp_apply_fetched_meta(user_id, plan, credits, fetched)


def _mp_status_ok(fetched: dict[str, Any]) -> bool:
    return fetched.get("status") in (None, "approved")


def _mp_fallback_credits(credits: int | None, plan: Any) -> int | None:
    if credits is not None:
        return credits
    if not plan:
        return None
    try:
        return plan_credits(plan)
    except ValueError:
        return None


def get_payment_details(payload: dict[str, Any]) -> tuple[str | None, str | None, str | None, int | None]:
    user_id, plan, payment_id, metadata = _mp_base_details(payload)
    credits = _mp_credits_from_metadata(metadata)
    fetched = fetch_payment(str(payment_id)) if payment_id is not None else None
    user_id, plan, credits = _mp_apply_fetched(user_id, plan, credits, fetched)
    credits = _mp_fallback_credits(credits, plan)
    if fetched is not None and not _mp_status_ok(fetched):
        credits = None
    return user_id, plan, (str(payment_id) if payment_id is not None else None), credits


def _mp_status_approved(value: Any) -> bool:
    return str(value or "").lower() in {"approved", "paid", "success"}


def _mp_action_approved(payload: dict[str, Any]) -> bool:
    return str(payload.get("type", "")).lower() == "payment" and payload.get("action") in {"payment.created", "payment.updated"}


def _mp_data_status_approved(payload: dict[str, Any]) -> bool:
    data = payload.get("data")
    if not isinstance(data, dict):
        return False
    return _mp_status_approved(data.get("status"))


def is_payment_approved(payload: dict[str, Any]) -> bool:
    if _mp_status_approved(payload.get("status")):
        return True
    if _mp_action_approved(payload):
        return True
    if _mp_data_status_approved(payload):
        return True
    return False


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
    from sqlalchemy import select
    from ..models import CreditTransaction, Purchase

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
    from sqlalchemy import select

    user_uuid = _to_uuid(user_id)
    plan_id = normalize_plan(plan)
    credits = _resolve_credits(credits, plan_id)
    if payment_id is None:
        payment_key = ""
    else:
        payment_key = str(payment_id).strip()
    if not payment_key:
        raise ValueError("payment_id requerido")
    idempotency_key = f"purchase:mercadopago:{payment_key}"
    if _is_duplicate_payment(db, payment_key, idempotency_key):
        return {"credited": False, "duplicate": True, "payment_id": payment_key}
    _balance_update(db, user_uuid, credits, None)
    db.add(CreditTransaction(
        user_id=user_uuid, transaction_type="purchase", amount=credits,
        idempotency_key=idempotency_key,
    ))
    db.add(Purchase(
        user_id=user_uuid, provider="mercadopago", plan=plan_id, credits=credits,
        amount_cents=plan_price_cents(plan_id), currency=_settings().billing_currency,
        status="paid", external_id=payment_key, idempotency_key=idempotency_key,
    ))
    _commit_or_rollback(db)
    return {"credited": True, "duplicate": False, "payment_id": payment_key, "credits": credits}


def _mp_data_id(event: dict[str, Any], data_id: str | None) -> str | None:
    if data_id is not None:
        return data_id
    data = event.get("data") if isinstance(event.get("data"), dict) else {}
    data = data or {}
    value = data.get("id")
    return str(value) if value is not None else None


def _mp_missing(user_id: Any, plan: Any, payment_id: Any) -> bool:
    if user_id is None:
        return True
    if plan is None:
        return True
    if payment_id is None:
        return True
    return False


def _mp_should_ignore(user_id: Any, plan: Any, payment_id: Any, credits: int | None, event: dict[str, Any]) -> tuple[bool, dict[str, Any] | None]:
    if _mp_missing(user_id, plan, payment_id):
        return True, {"received": True, "ignored": True}
    if credits is not None:
        return False, None
    if is_payment_approved(event):
        return False, None
    fetched = fetch_payment(str(payment_id))
    if fetched is None:
        return False, None
    if not _mp_status_ok(fetched):
        return True, {"received": True, "ignored": True, "status": fetched.get("status")}
    return False, None


def _mp_prepare_event(raw_body: bytes, event: dict[str, Any] | None, data_id: str | None) -> tuple[dict[str, Any], str | None]:
    if event is None:
        event = extract_mercadopago_event(raw_body)
    data_id = _mp_data_id(event, data_id)
    return event, data_id


def handle_mercadopago_webhook(db: Any, raw_body: bytes, signature: str | None = None, request_id: str | None = None, data_id: str | None = None, event: dict[str, Any] | None = None) -> dict[str, Any]:
    if not verify_mercadopago_signature(raw_body, signature, request_id, data_id):
        raise PermissionError("Firma inválida")
    event, data_id = _mp_prepare_event(raw_body, event, data_id)
    if is_subscription_event(event):
        return handle_mercadopago_subscription_event(db, event)
    user_id, plan, payment_id, credits = get_payment_details(event)
    ignore, response = _mp_should_ignore(user_id, plan, payment_id, credits, event)
    if ignore:
        return response or {"received": True, "ignored": True}
    if credits is None:
        credits = plan_credits(plan)
    result = credit_payment(db, user_id, plan, payment_id, credits)
    return {"received": True, **result}


process_mercadopago_webhook = handle_mercadopago_webhook
process_mercadopago_event = handle_mercadopago_webhook
verify_webhook = verify_mercadopago_signature
create_checkout = create_checkout_preference
parse_event = extract_mercadopago_event