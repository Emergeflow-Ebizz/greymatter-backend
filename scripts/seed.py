"""Seeds plan definitions and the template library. (Trending topics are found per doctor
from real news when they first open Trending each week, so there is nothing to seed.)
Run with: python -m scripts.seed
"""

import asyncio

from sqlalchemy import select

from app.core.db import AsyncSessionLocal
from app.models.enums import ContentType, PlanTier
from app.models.plan import PlanDefinition
from app.models.template import Template
from app.services.carousel_templates import TEMPLATES as DESIGNED_TEMPLATES

PLANS = [
    PlanDefinition(tier=PlanTier.FREE, monthly_credits=100, monthly_images=30, storage_gb=2, price_inr=0, unlocked_template_tiers="FREE"),
    PlanDefinition(tier=PlanTier.PRO, monthly_credits=1000, monthly_images=300, storage_gb=50, price_inr=999, unlocked_template_tiers="FREE,PRO"),
    PlanDefinition(tier=PlanTier.PREMIUM, monthly_credits=5000, monthly_images=1000, storage_gb=250, price_inr=2499, unlocked_template_tiers="FREE,PRO,PREMIUM"),
]

# The designed carousel templates (app/services/carousel_templates.py draws their slides),
# then the plain entries for the other content types.
TEMPLATES = [
    *(
        Template(name=t.name, category=ContentType.CAROUSEL, required_tier=t.tier, description=t.description, layout=t.key)
        for t in DESIGNED_TEMPLATES.values()
    ),
    Template(name="Warning Signs Card", category=ContentType.SINGLE_POST, required_tier=PlanTier.FREE, description="Bold single-message post with helpline slot."),
    Template(name="Myth vs Fact Split", category=ContentType.SINGLE_POST, required_tier=PlanTier.PRO, description="Red/green split with corrected claim."),
    Template(name="Talking-point Video Script", category=ContentType.VIDEO_SCRIPT, required_tier=PlanTier.PRO, description="Four-beat spoken script, 30-45s read."),
    Template(name="Reel Hook Sequence", category=ContentType.REEL_CONTENT, required_tier=PlanTier.PRO, description="Five-beat vertical reel with on-screen text."),
    Template(name="Three Tips Card", category=ContentType.SINGLE_POST, required_tier=PlanTier.PRO, description="Numbered tips with icon column."),
    Template(name="Diagram Image Set", category=ContentType.IMAGES, required_tier=PlanTier.PRO, description="Four matched illustrations, brand palette."),
    Template(name="Anatomy Image Pack", category=ContentType.IMAGES, required_tier=PlanTier.PREMIUM, description="High-detail labelled anatomy visuals."),
]

async def seed() -> None:
    async with AsyncSessionLocal() as db:
        for row, model in ((PLANS, PlanDefinition), (TEMPLATES, Template)):
            existing = (await db.execute(select(model))).scalars().first()
            if existing is not None:
                print(f"{model.__tablename__} already seeded, skipping")
                continue
            db.add_all(row)
        await db.commit()
    print("Seed complete.")


if __name__ == "__main__":
    asyncio.run(seed())
