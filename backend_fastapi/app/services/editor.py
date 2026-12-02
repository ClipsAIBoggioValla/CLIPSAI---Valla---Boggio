"""Funciones de edición de video para producir clips verticales 9:16."""

from __future__ import annotations

import logging
import os
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Literal

logger = logging.getLogger(__name__)


OUTPUT_WIDTH = 1080
OUTPUT_HEIGHT = 1920
OUTPUT_ASPECT_RATIO = "9:16"
FACE_SMOOTH_ALPHA = 0.35
FACE_DEAD_ZONE = 0.015


def _validar_reframe_entrada(source: Path, aspect_ratio: str) -> None:
    """Valida aspect ratio y existencia del video de entrada."""
    if aspect_ratio != OUTPUT_ASPECT_RATIO:
        raise RuntimeError(f"Aspect ratio no soportado: {aspect_ratio!r}; se requiere '9:16'")
    if not source.is_file():
        raise RuntimeError(f"No se puede aplicar crop 9:16: video de entrada no encontrado: {source}")


def _dimensiones_ffprobe(source: Path) -> str | None:
    """Dimensiones 'WxH' del stream de video; None si no se pudo sondear."""
    probe_cmd = [
        "ffprobe", "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=width,height",
        "-of", "csv=p=0:s=x",
        str(source),
    ]
    probe = subprocess.run(probe_cmd, capture_output=True, text=True, timeout=30)
    if probe.returncode == 0 and probe.stdout.strip():
        return probe.stdout.strip()
    return None


def _dimensiones_o_aviso(source: Path) -> str | None:
    """Dimensiones del input; loguea aviso si ffprobe falla."""
    try:
        return _dimensiones_ffprobe(source)
    except Exception as probe_err:
        logger.warning("[editor] no se pudo verificar dimensiones del input: %s", probe_err)
        return None


def _fps_video(source: Path) -> float | None:
    """FPS del stream principal; None si ffprobe no puede determinarlo."""
    try:
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=r_frame_rate", "-of", "default=nw=1:nk=1", str(source)],
            capture_output=True, text=True, timeout=10,
        )
        numerator, _, denominator = probe.stdout.strip().partition("/")
        return float(numerator) / float(denominator or 1) if probe.returncode == 0 else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def _copiar_si_ya_vertical(source: Path, output: Path) -> bool:
    """Copia tal cual si el video ya es 1080x1920. False si no."""
    dims = _dimensiones_o_aviso(source)
    if dims is None:
        return False
    logger.info("[editor] reframe_video input dimensions: %s (%s)", source.name, dims)
    if dims == f"{OUTPUT_WIDTH}x{OUTPUT_HEIGHT}":
        logger.info("[editor] reframe_video: video ya es %dx%d, copiando tal cual", OUTPUT_WIDTH, OUTPUT_HEIGHT)
        import shutil
        shutil.copy2(str(source), str(output))
        return True
    return False


def _puede_copiar_vertical(
    source: Path, picos: list[float] | None, layout: str, width: int, height: int, fps: int,
) -> bool:
    """Evita re-encode solo si el archivo ya cumple el formato de salida solicitado."""
    if layout != "single_9_16" or picos or (width, height) != (OUTPUT_WIDTH, OUTPUT_HEIGHT):
        return False
    return _fps_video(source) == fps


def _copiar_vertical_si_posible(
    source: Path, output: Path, picos: list[float] | None, layout: str,
    width: int, height: int, fps: int,
) -> bool:
    """Copia una fuente vertical sin filtros solo si ya cumple toda la config."""
    if not _puede_copiar_vertical(source, picos, layout, width, height, fps):
        return False
    return _copiar_si_ya_vertical(source, output)


