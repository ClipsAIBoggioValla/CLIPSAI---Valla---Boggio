"""Cobertura de los stubs del paquete desacoplado `backend/` (tracks + security + handler).

Son módulos diseñados para funcionar sin FFmpeg ni keys: se testean con mocks
de subprocess/requests/sys.modules. Sin PostgreSQL ni red.
"""

from __future__ import annotations

import asyncio
import base64
import os
import sys
import tempfile
import types
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock, patch

import pytest

from backend.core.schemas import (
    AudioFeatures,
    AutopilotJob,
    RenderConfig,
    ScheduledPost,
    TranscriptData,
    ViralClipCandidate,
    WordToken,
)


def _transcript(n_words: int = 12, raw: str = "consulta") -> TranscriptData:
    words = [WordToken(word=f"w{i}", start=i * 0.5, end=i * 0.5 + 0.5) for i in range(n_words)]
    return TranscriptData(video_id="vid-1", language="es", words=words, raw_text=raw)


def _viral_report() -> dict[str, Any]:
    """El schema exige estas 5 claves en el reporte del candidato."""
    return {
        "clarity": 85,
        "emotional_trigger": "revelación",
        "hook_strength": 90,
        "trend_alignment": 80,
        "viral_reason": "giro inesperado que retiene",
    }


def _candidate(size_hint: float = 20.0) -> ViralClipCandidate:
    return ViralClipCandidate(
        clip_id="clip-1",
        start_time=0.0,
        end_time=size_hint,
        score=80,
        headline="Momento revelador",
        viral_report=_viral_report(),
    )


def _audio() -> AudioFeatures:
    return AudioFeatures(video_id="vid-1", duration_seconds=60.0, events=[], viral_moments=[])


# ---------------------------------------------------------------- schemas


class TestSchemas:
    def test_transcript_y_words(self) -> None:
        tr = _transcript()
        assert tr.words[1].word == "w1"

    def test_score_fuera_de_rango_rechazado(self) -> None:
        # el schema no clampea: score > 100 es ValidationError explícito
        with pytest.raises(Exception):
            ViralClipCandidate(
                clip_id="c", start_time=1, end_time=10, score=150,
                headline="titulo largo", viral_report=_viral_report(),
            )
        valido = ViralClipCandidate(
            clip_id="c", start_time=1, end_time=10, score=100,
            headline="otro titulo", viral_report=_viral_report(),
        )
        assert valido.score == 100

    def test_headline_minimo(self) -> None:
        with pytest.raises(Exception):
            ViralClipCandidate(clip_id="c", start_time=0, end_time=5, score=1, headline="x")

    def test_scheduled_post(self) -> None:
        post = ScheduledPost(
            clip_id="c1", platforms=["tiktok"], scheduled_at="2026-01-01", caption="hola"
        )
        assert post.platforms == ["tiktok"]

    def test_autopilot_job_default(self) -> None:
        job = AutopilotJob(job_id="j1", video_id="v1")
        assert job.status == "pending"
        assert job.candidates == []


# ---------------------------------------------------------------- interfaces


class TestInterfaces:
    def test_absractas_no_se_instatian(self) -> None:
        from backend.core.interfaces import ITranscriber, IViralityEngine

        with pytest.raises(TypeError):
            ITranscriber()
        with pytest.raises(TypeError):
            IViralityEngine()

    def test_fakes_cumplen_contrato(self) -> None:
        from backend.core.interfaces import IPublisher

        class Fake(IPublisher):
            async def publish(self, clip_path: str, post: ScheduledPost) -> dict:
                return {}

            async def schedule(self, post: ScheduledPost) -> str:
                return "ok"

        fake = Fake()
        assert isinstance(fake, IPublisher)


# ---------------------------------------------------------------- ssrf_guard


class TestSSRFGuard:
    _DNS_PUBLICA = [((2, 1, 0, "", ("8.8.8.8", 0)))]  # getaddrinfo -> ip pública

    def test_url_publica_valida(self, monkeypatch) -> None:
        from unittest.mock import patch as _patch

        from backend.core.security import ssrf_guard as sg

        # Sin red real: resolviendo a una IP pública el hostname es válido.
        with _patch.object(sg.socket, "getaddrinfo", lambda *a, **k: self._DNS_PUBLICA):
            assert (
                sg.validate_url("https://media.example.com/video.mp4")
                == "https://media.example.com/video.mp4"
            )

    def test_scheme_invalido(self) -> None:
        from backend.core.security import ssrf_guard as sg

        with pytest.raises(sg.SSRFError, match="Scheme not allowed"):
            sg.validate_url("ftp://media.example.com/x")

    def test_hostname_bloqueado(self) -> None:
        from backend.core.security import ssrf_guard as sg

        with pytest.raises(sg.SSRFError):
            sg.validate_url("http://localhost/video.mp4")
        with pytest.raises(sg.SSRFError):
            sg.validate_url("http://metadata.google.internal/")

    def test_ip_de_metadatos_bloqueada(self) -> None:
        from backend.core.security import ssrf_guard as sg

        with pytest.raises(sg.SSRFError):
            sg.validate_url("http://169.254.169.254/latest/meta-data/")

    def test_dns_fallido(self, monkeypatch) -> None:
        import socket

        from backend.core.security import ssrf_guard as sg

        calls = Mock(side_effect=socket.gaierror("dns"))
        monkeypatch.setattr(sg.socket, "getaddrinfo", calls)
        with pytest.raises(sg.SSRFError, match="DNS resolution failed"):
            sg.validate_url("https://media.example.com/x")

    def test_hostname_con_ip_privada_resuelta(self, monkeypatch) -> None:
        from backend.core.security import ssrf_guard as sg

        infos = [(2, 1, 0, "", ("10.0.0.5", 0))]
        monkeypatch.setattr(sg.socket, "getaddrinfo", lambda *a, **k: infos)
        with pytest.raises(sg.SSRFError, match="Resolved IP blocked"):
            sg.validate_url("https://media.example.com/x")

    def test_assert_safe_url_delega(self, monkeypatch) -> None:
        from unittest.mock import patch as _patch

        from backend.core.security import ssrf_guard as sg

        with _patch.object(sg.socket, "getaddrinfo", lambda *a, **k: self._DNS_PUBLICA):
            assert sg.assert_safe_url("https://media.example.com/x") is None

    # ------------------------------------------------------ issue #112 (nuevos)

    @pytest.mark.parametrize(
        "url",
        [
            "http://127.0.0.1/video.mp4",
            "http://10.0.0.5/video.mp4",
            "http://172.16.0.9/video.mp4",
            "http://192.168.1.5/video.mp4",
        ],
    )
    def test_ip_directa_privada_bloqueada(self, url: str, monkeypatch) -> None:
        from backend.core.security import ssrf_guard as sg

        # Sin red real: el DNS mockeado resuelve el hostname literal a sí mismo.
        monkeypatch.setattr(sg.socket, "getaddrinfo", lambda h, *a, **k: [((2, 1, 0, "", (h, 0)))])
        with pytest.raises(sg.SSRFError, match="Resolved IP blocked"):
            sg.validate_url(url)

    @pytest.mark.parametrize(
        "url",
        ["ftp://media.example.com/x", "file:///etc/passwd", "gopher://media.example.com/x", "javascript:alert(1)"],
    )
    def test_esquemas_invalidos(self, url: str) -> None:
        from backend.core.security import ssrf_guard as sg

        with pytest.raises(sg.SSRFError, match="Scheme not allowed"):
            sg.validate_url(url)

    @pytest.mark.parametrize(
        "ip",
        ["127.0.0.1", "10.1.2.3", "172.16.5.5", "192.168.0.9", "169.254.169.254", "::1", "fe80::1"],
    )
    def test_is_ip_blocked_bloquea_rangos_privados(self, ip: str) -> None:
        from backend.core.security import ssrf_guard as sg

        assert sg.is_ip_blocked(ip) is True

    @pytest.mark.parametrize("ip", ["8.8.8.8", "1.1.1.1"])
    def test_is_ip_blocked_permite_publicas(self, ip: str) -> None:
        from backend.core.security import ssrf_guard as sg

        assert sg.is_ip_blocked(ip) is False

    def test_imds_literal_se_bloquea_antes_de_dns(self, monkeypatch) -> None:
        from backend.core.security import ssrf_guard as sg

        # El chequeo por literal corre ANTES de resolver DNS: si se llegara a
        # llamar getaddrinfo, este mock hace fallar el test.
        monkeypatch.setattr(sg.socket, "getaddrinfo", Mock(side_effect=AssertionError("no debe resolverse")))
        with pytest.raises(sg.SSRFError, match="IMDS"):
            sg.validate_url(f"http://169.254.169.254/latest/meta-data/")


