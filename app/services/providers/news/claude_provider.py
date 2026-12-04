import re
from collections.abc import Sequence
from datetime import date, datetime, timedelta
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit

import anthropic

from app.services import admin_events
from app.services.content_language import in_indic_script
from app.services.providers.common import NewsArticle
from app.services.providers.news.base import NewsProvider, NewsProviderError

_SUBMIT_TOOL = "submit_news_articles"
_MAX_ROUNDS = 4  # pause_turn continuations plus one reminder to submit
_MAX_AGE_DAYS = 60
# Articles other doctors already have, named in the prompt (all of them are filtered out after).
_MAX_EXCLUDED_IN_PROMPT = 60

_SYSTEM_PROMPT = """\
You find what is trending in health right now for DoCore, a tool that helps doctors in India \
turn current health topics into calm, accurate patient-education posts. A doctor picks from \
what you find, so every article must be real and about something people are actually \
talking about, searching for or living through this week.

How to work:
- Use the web_search tool. Never answer from memory: every article you submit must be a page \
that appeared in your search results in this conversation, with its exact URL as the search \
returned it. Never guess or rebuild a URL.
- Prefer articles published in the last 14 days, and never submit one older than 60 days. \
Skip pages with no clear publication date unless they are official health-agency updates.
- Prefer trustworthy sources: public-health bodies (WHO, ICMR, India's Ministry of Health and \
Family Welfare, CDC, NIH, NHS), medical journals and their news pages, university and hospital \
newsrooms, and established news outlets with health desks. Mix Indian and global news.
- Submit only news articles and official updates written as articles, with a real headline. \
Never submit data pages: dashboards, case-count or statistics tables, live trackers, \
air-quality or weather readings, search results, or topic and index pages.
- Skip product press releases, sponsored or promotional content, opinion pieces, rumours, \
celebrity gossip, and anything sensational or graphic, or that centres on one named patient.
- Look for what is trending and going on, not niche specialty news: seasonal illness and \
outbreaks people are dealing with (fever, dengue, flu, heat, pollution), health trends and \
fads people are trying or sharing (diets, supplements, fitness routines, viral health \
claims), awareness days and campaigns this month, festival- and weather-linked health \
issues, and public-health updates in the news. Prefer what affects many people in India \
now over findings that only matter to specialists, such as lab studies or trials of one \
branded drug.
- Each article should give the doctor something useful to explain to patients: a seasonal \
risk, a trend worth a doctor's view, a public-health update, new guidance, or a health myth \
going around.
- No two articles about the same story.
- Submit English-language articles only, never ones in Hindi, Marathi or another language. Write every description in English.

Output: call the submit_news_articles tool once with the articles. Each description is your own \
one-sentence, neutral summary of what the article reports. Don't add claims the article doesn't \
make, and don't turn it into advice.\
"""

_SUBMIT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "articles": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "url": {"type": "string", "description": "Exact URL from the search results."},
                    "title": {"type": "string", "description": "The article's headline."},
                    "source": {"type": "string", "description": "Publisher name, e.g. 'The Hindu' or 'WHO'."},
                    "published_date": {"type": "string", "description": "YYYY-MM-DD, or empty if unknown."},
                    "description": {"type": "string", "description": "One neutral sentence, under 200 characters."},
                },
                "required": ["url", "title", "source", "description"],
            },
        }
    },
    "required": ["articles"],
}


