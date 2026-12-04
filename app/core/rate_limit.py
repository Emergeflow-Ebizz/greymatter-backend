"""Rate limits, sign-in lockouts and the per-doctor AI allowance.

Counts live in Redis (RATE_LIMIT_BACKEND=redis, required in production) so every server
instance shares them. The in-memory backend is for development and tests only. Every key is
namespaced and holds no personal data in clear: emails and IPs are hashed first.
"""

import asyncio
import hashlib
import math
import time
from collections.abc import AsyncIterator
from typing import Annotated, Protocol

from fastapi import Depends, Request

from app.core.config import settings
from app.core.deps import CurrentDoctor


class RateLimitedError(Exception):
    """Answered as 429 {"detail", "code": "rate_limited", "retry_after"} with Retry-After."""

    def __init__(self, message: str, retry_after: int):
        self.message, self.retry_after = message, max(1, int(retry_after))


class _Backend(Protocol):
    async def incr(self, key: str, window: int) -> tuple[int, int]: ...
    async def decr(self, key: str) -> None: ...
    async def set_ttl_flag(self, key: str, seconds: int) -> None: ...
    async def ttl(self, key: str) -> int: ...
    async def delete(self, *keys: str) -> None: ...


class MemoryBackend:
    """Fixed windows in a dict. One process only: never used in production."""

    def __init__(self) -> None:
        self._values: dict[str, tuple[int, float]] = {}
        self._lock = asyncio.Lock()

    def _live(self, key: str) -> tuple[int, float] | None:
        entry = self._values.get(key)
        if entry and entry[1] <= time.monotonic():
            self._values.pop(key, None)
            return None
        return entry

    async def incr(self, key: str, window: int) -> tuple[int, int]:
        async with self._lock:
            entry = self._live(key)
            count, expires = (entry[0] + 1, entry[1]) if entry else (1, time.monotonic() + window)
            self._values[key] = (count, expires)
            return count, max(1, math.ceil(expires - time.monotonic()))

    async def decr(self, key: str) -> None:
        async with self._lock:
            entry = self._live(key)
            if entry:
                self._values[key] = (max(0, entry[0] - 1), entry[1])

    async def set_ttl_flag(self, key: str, seconds: int) -> None:
        async with self._lock:
            self._values[key] = (1, time.monotonic() + seconds)

    async def ttl(self, key: str) -> int:
        async with self._lock:
            entry = self._live(key)
            return max(1, math.ceil(entry[1] - time.monotonic())) if entry else 0

    async def delete(self, *keys: str) -> None:
        async with self._lock:
            for key in keys:
                self._values.pop(key, None)

    def reset(self) -> None:
        self._values.clear()


class RedisBackend:
    def __init__(self, url: str) -> None:
        from redis import asyncio as redis_asyncio

        self._redis = redis_asyncio.from_url(url, socket_timeout=2, socket_connect_timeout=2)

    async def incr(self, key: str, window: int) -> tuple[int, int]:
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.incr(key)
            pipe.expire(key, window, nx=True)
            pipe.ttl(key)
            count, _, ttl = await pipe.execute()
        return int(count), max(1, int(ttl))

    async def decr(self, key: str) -> None:
        value = await self._redis.decr(key)
        if int(value) < 0:
            await self._redis.set(key, 0, keepttl=True)

    async def set_ttl_flag(self, key: str, seconds: int) -> None:
        await self._redis.set(key, 1, ex=seconds)

    async def ttl(self, key: str) -> int:
        return max(0, int(await self._redis.ttl(key)))

    async def delete(self, *keys: str) -> None:
        if keys:
            await self._redis.delete(*keys)


_backend: _Backend | None = None


def get_backend() -> _Backend:
    global _backend
    if _backend is None:
        _backend = RedisBackend(settings.redis_url) if settings.rate_limit_backend == "redis" else MemoryBackend()
    return _backend


def _digest(value: str) -> str:
    return hashlib.sha256(value.strip().lower().encode()).hexdigest()[:32]