def _filtro_reframe(
    picos: list[float] | None = None,
    trayectoria: list[tuple[float, float]] | None = None,
    width: int = OUTPUT_WIDTH,
    height: int = OUTPUT_HEIGHT,
    fps: int = 30,
) -> str:
    """Crop-primero + scale + zoompan por picos + setsar (issue #117)."""
    from .ffmpeg_service import _filtro_zoompan

    # Crop-primero (evita frames intermedios gigantes de 3413px que causan OOM en Render)
    # Para input 1280x720 (16:9):
    #   1. crop calcula 405x720 (centrado, manteniendo aspect ratio 9:16)
    #   2. scale escala a 1080x1920
    filtros = [
        _filtro_crop_tracking_editor(trayectoria) or f"crop='if(gt(iw/ih,9/16),ih*9/16,iw)':'if(gt(iw/ih,9/16),ih,iw*16/9)'",
        f"scale={width}:{height}",
    ]
    zoom = _filtro_zoompan(picos or [], fps=fps, width=width, height=height)
    if zoom:
        filtros.append(zoom)
    filtros.extend((f"fps={fps}", "setsar=1"))
    return ",".join(filtros)


def _filtro_split_editor(
    layout: str,
    rostro_izq: list[tuple[float, float]] | None = None,
    rostro_der: list[tuple[float, float]] | None = None,
    trayectoria: list[tuple[float, float]] | None = None,
    picos: list[float] | None = None,
    width: int = OUTPUT_WIDTH,
    height: int = OUTPUT_HEIGHT,
    fps: int = 30,
) -> str:
    """Filter_complex para fuentes lado a lado: podcast 50/50, gameplay 1/3+2/3."""
    from .ffmpeg_service import _filtro_zoompan

    if layout not in ("podcast_split", "gameplay_split"):
        return _filtro_reframe_filter_complex(trayectoria, picos, width, height, fps)
    if not _trayectorias_dobles_validas(rostro_izq, rostro_der):
        logger.info("[editor] %s sin dos paneles válidos; usando reframe individual", layout)
        return _filtro_reframe_filter_complex(trayectoria, picos, width, height, fps)
    alto_camara, alto_juego = _alturas_split(layout, height)
    crop_izq = _filtro_crop_panel_editor(rostro_izq, "left", width, alto_camara)
    crop_der = _filtro_crop_panel_editor(rostro_der, "right", width, alto_juego)
    zoom_filter = _sufijo_zoom(_filtro_zoompan(picos, fps=fps, width=width, height=height))
    return (
        "[0:v]split=2[cam][game];"
        f"[cam]crop=iw/2:ih:0:0,scale={width}:{alto_camara}:force_original_aspect_ratio=increase,"
        f"{crop_izq},setsar=1[vcam];"
        f"[game]crop=iw/2:ih:iw/2:0,scale={width}:{alto_juego}:force_original_aspect_ratio=increase,"
        f"{crop_der},setsar=1[vgame];"
        f"[vcam][vgame]vstack=inputs=2{zoom_filter},fps={fps},setsar=1[v]"
    )


def _alturas_split(layout: str, height: int) -> tuple[int, int]:
    """Alturas de panel configuradas para podcast y gameplay."""
    if layout == "podcast_split":
        return height // 2, height // 2
    upper = height // 3
    return upper, height - upper


def _sufijo_zoom(filter_graph: str) -> str:
    """Sufijo opcional para insertar zoompan en un filtergraph split."""
    return f",{filter_graph}" if filter_graph else ""


def _x_panel(x: float, panel: str) -> float:
    """Convierte X global normalizada a X local de un panel split."""
    return min(max(x * 2 if panel == "left" else (x - 0.5) * 2, 0), 1)


def _filtro_crop_panel_editor(
    puntos: list[tuple[float, float]] | None, panel: str, ancho: int, alto: int,
) -> str:
    """Recorta el panel hacia su trayectoria facial; vacío mantiene centrado."""
    if not puntos:
        return f"crop={ancho}:{alto}"
    expresion = f"{_x_panel(puntos[-1][1], panel):.5f}"
    for (t0, x0), (t1, x1) in reversed(list(zip(puntos, puntos[1:]))):
        x0_local, x1_local = _x_panel(x0, panel), _x_panel(x1, panel)
        pendiente = (x1_local - x0_local) / max(t1 - t0, 0.001)
        tramo = f"{x0_local:.5f}+(t-{t0:.3f})*{pendiente:.5f}"
        expresion = f"if(lt(t,{t1:.3f}),{tramo},{expresion})"
    x_crop = f"min(max(({expresion})*iw-{ancho}/2,0),iw-{ancho})"
    return f"crop={ancho}:{alto}:'{x_crop}':0"


