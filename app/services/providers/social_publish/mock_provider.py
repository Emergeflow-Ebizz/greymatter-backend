from typing import Any

from app.services.providers.social_publish.base import SocialPublishProvider


class MockSocialPublishProvider(SocialPublishProvider):
    async def connect_account(self, doctor_id: int, platform: str, auth_code: str) -> dict[str, Any]:
        return {"platform": platform, "handle": f"mock-{platform}-account", "connected": True}

    async def list_connected_accounts(self, doctor_id: int) -> list[dict[str, Any]]:
        return [{"platform": "instagram", "handle": "mock-instagram-account"}]

    async def publish_asset(self, doctor_id: int, platform: str, asset: dict[str, Any]) -> dict[str, Any]:
        return {"status": "published", "remote_id": f"mock-{platform}-{asset.get('id', 'asset')}"}
