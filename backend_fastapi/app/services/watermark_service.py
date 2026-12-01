"""Almacenamiento y validación de assets de marca de agua por usuario."""

from __future__ import annotations

import os
import uuid
from pathlib import Path

from fastapi import HTTPException

from backend.core.schemas import RenderConfig

MAX_WATERMARK_BYTES = 5 * 1024 * 1024
_IMAGE_TYPES = {
    ".png": ("image/png", "png"),
    ".jpg": ("image/jpeg", "jpeg"),
    ".jpeg": ("image/jpeg", "jpeg"),
    ".webp": ("image/webp", "webp"),
}
_IMAGE_SIGNATURES = {
    "png": lambda data: data.startswith(b"\x89PNG\r\n\x1a\n"),
    "jpeg": lambda data: data.startswith(b"\xff\xd8\xff"),
    "webp": lambda data: len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP",
}


def asset_root() -> Path:
    configured = os.getenv("CLIPSAI_BRAND_ASSETS_DIR", "").strip()
    if configured:
        return Path(configured).expanduser().resolve()
    return Path(__file__).resolve().parents[3] / "storage" / "brand-assets"


def _user_dir(user_id: object) -> Path:
    root = asset_root()
    directory = (root / str(user_id)).resolve()
    if not directory.is_relative_to(root):
        raise HTTPException(status_code=422, detail="Directorio de assets inválido.")
    return directory


def _contained(path: Path, parent: Path) -> bool:
    try:
        path.resolve(strict=True).relative_to(parent.resolve())
        return True
    except (OSError, ValueError):
        return False


def _listable_asset(path: Path, directory: Path) -> bool:
    return path.suffix.lower() in _IMAGE_TYPES and _contained(path, directory) and path.is_file()


def _read_asset(path: Path) -> bytes:
    if path.stat().st_size > MAX_WATERMARK_BYTES:
        raise HTTPException(status_code=422, detail="La imagen supera el máximo de 5 MB.")
    return path.read_bytes()


def _image_bytes_valid(data: bytes, kind: str) -> bool:
    return bool(data) and len(data) <= MAX_WATERMARK_BYTES and _IMAGE_SIGNATURES[kind](data)


def _image_kind(filename: str, content_type: str, data: bytes) -> tuple[str, str]:
    extension = Path(filename).suffix.lower()
    allowed = _IMAGE_TYPES.get(extension)
    if allowed is None:
        raise HTTPException(status_code=422, detail="Usá una imagen PNG, JPEG o WebP con extensión y MIME coincidentes.")
    if content_type.lower() != allowed[0]:
        raise HTTPException(status_code=422, detail="Usá una imagen PNG, JPEG o WebP con extensión y MIME coincidentes.")
    if not _image_bytes_valid(data, allowed[1]):
        raise HTTPException(status_code=422, detail="La imagen no es válida o supera el máximo de 5 MB.")
    return extension, allowed[0]


def store_asset(user_id: object, filename: str, content_type: str, data: bytes) -> dict[str, str]:
    extension, _ = _image_kind(filename, content_type, data)
    directory = _user_dir(user_id)
    directory.mkdir(parents=True, exist_ok=True)
    asset_id = str(uuid.uuid4())
    destination = (directory / f"{asset_id}{extension}").resolve()
    if not destination.is_relative_to(directory):
        raise HTTPException(status_code=422, detail="Ruta de asset inválida.")
    destination.write_bytes(data)
    return {"id": asset_id, "name": destination.name}


def list_assets(user_id: object) -> list[dict[str, str]]:
    directory = _user_dir(user_id)
    if not directory.is_dir():
        return []
    assets = []
    for path in directory.iterdir():
        if not _listable_asset(path, directory):
            continue
        assets.append({"id": path.stem, "name": path.name})
    return sorted(assets, key=lambda item: item["name"].lower())


def resolve_asset(user_id: object, asset_id: str) -> Path:
    try:
        normalized_id = str(uuid.UUID(asset_id))
    except (TypeError, ValueError):
        raise HTTPException(status_code=422, detail="Referencia de marca de agua inválida.") from None
    directory = _user_dir(user_id)
    matches = [path for path in directory.glob(f"{normalized_id}.*") if path.suffix.lower() in _IMAGE_TYPES]
    if len(matches) != 1 or not _contained(matches[0], directory):
        raise HTTPException(status_code=404, detail="No se encontró la imagen de marca de agua.")
    path = matches[0]
    _image_kind(path.name, _IMAGE_TYPES[path.suffix.lower()][0], _read_asset(path))
    return path.resolve()


def validate_legacy_path(raw_path: str) -> Path:
    root = asset_root()
    candidate = Path(raw_path).expanduser().resolve()
    if not _contained(candidate, root) or candidate.suffix.lower() not in _IMAGE_TYPES or not candidate.is_file():
        raise HTTPException(status_code=422, detail="watermark_path debe ser un asset local habilitado.")
    return candidate


def normalize_config(config: RenderConfig, user_id: object) -> RenderConfig:
    if not config.watermark_asset_id:
        if config.watermark and config.watermark_path:
            validate_legacy_path(config.watermark_path)
        return config
    path = resolve_asset(user_id, config.watermark_asset_id)
    return config.model_copy(update={"watermark": True, "watermark_path": str(path)})
