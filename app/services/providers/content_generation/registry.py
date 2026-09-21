from functools import lru_cache

from app.core.config import settings
from app.services.providers.content_generation.base import ContentGenerationProvider
from app.services.providers.content_generation.mock_provider import MockContentGenerationProvider


@lru_cache
def get_content_generation_provider() -> ContentGenerationProvider:
    if settings.content_provider == "mock":
        return MockContentGenerationProvider()
    # Add real adapters here, e.g.:
    # if settings.content_provider == "openai":
    #     from app.services.providers.content_generation.openai_provider import OpenAIContentProvider
    #     return OpenAIContentProvider(api_key=settings.openai_api_key)
    raise ValueError(f"Unknown content provider: {settings.content_provider}")
