"""Tests del pin de versión de la Graph API de Meta (Issue #123)."""

from __future__ import annotations

import re

from backend_fastapi.app.services import meta_graph


def test_version_actual_es_soportada() -> None:
    assert re.fullmatch(r"v\d+\.\d+", meta_graph.META_GRAPH_VERSION)
    major = int(meta_graph.META_GRAPH_VERSION[1:].split(".")[0])
    assert major >= 23  # v18/v20, usadas antes, ya no aceptan POST


def test_graph_url_usa_la_version_central() -> None:
    version = meta_graph.META_GRAPH_VERSION
    assert meta_graph.graph_url("me") == f"https://graph.facebook.com/{version}/me"
    assert meta_graph.graph_url("/me") == meta_graph.graph_url("me")


def test_oauth_dialog_usa_la_version_central() -> None:
    version = meta_graph.META_GRAPH_VERSION
    assert meta_graph.META_OAUTH_DIALOG_URL.endswith(f"/{version}/dialog/oauth")
