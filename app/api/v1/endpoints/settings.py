from fastapi import APIRouter, HTTPException, status
from pydantic import ValidationError
from sqlalchemy import select

from app.core.deps import CurrentDoctor, DbSession
from app.core.features import content_type_offered
from app.models.doctor import Doctor
from app.models.enums import ContentType, Language, PlanTier
from app.models.settings import DoctorSettings
from app.schemas.settings import BrandColors, DoctorSettingsOut, DoctorSettingsUpdate
from app.services.usage_service import require_tier

router = APIRouter(prefix="/settings", tags=["settings"])


@router.get("", response_model=DoctorSettingsOut)
async def get_settings(doctor: CurrentDoctor, db: DbSession) -> DoctorSettingsOut:
    result = await db.execute(select(DoctorSettings).where(DoctorSettings.doctor_id == doctor.id))
    settings_row = result.scalar_one()
    return DoctorSettingsOut.model_validate(settings_row)


@router.patch("", response_model=DoctorSettingsOut)
async def update_settings(body: DoctorSettingsUpdate, doctor: CurrentDoctor, db: DbSession) -> DoctorSettingsOut:
    result = await db.execute(select(DoctorSettings).where(DoctorSettings.doctor_id == doctor.id))
    settings_row = result.scalar_one()
    fields = body.model_dump(exclude_unset=True)
    if fields.get("preferred_languages") is not None:
        fields["preferred_languages"] = _normalize_languages(fields["preferred_languages"], doctor)
    if fields.get("default_language") is not None:
        fields["default_language"] = _normalize_languages([fields["default_language"]], doctor)[-1]
    if fields.get("default_content_type") is not None:
        fields["default_content_type"] = _normalize_content_type(fields["default_content_type"])
        # A switched-off type can't be picked as the default; one already saved stays.
        chosen = fields["default_content_type"]
        if chosen != settings_row.default_content_type and not content_type_offered(ContentType(chosen)):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail=f"{chosen} is not offered right now. Choose another format.",
            )
    if fields.get("brand_preferences") is not None:
        fields["brand_preferences"] = _normalize_brand(fields["brand_preferences"])
    for field, value in fields.items():
        setattr(settings_row, field, value)
    await db.commit()
    await db.refresh(settings_row)
    return DoctorSettingsOut.model_validate(settings_row)


def _normalize_languages(values: list[str], doctor: Doctor) -> list[str]:
    """Canonical names, no duplicates, English always included (both apps show it as
    always on). Hindi and Marathi need PRO, the same rule project creation enforces -
    a 403 with the upgrade message, which both apps already show."""
    by_name = {language.value.lower(): language.value for language in Language}
    chosen: list[str] = []
    for value in values:
        name = by_name.get(str(value).strip().lower())
        if name is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unknown language '{value}'. Choose from {', '.join(by_name.values())}.",
            )
        if name not in chosen:
            chosen.append(name)
    if Language.ENGLISH.value not in chosen:
        chosen.insert(0, Language.ENGLISH.value)
    if any(name != Language.ENGLISH.value for name in chosen):
        require_tier(doctor, PlanTier.PRO, "Multilingual output")
    return chosen


def _normalize_content_type(value: str) -> str:
    """Accepts any casing - the mobile app edits this as free text - and stores the
    canonical value the Create screens preselect."""
    by_name = {content_type.value.lower(): content_type.value for content_type in ContentType}
    name = by_name.get(value.strip().lower())
    if name is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unknown default format '{value}'. Choose from {', '.join(by_name.values())}.",
        )
    return name


def _normalize_brand(brand: dict) -> dict:
    """Brand colours are drawn on slides, so they must be real colours: up to 8 distinct
    #RRGGBB values, an optional main gradient and up to 6 gradients. The other brand keys
    pass through as before."""
    colour_keys = {key: brand[key] for key in ("brand_colors", "brand_gradient", "brand_gradients") if key in brand}
    if not colour_keys:
        return brand
    try:
        colours = BrandColors.model_validate(colour_keys)
    except ValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Brand colours must be up to 8 colours like #0D519B, and each of up to 6 gradients needs two of them.",
        ) from exc
    return {**brand, **colours.model_dump(include=set(colour_keys))}
