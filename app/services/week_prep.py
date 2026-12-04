"""Gets a doctor's week ready while they sign in.

The first time a doctor opens the app each week, their weekly plan and trending topics are
built from a live news search, which takes about a minute. Started as soon as the password
is accepted (or the account is created), that work runs while the doctor types the emailed
code, so Home usually finds it done. It builds exactly what opening Home would build, under
the same locks, so it never costs a second news search: a request that arrives mid-build
waits for it and then reads the result."""

import asyncio
import logging

from app.core.config import settings
from app.core.db import AsyncSessionLocal
from app.models.doctor import Doctor
from app.services import admin_events

logger = logging.getLogger(__name__)

# Running tasks, kept so they aren't garbage-collected before they finish.
_running: set[asyncio.Task] = set()


def prepare_week(doctor_id: int) -> None:
    """Starts building this week's plan and trending topics in the background, if missing."""
    if not settings.prepare_week_on_sign_in:
        return
    for job in (_plan, _trending):
        task = asyncio.create_task(_run(job, doctor_id))
        _running.add(task)
        task.add_done_callback(_running.discard)


async def _run(job, doctor_id: int) -> None:
    admin_events.attribute(doctor_id=doctor_id)
    try:
        async with AsyncSessionLocal() as db:
            doctor = await db.get(Doctor, doctor_id)
            if doctor is not None and doctor.is_active:
                await job(db, doctor)
    except Exception:
        # Opening Home builds it anyway (and shows any error there).
        logger.warning("Preparing the week for doctor %s failed (%s)", doctor_id, job.__name__, exc_info=True)


async def _plan(db, doctor: Doctor) -> None:
    from app.api.v1.endpoints.weekly_plan import _get_or_build_current_plan

    await _get_or_build_current_plan(db, doctor)
    await db.commit()


async def _trending(db, doctor: Doctor) -> None:
    from app.api.v1.endpoints.trending import list_trending

    await list_trending(doctor, db)
