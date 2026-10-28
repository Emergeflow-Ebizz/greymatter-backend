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


async def store_uploaded_image(file: UploadFile, key_prefix: str, max_bytes: int, size_label: str) -> StoredImage:
    """Validates type and size, then uploads under `<key_prefix>/<uuid>.<ext>`."""
    if file.content_type not in ALLOWED_IMAGE_EXTENSIONS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Only PNG, JPEG or WEBP images are supported")
    data = await file.read()
    if len(data) > max_bytes:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Image must be smaller than {size_label}")
    key = f"{key_prefix}/{uuid.uuid4().hex}.{ALLOWED_IMAGE_EXTENSIONS[file.content_type]}"
    await get_storage_provider().upload(key, data, content_type=file.content_type)
    return StoredImage(key=key, content_type=file.content_type, size_bytes=len(data), data=data)


async def delete_stored_image(value: str | None) -> None:
    """Best-effort delete, run only after the database no longer references the object -
    a failure leaves one harmless orphaned object rather than a broken reference. Legacy
    values holding a full URL were never a key this app owns, so they're skipped."""
    if value and not value.startswith(_URL_PREFIXES):
        try:
            await get_storage_provider().delete(value)
        except Exception:
            pass
