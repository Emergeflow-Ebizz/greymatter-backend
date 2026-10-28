from fastapi import APIRouter, File, UploadFile
from sqlalchemy import select

from app.core.deps import CurrentDoctor, DbSession
from app.models.doctor import DoctorSession
from app.schemas.doctor import DoctorProfile, DoctorProfileUpdate, SecuritySettingsUpdate, SessionOut
from app.services.image_uploads import delete_stored_image, store_uploaded_image

router = APIRouter(prefix="/users/me", tags=["profile"])

_MAX_IMAGE_UPLOAD_BYTES = 5 * 1024 * 1024


async def _store_doctor_image(doctor_id: int, key_prefix: str, file: UploadFile) -> str:
    """Uploads the file and returns the storage KEY (not a URL - see app/schemas/doctor.py
    for how a key becomes a displayable, presigned URL at read time)."""
    stored = await store_uploaded_image(file, f"{key_prefix}/{doctor_id}", _MAX_IMAGE_UPLOAD_BYTES, "5MB")
    return stored.key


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


@router.post("/photo", response_model=DoctorProfile)
async def upload_photo(doctor: CurrentDoctor, db: DbSession, file: UploadFile = File(...)) -> DoctorProfile:
    old_key = doctor.photo_url
    doctor.photo_url = await _store_doctor_image(doctor.id, "doctor-photos", file)
    await db.commit()
    await db.refresh(doctor)
    await delete_stored_image(old_key)
    return DoctorProfile.model_validate(doctor)


@router.post("/logo", response_model=DoctorProfile)
async def upload_logo(doctor: CurrentDoctor, db: DbSession, file: UploadFile = File(...)) -> DoctorProfile:
    old_key = doctor.logo_url
    doctor.logo_url = await _store_doctor_image(doctor.id, "clinic-logos", file)
    await db.commit()
    await db.refresh(doctor)
    await delete_stored_image(old_key)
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
