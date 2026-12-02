"""Router de Jobs — creacion en background y consulta de estado (Issue 4 + Issue 29 ASS/Hook)."""

from __future__ import annotations

import asyncio
import logging
import os
import re
import shutil
import sys
import tempfile
import traceback
import functools
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, BackgroundTasks, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.exc import OperationalError, PendingRollbackError

from backend.core.schemas import RenderConfig

from ..database import SessionLocal
from ..deps import CurrentUser, DbSession
from ..models import Job, JobStatus, Video
from ..schemas import JobResponse
from ..services.ass_generator import ass_style_for
from ..services.transcript_utils import parse_transcript_text_to_segments
from ..services.credits_service import debit_job_credits, refund_job_credits, resolve_video_duration
from ..services.credits_policy import is_credits_exempt

# Logging inmediato (Unbuffered Output) — flush automático a sys.stdout
try:
    sys.stdout.reconfigure(line_buffering=True)
except Exception:
    pass
if not logging.getLogger().handlers:
    _handler = logging.StreamHandler(sys.stdout)
    _handler.setLevel(logging.INFO)
    _formatter = logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    _handler.setFormatter(_formatter)
    logging.basicConfig(level=logging.INFO, handlers=[_handler], force=True)
# Asegurar flush en cada emit
try:
    for _h in logging.getLogger().handlers:
        _orig_emit = _h.emit
        def _emit_with_flush(record, _h=_h, _orig=_orig_emit):
            _orig(record)
            try:
                _h.flush()
                sys.stdout.flush()
            except Exception:
                pass
        _h.emit = _emit_with_flush  # type: ignore
except Exception:
    pass

logger = logging.getLogger(__name__)

router = APIRouter(tags=["jobs"])


class CreateJobRequest(BaseModel):
    """Opciones opcionales de render para el pipeline local."""

    render_config: RenderConfig | None = None

# Modo 100% real — ASS/Hook siempre activo, sin flag de simulación (auditoría 2026-09-21)
ENABLE_ASS_HOOK = True

def _crear_dir(p: Path) -> Path:
    """Crea el directorio (idempotente) y lo devuelve."""
    p.mkdir(parents=True, exist_ok=True)
    return p


def _es_raiz_repo(_p: Path, cur: Path) -> bool:
    """Un padre es la raíz del repo si contiene backend_fastapi/, .env o engine.py."""
    # Priorizar backend_fastapi/.env para no confundir con el propio módulo
    if (_p / "backend_fastapi").is_dir():
        return True
    if (_p / ".env").exists():
        return True
    if _p != cur.parent and (_p / "engine.py").exists():
        return True
    return False


def _raiz_repo_local(cur: Path) -> Path | None:
    """Local dev: raíz del repo detectada por marcadores (backend_fastapi/, .env, engine.py)."""
    for _p in cur.parents:
        try:
            if _es_raiz_repo(_p, cur):
                return _p
        except Exception:
            continue
    return None


def _resolve_storage_dir() -> Path:
    env_dir = os.getenv("STORAGE_CLIPS_DIR", "").strip()
    if env_dir:
        return _crear_dir(Path(env_dir))
    # Contenedor (Docker/Koyeb/Cloud Run): Koyeb y Cloud Run NO garantizan
    # /.dockerenv, pero ambos setean PORT → contenedor stateless → /tmp efímero.
    if Path("/.dockerenv").exists() or os.getenv("PORT"):
        return _crear_dir(Path("/tmp/clipsai/clips"))
    # Local dev: <repo_root>/storage/clips — resolución segura sin parents[3] fijo
    cur = Path(__file__).resolve()
    repo_root = _raiz_repo_local(cur)
    if repo_root is None:
        repo_root = cur.parents[min(3, len(cur.parents) - 1)]
    return _crear_dir(repo_root / "storage" / "clips")

STORAGE_CLIPS_DIR = _resolve_storage_dir()


def _set_progress(db, job: Job, value: int) -> None:
    """Actualiza progress 0-100 y hace commit para que polling/SSE lo vea."""
    try:
        v = int(value)
        v = max(0, min(100, v))
        job.progress = v
        db.commit()
        # refresh para asegurar lectura consistente
        try:
            db.refresh(job)
        except Exception:
            pass
        logger.info("[jobs] progress job=%s -> %s%%", job.id, v)
    except Exception as e:
        logger.warning("[jobs] no se pudo actualizar progress job=%s a %s%%: %s", getattr(job, "id", "?"), value, e)
        try:
            db.rollback()
        except Exception:
            pass


def _meets_score_threshold(score: object, threshold: float = 6.0) -> bool:
    """Umbral medio-alto: ≥6.0/10, ≥60/100, ≥0.6/1."""
    if score is None:
        return True  # sin score, preservar
    try:
        v = float(str(score).strip())
        if v <= 1.0:
            return v >= 0.6
        if v <= 10:
            return v >= threshold
        return v >= 60
    except Exception:
        return True


def _timestamp_con_partes(parts: list[str]) -> float:
    """Convierte 'H:MM:SS' o 'MM:SS' a segundos."""
    if len(parts) == 3:
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])
    if len(parts) == 2:
        return int(parts[0]) * 60 + float(parts[1])
    return float(parts[0])


def _segundos_de_str(s: str) -> float:
    """Convierte 'H:MM:SS' / 'MM:SS' / número decimal a segundos. ValueError si no parsea."""
    if ":" in s:
        return _timestamp_con_partes(s.split(":"))
    return float(s)


def _parse_time_to_seconds(value: object) -> float:
    if value is None:
        return 0.0
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip()
    if not s:
        return 0.0
    try:
        return _segundos_de_str(s)
    except Exception:
        return 0.0


def _parse_transcript_text_to_segments(text: str) -> list[dict]:
    """Fallback parser: convierte texto plano o líneas con timestamps a segmentos sintéticos.

    Delega en ``parse_transcript_text_to_segments`` de
    ``backend_fastapi/app/services/transcript_utils`` para compartir lógica.
    """
    from ..services.transcript_utils import parse_transcript_text_to_segments as _shared

    return _shared(text)
def _video_fisico_ok(video: Video) -> bool:
    """True si video.filepath existe en disco (para Whisper/FFmpeg)."""
    video_path = str(video.filepath or "").strip()
    if not video_path:
        logger.warning("[jobs] video.filepath no existe en disco: %s — se omite Whisper", video_path)
        return False
    if not Path(video_path).is_file():
        logger.warning("[jobs] video.filepath no existe en disco: %s — se omite Whisper", video_path)
        return False
    return True


def _segmentos_whisper(video: Video) -> list[dict]:
    """1) Whisper directo sobre video (más preciso, requiere ffmpeg + faster-whisper). [] si falla."""
    if not _video_fisico_ok(video):
        logger.warning("[jobs] video.filepath no accesible, saltando Whisper para video=%s", video.id)
        return []
    try:
        from ..services.whisper_service import transcribe_video

        segs = transcribe_video(video.filepath, language="es")
    except Exception as e:
        logger.warning("[jobs] whisper no disponible (%s), fallback a transcripción — %s", e, traceback.format_exc()[:500])
        return []
    if bool(segs):
        logger.info("[jobs] whisper segmentos=%s para video=%s", len(segs), video.id)
        return [{"start": float(s["start"]), "end": float(s["end"]), "text": str(s["text"])} for s in segs]
    logger.warning("[jobs] whisper devolvió 0 segmentos para video=%s — fallback a transcripción", video.id)
    return []


def _segmentos_de_archivo(video: Video) -> list[dict]:
    """2) Archivo de transcripción asociado. [] si no hay o falla."""
    try:
        if not video.transcription_filepath:
            return []
        p = Path(str(video.transcription_filepath))
        if not p.is_file():
            return []
        txt = p.read_text(encoding="utf-8", errors="ignore")
        segs = _parse_transcript_text_to_segments(txt)
        if segs:
            logger.info("[jobs] segmentos desde transcription_filepath=%s (%s segs)", p, len(segs))
            return segs
    except Exception as e:
        logger.warning("[jobs] parse transcription_filepath fallo: %s", e)
    return []


def _segmentos_de_bd(video: Video) -> list[dict]:
    """3) Campo transcript en BD. [] si vacío o falla."""
    try:
        if video.transcript and video.transcript.strip():
            segs = _parse_transcript_text_to_segments(video.transcript)
            if segs:
                logger.info("[jobs] segmentos desde Video.transcript (%s segs)", len(segs))
                return segs
    except Exception as e:
        logger.warning("[jobs] parse transcript TEXT fallo: %s", e)
    return []


def _load_transcription_segments(video: Video) -> list[dict]:
    """Intenta obtener segmentos con timestamps para ASS/Hook. Prioridad: whisper > archivo transcripción > transcript TEXT."""
    # Validación previa: verificar que el archivo de video existe antes de Whisper/FFmpeg
    if not _video_fisico_ok(video):
        logger.warning("[jobs] sin video físico, usando solo transcripción de texto para video=%s", video.id)
    for fuente in (_segmentos_whisper, _segmentos_de_archivo, _segmentos_de_bd):
        segs = fuente(video)
        if segs:
            return segs
    logger.warning("[jobs] sin segmentos para video=%s", video.id)
    return []


def _duracion_para_hooks(video: Video, segments: list[dict]) -> float | None:
    """Duración de referencia para detect_hooks: video.duration_seconds o el fin del último segmento."""
    try:
        if video.duration_seconds:
            return float(video.duration_seconds)
        last = segments[-1] if segments else None
        if last is not None:
            return float(last.get("end", 0))
    except Exception:
        logger.warning("[jobs] error calculando duration para hooks — %s", traceback.format_exc()[:300])
    return None


def _detect_hooks_for_segments(segments: list[dict], video: Video) -> list[dict]:
    """Llama a hook_service.detect_hooks y normaliza salida. Retorna lista de HookClip dicts."""
    # Control de arrays/segmentos vacíos: validar antes de acceder a índices
    if not segments:
        logger.warning("[jobs] _detect_hooks_for_segments: segments vacío — no se generan hooks")
        return []
    try:
        from ..services.hook_service import detect_hooks

        duration = _duracion_para_hooks(video, segments)
        hooks = detect_hooks(segments, duration_hint=duration, mock=False)
        logger.info("[jobs] hooks detectados=%s (segmentos=%s)", len(hooks), len(segments))
        return hooks  # list[HookClip] TypedDict
    except Exception as e:
        logger.warning("[jobs] detect_hooks fallo: %s\n%s", e, traceback.format_exc()[:800])
        return []


def _fallback_hook_in_clip(clip_start: float, direct_end: float, source: str) -> tuple:
    """Fallback seguro: primeros 3 segundos del clip."""
    return (
        clip_start,
        direct_end,
        {
            "mode": "in_clip",
            "source": source,
            "curiosity_score": None,
            "makes_sense_standalone": False,
        },
    )


def _parsear_rango_clip(clip_start: float, clip_end: float) -> tuple[float, float] | None:
    """Rango de clip validado. None si los tiempos son inválidos (se usa fallback)."""
    try:
        clip_start = float(clip_start)
        clip_end = float(clip_end)
        if clip_start < 0 or clip_end <= clip_start:
            raise ValueError(f"Rango de clip inválido [{clip_start},{clip_end}]")
        return clip_start, clip_end
    except (TypeError, ValueError) as exc:
        logger.warning("[jobs] hook: rango de clip inválido: %s", exc)
        return None


def _hook_aceptable(duration: float, score: int, standalone: bool) -> bool:
    """Banda 4.5-5.5s (objetivo 5s, issue #116) + curiosity ≥8 + standalone."""
    from ..services.ffmpeg_service import HOOK_TEASER_MAX, HOOK_TEASER_MIN

    return HOOK_TEASER_MIN < duration < HOOK_TEASER_MAX and score >= 8 and standalone


