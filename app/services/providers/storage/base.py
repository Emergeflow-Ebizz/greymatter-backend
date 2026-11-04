from abc import ABC, abstractmethod


class StorageProvider(ABC):
    """Object storage backend, selected via the STORAGE_PROVIDER env var."""

    @abstractmethod
    async def upload(self, key: str, data: bytes, content_type: str | None = None) -> str:
        """Store `data` under `key`, return a URL it can be read back from."""

    @abstractmethod
    async def read(self, key: str) -> bytes:
        """Return the raw bytes stored under `key`. Raises FileNotFoundError if absent."""

    @abstractmethod
    async def delete(self, key: str) -> None:
        """Remove the object stored under `key`. No-op if it doesn't exist."""

    @abstractmethod
    def get_display_url(self, key: str) -> str:
        """Turn a stored key back into a URL a client can load the object from.

        Synchronous and deliberately cheap (no real network call - a presigned S3 URL is
        pure local request-signing) so it can be called from places that can't await,
        e.g. a Pydantic validator when serializing a DoctorProfile."""

    def display_url_for(self, url: str) -> str:
        """A URL saved in content (what `upload` returned) as one a client can load now.
        Providers whose saved URLs need signing to be read override this."""
        return url