def _filtro_reframe_filter_complex(
    trayectoria: list[tuple[float, float]] | None, picos: list[float] | None = None,
    width: int = OUTPUT_WIDTH, height: int = OUTPUT_HEIGHT, fps: int = 30,
) -> str:
    """Envuelve el reframe single como filter_complex con salida [v]."""
    return f"[0:v]{_filtro_reframe(picos, trayectoria, width, height, fps)}[v]"


def _detectar_trayectoria_editor(source: Path) -> list[tuple[float, float]]:
    """Detecta rostros en keyframes de baja resolución; vacío mantiene crop centrado."""
    captura = None
    try:
        import cv2
        captura = cv2.VideoCapture(str(source))
        if not captura.isOpened():
            return []
        detector = _cascade_rostros_editor(cv2)
        if detector is None:
            return []
        puntos = _keyframes_editor(captura, detector, cv2)
        return _suavizar_trayectoria_editor(puntos)
    except Exception as exc:
        logger.info("[editor] face tracking no disponible; crop centrado: %s", exc)
        return []
    finally:
        if captura is not None:
            captura.release()


def _cascade_rostros_editor(cv2):
    """Carga el Haar cascade de OpenCV; None conserva el crop centrado."""
    cascade_path = os.path.join(cv2.data.haarcascades, "haarcascade_frontalface_default.xml")
    try:
        cascade = cv2.CascadeClassifier(cascade_path)
        if not cascade.empty():
            return cascade
    except Exception:
        pass
    return _cascade_rostros_temporal_editor(cv2, cascade_path)


def _cascade_rostros_temporal_editor(cv2, cascade_path: str):
    """Reintenta la carga desde un XML temporal en una ruta ASCII (Windows)."""
    try:
        directorio = tempfile.gettempdir()
        if not directorio.isascii():
            directorio = os.path.join(os.environ.get("SystemRoot", "C:\\Windows"), "Temp")
        if not directorio.isascii():
            return None
        with tempfile.TemporaryDirectory(prefix="clipsai_haar_", dir=directorio) as temporal:
            xml_temporal = Path(temporal) / "haarcascade_frontalface_default.xml"
            xml_temporal.write_bytes(Path(cascade_path).read_bytes())
            cascade = cv2.CascadeClassifier(str(xml_temporal))
            return None if cascade.empty() else cascade
    except Exception:
        return None


def _keyframes_editor(captura, detector, cv2, panel: str | None = None) -> list[tuple[float, float]]:
    """Analiza hasta 30 keyframes repartidos por todo el video."""
    fps = captura.get(cv2.CAP_PROP_FPS) or 30.0
    frames = int(captura.get(cv2.CAP_PROP_FRAME_COUNT))
    cuenta = min(int(frames / fps / 0.5) + 1, 30)
    indices = [round(i * (frames - 1) / max(cuenta - 1, 1)) for i in range(cuenta)]
    return [p for i in indices if (p := _rostro_editor(captura, detector, cv2, i, fps, panel))]


def _rostro_editor(captura, detector, cv2, indice: int, fps: float, panel: str | None = None):
    """Devuelve (timestamp, centro X) del rostro mayor en el frame."""
    captura.set(cv2.CAP_PROP_POS_FRAMES, indice)
    ok, frame = captura.read()
    if not ok:
        return None
    mitad = frame.shape[1] // 2
    frame = frame[:, :mitad] if panel == "left" else frame[:, mitad:] if panel == "right" else frame
    frame = cv2.resize(frame, (320, max(1, int(frame.shape[0] * 320 / frame.shape[1]))))
    gris = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
    detecciones = detector.detectMultiScale(gris, scaleFactor=1.1, minNeighbors=5, minSize=(20, 20))
    if len(detecciones) == 0:
        return None
    x, y, ancho, alto = max(detecciones, key=lambda caja: caja[2] * caja[3])
    centro = (x + ancho / 2) / frame.shape[1]
    if panel == "left":
        centro /= 2
    elif panel == "right":
        centro = 0.5 + centro / 2
    return indice / fps, centro


