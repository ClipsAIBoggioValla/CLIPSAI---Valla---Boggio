"""Issue #2 — Hook robusto en re-trims y manejo claro de duración.

Sin FFmpeg real: se mockea `probe_duration` y el pipeline de render, con el
patrón de los tests de la Issue #121 (`_fixtures` + client/db/user).
"""

from __future__ import annotations

import uuid
from pathlib import Path
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from _fixtures import make_clip, make_job, make_video

from backend.core.schemas import RenderConfig
from backend_fastapi.app.routers import retrim as retrim_router
from backend_fastapi.app.services import ffmpeg_service, retrim_service


def _seed(db, user, tmp_path: Path, start: float = 10.0, end: float = 45.0, **clip_overrides):
    source = tmp_path / "source.mp4"
    source.write_bytes(b"source-video")
    clip_file = tmp_path / "clip.mp4"
    clip_file.write_bytes(b"old-clip")
    video = make_video(user.id, filepath=str(source), file_path=str(source))
    job = make_job(
        video.id,
        result_metadata={"transcription_segments": [{"start": 10, "end": 20, "text": "hola mundo"}]},
    )
    clip = make_clip(
        job.id,
        video_id=video.id,
        storage_path=str(clip_file),
        start_time=start,
        end_time=end,
        **clip_overrides,
    )
    db.seed(video, job, clip)
    return video, job, clip


def _patch_probe(monkeypatch, duration: float = 120.0) -> None:
    monkeypatch.setattr(retrim_router, "probe_duration", lambda _source: duration)


def _capture_render(monkeypatch, captured: dict) -> None:
    def _fake_render(plan, output: Path) -> None:
        captured["plan"] = plan
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"new-clip")

    monkeypatch.setattr(retrim_service, "_render_pipeline", _fake_render)


def _hooked_tags(start: float, end: float) -> dict:
    return {"hook": {"applied": True, "mode": "teaser", "start": start, "end": end}}


def _plan(tmp_path: Path, hook=None) -> retrim_service.RetrimPlan:
    source = tmp_path / "source.mp4"
    source.write_bytes(b"src")
    return retrim_service.RetrimPlan(
        source=source,
        start=10.0,
        end=20.0,
        cues=[{"start": 10.0, "end": 12.0, "text": "hola"}],
        hook=hook,
        config=RenderConfig(),
        title="Clip",
    )


# ---------------------------------------------------------------- unidades


def test_hook_solapa() -> None:
    assert retrim_service._hook_solapa((10.0, 15.0), 12.0, 40.0) is True
    assert retrim_service._hook_solapa((10.0, 15.0), 14.8, 40.0) is False
    assert retrim_service._hook_solapa((10.0, 15.0), 30.0, 60.0) is False


def test_hook_for_window_solo_con_solape() -> None:
    clip = make_clip(uuid.uuid4(), tags=_hooked_tags(10.0, 15.0))
    assert retrim_service.hook_for_window(clip, 10.0, 45.0) == (10.0, 15.0)
    assert retrim_service.hook_for_window(clip, 14.8, 40.0) is None
    assert retrim_service.hook_for_window(clip, 30.0, 60.0) is None
    assert retrim_service.hook_for_window(make_clip(uuid.uuid4(), tags={}), 10.0, 45.0) is None


def test_validate_hook_band_422_claro() -> None:
    retrim_service.validate_hook_band(30.0, (10.0, 15.0))
    retrim_service.validate_hook_band(70.0, None)
    for duration in (6.0, 65.0):
        with pytest.raises(HTTPException) as exc:
            retrim_service.validate_hook_band(duration, (10.0, 15.0))
        assert exc.value.status_code == 422
        assert "teaser" in exc.value.detail
        assert "15-60" in exc.value.detail


def test_constantes_de_banda_compartidas() -> None:
    assert (ffmpeg_service.CLIP_DUR_MIN, ffmpeg_service.CLIP_DUR_MAX) == (15.0, 60.0)
    with pytest.raises(ValueError, match="15-60"):
        ffmpeg_service._exigir_rangos_hook(5.0, 70.0, 0.0, 5.0)