def _mood_de_seleccion(hook_selection: dict, sfx_mood: str) -> str:
    """sfx_mood efectivo: hook LLM -> sfx_mood del render -> default 'transition'."""
    return hook_selection.get("sfx_mood") or sfx_mood or "transition"


def _hook_teaser_aceptado(hook_selection: dict, sfx_mood: str = "") -> tuple | None:
    """Teaser de Claude si cumple duración 4.5-5.5s (objetivo 5s, issue #116), curiosity ≥8 y standalone. None si se rechaza."""
    try:
        hook_start = float(hook_selection["start_time"])
        hook_end = float(hook_selection["end_time"])
        duration = hook_end - hook_start
        score = int(hook_selection.get("curiosity_score", 0))
        standalone = hook_selection.get("makes_sense_standalone") is True
        if _hook_aceptable(duration, score, standalone):
            mood = _mood_de_seleccion(hook_selection, sfx_mood)
            return hook_start, hook_end, {**hook_selection, "sfx_mood": mood}
        logger.warning(
            "[jobs] teaser rechazado: duration=%.3fs curiosity=%s standalone=%s; se usa apertura in-clip",
            duration,
            score,
            standalone,
        )
    except (KeyError, TypeError, ValueError) as exc:
        logger.warning("[jobs] teaser Claude inválido (%s); se usa apertura in-clip", exc)
    return None


def _hook_desde_seleccion(clip_start: float, direct_end: float, hook_selection: dict | None) -> tuple | None:
    """Hook según hook_selection de Claude: in_clip directo, teaser validado. None si no aplica."""
    if not isinstance(hook_selection, dict):
        return None
    if hook_selection.get("mode") == "in_clip":
        return (
            clip_start,
            direct_end,
            {
                **hook_selection,
                "start_time": round(clip_start, 3),
                "end_time": round(direct_end, 3),
            },
        )
    if hook_selection.get("mode") == "teaser":
        teaser = _hook_teaser_aceptado(hook_selection)
        if teaser is not None:
            return teaser
    return None


def _select_hook_for_clip(
    clip_start: float,
    clip_end: float,
    hook_selection: dict | None,
) -> tuple[float, float, dict]:
    """Valida el teaser de Claude o selecciona los primeros 3s sin reordenarlos.

    NUNCA retorna None - siempre devuelve al menos el fallback in_clip.
    """
    rango = _parsear_rango_clip(clip_start, clip_end)
    if rango is None:
        # Fallback seguro: 0 a 3 segundos
        return _fallback_hook_in_clip(0.0, 3.0, "in_clip_fallback_invalid_range")

    clip_start, clip_end = rango
    clip_duration = clip_end - clip_start
    direct_end = min(clip_start + 3.0, clip_end)
    fallback_in_clip = _fallback_hook_in_clip(clip_start, direct_end, "in_clip_fallback")

    if clip_duration < 3.0:
        logger.warning("[jobs] clip demasiado corto para hook in-clip: %.3fs", clip_duration)
        return fallback_in_clip

    return _hook_desde_seleccion(clip_start, direct_end, hook_selection) or fallback_in_clip


def _exige_rango_render(clip_start: float, clip_end: float) -> None:
    """Valida orden y rangos de los tiempos del clip (2-90s)."""
    if not (clip_end > clip_start):
        raise ValueError(f"clip_end ({clip_end}) debe ser > clip_start ({clip_start})")
    if clip_start < 0 or clip_end < 0:
        raise ValueError(f"Tiempos negativos no permitidos: start={clip_start}, end={clip_end}")
    duration = clip_end - clip_start
    if not (2.0 <= duration <= 90.0):
        raise ValueError(f"Duración {duration:.1f}s fuera de rango permitido 2-90s (start={clip_start}, end={clip_end})")


def _validar_args_render(
    video_path: str,
    clip_start: float,
    clip_end: float,
    hook_sel: tuple[float, float, dict | None] | None,
    clip_index: int,
) -> tuple[float, float]:
    """Validación de argumentos FFmpeg antes de ejecutar: evitar código de salida 4 por args inválidos."""
    try:
        clip_start = float(clip_start)
        clip_end = float(clip_end)
        _exige_rango_render(clip_start, clip_end)
        _validar_hook_sel(hook_sel, clip_start, clip_end)
        return clip_start, clip_end
    except ValueError as ve:
        logger.error("[jobs] _render_clip_with_ass_and_hook args inválidos clip_%s: %s — %s", clip_index, ve, traceback.format_exc()[:500])
        raise


def _picos_de_clip(picos: Any, clip_start: float, clip_end: float) -> list[float]:
    """Limita los picos RMS al clip y convierte sus tiempos a base cero."""
    if not isinstance(picos, list):
        return []
    return [
        round(timestamp - clip_start, 3)
        for pico in picos
        if (timestamp := _timestamp_pico(pico)) is not None and clip_start <= timestamp < clip_end
    ]


def _timestamp_pico(pico: Any) -> float | None:
    """Timestamp RMS convertido a float o None si no es válido."""
    try:
        return float(pico)
    except (TypeError, ValueError):
        return None


def _modo_hook_sel(hook_sel: tuple[float, float, dict | None]) -> str:
    """Modo del hook para la validación de argumentos."""
    hook_meta = hook_sel[2] if isinstance(hook_sel[2], dict) else {}
    return str(hook_meta.get("mode", "teaser"))


def _hook_in_clip_ok(hs: float, he: float, clip_start: float, clip_end: float) -> bool:
    """Hook in-clip dentro del cuerpo."""
    return clip_start <= hs < he <= clip_end


def _hook_banda_ok(hs: float, he: float) -> bool:
    """Hook dentro de la banda 4.5-5.5s (objetivo 5s, issue #116)."""
    from ..services.ffmpeg_service import HOOK_TEASER_MAX, HOOK_TEASER_MIN

    return HOOK_TEASER_MIN < (he - hs) < HOOK_TEASER_MAX


def _hook_posicion_ok(hs: float, he: float, hook_mode: str, clip_start: float, clip_end: float) -> bool:
    """True si el modo no exige in-clip, o el hook está dentro del cuerpo."""
    return hook_mode != "in_clip" or _hook_in_clip_ok(hs, he, clip_start, clip_end)


def _validar_hook_sel(hook_sel: tuple[float, float, dict | None] | None, clip_start: float, clip_end: float) -> None:
    if hook_sel is None:
        return
    hs, he, _ = hook_sel
    hs = float(hs)
    he = float(he)
    hook_mode = _modo_hook_sel(hook_sel)
    if not _hook_banda_ok(hs, he):
        raise ValueError(f"Hook duración {(he-hs):.3f}s debe estar estrictamente entre 4.5 y 5.5s")
    if not _hook_posicion_ok(hs, he, hook_mode, clip_start, clip_end):
        raise ValueError(f"Hook in-clip [{hs},{he}] fuera del cuerpo [{clip_start},{clip_end}]")


def _ruta_video_valida(video_path: str, src: Path) -> None:
    """Verifica que la ruta física del video exista (existencia + Path.is_file)."""
    if not video_path or not str(video_path).strip():
        raise FileNotFoundError("Ruta de video vacía — verificar video.filepath")
    if not os.path.exists(str(video_path)):
        raise FileNotFoundError(f"Video fuente no encontrado en disco: {video_path} (os.path.exists=False)")
    if not src.is_file():
        raise FileNotFoundError(f"Video fuente no encontrado: {src} (Path.is_file=False)")


def _tamano_video_valido(src: Path) -> None:
    """Verificar tamaño >0 para evitar FFmpeg con archivo corrupto."""
    try:
        if src.stat().st_size == 0:
            raise RuntimeError(f"Video fuente vacío (0 bytes): {src}")
    except FileNotFoundError:
        raise
    except Exception as e:
        logger.warning("[jobs] advertencia al verificar tamaño video: %s", e)


def _validar_video_fuente(video_path: str, src: Path) -> None:
    """Verificación de ruta física del video antes de FFmpeg."""
    _ruta_video_valida(video_path, src)
    _tamano_video_valido(src)


def _segmento_datos(s: dict) -> tuple[float, float, str] | None:
    """(start, end, texto) del segmento. None si es inválido (tipos, texto vacío, duración)."""
    try:
        st = float(s.get("start", 0))
        en = float(s.get("end", 0))
        txt = str(s.get("text", "")).strip()
    except Exception:
        return None
    if not txt or en <= st:
        return None
    return st, en, txt


def _segmento_en_ventana(st: float, en: float, clip_start: float, clip_end: float) -> bool:
    """True si el segmento [st, en] cruza la ventana del clip."""
    return not (en < clip_start or st > clip_end)


def _segmento_shift(s: dict, clip_start: float, clip_end: float) -> dict | None:
    """Segmento validado y shifteado a 0. None si no entra en la ventana del clip."""
    datos = _segmento_datos(s)
    if datos is None:
        return None
    st, en, txt = datos
    if not _segmento_en_ventana(st, en, clip_start, clip_end):
        return None
    cs = max(st, clip_start)
    ce = min(en, clip_end)
    if ce > cs:
        shifted = {
            "start": cs - clip_start,
            "end": ce - clip_start,
            "text": txt,
            "emoji": s.get("emoji"),  # issue #117
        }
        words = _words_shift(s.get("words"), cs, ce, clip_start)
        if words:
            shifted["words"] = words
        return shifted
    return None


def _words_shift(words: Any, start: float, end: float, base: float) -> list[dict[str, Any]]:
    if not isinstance(words, list):
        return []
    return [
        shifted
        for word in words
        if (shifted := _shift_word(word, start, end, base)) is not None
    ]


def _shift_word(word: Any, start: float, end: float, base: float) -> dict[str, Any] | None:
    if not isinstance(word, dict):
        return None
    try:
        word_start = max(start, float(word["start"]))
        word_end = min(end, float(word["end"]))
    except (KeyError, TypeError, ValueError):
        return None
    text = str(word.get("text") or word.get("word") or "").strip()
    if not text or word_end <= word_start:
        return None
    return {"start": word_start - base, "end": word_end - base, "text": text}


def _emojis_en_ventana(emojis: list[dict] | None, clip_start: float, clip_end: float) -> list[dict]:
    """Emojis cuyo 'segundo' absoluto cae dentro del clip (issue #117)."""
    return [
        entrada for entrada in (emojis or [])
        if clip_start <= float(entrada.get("segundo", -1)) < clip_end
    ]


def _emoji_en_segmento(seg: dict, emojis: list[dict]) -> str | None:
    """Emoji cuyo segundo cae dentro del segmento; None si no hay."""
    st = float(seg.get("start", 0))
    en = float(seg.get("end", 0))
    return next(
        (str(e.get("emoji")) for e in emojis if st <= float(e.get("segundo", -1)) < en),
        None,
    )


def _emojis_a_segmentos(segments: list[dict], emojis: list[dict] | None, clip_start: float, clip_end: float) -> list[dict]:
    """Asigna a cada segmento el emoji contextual que cae en su ventana."""
    en_ventana = _emojis_en_ventana(emojis, clip_start, clip_end)
    if not en_ventana:
        return segments
    resultado = []
    for seg in segments:
        emoji = _emoji_en_segmento(seg, en_ventana)
        resultado.append({**seg, "emoji": emoji} if emoji else seg)
    return resultado


def _clip_titulo_desde_segmentos(segments: list[dict], clip_start: float, clip_end: float) -> list[dict]:
    """Filtra segmentos dentro del clip y shiftea a 0 (para el ASS simple)."""
    clipped = [
        shift
        for shift in (_segmento_shift(s, clip_start, clip_end) for s in segments)
        if shift is not None
    ]
    if not clipped:
        # Sin segmentos en ventana: usa todos shifteados proporcionalmente
        clipped = [{"start": 0, "end": min(3.0, clip_end - clip_start), "text": "CLIPSAI"}]
    return clipped


