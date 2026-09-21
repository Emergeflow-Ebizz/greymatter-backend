from fastapi import APIRouter
from sqlalchemy import select

from app.core.deps import CurrentDoctor, DbSession
from app.models.doctor import DoctorSession
from app.schemas.doctor import DoctorProfile, DoctorProfileUpdate, SecuritySettingsUpdate, SessionOut

router = APIRouter(prefix="/users/me", tags=["profile"])


@router.get("", response_model=DoctorProfile)
async def get_profile(doctor: CurrentDoctor) -> DoctorProfile:
    return DoctorProfile.model_validate(doctor)


@router.patch("", response_model=DoctorProfile)
async def update_profile(body: DoctorProfileUpdate, doctor: CurrentDoctor, db: DbSession) -> DoctorProfile:
    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(doctor, field, value)
    await db.commit()
    await db.refresh(doctor)
    return DoctorProfile.model_validate(doctor)


@router.patch("/security", response_model=DoctorProfile)
async def update_security(body: SecuritySettingsUpdate, doctor: CurrentDoctor, db: DbSession) -> DoctorProfile:
    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(doctor, field, value)
    await db.commit()
    await db.refresh(doctor)
    return DoctorProfile.model_validate(doctor)


@router.get("/sessions", response_model=list[SessionOut])
async def list_sessions(doctor: CurrentDoctor, db: DbSession) -> list[SessionOut]:
    result = await db.execute(
        select(DoctorSession).where(DoctorSession.doctor_id == doctor.id).order_by(DoctorSession.last_seen_at.desc())
    )
    return [SessionOut.model_validate(s) for s in result.scalars().all()]


@router.delete("/sessions/{session_id}", status_code=204)
async def revoke_session(session_id: int, doctor: CurrentDoctor, db: DbSession) -> None:
    result = await db.execute(
        select(DoctorSession).where(DoctorSession.id == session_id, DoctorSession.doctor_id == doctor.id)
    )
    session = result.scalar_one_or_none()
    if session is not None:
        session.revoked = True
        await db.commit()
