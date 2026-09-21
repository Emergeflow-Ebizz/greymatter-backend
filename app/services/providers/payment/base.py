from abc import ABC, abstractmethod
from typing import Any


class PaymentProvider(ABC):
    """Billing backend, selected via the PAYMENT_PROVIDER env var.
    Real adapters (Razorpay for INR pricing as shown in the mockups, or Stripe) must never
    accept or store raw card numbers/CVC - always redirect to the provider's hosted checkout."""

    @abstractmethod
    async def create_checkout_session(self, doctor_id: int, target_tier: str) -> dict[str, Any]:
        """Return {checkout_url, session_id} for the doctor to complete payment."""

    @abstractmethod
    async def verify_webhook(self, payload: bytes, signature: str) -> dict[str, Any]:
        """Validate an inbound webhook and return the normalized event."""

    @abstractmethod
    async def get_subscription_status(self, doctor_id: int) -> dict[str, Any]:
        """Return the current subscription state as known by the provider."""
