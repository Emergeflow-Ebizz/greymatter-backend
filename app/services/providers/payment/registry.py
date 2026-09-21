from functools import lru_cache

from app.core.config import settings
from app.services.providers.payment.base import PaymentProvider
from app.services.providers.payment.mock_provider import MockPaymentProvider


@lru_cache
def get_payment_provider() -> PaymentProvider:
    if settings.payment_provider == "mock":
        return MockPaymentProvider()
    # if settings.payment_provider == "razorpay":
    #     from app.services.providers.payment.razorpay_provider import RazorpayPaymentProvider
    #     return RazorpayPaymentProvider(key_id=settings.razorpay_key_id, key_secret=settings.razorpay_key_secret)
    raise ValueError(f"Unknown payment provider: {settings.payment_provider}")
