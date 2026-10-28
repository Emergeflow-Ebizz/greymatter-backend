from abc import ABC, abstractmethod

from collections.abc import Sequence

from app.services.providers.common import NewsArticle


class NewsProviderError(RuntimeError):
    """News couldn't be fetched (service down, nothing verifiable found). `str(exc)` is
    shown to the doctor as-is."""


class NewsProvider(ABC):
    """Real-world news backend, selected via the NEWS_PROVIDER env var."""

    @abstractmethod
    async def fetch_health_topics(
        self, specialization: str, count: int = 10, exclude: Sequence[NewsArticle] = ()
    ) -> list[NewsArticle]:
        """Return up to `count` real, worldwide health-news articles relevant to
        `specialization`. These are raw source material - nothing here is generated.
        `exclude` are articles other doctors already have: never return one of them."""
