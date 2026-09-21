from fastapi import APIRouter
from sqlalchemy import select

from app.core.deps import CurrentDoctor, DbSession
from app.models.settings import DoctorSettings
from app.schemas.settings import DoctorSettingsOut, DoctorSettingsUpdate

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
    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(settings_row, field, value)
    await db.commit()
    await db.refresh(settings_row)
    return DoctorSettingsOut.model_validate(settings_row)
