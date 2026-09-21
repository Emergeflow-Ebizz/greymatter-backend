from functools import lru_cache

from app.core.config import settings
from app.services.providers.social_publish.base import SocialPublishProvider
from app.services.providers.social_publish.mock_provider import MockSocialPublishProvider


@lru_cache
def get_social_publish_provider() -> SocialPublishProvider:
    if settings.social_provider == "mock":
        return MockSocialPublishProvider()
    # if settings.social_provider == "meta":
    #     from app.services.providers.social_publish.meta_provider import MetaSocialPublishProvider
    #     return MetaSocialPublishProvider(app_id=settings.meta_app_id, app_secret=settings.meta_app_secret)
    raise ValueError(f"Unknown social provider: {settings.social_provider}")