def _call_with_style(renderer: Any, args: tuple, kwargs: dict, style: str | None, animation: str = "none") -> Any:
    options = dict(kwargs)
    if style is not None:
        options["style"] = style
    if animation != "none":
        options["animation"] = animation
    return renderer(*args, **options)


def _ass_teaser(clip_start: float, clip_end: float, segments: list[dict], hook_sel: tuple, ass_path_obj: Path, clip_title: str | None, style: str | None = None, animation: str = "none") -> None:
    """ASS con hook: desplaza los subtítulos por el teaser antepuesto.

    La ventana se normaliza a ~5s (issue #116) para que el shift del ASS
    coincida EXACTAMENTE con el teaser que renderiza build_hook_clip.
    """
    hs, he, _ = hook_sel
    from ..services.ass_generator import generate_hooked_ass
    from ..services.ffmpeg_service import _normalizar_ventana_hook

    hs, he = _normalizar_ventana_hook(hs, he, clip_start, clip_end)
    # Convertir segments a SubtitleSegment type
    segs_for_ass = [
        {"start": float(s["start"]), "end": float(s["end"]), "text": str(s["text"]), "emoji": s.get("emoji"), **({"words": s["words"]} if s.get("words") else {})}
        for s in segments
    ]
    _call_with_style(
        generate_hooked_ass,
        (segs_for_ass, clip_start, clip_end, hs, he, ass_path_obj),
        {"title": clip_title or "clipsai"},
        style,
        animation,
    )
    logger.info("[jobs] ASS hooked generado %s (hook %.1f-%.1f, teaser normalizado 5s)", ass_path_obj, hs, he)


def _ass_simple(clip_start: float, clip_end: float, segments: list[dict], ass_path_obj: Path, clip_title: str | None, style: str | None = None, animation: str = "none") -> None:
    """ASS simple: subtítulos dentro de la ventana del clip."""
    clipped = _clip_titulo_desde_segmentos(segments, clip_start, clip_end)
    from ..services.ass_generator import write_ass_file

    _call_with_style(write_ass_file, (clipped, ass_path_obj), {"title": clip_title or "clipsai"}, style, animation)
    logger.info("[jobs] ASS simple generado %s (%s segs)", ass_path_obj, len(clipped))


def _generar_ass(clip_start: float, clip_end: float, segments: list[dict], hook_sel: tuple | None, hook_mode: str, clip_title: str | None, style: str | None = None, animation: str = "none") -> Path | None:
    """Prepara el archivo ASS (hooked o simple). None si la generación falla."""
    try:
        tmp_ass = tempfile.NamedTemporaryFile(suffix=".ass", delete=False)
        tmp_ass.close()
        ass_path_obj = Path(tmp_ass.name)
        if hook_sel and hook_mode == "teaser":
            renderer = _ass_teaser
            args = (clip_start, clip_end, segments, hook_sel, ass_path_obj, clip_title)
        else:
            renderer = _ass_simple
            args = (clip_start, clip_end, segments, ass_path_obj, clip_title)
        _call_with_style(renderer, args, {}, style, animation)
        return ass_path_obj
    except Exception as e:
        logger.warning("[jobs] ASS generación fallo, continuará sin ASS: %s", e)
        return None


def _logear_probe_ok(trimmed_path: Path, probe_res: Any) -> None:
    """Log del stream detectado por ffprobe (si el json trae streams)."""
    import json as _json

    _probe_data = _json.loads(probe_res.stdout)
    _streams = _probe_data.get("streams", [])
    if _streams:
        _w = _streams[0].get("width", "?")
        _h = _streams[0].get("height", "?")
        _dur = _streams[0].get("duration", "?")
        logger.info("[jobs] reframe input: %s (%sx%s, %ss)", trimmed_path.name, _w, _h, _dur)


def _logear_probe_reframe(trimmed_path: Path) -> None:
    """Log detallado antes del reframe para debug."""
    try:
        import subprocess as _sp
        _probe_cmd = ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height,duration", "-of", "json", str(trimmed_path)]
        _probe_res = _sp.run(_probe_cmd, capture_output=True, text=True, timeout=10)
        if _probe_res.returncode == 0 and _probe_res.stdout.strip():
            _logear_probe_ok(trimmed_path, _probe_res)
        _size = trimmed_path.stat().st_size if trimmed_path.exists() else 0
        logger.info("[jobs] reframe input size: %d bytes, exists=%s", _size, trimmed_path.exists())
    except Exception as probe_err:
        logger.warning("[jobs] no se pudo propear trimmed_path: %s", probe_err)


def _mood_teaser(hook_sel: tuple | None, sfx_mood: str) -> str:
    """mood efectivo del teaser: hook_selection.sfx_mood -> sfx_mood del render -> default."""
    meta = hook_sel[2] if hook_sel else None
    return _mood_de_seleccion({"sfx_mood": (meta or {}).get("sfx_mood")}, sfx_mood)


def _cortar_clip_intermedio(
    src: Path, clip_start: float, clip_end: float,
    hook_sel: tuple | None, hook_mode: str, trimmed_path: Path,
    sfx_mood: str = "transition",
) -> None:
    """a) Recortar por timestamps (o componer primero el teaser y el clip)."""
    from ..services.ffmpeg_service import build_hook_clip, cut_segment

    if hook_sel and hook_mode == "teaser":
        hs, he, _ = hook_sel
        build_hook_clip(src, clip_start, clip_end, hs, he, trimmed_path, sfx_mood=_mood_teaser(hook_sel, sfx_mood))
    else:
        cut_segment(src, clip_start, clip_end, trimmed_path)


def _quemar_ass_o_mover(ass_path_obj: Path | None, reframed_path: Path, final_path: Path, meta: dict) -> None:
    """Quemar ASS únicamente sobre el archivo que ya fue reencuadrado; si no hay ASS, mover."""
    from ..services.ffmpeg_service import burn_subtitles

    if ass_path_obj and ass_path_obj.is_file():
        burn_subtitles(reframed_path, ass_path_obj, final_path)
        meta["ass_applied"] = True
    else:
        shutil.move(str(reframed_path), str(final_path))


def _meta_render_final(meta: dict, hook_sel: tuple | None, hook_mode: str) -> None:
    """Clasifica el render final en meta (hook+ass / ass / hook / cut)."""
    meta["hook_applied"] = bool(hook_sel)
    if hook_sel:
        meta["hook_mode"] = hook_mode
    if meta["ass_applied"]:
        meta["render"] = "hook+ass" if hook_sel else "ass"
    else:
        meta["render"] = "hook" if hook_sel else "cut"


def _picos_post_teaser(picos: list[float] | None, hook_sel: tuple | None, hook_mode: str) -> list[float]:
    """Alinea los picos del cuerpo tras el teaser concatenado."""
    peaks = list(picos) if picos else []
    if not hook_sel or hook_mode != "teaser":
        return peaks
    from ..services.ffmpeg_service import HOOK_TEASER_DURACION

    return [peak + HOOK_TEASER_DURACION for peak in peaks]


def _reframar_y_quemar(
    trimmed_path: Path, reframed_path: Path, ass_path_obj: Path | None, final_path: Path,
    hook_sel: tuple | None, hook_mode: str, meta: dict, picos: list[float] | None = None,
    layout: str = "single_9_16", render_config: RenderConfig | None = None,
) -> None:
    """b+c) Reencuadre 9:16 obligatorio y quemado del ASS sobre el archivo reencuadrado."""
    from ..services.editor import reframe_video

    _logear_probe_reframe(trimmed_path)
    config = render_config if render_config is not None else RenderConfig()
    width, height = (int(value) for value in config.resolution.split("x"))
    zoom_peaks = _picos_post_teaser(picos, hook_sel, hook_mode)
    reframe_video(
        trimmed_path, reframed_path, aspect_ratio="9:16", picos=zoom_peaks, layout=layout,
        width=width, height=height, fps=config.fps,
        allow_stream_copy=_stream_copy_sin_transforms(ass_path_obj, config),
    )
    meta["aspect_ratio"] = "9:16"

    _quemar_ass_o_mover(ass_path_obj, reframed_path, final_path, meta)
    _meta_render_final(meta, hook_sel, hook_mode)
    logger.info(
        "[jobs] render %s 9:16 ok -> %s",
        meta["render"],
        final_path,
    )


def _stream_copy_sin_transforms(ass_path_obj: Path | None, config: RenderConfig) -> bool:
    """Autoriza copia directa solo cuando no quedan filtros de salida pendientes."""
    if ass_path_obj and ass_path_obj.is_file():
        return False
    return not _config_has_pending_filters(config)


def _config_has_pending_filters(config: RenderConfig) -> bool:
    """Detecta transformaciones adicionales declaradas en RenderConfig."""
    return bool(config.watermark or config.outro_path or config.loudnorm_enabled)


def _modo_de_hook(hook_sel: tuple | None) -> str:
    """Modo del hook seleccionado ('teaser' por defecto)."""
    hook_meta = hook_sel[2] if hook_sel and isinstance(hook_sel[2], dict) else {}
    return str(hook_meta.get("mode", "teaser"))


def _exigir_trimmed_valido(trimmed_path: Path) -> None:
    """El intermedio recortado debe existir y no estar vacío; un error aborta el render."""
    if not trimmed_path.exists() or trimmed_path.stat().st_size == 0:
        raise RuntimeError(f"trimmed_path no existe o está vacío: {trimmed_path}")


def _limpiar_ass_temporal(ass_path_obj: Path | None) -> None:
    """Elimina el ASS temporal si existió (best-effort)."""
    if ass_path_obj:
        try:
            ass_path_obj.unlink(missing_ok=True)
        except Exception:
            pass


def _hook_render_habilitado(hook_sel: tuple | None, enabled: bool, clip_index: int) -> tuple | None:
    """Aplica la opción de desactivar teaser sin alterar el fallback de render."""
    if enabled:
        return hook_sel
    logger.info("[jobs] enable_hook_teaser=False — render sin teaser para clip %s", clip_index)
    return None


def _ass_para_render(
    clip_start: float, clip_end: float, segments: list[dict], hook_sel: tuple | None,
    clip_title: str | None, emojis: list[dict] | None, render_config: RenderConfig | None,
) -> tuple[Path | None, str]:
    """Genera el ASS opcional y devuelve también el modo de hook."""
    hook_mode = _modo_de_hook(hook_sel)
    style = ass_style_for(render_config.caption_style) if render_config else None
    animation = render_config.caption_animation if render_config else "none"
    segments_con_emoji = _emojis_a_segmentos(segments, emojis, clip_start, clip_end)
    ass_args = (clip_start, clip_end, segments_con_emoji, hook_sel, hook_mode, clip_title)
    ass_path = _call_with_style(_generar_ass, ass_args, {}, style, animation) if segments_con_emoji else None
    return ass_path, hook_mode


def _render_clip_temporal(
    src: Path, clip_start: float, clip_end: float, hook_sel: tuple | None, hook_mode: str,
    ass_path: Path | None, final_path: Path, meta: dict, clip_index: int,
    render_config: RenderConfig | None, picos_zoom: list[float] | None, layout: str,
) -> None:
    """Ejecuta recorte, reencuadre, subtítulos y marca dentro del temporal."""
    with tempfile.TemporaryDirectory(prefix=f"clipsai_render_{clip_index}_") as temp_dir:
        temp_root = Path(temp_dir)
        trimmed_path = temp_root / "trimmed.mp4"
        reframed_path = temp_root / "reframed_9x16.mp4"
        sfx_mood = render_config.sfx_mood if render_config else "transition"
        _cortar_clip_intermedio(src, clip_start, clip_end, hook_sel, hook_mode, trimmed_path, sfx_mood)
        _exigir_trimmed_valido(trimmed_path)
        _reframar_y_quemar(
            trimmed_path, reframed_path, ass_path, final_path, hook_sel, hook_mode, meta,
            picos_zoom, layout, render_config,
        )
        _aplicar_watermark_local(final_path, render_config, meta)