def _detectar_trayectorias_split_editor(
    source: Path,
) -> tuple[list[tuple[float, float]], list[tuple[float, float]]]:
    """Detecta un rostro por mitad para validar los layouts split."""
    captura = None
    try:
        import cv2
        captura = cv2.VideoCapture(str(source))
        if not captura.isOpened():
            return [], []
        detector = _cascade_rostros_editor(cv2)
        if detector is None:
            return [], []
        izquierda = _suavizar_trayectoria_editor(_keyframes_editor(captura, detector, cv2, "left"))
        derecha = _suavizar_trayectoria_editor(_keyframes_editor(captura, detector, cv2, "right"))
        return izquierda, derecha
    except Exception as exc:
        logger.info("[editor] detección split no disponible; reframe centrado: %s", exc)
        return [], []
    finally:
        if captura is not None:
            captura.release()


def _trayectorias_dobles_validas(
    izquierda: list[tuple[float, float]] | None,
    derecha: list[tuple[float, float]] | None,
) -> bool:
    """Exige detecciones en ambos paneles en al menos un mismo instante."""
    if not izquierda or not derecha:
        return False
    return any(abs(tiempo_izq - tiempo_der) <= 0.51 for tiempo_izq, _ in izquierda for tiempo_der, _ in derecha)


def _suavizar_trayectoria_editor(puntos: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """Suavizado EMA y dead-zone, equivalente al del worker."""
    salida = []
    for tiempo, x in sorted(puntos):
        if not salida:
            salida.append((tiempo, x))
            continue
        anterior = salida[-1][1]
        nuevo = anterior + FACE_SMOOTH_ALPHA * (x - anterior) if abs(x - anterior) > FACE_DEAD_ZONE else anterior
        salida.append((tiempo, nuevo))
    return salida


def _filtro_crop_tracking_editor(puntos: list[tuple[float, float]] | None) -> str:
    """Crop 9:16 con interpolación temporal o cadena vacía para fallback centrado."""
    if not puntos:
        return ""
    expresion = f"min(max({puntos[-1][1]:.5f},0),1)"
    for (t0, x0), (t1, x1) in reversed(list(zip(puntos, puntos[1:]))):
        pendiente = (x1 - x0) / max(t1 - t0, 0.001)
        tramo = f"min(max({x0:.5f}+(t-{t0:.3f})*{pendiente:.5f},0),1)"
        expresion = f"if(lt(t,{t1:.3f}),{tramo},{expresion})"
    x = f"if(gt(iw/ih,9/16),min(max(({expresion})*iw-ih*9/32,0),iw-ih*9/16),0)"
    ancho = "if(gt(iw/ih,9/16),ih*9/16,iw)"
    alto = "if(gt(iw/ih,9/16),ih,iw*16/9)"
    return f"crop='{ancho}':'{alto}':'{x}':0"


def _registrar_overhead_editor(deteccion: float, render: float) -> float:
    """Registra detección/render observado, en porcentaje."""
    porcentaje = 100 * deteccion / max(render, 0.001)
    logger.info("[editor] deteccion=%.3fs render=%.3fs overhead=%.2f%%", deteccion, render, porcentaje)
    return porcentaje


def _comando_reframe(
    source: Path, output: Path, picos: list[float] | None = None,
    trayectoria: list[tuple[float, float]] | None = None,
    layout: str = "single_9_16",
    rostro_izq: list[tuple[float, float]] | None = None,
    rostro_der: list[tuple[float, float]] | None = None,
    width: int = OUTPUT_WIDTH,
    height: int = OUTPUT_HEIGHT,
    fps: int = 30,
) -> list[str]:
    """Comando ffmpeg de crop-primero para 9:16 (+ zoompan si hay picos)."""
    split = layout in ("podcast_split", "gameplay_split")
    filtro = (
        _filtro_split_editor(layout, rostro_izq, rostro_der, trayectoria, picos, width, height, fps)
        if split else _filtro_reframe(picos, trayectoria, width, height, fps)
    )
    logger.info("[editor] reframe_video applying filter: %s", filtro)
    command = [
        "ffmpeg",
        "-y",
        "-i",
        str(source),
        "-filter_complex" if split else "-vf",
        filtro,
    ]
    if split:
        command.extend(["-map", "[v]", "-map", "0:a?"])
    command.extend([
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-crf",
        "20",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        "-movflags",
        "+faststart",
        str(output),
    ])
    return command


def _ejecutar_ffmpeg_reframe(
    source: Path, output: Path, timeout_seconds: int, picos: list[float] | None = None,
    trayectoria: list[tuple[float, float]] | None = None,
    layout: str = "single_9_16",
    rostro_izq: list[tuple[float, float]] | None = None,
    rostro_der: list[tuple[float, float]] | None = None,
    width: int = OUTPUT_WIDTH,
    height: int = OUTPUT_HEIGHT,
    fps: int = 30,
):
    """Corre ffmpeg para el reencuadre; RuntimeError ante arranque/timeout."""
    try:
        return subprocess.run(
            _comando_reframe(source, output, picos, trayectoria, layout, rostro_izq, rostro_der, width, height, fps),
            capture_output=True, text=True, timeout=timeout_seconds
        )
    except FileNotFoundError as exc:
        raise RuntimeError("No se pudo reencuadrar a 9:16: FFmpeg no está instalado o no está en PATH") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"No se pudo reencuadrar a 9:16: FFmpeg excedió {timeout_seconds}s") from exc
    except OSError as exc:
        raise RuntimeError(f"No se pudo iniciar FFmpeg para el reencuadre 9:16: {exc}") from exc


