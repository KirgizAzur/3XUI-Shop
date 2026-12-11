"""Загрузка и хранение пользовательских изображений оформления."""

from __future__ import annotations

import secrets
from pathlib import Path

from werkzeug.datastructures import FileStorage

from . import config

MAX_IMAGE_BYTES = 12 * 1024 * 1024

_IMAGE_HEADERS = (
    (b"\x89PNG\r\n\x1a\n", "png", "image/png"),
    (b"\xff\xd8\xff", "jpg", "image/jpeg"),
)
_WEBP_HEADER = b"RIFF"


def _detect_image(header: bytes) -> tuple[str, str] | None:
    for signature, extension, mimetype in _IMAGE_HEADERS:
        if header.startswith(signature):
            return extension, mimetype
    if (
        len(header) >= 12
        and header[:4] == _WEBP_HEADER
        and header[8:12] == b"WEBP"
    ):
        return "webp", "image/webp"
    return None


def save_image(upload: FileStorage | None, prefix: str) -> str:
    """Сохраняет изображение и возвращает безопасное имя файла."""
    if not upload or not upload.filename:
        return ""
    header = upload.stream.read(16)
    upload.stream.seek(0)
    detected = _detect_image(header)
    if not detected:
        raise ValueError("Загрузите изображение в формате PNG, JPEG или WebP")
    extension, _mimetype = detected
    upload.stream.seek(0, 2)
    size = upload.stream.tell()
    upload.stream.seek(0)
    if size <= 0:
        raise ValueError("Файл изображения пуст")
    if size > MAX_IMAGE_BYTES:
        raise ValueError("Изображение больше 12 МБ")
    filename = f"{prefix}-{secrets.token_hex(8)}.{extension}"
    upload.save(config.UPLOAD_DIR / filename)
    return filename


def delete_image(filename: str) -> None:
    """Удаляет файл изображения, если он принадлежит каталогу загрузок."""
    if not filename:
        return
    name = Path(filename).name
    if name != filename:
        return
    path = config.UPLOAD_DIR / name
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def media_path(filename: str) -> Path:
    """Возвращает путь к файлу загрузки без выхода за пределы каталога."""
    return config.UPLOAD_DIR / Path(filename).name