def client_ip(request: Request) -> str:
    """The caller's address. Behind Vercel or a load balancer the first X-Forwarded-For
    entry is the client; the platform overwrites that header, so it can't be forged there."""
    forwarded = request.headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _wait_text(seconds: int) -> str:
    if seconds < 90:
        return f"{seconds} seconds"
    minutes = math.ceil(seconds / 60)
    if minutes < 90:
        return f"{minutes} minutes"
    return f"{math.ceil(minutes / 60)} hours"


async def limit(name: str, subject: str, max_calls: int, window: int, message: str | None = None) -> None:
    """Counts one call for (name, subject); the call over `max_calls` in `window` seconds is refused."""
    if not settings.rate_limit_enabled:
        return
    count, retry_after = await get_backend().incr(f"rl:{name}:{_digest(subject)}", window)
    if count > max_calls:
        raise RateLimitedError(
            message or f"Too many attempts. Please wait {_wait_text(retry_after)} and try again.", retry_after
        )


def ip_limit(name: str, max_calls: int, window: int):
    """A route dependency: at most `max_calls` per `window` seconds from one address."""

    async def dependency(request: Request) -> None:
        await limit(name, client_ip(request), max_calls, window)

    return Depends(dependency)


# --- Sign-in lockout: progressive, per email address ----------------------------------------

LOGIN_FREE_FAILURES = 5
"""Wrong passwords allowed in a row before the account's sign-in pauses."""
_LOGIN_FAILURE_WINDOW = 3600
_LOGIN_FIRST_LOCK = 30
_LOGIN_MAX_LOCK = 900


async def check_login_lock(email: str) -> None:
    if not settings.rate_limit_enabled:
        return
    wait = await get_backend().ttl(f"login-lock:{_digest(email)}")
    if wait > 0:
        raise RateLimitedError(
            f"Too many incorrect sign-ins. Please wait {_wait_text(wait)} and try again, or reset your password.", wait
        )


async def record_login_failure(email: str) -> None:
    """Each wrong password after the first few doubles the pause: 30s, 1m, 2m ... up to 15m."""
    if not settings.rate_limit_enabled:
        return
    backend = get_backend()
    failures, _ = await backend.incr(f"login-fail:{_digest(email)}", _LOGIN_FAILURE_WINDOW)
    if failures >= LOGIN_FREE_FAILURES:
        pause = min(_LOGIN_FIRST_LOCK * 2 ** (failures - LOGIN_FREE_FAILURES), _LOGIN_MAX_LOCK)
        await backend.set_ttl_flag(f"login-lock:{_digest(email)}", pause)


async def clear_login_failures(email: str) -> None:
    if settings.rate_limit_enabled:
        await get_backend().delete(f"login-fail:{_digest(email)}", f"login-lock:{_digest(email)}")


# --- AI allowance: a daily cap and a cap on calls running at once, per doctor ---------------

_DAY = 86400
_SLOT_TTL = 900
"""A slot frees itself after 15 minutes even if a request died without releasing it."""


async def _ai_guard(doctor: CurrentDoctor) -> AsyncIterator[None]:
    """Every route that calls an AI provider depends on this, in beta or not. The daily
    count is per doctor; concurrent calls are capped so one account can't hold the database
    pool or the providers' rate limits."""
    if not settings.rate_limit_enabled:
        yield
        return
    backend = get_backend()
    count, retry_after = await backend.incr(f"ai-day:{doctor.id}", _DAY)
    if count > settings.ai_daily_generation_limit:
        raise RateLimitedError(
            f"You've reached today's limit of {settings.ai_daily_generation_limit} AI generations. "
            f"It resets in {_wait_text(retry_after)}.",
            retry_after,
        )
    slot_key = f"ai-running:{doctor.id}"
    running, _ = await backend.incr(slot_key, _SLOT_TTL)
    if running > settings.ai_concurrent_generations:
        await backend.decr(slot_key)
        raise RateLimitedError(
            "Another generation is still running. Please wait for it to finish, then try again.", 10
        )
    try:
        yield
    finally:
        await backend.decr(slot_key)


AIGuard = Annotated[None, Depends(_ai_guard)]
"""Add `_: AIGuard` to a route that calls Claude, FLUX or a news search."""

AI_GUARD = Depends(_ai_guard)
"""For a route decorator: `dependencies=[AI_GUARD]`."""
