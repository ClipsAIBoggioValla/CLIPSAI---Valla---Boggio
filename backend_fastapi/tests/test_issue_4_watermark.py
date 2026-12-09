from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from backend.core.schemas import RenderConfig
from backend_fastapi.app.services import ffmpeg_service, retrim_service, watermark_service


def _png_bytes() -> bytes:
    return b"\x89PNG\r\n\x1a\n" + b"valid-image-payload"


def test_upload_assets_are_user_scoped_and_return_only_safe_refs(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("CLIPSAI_BRAND_ASSETS_DIR", str(tmp_path))
    created = watermark_service.store_asset("user-a", "logo.png", "image/png", _png_bytes())

    assert set(created) == {"id", "name"}
    assert watermark_service.list_assets("user-a") == [{"id": created["id"], "name": f"{created['id']}.png"}]
    assert watermark_service.resolve_asset("user-a", created["id"]).is_relative_to(tmp_path / "user-a")
    with pytest.raises(HTTPException) as error:
        watermark_service.resolve_asset("user-b", created["id"])
    assert error.value.status_code == 404


def test_upload_rejects_mime_extension_size_and_invalid_reference(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("CLIPSAI_BRAND_ASSETS_DIR", str(tmp_path))
    with pytest.raises(HTTPException):
        watermark_service.store_asset("user-a", "logo.png", "image/jpeg", _png_bytes())
    with pytest.raises(HTTPException):
        watermark_service.store_asset("user-a", "logo.png", "image/png", b"not an image")
    with pytest.raises(HTTPException):
        watermark_service.store_asset("user-a", "logo.png", "image/png", b"\x89PNG\r\n\x1a\n" + b"x" * watermark_service.MAX_WATERMARK_BYTES)
    with pytest.raises(HTTPException):
        watermark_service.resolve_asset("user-a", "../outside.png")


def test_authenticated_watermark_upload_and_listing(client, auth_header, tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("CLIPSAI_BRAND_ASSETS_DIR", str(tmp_path))
    uploaded = client.post(
        "/clips/watermarks",
        headers=auth_header,
        files={"image": ("logo.png", _png_bytes(), "image/png")},
    )
    assert uploaded.status_code == 201
    assert set(uploaded.json()) == {"id", "name"}
    listed = client.get("/clips/watermarks", headers=auth_header)
    assert listed.status_code == 200
    assert listed.json()[0]["id"] == uploaded.json()["id"]


def test_initial_and_retrim_share_overlay_parameters() -> None:
    config = RenderConfig(watermark_position="top_left", watermark_scale=0.25, watermark_opacity=0.8)
    initial = ffmpeg_service.build_watermark_filter(1080, 1920, config.watermark_position, config.watermark_scale, config.watermark_opacity)
    retrim = retrim_service._overlay_filter(1080, 1920, 30, config)

    assert initial.split("overlay=", 1)[1] == retrim.split("overlay=", 1)[1]


def test_retrim_persists_overlay_configuration() -> None:
    clip = SimpleNamespace(tags={"_retrim": {
        "watermark_asset_id": "5f7c4c6a-4a43-4efb-8ddb-e83c28cbe822",
        "watermark_path": "/brand/user/logo.png",
        "watermark_position": "top_right",
        "watermark_scale": 0.3,
        "watermark_opacity": 0.45,
    }})

    config = retrim_service.config_con_persistidos(clip, RenderConfig())

    assert config.watermark is True
    assert config.watermark_asset_id == clip.tags["_retrim"]["watermark_asset_id"]
    assert config.watermark_position == "top_right"
    assert config.watermark_scale == 0.3
    assert config.watermark_opacity == 0.45
