"""The doctor's content language: the one last picked on the create page. The next create
page starts on it, and weekly-plan and trending ideas are written in it (natively, not
translated)."""
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import PlanUpgradeRequiredError
from app.models.doctor import Doctor
from app.models.enums import Language, PlanTier
from app.models.settings import DoctorSettings
from app.services.usage_service import require_tier


async def remember_language(db: AsyncSession, doctor_id: int, language: Language) -> None:
    """Saves `language` as the doctor's content language (committed with the caller's work)."""
    settings_row = await db.scalar(select(DoctorSettings).where(DoctorSettings.doctor_id == doctor_id))
    if settings_row is not None and settings_row.default_language != language.value:
        settings_row.default_language = language.value


async def content_language(db: AsyncSession, doctor: Doctor) -> str:
    """The language to write the doctor's ideas in. English when none is saved, or when the
    doctor's plan no longer includes other languages."""
    saved = await db.scalar(select(DoctorSettings.default_language).where(DoctorSettings.doctor_id == doctor.id))
    if saved not in {language.value for language in Language} or saved == Language.ENGLISH.value:
        return Language.ENGLISH.value
    try:
        require_tier(doctor, PlanTier.PRO, "Multilingual output")
    except PlanUpgradeRequiredError:
        return Language.ENGLISH.value
    return saved
