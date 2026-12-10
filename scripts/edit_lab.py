#!/usr/bin/env python3
"""edit_lab.py - banco de pruebas local de edicion de clips.

Genera varias variantes editadas a partir de un clip ya recortado usando el
mismo pipeline que el editor real: RetrimPlan + retrim_service._render_pipeline.

Ejemplos:
    .venv\\Scripts\\python.exe scripts\\edit_lab.py --input clips_editados\\clip_1_vertical.mp4
    .venv\\Scripts\\python.exe scripts\\edit_lab.py --input ... --all
    .venv\\Scripts\\python.exe scripts\\edit_lab.py --list
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import traceback
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from types import SimpleNamespace
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = Path(__file__).resolve()
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.core.caption_catalog import CAPTION_ANIMATION_IDS, CAPTION_STYLE_IDS  # noqa: E402

MIN_WINDOW = 5.0
MAX_WINDOW = 90.0
HOOK_MIN_BODY = 15.0
HOOK_MAX_BODY = 60.0
HOOK_TEASER = 5.0
DEFAULT_TIMEOUT = 900
SCHEMA_VERSION = 1


class LabError(RuntimeError):
    """Error de uso o de entorno con mensaje apto para consola."""


@dataclass(frozen=True)
class MediaInfo:
    path: Path
    duration: float
    width: int
    height: int
    fps: float
    has_audio: bool
    size_bytes: int


@dataclass(frozen=True)
class Variant:
    id: str
    label: str
    description: str
    features: tuple[str, ...]
    config: dict[str, Any] = field(default_factory=dict)
    hook: bool = False
    cues: bool = True
    zoom: str = "none"  # none | rms | manual


@dataclass(frozen=True)
class PeakInfo:
    values: tuple[float, ...]
    source: str
    note: str | None = None


@dataclass(frozen=True)
class WatermarkInfo:
    path: Path | None
    generated: bool
    note: str | None = None


@dataclass
class RunContext:
    input_path: Path
    media: MediaInfo
    window: tuple[float, float]
    cues: list[dict[str, Any]]
    cues_source: str
    cues_note: str | None
    peaks: PeakInfo
    watermark: WatermarkInfo
    out_dir: Path
    command: str


def _v(
    vid: str,
    label: str,
    features: list[str],
    description: str,
    *,
    config: dict[str, Any] | None = None,
    hook: bool = False,
    cues: bool = True,
    zoom: str = "none",
) -> Variant:
    return Variant(
        id=vid,
        label=label,
        description=description,
        features=tuple(features),
        config=dict(config or {}),
        hook=hook,
        cues=cues,
        zoom=zoom,
    )


def build_variants(all_variants: bool = False) -> list[Variant]:
    """Set rapido (~8) o matriz completa (~26)."""
    quick = [
        _v(
            "01_base",
            "Render base",
            ["render base"],
            "Corte y render sin subtitulos, zoom ni marca.",
            cues=False,
        ),
        _v(
            "02_subtitulos",
            "Subtitulos",
            ["subtitulos"],
            "Cues sinteticos con el estilo por defecto.",
            config={"caption_style": "karaoke_yellow", "caption_animation": "none"},
        ),
        _v(
            "03_word_pop",
            "Word pop",
            ["subtitulos", "animacion word_pop"],
            "Animacion palabra por palabra en verde neon.",
            config={"caption_style": "neon_green", "caption_animation": "word_pop"},
        ),
        _v(
            "04_karaoke",
            "Karaoke",
            ["subtitulos", "animacion karaoke"],
            "Estilo minimal blanco con karaoke.",
            config={"caption_style": "minimal_white", "caption_animation": "karaoke"},
        ),
        _v(
            "05_zoom_rms",
            "Zoom RMS",
            ["zoom RMS", "subtitulos"],
            "Zoom dinamico en los picos de audio.",
            config={"caption_style": "karaoke_yellow", "caption_animation": "none"},
            zoom="rms",
        ),
        _v(
            "06_hook_impact",
            "Hook + SFX impact",
            ["hook teaser", "SFX impact", "subtitulos"],
            "Teaser B&W de 5s y SFX impact en la transicion.",
            config={
                "caption_style": "karaoke_yellow",
                "caption_animation": "none",
                "sfx_mood": "impact",
            },
            hook=True,
        ),
        _v(
            "07_watermark",
            "Watermark",
            ["watermark", "subtitulos"],
            "Marca sintetica arriba a la derecha.",
            config={
                "caption_style": "karaoke_yellow",
                "caption_animation": "none",
                "watermark": True,
                "watermark_position": "top_right",
                "watermark_scale": 0.18,
                "watermark_opacity": 0.8,
            },
        ),
        _v(
            "08_combo",
            "Combo completo",
            [
                "hook teaser",
                "SFX tension",
                "zoom RMS",
                "watermark",
                "subtitulos",
                "720x1280",
                "24 fps",
            ],
            "Hook + zoom + watermark + word_pop a 720x1280/24.",
            config={
                "caption_style": "neon_green",
                "caption_animation": "word_pop",
                "sfx_mood": "tension",
                "watermark": True,
                "watermark_position": "top_left",
                "watermark_scale": 0.18,
                "watermark_opacity": 0.9,
                "resolution": "720x1280",
                "fps": 24,
            },
            hook=True,
            zoom="rms",
        ),
    ]
    if not all_variants:
        return quick

    extras: list[Variant] = []
    style_animations = [
        ("karaoke_yellow", "word_pop", "Amarillo word_pop"),
        ("karaoke_yellow", "karaoke", "Amarillo karaoke"),
        ("neon_green", "none", "Neon plano"),
        ("neon_green", "karaoke", "Neon karaoke"),
        ("minimal_white", "none", "Minimal plano"),
        ("minimal_white", "word_pop", "Minimal word_pop"),
    ]
    for style, animation, label in style_animations:
        extras.append(
            _v(
                f"10_{style}_{animation}",
                label,
                ["subtitulos", f"animacion {animation}"],
                f"Estilo {style} con animacion {animation}.",
                config={"caption_style": style, "caption_animation": animation},
            )
        )

    for mood, label, feature in [
        ("tension", "Hook + SFX tension", "SFX tension"),
        ("transition", "Hook + SFX transition", "SFX transition"),
        ("none", "Hook sin SFX", "sin SFX"),
    ]:
        extras.append(
            _v(
                f"20_hook_{mood}",
                label,
                ["hook teaser", feature, "subtitulos"],
                f"Teaser B&W de 5s con {feature}.",
                config={
                    "caption_style": "karaoke_yellow",
                    "caption_animation": "none",
                    "sfx_mood": mood,
                },
                hook=True,
            )
        )

    watermark_variants = [
        ("30_wm_bottom_left", "Marca abajo izquierda", "bottom_left", 0.204, 0.6),
        ("31_wm_bottom_right", "Marca abajo derecha", "bottom_right", 0.204, 0.6),
        ("32_wm_top_left", "Marca arriba izquierda", "top_left", 0.204, 0.6),
        ("33_wm_small", "Marca chica", "bottom_right", 0.10, 0.5),
        ("34_wm_large", "Marca grande", "top_right", 0.35, 1.0),
    ]
    for vid, label, position, scale, opacity in watermark_variants:
        extras.append(
            _v(
                vid,
                label,
                ["watermark", "subtitulos", f"scale {scale}", f"opacity {opacity}"],
                f"Marca de agua en {position} con escala {scale} y opacidad {opacity}.",
                config={
                    "caption_style": "karaoke_yellow",
                    "caption_animation": "none",
                    "watermark": True,
                    "watermark_position": position,
                    "watermark_scale": scale,
                    "watermark_opacity": opacity,
                },
            )
        )

    extras.extend(
        [
            _v(
                "40_720p30",
                "720x1280 @ 30",
                ["720x1280", "subtitulos"],
                "Salida 720x1280 a 30 fps.",
                config={"resolution": "720x1280", "fps": 30},
            ),
            _v(
                "41_1080p60",
                "1080x1920 @ 60",
                ["1080x1920", "60 fps", "subtitulos"],
                "Salida 1080x1920 a 60 fps.",
                config={"resolution": "1080x1920", "fps": 60},
            ),
            _v(
                "50_zoom_manual",
                "Zoom manual",
                ["zoom manual", "subtitulos"],
                "Zoom en picos fijos al 20%, 45% y 70%.",
                zoom="manual",
            ),
            _v(
                "60_combo_60fps",
                "Combo 60 fps",
                [
                    "hook teaser",
                    "SFX transition",
                    "zoom RMS",
                    "watermark",
                    "subtitulos",
                    "1080x1920",
                    "60 fps",
                ],
                "Combo completo a 1080x1920/60.",
                config={
                    "caption_style": "neon_green",
                    "caption_animation": "karaoke",
                    "sfx_mood": "transition",
                    "watermark": True,
                    "watermark_position": "bottom_right",
                    "watermark_scale": 0.204,
                    "watermark_opacity": 0.6,
                    "resolution": "1080x1920",
                    "fps": 60,
                },
                hook=True,
                zoom="rms",
            ),
        ]
    )
    return quick + extras


@lru_cache(maxsize=1)
def _load_pipeline() -> SimpleNamespace:
    """Importa el pipeline real una sola vez por proceso."""
    from backend.core.schemas import RenderConfig
    from backend_fastapi.app.services import engine, ffmpeg_service, retrim_service

    return SimpleNamespace(
        RenderConfig=RenderConfig,
        RetrimPlan=retrim_service.RetrimPlan,
        retrim_service=retrim_service,
        ffmpeg_service=ffmpeg_service,
        engine=engine,
    )


def _require_binary(name: str) -> str:
    path = shutil.which(name)
    if not path:
        raise LabError(f"No encontre '{name}' en PATH. Instala FFmpeg y volve a intentar.")
    return path


def _ffprobe_json(path: Path) -> dict[str, Any]:
    cmd = [
        _require_binary("ffprobe"),
        "-v",
        "error",
        "-show_entries",
        "format=duration,size:stream=codec_type,width,height,r_frame_rate,avg_frame_rate",
        "-of",
        "json",
        str(path),
    ]
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise LabError(f"No pude ejecutar ffprobe: {exc}") from exc
    if result.returncode != 0:
        detail = (result.stderr or "").strip()[:500] or "sin stderr"
        raise LabError(f"ffprobe fallo para {path}: {detail}")
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise LabError(f"ffprobe devolvio JSON invalido para {path}: {exc}") from exc


def _parse_fraction(value: Any) -> float:
    if not value:
        return 0.0
    numerator, _, denominator = str(value).partition("/")
    try:
        return float(numerator) / float(denominator or 1)
    except (TypeError, ValueError, ZeroDivisionError):
        return 0.0


def probe_media(path: Path) -> MediaInfo:
    if not path.is_file():
        raise LabError(f"No existe el clip de entrada: {path}")
    data = _ffprobe_json(path)
    streams = data.get("streams") or []
    video = next((s for s in streams if s.get("codec_type") == "video"), None)
    if video is None:
        raise LabError(f"El archivo no tiene stream de video: {path}")
    fmt = data.get("format") or {}
    try:
        duration = float(fmt.get("duration") or 0.0)
        size_bytes = int(fmt.get("size") or path.stat().st_size)
    except (TypeError, ValueError):
        duration = 0.0
        size_bytes = path.stat().st_size
    width = int(video.get("width") or 0)
    height = int(video.get("height") or 0)
    fps = _parse_fraction(video.get("avg_frame_rate")) or _parse_fraction(video.get("r_frame_rate"))
    has_audio = any(s.get("codec_type") == "audio" for s in streams)
    if duration <= 0:
        raise LabError(f"No pude determinar la duracion de {path}.")
    if width <= 0 or height <= 0:
        raise LabError(f"No pude determinar las dimensiones de {path}.")
    return MediaInfo(
        path=path,
        duration=duration,
        width=width,
        height=height,
        fps=fps,
        has_audio=has_audio,
        size_bytes=size_bytes,
    )


def resolve_window(duration: float, start: float, end: float | None) -> tuple[float, float]:
    if start < 0:
        raise LabError("--start no puede ser negativo.")
    if start >= duration:
        raise LabError(f"--start ({start:.3f}s) debe ser menor que la duracion ({duration:.3f}s).")
    if end is None:
        end = min(duration, start + MAX_WINDOW)
    if end > duration + 0.05:
        raise LabError(f"--end ({end:.3f}s) supera la duracion del clip ({duration:.3f}s).")
    end = min(end, duration)
    length = end - start
    if length < MIN_WINDOW:
        raise LabError(f"La ventana debe durar al menos {MIN_WINDOW:.0f}s (recibido: {length:.3f}s).")
    if length > MAX_WINDOW:
        raise LabError(f"La ventana no puede superar {MAX_WINDOW:.0f}s (recibido: {length:.3f}s).")
    return round(start, 3), round(end, 3)


SYNTHETIC_PHRASES = (
    "ESTE ES UN CLIP DE PRUEBA",
    "PROBANDO EL EDITOR DE CLIPSAI",
    "SUBTITULOS ESTILO KARAOKE",
    "ZOOM AUTOMATICO POR AUDIO",
    "MARCA DE AGUA Y RESOLUCION",
    "HOOK CON TEASER EN BLANCO Y NEGRO",
    "SFX DE TRANSICION",
    "TODO LISTO PARA RUNPOD",
)


def _words_for(text: str, start: float, end: float) -> list[dict[str, Any]]:
    parts = text.split()
    if not parts:
        return []
    step = (end - start) / len(parts)
    return [
        {
            "start": round(start + index * step, 3),
            "end": round(start + (index + 1) * step, 3),
            "text": part,
        }
        for index, part in enumerate(parts)
    ]


def synthetic_cues(window: tuple[float, float], max_cues: int = 40) -> list[dict[str, Any]]:
    start, end = window
    duration = end - start
    slot = max(1.6, min(3.0, duration / 12.0))
    cues: list[dict[str, Any]] = []
    cursor = start
    index = 0
    while cursor < end - 0.05 and len(cues) < max_cues:
        cue_end = min(end, cursor + slot)
        if cue_end - cursor < 0.35:
            break
        text = SYNTHETIC_PHRASES[index % len(SYNTHETIC_PHRASES)]
        cues.append(
            {
                "start": round(cursor, 3),
                "end": round(cue_end, 3),
                "text": text,
                "words": _words_for(text, cursor, cue_end),
            }
        )
        cursor = cue_end + 0.08
        index += 1
    return cues


def _get_any(raw: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in raw and raw[key] is not None:
            return raw[key]
    return None


def _normalize_word(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    text = _get_any(raw, "text", "word", "token")
    start = _get_any(raw, "start", "start_time")
    end = _get_any(raw, "end", "end_time")
    if text is None or start is None or end is None:
        return None
    try:
        start_f, end_f = float(start), float(end)
    except (TypeError, ValueError):
        return None
    text_s = str(text).strip()
    if not text_s or end_f <= start_f:
        return None
    return {"start": start_f, "end": end_f, "text": text_s}


def _normalize_segment(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    words_raw = _get_any(raw, "words", "tokens")
    words: list[dict[str, Any]] = []
    if isinstance(words_raw, list):
        words = [word for word in (_normalize_word(item) for item in words_raw) if word]
    text = _get_any(raw, "text", "sentence")
    if text is None and words:
        text = " ".join(word["text"] for word in words)
    start = _get_any(raw, "start", "start_time")
    end = _get_any(raw, "end", "end_time")
    if start is None and words:
        start = words[0]["start"]
    if end is None and words:
        end = words[-1]["end"]
    if text is None or start is None or end is None:
        return None
    try:
        start_f, end_f = float(start), float(end)
    except (TypeError, ValueError):
        return None
    text_s = str(text).strip()
    if not text_s or end_f <= start_f:
        return None
    segment: dict[str, Any] = {"start": start_f, "end": end_f, "text": text_s}
    if words:
        segment["words"] = words
    return segment


def _group_words(words: list[dict[str, Any]], max_words: int = 7, max_gap: float = 0.8) -> list[dict[str, Any]]:
    groups: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    for word in words:
        if current and (len(current) >= max_words or word["start"] - current[-1]["end"] > max_gap):
            groups.append(current)
            current = []
        current.append(word)
    if current:
        groups.append(current)
    return [
        {
            "start": group[0]["start"],
            "end": group[-1]["end"],
            "text": " ".join(word["text"] for word in group),
            "words": group,
        }
        for group in groups
    ]


def _extract_segments(data: Any) -> list[dict[str, Any]]:
    items: list[Any] = []
    if isinstance(data, list):
        items = data
    elif isinstance(data, dict):
        for key in ("segments", "transcription_segments", "cues", "subtitles", "result"):
            value = data.get(key)
            if isinstance(value, list):
                items = value
                break
        else:
            words_value = data.get("words")
            if isinstance(words_value, list):
                words = [word for word in (_normalize_word(item) for item in words_value) if word]
                return _group_words(words)
    normalized = [segment for segment in (_normalize_segment(item) for item in items) if segment]
    if normalized:
        return normalized
    words = [word for word in (_normalize_word(item) for item in items) if word]
    if words and len(words) == len(items):
        return _group_words(words)
    return []


def load_cues(
    window: tuple[float, float],
    transcript_path: Path | None,
    text: str | None,
) -> tuple[list[dict[str, Any]], str, str | None]:
    pipeline = _load_pipeline()
    if transcript_path:
        if not transcript_path.is_file():
            raise LabError(f"No existe el transcript: {transcript_path}")
        try:
            data = json.loads(transcript_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise LabError(f"No pude leer el transcript {transcript_path}: {exc}") from exc
        segments = _extract_segments(data)
        if not segments:
            raise LabError(f"El transcript no tiene segmentos utilizables: {transcript_path}")
        cues = pipeline.retrim_service._cues_from_segments(segments, window)
        if not cues:
            raise LabError("El transcript no tiene cues dentro de la ventana seleccionada.")
        return cues, "transcript", f"{transcript_path.name}: {len(cues)} cues"
    if text and text.strip():
        try:
            cues = pipeline.retrim_service._cues_from_text(text.strip(), window)
        except Exception as exc:
            raise LabError(f"No pude convertir --text en cues: {exc}") from exc
        return cues, "text", f"--text: {len(cues)} cues"
    cues = synthetic_cues(window)
    return cues, "synthetic", f"{len(cues)} cues sinteticos"


def _manual_peaks(duration: float) -> list[float]:
    if duration <= 0:
        return []
    return [round(duration * fraction, 3) for fraction in (0.20, 0.45, 0.70)]


def compute_peaks(input_path: Path, window: tuple[float, float], has_audio: bool) -> PeakInfo:
    start, end = window
    if not has_audio:
        return PeakInfo(
            values=tuple(_manual_peaks(end - start)),
            source="manual",
            note="El clip no tiene audio; picos sinteticos.",
        )
    pipeline = _load_pipeline()
    note: str | None = None
    try:
        absolute = pipeline.engine._picos_zoom_de_video(input_path)
    except Exception as exc:
        absolute = []
        note = f"Fallo el analisis RMS ({exc}); picos sinteticos."
    values = sorted(
        {
            round(float(peak) - start, 3)
            for peak in absolute
            if start <= float(peak) < end
        }
    )
    values = [peak for peak in values if 0 <= peak < (end - start)][:10]
    if not values:
        return PeakInfo(
            values=tuple(_manual_peaks(end - start)),
            source="manual",
            note=note or "RMS no devolvio picos en la ventana; picos sinteticos.",
        )
    return PeakInfo(values=tuple(values), source="rms", note=note)


def ensure_watermark(out_dir: Path, explicit: Path | None) -> WatermarkInfo:
    if explicit:
        path = explicit.expanduser().resolve()
        if not path.is_file():
            raise LabError(f"No existe el watermark: {path}")
        return WatermarkInfo(path=path, generated=False)
    path = out_dir / "assets" / "watermark.png"
    if path.is_file() and path.stat().st_size > 0:
        return WatermarkInfo(path=path, generated=True, note="PNG sintetico reutilizado.")
    path.parent.mkdir(parents=True, exist_ok=True)
    graph = (
        "color=c=0x00E5FF:s=320x100:d=1,format=rgba,"
        "drawbox=x=0:y=0:w=iw:h=ih:color=black@0.8:t=6"
    )
    cmd = [
        _require_binary("ffmpeg"),
        "-v",
        "error",
        "-y",
        "-f",
        "lavfi",
        "-i",
        graph,
        "-frames:v",
        "1",
        str(path),
    ]
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    if result.returncode != 0 or not path.is_file() or path.stat().st_size == 0:
        detail = (result.stderr or "").strip()[:500] or "sin stderr"
        raise LabError(f"No pude generar el watermark sintetico: {detail}")
    return WatermarkInfo(path=path, generated=True, note="PNG sintetico generado con FFmpeg.")


def _config_for_variant(variant: Variant, watermark: WatermarkInfo) -> dict[str, Any]:
    base: dict[str, Any] = {
        "caption_style": "karaoke_yellow",
        "caption_animation": "none",
        "watermark": False,
        "watermark_path": None,
        "watermark_position": "bottom_right",
        "watermark_scale": 0.204,
        "watermark_opacity": 0.6,
        "resolution": "1080x1920",
        "fps": 30,
        "loudnorm_enabled": False,
        "enable_hook_teaser": bool(variant.hook),
        "sfx_mood": "transition" if variant.hook else "none",
    }
    base.update(variant.config)
    if not variant.hook:
        base["sfx_mood"] = "none"
    if base.get("watermark"):
        if watermark.path is None:
            raise LabError("La variante pide watermark pero no hay PNG disponible.")
        base["watermark_path"] = str(watermark.path)
    else:
        base["watermark_path"] = None
    return base


def variant_window(variant: Variant, base_window: tuple[float, float]) -> tuple[float, float]:
    if not variant.hook:
        return base_window
    start, end = base_window
    return start, min(end, start + HOOK_MAX_BODY)


def hook_available(base_window: tuple[float, float], media: MediaInfo) -> bool:
    start, end = base_window
    body_end = min(end, start + HOOK_MAX_BODY)
    return (body_end - start) >= HOOK_MIN_BODY and start + HOOK_TEASER <= media.duration


def _variant_peaks(variant: Variant, peaks: PeakInfo, body_duration: float) -> tuple[list[float], str]:
    if variant.zoom == "none":
        return [], "none"
    if variant.zoom == "manual":
        return _manual_peaks(body_duration), "manual"
    values = [peak for peak in peaks.values if 0 <= peak < body_duration][:10]
    if not values:
        return _manual_peaks(body_duration), "manual"
    return values, peaks.source


def build_plan_data(variant: Variant, ctx: RunContext) -> dict[str, Any]:
    pipeline = _load_pipeline()
    start, end = variant_window(variant, ctx.window)
    if variant.hook and not hook_available(ctx.window, ctx.media):
        raise LabError("El hook necesita un cuerpo de 15-60s.")
    hook = (start, start + HOOK_TEASER) if variant.hook else None
    cues: list[dict[str, Any]] = []
    if variant.cues:
        cues = pipeline.retrim_service._cues_from_segments(ctx.cues, (start, end))
    picos, picos_source = _variant_peaks(variant, ctx.peaks, end - start)
    config_data = _config_for_variant(variant, ctx.watermark)
    try:
        config = pipeline.RenderConfig(**config_data)
    except Exception as exc:
        raise LabError(f"Config invalida para {variant.id}: {exc}") from exc
    return {
        "id": variant.id,
        "label": variant.label,
        "description": variant.description,
        "features": list(variant.features),
        "status": "planned",
        "source": str(ctx.input_path),
        "start": start,
        "end": end,
        "title": f"edit_lab {variant.id}",
        "window": [start, end],
        "hook": list(hook) if hook else None,
        "cues": len(cues),
        "cues_data": cues,
        "picos_zoom": picos,
        "picos_source": picos_source,
        "config": config.model_dump(),
        "output": f"videos/{variant.id}.mp4",
    }


def _run_child(plan_path: Path, result_path: Path) -> int:
    """Proceso hijo: renderiza un unico plan y escribe el resultado en JSON."""
    started = time.monotonic()
    try:
        data = json.loads(plan_path.read_text(encoding="utf-8"))
        pipeline = _load_pipeline()
        config = pipeline.RenderConfig(**data["config"])
        plan = pipeline.RetrimPlan(
            source=Path(data["source"]),
            start=float(data["start"]),
            end=float(data["end"]),
            cues=list(data.get("cues_data") or data.get("cues") or []),
            hook=tuple(data["hook"]) if data.get("hook") else None,
            config=config,
            title=str(data["title"]),
            picos_zoom=[float(peak) for peak in data.get("picos_zoom", [])],
        )
        output = Path(data["output"])
        output.parent.mkdir(parents=True, exist_ok=True)
        render_started = time.monotonic()
        pipeline.retrim_service._render_pipeline(plan, output)
        result = {
            "ok": True,
            "render_seconds": round(time.monotonic() - render_started, 2),
        }
    except Exception as exc:
        result = {
            "ok": False,
            "error": f"{type(exc).__name__}: {exc}",
            "traceback": traceback.format_exc(),
            "render_seconds": round(time.monotonic() - started, 2),
        }
        print(result["traceback"], file=sys.stderr)
    result_path.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    return 0 if result.get("ok") else 1


def _kill_tree(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                capture_output=True,
                timeout=30,
            )
        else:
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except Exception:
        pass
    if proc.poll() is None:
        try:
            proc.kill()
        except Exception:
            pass


def _communicate_after_kill(proc: subprocess.Popen[str]) -> tuple[str, str]:
    """Recolecta stdout/stderr sin quedar colgado si un nieto conserva los pipes."""
    try:
        return proc.communicate(timeout=30)
    except subprocess.TimeoutExpired:
        try:
            proc.kill()
        except Exception:
            pass
        try:
            return proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            return "", ""


def _run_render(plan_data: dict[str, Any], output: Path, timeout: int) -> dict[str, Any]:
    output.parent.mkdir(parents=True, exist_ok=True)
    if output.exists():
        output.unlink()
    with tempfile.TemporaryDirectory(prefix="edit_lab_") as tmp_name:
        tmp = Path(tmp_name)
        plan_path = tmp / "plan.json"
        result_path = tmp / "result.json"
        plan_path.write_text(json.dumps(plan_data, ensure_ascii=False), encoding="utf-8")
        cmd = [
            sys.executable,
            str(SCRIPT_PATH),
            "--_render-one",
            str(plan_path),
            str(result_path),
        ]
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
        popen_kwargs: dict[str, Any] = {}
        if os.name == "nt":
            popen_kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            popen_kwargs["start_new_session"] = True
        proc = subprocess.Popen(
            cmd,
            cwd=str(ROOT),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=env,
            **popen_kwargs,
        )
        started = time.monotonic()
        try:
            stdout, stderr = proc.communicate(timeout=timeout if timeout > 0 else None)
        except subprocess.TimeoutExpired:
            _kill_tree(proc)
            stdout, stderr = _communicate_after_kill(proc)
            return {
                "ok": False,
                "error": f"Timeout de {timeout}s",
                "log": (stdout or "") + (stderr or ""),
                "wall_seconds": round(time.monotonic() - started, 2),
            }
        except KeyboardInterrupt:
            _kill_tree(proc)
            raise
        wall_seconds = round(time.monotonic() - started, 2)
        if result_path.exists():
            try:
                result = json.loads(result_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                result = {"ok": False, "error": f"Resultado invalido del hijo: {exc}"}
        else:
            result = {
                "ok": False,
                "error": f"El proceso hijo termino con codigo {proc.returncode} sin resultado.",
            }
        result["log"] = (stdout or "") + (stderr or "")
        result["wall_seconds"] = wall_seconds
        return result


def _human_size(size: int | None) -> str:
    if not size:
        return "0 B"
    value = float(size)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024 or unit == "GB":
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} GB"


def _verify_output(output: Path, plan: dict[str, Any], expect_audio: bool) -> dict[str, Any]:
    if not output.is_file() or output.stat().st_size == 0:
        raise LabError("El render no produjo un MP4 valido.")
    probe = probe_media(output)
    width, height = (int(part) for part in str(plan["config"]["resolution"]).split("x"))
    expected_fps = float(plan["config"]["fps"])
    warnings: list[str] = []
    if (probe.width, probe.height) != (width, height):
        warnings.append(f"resolucion {probe.width}x{probe.height} != {width}x{height}")
    if abs(probe.fps - expected_fps) > 0.6:
        warnings.append(f"fps {probe.fps:.2f} != {expected_fps:.2f}")
    if expect_audio and not probe.has_audio:
        warnings.append("el clip de entrada tenia audio y la salida no")
    return {
        "duration": round(probe.duration, 3),
        "size_bytes": probe.size_bytes,
        "width": probe.width,
        "height": probe.height,
        "fps": round(probe.fps, 3),
        "has_audio": probe.has_audio,
        "warnings": warnings,
    }


def _base_record(
    variant: Variant,
    ctx: RunContext,
    status: str,
    plan: dict[str, Any] | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    start, end = variant_window(variant, ctx.window)
    record: dict[str, Any] = {
        "id": variant.id,
        "label": variant.label,
        "description": variant.description,
        "features": list(variant.features),
        "status": status,
        "reason": reason,
        "window": [start, end],
        "hook": [start, start + HOOK_TEASER] if variant.hook else None,
        "cues": 0,
        "picos_zoom": [],
        "picos_source": "none",
        "config": {},
        "output": None,
        "duration": None,
        "size_bytes": None,
        "width": None,
        "height": None,
        "fps": None,
        "has_audio": None,
        "warnings": [],
        "error": None,
        "log": None,
        "render_seconds": None,
        "wall_seconds": None,
    }
    if plan:
        record.update(
            {
                "window": plan["window"],
                "hook": plan["hook"],
                "cues": plan["cues"],
                "picos_zoom": plan["picos_zoom"],
                "picos_source": plan["picos_source"],
                "config": plan["config"],
                "output": plan["output"],
            }
        )
    return record


def run_variants(
    variants: list[Variant],
    ctx: RunContext,
    timeout: int,
    fail_fast: bool,
) -> list[dict[str, Any]]:
    videos_dir = ctx.out_dir / "videos"
    logs_dir = ctx.out_dir / "logs"
    videos_dir.mkdir(parents=True, exist_ok=True)
    logs_dir.mkdir(parents=True, exist_ok=True)
    results: list[dict[str, Any]] = []
    total = len(variants)
    for index, variant in enumerate(variants, 1):
        prefix = f"[{index}/{total}] {variant.id}"
        if variant.hook and not hook_available(ctx.window, ctx.media):
            reason = "hook no disponible: el cuerpo debe durar 15-60s"
            print(f"{prefix} ... omitido ({reason})", flush=True)
            results.append(_base_record(variant, ctx, "skipped", reason=reason))
            continue
        try:
            plan = build_plan_data(variant, ctx)
        except LabError as exc:
            print(f"{prefix} ... ERROR: {exc}", flush=True)
            record = _base_record(variant, ctx, "error", reason=str(exc))
            record["error"] = str(exc)
            results.append(record)
            if fail_fast:
                break
            continue
        output = ctx.out_dir / plan["output"]
        print(f"{prefix} ...", end=" ", flush=True)
        started = time.monotonic()
        try:
            child = _run_render({**plan, "output": str(output)}, output, timeout)
        except Exception as exc:
            child = {
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
                "log": traceback.format_exc(),
            }
        wall_seconds = round(time.monotonic() - started, 2)
        log_path = logs_dir / f"{variant.id}.log"
        log_text = child.get("log") or "(sin salida)"
        if child.get("traceback"):
            log_text += "\n" + str(child["traceback"])
        log_path.write_text(log_text, encoding="utf-8")
        record = _base_record(variant, ctx, "ok", plan=plan)
        record["log"] = log_path.relative_to(ctx.out_dir).as_posix()
        record["wall_seconds"] = wall_seconds
        record["render_seconds"] = child.get("render_seconds")
        if not child.get("ok"):
            record["status"] = "error"
            record["error"] = child.get("error") or "Fallo el render."
            record["partial"] = output.is_file() and output.stat().st_size > 0
            print(f"ERROR: {record['error']}", flush=True)
        else:
            try:
                probe = _verify_output(output, plan, ctx.media.has_audio)
            except LabError as exc:
                record["status"] = "error"
                record["error"] = str(exc)
                print(f"ERROR: {exc}", flush=True)
            else:
                record.update(probe)
                if probe["warnings"]:
                    print(f"ok con avisos ({'; '.join(probe['warnings'])})", flush=True)
                else:
                    print(f"ok {probe['duration']:.2f}s {_human_size(probe['size_bytes'])}", flush=True)
        results.append(record)
        if record["status"] == "error" and fail_fast:
            break
    return results


def build_manifest(ctx: RunContext, results: list[dict[str, Any]], elapsed: float) -> dict[str, Any]:
    counts = {"ok": 0, "error": 0, "skipped": 0}
    for record in results:
        status = str(record.get("status") or "error")
        counts[status] = counts.get(status, 0) + 1
    return {
        "schema": SCHEMA_VERSION,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "command": ctx.command,
        "input": {
            "path": str(ctx.input_path),
            "duration": round(ctx.media.duration, 3),
            "width": ctx.media.width,
            "height": ctx.media.height,
            "fps": round(ctx.media.fps, 3),
            "has_audio": ctx.media.has_audio,
            "size_bytes": ctx.media.size_bytes,
        },
        "window": {"start": ctx.window[0], "end": ctx.window[1], "duration": round(ctx.window[1] - ctx.window[0], 3)},
        "cues": {
            "source": ctx.cues_source,
            "count": len(ctx.cues),
            "note": ctx.cues_note,
        },
        "peaks": {
            "source": ctx.peaks.source,
            "count": len(ctx.peaks.values),
            "values": list(ctx.peaks.values),
            "note": ctx.peaks.note,
        },
        "watermark": {
            "path": str(ctx.watermark.path) if ctx.watermark.path else None,
            "generated": ctx.watermark.generated,
            "note": ctx.watermark.note,
        },
        "summary": {
            "total": len(results),
            "ok": counts.get("ok", 0),
            "error": counts.get("error", 0),
            "skipped": counts.get("skipped", 0),
            "elapsed_seconds": round(elapsed, 2),
        },
        "variants": results,
    }


def write_manifest(out_dir: Path, manifest: dict[str, Any]) -> Path:
    path = out_dir / "manifest.json"
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


_GALLERY_CSS = """
:root { color-scheme: dark; --bg:#0d1117; --card:#161b22; --line:#30363d; --text:#e6edf3; --muted:#8b949e; --ok:#3fb950; --warn:#d29922; --err:#f85149; --accent:#58a6ff; }
* { box-sizing: border-box; }
body { margin:0; font-family: ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif; background:var(--bg); color:var(--text); }
header { padding:32px 24px 16px; max-width:1600px; margin:0 auto; }
h1 { margin:0 0 8px; font-size:1.8rem; }
h2 { margin:0; font-size:1.05rem; }
a { color:var(--accent); text-decoration:none; }
a:hover { text-decoration:underline; }
.muted { color:var(--muted); }
.stats { display:flex; gap:10px; flex-wrap:wrap; margin-top:16px; }
.stat { background:var(--card); border:1px solid var(--line); border-radius:10px; padding:8px 12px; font-size:.9rem; }
.grid { max-width:1600px; margin:0 auto; padding:8px 24px 40px; display:grid; grid-template-columns:repeat(auto-fill, minmax(320px, 1fr)); gap:18px; }
.card { background:var(--card); border:1px solid var(--line); border-radius:14px; overflow:hidden; display:flex; flex-direction:column; }
.card.error { border-color:var(--err); }
.card.skipped { opacity:.7; }
.card-head { padding:14px 16px 8px; display:flex; align-items:center; gap:10px; }
.badge { font-size:.7rem; font-weight:700; letter-spacing:.06em; padding:3px 7px; border-radius:999px; background:#21262d; color:var(--muted); }
.badge.ok { color:var(--ok); }
.badge.error { color:var(--err); }
.badge.skipped { color:var(--warn); }
video { width:100%; background:#000; aspect-ratio:9/16; object-fit:contain; }
.body { padding:12px 16px 16px; display:flex; flex-direction:column; gap:10px; }
.desc { margin:0; color:var(--muted); font-size:.9rem; }
.chips { display:flex; flex-wrap:wrap; gap:6px; margin:0; padding:0; list-style:none; }
.chips li { font-size:.72rem; background:#21262d; border:1px solid var(--line); border-radius:999px; padding:3px 8px; color:var(--muted); }
dl { display:grid; grid-template-columns:auto 1fr; gap:4px 10px; margin:0; font-size:.82rem; }
dt { color:var(--muted); }
dd { margin:0; text-align:right; }
.msg { border-radius:8px; padding:8px 10px; font-size:.82rem; }
.msg.error { background:rgba(248,81,73,.12); color:#ffb4ae; }
.msg.warn { background:rgba(210,153,34,.12); color:#f0c674; }
details { font-size:.8rem; }
pre { background:#0b0f14; border:1px solid var(--line); border-radius:8px; padding:10px; overflow:auto; max-height:260px; }
footer { max-width:1600px; margin:0 auto; padding:0 24px 32px; color:var(--muted); font-size:.8rem; }
"""


def _status_label(status: str) -> str:
    return {"ok": "OK", "error": "ERROR", "skipped": "OMITIDO"}.get(status, status.upper())


def _gallery_card(record: dict[str, Any]) -> str:
    status = str(record.get("status") or "error")
    label = html.escape(str(record.get("label") or record.get("id") or ""))
    vid = html.escape(str(record.get("id") or ""))
    description = html.escape(str(record.get("description") or ""))
    features = "".join(f"<li>{html.escape(str(feature))}</li>" for feature in record.get("features") or [])
    video_html = ""
    output = record.get("output")
    if status == "ok" and output:
        src = html.escape(str(output), quote=True)
        video_html = f'<video controls preload="metadata" src="{src}"></video>'
    elif status == "error" and record.get("partial") and output:
        src = html.escape(str(output), quote=True)
        video_html = f'<p class="muted">Archivo parcial:</p><video controls preload="metadata" src="{src}"></video>'
    messages = ""
    if record.get("reason"):
        messages += f'<div class="msg warn">{html.escape(str(record["reason"]))}</div>'
    if record.get("error"):
        messages += f'<div class="msg error">{html.escape(str(record["error"]))}</div>'
    for warning in record.get("warnings") or []:
        messages += f'<div class="msg warn">{html.escape(str(warning))}</div>'
    rows = []
    if record.get("duration") is not None:
        rows.append(("Duracion", f"{float(record['duration']):.2f}s"))
    if record.get("size_bytes") is not None:
        rows.append(("Tamano", _human_size(int(record["size_bytes"]))))
    if record.get("width") and record.get("height"):
        rows.append(("Salida", f"{record['width']}x{record['height']} @ {float(record.get('fps') or 0):.0f} fps"))
    if record.get("render_seconds") is not None:
        rows.append(("Render", f"{float(record['render_seconds']):.1f}s"))
    if record.get("window"):
        rows.append(("Ventana", f"{record['window'][0]:.2f}-{record['window'][1]:.2f}s"))
    if record.get("cues"):
        rows.append(("Cues", str(record["cues"])))
    if record.get("picos_zoom"):
        rows.append(("Picos", f"{len(record['picos_zoom'])} ({record.get('picos_source')})"))
    rows_html = "".join(f"<dt>{html.escape(key)}</dt><dd>{html.escape(value)}</dd>" for key, value in rows)
    config_json = html.escape(json.dumps(record.get("config") or {}, ensure_ascii=False, indent=2))
    log_html = ""
    if record.get("log"):
        log_html = f'<p><a href="{html.escape(str(record["log"]), quote=True)}">Ver log</a></p>'
    return f"""
    <article class="card {status}">
      <div class="card-head"><span class="badge {status}">{_status_label(status)}</span><h2>{label}</h2></div>
      {video_html}
      <div class="body">
        <p class="muted"><code>{vid}</code></p>
        <p class="desc">{description}</p>
        <ul class="chips">{features}</ul>
        {messages}
        <dl>{rows_html}</dl>
        {log_html}
        <details><summary>Config</summary><pre>{config_json}</pre></details>
      </div>
    </article>"""


def write_gallery(out_dir: Path, ctx: RunContext, manifest: dict[str, Any]) -> Path:
    summary = manifest["summary"]
    cards = "".join(_gallery_card(record) for record in manifest["variants"])
    input_info = manifest["input"]
    stats = (
        f'<span class="stat">Total: {summary["total"]}</span>'
        f'<span class="stat">OK: {summary["ok"]}</span>'
        f'<span class="stat">Errores: {summary["error"]}</span>'
        f'<span class="stat">Omitidos: {summary["skipped"]}</span>'
        f'<span class="stat">Tiempo: {summary["elapsed_seconds"]:.1f}s</span>'
    )
    content = f"""<!doctype html>
<html lang="es">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Edit Lab - {html.escape(ctx.input_path.stem)}</title>
<style>{_GALLERY_CSS}</style>
</head>
<body>
<header>
  <h1>Edit Lab</h1>
  <p class="muted">{html.escape(str(input_info["path"]))} - {input_info["duration"]:.2f}s - {input_info["width"]}x{input_info["height"]} @ {input_info["fps"]:.0f} fps</p>
  <p class="muted">Cues: {html.escape(str(manifest["cues"]["source"]))} ({manifest["cues"]["count"]}) - Ventana: {manifest["window"]["start"]:.2f}-{manifest["window"]["end"]:.2f}s - <a href="manifest.json">manifest.json</a></p>
  <div class="stats">{stats}</div>
</header>
<main class="grid">{cards}
</main>
<footer>
  <p>Comando: <code>{html.escape(ctx.command)}</code></p>
  <p>Generado por <code>scripts/edit_lab.py</code>. Los archivos viven en <code>storage/</code> (ignorado por git).</p>
</footer>
</body>
</html>
"""
    path = out_dir / "index.html"
    path.write_text(content, encoding="utf-8")
    return path


def write_readme(out_dir: Path, ctx: RunContext, manifest: dict[str, Any]) -> Path:
    lines = [
        f"# Edit Lab - {ctx.input_path.stem}",
        "",
        "Banco de pruebas local de las funciones de edicion de ClipsAI.",
        "",
        "## Entrada",
        "",
        f"- Archivo: `{ctx.input_path}`",
        f"- Duracion: {ctx.media.duration:.2f}s",
        f"- Tamano: {ctx.media.width}x{ctx.media.height} @ {ctx.media.fps:.2f} fps",
        f"- Audio: {'si' if ctx.media.has_audio else 'no'}",
        f"- Ventana: {ctx.window[0]:.3f}-{ctx.window[1]:.3f}s",
        "",
        "## Subtitulos",
        "",
        f"- Fuente: `{ctx.cues_source}` ({len(ctx.cues)} cues)",
        f"- Nota: {ctx.cues_note or 'sin nota'}",
        "- Para usar una transcripcion real: `--transcript whisper.json`.",
        "- Para texto propio: `--text \"...\"`.",
        "",
        "## Variantes",
        "",
        "| # | Variante | Estado | Duracion | Tamano | Funciones |",
        "|---|---|---|---|---|---|",
    ]
    for record in manifest["variants"]:
        duration = f"{float(record['duration']):.2f}s" if record.get("duration") is not None else "-"
        size = _human_size(int(record["size_bytes"])) if record.get("size_bytes") is not None else "-"
        features = ", ".join(str(feature) for feature in record.get("features") or [])
        lines.append(
            f"| `{record['id']}` | {record['label']} | {_status_label(record['status'])} | {duration} | {size} | {features} |"
        )
    lines.extend(
        [
            "",
            "## Como se genero",
            "",
            "```powershell",
            ctx.command,
            "```",
            "",
            "## Notas",
            "",
            "- `loudnorm` no se aplica en el pipeline de retrim; queda en `false` para no simular una funcion inexistente.",
            "- Los hooks requieren un cuerpo de 15-60s. Si el clip es mas corto, las variantes de hook se omiten; si es mas largo, el cuerpo se recorta a 60s.",
            "- El teaser B&W dura 5s y se antepone al cuerpo.",
            "- La marca de agua sintetica se genera con FFmpeg si no pasas `--watermark`.",
            "- El tracking facial usa el Haar cascade de OpenCV; si falta, cae a crop centrado.",
            "- Los MP4, logs y este README viven bajo `storage/`, ignorado por git.",
            "",
            f"Galeria: [index.html](index.html) - Manifest: [manifest.json](manifest.json)",
            "",
        ]
    )
    path = out_dir / "README.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def _print_variants(variants: list[Variant], all_variants: bool = False) -> None:
    header = (
        f"{'ID':<24} {'Variante':<26} {'Hook':<5} {'Zoom':<7} "
        f"{'Marca':<14} {'Resolucion':<11} {'FPS':<4} Funciones"
    )
    print(header)
    print("-" * len(header))
    for variant in variants:
        mark = variant.config.get("watermark_position", "-") if variant.config.get("watermark") else "-"
        resolution = variant.config.get("resolution", "1080x1920")
        fps = variant.config.get("fps", 30)
        print(
            f"{variant.id:<24} {variant.label:<26} "
            f"{'si' if variant.hook else '-':<5} {variant.zoom:<7} "
            f"{mark:<14} {resolution:<11} {fps:<4} {', '.join(variant.features)}"
        )
    print()
    if all_variants:
        print(f"Total: {len(variants)} variantes (matriz completa).")
    else:
        print(f"Total: {len(variants)} variantes. Usa --all para la matriz completa.")
    print(f"Estilos: {', '.join(CAPTION_STYLE_IDS)}")
    print(f"Animaciones: {', '.join(CAPTION_ANIMATION_IDS)}")


def _select_variants(args: argparse.Namespace) -> list[Variant]:
    available = build_variants(all_variants=args.all)
    if not args.only:
        return available
    requested = [item.strip() for item in args.only.split(",") if item.strip()]
    if not requested:
        raise LabError("--only no tiene IDs validos.")
    by_id = {variant.id: variant for variant in available}
    unknown = [item for item in requested if item not in by_id]
    if unknown:
        raise LabError(
            f"IDs desconocidos en --only: {', '.join(unknown)}. "
            f"Validos: {', '.join(by_id)}"
        )
    seen: set[str] = set()
    selected: list[Variant] = []
    for item in requested:
        if item not in seen:
            seen.add(item)
            selected.append(by_id[item])
    return selected


def default_out_dir(input_path: Path) -> Path:
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", input_path.stem).strip("_") or "clip"
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return ROOT / "storage" / "edit_lab" / f"{stem}_{stamp}"


def _print_dry_run(records: list[dict[str, Any]]) -> None:
    header = f"{'ID':<24} {'Estado':<9} {'Ventana':<17} {'Hook':<13} {'Cues':<5} {'Zoom':<10} {'Marca':<16} Salida"
    print(header)
    print("-" * len(header))
    for record in records:
        status = "plan" if record["status"] == "planned" else record["status"]
        window = record.get("window") or [0, 0]
        hook = record.get("hook")
        hook_text = f"{hook[0]:.1f}-{hook[1]:.1f}" if hook else "-"
        config = record.get("config") or {}
        mark = config.get("watermark_position", "-") if config.get("watermark") else "-"
        resolution = config.get("resolution", "1080x1920")
        fps = config.get("fps", 30)
        output = record.get("output") or "-"
        print(
            f"{record['id']:<24} {status:<9} "
            f"{window[0]:.2f}-{window[1]:.2f}      {hook_text:<13} "
            f"{record.get('cues', 0):<5} {record.get('picos_source', 'none'):<10} "
            f"{mark:<16} {resolution}@{fps} -> {output}"
        )
        if record.get("reason"):
            print(f"  motivo: {record['reason']}")


def write_dry_run(
    out_dir: Path,
    ctx: RunContext,
    variants: list[Variant],
) -> tuple[Path, list[dict[str, Any]]]:
    records: list[dict[str, Any]] = []
    for variant in variants:
        if variant.hook and not hook_available(ctx.window, ctx.media):
            reason = "hook no disponible: el cuerpo debe durar 15-60s"
            records.append(_base_record(variant, ctx, "skipped", reason=reason))
            continue
        try:
            plan = build_plan_data(variant, ctx)
        except LabError as exc:
            record = _base_record(variant, ctx, "error", reason=str(exc))
            record["error"] = str(exc)
            records.append(record)
            continue
        records.append(_base_record(variant, ctx, "planned", plan=plan))
    payload = {
        "schema": SCHEMA_VERSION,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "command": ctx.command,
        "input": {
            "path": str(ctx.input_path),
            "duration": round(ctx.media.duration, 3),
            "width": ctx.media.width,
            "height": ctx.media.height,
            "fps": round(ctx.media.fps, 3),
            "has_audio": ctx.media.has_audio,
        },
        "window": {"start": ctx.window[0], "end": ctx.window[1]},
        "cues": {"source": ctx.cues_source, "count": len(ctx.cues), "note": ctx.cues_note},
        "peaks": {
            "source": ctx.peaks.source,
            "count": len(ctx.peaks.values),
            "values": list(ctx.peaks.values),
            "note": ctx.peaks.note,
        },
        "watermark": {
            "path": str(ctx.watermark.path) if ctx.watermark.path else None,
            "generated": ctx.watermark.generated,
            "note": ctx.watermark.note,
        },
        "variants": records,
    }
    path = out_dir / "dry_run.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path, records


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="edit_lab.py",
        description="Genera variantes editadas de un clip usando el pipeline real de ClipsAI.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Ejemplos:\n"
            "  .venv\\Scripts\\python.exe scripts\\edit_lab.py --input clips_editados\\clip_1_vertical.mp4\n"
            "  .venv\\Scripts\\python.exe scripts\\edit_lab.py --input ... --all\n"
            "  .venv\\Scripts\\python.exe scripts\\edit_lab.py --input ... --only 01_base,06_hook_impact\n"
            "  .venv\\Scripts\\python.exe scripts\\edit_lab.py --input ... --dry-run\n"
            "  .venv\\Scripts\\python.exe scripts\\edit_lab.py --list\n"
        ),
    )
    parser.add_argument("-i", "--input", type=Path, help="Clip de entrada ya recortado.")
    parser.add_argument("-o", "--out", type=Path, help="Carpeta de salida (default: storage/edit_lab/<clip>_<fecha>).")
    parser.add_argument("--all", action="store_true", help="Genera la matriz completa (~26 variantes).")
    parser.add_argument("--only", help="IDs separados por coma, por ejemplo 01_base,06_hook_impact.")
    parser.add_argument("--list", action="store_true", help="Lista las variantes y sale.")
    parser.add_argument("--dry-run", action="store_true", help="Muestra el plan sin renderizar.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--transcript", type=Path, help="JSON de transcripcion (Whisper o similar).")
    group.add_argument("--text", help="Texto propio para repartir como subtitulos.")
    parser.add_argument("--watermark", type=Path, help="PNG de marca de agua (default: se genera uno sintetico).")
    parser.add_argument("--start", type=float, default=0.0, help="Inicio de la ventana en segundos (default: 0).")
    parser.add_argument("--end", type=float, default=None, help="Fin de la ventana en segundos (default: fin del clip).")
    parser.add_argument(
        "--timeout",
        type=int,
        default=DEFAULT_TIMEOUT,
        help=f"Timeout por variante en segundos; 0 = sin limite (default: {DEFAULT_TIMEOUT}).",
    )
    parser.add_argument("--fail-fast", action="store_true", help="Detiene la corrida al primer error.")
    parser.add_argument("--_render-one", nargs=2, metavar=("PLAN", "RESULT"), help=argparse.SUPPRESS)
    return parser


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    args = parser.parse_args(raw_argv)
    if args._render_one:
        return _run_child(Path(args._render_one[0]), Path(args._render_one[1]))
    if args.list:
        _print_variants(build_variants(all_variants=args.all), all_variants=args.all)
        return 0
    if not args.input:
        parser.error("--input es obligatorio (o usa --list).")
    try:
        input_path = args.input.expanduser().resolve()
        variants = _select_variants(args)
        media = probe_media(input_path)
        window = resolve_window(media.duration, args.start, args.end)
        cues, cues_source, cues_note = load_cues(window, args.transcript, args.text)
        peaks = compute_peaks(input_path, window, media.has_audio)
        out_dir = args.out.expanduser().resolve() if args.out else default_out_dir(input_path)
        if out_dir.exists() and not out_dir.is_dir():
            raise LabError(f"La salida existe y no es una carpeta: {out_dir}")
        out_dir.mkdir(parents=True, exist_ok=True)
        watermark = ensure_watermark(out_dir, args.watermark)
        command = subprocess.list2cmdline([sys.executable, str(SCRIPT_PATH), *raw_argv])
        ctx = RunContext(
            input_path=input_path,
            media=media,
            window=window,
            cues=cues,
            cues_source=cues_source,
            cues_note=cues_note,
            peaks=peaks,
            watermark=watermark,
            out_dir=out_dir,
            command=command,
        )
        print(f"[edit_lab] input: {input_path} ({media.duration:.2f}s, {media.width}x{media.height}, {media.fps:.2f} fps, audio={'si' if media.has_audio else 'no'})")
        print(f"[edit_lab] ventana: {window[0]:.3f}-{window[1]:.3f}s")
        print(f"[edit_lab] cues: {cues_source} ({len(cues)})")
        print(f"[edit_lab] picos: {peaks.source} ({len(peaks.values)})")
        if peaks.note:
            print(f"[edit_lab] aviso picos: {peaks.note}")
        print(f"[edit_lab] watermark: {watermark.path} ({'sintetico' if watermark.generated else 'propio'})")
        print(f"[edit_lab] salida: {out_dir}")
        if args.dry_run:
            dry_path, records = write_dry_run(out_dir, ctx, variants)
            print()
            _print_dry_run(records)
            print()
            print(f"[edit_lab] dry-run escrito en {dry_path}")
            return 0
        print(f"[edit_lab] variantes: {len(variants)}")
        started = time.monotonic()
        results = run_variants(variants, ctx, args.timeout, args.fail_fast)
        elapsed = time.monotonic() - started
        manifest = build_manifest(ctx, results, elapsed)
        manifest_path = write_manifest(out_dir, manifest)
        gallery_path = write_gallery(out_dir, ctx, manifest)
        readme_path = write_readme(out_dir, ctx, manifest)
        summary = manifest["summary"]
        print()
        print(
            f"[edit_lab] listo en {elapsed:.1f}s: {summary['ok']} ok, "
            f"{summary['error']} con error, {summary['skipped']} omitidos"
        )
        errors = [record["id"] for record in results if record["status"] == "error"]
        if errors:
            print(f"[edit_lab] errores: {', '.join(errors)}")
        print(f"[edit_lab] galeria: {gallery_path}")
        print(f"[edit_lab] manifest: {manifest_path}")
        print(f"[edit_lab] readme: {readme_path}")
        return 0 if summary["error"] == 0 else 1
    except LabError as exc:
        print(f"[edit_lab] error: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("[edit_lab] interrumpido.", file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