def _fallar_reframe(result, output: Path) -> None:
    """Elimina la salida parcial y lanza el RuntimeError del fallo de ffmpeg."""
    output.unlink(missing_ok=True)
    stderr = (result.stderr or "sin stderr")[-2500:]
    logger.error("[editor] reframe FAILED rc=%s: %s", result.returncode, stderr)
    if result.returncode == -9:
        raise RuntimeError(
            f"reframe vertical falló (memoria/ffmpeg): ffmpeg fue terminado por OOM (rc=-9). "
            f"El video de entrada puede ser demasiado grande para los recursos disponibles."
        )
    raise RuntimeError(
        f"reframe vertical falló (ffmpeg rc={result.returncode}): {stderr}"
    )


def _validar_salida_reframe(output: Path) -> None:
    """Lanza RuntimeError si ffmpeg no generó un video válido."""
    if not output.is_file() or output.stat().st_size == 0:
        output.unlink(missing_ok=True)
        raise RuntimeError(f"FFmpeg terminó el crop 9:16 sin generar un video válido: {output}")


def _sondear_salida(output: Path):
    """Sondeo ffprobe del output; RuntimeError ante fallo (borra salida)."""
    probe_command = [
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "stream=width,height",
        "-of",
        "csv=p=0:s=x",
        str(output),
    ]
    try:
        return subprocess.run(probe_command, capture_output=True, text=True, timeout=30)
    except FileNotFoundError as exc:
        output.unlink(missing_ok=True)
        raise RuntimeError("No se pudo validar el crop 9:16: ffprobe no está instalado o no está en PATH") from exc
    except subprocess.TimeoutExpired as exc:
        output.unlink(missing_ok=True)
        raise RuntimeError("No se pudo validar el crop 9:16: ffprobe excedió 30s") from exc
    except OSError as exc:
        output.unlink(missing_ok=True)
        raise RuntimeError(f"No se pudo validar el crop 9:16 con ffprobe: {exc}") from exc


