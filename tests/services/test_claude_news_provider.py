from datetime import date, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.services.providers.news.base import NewsProviderError
from app.services.providers.news.claude_provider import ClaudeNewsProvider

_TODAY = date.today().isoformat()


def _search(*results):
    return SimpleNamespace(
        type="web_search_tool_result",
        content=[SimpleNamespace(type="web_search_result", url=u, title=t, page_age=a) for u, t, a in results],
    )


def _submit(articles):
    return SimpleNamespace(type="tool_use", name="submit_news_articles", input={"articles": articles})


def _response(blocks, stop_reason="tool_use"):
    return SimpleNamespace(content=blocks, stop_reason=stop_reason)


def _provider(*responses):
    client = MagicMock()
    client.messages.create = AsyncMock(side_effect=list(responses))
    return ClaudeNewsProvider(api_key="sk-ant-test", model="claude-sonnet-5-5", client=client), client


@pytest.mark.asyncio
async def test_keeps_only_articles_the_search_returned_and_uses_their_real_titles():
    provider, client = _provider(_response([
        SimpleNamespace(type="server_tool_use", name="web_search", input={"query": "cardiology news"}),
        _search(("https://www.thehindu.com/sci-tech/health/bp-study/?utm_source=x", "BP study in India - The Hindu", "2 days ago"),
                ("https://who.int/news/item/heart", "WHO heart update", "")),
        _submit([
            {"url": "https://thehindu.com/sci-tech/health/bp-study", "title": "Made-up headline", "source": "The Hindu",
             "published_date": _TODAY, "description": "A study on blood pressure."},
            {"url": "https://invented.example/fake", "title": "Fake", "source": "Nobody", "description": "Not real."},
            {"url": "https://who.int/news/item/heart/", "title": "WHO", "source": "WHO", "published_date": _TODAY, "description": "Update."},
            {"url": "https://who.int/news/item/heart", "title": "dup", "source": "WHO", "description": "Repeat."},
        ]),
    ]))

    articles = await provider.fetch_health_topics("Cardiology", count=10)

    assert [a.title for a in articles] == ["BP study in India", "WHO heart update"]
    assert articles[0].url.startswith("https://www.thehindu.com/") and articles[0].published_at == _TODAY
    kwargs = client.messages.create.await_args.kwargs
    search_tool = kwargs["tools"][0]
    assert search_tool["type"] == "web_search_20250305" and search_tool["max_uses"] == 5
    assert search_tool["user_location"] == {"type": "approximate", "country": "IN"}
    assert "Cardiology" in kwargs["messages"][0]["content"] and "web_search" in kwargs["system"]
    assert kwargs["cache_control"] == {"type": "ephemeral"}  # later rounds read earlier ones from the cache


@pytest.mark.asyncio
async def test_drops_stale_articles():
    old = (date.today() - timedelta(days=120)).isoformat()
    provider, _ = _provider(_response([
        _search(("https://a.example/old", "Old news", ""), ("https://a.example/new", "New news", "")),
        _submit([
            {"url": "https://a.example/old", "title": "x", "source": "A", "published_date": old, "description": "d"},
            {"url": "https://a.example/new", "title": "x", "source": "A", "published_date": _TODAY, "description": "d"},
        ]),
    ]))
    assert [a.title for a in await provider.fetch_health_topics("Cardiology")] == ["New news"]


@pytest.mark.asyncio
async def test_drops_articles_not_in_english():
    provider, client = _provider(_response([
        _search(("https://lokmat.example/dengue", "डेंग्यूचे रुग्ण वाढले", ""), ("https://a.example/summary", "Dengue cases rise", ""),
                ("https://a.example/heat", "Heat stroke advice", "")),
        _submit([
            {"url": "https://lokmat.example/dengue", "title": "x", "source": "Lokmat", "published_date": _TODAY, "description": "d"},
            {"url": "https://a.example/summary", "title": "x", "source": "A", "published_date": _TODAY, "description": "डेंग्यू"},
            {"url": "https://a.example/heat", "title": "x", "source": "A", "published_date": _TODAY, "description": "d"},
        ]),
    ]))
    # Neither a Marathi headline nor a Marathi summary is passed on.
    assert [a.title for a in await provider.fetch_health_topics("Cardiology")] == ["Heat stroke advice"]
    assert "English-language articles only" in client.messages.create.await_args.kwargs["system"]


@pytest.mark.asyncio
async def test_continues_after_pause_turn_and_collects_results_from_every_round():
    first = _response([_search(("https://a.example/1", "One", ""))], stop_reason="pause_turn")
    second = _response([_submit([{"url": "https://a.example/1", "title": "One", "source": "A", "description": "d"}])])
    provider, client = _provider(first, second)

    articles = await provider.fetch_health_topics("Cardiology")

    assert [a.title for a in articles] == ["One"]
    assert client.messages.create.await_count == 2
    resent = client.messages.create.await_args_list[1].kwargs["messages"]
    assert resent[-1] == {"role": "assistant", "content": first.content}


@pytest.mark.asyncio
async def test_prose_answer_gets_one_reminder_to_submit():
    prose = _response([_search(("https://a.example/1", "One", "")), SimpleNamespace(type="text", text="Here you go")],
                      stop_reason="end_turn")
    provider, client = _provider(prose, _response([_submit([{"url": "https://a.example/1", "title": "", "source": "", "description": ""}])]))

    [article] = await provider.fetch_health_topics("Cardiology")

    assert article.source == "a.example"
    assert "submit_news_articles" in client.messages.create.await_args_list[1].kwargs["messages"][-1]["content"]


@pytest.mark.asyncio
async def test_nothing_verifiable_is_a_clear_error():
    provider, _ = _provider(_response([_submit([{"url": "https://made.up/x", "title": "x", "source": "x", "description": "x"}])]))
    with pytest.raises(NewsProviderError, match="No recent health news"):
        await provider.fetch_health_topics("Cardiology")


@pytest.mark.asyncio
async def test_a_refusal_is_a_clear_error():
    provider, _ = _provider(_response([], stop_reason="refusal"))
    with pytest.raises(NewsProviderError, match="stopped early"):
        await provider.fetch_health_topics("Cardiology")


@pytest.mark.asyncio
async def test_articles_other_doctors_have_are_named_and_never_returned():
    from app.services.providers.common import NewsArticle

    taken = NewsArticle(title="BP study in India", description="", source="The Hindu",
                        url="https://www.thehindu.com/health/bp-study", published_at=_TODAY)
    provider, client = _provider(_response([
        _search(("https://thehindu.com/health/bp-study/?utm_medium=x", "BP study in India", ""),
                ("https://who.int/news/item/heart", "WHO heart update", "")),
        _submit([
            {"url": "https://thehindu.com/health/bp-study", "title": "t", "source": "The Hindu", "published_date": _TODAY,
             "description": "Already a colleague's."},
            {"url": "https://who.int/news/item/heart", "title": "t", "source": "WHO", "published_date": _TODAY,
             "description": "New."},
        ]),
    ]))

    articles = await provider.fetch_health_topics("Cardiology", count=5, exclude=[taken])

    assert [a.title for a in articles] == ["WHO heart update"]  # the colleague's article is filtered out
    prompt = client.messages.create.await_args.kwargs["messages"][0]["content"]
    assert "Other doctors in this specialty already have these articles" in prompt
    assert "- BP study in India (https://www.thehindu.com/health/bp-study)" in prompt