def test_render_pipeline_traduce_valueerror_a_422(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(retrim_service, "_render_trimmed", Mock(side_effect=ValueError("rango inválido")))
    with pytest.raises(HTTPException) as exc:
        retrim_service._render_pipeline(_plan(tmp_path), tmp_path / "out.mp4")
    assert exc.value.status_code == 422
    assert "rango inválido" in exc.value.detail


# ---------------------------------------------------------------- endpoint


def test_retrim_conserva_teaser_si_hook_sigue_dentro(client, db, user, tmp_path, monkeypatch) -> None:
    _patch_probe(monkeypatch)
    captured = {}
    _capture_render(monkeypatch, captured)
    _video, _job, clip = _seed(db, user, tmp_path, tags=_hooked_tags(10.0, 15.0))

    response = client.post(f"/clips/{clip.id}/retrim", json={"start_time": 10.0, "end_time": 40.0})

    assert response.status_code == 200, response.text
    assert captured["plan"].hook == (10.0, 15.0)
    assert clip.tags["hook"]["applied"] is True


def test_retrim_omite_teaser_si_hook_queda_fuera(client, db, user, tmp_path, monkeypatch) -> None:
    _patch_probe(monkeypatch)
    captured = {}
    _capture_render(monkeypatch, captured)
    _video, _job, clip = _seed(db, user, tmp_path, tags=_hooked_tags(10.0, 15.0))

    response = client.post(f"/clips/{clip.id}/retrim", json={"start_time": 30.0, "end_time": 60.0})

    assert response.status_code == 200, response.text
    assert captured["plan"].hook is None
    assert clip.tags["hook"]["applied"] is False
    assert clip.tags["_render"] == "ass"
    assert clip.tags["has_hook"] is False


def test_retrim_omite_teaser_con_solape_minimo(client, db, user, tmp_path, monkeypatch) -> None:
    _patch_probe(monkeypatch)
    captured = {}
    _capture_render(monkeypatch, captured)
    _video, _job, clip = _seed(db, user, tmp_path, tags=_hooked_tags(10.0, 15.0))

    response = client.post(f"/clips/{clip.id}/retrim", json={"start_time": 14.8, "end_time": 40.0})

    assert response.status_code == 200, response.text
    assert captured["plan"].hook is None
    assert clip.tags["hook"]["applied"] is False


@pytest.mark.parametrize(
    ("start", "end"),
    [(12.0, 18.0), (10.0, 75.0)],
)
def test_retrim_422_claro_cuando_el_teaser_exige_15_60(
    client, db, user, tmp_path, monkeypatch, start, end
) -> None:
    _patch_probe(monkeypatch)
    _video, _job, clip = _seed(db, user, tmp_path, tags=_hooked_tags(10.0, 15.0))

    response = client.post(f"/clips/{clip.id}/retrim", json={"start_time": start, "end_time": end})

    assert response.status_code == 422
    detail = response.json()["detail"]
    assert "teaser" in detail
    assert "15-60" in detail
    assert retrim_service.retrim_count(clip) == 0


def test_retrim_valueerror_de_ffmpeg_devuelve_422(client, db, user, tmp_path, monkeypatch) -> None:
    _patch_probe(monkeypatch)
    monkeypatch.setattr(
        retrim_service.ffmpeg_service,
        "build_hook_clip",
        Mock(side_effect=ValueError("Hook [10.0, 115.0] fuera de duración de video")),
    )
    _video, _job, clip = _seed(db, user, tmp_path, tags=_hooked_tags(10.0, 15.0))

    response = client.post(f"/clips/{clip.id}/retrim", json={"start_time": 10.0, "end_time": 40.0})

    assert response.status_code == 422
    assert "Hook" in response.json()["detail"]
    assert retrim_service.retrim_count(clip) == 0


def test_retrim_options_has_hook_refleja_la_ventana_actual(client, db, user, tmp_path, monkeypatch) -> None:
    _patch_probe(monkeypatch)
    _v1, _j1, dentro = _seed(db, user, tmp_path, tags=_hooked_tags(10.0, 15.0))
    _v2, _j2, fuera = _seed(db, user, tmp_path, start=30.0, end=60.0, tags=_hooked_tags(10.0, 15.0))

    dentro_resp = client.get(f"/clips/{dentro.id}/retrim/options")
    fuera_resp = client.get(f"/clips/{fuera.id}/retrim/options")

    assert dentro_resp.status_code == 200
    assert fuera_resp.status_code == 200
    assert dentro_resp.json()["has_hook"] is True
    assert fuera_resp.json()["has_hook"] is False
