from functools import lru_cache

from app.core.config import settings
from app.services.providers.news.base import NewsProvider
from app.services.providers.news.mock_provider import MockNewsProvider


@lru_cache
def get_news_provider() -> NewsProvider:
    if settings.news_provider == "mock":
        return MockNewsProvider()
    if settings.news_provider == "gnews":
        from app.services.providers.news.gnews_provider import GNewsProvider

        if not settings.gnews_api_key:
            raise ValueError("GNEWS_API_KEY must be set when NEWS_PROVIDER=gnews")
        return GNewsProvider(api_key=settings.gnews_api_key)
    if settings.news_provider in ("claude", "anthropic"):
        from app.services.providers.news.claude_provider import ClaudeNewsProvider

        if not settings.anthropic_api_key:
            raise ValueError("ANTHROPIC_API_KEY must be set when NEWS_PROVIDER=claude")
        return ClaudeNewsProvider(
            api_key=settings.anthropic_api_key, model=settings.anthropic_model,
            max_searches=settings.news_max_searches, country=settings.news_country or None,
        )
    raise ValueError(f"Unknown news provider: {settings.news_provider}")
