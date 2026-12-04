from abc import ABC, abstractmethod
from typing import Any


class SocialPublishProvider(ABC):
    """Export/publish backend, selected via the SOCIAL_PROVIDER env var (real adapter: Meta Graph API
    for Instagram + Facebook, using META_APP_ID / META_APP_SECRET once granted)."""

    @abstractmethod
    async def connect_account(self, doctor_id: int, platform: str, auth_code: str) -> dict[str, Any]:
        """Exchange an OAuth code for a connected account and persist/return its handle."""

    @abstractmethod
    async def list_connected_accounts(self, doctor_id: int) -> list[dict[str, Any]]:
        """Return the doctor's connected destinations."""

    @abstractmethod
    async def publish_asset(self, doctor_id: int, platform: str, asset: dict[str, Any]) -> dict[str, Any]:
        """Publish a single ready asset to `platform` and return {status, remote_id}.

        `asset["idempotency_key"]` is the same for the same asset, content and destination. A real
        adapter must store the remote id per key and return it instead of posting again.
        Before a real adapter ships it also needs: OAuth with a single-use `state` bound to the
        session and an exact redirect URI, the smallest scopes that publish, page tokens
        encrypted at rest (never logged or returned by the API), and token revocation on
        disconnect."""