# ---------------------------------------------------------------- rate_limiter


class TestRateLimiter:
    def test_excede_y_libera_ventana(self, monkeypatch) -> None:
        import time

        from backend.core.security.rate_limiter import RateLimiter

        reloj = [1000.0]
        monkeypatch.setattr(time, "time", lambda: reloj[0])

        limiter = RateLimiter(max_requests=2, window_seconds=10)
        limiter.check("k")
        limiter.check("k")
        with pytest.raises(Exception):
            limiter.check("k")  # excedido dentro de la ventana

        reloj[0] += 20
        limiter.check("k")  # ventana expirada -> no levanta

    def test_quota_diaria(self, monkeypatch) -> None:
        from backend.core.security.rate_limiter import MinutesQuota, QuotaExceeded

        quota = MinutesQuota(max_minutes_per_day=10)
        quota.consume("user", 9.0)
        with pytest.raises(QuotaExceeded):
            quota.consume("user", 2.0)
        assert quota.remaining("user") == pytest.approx(1.0)


# ---------------------------------------------------------------- storage_guard


class TestStorageGuard:
    def test_roundtrip_presign(self, monkeypatch) -> None:
        from backend.core.security.storage_guard import generate_presigned_url, verify_presigned_url

        monkeypatch.setenv("STORAGE_SIGN_KEY", "clave-de-test-fija-32bytes-0000000000")
        url = generate_presigned_url("vid/clips/a.mp4", expires_in=3600)
        assert "expires=" in url and "sig=" in url
        assert verify_presigned_url(url, "vid/clips/a.mp4") is True
        assert verify_presigned_url(url, "vid/clips/otro.mp4") is False

    def test_url_firmada_expirada(self, monkeypatch) -> None:
        from backend.core.security.storage_guard import generate_presigned_url, verify_presigned_url

        monkeypatch.setenv("STORAGE_SIGN_KEY", "clave-de-test-fija-32bytes-0000000000")
        url = generate_presigned_url("key/a.mp4", expires_in=-1)
        assert verify_presigned_url(url, "key/a.mp4") is False

    def test_url_invalida_es_falsa(self, monkeypatch) -> None:
        from backend.core.security.storage_guard import verify_presigned_url

        monkeypatch.setenv("STORAGE_SIGN_KEY", "clave-de-test-fija-32bytes-0000000000")
        assert verify_presigned_url("https://x/?sig=truchas&expires=123", "key/a.mp4") is False


# ---------------------------------------------------------------- vault


class TestVault:
    def test_roundtrip_aes_con_clave_fija(self) -> None:
        from backend.core.security.vault import decrypt_token, encrypt_token

        clave = b"\x00" * 32
        token = encrypt_token("access-token-secreto", key=clave)
        assert decrypt_token(token, key=clave) == "access-token-secreto"

    def test_fallback_sin_crypto_is_determinista(self, monkeypatch) -> None:
        from backend.core.security import vault

        monkeypatch.setattr(vault, "_HAS_CRYPTO", False)  # camino fallback (sin AESGCM)
        fallback = base64.b64encode(b"vault:plano").decode()
        assert vault.decrypt_token(fallback) == "plano"
        cifrado = vault.encrypt_token("otro")
        assert vault.decrypt_token(cifrado) == "otro"


# ---------------------------------------------------------------- core schemas consumers (tracks)


class TestTrackA:
    def test_stt_transcribe_con_mock_e_incluye_seed(self, monkeypatch) -> None:
        from backend.track_a.transcription import stt as stt_module

        fake_words = [{"word": "uno", "start": 0.0, "end": 0.4}, {"word": "dos", "start": 0.4, "end": 0.8}]

        class FakeLegacy:
            async def transcribir_video(self, path: str) -> list[dict]:
                return fake_words

        legacy = types.ModuleType("whisper_transcriber")
        legacy.transcribir_video = FakeLegacy().transcribir_video
        with patch.dict(sys.modules, {"whisper_transcriber": legacy}):
            transcript = asyncio.run(stt_module.WhisperTranscriber().transcribe("/x/v.mp4", "es"))
        assert transcript.video_id == "stub"
        assert [w.word for w in transcript.words] == ["uno", "dos"]

    def test_stt_seed_si_legacy_falla(self, monkeypatch) -> None:
        from backend.track_a.transcription import stt as stt_module

        legacy = types.ModuleType("whisper_transcriber")
        async def rompida(_path):
            raise RuntimeError("sin modelo")

        legacy.transcribir_video = rompida
        with patch.dict(sys.modules, {"whisper_transcriber": legacy}):
            transcript = asyncio.run(stt_module.WhisperTranscriber().transcribe("/x/v.mp4"))
        assert transcript.words[0].word == "hola"

    def test_analyzer_con_modulo_mock(self, monkeypatch) -> None:
        from backend.track_a.audio import analyzer as analyzer_module

        legacy = types.ModuleType("audio_analyzer")
        legacy.analizar_audio = Mock(return_value=[{"tipo": "grito", "momento": 3.0}])
        with patch.dict(sys.modules, {"audio_analyzer": legacy}):
            features = asyncio.run(analyzer_module.AudioAnalyzer().analyze("/x/v.mp4", "vid-9"))
        assert features.video_id == "vid-9"
        assert features.events == [{"tipo": "grito", "momento": 3.0}]

    def test_ingestion_validacion_y_move(self, tmp_path) -> None:
        from backend.track_a.ingestion.service import IngestionService

        origen = tmp_path / "clip.mp4"
        origen.write_bytes(b"video")
        transcript = tmp_path / "subs.txt"
        transcript.write_text("0:00 hola", encoding="utf-8")

        svc = IngestionService(upload_dir=str(tmp_path / "uploads"))
        video_id = asyncio.run(svc.ingest(str(origen), "clip.mp4", str(transcript)))
        assert len(video_id) == 36  # uuid4
        assert (tmp_path / "uploads" / f"{video_id}.mp4").exists()

    def test_ingestion_400_extensiones_malas(self, tmp_path) -> None:
        from backend.track_a.ingestion.service import IngestionService

        svc = IngestionService(upload_dir=str(tmp_path / "uploads"))
        with pytest.raises(ValueError, match="video"):
            asyncio.run(svc.ingest(str(tmp_path / "x.exe"), "x.exe"))
        # transcript invalido
        vid_ok = tmp_path / "clip2.mp4"
        vid_ok.write_bytes(b"v")
        transcript_mal = tmp_path / "subs.bin"
        transcript_mal.write_bytes(b"1")
        with pytest.raises(ValueError, match="transcript"):
            asyncio.run(svc.ingest(str(vid_ok), "clip2.mp4", str(transcript_mal)))

    def test_ingestion_video_excede_max(self, tmp_path, monkeypatch) -> None:
        from backend.track_a.ingestion import service as ingestion_service

        monkeypatch.setattr(ingestion_service, "MAX_BYTES", 8)
        svc = ingestion_service.IngestionService(upload_dir=str(tmp_path / "uploads"))
        grande = tmp_path / "grande.mp4"
        grande.write_bytes(b"v" * 64)
        with pytest.raises(ValueError, match="500MB"):
            asyncio.run(svc.ingest(str(grande), "grande.mp4"))


