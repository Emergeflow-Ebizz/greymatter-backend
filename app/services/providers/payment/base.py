import hashlib
import hmac
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any


class WebhookVerificationError(Exception):
    """The webhook's signature, timestamp or body didn't check out: answered 400, nothing applied."""


class PaymentsUnavailableError(Exception):
    """No payment provider is set up (PAYMENT_PROVIDER=none, or mock outside development)."""


@dataclass(frozen=True)
class PaymentEvent:
    """A verified webhook in the shape the app acts on, whatever the provider."""

    event_id: str
    event_type: str
    """"payment.succeeded" changes the plan; anything else is recorded and ignored."""
    doctor_id: int | None
    target_tier: str | None
    amount_paise: int | None
    currency: str | None


def verify_hmac_sha256(payload: bytes, signature: str | None, secret: str | None) -> None:
    """For real adapters: the provider's HMAC-SHA256 over the raw body, compared in constant
    time. Raises WebhookVerificationError on anything but an exact match."""
    if not secret:
        raise WebhookVerificationError("webhook secret is not configured")
    if not signature:
        raise WebhookVerificationError("missing signature")
    expected = hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, signature.strip().lower()):
        raise WebhookVerificationError("bad signature")


def check_timestamp(sent_at: int | float | None, tolerance_seconds: int = 300) -> None:
    """Refuses an event older (or newer) than the tolerance, so a captured one can't be replayed later."""
    if sent_at is None or abs(time.time() - float(sent_at)) > tolerance_seconds:
        raise WebhookVerificationError("event timestamp outside the allowed window")


class PaymentProvider(ABC):
    """Billing backend, selected via the PAYMENT_PROVIDER env var.
    Real adapters (Razorpay for INR pricing as shown in the mockups, or Stripe) must never
    accept or store raw card numbers/CVC - always redirect to the provider's hosted checkout.

    A plan only ever changes from a verified webhook (POST /billing/webhook): never from the
    app's own checkout request."""

    name: str = "base"
    signature_header: str = "x-webhook-signature"

    @abstractmethod
    async def create_checkout_session(self, doctor_id: int, target_tier: str) -> dict[str, Any]:
        """Return {checkout_url, session_id, status} for the doctor to complete payment."""

    @abstractmethod
    async def verify_webhook(self, payload: bytes, signature: str | None) -> PaymentEvent:
        """Verify an inbound webhook (signature over the raw body, timestamp) and normalise it.
        Raises WebhookVerificationError when it doesn't verify."""

    @abstractmethod
    async def get_subscription_status(self, doctor_id: int) -> dict[str, Any]:
        """Return the current subscription state as known by the provider."""