def _render_clip_with_ass_and_hook(
    video_path: str,
    clip_start: float,
    clip_end: float,
    segments: list[dict],
    hook_sel: tuple[float, float, dict | None] | None,
    job_id: uuid.UUID,
    clip_index: int,
    clip_title: str | None,
    enable_hook_teaser: bool = True,
    sfx_mood: str = "transition",
    emojis: list[dict] | None = None,
    render_config: RenderConfig | None = None,
    picos_zoom: list[float] | None = None,
    layout: str = "single_9_16",
) -> tuple[str, dict]:
    """Construye cada clip en orden: recorte → crop 9:16 → subtítulos ASS.

    `enable_hook_teaser=False` (issue #116): render sin teaser — el hook_sel
    se ignora (cut directo + ASS simple sin shift).
    `emojis` (issue #117): emojis contextuales {segundo, emoji} del clip.
    """
    hook_sel = _hook_render_habilitado(hook_sel, enable_hook_teaser, clip_index)
    clip_start, clip_end = _validar_args_render(video_path, clip_start, clip_end, hook_sel, clip_index)
    meta: dict = {"hook_applied": False, "ass_applied": False, "render": "fallback"}
    src = Path(video_path)
    _validar_video_fuente(video_path, src)
    out_dir = STORAGE_CLIPS_DIR / str(job_id)
    out_dir.mkdir(parents=True, exist_ok=True)
    final_path = out_dir / f"{job_id}_{clip_index:02d}.mp4"
    ass_path_obj, hook_mode = _ass_para_render(
        clip_start, clip_end, segments, hook_sel, clip_title, emojis, render_config,
    )
    try:
        _render_clip_temporal(
            src, clip_start, clip_end, hook_sel, hook_mode, ass_path_obj, final_path, meta,
            clip_index, render_config, picos_zoom, layout,
        )
        return str(final_path), meta
    finally:
        _limpiar_ass_temporal(ass_path_obj)


def _extractmeaningful_title(text: str, max_words: int = 8) -> str:
    """Fallback título dinámico: primeras 5-8 palabras con significado (filtra muletillas)."""
    if not text:
        return "Clip destacado"
    pool = _pool_de_palabras(text)
    title = _titulo_desde_pool(pool, max_words)
    return title or "Clip destacado"


def _pool_de_palabras(text: str) -> list[str]:
    """Palabras del texto sin stopwords (con fallback a las originales si filtra demasiado)."""
    # Stopwords rioplatenses + genéricas
    stop = {"y","o","pero","entonces","eh","ah","bueno","o","sea","este","esta","eso","a","de","la","el","en","que","con","por","para","un","una","al","del","se","me","te","le","lo","si","no","ya","como","muy","más","mas"}
    words = re.sub(r"[^\wáéíóúñÁÉÍÓÚ\s]", " ", text).split()
    meaningful = [w for w in words if w.lower() not in stop]
    # Si filtra demasiado, usar palabras originales
    return meaningful if len(meaningful) >= 5 else words


def _titulo_desde_pool(pool: list[str], max_words: int) -> str:
    """Toma 5-8 palabras del pool, capitaliza y limita a 60 chars."""
    # Tomar 5-8 palabras
    take = min(max_words, max(5, len(pool)))
    # Priorizar hasta 7 palabras si el texto es largo
    if len(pool) > 8:
        take = 7
    title = " ".join(pool[:take]).strip()
    # Capitalizar primera letra
    if title:
        title = title[0].upper() + title[1:]
    # Limitar 60 chars
    if len(title) > 60:
        title = title[:57].rsplit(" ", 1)[0] + "..."
    return title


def _texto_de_segmento_en_ventana(s: dict, start: float, end: float) -> str | None:
    """Texto del segmento si cae dentro de la ventana [start,end]. None si no aplica."""
    try:
        st = float(s.get("start", 0))
        en = float(s.get("end", 0))
        txt = str(s.get("text", "")).strip()
    except Exception:
        return None
    if not txt or en < start or st > end:
        return None
    return txt


def _texto_combinado(segments: list[dict], start: float, end: float) -> str:
    """Textos de los segmentos en la ventana, concatenados (500 chars máx)."""
    texts = [
        txt
        for txt in (_texto_de_segmento_en_ventana(s, start, end) for s in segments)
        if txt is not None
    ]
    return " ".join(texts)[:500] if texts else ""


def _segments_to_fallback_title(segments: list[dict], start: float, end: float) -> str:
    """Busca texto de segmentos dentro de [start,end] y extrae título."""
    combined = _texto_combinado(segments, start, end)
    return _extractmeaningful_title(combined) if combined else "Clip destacado"


# Auditoría 2026-09-21: _fallback_result deshabilitado — modo 100% real
# Ya no se generan clips sintéticos. Si el engine real falla, el job debe pasar a FAILED
# para que el frontend muestre error real (no estado simulado exitoso).
def _fallback_result(video: Video | None) -> dict:  # type: ignore[no-redef]
    raise RuntimeError("Modo fallback deshabilitado — se requiere procesamiento real (Whisper + FFmpeg + LLM). Verificar video/transcripción y claves LLM.")


def _flush_stdout() -> None:
    """Flush best-effort de stdout: los handlers de logging pueden fallar sin importar."""
    try:
        sys.stdout.flush()
    except Exception:
        pass


def _iniciar_job(db: Any, job_id: uuid.UUID) -> Any:
    """Marca el job como PROCESSING al 10%. None si el job no existe."""
    job: Job | None = db.get(Job, job_id)
    if job is None:
        logger.warning("[jobs] _run_job: job %s no encontrado", job_id)
        return None
    job.status = JobStatus.PROCESSING.value
    job.progress = 10
    db.commit()
    # Persistencia inmediata ya con commit + flush
    _flush_stdout()
    logger.info("[jobs] _run_job iniciado job=%s progress=10%%", job_id)
    return job


def _exige_tamano_video(video_path_str: str) -> None:
    """El video en disco no debe pesar 0 bytes (FFmpeg con archivo corrupto)."""
    try:
        if Path(video_path_str).stat().st_size == 0:
            raise RuntimeError(f"Video vacío (0 bytes): {video_path_str}")
    except FileNotFoundError:
        raise


def _verificar_video_en_disco(video_path_str: str) -> None:
    """Valida que el filepath del video exista como archivo regular en disco."""
    if not video_path_str:
        raise FileNotFoundError("video.filepath está vacío en BD — no se puede procesar")
    if not os.path.exists(video_path_str):
        raise FileNotFoundError(f"Archivo de video no existe en disco: {video_path_str}")
    if not Path(video_path_str).is_file():
        raise FileNotFoundError(f"Video no es archivo regular: {video_path_str}")
    _exige_tamano_video(video_path_str)


def _validar_fuentes(db: Any, job: Any) -> tuple[Any, str, str]:
    """Valida filepath del video y transcripción. Devuelve (video, video_path, transcription_path).

    Raises:
        RuntimeError/FileNotFoundError: si el video o la única fuente de transcripción faltan.
    """
    video: Video | None = db.get(Video, job.video_id)
    if video is None:
        raise RuntimeError("Video asociado no encontrado")

    video_path_str = str(video.filepath or "").strip()
    _verificar_video_en_disco(video_path_str)
    transcription_path_str = _validar_transcripcion(video)
    return video, video_path_str, transcription_path_str


def _transcripcion_en_disco(video: Any) -> str:
    """Transcription_filepath en BD (vacío si no está seteado)."""
    return str(video.transcription_filepath or "").strip()


def _transcript_bd_util(video: Any) -> bool:
    """True si el campo transcript de BD tiene texto."""
    return bool(video.transcript and video.transcript.strip())


def _validar_transcripcion(video: Any) -> str:
    """Resuelve la transcripción (filepath en disco o transcript en BD). "" si no hay ninguna."""
    transcription_path_str = _transcripcion_en_disco(video)
    has_transcript_text = _transcript_bd_util(video)
    if not transcription_path_str and not has_transcript_text:
        logger.warning("[jobs] video %s sin transcription_filepath ni transcript — intentando Whisper como fallback", video.id)
        return ""
    if transcription_path_str and not os.path.exists(transcription_path_str):
        return _transcripcion_solo_en_bd(video, transcription_path_str, has_transcript_text)
    return transcription_path_str


def _transcripcion_solo_en_bd(video: Any, transcription_path_str: str, has_transcript_text: bool) -> str:
    """El archivo de transcripción no existe: se fuerza el uso del transcript de BD si hay."""
    logger.warning("[jobs] transcription_filepath no existe: %s — se usará transcript en BD si existe (len=%s)", transcription_path_str, len(video.transcript or ""))
    if not has_transcript_text:
        raise FileNotFoundError(f"Transcripción no encontrada ni en disco ni en BD: {transcription_path_str}")
    return ""  # forzar uso de transcript en BD vía fallback interno


def _actualizar_progreso_diagnostico(db: Any, job: Any, job_id: uuid.UUID, con_transcripcion: bool) -> None:
    """Log de diagnóstico + persistencia inmediata del progreso (35% con transcripción, 10% sin)."""
    if con_transcripcion:
        logger.info(f"[JOB {job_id}] Transcripción provista por el usuario. Omitiendo Whisper y avanzando a 35%.")
        pct = 35
    else:
        logger.warning(f"[JOB {job_id}] No se detectó transcripción previa. Ejecutando Whisper como fallback.")
        pct = 10
    try:
        cur_diag = db.get(Job, job_id)
        if cur_diag is not None:
            _set_progress(db, cur_diag, pct)
    except Exception as _diag_e:
        logger.warning(f"[JOB {job_id}] No se pudo persistir progress {pct}% tras diagnóstico transcripción: {_diag_e}")


def _callback_whisper(db: Any, job: Any, job_id: uuid.UUID, pct: int = 35) -> None:
    """Callback post-Whisper: actualiza progress (35%) ANTES de Claude con commit y log explícito."""
    try:
        cur = db.get(Job, job_id)
        if cur is not None:
            _set_progress(db, cur, pct)
        else:
            _set_progress(db, job, pct)
    except Exception as e:
        logger.warning(f"[jobs] No se pudo actualizar progress a {pct}% para job {job_id}: {e}")
    logger.info(f"[jobs] Job {job_id}: Transcripción Whisper completada. Avanzando a 35% e iniciando Claude.")


def _clave_claude() -> str:
    """ANTHROPIC_API_KEY del entorno, con reintento vía Settings."""
    _claude_key = os.getenv("ANTHROPIC_API_KEY", "").strip()
    if _claude_key:
        return _claude_key
    try:
        from ..config import get_settings
        return (get_settings().anthropic_api_key or "").strip()
    except Exception:
        return ""


def _log_config_claude() -> None:
    """Log de configuración Claude (verificación .env) — verifica API Key leyendo de entorno."""
    try:
        _claude_key = _clave_claude()
        if _claude_key:
            logger.info("[jobs] ANTHROPIC_API_KEY presente (prefijo %s...), modelo=%s — se usará Claude para selección semántica", _claude_key[:10], os.getenv("ANTHROPIC_MODEL", "claude-sonnet-5-5"))
        else:
            logger.warning("[jobs] ANTHROPIC_API_KEY no configurada — se usará heurística nativa (revisar backend_fastapi/app/config.py y docker-compose.yml)")
    except Exception:
        pass