class TestTrackB:
    def test_ffmpeg_renderer_delega_con_ruta_y_config(self, monkeypatch) -> None:
        from backend.track_b.rendering.ffmpeg import FFmpegRenderer
        from backend.track_b.rendering import ffmpeg as track_renderer

        out = "storage/renders/salida.mp4"
        llamada = {}

        async def render(video_path, candidate, config, transcript, output_dir, output_path):
            llamada.update(video=video_path, config=config, transcript=transcript, output=output_path)
            return output_path

        monkeypatch.setattr(track_renderer, "render_clip", render)
        assert asyncio.run(FFmpegRenderer().render("/v.mp4", _candidate(), _transcript(), RenderConfig(), out)) == out
        assert llamada["video"] == "/v.mp4" and llamada["output"] == out

    def test_mock_publisher_publishers_y_schedule(self) -> None:
        from backend.track_b.publishing.scheduler import MockPublisher

        pub = MockPublisher()
        post = ScheduledPost(clip_id="c9", platforms=["tiktok", "youtube"], scheduled_at="2026-01-01T00:00:00", caption="hi")
        resultado = asyncio.run(pub.publish("/tmp/clip.mp4", post))
        assert resultado["status"] == "published"
        assert set(resultado["platforms"]) == {"tiktok", "youtube"}
        assert "scheduled:c9:2026-01-01T00:00:00" in asyncio.run(pub.schedule(post))

    def test_words_to_ass_estilo_y_fallback(self, tmp_path) -> None:
        from backend.track_b.rendering.captions import STYLE_MAP, words_to_ass, write_ass

        transcripto = _transcript()
        contenido = words_to_ass(transcripto, style="karaoke_yellow")
        assert "[Script Info]" in contenido
        assert "Dialogue" in contenido and "W3" in contenido

        # estilo desconocido -> fallback silencioso al default
        fallback = words_to_ass(transcripto, style="estilo_inexistente")
        assert "W0" in fallback

        destino = tmp_path / "salida.ass"
        assert write_ass(transcripto, str(destino)) == str(destino)
        assert STYLE_MAP["minimal_white"] != STYLE_MAP["karaoke_yellow"]


# ---------------------------------------------------------------- services (wrappers)


class TestServicesWrappers:
    def test_loudnorm_filter_args(self) -> None:
        from backend.services.audio_processor.processor import loudnorm_filter_args

        args = asyncio.run(loudnorm_filter_args())
        assert args[0] == "-filter:a"
        assert args[1].startswith("loudnorm=I=-14.0:TP=-1.5:LRA=11.0")

    def test_normalize_audio_fallback_silencioso(self, monkeypatch) -> None:
        from backend.services.audio_processor import processor as proc
        from backend.track_a.audio import analyzer as analyzer_module

        class Reventado:
            async def analyze(self, *a: Any, **k: Any) -> AudioFeatures:
                raise RuntimeError("sin librosa")

        monkeypatch.setattr(analyzer_module, "AudioAnalyzer", Reventado)
        features = asyncio.run(proc.normalize_audio("/v.mp4", "vid-fallback"))
        assert features.video_id == "vid-fallback"
        assert features.duration_seconds == 0.0
        assert features.events == []

    def test_normalize_audio_via_analyzer_mock(self, monkeypatch) -> None:
        from backend.services.audio_processor import processor as proc
        from backend.track_a.audio import analyzer as analyzer_module

        esperado = AudioFeatures(video_id="vid-ok", duration_seconds=90.0, events=[{"x": 1}])

        class Bien:
            async def analyze(self, *a: Any, **k: Any) -> AudioFeatures:
                return esperado

        monkeypatch.setattr(analyzer_module, "AudioAnalyzer", Bien)
        features = asyncio.run(proc.normalize_audio("/v.mp4", "vid-ok"))
        assert features is esperado

    def test_transcribe_stub_servicios(self, monkeypatch) -> None:
        from backend.services.transcription import stt as stt_services

        class FakeWhisper:
            async def transcribe(self, path: str, language: str = "es"):
                return _transcript()

        monkeypatch.setattr(
            __import__("backend.track_a.transcription.stt", fromlist=["WhisperTranscriber"]),
            "WhisperTranscriber",
            FakeWhisper,
        )
        transcripto = asyncio.run(stt_services.transcribe_stub("/v.mp4", "vid-envuelto"))
        assert transcripto.video_id == "vid-envuelto"
        assert transcripto.language == "es"

    def test_ingest_upload_validaciones(self, tmp_path, monkeypatch) -> None:
        from backend.services.ingestion import service as services_ingestion

        with pytest.raises(ValueError, match="no soportada"):
            asyncio.run(services_ingestion.ingest_upload(str(tmp_path / "x.exe"), "x.exe"))

        monkeypatch.setattr(services_ingestion, "MAX_BYTES", 8)
        grande = tmp_path / "grande.mp4"
        grande.write_bytes(b"v" * 32)
        with pytest.raises(ValueError, match="excede 500MB"):
            asyncio.run(services_ingestion.ingest_upload(str(grande), "grande.mp4"))

    def test_ingest_upload_happy(self, tmp_path, monkeypatch) -> None:
        from backend.services.ingestion import service as services_ingestion

        upload_dir = tmp_path / "subidas"
        uploads = tmp_path / "origen"
        uploads.mkdir()
        video = uploads / "v.mp4"
        video.write_bytes(b"contenido")
        video_id = asyncio.run(
            services_ingestion.ingest_upload(str(video), "v.mp4", upload_dir=str(upload_dir))
        )
        assert len(video_id) == 36
        assert (upload_dir / f"{video_id}.mp4").exists()

    def test_ingest_ytdlp_propaga_ssrf_y_reporta_stub(self, monkeypatch) -> None:
        from backend.core.security.ssrf_guard import SSRFError
        from backend.services.ingestion import service as services_ingestion

        monkeypatch.setattr(services_ingestion, "validate_url", Mock(side_effect=SSRFError("blocked")))
        with pytest.raises(SSRFError):
            asyncio.run(services_ingestion.ingest_ytdlp("http://localhost/x"))

        # con URL ok pero yt_dlp no instalable -> RuntimeError descriptivo
        monkeypatch.setattr(services_ingestion, "validate_url", lambda u: u)
        with patch.dict(sys.modules, {"yt_dlp": None}):
            with pytest.raises(RuntimeError, match="yt-dlp no instalado"):
                asyncio.run(services_ingestion.ingest_ytdlp("https://youtu.be/abc"))

    def test_social_publisher_mock_scheduler(self) -> None:
        from backend.services.social_publish.publisher import MockPublisher, SocialScheduler

        scheduler = SocialScheduler(publisher=MockPublisher())
        post = ScheduledPost(clip_id="c1", platforms=["tiktok"], scheduled_at="2026-01-01T09:00", caption="cap")
        programado = asyncio.run(scheduler.schedule_post(post))
        assert programado is post
        assert scheduler.list_scheduled() == [post]
        assert scheduler.get_by_clip("c1") == [post]
        resultado = asyncio.run(scheduler.publish_now("/tmp/c1.mp4", post))
        assert resultado["status"] == "published"
        assert resultado["platforms"] == "tiktok"

    def test_captions_estilos_distintos(self, tmp_path) -> None:
        from backend.services.video_editor.captions import words_to_ass, write_ass

        transcripto = _transcript()
        amarillo = words_to_ass(transcripto, style="karaoke_yellow")
        minimal = wordos = words_to_ass(transcripto, style="minimal_white")
        assert amarillo != minimal
        assert write_ass(transcripto, str(tmp_path / "s.ass")) == str(tmp_path / "s.ass")


