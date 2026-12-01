"""Regresión de configuración persistida en re-render y toggles de clips."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import Mock

from _fixtures import FakeSession, make_clip, make_job, make_video

from backend.core.schemas import RenderConfig
from backend_fastapi.app.routers import clips as clips_router
from backend_fastapi.app.routers import jobs as jobs_router
from backend_fastapi.app.routers import retrim as retrim_router
from backend_fastapi.app.services import ass_generator, retrim_service


def test_config_con_persistidos_mezcla_y_respeta_watermark_desactivado(tmp_path: Path) -> None:
    logo = tmp_path / "brand.png"
    logo.write_bytes(b"logo")
    clip = make_clip(
        None,
        tags={"_retrim": {"caption_style": "neon_green", "watermark_path": str(logo), "sfx_mood": "impact"}},
    )
    config = retrim_service.config_con_persistidos(clip, RenderConfig(resolution="720x1280"))

    assert config.caption_style == "neon_green"
    assert config.watermark is True
    assert config.watermark_path == str(logo)
    assert config.sfx_mood == "impact"
    assert config.resolution == "720x1280"

    clip.tags["_retrim"]["watermark_path"] = None
    disabled = retrim_service.config_con_persistidos(
        clip, RenderConfig(watermark=True, watermark_path=str(logo))
    )
    assert disabled.watermark is False
    assert disabled.watermark_path is None


def test_config_legacy_retrim_reutiliza_valores_persistidos(tmp_path: Path) -> None:
    logo = tmp_path / "brand.png"
    logo.write_bytes(b"logo")
    clip = make_clip(
        None,
        tags={"_retrim": {"caption_style": "minimal_white", "watermark_path": str(logo), "sfx_mood": "impact"}},
    )
    body = retrim_router.RetrimRequest(start_time=10, end_time=30)

    config = body.effective_config(clip)

    assert config.caption_style == "minimal_white"
    assert config.watermark is True
    assert config.watermark_path == str(logo)
    assert config.sfx_mood == "impact"


def test_re_render_pasa_config_persistida_y_toggles_no_borran_retrim(
    tmp_path: Path, monkeypatch
) -> None:
    source = tmp_path / "source.mp4"
    source.write_bytes(b"source")
    logo = tmp_path / "brand.png"
    logo.write_bytes(b"logo")
    monkeypatch.setenv("CLIPSAI_BRAND_ASSETS_DIR", str(tmp_path))
    video = make_video(None, filepath=str(source))
    job = make_job(
        video.id,
        result_metadata={"render_config": {"caption_style": "karaoke_yellow", "resolution": "720x1280"}},
    )
    retrim_meta = {"caption_style": "neon_green", "watermark_path": str(logo), "sfx_mood": "impact"}
    clip = make_clip(job.id, video_id=video.id, tags={"_retrim": retrim_meta, "social_copy": {"keep": True}})
    db = FakeSession()
    db.seed(video, job, clip)
    captured = {}

    def render(*args, **kwargs):
        captured["args"] = args
        captured["config"] = kwargs["render_config"]
        return str(tmp_path / "rendered.mp4"), {"render": "cut", "ass_applied": False}

    monkeypatch.setattr(jobs_router, "_render_clip_with_ass_and_hook", render)

    clips_router._ejecutar_re_render(db, clip.id, enable_ass=False, enable_hook=False)

    assert captured["config"].caption_style == "neon_green"
    assert captured["config"].watermark is True
    assert captured["config"].watermark_path == str(logo)
    assert captured["config"].sfx_mood == "impact"
    assert captured["config"].resolution == "720x1280"
    assert clip.tags["_retrim"] == retrim_meta
    assert clip.tags["ass"] == {"applied": False, "style": "neon_green"}
    assert clip.tags["has_ass"] is False
    assert clip.tags["has_hook"] is False
    assert clip.tags["social_copy"] == {"keep": True}


def test_renderer_aplica_estilo_ass_y_sfx_del_render_config(tmp_path: Path, monkeypatch) -> None:
    source = tmp_path / "source.mp4"
    source.write_bytes(b"source")
    storage = tmp_path / "clips"
    storage.mkdir()
    generated_ass = Mock(return_value=None)
    cut = Mock()
    monkeypatch.setattr(jobs_router, "STORAGE_CLIPS_DIR", storage)
    monkeypatch.setattr(jobs_router, "_generar_ass", generated_ass)
    monkeypatch.setattr(jobs_router, "_cortar_clip_intermedio", cut)
    monkeypatch.setattr(jobs_router, "_exigir_trimmed_valido", lambda _path: None)
    monkeypatch.setattr(jobs_router, "_reframar_y_quemar", lambda *args: None)
    monkeypatch.setattr(jobs_router, "_logear_probe_reframe", lambda _path: None)

    jobs_router._render_clip_with_ass_and_hook(
        str(source), 10, 30, [{"start": 10, "end": 15, "text": "hola"}], None,
        make_job(None).id, 0, "Clip", render_config=RenderConfig(caption_style="neon_green", sfx_mood="impact"),
    )

    assert generated_ass.call_args.kwargs["style"] == ass_generator.ass_style_for("neon_green")
    assert cut.call_args.args[-1] == "impact"
