"""The doctor's content language: the one last picked on the create page. The next create
page starts on it. It applies from a project's ideas step onward only: weekly-plan and
trending ideas are always in English."""
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import Language
from app.models.settings import DoctorSettings


async def remember_language(db: AsyncSession, doctor_id: int, language: Language) -> None:
    """Saves `language` as the doctor's content language (committed with the caller's work)."""
    settings_row = await db.scalar(select(DoctorSettings).where(DoctorSettings.doctor_id == doctor_id))
    if settings_row is not None and settings_row.default_language != language.value:
        settings_row.default_language = language.value


def in_indic_script(*texts: str | None) -> bool:
    """True when any text has Indic-script letters (Hindi and Marathi are Devanagari): copy
    that isn't English, such as a weekly plan built before plans were English only."""
    return any("ऀ" <= c <= "෿" for text in texts if text for c in text)