class TestRenderer:
    def _run_mock(self, module):
        def side_effect(cmd, **kwargs):
            last = Path(str(cmd[-1]))
            last.parent.mkdir(parents=True, exist_ok=True)
            last.write_bytes(b"mp4")
            return Mock(returncode=0, stdout=b"", stderr=b"")

        return patch.object(module.subprocess, "run", Mock(side_effect=side_effect))

    def test_render_happy(self, tmp_path) -> None:
        from backend.services.video_editor import renderer

        config = RenderConfig()
        with self._run_mock(renderer):
            out = asyncio.run(
                renderer.render_clip(
                    str(tmp_path / "inexistente.mp4"),
                    _candidate(20.0),
                    config,
                    _transcript(),
                    output_dir=str(tmp_path / "renders"),
                )
            )
        assert out.endswith("clip-1.mp4")

    def test_render_validaciones(self) -> None:
        from backend.services.video_editor import renderer

        config = RenderConfig()

        with pytest.raises(ValueError, match="debe ser > start_time"):
            asyncio.run(renderer.render_clip(None, _candidate(0.0), config))

        with pytest.raises(ValueError, match="fuera de rango 5-90s"):
            asyncio.run(renderer.render_clip(None, _candidate(120.0), config))

    def test_watermark_renderconfig_true_y_false(self, tmp_path) -> None:
        from backend.services.video_editor import renderer

        logo = tmp_path / "logo.png"
        logo.write_bytes(b"logo")
        marcado = RenderConfig(watermark=True, watermark_path=str(logo))
        desactivado = RenderConfig(watermark=False, watermark_path=str(logo))
        graph = renderer._vf_final(renderer._vf_parts_de(None, marcado, tmp_path / "marked.mp4"))
        graph_off = renderer._vf_final(renderer._vf_parts_de(None, desactivado, tmp_path / "plain.mp4"))
        assert "colorchannelmixer=aa=0.6" in graph
        assert "overlay=W-w-24:H-h-24" in graph
        assert "overlay=" not in graph_off

    def test_render_filter_respects_resolution_y_fps(self, tmp_path) -> None:
        from backend.services.video_editor import renderer

        config = RenderConfig(resolution="720x1280", fps=25, enable_auto_crop=False)
        graph = renderer._vf_final(renderer._vf_parts_de(None, config, tmp_path / "out.mp4"))
        assert "scale=720:1280:force_original_aspect_ratio=decrease" in graph
        assert "pad=720:1280" in graph and graph.endswith("fps=25")

    def test_render_fm_fm_fails_propagan_runtime(self) -> None:
        import subprocess as subprocess_real

        from backend.services.video_editor import renderer

        # CalledProcessError sí se convierte en RuntimeError con diagnóstico
        error = subprocess_real.CalledProcessError(returncode=2, cmd="cmd")
        with patch.object(renderer.subprocess, "run", Mock(side_effect=error)):
            with pytest.raises(RuntimeError, match="FFmpeg render"):
                asyncio.run(
                    renderer.render_clip(
                        str(Path("storage/clips/otro.mp4")),
                        _candidate(20.0),
                        RenderConfig(),
                        _transcript(),
                    )
                )

    def test_render_clip_legacy_delega(self) -> None:
        from backend.services.video_editor import renderer

        with self._run_mock(renderer):
            out = asyncio.run(
                renderer.render_clip_legacy(
                    str(Path("storage/clips/otro.mp4")),
                    _candidate(20.0),
                    RenderConfig(),
                )
            )
        assert out.endswith("clip-1.mp4")


# ---------------------------------------------------------------- analizador viral + engine LLM


def _main_module(value: Any) -> types.ModuleType:
    mod = types.ModuleType("main")
    mod.obtener_clips_ia = value if callable(value) else Mock(return_value=value)
    return mod


class TestAiViralAnalyzer:
    def test_mock_candidatos_requiere_palabras(self) -> None:
        from backend.services.ai_viral.analyzer import _mock_candidates_from_transcript

        assert _mock_candidates_from_transcript(_transcript(5)) == []

    def test_mock_candidatos_tres_fijos(self) -> None:
        from backend.services.ai_viral.analyzer import _mock_candidates_from_transcript

        candidatos = _mock_candidates_from_transcript(_transcript(12))
        assert [c.score for c in candidatos] == [92, 88, 85]
        assert len({c.clip_id for c in candidatos}) == 3  # ids únicos por seed

    def test_ts_to_seconds_valido(self) -> None:
        from backend.services.ai_viral.analyzer import _ts_to_seconds

        assert _ts_to_seconds("00:01:05") == pytest.approx(65.0)
        assert _ts_to_seconds("no-es-tiempo") == 0.0

    def test_analyze_con_main_mock(self, monkeypatch) -> None:
        from backend.services.ai_viral import analyzer

        raw = [
            {"inicio": "00:00:10", "fin": "00:00:35", "score": 9, "titulo_sugerido": "Revela", "criterio_principal": "revelación"}
        ]
        with patch.dict(sys.modules, {"main": _main_module(raw)}):
            candidatos = asyncio.run(analyzer.analyze_transcript(_transcript()))
        assert len(candidatos) == 1
        assert candidatos[0].score == 90  # 9 * 10

    def test_analyze_propaga_cuando_main_no_devuelve_nada(self, monkeypatch) -> None:
        from backend.services.ai_viral import analyzer

        with patch.dict(sys.modules, {"main": _main_module([])}):
            with pytest.raises(RuntimeError, match="no retornó candidatos"):
                asyncio.run(analyzer.analyze_transcript(_transcript()))

    def test_map_llm_descarta_items_malos(self) -> None:
        from backend.services.ai_viral.analyzer import _map_llm_to_candidates

        raw = [
            {"inicio": "00:00:00", "fin": "00:00:20", "score": "8.5", "titulo_sugerido": "Bien"},
            {"inicio": "basura"},  # descartado en silencio
        ]
        candos = _map_llm_to_candidates(raw)
        assert len(candos) == 1
        # "8.5" no es score entero: el mapa cae al default 70
        assert candos[0].score == 70


