from typing import Any

from app.services.providers.payment.base import (
    PaymentEvent,
    PaymentProvider,
    PaymentsUnavailableError,
    WebhookVerificationError,
)


class DisabledPaymentProvider(PaymentProvider):
    """PAYMENT_PROVIDER=none: no payment provider is integrated yet. Checkout is refused and
    no webhook is accepted, so no plan can change. The production default until a real
    adapter (Razorpay or Stripe) is added."""

    name = "none"

    async def create_checkout_session(self, doctor_id: int, target_tier: str) -> dict[str, Any]:
        raise PaymentsUnavailableError("Payments aren't available yet.")

    async def verify_webhook(self, payload: bytes, signature: str | None) -> PaymentEvent:
        raise WebhookVerificationError("no payment provider is configured")

    async def get_subscription_status(self, doctor_id: int) -> dict[str, Any]:
        return {"status": "none", "provider": "none"}
