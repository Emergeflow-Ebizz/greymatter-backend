from collections.abc import Sequence

import httpx

from app.services.providers.common import NewsArticle
from app.services.providers.news.base import NewsProvider

_BASE_URL = "https://gnews.io/api/v4/top-headlines"


class GNewsProvider(NewsProvider):
    def __init__(self, api_key: str) -> None:
        self._api_key = api_key

    async def fetch_health_topics(
        self, specialization: str, count: int = 10, exclude: Sequence[NewsArticle] = ()
    ) -> list[NewsArticle]:
        taken = {a.url for a in exclude}
        params = {
            "category": "health",
            "lang": "en",
            "max": 10,  # the most a request returns; the excluded ones are dropped below
            "q": specialization,
            "apikey": self._api_key,
        }
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.get(_BASE_URL, params=params)
            response.raise_for_status()
        articles = response.json().get("articles", [])
        return [
            NewsArticle(
                title=a["title"],
                description=a.get("description") or "",
                source=(a.get("source") or {}).get("name", "GNews"),
                url=a["url"],
                published_at=a.get("publishedAt", ""),
            )
            for a in articles
            if a["url"] not in taken
        ][:count]