class TestViralityEngine:
    def test_score_con_ap_llm_ok(self, monkeypatch) -> None:
        from backend.track_b.virality.engine import ViralityEngine

        raw = [
            {
                "inicio": "00:00:05",
                "fin": "00:00:25",
                "score": 88,
                "titulo_sugerido": "Unga",
                "criterio_principal": "dato",
                "motivo": "bita",
            }
        ]
        with patch.dict(sys.modules, {"main": _main_module(raw)}):
            candidatos = asyncio.run(ViralityEngine().score(_transcript(), _audio()))
        assert len(candidatos) == 1
        assert candidatos[0].score == 88
        assert candidatos[0].headline == "Unga"

    def test_score_sin_candidatos_propaga(self, monkeypatch) -> None:
        from backend.track_b.virality.engine import ViralityEngine

        engine_module = types.ModuleType("main")
        engine_module.obtener_clips_ia = Mock(side_effect=RuntimeError("429"))
        with patch.dict(sys.modules, {"main": engine_module}):
            with pytest.raises(RuntimeError, match="obtener_clips_ia"):
                asyncio.run(ViralityEngine().score(_transcript(), _audio()))

    def test_generate_report_es_identidad(self, monkeypatch) -> None:
        from backend.track_b.virality.engine import ViralityEngine

        cand = _candidate()
        cand.viral_report = {"hook": "algo"}
        assert asyncio.run(ViralityEngine().generate_report(cand)) == {"hook": "algo"}

    def test_ts_to_seconds_extremo(self) -> None:
        from backend.track_b.virality.engine import _ts_to_seconds

        assert _ts_to_seconds("basura total") == 0.0


# ---------------------------------------------------------------- handler.py (ramas restantes)


class TestHandlerRbranches:
    @staticmethod
    def _dns_publico(monkeypatch) -> None:
        """Mockea el DNS del SSRF guard sin red real: cada hostname se resuelve a
        sí mismo (hosts con nombre pasan sin IPs; literales privados quedan bloqueados)."""
        from backend.core.security import ssrf_guard as sg

        monkeypatch.setattr(sg.socket, "getaddrinfo", lambda h, *a, **k: [((2, 1, 0, "", (h, 0)))])
    def test_upload_r2_requiere_credenciales(self, monkeypatch) -> None:
        import backend.handler as handler

        # boto3 no está instalado en este entorno: lo simulo para llegar a la
        # validación de credenciales (rama real de producción).
        boto3_mod = types.ModuleType("boto3")
        boto3_mod.client = Mock()
        botocore_mod = types.ModuleType("botocore")
        config_mod = types.ModuleType("botocore.config")
        config_mod.Config = Mock(return_value="sig")
        botocore_mod.config = config_mod
        with (
            patch.dict(sys.modules, {"boto3": boto3_mod, "botocore": botocore_mod, "botocore.config": config_mod}),
            patch.dict(os.environ, {}, clear=False),
        ):
            monkeypatch.delenv("AWS_ACCESS_KEY_ID", raising=False)
            monkeypatch.delenv("AWS_SECRET_ACCESS_KEY", raising=False)
            monkeypatch.delenv("BUCKET_NAME", raising=False)
            monkeypatch.delenv("AWS_REGION", raising=False)
            monkeypatch.delenv("AWS_ENDPOINT_URL", raising=False)
            with pytest.raises(RuntimeError, match="Faltan AWS"):
                handler._upload_to_r2("/tmp/x.mp4", "bucket", "key")

    def test_upload_r2_con_boto3_mock(self, monkeypatch) -> None:
        import backend.handler as handler

        s3 = Mock()
        boto3_mod = types.ModuleType("boto3")
        boto3_mod.client = Mock(return_value=s3)
        config_mod = types.ModuleType("botocore.config")
        config_mod.Config = Mock(return_value="sig")
        botocore_mod = types.ModuleType("botocore")
        botocore_mod.config = config_mod
        with (
            patch.dict(sys.modules, {"boto3": boto3_mod, "botocore": botocore_mod, "botocore.config": config_mod}),
            patch.dict(os.environ, {"AWS_ACCESS_KEY_ID": "k", "AWS_SECRET_ACCESS_KEY": "s"}),
        ):
            url = handler._upload_to_r2("/tmp/archivo.mp4", "bucket-ei", "clips/x.mp4")
        assert url.startswith("https://videos.clipsai.xyz/clips/x.mp4")
        s3.upload_file.assert_called_once()

    def test_download_file_respeta_content_length(self, tmp_path, monkeypatch) -> None:
        import requests as requests_real

        import backend.handler as handler

        self._dns_publico(monkeypatch)
        destino = tmp_path / "video.mp4"
        response = Mock()
        response.status_code = 200
        response.headers = {"Content-Length": str(600 * 1024 * 1024)}
        response.iter_content = Mock(return_value=iter([]))
        ctx = Mock()
        ctx.__enter__ = Mock(return_value=response)
        ctx.__exit__ = Mock(return_value=False)
        with patch.dict(sys.modules, {"requests": requests_real}), patch.object(
            handler.requests, "get", return_value=ctx
        ):
            with pytest.raises(ValueError, match="maximo permitido"):
                handler._download_file("https://x/y.mp4", destino, handler.MAX_VIDEO_BYTES)

    def test_download_file_exige_bytes(self, tmp_path, monkeypatch) -> None:
        import backend.handler as handler

        self._dns_publico(monkeypatch)
        destino = tmp_path / "vacio.mp4"
        response = Mock()
        response.status_code = 200
        response.headers = {}
        response.iter_content = Mock(return_value=iter([]))
        ctx = Mock()
        ctx.__enter__ = Mock(return_value=response)
        ctx.__exit__ = Mock(return_value=False)
        with patch.object(handler.requests, "get", return_value=ctx):
            with pytest.raises(ValueError, match="vacio"):
                handler._download_file("https://x/y.mp4", destino, handler.MAX_VIDEO_BYTES)

    def test_get_extension_valida(self) -> None:
        import backend.handler as handler

        assert handler._get_extension("https://x/v.mp4?h=1", handler.VIDEO_EXTENSIONS, ".mp4") == ".mp4"
        with pytest.raises(ValueError, match="Extension no soportada"):
            handler._get_extension("https://x/v.webm", {"mp4"}, None)

    def test_job_payload_invalido(self) -> None:
        from backend.handler import process_video_job

        with pytest.raises(ValueError, match="debe ser un objeto JSON"):
            process_video_job(None)  # type: ignore[arg-type]
        with pytest.raises(ValueError, match="job"):
            process_video_job({"input": "no-dict"})

    def test_transcription_url_invalida(self, monkeypatch) -> None:
        from backend.handler import process_video_job

        self._dns_publico(monkeypatch)
        with pytest.raises(ValueError, match="transcription_url"):
            process_video_job({"input": {"video_url": "https://x/v.mp4", "transcription_url": ""}})

    def test_transcription_texto_supera_maximo(self, monkeypatch) -> None:
        import backend.handler as handler
        from backend.handler import process_video_job

        self._dns_publico(monkeypatch)
        monkeypatch.setattr(handler, "MAX_TRANSCRIPT_BYTES", 16)
        with pytest.raises(ValueError, match="supera el maximo"):
            process_video_job(
                {"input": {"video_url": "https://x/v.mp4", "transcription_text": "x" * 100}}
            )

    def test_vertical_fallida_registra_mensaje(self, monkeypatch) -> None:
        import backend.handler as handler
        from backend.handler import process_video_job

        self._dns_publico(monkeypatch)
        with tempfile.TemporaryDirectory() as directory:
            horizontal = Path(directory) / "c.mp4"
            horizontal.write_bytes(b"h")

            clip = SimpleNamespace(
                inicio="00:00:10", fin="00:00:40", archivo=str(horizontal),
                titulo_sugerido="t", hook_texto="h", score=8,
                criterio_principal="c", primer_segundo="", motivo="",
            )
            resultado = SimpleNamespace(
                exito=True, clips=[clip], carpeta_salida=directory,
                transcription_segments=[{"start": 0, "end": 1, "text": "t"}],
                error=None, error_tipo=None, error_detalle=None,
            )
            engine = types.ModuleType("engine")
            engine.procesar_video = Mock(return_value=resultado)
            videoprocessor = types.ModuleType("video_processor")
            videoprocessor.process_clip_vertical = Mock(return_value=False)

            def fake_download(_u, dest, _m):
                dest.write_bytes(b"d")

            with (
                patch.dict(sys.modules, {"engine": engine, "video_processor": videoprocessor}),
                patch.object(handler, "_download_file", side_effect=fake_download),
            ):
                salida = process_video_job(
                    {"input": {"video_url": "https://x/v.mp4", "transcription_text": "hola", "video_id": "v-8"}}
                )
        assert salida["status"] == "COMPLETED"
        assert salida["clip_count"] == 0
        assert "logs" in salida["message"]

    def test_upload_r2_raises_continua(self, monkeypatch) -> None:
        import backend.handler as handler
        from backend.handler import process_video_job

        self._dns_publico(monkeypatch)
        with tempfile.TemporaryDirectory() as directory:
            horizontal = Path(directory) / "z.mp4"
            horizontal.write_bytes(b"h")

            clip = SimpleNamespace(
                inicio="00:00:00", fin="00:00:25", archivo=str(horizontal),
                titulo_sugerido="t2", hook_texto="", score=7,
                criterio_principal="", primer_segundo="", motivo="",
            )
            resultado = SimpleNamespace(
                exito=True, clips=[clip], carpeta_salida=directory,
                transcription_segments=[], error=None, error_tipo=None, error_detalle=None,
            )
            engine = types.ModuleType("engine")
            engine.procesar_video = Mock(return_value=resultado)
            videoprocessor = types.ModuleType("video_processor")

            def fake_vertical(**kwargs):
                Path(kwargs["output_video"]).write_bytes(b"v")
                return True

            videoprocessor.process_clip_vertical = Mock(side_effect=fake_vertical)

            def fake_download(_u, dest, _m):
                dest.write_bytes(b"d")

            with (
                patch.dict(sys.modules, {"engine": engine, "video_processor": videoprocessor}),
                patch.object(handler, "_download_file", side_effect=fake_download),
                patch.object(handler, "_upload_to_r2", side_effect=RuntimeError("boom")),
            ):
                salida = process_video_job(
                    {"input": {"video_url": "https://x/z.mp4", "transcription_text": "hola", "video_id": "v-9"}}
                )
        assert salida["status"] == "COMPLETED"
        assert salida["clip_count"] == 0


