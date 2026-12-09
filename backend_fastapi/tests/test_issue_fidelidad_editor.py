"""Tests de contrato de la Issue #1 (fidelidad al guardar en el editor).

Cubre el contrato modal React ↔ backend:
- GET /clips/{id}/retrim/options expone caption_styles, sfx_mood y los cues
  reales de Whisper (timings sin redistribuir).
- POST /clips/{id}/retrim prioriza subtitle_cues sobre subtitles_text: los
  timings enviados llegan intactos al render (el frontend los envía cuando el
  usuario no editó el texto).
- Un cue fuera del rango pedido da 422 sin consumir edición (el frontend
  clampea los cues a la ventana para cumplir este contrato).
- sfx_mood persista en tags._retrim y vuelve en options (roundtrip completo).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from _fixtures import make_clip, make_job, make_video

from backend_fastapi.app.routers import retrim as retrim_router
from backend_fastapi.app.services import retrim_service


def _seed(db: Any, user: Any, tmp_path: Path, **clip_overrides: Any) -> Any:
    source = tmp_path / "source.mp4"
    source.write_bytes(b"source-video")
    clip_file = tmp_path / "clip.mp4"
    clip_file.write_bytes(b"old-clip")
    video = make_video(user.id, filepath=str(source), file_path=str(source))
    job = make_job(
        video.id,
        result_metadata={"transcription_segments": [
            {
                "start": 10.0,
                "end": 20.0,
                "text": "hola mundo",
                "words": [
                    {"start": 10.2, "end": 10.7, "text": "hola"},
                    {"start": 11.0, "end": 11.5, "text": "mundo"},
                ],
            },
            {"start": 20.0, "end": 30.0, "text": "esto es clipsai"},
        ]},
    )
    clip = make_clip(
        job.id,
        video_id=video.id,
        storage_path=str(clip_file),
        start_time=10.0,
        end_time=45.0,
        **clip_overrides,
    )
    db.seed(video, job, clip)
    return clip


def _patch_pipeline(monkeypatch: pytest.MonkeyPatch, captured: list) -> None:
    """Probe determinista + render fake que captura el plan validado."""
    monkeypatch.setattr(retrim_router, "probe_duration", lambda _source: 120.0)

    def _fake_render(plan, output: Path) -> None:
        captured.append(plan)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"new-clip")

    monkeypatch.setattr(retrim_service, "_render_pipeline", _fake_render)


def test_options_expone_cues_estilos_y_sfx_por_defecto(client, db, user, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(retrim_router, "probe_duration", lambda _source: 120.0)
    clip = _seed(db, user, tmp_path)

    response = client.get(f"/clips/{clip.id}/retrim/options")

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["caption_styles"] == ["karaoke_yellow", "neon_green", "minimal_white"]
    assert body["caption_style_labels"] == {
        "karaoke_yellow": "Karaoke amarillo",
        "neon_green": "Neón verde",
        "minimal_white": "Minimal blanco",
    }
    assert body["sfx_mood"] == "transition"
    assert body["caption_animations"] == ["none", "word_pop", "karaoke"]
    assert body["default_caption_animation"] == "none"
    assert body["subtitles"] == [
        {
            "start": 10.0,
            "end": 20.0,
            "text": "hola mundo",
            "words": [
                {"start": 10.2, "end": 10.7, "text": "hola"},
                {"start": 11.0, "end": 11.5, "text": "mundo"},
            ],
        },
        {"start": 20.0, "end": 30.0, "text": "esto es clipsai", "words": None},
    ]
    assert body["subtitles_text"] == "hola mundo\nesto es clipsai"


def test_retrim_con_cues_preserva_timings_de_whisper(client, db, user, tmp_path, monkeypatch) -> None:
    captured: list = []
    _patch_pipeline(monkeypatch, captured)
    clip = _seed(db, user, tmp_path)

    response = client.post(
        f"/clips/{clip.id}/retrim",
        json={
            "start_time": 12.0,
            "end_time": 40.0,
            "subtitle_cues": [
                {"start": 12.0, "end": 20.0, "text": "hola mundo"},
                {"start": 20.0, "end": 30.0, "text": "esto es clipsai"},
            ],
        },
    )

    assert response.status_code == 200, response.text
    assert captured[0].cues == [
        {"start": 12.0, "end": 20.0, "text": "hola mundo"},
        {"start": 20.0, "end": 30.0, "text": "esto es clipsai"},
    ]


def test_retrim_prioriza_cues_sobre_texto_libre(client, db, user, tmp_path, monkeypatch) -> None:
    captured: list = []
    _patch_pipeline(monkeypatch, captured)
    clip = _seed(db, user, tmp_path)

    response = client.post(
        f"/clips/{clip.id}/retrim",
        json={
            "start_time": 12.0,
            "end_time": 40.0,
            "subtitles_text": "Texto libre que no debe redistribuirse si hay cues.",
            "subtitle_cues": [{"start": 12.0, "end": 20.0, "text": "hola mundo"}],
        },
    )

    assert response.status_code == 200, response.text
    assert captured[0].cues == [{"start": 12.0, "end": 20.0, "text": "hola mundo"}]


def test_cue_fuera_de_ventana_da_422_sin_consumir_edicion(client, db, user, tmp_path, monkeypatch) -> None:
    captured: list = []
    _patch_pipeline(monkeypatch, captured)
    clip = _seed(db, user, tmp_path)

    response = client.post(
        f"/clips/{clip.id}/retrim",
        json={
            "start_time": 12.0,
            "end_time": 40.0,
            "subtitle_cues": [{"start": 41.0, "end": 45.0, "text": "fuera de rango"}],
        },
    )

    assert response.status_code == 422, response.text
    assert "rango" in response.json()["detail"].lower()
    assert retrim_service.retrim_count(clip) == 0
    assert captured == []


def test_sfx_mood_persiste_y_vuelve_en_options(client, db, user, tmp_path, monkeypatch) -> None:
    captured: list = []
    _patch_pipeline(monkeypatch, captured)
    clip = _seed(db, user, tmp_path)

    response = client.post(
        f"/clips/{clip.id}/retrim",
        json={"start_time": 12.0, "end_time": 40.0, "render_config": {"sfx_mood": "impact"}},
    )

    assert response.status_code == 200, response.text
    assert clip.tags["_retrim"]["sfx_mood"] == "impact"

    options = client.get(f"/clips/{clip.id}/retrim/options")
    assert options.status_code == 200, options.text
    assert options.json()["sfx_mood"] == "impact"


def test_animacion_y_palabras_persisten_en_retrim(client, db, user, tmp_path, monkeypatch) -> None:
    captured: list = []
    _patch_pipeline(monkeypatch, captured)
    clip = _seed(db, user, tmp_path)
    cue_words = [
        {"start": 12.2, "end": 12.7, "text": "hola"},
        {"start": 13.0, "end": 13.4, "text": "mundo"},
    ]

    response = client.post(
        f"/clips/{clip.id}/retrim",
        json={
            "start_time": 12.0,
            "end_time": 40.0,
            "subtitle_cues": [{"start": 12.0, "end": 20.0, "text": "hola mundo", "words": cue_words}],
            "render_config": {"caption_animation": "word_pop"},
        },
    )

    assert response.status_code == 200, response.text
    assert captured[0].config.caption_animation == "word_pop"
    assert captured[0].cues[0]["words"] == cue_words
    assert clip.tags["_retrim"]["caption_animation"] == "word_pop"
    options = client.get(f"/clips/{clip.id}/retrim/options")
    assert options.json()["default_caption_animation"] == "word_pop"


def test_options_sfx_mood_invalido_cae_a_transition(client, db, user, tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(retrim_router, "probe_duration", lambda _source: 120.0)
    clip = _seed(db, user, tmp_path, tags={"_retrim": {"count": 1, "sfx_mood": "boom"}})

    response = client.get(f"/clips/{clip.id}/retrim/options")

    assert response.status_code == 200, response.text
    assert response.json()["sfx_mood"] == "transition"
