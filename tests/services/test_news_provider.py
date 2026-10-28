from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.services.providers.common import NewsArticle
from app.services.providers.news.gnews_provider import GNewsProvider
from app.services.providers.news.mock_provider import MockNewsProvider


@pytest.mark.asyncio
async def test_mock_news_provider_returns_requested_count():
    articles = await MockNewsProvider().fetch_health_topics("Cardiology", count=10)
    assert len(articles) == 10
    assert all(isinstance(a, NewsArticle) for a in articles)
    assert all(a.title and a.url for a in articles)


@pytest.mark.asyncio
async def test_mock_news_provider_cycles_when_more_requested_than_samples():
    articles = await MockNewsProvider().fetch_health_topics("Cardiology", count=15)
    assert len(articles) == 15


@pytest.mark.asyncio
async def test_gnews_provider_calls_correct_endpoint_and_parses_articles_no_real_call():
    fake_response = MagicMock()
    fake_response.raise_for_status = MagicMock()
    fake_response.json = MagicMock(
        return_value={
            "articles": [
                {
                    "title": "Heart attacks in under-40s are rising",
                    "description": "A registry review",
                    "url": "https://news.example/1",
                    "publishedAt": "2026-09-20T08:00:00Z",
                    "source": {"name": "Example Wire"},
                },
                {
                    "title": "New cholesterol screening guidance",
                    "description": None,
                    "url": "https://news.example/2",
                    "publishedAt": "2026-09-21T08:00:00Z",
                    "source": {"name": "Example Wire"},
                },
            ]
        }
    )

    fake_client = MagicMock()
    fake_client.get = AsyncMock(return_value=fake_response)
    fake_client.__aenter__ = AsyncMock(return_value=fake_client)
    fake_client.__aexit__ = AsyncMock(return_value=False)

    with patch("app.services.providers.news.gnews_provider.httpx.AsyncClient", return_value=fake_client):
        articles = await GNewsProvider(api_key="test-key").fetch_health_topics("Cardiology", count=2)

    call_kwargs = fake_client.get.call_args.kwargs
    assert call_kwargs["params"]["category"] == "health"
    assert call_kwargs["params"]["q"] == "Cardiology"
    assert call_kwargs["params"]["apikey"] == "test-key"

    assert len(articles) == 2
    assert articles[0].title == "Heart attacks in under-40s are rising"
    assert articles[0].source == "Example Wire"
    assert articles[1].description == ""  # None -> "" fallback