# ---------------------------------------------------------------- ssrf redirects (issue #112)


class TestHandlerSSRFRedirects:
    """Redirects seguidos a mano con validación SSRF en cada hop (allow_redirects=False)."""

    @staticmethod
    def _dns_sin_red(monkeypatch) -> None:
        """DNS mockeado: cada hostname se resuelve a sí mismo (sin red)."""
        from backend.core.security import ssrf_guard as sg

        monkeypatch.setattr(sg.socket, "getaddrinfo", lambda h, *a, **k: [((2, 1, 0, "", (h, 0)))])

    @staticmethod
    def _respuesta(status_code: int, headers: dict | None = None, contenido: bytes = b"") -> Mock:
        """Context manager sintético de requests.get (cierre del 3xx garantizado)."""
        response = Mock()
        response.status_code = status_code
        response.headers = headers or {}
        response.iter_content = Mock(return_value=iter([contenido] if contenido else []))
        ctx = Mock()
        ctx.__enter__ = Mock(return_value=response)
        ctx.__exit__ = Mock(return_value=False)
        return ctx

    def _get_mock(self, monkeypatch, respuestas: list[Mock]) -> Mock:
        import backend.handler as handler

        get = Mock(side_effect=respuestas)
        monkeypatch.setattr(handler.requests, "get", get)
        return get

    def test_redirect_a_ip_privada_rechazado(self, tmp_path, monkeypatch) -> None:
        import backend.handler as handler

        self._dns_sin_red(monkeypatch)
        get = self._get_mock(monkeypatch, [self._respuesta(302, {"Location": "http://10.0.0.5/x.mp4"})])
        with pytest.raises(RuntimeError, match="SSRF guard"):
            handler._download_file(
                "https://media.example/v.mp4", tmp_path / "v.mp4", handler.MAX_VIDEO_BYTES
            )
        assert get.call_count == 1  # el hop privado jamás fue GET
        assert all(c.args[0] == "https://media.example/v.mp4" for c in get.call_args_list)

    def test_redirect_a_localhost_rechazado(self, tmp_path, monkeypatch) -> None:
        import backend.handler as handler

        self._dns_sin_red(monkeypatch)
        self._get_mock(monkeypatch, [self._respuesta(302, {"Location": "http://localhost:8000/x.mp4"})])
        with pytest.raises(RuntimeError, match="SSRF guard"):
            handler._download_file(
                "https://media.example/v.mp4", tmp_path / "v.mp4", handler.MAX_VIDEO_BYTES
            )

    def test_redirect_a_imds_rechazado(self, tmp_path, monkeypatch) -> None:
        import backend.handler as handler

        self._dns_sin_red(monkeypatch)
        self._get_mock(
            monkeypatch, [self._respuesta(302, {"Location": "http://169.254.169.254/latest/meta-data/"})]
        )
        with pytest.raises(RuntimeError, match="SSRF guard"):
            handler._download_file(
                "https://media.example/v.mp4", tmp_path / "v.mp4", handler.MAX_VIDEO_BYTES
            )

    def test_bucle_de_redirects_excede_max_redirects(self, tmp_path, monkeypatch) -> None:
        import backend.handler as handler

        self._dns_sin_red(monkeypatch)
        url_bucle = "https://redirect.example/x.mp4"
        get = self._get_mock(
            monkeypatch, [self._respuesta(302, {"Location": url_bucle}) for _ in range(6)]
        )
        with pytest.raises(RuntimeError, match="SSRF guard"):
            handler._download_file(url_bucle, tmp_path / "v.mp4", handler.MAX_VIDEO_BYTES)
        assert get.call_count == handler.MAX_REDIRECTS + 1

    def test_redirect_publico_valido_seguimiento(self, tmp_path, monkeypatch) -> None:
        import backend.handler as handler

        self._dns_sin_red(monkeypatch)
        get = self._get_mock(
            monkeypatch,
            [
                self._respuesta(302, {"Location": "https://media.example/ok.mp4"}),
                self._respuesta(200, {}, b"video"),
            ],
        )
        destino = tmp_path / "v.mp4"
        handler._download_file("https://media.example/v.mp4", destino, handler.MAX_VIDEO_BYTES)
        assert destino.read_bytes() == b"video"
        assert get.call_count == 2
        assert get.call_args_list[0].kwargs["allow_redirects"] is False
        assert get.call_args_list[1].kwargs["allow_redirects"] is False

    def test_location_relativa_resuelta_y_validada(self, tmp_path, monkeypatch) -> None:
        import backend.handler as handler

        self._dns_sin_red(monkeypatch)
        get = self._get_mock(
            monkeypatch,
            [
                self._respuesta(302, {"Location": "/relativa.mp4"}),
                self._respuesta(200, {}, b"relativo"),
            ],
        )
        destino = tmp_path / "v.mp4"
        handler._download_file("https://media.example/v.mp4", destino, handler.MAX_VIDEO_BYTES)
        assert destino.read_bytes() == b"relativo"
        assert get.call_args_list[1].args[0] == "https://media.example/relativa.mp4"

    def test_redirect_sin_location_rechazado(self, tmp_path, monkeypatch) -> None:
        import backend.handler as handler

        self._dns_sin_red(monkeypatch)
        self._get_mock(monkeypatch, [self._respuesta(302, {})])
        with pytest.raises(RuntimeError, match="sin Location"):
            handler._download_file(
                "https://media.example/v.mp4", tmp_path / "v.mp4", handler.MAX_VIDEO_BYTES
            )

    def test_input_video_url_privada_falla_antes_de_descargar(self, monkeypatch) -> None:
        import backend.handler as handler
        from backend.handler import process_video_job

        self._dns_sin_red(monkeypatch)
        get = self._get_mock(monkeypatch, [])
        with pytest.raises(ValueError, match="Resolved IP blocked"):
            process_video_job({"input": {"video_url": "http://127.0.0.1/v.mp4", "video_id": "v-1"}})
        get.assert_not_called()

    def test_input_transcription_url_privada_falla_antes_de_descargar(self, monkeypatch) -> None:
        import backend.handler as handler
        from backend.handler import process_video_job

        self._dns_sin_red(monkeypatch)
        get = self._get_mock(monkeypatch, [])
        with pytest.raises(ValueError, match="Resolved IP blocked"):
            process_video_job(
                {
                    "input": {
                        "video_url": "https://media.example/v.mp4",
                        "transcription_url": "http://127.0.0.1/t.txt",
                        "video_id": "v-2",
                    }
                }
            )
        get.assert_not_called()


