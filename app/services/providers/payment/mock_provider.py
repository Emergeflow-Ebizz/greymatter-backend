from typing import Any

from app.services.providers.payment.base import PaymentProvider


class MockPaymentProvider(PaymentProvider):
    """Approves every checkout immediately - no real charge occurs. Upgrade happens synchronously
    in the billing endpoint rather than via webhook, since there's no real gateway round-trip."""

    async def create_checkout_session(self, doctor_id: int, target_tier: str) -> dict[str, Any]:
        return {"checkout_url": None, "session_id": f"mock-session-{doctor_id}-{target_tier}", "status": "approved"}

    async def verify_webhook(self, payload: bytes, signature: str) -> dict[str, Any]:
        return {"event": "mock.noop"}

    async def get_subscription_status(self, doctor_id: int) -> dict[str, Any]:
        return {"status": "active", "provider": "mock"}
