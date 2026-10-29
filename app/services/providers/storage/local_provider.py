import asyncio
import os
from pathlib import Path

from app.services.providers.storage.base import StorageProvider

# Vercel's file system is read-only apart from /tmp, which lasts only as long as the
# instance serving the request: a stopgap that keeps generation working until S3 is set up.
DEFAULT_ROOT = "/tmp/storage" if os.environ.get("VERCEL") else "./data/storage"


class LocalStorageProvider(StorageProvider):
    """Default dev/test storage: writes to a local directory. Not persisted across
    container recreation - swap to S3 (STORAGE_PROVIDER=s3) for anything durable."""

    def __init__(self, root: str = DEFAULT_ROOT, public_url_base: str | None = None) -> None:
        self._root = Path(root).resolve()
        self._root.mkdir(parents=True, exist_ok=True)
        self._public_url_base = public_url_base.rstrip("/") if public_url_base else None

    def _path_for(self, key: str) -> Path:
        path = (self._root / key).resolve()
        if path != self._root and self._root not in path.parents:
            raise ValueError(f"storage key escapes storage root: {key!r}")
        return path

    async def upload(self, key: str, data: bytes, content_type: str | None = None) -> str:
        path = self._path_for(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        await asyncio.to_thread(path.write_bytes, data)
        if self._public_url_base:
            return f"{self._public_url_base}/{key}"
        return path.as_uri()

    async def read(self, key: str) -> bytes:
        path = self._path_for(key)
        if not path.is_file():
            raise FileNotFoundError(key)
        return await asyncio.to_thread(path.read_bytes)

    async def delete(self, key: str) -> None:
        path = self._path_for(key)
        await asyncio.to_thread(path.unlink, missing_ok=True)

    def get_display_url(self, key: str) -> str:
        if self._public_url_base:
            return f"{self._public_url_base}/{key}"
        return self._path_for(key).as_uri()