# ---------------------------------------------------------------- render paralelo (handler)


class TestHandlerRenderParalelo:
    """ThreadPoolExecutor(3) en _procesar_clips_verticales: orden, filtrado y concurrencia."""

    def _mock_vertical(self, monkeypatch, respuestas: list):
        """Mock de _procesar_clip_vertical indexado por idx (dict|None|Exception)."""
        import backend.handler as handler

        idx_vistos = []

        def fake(video_path, segments, clip, idx, bucket, video_id, sfx_mood="transition", enable_hook_teaser=True):
            idx_vistos.append(idx)
            resultado = respuestas[idx]
            if isinstance(resultado, Exception):
                raise resultado
            return resultado

        monkeypatch.setattr(handler, "_procesar_clip_vertical", fake)
        return idx_vistos

    def test_tres_clips_en_orden(self, monkeypatch) -> None:
        import backend.handler as handler

        idx_vistos = self._mock_vertical(monkeypatch, [{"index": 0}, {"index": 1}, {"index": 2}])
        salida = handler._procesar_clips_verticales("v.mp4", [], [object()] * 3, "bucket", "vid")
        assert [c["index"] for c in salida] == [0, 1, 2]
        assert sorted(idx_vistos) == [0, 1, 2]

    def test_none_se_filtran_y_orden_relativo_permanece(self, monkeypatch) -> None:
        import backend.handler as handler

        self._mock_vertical(monkeypatch, [{"index": 0}, None, {"index": 2}])
        salida = handler._procesar_clips_verticales("v.mp4", [], [object()] * 3, "bucket", "vid")
        assert [c["index"] for c in salida] == [0, 2]

    def test_excepcion_en_clip_propaga(self, monkeypatch) -> None:
        import backend.handler as handler

        self._mock_vertical(monkeypatch, [{"index": 0}, RuntimeError("boom"), {"index": 2}])
        with pytest.raises(RuntimeError, match="boom"):
            handler._procesar_clips_verticales("v.mp4", [], [object()] * 3, "bucket", "vid")

    def test_paralelismo_real_con_threads(self, monkeypatch) -> None:
        import threading
        import time
        import backend.handler as handler

        activos: list = []
        pico = [0]

        def fake(video_path, segments, clip, idx, bucket, video_id, sfx_mood="transition", enable_hook_teaser=True):
            activos.append(idx)
            pico[0] = max(pico[0], len(activos))
            time.sleep(0.05)
            activos.remove(idx)
            return {"index": idx}

        monkeypatch.setattr(handler, "_procesar_clip_vertical", fake)
        salida = handler._procesar_clips_verticales("v.mp4", [], [object()] * 3, "bucket", "vid")
        assert [c["index"] for c in salida] == [0, 1, 2]
        assert pico[0] >= 2  # tareas superpuestas = ejecución paralela real


# ---------------------------------------------------------------- issue 115 (paridad handler/engine)


class TestHandlerParidadTranscripcion:
    """Issue #115: transcript sin word-timestamps pasa INTACTO al engine (paridad local/RunPod)."""

    def test_transcription_text_sin_timestamps_pasa_al_engine(self, tmp_path, monkeypatch) -> None:
        import backend.handler as handler
        from backend.handler import process_video_job

        capturado: dict = {}

        def fake_procesar(video_path, transcript_path):
            capturado["transcripcion"] = Path(transcript_path).read_text(encoding="utf-8")
            capturado["video"] = video_path
            return SimpleNamespace(
                exito=True, clips=[], carpeta_salida=str(tmp_path),
                transcription_segments=[], error=None, error_tipo=None, error_detalle=None,
            )

        engine = types.ModuleType("engine")
        engine.procesar_video = fake_procesar
        videoprocessor = types.ModuleType("video_processor")
        videoprocessor.process_clip_vertical = Mock(return_value=False)

        with (
            patch.dict(sys.modules, {"engine": engine, "video_processor": videoprocessor}),
            patch.object(
                handler, "_download_file",
                Mock(side_effect=lambda url, destino, max_bytes: destino.write_bytes(b"video")),
            ),
            patch.object(handler, "_upload_to_r2", Mock(return_value="https://videos.clipsai.xyz/x/0.mp4")),
            patch(
                "backend.core.security.ssrf_guard.socket.getaddrinfo",
                lambda h, *a, **k: [((2, 1, 0, "", (h, 0)))],
            ),
        ):
            salida = process_video_job(
                {
                    "input": {
                        "video_url": "https://x/v.mp4",
                        "transcription_text": "hola\nmundo\nsin timestamps",
                        "video_id": "v-par",
                    }
                }
            )

        assert salida["status"] == "COMPLETED"
        # El handler NO exige word-timestamps ni duplica el fallback: el engine
        # recibe el texto intacto y decide el auto-Whisper (_preparar_transcripcion).
        assert capturado["transcripcion"] == "hola\nmundo\nsin timestamps"
        assert capturado["video"].endswith("video.mp4")


