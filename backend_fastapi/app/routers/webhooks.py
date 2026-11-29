"""RunPod callback endpoint authenticated with an HMAC-SHA256 signature."""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
from typing import Any

from fastapi import APIRouter, HTTPException, Request, status

from ..config import get_settings
from ..deps import DbSession
from ..models import Job, JobStatus, Video
from ..services.runpod_service import RunPodError, _normalize_transcription_segments, _raise_for_job_failure
from ..services.credits_service import refund_job_credits

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/webhooks", tags=["webhooks"])


def _firma_recibida(request: Request) -> str | None:
    """Lee la firma admitida y elimina el prefijo opcional sha256=."""
    firma = request.headers.get("X-Runpod-Signature") or request.headers.get("X-Webhook-Signature")
    if not firma:
        return None
    firma = firma.strip()
    return firma.removeprefix("sha256=")


def _firma_valida(raw: bytes, firma: str | None, secret: str) -> bool:
    """Compara en tiempo constante la firma hexadecimal HMAC-SHA256."""
    if not firma:
        return False
    esperada = hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()
    try:
        return hmac.compare_digest(esperada, firma)
    except TypeError:
        return False


def _exigir_autenticidad(request: Request, raw: bytes) -> None:
    """Rechaza firmas inválidas; solo permite secret vacío fuera de producción."""
    settings = get_settings()
    secret = settings.runpod_webhook_secret.strip()
    if not secret and settings.app_env.strip().lower() != "production":
        logger.warning("RUNPOD_WEBHOOK_SECRET vacío: se acepta callback sin firma fuera de producción")
        return
    if not _firma_valida(raw, _firma_recibida(request), secret):
        logger.warning("webhook.firma_invalida path=%s", request.url.path)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Firma de webhook inválida")


def _obtener_job(db: Any, payload: dict[str, Any]) -> tuple[Any, Any]:
    """Busca el job referenciado por job_id o id; 404 si falta o no existe."""
    from .jobs import _normalizar_job_id

    raw_id = payload.get("job_id")
    if raw_id is None:
        raw_id = payload.get("id")
    if raw_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job no encontrado")
    try:
        job_id = _normalizar_job_id(str(raw_id))
        job = db.get(Job, job_id)
        if job is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job no encontrado")
        return job, job_id
    except Exception:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job no encontrado")


def _marcar_fallo(db: Any, job: Any, payload: dict[str, Any]) -> bool:
    """Marca FAILED si el helper de RunPod indica estado terminal de error."""
    try:
        _raise_for_job_failure(payload)
    except RunPodError as exc:
        job.status = JobStatus.FAILED.value
        job.error_message = str(exc)
        db.commit()
        refund_job_credits(db, job.id)
        return True
    return False


def _resultado_y_clips(payload: dict[str, Any]) -> tuple[dict[str, Any], list]:
    """Normaliza resultado/segmentos y obtiene los clips del callback."""
    from .jobs import _clips_del_resultado

    output = payload.get("output")
    if isinstance(output, list):
        result: dict[str, Any] = {"clips": output}
    elif isinstance(output, dict):
        result = output
    else:
        result = payload
    result["transcription_segments"] = _normalize_transcription_segments(
        result.get("transcription_segments", [])
    )
    return result, _clips_del_resultado(result)


def _es_completado(payload: dict[str, Any]) -> bool:
    return str(payload.get("status", "")).upper() in {"COMPLETED", "SUCCEEDED"}


def _callback_ya_aplicado(job: Any, payload: dict[str, Any]) -> bool:
    """Evita reprocesar callbacks duplicados (idempotencia básica)."""
    estado = str(getattr(job, "status", "") or "").lower()
    if _es_completado(payload):
        return estado == "completed"
    return estado in {"completed", "failed"}


def _require_video(db: Any, job: Any) -> Any:
    video = db.get(Video, job.video_id)
    if video is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Video asociado no encontrado")
    return video


def _aplicar_callback(db: Any, payload: dict[str, Any]) -> dict[str, bool]:
    """Persiste estados terminales y clips R2 luego de autenticar el callback."""
    from .jobs import _persistir_clips_r2

    job, job_id = _obtener_job(db, payload)
    if _callback_ya_aplicado(job, payload) or _marcar_fallo(db, job, payload):
        return {"received": True}
    if not _es_completado(payload):
        return {"received": True}
    video = _require_video(db, job)
    result, clips = _resultado_y_clips(payload)
    _persistir_clips_r2(db, video, result, clips, job_id)
    return {"received": True}


@router.post("/runpod", status_code=status.HTTP_202_ACCEPTED)
async def runpod_callback(request: Request, db: DbSession) -> dict[str, bool]:
    raw = await request.body()
    _exigir_autenticidad(request, raw)
    try:
        payload = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="JSON inválido") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="El payload debe ser un objeto JSON")
    return _aplicar_callback(db, payload)


def _stripe_signature(request: Request) -> str | None:
    signature = request.headers.get("Stripe-Signature")
    if signature is None:
        signature = request.headers.get("stripe-signature")
    return signature


def _stripe_payload(raw: bytes) -> dict[str, Any]:
    try:
        payload = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="JSON inválido") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="El payload debe ser un objeto JSON")
    return payload


@router.post("/stripe", status_code=status.HTTP_200_OK)
async def stripe_webhook(request: Request, db: DbSession) -> dict[str, Any]:
    from ..services.stripe_service import handle_stripe_webhook, verify_stripe_signature

    raw = await request.body()
    signature = _stripe_signature(request)
    if not verify_stripe_signature(raw, signature):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Firma de webhook inválida")
    payload = _stripe_payload(raw)
    try:
        return handle_stripe_webhook(db, raw, signature, payload)
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("stripe webhook error")
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


def _mp_payload(raw: bytes) -> dict[str, Any]:
    try:
        payload = json.loads(raw) if raw else {}
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="JSON inválido") from exc
    if not isinstance(payload, dict):
        return {}
    return payload


def _mp_headers(request: Request) -> tuple[str | None, str | None]:
    signature = request.headers.get("x-signature")
    if signature is None:
        signature = request.headers.get("X-Signature")
    request_id = request.headers.get("x-request-id")
    if request_id is None:
        request_id = request.headers.get("X-Request-Id")
    return signature, request_id


def _mp_data_id(payload: dict[str, Any], request: Request) -> str | None:
    data = payload.get("data")
    if not isinstance(data, dict):
        data = {}
    value = data.get("id")
    if value is not None:
        return str(value)
    value = request.query_params.get("id")
    if value is not None:
        return str(value)
    value = request.query_params.get("data.id")
    if value is None:
        return None
    return str(value)


@router.post("/mercadopago", status_code=status.HTTP_200_OK)
async def mercadopago_webhook(request: Request, db: DbSession) -> dict[str, Any]:
    from ..services.mercadopago_service import handle_mercadopago_webhook, verify_mercadopago_signature

    raw = await request.body()
    signature, request_id = _mp_headers(request)
    payload = _mp_payload(raw)
    data_id = _mp_data_id(payload, request)
    if not verify_mercadopago_signature(raw, signature, request_id, data_id):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Firma de webhook inválida")
    try:
        return handle_mercadopago_webhook(db, raw, signature, request_id, data_id, payload)
    except PermissionError as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("mercadopago webhook error")
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