def _marcar_failed_por_claude(db: Any, job_id: uuid.UUID, exc: Exception) -> None:
    """Marca el job FAILED con el mensaje exacto de error de Claude (timeout/API key)."""
    err_str = str(exc)
    try:
        fail_job = db.get(Job, job_id)
        if fail_job is not None:
            fail_job.status = JobStatus.FAILED.value
            fail_job.error_message = f"Error en Claude: {err_str}"
            # Intentar guardar también en result_metadata para observabilidad
            try:
                fail_job.result_metadata = {"error": f"Error en Claude: {err_str}", "error_type": type(exc).__name__, "engine": "claude_failed"}
            except Exception:
                pass
            db.commit()
            refund_job_credits(db, job_id)
            logger.info(f"[jobs] Job {job_id} marcado como failed por error de Claude (timeout/API key)")
    except Exception as db_e:
        logger.error(f"[jobs] No se pudo marcar job {job_id} como failed tras error Claude: {db_e}")
        try:
            db.rollback()
        except Exception:
            pass


def _es_error_de_claude(err_str: str) -> bool:
    lowered = err_str.lower()
    return (
        "claude" in lowered
        or "anthropic" in lowered
        or "timeout" in lowered
        or "Timeout" in err_str
    )


def _engine_exitoso(result: Any) -> bool:
    """True si el resultado del engine trae clips y engine native_claude/real."""
    return isinstance(result, dict) and bool(result.get("clips")) and str(result.get("engine", "")).lower() in ("native_claude", "real")


def _clip_con_claude(clips: list) -> bool:
    """True si algún clip viene marcado como semántico de Claude."""
    return any(
        "claude" in str(c.get("criterio_principal", "")).lower() or "claude" in str(c.get("engine", "")).lower()
        for c in clips
        if isinstance(c, dict)
    )


def _log_exito_claude(result: dict, engine_type: str, job_id: uuid.UUID) -> None:
    """Logs de éxito del análisis semántico según el motor usado."""
    clips = result.get("clips", [])
    if _clip_con_claude(clips) or engine_type == "native_claude":
        logger.info("Análisis de virabilidad completado exitosamente vía Claude API (job %s, %s clips semánticos)", job_id, len(clips))
    elif engine_type == "native" and os.getenv("ANTHROPIC_API_KEY", "").strip():
        logger.info("Análisis de virabilidad completado exitosamente vía Claude API (job %s, engine=%s)", job_id, engine_type)


def _log_exito_engine(result: Any, job_id: uuid.UUID) -> None:
    """Log de confirmación cuando Claude responde exitosamente."""
    try:
        if _engine_exitoso(result):
            _log_exito_claude(result, str(result.get("engine", "")).lower(), job_id)
    except Exception:
        pass


def _invocar_engine(db: Any, job: Any, job_id: uuid.UUID, video_path_str: str, transcription_path_str: str) -> Any:
    """Llama a `run_clip_engine` (modo 100% real) con callback de progreso y manejo de errores de Claude."""
    from ..services.engine import run_clip_engine

    _log_config_claude()
    logger.info("[jobs] invocando run_clip_engine video=%s transcripcion=%s job=%s", video_path_str, transcription_path_str or "<transcript BD>", job_id)

    # Resiliencia y timeouts en llamada a Claude (60-90s) — envolver con try/except explícito
    try:
        result = run_clip_engine(
            video_path_str,
            transcription_path_str or "",
            progress_callback=functools.partial(_callback_whisper, db, job, job_id),
        )
    except Exception as e:
        err_str = str(e)
        if _es_error_de_claude(err_str):
            logger.error(f"[jobs] Job {job_id}: Error en Claude: {err_str}")
            _marcar_failed_por_claude(db, job_id, e)
        # Re-lanzar para que el handler global también lo capture y haga traceback completo
        raise
    _log_exito_engine(result, job_id)
    return result


def _segmento_cache_valido(raw_segment: Any) -> dict | None:
    """{start,end,text} normalizado del segmento crudo. None si es inválido."""
    if not isinstance(raw_segment, dict):
        return None
    try:
        start_time = float(raw_segment.get("start", 0))
        end_time = float(raw_segment.get("end", 0))
        text = str(raw_segment.get("text", "")).strip()
    except (KeyError, TypeError, ValueError):
        return None
    if text and end_time > start_time >= 0:
        result = {"start": start_time, "end": end_time, "text": text}
        words = _words_shift(raw_segment.get("words"), start_time, end_time, 0.0)
        if words:
            result["words"] = words
        return result
    return None


def _normalizar_segmentos_cache(raw_segments: Any) -> list[dict]:
    """Filtra segmentos de transcripción crudos a {start,end,text} válidos."""
    return [
        valido
        for valido in (_segmento_cache_valido(raw) for raw in (raw_segments if isinstance(raw_segments, list) else []))
        if valido is not None
    ]


def _clips_de_dict(result: dict) -> list:
    """Lista de clips desde cualquiera de las claves conocidas del payload."""
    return result.get("clips") or result.get("result") or result.get("clips_generated") or []


def _clips_del_resultado(result: Any) -> list:
    """Extrae la lista de clips del payload del engine (dict o lista cruda)."""
    if isinstance(result, dict):
        return _clips_de_dict(result)
    if isinstance(result, list):
        return result
    return []


def _segmentos_crudos(result: Any) -> Any:
    """transcription_segments crudos del payload (lista vacía si no aplica)."""
    if isinstance(result, dict):
        return result.get("transcription_segments", [])
    return []


def _error_sin_clips(video: Any, job_id: uuid.UUID) -> RuntimeError:
    """Control de arrays vacíos: mensaje descriptivo en lugar de error críptico o "4"."""
    return RuntimeError(
        f"El engine real no devolvió clips (0 clips). "
        f"Posibles causas: transcripción vacía o sin segmentos detectables, "
        f"Whisper no generó segmentos (verificar audio/idioma), "
        f"LLM sin respuesta o filtrado por score. "
        f"Debug: clips_payload vacío, job={job_id}, video={video.id}. "
        f"Revisar logs whisper/LLM y verificar que el video tenga audio nítido y transcripción válida."
    )


def _extraer_resultado(result: Any, video: Any, job_id: uuid.UUID) -> tuple[list, list[dict]]:
    """Extrae clips_payload + segmentos cacheados del resultado del engine y filtra por score."""
    clips_payload = _clips_del_resultado(result)
    # Los segmentos ya vienen normalizados desde runpod_service.py
    cached_transcription_segments = _normalizar_segmentos_cache(_segmentos_crudos(result))

    if not clips_payload:
        # Esto evita que el frontend reciba solo "4" y permite diagnóstico real
        raise _error_sin_clips(video, job_id)

    # Filtrado por score medio-alto sin límite máximo (prompt: eliminar [:6]/max_clips)
    # Preservar start/end de Whisper; solo descartar por score < umbral
    _initial = len(clips_payload)
    _filtered = [c for c in clips_payload if _meets_score_threshold(c.get("score"))]
    if len(_filtered) < _initial:
        logger.info("[jobs] filtrado por score ≥6.0/60: %s → %s clips (descartados %s por score bajo)", _initial, len(_filtered), _initial - len(_filtered))
    # Sin truncamiento [:6] / max_clips — se devuelven TODOS los válidos (3, 8, 15)
    return _filtered, cached_transcription_segments


def _score_r2(item: dict) -> float | None:
    """Score del clip R2 normalizado a float (None si es inválido)."""
    try:
        return float(item["score"]) if item.get("score") is not None else None
    except (TypeError, ValueError):
        return None


def _tags_r2(item: dict) -> dict:
    """Tags de metadata para el clip del worker R2."""
    tags_r2: dict = {"url_r2": str(item.get("url_r2") or "").strip(), "_render": "runpod_r2", "has_ass": True}
    if item.get("criterio_principal"):
        tags_r2["criterio_principal"] = str(item.get("criterio_principal"))
    if item.get("hook_texto"):
        tags_r2["hook_texto"] = str(item.get("hook_texto"))
    return tags_r2


def _titulo_r2(item: dict) -> str:
    """Título del clip R2 desde cualquiera de las claves conocidas."""
    return item.get("titulo") or item.get("title") or item.get("titulo_sugerido") or item.get("name") or "Clip"


def _clip_desde_r2(item: dict, video_id: Any, job_id: uuid.UUID) -> Any:
    """Construye el Clip con la URL R2 que ya renderizó el worker."""
    from ..models import Clip as ClipR2

    start = _parse_time_to_seconds(item.get("inicio", item.get("start_time", item.get("start", 0))))
    end = _parse_time_to_seconds(item.get("fin", item.get("end_time", item.get("end", 0))))
    if end <= start:
        end = start + 30.0
    return ClipR2(
        video_id=video_id,
        job_id=job_id,
        title=str(_titulo_r2(item))[:255],
        start_time=float(start),
        end_time=float(end),
        score=_score_r2(item),
        tags=_tags_r2(item),
        storage_path=_tags_r2(item)["url_r2"],
        status="ready",
    )


def _cerrar_job_r2(db: Any, result: Any, clips_payload: list, clips_r2_to_create: list, job_id: uuid.UUID) -> bool:
    """Marca el job COMPLETED al 100% con las URLs R2 persistidas. False si el job ya no existe."""
    _cur_r2 = db.get(Job, job_id)
    if _cur_r2 is None:
        # El job ya no existe: se considera terminado por esta vía (comportamiento original)
        return True
    if isinstance(result, dict):
        result["_source"] = "runpod_r2"
        result["_r2_clip_count"] = len(clips_r2_to_create)
        result["_render_stats"] = {"total": len(clips_payload), "runpod_r2": len(clips_r2_to_create)}
    _cur_r2.result_metadata = result
    _cur_r2.status = JobStatus.COMPLETED.value
    _cur_r2.progress = 100
    _cur_r2.error_message = None
    for c in clips_r2_to_create:
        db.add(c)
    db.commit()
    _flush_stdout()
    logger.info("[jobs] job %s COMPLETED 100%% con %s clips del worker (URLs R2 persistidas, sin ffmpeg local)", job_id, len(clips_r2_to_create))
    return True


def _es_clip_r2(item: Any) -> bool:
    """True si el item del payload trae una URL http(s) en url_r2 (clip ya renderizado por el worker)."""
    if not isinstance(item, dict):
        return False
    return str(item.get("url_r2") or "").strip().lower().startswith(("http://", "https://"))


def _persistir_clips_r2(db: Any, video: Any, result: Any, clips_payload: list, job_id: uuid.UUID) -> bool:
    """Worker R2 path: si RunPod devolvió clips con url_r2, persiste las URLs y marca COMPLETED.

    El worker ya generó el clip vertical 9:16 + subtítulos ASS y lo subió a R2:
    NO ejecutar ffmpeg/reframe/editor local. Devuelve True si el job terminó por esta vía.
    """
    r2_clips = [c for c in clips_payload if _es_clip_r2(c)]
    if not r2_clips:
        return False

    def rollback_best_effort(session: Any) -> None:
        try:
            session.rollback()
        except Exception:
            pass

    video_id = getattr(video, "id", video)
    logger.info("[jobs] worker devolvió %s/%s clips con url_r2 (job=%s) — omitiendo render local", len(r2_clips), len(clips_payload), job_id)
    clips_r2_to_create = [_clip_desde_r2(item, video_id, job_id) for item in r2_clips]
    try:
        return _cerrar_job_r2(db, result, clips_payload, clips_r2_to_create, job_id)
    except (OperationalError, PendingRollbackError):
        rollback_best_effort(db)
        fresh_db = SessionLocal()
        try:
            retry_clips = [_clip_desde_r2(item, video_id, job_id) for item in r2_clips]
            return _cerrar_job_r2(fresh_db, result, clips_payload, retry_clips, job_id)
        except (OperationalError, PendingRollbackError):
            rollback_best_effort(fresh_db)
            raise
        finally:
            fresh_db.close()