# ---------------------------------------------------------------- issue 116 (teaser B&W worker)


class TestTeaserWorker116:
    """Issue #116 en el worker: teaser B&W 5s, zoom 1.08, SFX y unificación."""

    def test_comando_teaser_bw(self) -> None:
        import video_processor as vp_mod

        cmd = vp_mod._comando_teaser_bw("fuente.mp4", 12.5, "teaser.mp4")
        assert cmd[cmd.index("-ss") + 1] == "12.500"
        assert cmd[cmd.index("-t") + 1] == "5.000"
        assert "eq=saturation=0" in cmd[cmd.index("-vf") + 1]
        assert "1.08" in cmd[cmd.index("-vf") + 1]  # zoom 1.08 sobre 1080x1920

    def test_filtro_teaser_cuerpo_sfx(self) -> None:
        import video_processor as vp_mod

        graph = vp_mod._filtro_teaser_cuerpo(con_sfx=True)
        assert "concat=n=2:v=1:a=1" in graph
        assert "volume=0.13" in graph
        assert "adelay=" in graph
        assert "amix=inputs=2:duration=first:normalize=0" in graph

    def test_filtro_teaser_cuerpo_sin_sfx(self) -> None:
        import video_processor as vp_mod

        graph = vp_mod._filtro_teaser_cuerpo(con_sfx=False)
        assert "amix" not in graph and "adelay" not in graph
        assert graph.endswith("[v0][a0][v1][a1]concat=n=2:v=1:a=1[v][a]")

    def test_input_sfx_por_mood(self, tmp_path: Path, monkeypatch: Any) -> None:
        import video_processor as vp_mod

        # none -> sin SFX
        assert vp_mod._input_sfx("none") is None
        # mood inválido -> default transition
        assert vp_mod._mood_valido("desconocido") == "transition"
        # sin /app/sfx -> preset lavfi del mood
        monkeypatch.setattr(vp_mod.os.path, "isfile", lambda p: False)
        entrada_t = vp_mod._input_sfx("tension")
        assert "-f" in entrada_t and "lavfi" in entrada_t
        assert "brown" in " ".join(entrada_t)  # preset tension = ruido browniano
        entrada_i = vp_mod._input_sfx("impact")
        assert "sine=f=55" in " ".join(entrada_i)  # preset impact = sine grave
        # con /app/sfx/{mood}.wav -> archivo (el mock matchea por sufijo .wav)
        monkeypatch.setattr(vp_mod.os.path, "isfile", lambda p: str(p).endswith("tension.wav"))
        entrada_wav = vp_mod._input_sfx("tension")
        assert entrada_wav[0] == "-i"
        assert entrada_wav[1].endswith("tension.wav")

    def test_proceso_completo_con_teaser(self, tmp_path: Path, monkeypatch: Any) -> None:
        """Flujo completo: cut -> body(ass) -> teaser(B&W) -> ensamble(lavfi+SFX)."""
        import video_processor as vp_mod

        input_video = tmp_path / "in.mp4"
        input_video.write_bytes(b"v")
        salida = tmp_path / "final.mp4"
        cmds: list = []

        def _run_ok(cmd, **kwargs):
            cmds.append(list(cmd))
            Path(cmd[-1]).write_bytes(b"x")
            return SimpleNamespace(returncode=0, stderr="")

        monkeypatch.setattr(vp_mod.subprocess, "run", Mock(side_effect=_run_ok))
        assert vp_mod.process_clip_vertical(
            str(input_video), str(salida), [{"start": 0, "end": 5, "text": "hola"}], 0, 20
        ) is True

        texto_cmds = [" ".join(c) for c in cmds]
        teaser_cmds = [c for c in texto_cmds if "eq=saturation=0" in c]
        assert len(teaser_cmds) == 1
        ensamble = texto_cmds[-1]
        assert "-f lavfi" in ensamble  # SFX lavfi
        assert ensamble.endswith(str(salida))
        body_cmd = next(c for c in texto_cmds if c.endswith("cuerpo.mp4"))
        assert "crop=" in body_cmd  # body 9:16 con subs

    def test_teaser_falla_devuelve_cuerpo(self, tmp_path: Path, monkeypatch: Any) -> None:
        """Fallback: si el teaser falla, el cuerpo a color es el output final."""
        import video_processor as vp_mod

        input_video = tmp_path / "in.mp4"
        input_video.write_bytes(b"v")
        salida = tmp_path / "final.mp4"

        def _run(cmd, **kwargs):
            if "eq=saturation=0" in " ".join(cmd):  # teaser falla
                return SimpleNamespace(returncode=1, stderr="boom")
            Path(cmd[-1]).write_bytes(b"cuerpo")
            return SimpleNamespace(returncode=0, stderr="")

        monkeypatch.setattr(vp_mod.subprocess, "run", Mock(side_effect=_run))
        assert vp_mod.process_clip_vertical(
            str(input_video), str(salida), [{"start": 0, "end": 5, "text": "hola"}], 0, 20
        ) is True
        assert salida.read_bytes() == b"cuerpo"  # fallback = solo cuerpo

    def test_ass_del_cuerpo_sin_evento_hook(self, tmp_path: Path) -> None:
        """Subtítulos solo desde el cuerpo: el ASS del worker no lleva Dialogue estilo Hook."""
        import video_processor as vp_mod

        salida = tmp_path / "subtitles.ass"
        # La llamada de producción pasa hook_text=None (el teaser es video B&W)
        vp_mod.generate_ass_from_segments(
            [{"start": 0, "end": 5, "text": "hola"}, {"start": 5, "end": 10, "text": "mundo"}],
            0, 20, str(salida), hook_text=None,
        )
        contenido = salida.read_text(encoding="utf-8")
        dialogues_hook = [l for l in contenido.splitlines() if l.startswith("Dialogue:") and ",Hook," in l]
        assert dialogues_hook == []
        assert "HOLA" in contenido  # los subtítulos del cuerpo sí están

    def test_ass_con_hook_text_mantiene_compatibilidad(self, tmp_path: Path) -> None:
        """Compat: si alguien pasa hook_text, el evento estilo Hook sigue existiendo."""
        import video_processor as vp_mod

        salida = tmp_path / "subtitles.ass"
        vp_mod.generate_ass_from_segments(
            [{"start": 0, "end": 5, "text": "hola"}], 0, 20, str(salida), hook_text="EL HOOK",
        )
        contenido = salida.read_text(encoding="utf-8")
        assert any(l.startswith("Dialogue:") and ",Hook," in l for l in contenido.splitlines())
