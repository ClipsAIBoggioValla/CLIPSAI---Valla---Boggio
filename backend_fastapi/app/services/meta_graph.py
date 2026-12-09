"""Versión única de la Graph API de Meta (Issue #123).

Meta publica una versión nueva por año y deja de aceptar POST en las versiones
vencidas. Tener la versión en un solo lugar evita que `instagram_service.py` y
`publish_service.py` queden en versiones distintas o desactualizadas.

Se puede sobreescribir con `META_GRAPH_VERSION` (por ejemplo, para volver a una
versión anterior si una actualización introduce un cambio incompatible).
"""

from __future__ import annotations

import os
import re

DEFAULT_META_GRAPH_VERSION = "v27.0"
_VERSION_RE = re.compile(r"^v\d+\.\d+$")


def _resolver_version() -> str:
    """Versión válida del entorno o la default soportada."""
    raw = os.getenv("META_GRAPH_VERSION", DEFAULT_META_GRAPH_VERSION).strip()
    if _VERSION_RE.match(raw):
        return raw
    return DEFAULT_META_GRAPH_VERSION


META_GRAPH_VERSION = _resolver_version()
META_GRAPH_BASE_URL = f"https://graph.facebook.com/{META_GRAPH_VERSION}"
META_OAUTH_DIALOG_URL = f"https://www.facebook.com/{META_GRAPH_VERSION}/dialog/oauth"


def graph_url(path: str) -> str:
    """URL de la Graph API para un path relativo (sin barra inicial)."""
    return f"{META_GRAPH_BASE_URL}/{path.lstrip('/')}"
