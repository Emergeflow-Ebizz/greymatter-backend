from functools import lru_cache

from app.core.config import settings
from app.services.providers.email.base import EmailProvider
from app.services.providers.email.mock_provider import MockEmailProvider


@lru_cache
def get_email_provider() -> EmailProvider:
    if settings.email_provider == "mock":
        return MockEmailProvider()
    if settings.email_provider == "smtp":
        from app.services.providers.email.smtp_provider import SmtpEmailProvider

        if not settings.smtp_host or not settings.email_from:
            raise ValueError("SMTP_HOST and EMAIL_FROM must be set when EMAIL_PROVIDER=smtp")
        return SmtpEmailProvider(
            host=settings.smtp_host,
            port=settings.smtp_port,
            username=settings.smtp_username,
            password=settings.smtp_password,
            sender=settings.email_from,
            use_tls=settings.smtp_use_tls,
        )
    raise ValueError(f"Unknown email provider: {settings.email_provider}")
