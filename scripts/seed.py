"""Seeds plan definitions, the template library, and trending topics.
Run with: python -m scripts.seed
"""

import asyncio

from sqlalchemy import select

from app.core.db import AsyncSessionLocal
from app.models.enums import ContentType, PlanTier
from app.models.plan import PlanDefinition
from app.models.template import Template
from app.models.trending import TrendingTopic

PLANS = [
    PlanDefinition(tier=PlanTier.FREE, monthly_credits=100, monthly_images=30, storage_gb=2, price_inr=0, unlocked_template_tiers="FREE"),
    PlanDefinition(tier=PlanTier.PRO, monthly_credits=1000, monthly_images=300, storage_gb=50, price_inr=999, unlocked_template_tiers="FREE,PRO"),
    PlanDefinition(tier=PlanTier.PREMIUM, monthly_credits=5000, monthly_images=1000, storage_gb=250, price_inr=2499, unlocked_template_tiers="FREE,PRO,PREMIUM"),
]

TEMPLATES = [
    Template(name="Clinical Carousel", category=ContentType.CAROUSEL, required_tier=PlanTier.FREE, description="4 slides, high-contrast, citation footer."),
    Template(name="Two-number Explainer", category=ContentType.CAROUSEL, required_tier=PlanTier.FREE, description="Side-by-side comparison layout."),
    Template(name="Warning Signs Card", category=ContentType.SINGLE_POST, required_tier=PlanTier.FREE, description="Bold single-message post with helpline slot."),
    Template(name="Myth vs Fact Split", category=ContentType.SINGLE_POST, required_tier=PlanTier.PRO, description="Red/green split with corrected claim."),
    Template(name="Talking-point Video Script", category=ContentType.VIDEO_SCRIPT, required_tier=PlanTier.PRO, description="Four-beat spoken script, 30-45s read."),
    Template(name="Reel Hook Sequence", category=ContentType.REEL_CONTENT, required_tier=PlanTier.PRO, description="Five-beat vertical reel with on-screen text."),
    Template(name="Three Tips Card", category=ContentType.SINGLE_POST, required_tier=PlanTier.PRO, description="Numbered tips with icon column."),
    Template(name="Diagram Image Set", category=ContentType.IMAGES, required_tier=PlanTier.PRO, description="Four matched illustrations, brand palette."),
    Template(name="Clinic Brand Series", category=ContentType.CAROUSEL, required_tier=PlanTier.PREMIUM, description="Branded 8-slide series with logo lockup."),
    Template(name="Anatomy Image Pack", category=ContentType.IMAGES, required_tier=PlanTier.PREMIUM, description="High-detail labelled anatomy visuals."),
]

TRENDING_TOPICS = [
    TrendingTopic(topic="World Heart Day screening drives", genre="Preventive screening", growth="+182%"),
    TrendingTopic(topic="Heart attacks in under-40s", genre="Preventive screening", growth="+118%"),
    TrendingTopic(topic="Reading your lipid profile", genre="Preventive screening", growth="+44%"),
    TrendingTopic(topic="Feeling fine is not the same as normal BP", genre="Hypertension", growth="+96%"),
]


async def seed() -> None:
    async with AsyncSessionLocal() as db:
        for row, model in ((PLANS, PlanDefinition), (TEMPLATES, Template), (TRENDING_TOPICS, TrendingTopic)):
            existing = (await db.execute(select(model))).scalars().first()
            if existing is not None:
                print(f"{model.__tablename__} already seeded, skipping")
                continue
            db.add_all(row)
        await db.commit()
    print("Seed complete.")


if __name__ == "__main__":
    asyncio.run(seed())