def _segmentos_del_transcript_bd(video: Any) -> list[dict]:
    """Fallback final: segmentos planos estimados desde el transcript de BD."""
    if video.transcript and video.transcript.strip():
        logger.warning("[jobs] Sin segmentos Whisper, generando segmentos planos desde transcript BD")
        try:
            return _parse_transcript_text_to_segments(video.transcript)
        except Exception as parse_err:
            logger.warning("[jobs] _parse_transcript_text_to_segments falló: %s", parse_err)
    return []


def _segmentos_de_fuentes_fallback(video: Any) -> list[dict]:
    """Fallbacks 2 y 3: _load_transcription_segments y parse del transcript de BD. [] si nada."""
    try:
        segments = _load_transcription_segments(video)
        if segments:
            return segments
    except Exception as load_err:
        logger.warning("[jobs] _load_transcription_segments falló: %s", load_err)
    return _segmentos_del_transcript_bd(video)


def _log_origen_segmentos(segments: list[dict], cached: list[dict]) -> None:
    """Log del origen de los segmentos (memoria vs fallback)."""
    if cached:
        logger.info("[jobs] reutilizando %s segmentos Whisper en memoria para ASS/Hook", len(segments))
    else:
        logger.info("[jobs] usando %s segmentos de fallback para ASS/Hook", len(segments))


def _resolver_segmentos(db: Any, job: Any, video: Any, cached_transcription_segments: list[dict], job_id: uuid.UUID) -> list[dict]:
    """Issue #29: prepara segmentos para ASS + teaser con todos los fallbacks.

    Devuelve los segmentos ([] si no hubo suerte — el render continúa sin ASS).
    """
    # 1) Reusar segmentos normalizados del engine (ya vienen de runpod_service.py)
    segments = list(cached_transcription_segments)
    # 2/3) Fallback: cargar desde video/transcripción o generar desde transcript de BD
    if not segments:
        logger.warning("[jobs] Sin segmentos en caché, intentando _load_transcription_segments")
        segments = _segmentos_de_fuentes_fallback(video)

    # 4) Si aún no hay segmentos, NO lanzar error inmediatamente — permitir render sin ASS
    if not segments:
        logger.error(
            "[jobs] CRÍTICO: No hay segmentos de transcripción disponibles para ASS/Hook. "
            "Los clips se renderizarán SIN subtítulos. "
            "Causas posibles: Whisper no transcribió, transcripción vacía, formato inválido. "
            "job=%s video=%s",
            job_id, video.id
        )
        return []

    _log_origen_segmentos(segments, cached_transcription_segments)
    # 65% Finalización análisis hooks (Claude)
    try:
        _set_progress(db, job, 65)
    except Exception:
        pass
    return segments


def _tiempos_del_item(item: dict, idx: int) -> tuple[float, float]:
    """start/end del clip con clamp a 30s fuera de rango ffmpeg (2-90s)."""
    start_raw = item.get("start_time", item.get("inicio", item.get("start", 0)))
    end_raw = item.get("end_time", item.get("fin", item.get("end", 10)))
    start = _parse_time_to_seconds(start_raw)
    end = _parse_time_to_seconds(end_raw)
    if end <= start:
        end = start + 30.0
    # Clamp ffmpeg limits: 2-90s, si fuera de rango, ajusta a 30s fallback
    if not (2.0 <= (end - start) <= 90.0):
        logger.warning("[jobs] clip %s duracion %.1f fuera de rango, clamp a 30s", idx, end - start)
        end = start + 30.0
    return start, end


def _score_del_item(item: dict) -> float | None:
    """Score del clip normalizado a float (None si es inválido)."""
    score = item.get("score")
    try:
        return float(score) if score is not None else None
    except Exception:
        return None


def _tags_del_item(item: dict) -> Any:
    """Tags crudos del item; conserva dicts y listas, encapsula escalares legacy."""
    tags = item.get("tags")
    if tags is not None and not isinstance(tags, (list, dict)):
        tags = [str(tags)]
    return tags


def _titulo_del_item(item: dict) -> Any:
    """Título del item con los alias conocidos; 'Clip' si ninguno viene."""
    for clave in ("title", "titulo", "titulo_sugerido", "name"):
        valor = item.get(clave)
        if valor:
            return valor
    return "Clip"


def _emojis_del_item(item: dict) -> list:
    """Emojis del item normalizados a lista (issue #117)."""
    emojis = item.get("emojis")
    return emojis if isinstance(emojis, list) else []


def _social_copy_del_item(item: dict, title: str) -> dict:
    """Copy de redes normalizado, con alternativa determinística para datos viejos."""
    from ..services.claude_service import normalize_social_copy

    raw = item.get("social_copy")
    if not isinstance(raw, dict) and isinstance(item.get("tags"), dict):
        raw = item["tags"].get("social_copy")
    raw = dict(raw) if isinstance(raw, dict) else {}
    for key in ("tiktok_caption", "reels_caption", "shorts_title", "hashtags"):
        if key not in raw and key in item:
            raw[key] = item[key]
    return normalize_social_copy(title, raw)


def _parsear_clip_item(item: dict, idx: int) -> dict:
    """Normaliza un item del payload del engine: title, start/end (con clamp), score y tags."""
    start, end = _tiempos_del_item(item, idx)
    title = _titulo_del_item(item)
    return {
        "title": title,
        "start": start,
        "end": end,
        "score_val": _score_del_item(item),
        "tags": _tags_del_item(item),
        "emojis": _emojis_del_item(item),
        "social_copy": _social_copy_del_item(item, str(title)),
    }


def _hook_fallback_por_fallo(start: float, end: float) -> tuple:
    """Hook de emergencia: primeros 3 segundos del clip."""
    return (
        float(start),
        min(float(start) + 3.0, float(end)),
        {
            "mode": "in_clip",
            "source": "in_clip_fallback",
            "curiosity_score": None,
            "makes_sense_standalone": False,
        }
    )


def _seleccionar_hook(item: dict, datos: dict, segments: list[dict]) -> tuple | None:
    """Hook para este clip: selector del engine con fallback in-clip si explota."""
    try:
        return _select_hook_for_clip(
            float(datos["start"]), float(datos["end"]), item.get("hook_selection")
        )
    except Exception as e:
        logger.warning("[jobs] hook select fallo clip %s: %s", datos["idx"], e)
        return _hook_fallback_por_fallo(datos["start"], datos["end"])


def _log_con_hook(idx: int, datos: dict, segs_en_ventana: list, hook_sel: tuple) -> None:
    """Log del clip con hook seleccionado."""
    hs, he, hmeta = hook_sel
    modo = hmeta.get("mode", "unknown") if isinstance(hmeta, dict) else "none"
    logger.info(
        "[jobs] Clip %s: %s segmentos en ventana [%.1f-%.1f], hook de %.1f s a %.1f s (modo=%s)",
        idx, len(segs_en_ventana), datos["start"], datos["end"], hs, he, modo,
    )


def _segundos_en_ventana(segments: list[dict], datos: dict) -> list[dict]:
    """Segmentos cuya ventana solapa el clip [start,end]."""
    return [s for s in segments if s["start"] < datos["end"] and s["end"] > datos["start"]]


def _log_ventana_clip(idx: int, datos: dict, segments: list[dict], hook_sel: tuple | None) -> None:
    """Log de segmentos y hook para este clip."""
    if not segments:
        return
    segs_en_ventana = _segundos_en_ventana(segments, datos)
    if hook_sel:
        _log_con_hook(idx, datos, segs_en_ventana, hook_sel)
    else:
        logger.info(
            "[jobs] Clip %s: %s segmentos en ventana [%.1f-%.1f], SIN hook",
            idx, len(segs_en_ventana), datos["start"], datos["end"]
        )


def _sumar_stat_render(render_stats: dict, tipo_render: str) -> None:
    """Acumula el contador del tipo de render ('hook+ass', 'ass', 'hook', 'cut', fallback)."""
    if tipo_render == "hook+ass":
        render_stats["hook+ass"] += 1
    elif tipo_render == "ass":
        render_stats["ass"] += 1
    elif tipo_render == "hook":
        render_stats["hook"] += 1
    elif tipo_render in ("cut", "cut_no_ffmpeg_check"):
        render_stats["cut"] += 1
    else:
        render_stats["fallback"] += 1


def _tags_hook(base_tags: dict, hook_sel: tuple | None, hook_applied: bool) -> None:
    """Estructura legacy 'hook' en los tags del clip."""
    if not hook_applied:
        return
    hs, he, hmeta = hook_sel if hook_sel else (None, None, None)
    base_tags["hook"] = {"start": hs, "end": he, "applied": True}
    if hmeta:
        base_tags["hook"]["title"] = hmeta.get("text", "")[:120]
        base_tags["hook"]["curiosity_score"] = hmeta.get("curiosity_score")
        base_tags["hook"]["standalone"] = hmeta.get("makes_sense_standalone", False)
        base_tags["hook"]["mode"] = hmeta.get("mode", "teaser")
    base_tags["hook"]["source"] = hmeta.get("source", "in_clip_fallback") if hmeta else "in_clip_fallback"


def _enriquecer_tags(base_tags: dict, render_meta: dict, hook_sel: tuple | None, segments: list[dict], tipo_render: str) -> None:
    """Agrega metadata de hook/ass al dict de tags del clip."""
    _tags_hook(base_tags, hook_sel, bool(render_meta.get("hook_applied")))
    if render_meta.get("ass_applied"):
        base_tags["ass"] = {"applied": True, "segments": len(segments)}
    base_tags["_render"] = tipo_render


def _actualizar_progreso_render(db: Any, job_id: uuid.UUID, idx: int, total: int) -> None:
    """Progreso incremental durante el renderizado (65% -> 90%)."""
    try:
        prog = 65 + int(25 * (idx + 1) / (total or 1))
        prog = min(90, prog)
        _cur = db.get(Job, job_id)
        if _cur is not None:
            _set_progress(db, _cur, prog)
    except Exception:
        pass


def _storage_crudo(item: dict) -> Any:
    """storage_path crudo del item desde cualquiera de las claves conocidas."""
    return item.get("storage_path") or item.get("file_path") or item.get("path") or ""


def _storage_del_item(item: dict) -> str:
    """storage_path crudo del item, normalizado a string limpio."""
    storage = _storage_crudo(item)
    if not isinstance(storage, str):
        storage = str(storage) if storage is not None else ""
    return storage.strip()


def _video_origen_existe(video: Any) -> bool:
    """True si video.filepath sigue existiendo en disco al momento del render."""
    try:
        return bool(Path(video.filepath).is_file())
    except Exception:
        return False


def _registrar_fallo_render(idx: int, e: Exception, storage: str, render_stats: dict, base_tags: dict) -> None:
    """Log + tags de error + stats antes de propagar el fallo de render."""
    tb = traceback.format_exc()
    logger.warning("[jobs] render fallo clip %s (%s), fallback storage original: %s\n%s", idx, e, storage, tb)
    render_stats["fallback"] += 1
    # Mensaje descriptivo completo en lugar de solo str(e) que podía ser "4"
    err_detail = f"{type(e).__name__}: {e}\n{tb[:1500]}"
    base_tags["_render_error"] = err_detail[:800]
    base_tags["_render"] = "failed_fallback"
    # Modo real: propagates error — no se deja storage vacío simulado


def _titulo_recortado(title: Any) -> str | None:
    """Título truncado a 255 chars para el render (None si viene vacío)."""
    return str(title)[:255] if title else None


