"""Advisory locks that page loads wait on only briefly.

A request that builds something slow (a week's plan from the news, a doctor's trends) holds a
per-doctor or per-specialty advisory lock until it commits. Other requests for the same thing
used to wait on it for as long as it took, each holding a database connection meanwhile: one
slow AI call could fill the connection pool and stall the whole API. Now they wait at most
LOCK_WAIT_SECONDS, then answer 503 (try again shortly) and give their connection back."""

from fastapi import HTTPException, status
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

LOCK_WAIT_SECONDS = 20
_LOCK_NOT_AVAILABLE = "55P03"  # PostgreSQL's lock_timeout error


def _timed_out(exc: DBAPIError) -> bool:
    orig = exc.orig
    code = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    return code == _LOCK_NOT_AVAILABLE or "lock timeout" in str(orig).lower()


async def advisory_xact_lock(db: AsyncSession, namespace: int, key, busy_detail: str) -> None:
    """Takes pg_advisory_xact_lock(namespace, key) for the rest of the transaction, waiting
    up to LOCK_WAIT_SECONDS for whoever holds it; then 503 with `busy_detail`."""
    await db.execute(text(f"SET LOCAL lock_timeout = '{int(LOCK_WAIT_SECONDS * 1000)}ms'"))
    try:
        await db.execute(select(func.pg_advisory_xact_lock(namespace, key)))
    except DBAPIError as exc:
        if _timed_out(exc):
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=busy_detail) from exc
        raise
    # Only the wait for this lock is limited, not what the request does next.
    await db.execute(text("SET LOCAL lock_timeout = 0"))
