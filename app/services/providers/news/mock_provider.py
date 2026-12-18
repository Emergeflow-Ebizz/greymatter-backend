from collections.abc import Sequence

from app.services.providers.common import NewsArticle
from app.services.providers.news.base import NewsProvider

_SAMPLE_ARTICLES = [
    ("Heart attacks in under-40s are rising, global data shows", "A review of cardiac registries across three continents"),
    ("What the two blood-pressure numbers actually mean", "A plain-language explainer aimed at first-time patients"),
    ("New guidance on cholesterol screening age published", "An update to preventive-screening recommendations"),
    ("Sleep quality linked to next-day blood pressure spikes", "A sleep-lab study following 400 adults for six months"),
    ("Salt content in packaged foods still under-labelled, study finds", "A consumer-health audit of supermarket products"),
    ("Telehealth follow-ups reduce missed cardiology appointments", "A multi-clinic rollout across urban and rural sites"),
    ("Family history tools get an update for primary care", "A revised risk-calculator aimed at general practitioners"),
    ("Walking pace, not just distance, tied to heart outcomes", "A pooled analysis of wearable-tracked activity data"),
    ("Myth-busting campaign targets blood-pressure medication fears", "A public-health communications push in several countries"),
    ("Post-viral fatigue and cardiac strain: what's known so far", "A summary of recent post-infection recovery research"),
]


class MockNewsProvider(NewsProvider):
    async def fetch_health_topics(
        self, specialization: str, count: int = 10, exclude: Sequence[NewsArticle] = ()
    ) -> list[NewsArticle]:
        # An endless wire: after the ten samples come numbered follow-ups, so excluded
        # articles are skipped over and every caller still gets `count`.
        taken = {a.url for a in exclude}
        articles, i = [], 0
        while len(articles) < count:
            title, description = _SAMPLE_ARTICLES[i % len(_SAMPLE_ARTICLES)]
            url = f"https://news.example.local/{i}"
            if url not in taken:
                round_ = i // len(_SAMPLE_ARTICLES)
                articles.append(NewsArticle(
                    title=title if round_ == 0 else f"{title} (follow-up {round_})",
                    description=description,
                    source="Grey Matter Mock Wire",
                    url=url,
                    published_at="2026-09-20T08:00:00Z",
                ))
            i += 1
        return articles
