"""Repairs projects left "generating" forever by the old approval flow, which charged and
saved the approval before generating: when generation then failed, the doctor was charged
and the project never finished. (Approval is one transaction now, so this can't happen
again.) Each stuck project is put back to an unapproved draft, so its strategy can be
approved again, and its approval charge is refunded.

Run with: python -m scripts.repair_stuck_generations           (shows what it would do)
          python -m scripts.repair_stuck_generations --apply   (does it)
"""

import asyncio
import sys
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.core.db import AsyncSessionLocal
from app.models.enums import AssetStatus, ProjectStatus, SpendAction
from app.models.project import ContentProject
from app.models.usage import UsageLedgerEntry, UsageQuota

# Older than this, a generation is certainly not still running.
_STUCK_AFTER = timedelta(minutes=15)


async def repair(apply: bool) -> None:
    cutoff = datetime.now(timezone.utc) - _STUCK_AFTER
    async with AsyncSessionLocal() as db:
        projects = (await db.execute(
            select(ContentProject).options(selectinload(ContentProject.assets))
            .where(ContentProject.status == ProjectStatus.GENERATING, ContentProject.updated_at < cutoff)
            .order_by(ContentProject.id)
        )).scalars().all()
        stuck = [p for p in projects if p.assets and all(a.status == AssetStatus.GENERATING for a in p.assets)]
        if not stuck:
            print("No stuck projects.")
            return
        for project in stuck:
            charge = await db.scalar(
                select(UsageLedgerEntry)
                .where(UsageLedgerEntry.doctor_id == project.doctor_id, UsageLedgerEntry.action == SpendAction.STRATEGY_APPROVAL,
                       UsageLedgerEntry.reference == f"project:{project.id}")
                .order_by(UsageLedgerEntry.id.desc())
            )
            refunded = await db.scalar(select(UsageLedgerEntry).where(UsageLedgerEntry.reference == f"refund:project:{project.id}"))
            credits = images = 0
            if charge is not None and refunded is None:
                credits, images = charge.credits_spent, charge.images_spent
            print(f"Project {project.id} (doctor {project.doctor_id}, {project.content_type.value}): reset to draft, "
                  f"refund {credits} credits and {images} images")
            if not apply:
                continue
            for asset in list(project.assets):
                project.assets.remove(asset)
            project.strategy_approved = False
            project.status = ProjectStatus.DRAFT
            if credits or images:
                quota = await db.scalar(select(UsageQuota).where(UsageQuota.doctor_id == project.doctor_id))
                # Only a charge in the current period is still counted against the doctor.
                if quota is not None and charge.created_at >= quota.period_start:
                    quota.credits_used = max(0, quota.credits_used - credits)
                    quota.images_used = max(0, quota.images_used - images)
                db.add(UsageLedgerEntry(
                    doctor_id=project.doctor_id, action=SpendAction.STRATEGY_APPROVAL, credits_spent=-credits,
                    images_spent=-images, reference=f"refund:project:{project.id}",
                ))
        if apply:
            await db.commit()
            print(f"Repaired {len(stuck)} project(s).")
        else:
            print("Nothing changed. Run again with --apply to repair them.")


if __name__ == "__main__":
    asyncio.run(repair(apply="--apply" in sys.argv))