class ClaudeNewsProvider(NewsProvider):
    """What is trending in health right now, found by Claude with Anthropic's server-side
    web search tool (as news articles, so every item has a real source), on the same
    ANTHROPIC_API_KEY as content generation.

    Claude only chooses: an article is kept only if its URL was in the web search results
    the API actually returned, and its title comes from that result, not from Claude. The
    one-line description is Claude's summary. Costs one request plus up to `max_searches`
    searches ($10 per 1,000) per weekly plan."""

    def __init__(
        self,
        api_key: str,
        model: str,
        max_searches: int = 5,
        country: str | None = "IN",
        client: anthropic.AsyncAnthropic | None = None,
    ) -> None:
        self._model = model
        self._max_searches = max_searches
        self._country = country
        self._client = client or anthropic.AsyncAnthropic(api_key=api_key, timeout=180.0)

    async def fetch_health_topics(
        self, specialization: str, count: int = 10, exclude: Sequence[NewsArticle] = ()
    ) -> list[NewsArticle]:
        search_tool: dict[str, Any] = {"type": "web_search_20250305", "name": "web_search", "max_uses": self._max_searches}
        if self._country:
            search_tool["user_location"] = {"type": "approximate", "country": self._country}
        tools = [search_tool, {"name": _SUBMIT_TOOL, "description": "Submit the news articles you found.", "input_schema": _SUBMIT_SCHEMA}]
        messages: list[dict[str, Any]] = [{"role": "user", "content": (
            f"Today is {date.today().isoformat()}. Find {count} recent articles on what is trending in health "
            "right now: what people in India are talking about, searching for or dealing with this week. Don't "
            f"limit it to {specialization} news; a doctor specializing in {specialization} will use them, so when "
            "two trends are equally current, prefer the one their patients would relate to. Then call the "
            f"`{_SUBMIT_TOOL}` tool."
            + _exclude_note(exclude)
        )}]

        found: dict[str, dict[str, str]] = {}
        submitted: list[dict[str, Any]] | None = None
        for _ in range(_MAX_ROUNDS):
            try:
                response = await self._client.messages.create(
                    model=self._model, max_tokens=8000, system=_SYSTEM_PROMPT, messages=messages, tools=tools,
                    tool_choice={"type": "auto", "disable_parallel_tool_use": True},
                    # Automatic caching: each continuation round re-sends the earlier rounds
                    # (search results included), and reads them from the cache instead.
                    cache_control={"type": "ephemeral"},
                )
            except anthropic.APIError as exc:
                await admin_events.record_text_call(
                    provider="anthropic", model=self._model, operation="news_search", error=admin_events.error_note(exc)
                )
                raise NewsProviderError(f"Couldn't search the news right now ({type(exc).__name__}). Try again shortly.") from exc
            await admin_events.record_text_call(
                provider="anthropic", model=self._model, operation="news_search", usage=getattr(response, "usage", None)
            )
            _collect_results(response.content, found)
            submit = next((b for b in response.content if b.type == "tool_use" and b.name == _SUBMIT_TOOL), None)
            if submit is not None:
                submitted = list(submit.input.get("articles") or [])
                break
            if response.stop_reason == "pause_turn":  # a long search turn: send it back to continue
                messages.append({"role": "assistant", "content": response.content})
                continue
            if response.stop_reason == "end_turn" and found:  # answered in prose: ask for the tool call
                messages.append({"role": "assistant", "content": response.content})
                messages.append({"role": "user", "content": f"Now call the `{_SUBMIT_TOOL}` tool with those articles."})
                continue
            raise NewsProviderError(f"The news search stopped early ({response.stop_reason}). Try again shortly.")

        articles = _verified(submitted or [], found, count, taken={_normalized(a.url) for a in exclude})
        if not articles:
            raise NewsProviderError("No recent health news could be verified right now. Try again in a few minutes.")
        return articles


def _collect_results(blocks: list[Any], found: dict[str, dict[str, str]]) -> None:
    for block in blocks:
        if block.type != "web_search_tool_result" or not isinstance(block.content, list):
            continue  # an error result carries a single error object instead of a list
        for result in block.content:
            url = getattr(result, "url", None)
            if url:
                found.setdefault(_normalized(url), {
                    "url": url, "title": getattr(result, "title", "") or "", "page_age": getattr(result, "page_age", "") or "",
                })


def _exclude_note(exclude: Sequence[NewsArticle]) -> str:
    if not exclude:
        return ""
    listed = "\n".join(f"- {a.title} ({a.url})" for a in list(exclude)[-_MAX_EXCLUDED_IN_PROMPT:])
    return (
        "\n\nOther doctors in this specialty already have these articles this week. Find different stories, "
        f"not these and not other coverage of the same news:\n{listed}"
    )


def _verified(
    submitted: list[dict[str, Any]], found: dict[str, dict[str, str]], count: int, taken: set[str] = frozenset()
) -> list[NewsArticle]:
    articles: list[NewsArticle] = []
    seen: set[str] = set(taken)
    for item in submitted:
        key = _normalized(str(item.get("url", "")))
        result = found.get(key)
        if result is None or key in seen or len(result["url"]) > 1000:
            continue  # not a page the search returned (or a repeat): never pass it on
        if in_indic_script(result["title"], str(item.get("description") or "")):
            continue  # weekly plans and trends are English only
        published = _published(str(item.get("published_date") or ""), result["page_age"])
        if published and published < date.today() - timedelta(days=_MAX_AGE_DAYS):
            continue
        seen.add(key)
        source = str(item.get("source") or "").strip() or urlsplit(result["url"]).netloc.removeprefix("www.")
        articles.append(NewsArticle(
            title=_clean_title(result["title"] or str(item.get("title", "")), source)[:255],  # becomes the day's topic
            description=str(item.get("description") or "").strip()[:300],
            source=source[:255],
            url=result["url"],
            published_at=(published.isoformat() if published else result["page_age"])[:64],
        ))
        if len(articles) == count:
            break
    return articles


def _normalized(url: str) -> str:
    parts = urlsplit(url.strip())
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query) if not k.lower().startswith("utm_")])
    host = parts.netloc.lower().removeprefix("www.")
    return f"{host}{parts.path.rstrip('/')}" + (f"?{query}" if query else "")


def _published(claimed: str, page_age: str) -> date | None:
    for text in (claimed, page_age):
        text = text.strip()
        for fmt in ("%Y-%m-%d", "%B %d, %Y", "%b %d, %Y", "%d %B %Y"):
            try:
                return datetime.strptime(text[:10] if fmt == "%Y-%m-%d" else text, fmt).date()
            except ValueError:
                continue
    return None


def _clean_title(title: str, source: str) -> str:
    """Drop a trailing " - Publisher" / " | Publisher" that search titles often carry."""
    title = title.strip()
    match = re.match(r"^(.*\S)\s+[|–—-]\s+([^|–—-]{2,60})$", title)
    if match and source and match.group(2).strip().lower() in (source.lower(), source.lower().removeprefix("the ")):
        return match.group(1)
    return title
