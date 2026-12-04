"""Records the events the admin panel reports on: every AI provider call (ai_usage_events)
and every publish or download (publish_events).

Each event is written in its own short transaction, never in the request's: a generation
that fails rolls the request back, but its AI calls were still made and paid for, and the
admin's failed-content view needs exactly those rows. Recording never breaks the doctor's
request: if a row can't be written (for example the admin's migrations haven't run against
this database), the error is logged and the request carries on.

Which doctor and project a call belongs to comes from context variables, set where the
request identifies them (the signed-in doctor, the project it loads). Context variables
follow the request into any task it starts, so background generation is attributed too.
"""

import logging
from contextvars import ContextVar
from decimal import Decimal
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.db import AsyncSessionLocal
from app.models.admin_shared import AIUsageEvent, PublishEvent

logger = logging.getLogger(__name__)

_doctor_id: ContextVar[int | None] = ContextVar("admin_events_doctor_id", default=None)
_project_id: ContextVar[int | None] = ContextVar("admin_events_project_id", default=None)

_session_factory: async_sessionmaker[AsyncSession] | None = AsyncSessionLocal


def use_session_factory(factory: async_sessionmaker[AsyncSession] | None) -> async_sessionmaker[AsyncSession] | None:
    """Where events are written; None writes nothing. Tests point this at their own
    database. Returns the previous factory, to restore."""
    global _session_factory
    previous, _session_factory = _session_factory, factory
    return previous


def attribute(*, doctor_id: int | None = None, project_id: int | None = None) -> None:
    """Credit the AI calls made from here on (in this request or task) to this doctor
    and/or project. Only the ids given change."""
    if doctor_id is not None:
        _doctor_id.set(doctor_id)
    if project_id is not None:
        _project_id.set(project_id)


# Provider prices in USD, used to work out what each call cost. Text: (input, output,
# cache read) per million tokens; cache writes cost 1.25x the input price. Update these
# when the provider changes its prices or the app switches models.
_TEXT_PRICES: dict[str, tuple[float, float, float]] = {
    "claude-sonnet-5-5": (2.00, 10.00, 0.10),
    "claude-sonnet-5": (2.00, 10.00, 0.20),
    "claude-opus-5-5": (4.00, 20.00, 0.20),
    "claude-opus-5": (5.00, 25.00, 0.50),
    "claude-haiku-5-5": (0.10, 0.50, 0.01),
    "claude-fable-5-2": (8.00, 40.00, 0.20),
    "claude-fable-5-1": (10.00, 50.00, 1.00),
}
_CACHE_WRITE_MULTIPLIER = 1.25
_WEB_SEARCH_PER_SEARCH = 0.01  # $10 per 1,000 searches
# Image models: price per generated image.
_IMAGE_PRICES: dict[str, float] = {
    "black-forest-labs/flux-1.1-pro-ultra": 0.06,
    "black-forest-labs/flux-1.1-pro": 0.04,
    "black-forest-labs/flux-pro": 0.055,
    "black-forest-labs/flux-dev": 0.025,
    "black-forest-labs/flux-schnell": 0.003,
}

_warned_unpriced: set[str] = set()


def _unpriced(model: str) -> None:
    if model not in _warned_unpriced:
        _warned_unpriced.add(model)
        logger.warning("No price for AI model %r: its calls are recorded with cost 0. Add it to admin_events.", model)


def text_call_cost(model: str, usage: Any) -> tuple[int, int, Decimal]:
    """(input tokens, output tokens, USD cost) of one Anthropic Messages response's `usage`.
    Input tokens include cached ones, so the admin sees the full prompt size."""
    fresh = int(getattr(usage, "input_tokens", 0) or 0)
    cache_write = int(getattr(usage, "cache_creation_input_tokens", 0) or 0)
    cache_read = int(getattr(usage, "cache_read_input_tokens", 0) or 0)
    output = int(getattr(usage, "output_tokens", 0) or 0)
    searches = int(getattr(getattr(usage, "server_tool_use", None), "web_search_requests", 0) or 0)
    prices = _TEXT_PRICES.get(model)
    if prices is None:
        _unpriced(model)
        return fresh + cache_write + cache_read, output, Decimal(0)
    price_in, price_out, price_cache_read = prices
    dollars = (
        fresh * price_in + cache_write * price_in * _CACHE_WRITE_MULTIPLIER + cache_read * price_cache_read + output * price_out
    ) / 1_000_000 + searches * _WEB_SEARCH_PER_SEARCH
    return fresh + cache_write + cache_read, output, Decimal(str(round(dollars, 6)))


def image_cost(model: str, images: int) -> Decimal:
    price = _IMAGE_PRICES.get(model)
    if price is None:
        _unpriced(model)
        return Decimal(0)
    return Decimal(str(round(price * images, 6)))


async def _write(row: Any) -> None:
    if _session_factory is None:
        return
    try:
        async with _session_factory() as session:
            session.add(row)
            await session.commit()
    except Exception:  # never let reporting break the doctor's request
        logger.warning("Couldn't record %s for the admin panel", type(row).__name__, exc_info=True)


async def record_text_call(
    *, provider: str, model: str, operation: str, usage: Any = None, error: str | None = None
) -> None:
    """One text-model call. `usage` is the response's usage (None when the call itself
    failed); `error` is set when the call didn't produce what was asked for."""
    if _session_factory is None:
        return
    try:
        input_tokens, output_tokens, cost = text_call_cost(model, usage) if usage is not None else (0, 0, Decimal(0))
    except Exception:  # an unexpected usage shape: keep the call, without its numbers
        logger.warning("Couldn't read the token usage of a %s call", model, exc_info=True)
        input_tokens, output_tokens, cost = 0, 0, Decimal(0)
    await _write(AIUsageEvent(
        doctor_id=_doctor_id.get(), project_id=_project_id.get(), provider=provider, model=model, kind="text",
        operation=operation[:50], input_tokens=input_tokens, output_tokens=output_tokens, images=0, cost=cost,
        succeeded=error is None, error=error,
    ))


async def record_image_call(
    *, provider: str, model: str, operation: str = "image", images: int = 1, error: str | None = None
) -> None:
    """One image-model call: `images` made (0 when it failed). A failed call costs nothing."""
    await _write(AIUsageEvent(
        doctor_id=_doctor_id.get(), project_id=_project_id.get(), provider=provider, model=model, kind="image",
        operation=operation[:50], images=images if error is None else 0,
        cost=image_cost(model, images) if error is None else Decimal(0), succeeded=error is None, error=error,
    ))


async def record_publish(
    *, doctor_id: int, project_id: int | None, destination: str, content_type: str | None, status: str,
    remote_id: str | None = None, error: str | None = None,
) -> None:
    """One publish to Instagram/Facebook ('published' or 'failed') or one download ('downloaded')."""
    await _write(PublishEvent(
        doctor_id=doctor_id, project_id=project_id, destination=destination, content_type=content_type,
        status=status, remote_id=remote_id, error=error,
    ))


def error_note(exc: BaseException) -> str:
    """A short failure note for the admin, without anything sensitive from the request."""
    text = str(exc).strip() or type(exc).__name__
    return text[:500]