def _render_config_de_job(job: Any) -> RenderConfig:
    """Lee config persistida en metadata; sin plan/Brand Kit usa defaults sin marca."""
    metadata = getattr(job, "result_metadata", None)
    raw = metadata.get("render_config") if isinstance(metadata, dict) else None
    if not isinstance(raw, dict):
        return RenderConfig()
    try:
        return RenderConfig.model_validate(raw)
    except Exception:
        logger.warning("[jobs] render_config inválido; se renderiza sin opciones de marca")
        return RenderConfig()


def _validar_fuente_watermark_local(config: RenderConfig | None) -> None:
    """Limita paths locales a la carpeta de assets configurada, nunca paths arbitrarios."""
    if not config or not config.watermark or not config.watermark_path:
        return
    from ..services.watermark_service import validate_legacy_path

    validate_legacy_path(config.watermark_path)


def _aplicar_watermark_local(final_path: Path, config: RenderConfig | None, meta: dict) -> None:
    """Aplica solo una marca habilitada y local; la ausencia de Brand Kit es no-op."""
    watermark = config.watermark_path if config and config.watermark else None
    if not watermark or not Path(watermark).is_file():
        return
    from ..services.editor import overlay_watermark

    defaults = ("bottom_right", 0.204, 0.6)
    options = (config.watermark_position, config.watermark_scale, config.watermark_opacity)
    if options == defaults:
        overlay_watermark(final_path, watermark)
    else:
        overlay_watermark(final_path, watermark, *options)
    meta["watermark_applied"] = True


def _salida_render_valida(final_storage: str, idx: int) -> None:
    """Validación física obligatoria: el archivo recortado debe existir en storage."""
    if not final_storage or not Path(final_storage).is_file() or Path(final_storage).stat().st_size == 0:
        raise RuntimeError(f"Clip {idx} no generó archivo .mp4 físico en storage: {final_storage}")


def _renderar_clip_item(
    db: Any,
    video: Any,
    job: Any,
    job_id: uuid.UUID,
    idx: int,
    item: dict,
    datos: dict,
    segments: list[dict],
    hook_sel: tuple | None,
    total: int,
    render_stats: dict,
    base_tags: dict,
) -> str:
    """Renderiza un clip físicamente (FFmpeg + ASS), valida el archivo y devuelve el storage final.

    En modo real el error de render se propaga (no se deja storage vacío simulado).
    """
    storage = _storage_del_item(item)
    if not _video_origen_existe(video):
        # Video origen no existe — error real, sin fallback de prueba
        raise FileNotFoundError(f"Video origen no encontrado en disco: {video.filepath} — no se puede renderizar clip {idx}")

    try:
        # Pasar segments/hook solo si ASS/Hook habilitado, pero siempre renderizar físico
        final_path, render_meta = _render_clip_with_ass_and_hook(
            video.filepath, float(datos["start"]), float(datos["end"]), segments, hook_sel, job.id, idx,
            _titulo_recortado(datos["title"]), emojis=datos.get("emojis"),
            render_config=_render_config_de_job(job),
            picos_zoom=datos.get("picos_zoom"), layout=datos.get("layout", "single_9_16"),
        )
        final_storage = final_path
        tipo_render = render_meta.get("render", "fallback")
        # Actualizar stats
        _sumar_stat_render(render_stats, tipo_render)
        # Enriquecer tags con hook/ass
        _enriquecer_tags(base_tags, render_meta, hook_sel, segments, tipo_render)
        logger.info("[jobs] clip %s render %s -> %s", idx, tipo_render, final_storage)
        # Actualizar progreso incrementalmente durante renderizado (65% -> 90%)
        _actualizar_progreso_render(db, job_id, idx, total)
    except Exception as e:
        _registrar_fallo_render(idx, e, storage, render_stats, base_tags)
        raise RuntimeError(f"Render FFmpeg falló para clip {idx} [{type(e).__name__}: {e}] — ver traceback en logs") from e

    _salida_render_valida(final_storage, idx)
    return final_storage


def _crear_clip_persistible(video: Any, job: Any, datos: dict, base_tags: dict, tags: Any, final_storage: str) -> Any:
    """Instancia el ORM Clip con tags merged (base_tags si hay, si no los crudos)."""
    from ..models import Clip

    merged_tags: dict | list | None = base_tags if base_tags else tags
    title = datos["title"]
    return Clip(
        video_id=video.id,
        job_id=job.id,
        title=str(title)[:255] if title else None,
        start_time=float(datos["start"]),
        end_time=float(datos["end"]),
        score=datos["score_val"],
        tags=merged_tags,
        storage_path=final_storage or "",
        status="ready",
    )


def _base_tags_de(tags: Any, social_copy: dict | None = None) -> dict:
    """Tags del clip: metadata social normalizada y _raw_tags si corresponde."""
    base_tags: dict = dict(tags) if isinstance(tags, dict) else {}
    if isinstance(tags, list) and tags:
        base_tags["_raw_tags"] = tags
    if social_copy is not None:
        base_tags["social_copy"] = social_copy
    return base_tags


def _renderizar_clips(
    db: Any,
    video: Any,
    job: Any,
    result: Any,
    clips_payload: list,
    segments: list[dict],
    job_id: uuid.UUID,
) -> None:
    """Renderiza cada clip del payload, acumula stats y marca el job COMPLETED al 100%."""
    clips_to_create = []
    render_stats = {"total": len(clips_payload), "hook+ass": 0, "ass": 0, "hook": 0, "cut": 0, "fallback": 0}
    for idx, item in enumerate(clips_payload):
        if not isinstance(item, dict):
            continue
        datos = _parsear_clip_item(item, idx)
        datos["idx"] = idx
        _agregar_zoom_datos(result, item, datos)
        hook_sel = _seleccionar_hook(item, datos, segments) if segments else None
        _log_ventana_clip(idx, datos, segments, hook_sel)

        tags = datos["tags"]
        base_tags = _base_tags_de(tags, datos["social_copy"])
        final_storage = _renderar_clip_item(db, video, job, job_id, idx, item, datos, segments, hook_sel, len(clips_payload), render_stats, base_tags)
        clips_to_create.append(_crear_clip_persistible(video, job, datos, base_tags, tags, final_storage))

    _completar_job_exitoso(db, job_id, result, clips_to_create, render_stats, segments)


def _agregar_zoom_datos(result: Any, item: dict, datos: dict) -> None:
    """Adjunta picos relativos y layout permitido al dato de render del clip."""
    peaks = result.get("picos_rms", []) if isinstance(result, dict) else []
    datos["picos_zoom"] = _picos_de_clip(peaks, float(datos["start"]), float(datos["end"]))
    datos["layout"] = _layout_de_item(item)


def _layout_de_item(item: dict) -> str:
    """Layout válido indicado directamente o en tags del clip."""
    tags = item.get("tags") if isinstance(item.get("tags"), dict) else {}
    layout = item.get("layout") or tags.get("layout")
    return layout if layout in ("single_9_16", "podcast_split", "gameplay_split") else "single_9_16"


def _progreso_90(db: Any, job_id: uuid.UUID) -> None:
    """90% Recorte y renderizado completado."""
    try:
        _cur2 = db.get(Job, job_id)
        if _cur2 is not None:
            _set_progress(db, _cur2, 90)
    except Exception:
        pass


def _stats_al_resultado(result: Any, render_stats: dict, segments: list[dict]) -> None:
    """Guarda stats de render en result_metadata para observabilidad."""
    result["_render_stats"] = render_stats
    result["_ass_hook_enabled"] = bool(segments)
    if segments:
        result["_segments_count"] = len(segments)
    rendered_hook_count = render_stats["hook"] + render_stats["hook+ass"]
    if rendered_hook_count:
        result["_hooks_count"] = rendered_hook_count


def _validar_clips_fisicos(clips_to_create: list) -> None:
    """Validación final: todos los clips deben tener storage_path físico real."""
    for c in clips_to_create:
        if not c.storage_path or not Path(c.storage_path).is_file():
            raise RuntimeError(f"Clip '{c.title}' no generó archivo físico: {c.storage_path}")


def _completar_job_exitoso(
    db: Any,
    job_id: uuid.UUID,
    result: Any,
    clips_to_create: list,
    render_stats: dict,
    segments: list[dict],
) -> None:
    """90% → stats de render → validación física → COMPLETED 100% + commit."""
    _progreso_90(db, job_id)

    # Guardar stats de render en result_metadata para observabilidad
    try:
        _stats_al_resultado(result, render_stats, segments)
    except Exception:
        pass

    refreshed: Job | None = db.get(Job, job_id)
    if refreshed is None:
        return
    _validar_clips_fisicos(clips_to_create)

    refreshed.result_metadata = result
    refreshed.status = JobStatus.COMPLETED.value
    refreshed.progress = 100
    refreshed.error_message = None
    for c in clips_to_create:
        db.add(c)
    db.commit()
    _flush_stdout()
    logger.info("Job %s completado 100%% real (%s clips físicos: %s)", job_id, len(clips_to_create), render_stats)


def _marcar_failed_spec(db: Any, job_id: uuid.UUID, exc: Exception, error_trace: str) -> None:
    """Guardado inmediato en BD — spec: status failed con Details."""
    try:
        _spec_fail = db.get(Job, job_id)
        if _spec_fail is not None:
            _spec_fail.status = JobStatus.FAILED.value
            _spec_fail.error_message = f"{str(exc)} | Details: {error_trace[-300:]}"
            try:
                _spec_fail.result_metadata = {"error": f"{str(exc)} | Details: {error_trace[-300:]}", "error_type": type(exc).__name__, "traceback": error_trace[:3000], "engine": "real", "failed": True}
            except Exception:
                pass
            db.commit()
            refund_job_credits(db, job_id)
            _flush_stdout()
            logger.info(f"[JOB {job_id}] Guardado en BD estado failed tras error crítico")
    except Exception as _spec_db_e:
        logger.error(f"[JOB {job_id}] No se pudo guardar error crítico en BD: {_spec_db_e}")
        try:
            db.rollback()
        except Exception:
            pass


def _mensaje_expandido_corto(exc: Exception, tb_full: str, job_id: uuid.UUID) -> str:
    """Caso Error 4: str(e) era "4" por excepción mal formateada o código FFmpeg — expandir a descriptivo."""
    raw_msg = str(exc).strip()
    return (
        f"{type(exc).__name__}: {raw_msg or 'error sin mensaje'} — "
        f"Fallo en pipeline de Job {job_id}. "
        f"Posibles causas: segments vacío (Whisper sin audio), "
        f"filepath no existe, o FFmpeg args inválidos. "
        f"Traceback:\n{tb_full[:1500]}"
    )


def _es_falta_de_segmentos(tb_full: str) -> bool:
    """Traceback típico de Whisper sin audio/segmentos."""
    return "segments" in tb_full and ("IndexError" in tb_full or "list index out of range" in tb_full)


def _es_archivo_faltante(tb_full: str) -> bool:
    """Traceback típico de archivo inexistente (ya descriptivo con path)."""
    return "FileNotFoundError" in tb_full or "No such file" in tb_full


def _mensaje_por_causa_comun(descriptive: str, raw_msg: str, tb_full: str, job_id: uuid.UUID, tipo: str) -> str:
    """Detecta causas comunes para mensajes más útiles (segments vacío, archivo faltante)."""
    if _es_falta_de_segmentos(tb_full):
        return (
            "No se detectaron segmentos de audio suficientes en el video — "
            f"Whisper devolvió lista vacía o muy corta. Job {job_id}: {tipo}: {raw_msg}\n{tb_full[:1200]}"
        )
    if _es_archivo_faltante(tb_full):
        return descriptive  # ya es descriptivo con path
    return descriptive


