"""Router de autenticacion: registro, login y ruta protegida /me."""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from typing import Annotated

from fastapi import Depends

from ..deps import CurrentUser, DbSession
from ..models import Usuario
from ..services.credits_service import grant_free_trial
from ..schemas import Token, UsuarioCreate, UsuarioLogin, UsuarioRead
from ..security import create_access_token, hash_password, verify_password
from ..core.security.rate_limiter import RateLimitExceeded, RateLimiter
from ..core.session import clear_session_cookie, set_session_cookie

router = APIRouter(prefix="/auth", tags=["auth"])
_auth_limiter = RateLimiter(max_requests=5, window_seconds=60)
logger = logging.getLogger(__name__)


def _es_email_duplicado(exc: IntegrityError) -> bool:
    """True solo si el IntegrityError es por el índice único del email."""
    detalle = f"{getattr(exc, 'orig', '')} {exc}".lower()
    return "email" in detalle and ("unique" in detalle or "duplicate" in detalle)


# --- Helpers ---------------------------------------------------------------

def _verificar_rate_limit_auth(request: Request) -> None:
    if getattr(request.state, "auth_rate_limit_checked", False):
        return
    client_key = f"auth:{request.client.host if request.client else 'unknown'}"
    try:
        _auth_limiter.check(client_key)
    except RateLimitExceeded as exc:
        raise HTTPException(status_code=429, detail="Límite de 5 solicitudes por minuto excedido") from exc
    request.state.auth_rate_limit_checked = True


def _autenticar(db, email: str, password: str) -> Usuario:
    """Valida credenciales y devuelve el Usuario, o levanta 401."""
    usuario = db.execute(select(Usuario).where(Usuario.email == email)).scalar_one_or_none()

    # Comparacion generica para no filtrar si el email existe o no
    # (evita user-enumeration attacks).
    if usuario is None or not verify_password(password, usuario.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Credenciales invalidas",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return usuario


# --- Endpoints -------------------------------------------------------------

@router.post(
    "/registro",
    response_model=UsuarioRead,
    status_code=status.HTTP_201_CREATED,
    summary="Registrar un nuevo usuario",
)
def registro(payload: UsuarioCreate, db: DbSession, request: Request) -> Usuario:
    """Crea un usuario nuevo si el email no esta tomado."""
    _verificar_rate_limit_auth(request)
    # Chequeo previo — mas amigable que atrapar el IntegrityError.
    existe = db.execute(select(Usuario.id).where(Usuario.email == payload.email)).first()
    if existe is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="El email ya esta registrado",
        )

    usuario = Usuario(
        id=uuid.uuid4(),
        email=payload.email,
        hashed_password=hash_password(payload.password),
        full_name=payload.full_name,
        is_admin=False,
    )
    try:
        db.add(usuario)
        # Insertar el usuario antes del ledger: el trial referencia usuarios.id.
        db.flush()
        grant_free_trial(db, usuario)
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if _es_email_duplicado(exc):
            # Race condition: otro request registró el mismo email entre el SELECT y el COMMIT.
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="El email ya esta registrado",
            ) from exc
        logger.exception("Error de integridad creando usuario")
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="No se pudo crear la cuenta. Revisa el log del servidor.",
        ) from exc

    db.refresh(usuario)
    return usuario


@router.post(
    "/login",
    response_model=Token,
    summary="Login con JSON (email + password)",
)
def login(payload: UsuarioLogin, db: DbSession, request: Request, response: Response) -> Token:
    """Login para clientes que envian JSON; setea cookie HttpOnly."""
    _verificar_rate_limit_auth(request)
    usuario = _autenticar(db, payload.email, payload.password)
    token = create_access_token(subject=usuario.id, token_version=getattr(usuario, "token_version", 0))
    set_session_cookie(response, token)
    return Token(access_token=token)


@router.post(
    "/login/form",
    response_model=Token,
    summary="Login OAuth2 (form-urlencoded) — util para Swagger 'Authorize'",
)
def login_form(
    form: Annotated[OAuth2PasswordRequestForm, Depends()],
    db: DbSession,
    request: Request,
    response: Response,
) -> Token:
    """Login compatible con `OAuth2PasswordRequestForm` de FastAPI.

    Usa `username` (que en este dominio es el email) y `password` como
    `application/x-www-form-urlencoded`.
    """
    _verificar_rate_limit_auth(request)
    usuario = _autenticar(db, form.username, form.password)
    token = create_access_token(subject=usuario.id, token_version=getattr(usuario, "token_version", 0))
    set_session_cookie(response, token)
    return Token(access_token=token)


@router.post("/logout", summary="Cerrar sesión y limpiar cookie HttpOnly")
def logout(response: Response) -> dict[str, str]:
    clear_session_cookie(response)
    return {"detail": "Sesión cerrada"}


@router.get(
    "/me",
    response_model=UsuarioRead,
    summary="Datos del usuario autenticado (requiere Bearer token)",
)
def me(current_user: CurrentUser) -> Usuario:
    """Ruta protegida de prueba: retorna el usuario del token."""
    return current_user
