import uuid
from dataclasses import dataclass

from fastapi import HTTPException, UploadFile, status

from app.services.providers.storage.registry import get_storage_provider

ALLOWED_IMAGE_EXTENSIONS = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}
_URL_PREFIXES = ("http://", "https://", "file://")


@dataclass(frozen=True)
class StoredImage:
    key: str
    """A bare storage key, not a URL (see app/schemas/doctor.py for how keys become URLs)."""
    content_type: str
    size_bytes: int
    data: bytes


_PNG_SIGNATURE = bytes([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A])
_JPEG_SIGNATURE = bytes([0xFF, 0xD8, 0xFF])


def sniff_image_type(data: bytes) -> str | None:
    """The image type the bytes really are (PNG, JPEG or WEBP by their signature), or None."""
    if data.startswith(_PNG_SIGNATURE):
        return "image/png"
    if data.startswith(_JPEG_SIGNATURE):
        return "image/jpeg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


async def _read_at_most(file: UploadFile, max_bytes: int) -> bytes | None:
    """The upload's bytes, or None as soon as it is bigger than `max_bytes` (never all read)."""
    chunks, total = [], 0
    while chunk := await file.read(64 * 1024):
        total += len(chunk)
        if total > max_bytes:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


async def store_uploaded_image(file: UploadFile, key_prefix: str, max_bytes: int, size_label: str) -> StoredImage:
    """Validates type (declared and real) and size, then uploads under `<key_prefix>/<uuid>.<ext>`.
    The stored type is the one the bytes really are, so nothing else is ever served as an image."""
    if file.content_type not in ALLOWED_IMAGE_EXTENSIONS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Only PNG, JPEG or WEBP images are supported")
    data = await _read_at_most(file, max_bytes)
    if data is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Image must be smaller than {size_label}")
    real_type = sniff_image_type(data)
    if real_type is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="That file isn't a PNG, JPEG or WEBP image"
        )
    key = f"{key_prefix}/{uuid.uuid4().hex}.{ALLOWED_IMAGE_EXTENSIONS[real_type]}"
    await get_storage_provider().upload(key, data, content_type=real_type)
    return StoredImage(key=key, content_type=real_type, size_bytes=len(data), data=data)


def safe_filename(name: str | None, limit: int = 200) -> str | None:
    """An uploaded file's name for display: no path, no control characters, bounded length."""
    if not name:
        return None
    name = name.replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(ch for ch in name if ch.isprintable()).strip()
    return name[:limit] or None


async def delete_stored_image(value: str | None, owner_prefix: str) -> None:
    """Best-effort delete, run only after the database no longer references the object -
    a failure leaves one harmless orphaned object rather than a broken reference. Legacy
    values holding a full URL were never a key this app owns, so they're skipped, and so is
    any key outside `owner_prefix` (e.g. "doctor-photos/5/"): nothing else is ever deleted."""
    if value and not value.startswith(_URL_PREFIXES) and value.startswith(owner_prefix) and ".." not in value:
        try:
            await get_storage_provider().delete(value)
        except Exception:
            pass
