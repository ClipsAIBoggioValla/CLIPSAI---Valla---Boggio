"""Entrypoint de la aplicacion FastAPI (Backend #1)."""

from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware

import logging
import os
import re
from typing import Any

from .config import get_settings
from .core.logging_security import install_redaction_filter, redact_detail
from .core.security_middleware import allowed_hosts, security_middleware
from .database import Base, engine, migration_engine
from .routers import auth, billing, clips, export, jobs, metrics, publish, retrim, sample, social_auth, stats, stream as publish_stream, subtitles, users, videos, webhooks

logger = logging.getLogger(__name__)
install_redaction_filter()

from .models import Clip, CreditTransaction, Job, Purchase, SocialAccount, Usuario, Video  # noqa: F401 — registra modelos para create_all

_settings = get_settings()


from .core.cors import (  # noqa: E402
    CORS_HEADERS as _CORS_HEADERS,
    CORS_METHODS as _CORS_METHODS,
    CORS_ORIGIN_REGEX as _CORS_ORIGIN_REGEX,
    CORS_ORIGINS as _CORS_ORIGINS,
    build_cors_origins as _build_cors_origins,
    origin_is_allowed as _origin_is_allowed,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Arranque: migraciones idempotentes y limpieza de storage; luego sirve la app."""
    _migrar_esquema()

    # Limpieza de emergencia al arrancar: evita que el storage efímero (/tmp/clipsai
    # o STORAGE_DIR) crezca sin control entre reinicios del contenedor.
    _limpiar_storage_inicio()

    yield


def _ejecutar_con_error(conn: Any, sql: str) -> None:
    """Ejecuta una sentencia SQL ignorando errores (best-effort)."""
    from sqlalchemy import text

    try:
        conn.execute(text(sql))
    except Exception:
        pass


def _agregar_columnas(conn: Any) -> None:
    """Columnas faltantes en videos, jobs, clips, usuarios y social_accounts."""
    from sqlalchemy import text

    if conn.dialect.name == "sqlite":
        _migrar_creditos(conn)
        _migrar_admins(conn)
        conn.commit()
        return

    conn.execute(text("ALTER TABLE videos ADD COLUMN IF NOT EXISTS transcription_filepath VARCHAR;"))
    conn.execute(text("ALTER TABLE videos ADD COLUMN IF NOT EXISTS transcript TEXT;"))
    conn.execute(text("ALTER TABLE videos ADD COLUMN IF NOT EXISTS duration_seconds DOUBLE PRECISION;"))
    conn.execute(text("ALTER TABLE jobs ADD COLUMN IF NOT EXISTS result_metadata JSONB;"))
    conn.execute(text("ALTER TABLE jobs ADD COLUMN IF NOT EXISTS error_message TEXT;"))
    conn.execute(text("ALTER TABLE jobs ADD COLUMN IF NOT EXISTS progress INTEGER DEFAULT 0;"))
    # Asegurar CHECK progress 0-100 si no existe
    conn.execute(text("DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='chk_jobs_progress') THEN ALTER TABLE jobs ADD CONSTRAINT chk_jobs_progress CHECK (progress >= 0 AND progress <= 100); END IF; END $$;"))
    conn.execute(text("ALTER TABLE clips ADD COLUMN IF NOT EXISTS video_id UUID;"))
    conn.execute(text("ALTER TABLE clips ADD COLUMN IF NOT EXISTS score DOUBLE PRECISION;"))
    conn.execute(text("ALTER TABLE clips ADD COLUMN IF NOT EXISTS tags JSONB;"))
    conn.execute(text("ALTER TABLE clips ADD COLUMN IF NOT EXISTS status VARCHAR(50) DEFAULT 'ready';"))
    conn.execute(text("ALTER TABLE clips ADD COLUMN IF NOT EXISTS updated_at TIMESTAMPTZ DEFAULT CURRENT_TIMESTAMP;"))
    conn.execute(text("ALTER TABLE clips ADD COLUMN IF NOT EXISTS error_log TEXT;"))
    conn.execute(text("ALTER TABLE clips ADD COLUMN IF NOT EXISTS published_platform VARCHAR(50);"))
    conn.execute(text("ALTER TABLE clips ADD COLUMN IF NOT EXISTS social_post_id VARCHAR(255);"))
    conn.execute(text("ALTER TABLE clips ADD COLUMN IF NOT EXISTS social_post_url TEXT;"))
    conn.execute(text("ALTER TABLE clips ADD COLUMN IF NOT EXISTS published_at TIMESTAMPTZ;"))
    conn.execute(text("ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS avatar_url VARCHAR(500);"))
    conn.execute(text("ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS theme_preference VARCHAR(20) DEFAULT 'dark';"))
    conn.execute(text("ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS token_version INTEGER DEFAULT 0;"))
    _migrar_creditos(conn)
    _migrar_admins(conn)
    conn.execute(text("ALTER TABLE social_accounts ADD COLUMN IF NOT EXISTS account_name VARCHAR(255);"))
    _migrar_purchases(conn)


def _preparar_restricciones(conn: Any) -> None:
    """Recrea los CHECK de jobs y clips (drop best-effort + create)."""
    from sqlalchemy import text

    if conn.dialect.name == "sqlite":
        return

    _ejecutar_con_error(conn, "ALTER TABLE jobs DROP CONSTRAINT IF EXISTS chk_jobs_status;")
    _ejecutar_con_error(conn, "ALTER TABLE jobs DROP CONSTRAINT IF EXISTS chk_jobs_stats;")
    conn.execute(
        text(
            "DO $$ BEGIN "
            "IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='chk_jobs_status') THEN "
            "ALTER TABLE jobs ADD CONSTRAINT chk_jobs_status "
            "CHECK (lower(status) IN ('pending','processing','completed','failed')); "
            "END IF; END $$;"
        )
    )
    _ejecutar_con_error(conn, "ALTER TABLE clips DROP CONSTRAINT IF EXISTS chk_clips_publication_status;")
    conn.execute(
        text(
            "DO $$ BEGIN "
            "IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='chk_clips_publication_status') THEN "
            "ALTER TABLE clips ADD CONSTRAINT chk_clips_publication_status "
            "CHECK (lower(publication_status) IN ('draft','scheduled','published','failed','not_published','publishing')); "
            "END IF; END $$;"
        )
    )
    _ejecutar_con_error(conn, "ALTER TABLE clips DROP CONSTRAINT IF EXISTS chk_clips_social_network;")
    conn.execute(
        text(
            "DO $$ BEGIN "
            "IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname='chk_clips_social_network') THEN "
            "ALTER TABLE clips ADD CONSTRAINT chk_clips_social_network "
            "CHECK (social_network IS NULL OR lower(social_network) IN ('tiktok','youtube_shorts','instagram_reels','youtube','instagram')); "
            "END IF; END $$;"
        )
    )
    conn.commit()


def _jobs_en_processing(db: Any) -> list[Any]:
    """Jobs en 'processing', con búsqueda case-insensitive de respaldo."""
    # Buscar jobs en processing (case-insensitive por si quedó PROCESSING)
    interrupted_jobs = db.query(Job).filter(Job.status == "processing").all()
    if not interrupted_jobs:
        from sqlalchemy import func

        interrupted_jobs = db.query(Job).filter(func.lower(Job.status) == "processing").all()
    return interrupted_jobs


def _revertir_sesion(db: Any) -> None:
    """Rollback best-effort de la sesión."""
    try:
        db.rollback()
    except Exception:
        pass


def _marcar_jobs_huerfanos() -> None:
    """Limpieza automática de Jobs huérfanos al iniciar (evita processing infinito tras reinicio)."""
    from .database import SessionLocal

    db = SessionLocal()
    try:
        interrupted_jobs = _jobs_en_processing(db)
        if interrupted_jobs:
            for job in interrupted_jobs:
                job.status = "failed"
                job.error_message = "Proceso interrumpido por reinicio del servidor."
            db.commit()
            from .services.credits_service import refund_job_credits

            for job in interrupted_jobs:
                refund_job_credits(db, job.id)
            logger.info("Se marcaron %s trabajos huérfanos como 'failed'.", len(interrupted_jobs))
        else:
            logger.info("No hay trabajos huérfanos en 'processing'.")
    except Exception as e:
        logger.error("Error al limpiar jobs huérfanos: %s", e)
        _revertir_sesion(db)
    finally:
        db.close()


def _migrar_esquema() -> None:
    """Migraciones idempotentes y limpieza de huérfanos si hay base de datos.

    Usa el engine owner (migration_engine) para DDL; el runtime usa el rol
    limitado (engine) cuando APP_DATABASE_URL está configurado.
    """
    from .database import DB_AVAILABLE, engine, migration_engine

    ddl_engine = migration_engine or engine
    if not (DB_AVAILABLE and ddl_engine):
        logger.warning("Database not available. Skipping migrations and running in API-only mode.")
        return

    Base.metadata.create_all(bind=ddl_engine)

    with ddl_engine.connect() as conn:
        _agregar_columnas(conn)
        _preparar_restricciones(conn)
    # --- Limpieza automática de Jobs huérfanos al iniciar (evita processing infinito tras reinicio) ---
    try:
        _marcar_jobs_huerfanos()
    except Exception as e:
        logger.error("Error al limpiar jobs huérfanos: %s", e)


def _migrar_creditos(conn: Any) -> None:
    """Migra balance, exenciones aprobadas y ledger idempotentemente."""
    from sqlalchemy import func, inspect, text, update
    from .services.credits_policy import CREDITS_EXEMPT_EMAILS

    def _marcar_cuentas_exentas() -> None:
        conn.execute(update(Usuario).where(
            func.lower(func.trim(Usuario.email)).in_(CREDITS_EXEMPT_EMAILS)
        ).values(credits_exempt=True))

    if conn.dialect.name == "sqlite":
        columns = {column["name"] for column in inspect(conn).get_columns("usuarios")}
        if "credits_balance" not in columns:
            conn.execute(text("ALTER TABLE usuarios ADD COLUMN credits_balance INTEGER NOT NULL DEFAULT 0"))
        if "credits_exempt" not in columns:
            conn.execute(text("ALTER TABLE usuarios ADD COLUMN credits_exempt BOOLEAN NOT NULL DEFAULT FALSE"))
        _marcar_cuentas_exentas()
        CreditTransaction.__table__.create(bind=conn, checkfirst=True)
        return
    conn.execute(text("ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS credits_balance INTEGER NOT NULL DEFAULT 0"))
    conn.execute(text("ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS credits_exempt BOOLEAN NOT NULL DEFAULT FALSE"))
    _marcar_cuentas_exentas()
    if conn.dialect.name == "postgresql":
        CreditTransaction.__table__.create(bind=conn, checkfirst=True)
        # El trial no tiene job y el tipo `purchase` se agregó después del DDL original.
        # Sin esto, un CHECK viejo rechaza el registro y el endpoint lo reporta como email duplicado.
        conn.execute(text("ALTER TABLE credit_transactions ALTER COLUMN job_id DROP NOT NULL"))
        conn.execute(text("ALTER TABLE credit_transactions DROP CONSTRAINT IF EXISTS chk_credit_transactions_type"))
        conn.execute(text(
            "ALTER TABLE credit_transactions ADD CONSTRAINT chk_credit_transactions_type "
            "CHECK (transaction_type IN ('free_trial', 'usage', 'refund', 'purchase')) NOT VALID"
        ))


def _migrar_admins(conn: Any) -> None:
    """Agrega el indicador de privilegios sin promover cuentas por email."""
    from sqlalchemy import inspect, text

    if conn.dialect.name == "sqlite":
        columns = {column["name"] for column in inspect(conn).get_columns("usuarios")}
        if "is_admin" not in columns:
            conn.execute(text("ALTER TABLE usuarios ADD COLUMN is_admin BOOLEAN NOT NULL DEFAULT FALSE"))
        return
    conn.execute(text("ALTER TABLE usuarios ADD COLUMN IF NOT EXISTS is_admin BOOLEAN NOT NULL DEFAULT FALSE"))


def _migrar_purchases(conn: Any) -> None:
    """Crea la tabla purchases idempotentemente."""
    from sqlalchemy import inspect, text

    if conn.dialect.name == "sqlite":
        Purchase.__table__.create(bind=conn, checkfirst=True)
        return
    Purchase.__table__.create(bind=conn, checkfirst=True)


def _limpiar_storage_inicio() -> None:
    """Limpieza de emergencia de storage al arrancar (best-effort, no fatal)."""
    try:
        from .services.storage_cleanup import cleanup_storage

        freed_bytes = cleanup_storage()  # usa STORAGE_DIR/STORAGE_PATH o /tmp/clipsai
        logger.info("[STARTUP] Storage cleanup: liberó %.2f MB", freed_bytes / (1024 * 1024))
    except Exception as cleanup_err:
        logger.warning("[STARTUP] Storage cleanup falló (non-fatal): %s", cleanup_err)


app = FastAPI(
    title=_settings.app_name,
    version="0.1.0",
    description=(
        "Backend FastAPI de clipsai — autenticacion (Issue 3) + videos/jobs (Issue 4). "
        "Se conecta a la Postgres dockerizada de la Issue 1."
    ),
    lifespan=lifespan,
    redirect_slashes=False,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=_CORS_ORIGINS,
    allow_origin_regex=_CORS_ORIGIN_REGEX,
    allow_credentials=True,
    allow_methods=_CORS_METHODS,
    allow_headers=_CORS_HEADERS,
    expose_headers=["X-Request-ID"],
)
app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts())
app.middleware("http")(security_middleware)


@app.middleware("http")
async def handle_options_preflight(request, call_next):  # type: ignore[no-untyped-def]
    if request.method == "OPTIONS":
        from fastapi.responses import Response

        response = Response(status_code=200)
        origin = request.headers.get("origin", "")
        if _origin_is_allowed(origin):
            response.headers["Access-Control-Allow-Origin"] = origin
            response.headers["Access-Control-Allow-Credentials"] = "true"
        response.headers["Access-Control-Allow-Methods"] = ", ".join(_CORS_METHODS)
        response.headers["Access-Control-Allow-Headers"] = ", ".join(_CORS_HEADERS)
        response.headers["Access-Control-Expose-Headers"] = "X-Request-ID"
        response.headers["Vary"] = "Origin"
        return response
    return await call_next(request)

app.include_router(auth.router)
app.include_router(billing.router)
# Alias compat: si frontend dispara /login sin prefijo /auth (evita 404 preflight)
from fastapi import APIRouter as _CompatAPIRouter, Depends as _DependsCompat

from .deps import get_db as _get_db_compat
from .schemas import Token as _TokenCompat, UsuarioCreate as _UsuarioCreateCompat, UsuarioLogin as _UsuarioLoginCompat, UsuarioRead as _UsuarioReadCompat

_compat_auth = _CompatAPIRouter(tags=["auth-compat"])

@_compat_auth.post("/login", response_model=_TokenCompat, include_in_schema=False)
def _login_alias(payload: _UsuarioLoginCompat, request: Request, response: Response, db=_DependsCompat(_get_db_compat)):  # type: ignore
    from .routers.auth import login as _auth_login, _verificar_rate_limit_auth

    _verificar_rate_limit_auth(request)
    return _auth_login(payload, db, request, response)

@_compat_auth.post("/registro", response_model=_UsuarioReadCompat, status_code=201, include_in_schema=False)
def _registro_alias(payload: _UsuarioCreateCompat, request: Request, db=_DependsCompat(_get_db_compat)):  # type: ignore
    from .routers.auth import registro as _auth_registro, _verificar_rate_limit_auth

    _verificar_rate_limit_auth(request)
    return _auth_registro(payload, db, request)

app.include_router(_compat_auth)
app.include_router(social_auth.router, prefix="/auth/social", tags=["Social Auth"])
app.include_router(videos.router)
app.include_router(videos.upload_url_router)
app.include_router(sample.router)
app.include_router(jobs.router)
app.include_router(webhooks.router)
app.include_router(export.router)
app.include_router(metrics.router)
app.include_router(clips.router)
app.include_router(retrim.router)
app.include_router(stats.router)
app.include_router(subtitles.router)
# Montar antes de publish.router: este router implementa el SSE compatible con EventSource (?token=).
app.include_router(publish_stream.router)
# El router publish aún declara una implementación SSE anterior; evitar duplicar la ruta pública.
publish.router.routes[:] = [
    route
    for route in publish.router.routes
    if not (
        getattr(route, "path", None) == "/clips/{clip_id}/publish-stream"
        and "GET" in (getattr(route, "methods", None) or set())
    )
]
app.include_router(publish.router)
app.include_router(users.router)
app.include_router(users.router, prefix="/api")


@app.exception_handler(StarletteHTTPException)
async def _http_exception_redactado(request: Request, exc: StarletteHTTPException):
    """Redacta tokens/URLs sensibles en cualquier HTTPException."""
    headers = dict(exc.headers or {})
    request_id = getattr(request.state, "request_id", "")
    if request_id:
        headers.setdefault("X-Request-ID", request_id)
    return JSONResponse(status_code=exc.status_code, content={"detail": redact_detail(exc.detail)}, headers=headers)


@app.exception_handler(Exception)
async def _error_interno(request: Request, exc: Exception):
    """No expone stack traces ni rutas internas en producción."""
    request_id = getattr(request.state, "request_id", "")
    logger.error("unhandled method=%s path=%s request_id=%s tipo=%s", request.method, request.url.path, request_id, type(exc).__name__)
    return JSONResponse(status_code=500, content={"detail": "Error interno"}, headers={"X-Request-ID": request_id})


@app.on_event("startup")
async def log_routes():
    for route in app.routes:
        logger.info("RUTA REGISTRADA: %s %s", getattr(route, 'methods', None), route.path)


@app.get("/health", tags=["infra"], summary="Healthcheck simple")
def health() -> dict[str, str]:
    return {"status": "ok"}