def _exigir_layout(layout: str) -> None:
    """Rechaza layouts que el reframe no puede representar."""
    if layout not in ("single_9_16", "podcast_split", "gameplay_split"):
        raise RuntimeError(f"Layout no soportado: {layout!r}")


def _detectar_tracking_layout(source: Path, layout: str):
    """Obtiene trayectorias simples o dobles según el layout solicitado."""
    if layout == "single_9_16":
        return [], [], _detectar_trayectoria_editor(source)
    izquierda, derecha = _detectar_trayectorias_split_editor(source)
    return izquierda, derecha, izquierda or derecha


def _dimensiones_de_probe(probe) -> str:
    """Dimensiones de ffprobe, vacío cuando el sondeo falla."""
    return probe.stdout.strip() if probe.returncode == 0 else ""


def _error_dimensiones(dimensions: str, width: int, height: int, probe) -> str:
    """Mensaje de diagnóstico para una resolución inesperada."""
    stderr = (probe.stderr or "").strip()
    return (
        f"El reencuadre 9:16 produjo dimensiones inválidas: {dimensions or 'desconocidas'}; "
        f"esperadas {width}x{height}. {stderr}"
    )


def _validar_dimensiones_salida(output: Path, probe, width: int = OUTPUT_WIDTH, height: int = OUTPUT_HEIGHT) -> None:
    """Borra la salida y lanza RuntimeError si las dimensiones no coinciden."""
    dimensions = _dimensiones_de_probe(probe)
    if dimensions != f"{width}x{height}":
        output.unlink(missing_ok=True)
        raise RuntimeError(_error_dimensiones(dimensions, width, height, probe))


def reframe_video(
    input_video: str | Path,
    output_video: str | Path,
    aspect_ratio: Literal["9:16"] = "9:16",
    timeout_seconds: int = 300,
    picos: list[float] | None = None,
    layout: Literal["single_9_16", "podcast_split", "gameplay_split"] = "single_9_16",
    width: int = OUTPUT_WIDTH,
    height: int = OUTPUT_HEIGHT,
    fps: int = 30,
) -> str:
    """Recorta al centro y escala el video a 1080x1920; nunca devuelve el original.

    `picos` (issue #117): timestamps RMS relativos al clip para zoompan 1.0→1.12.
    El crop es FFmpeg-only, por lo que no depende de OpenCV, PyTorch o MediaPipe.
    Cualquier fallo se propaga como RuntimeError con el motivo concreto.
    """
    source = Path(input_video)
    output = Path(output_video)
    _validar_reframe_entrada(source, aspect_ratio)
    _exigir_layout(layout)
    output.parent.mkdir(parents=True, exist_ok=True)

    # Verificar dimensiones del video de entrada
    if _copiar_vertical_si_posible(source, output, picos, layout, width, height, fps):
        return str(output)

    inicio_deteccion = time.perf_counter()
    rostro_izq, rostro_der, trayectoria = _detectar_tracking_layout(source, layout)
    deteccion_seconds = time.perf_counter() - inicio_deteccion
    inicio_render = time.perf_counter()
    result = _ejecutar_ffmpeg_reframe(
        source, output, timeout_seconds, picos, trayectoria, layout, rostro_izq, rostro_der, width, height, fps
    )
    _registrar_overhead_editor(deteccion_seconds, time.perf_counter() - inicio_render)
    if result.returncode != 0:
        _fallar_reframe(result, output)
    _validar_salida_reframe(output)

    probe = _sondear_salida(output)
    _validar_dimensiones_salida(output, probe, width, height)
    return str(output)


def overlay_watermark(
    video_path: str | Path,
    watermark_path: str | Path | None,
    position: str = "bottom_right",
    scale: float = 0.204,
    opacity: float = 0.6,
) -> str:
    """Compatibilidad histórica delegando el overlay en ffmpeg_service."""
    from .ffmpeg_service import apply_watermark

    return apply_watermark(video_path, watermark_path, position=position, scale=scale, opacity=opacity)
