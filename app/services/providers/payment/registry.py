from functools import lru_cache

from app.core.config import settings
from app.services.providers.payment.base import PaymentProvider
from app.services.providers.payment.disabled_provider import DisabledPaymentProvider
from app.services.providers.payment.mock_provider import MockPaymentProvider


@lru_cache
def get_payment_provider() -> PaymentProvider:
    if settings.payment_provider == "none":
        return DisabledPaymentProvider()
    if settings.payment_provider == "mock":
        return MockPaymentProvider()
    # A real adapter goes here, verifying webhooks with verify_hmac_sha256 and check_timestamp
    # from app/services/providers/payment/base.py, e.g.:
    # if settings.payment_provider == "razorpay":
    #     from app.services.providers.payment.razorpay_provider import RazorpayPaymentProvider
    #     return RazorpayPaymentProvider(key_id=..., key_secret=..., webhook_secret=...)
    raise ValueError(f"Unknown payment provider: {settings.payment_provider}")
