from typing import Any

from app.services.providers.payment.base import PaymentEvent, PaymentProvider, WebhookVerificationError


class MockPaymentProvider(PaymentProvider):
    """Development only: approves every checkout immediately, no real charge. The settings
    refuse PAYMENT_PROVIDER=mock outside development, and the checkout route checks again."""

    name = "mock"

    async def create_checkout_session(self, doctor_id: int, target_tier: str) -> dict[str, Any]:
        return {"checkout_url": None, "session_id": f"mock-session-{doctor_id}-{target_tier}", "status": "approved"}

    async def verify_webhook(self, payload: bytes, signature: str | None) -> PaymentEvent:
        raise WebhookVerificationError("the mock provider accepts no webhooks")

    async def get_subscription_status(self, doctor_id: int) -> dict[str, Any]:
        return {"status": "active", "provider": "mock"}