def _mensaje_descriptivo(exc: Exception, tb_full: str, job_id: uuid.UUID) -> str:
    """Mensaje humano + tipo de excepción + traceback abreviado (no solo "4")."""
    raw_msg = str(exc).strip()
    if not raw_msg or len(raw_msg) <= 4 or raw_msg == "4":
        descriptive = _mensaje_expandido_corto(exc, tb_full, job_id)
    else:
        descriptive = f"{type(exc).__name__}: {raw_msg}\n{tb_full[:1200]}"
    return _mensaje_por_causa_comun(descriptive, raw_msg, tb_full, job_id, type(exc).__name__)


def _guardar_metadata_detallada(db: Any, failed2: Any, exc: Exception, descriptive: str, tb_full: str, error_trace: str) -> None:
    """Si el job ya estaba FAILED por spec, solo asegura el result_metadata detallado."""
    try:
        if not failed2.result_metadata or "descriptive" not in str(failed2.result_metadata):
            failed2.result_metadata = {
                "error": descriptive[:2000],
                "error_type": type(exc).__name__,
                "traceback": tb_full[:3000],
                "engine": "real",
                "failed": True,
                "spec_error": f"{str(exc)} | Details: {error_trace[-300:]}",
            }
            db.commit()
    except Exception:
        pass
    logger.info("[jobs] job %s ya marcado FAILED por spec, se preserva mensaje spec", failed2.id)


def _persistir_metadata_fallo(db: Any, failed2: Any, exc: Exception, descriptive: str, tb_full: str) -> None:
    try:
        failed2.result_metadata = {
            "error": descriptive[:2000],
            "error_type": type(exc).__name__,
            "traceback": tb_full[:3000],
            "engine": "real",
            "failed": True,
        }
    except Exception:
        # Fallback mínimo si result_metadata falla
        try:
            failed2.result_metadata = {"error": descriptive[:2000], "engine": "real", "failed": True}
        except Exception:
            pass
    db.commit()


def _ya_es_error_spec(failed2: Any) -> bool:
    """True si el job ya fue marcado FAILED por el formato spec ("| Details:")."""
    msg = failed2.error_message or ""
    return bool(failed2.error_message) and "Details:" in msg and "| Details:" in msg


def _marcar_failed_descriptivo(db: Any, job_id: uuid.UUID, exc: Exception, descriptive: str, tb_full: str, error_trace: str) -> None:
    """Segunda pasada: mensaje descriptivo (no solo "4") + metadata detallada."""
    try:
        failed2: Job | None = db.get(Job, job_id)
        if failed2 is not None:
            _aplicar_mensaje_failed(db, failed2, job_id, exc, descriptive, tb_full, error_trace)
            _persistir_metadata_fallo(db, failed2, exc, descriptive, tb_full)
            refund_job_credits(db, job_id)
            logger.info("[jobs] job %s marcado FAILED con mensaje descriptivo (%s chars)", job_id, len(descriptive))
    except Exception as db_exc:
        logger.exception("[jobs] error al marcar FAILED job=%s: %s", job_id, db_exc)
        try:
            db.rollback()
        except Exception:
            pass


def _aplicar_mensaje_failed(db: Any, failed2: Any, job_id: uuid.UUID, exc: Exception, descriptive: str, tb_full: str, error_trace: str) -> None:
    """Si ya tiene el formato spec con Details:, no sobrescribir error_message principal."""
    if _ya_es_error_spec(failed2):
        _guardar_metadata_detallada(db, failed2, exc, descriptive, tb_full, error_trace)
    else:
        failed2.status = JobStatus.FAILED.value
        failed2.error_message = descriptive[:2000]


def _manejar_fallo(db: Any, job_id: uuid.UUID, exc: Exception) -> None:
    """Wrapper global de `_run_job` — captura NINGÚN processing silencioso."""
    error_trace = traceback.format_exc()
    logger.error(f"[JOB {job_id}] ERROR CRÍTICO EN PIPELINE:\n{error_trace}")
    _flush_stdout()
    _marcar_failed_spec(db, job_id, exc, error_trace)
    # FIX legado: Capturar e imprimir Traceback completo en lugar de solo str(e) que almacenó "4"
    tb_full = error_trace
    logger.exception("Fallo irrecuperable job=%s — modo 100%% real sin fallback\nTraceback:\n%s", job_id, tb_full)
    descriptive = _mensaje_descriptivo(exc, tb_full, job_id)
    _marcar_failed_descriptivo(db, job_id, exc, descriptive, tb_full, error_trace)


def _limpiar_storage_post_job(job_id: uuid.UUID) -> None:
    """Limpieza post-job para evitar [Errno 28] en Render."""
    try:
        from ..services.storage_cleanup import cleanup_storage
        freed = cleanup_storage(max_age_hours=2)
        logger.info("[jobs] Cleanup post-job para job=%s: liberó %.2f MB", job_id, freed / (1024 * 1024))
    except Exception as cleanup_err:
        logger.warning("[jobs] Cleanup post-job falló (non-fatal) para job=%s: %s", job_id, cleanup_err)


def _tiene_transcripcion(video: Any, transcription_path_str: str) -> bool:
    """True si hay transcripción provista (archivo en disco o transcript en BD)."""
    if transcription_path_str:
        return True
    return bool(video.transcript and video.transcript.strip())


def _run_job(job_id: uuid.UUID) -> None:
    db = SessionLocal()
    try:
        # Wrapper global — inicio con log inmediato y flush
        logger.info(f"[JOB {job_id}] Inicio de procesamiento de job.")
        _flush_stdout()
        job = _iniciar_job(db, job_id)
        if job is None:
            return
        video, video_path_str, transcription_path_str = _validar_fuentes(db, job)
        video_id = video.id

        # Diagnóstico Claro de la Transcripción — logs explícitos y persistencia inmediata de progreso
        _actualizar_progreso_diagnostico(db, job, job_id, _tiene_transcripcion(video, transcription_path_str))

        # Modo 100% real — sin fallback sintético. Si el engine falla, el job pasa a FAILED con traceback completo.
        result = _invocar_engine(db, job, job_id, video_path_str, transcription_path_str)

        clips_payload, cached_segments = _extraer_resultado(result, video, job_id)
        if _persistir_clips_r2(db, video_id, result, clips_payload, job_id):
            return

        # Issue #29: preparar segmentos y hooks para ASS + teaser — flujo obligatorio Claude sin fallback heurístico
        segments = _resolver_segmentos(db, job, video, cached_segments, job_id)
        _renderizar_clips(db, video, job, result, clips_payload, segments, job_id)
    except Exception as e:
        if isinstance(e, (OperationalError, PendingRollbackError)):
            try:
                db.rollback()
            except Exception:
                pass
        _manejar_fallo(db, job_id, e)
    finally:
        db.close()
        _limpiar_storage_post_job(job_id)


def _normalizar_job_id(job_id: str) -> Any:
    """Convierte str a UUID si es posible; si no, devuelve el valor tal cual."""
    try:
        return uuid.UUID(str(job_id)) if isinstance(job_id, str) else job_id
    except Exception:
        return job_id


async def run_job_safely(job_id: str) -> None:
    """Wrapper async con try...except global para BackgroundTasks (spec)."""
    _flush_stdout()
    logger.info(f"[JOB {job_id}] Inicio de procesamiento de job.")
    jid = _normalizar_job_id(job_id)
    try:
        # Delegar a pipeline síncrono existente (convierte str a UUID si necesario)
        await asyncio.to_thread(_run_job, jid)  # type: ignore
    except Exception as e:
        error_trace = traceback.format_exc()
        logger.error(f"[JOB {job_id}] ERROR CRÍTICO EN PIPELINE:\n{error_trace}")
        _flush_stdout()
        _guardar_error_wrapper(job_id, jid, e, error_trace)
    finally:
        # Limpieza de archivos locales al finalizar el job (éxito o fracaso)
        _limpiar_storage_post_job(job_id)


def _guardar_error_wrapper(job_id: str, jid: Any, e: Exception, error_trace: str) -> None:
    """Guardar en BD de inmediato — sync version de update_job_status_in_db."""
    try:
        from ..database import SessionLocal as _SessionLocal2

        db2 = _SessionLocal2()
        try:
            _persistir_fallo_wrapper(db2, jid if jid is not None else job_id, e, error_trace)
        finally:
            db2.close()
    except Exception as _db_e:
        logger.error(f"[JOB {job_id}] No se pudo guardar error en BD desde wrapper: {_db_e}")


def _persistir_fallo_wrapper(db2: Any, job_ref: Any, e: Exception, error_trace: str) -> None:
    from ..models import Job as _Job2
    from ..models import JobStatus as _JobStatus2

    fj = db2.get(_Job2, job_ref)
    if fj is None:
        return
    fj.status = _JobStatus2.FAILED.value
    fj.error_message = f"{str(e)} | Details: {error_trace[-300:]}"
    try:
        fj.result_metadata = {"error": f"{str(e)} | Details: {error_trace[-300:]}", "error_type": type(e).__name__, "traceback": error_trace[:3000], "engine": "real", "failed": True}
    except Exception:
        pass
    db2.commit()
    refund_job_credits(db2, job_ref)
    _flush_stdout()


def _guardar_job_con_debito(
    db: Any, job: Job, user_id: uuid.UUID, duration: float, is_admin: bool, credits_exempt: bool,
) -> None:
    """Confirma juntos Job, débito y ledger; rollback completo ante cualquier fallo."""
    try:
        db.flush()
        debit_job_credits(db, user_id, job.id, duration, is_admin, credits_exempt)
        db.commit()
        db.refresh(job)
    except Exception:
        db.rollback()
        raise


def create_job_for_video(
    db: Any, video_id: uuid.UUID, background_tasks: Any,
    render_config: RenderConfig | None = None,
    video: Video | None = None,
    is_admin: bool = False,
    credits_exempt: bool = False,
) -> Job:
    """Crea el job y agenda el pipeline compartido con la subida directa."""
    video = video or db.get(Video, video_id)
    if video is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Video no encontrado")
    if render_config is not None:
        from ..services.watermark_service import normalize_config

        render_config = normalize_config(render_config, video.user_id)
        _validar_fuente_watermark_local(render_config)
    duration = resolve_video_duration(video)
    metadata = {"render_config": render_config.model_dump(exclude_none=True)} if render_config else None
    job = Job(id=uuid.uuid4(), video_id=video_id, status=JobStatus.PENDING.value, progress=0, result_metadata=metadata)
    db.add(job)
    _guardar_job_con_debito(db, job, video.user_id, duration, is_admin, credits_exempt)
    try:
        background_tasks.add_task(run_job_safely, str(job.id))
    except Exception:
        background_tasks.add_task(_run_job, job.id)
    return job


@router.post(
    "/videos/{video_id}/jobs",
    response_model=JobResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Crear Job de procesamiento para un video",
)
def create_job(
    video_id: uuid.UUID,
    db: DbSession,
    current_user: CurrentUser,
    background_tasks: BackgroundTasks,
    payload: CreateJobRequest | None = None,
) -> Job:
    video: Video | None = db.get(Video, video_id)
    if video is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Video no encontrado")
    if video.user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="No autorizado para este video")

    config = payload.render_config if payload else None
    return create_job_for_video(
        db, video.id, background_tasks, config, video=video,
        is_admin=current_user.is_admin, credits_exempt=is_credits_exempt(current_user),
    )


@router.get(
    "/jobs/{job_id}",
    response_model=JobResponse,
    summary="Consultar estado de un Job",
)
def get_job(
    job_id: uuid.UUID,
    db: DbSession,
    current_user: CurrentUser,
) -> Job:
    job: Job | None = db.get(Job, job_id)
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job no encontrado")

    video: Video | None = db.get(Video, job.video_id)
    if video is None or video.user_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job no encontrado")

    return job
