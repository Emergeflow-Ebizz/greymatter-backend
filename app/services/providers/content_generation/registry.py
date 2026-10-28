from functools import lru_cache

from app.core.config import settings
from app.services.providers.content_generation.base import ContentGenerationProvider
from app.services.providers.content_generation.mock_provider import MockContentGenerationProvider


@lru_cache
def get_content_generation_provider() -> ContentGenerationProvider:
    if settings.content_provider == "mock":
        return MockContentGenerationProvider()
    if settings.content_provider == "anthropic":
        from app.services.providers.content_generation.anthropic_provider import AnthropicContentProvider

        if not settings.anthropic_api_key:
            raise ValueError("ANTHROPIC_API_KEY must be set when CONTENT_PROVIDER=anthropic")
        return AnthropicContentProvider(api_key=settings.anthropic_api_key, model=settings.anthropic_model)
    raise ValueError(f"Unknown content provider: {settings.content_provider}")
