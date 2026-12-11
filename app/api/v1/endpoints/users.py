import logging
from datetime import datetime, timezone

from fastapi import APIRouter, File, UploadFile
from sqlalchemy import select

from app.core.deps import CurrentDoctor, DbSession
from app.core.exceptions import ReauthRequiredError
from app.core.rate_limit import limit
from app.core.security import verify_password
from app.services.email_templates import two_factor_off_email
from app.services.providers.email.registry import get_email_provider
from app.models.doctor import DoctorSession
from app.schemas.doctor import DoctorProfile, DoctorProfileUpdate, OnboardingComplete, SecuritySettingsUpdate, SessionOut
from app.services.image_uploads import delete_stored_image, store_uploaded_image

router = APIRouter(prefix="/users/me", tags=["profile"])
logger = logging.getLogger(__name__)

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


@router.post("/onboarding", response_model=DoctorProfile)
async def complete_onboarding(body: OnboardingComplete, doctor: CurrentDoctor, db: DbSession) -> DoctorProfile:
    """The sign-up flow's last step ("Let me in"): records the privacy consent and marks the
    sign-up finished. Calling it again changes nothing."""
    now = datetime.now(timezone.utc)
    if doctor.privacy_consent_at is None:
        doctor.privacy_consent_at = now
    if doctor.onboarding_completed_at is None:
        doctor.onboarding_completed_at = now
    await db.commit()
    await db.refresh(doctor)
    return DoctorProfile.model_validate(doctor)


@router.post("/photo", response_model=DoctorProfile)
async def upload_photo(doctor: CurrentDoctor, db: DbSession, file: UploadFile = File(...)) -> DoctorProfile:
    old_key = doctor.photo_url
    doctor.photo_url = await _store_doctor_image(doctor.id, "doctor-photos", file)
    await db.commit()
    await db.refresh(doctor)
    await delete_stored_image(old_key, f"doctor-photos/{doctor.id}/")
    return DoctorProfile.model_validate(doctor)


@router.post("/logo", response_model=DoctorProfile)
async def upload_logo(doctor: CurrentDoctor, db: DbSession, file: UploadFile = File(...)) -> DoctorProfile:
    old_key = doctor.logo_url
    doctor.logo_url = await _store_doctor_image(doctor.id, "clinic-logos", file)
    await db.commit()
    await db.refresh(doctor)
    await delete_stored_image(old_key, f"clinic-logos/{doctor.id}/")
    return DoctorProfile.model_validate(doctor)


@router.patch("/security", response_model=DoctorProfile)
async def update_security(body: SecuritySettingsUpdate, doctor: CurrentDoctor, db: DbSession) -> DoctorProfile:
    """Turning two-factor sign-in off needs the current password (a stolen access token alone
    can't weaken the account), and the doctor is emailed about it. Turning things on doesn't."""
    changes = body.model_dump(exclude_unset=True)
    password = changes.pop("current_password", None)
    turning_2fa_off = changes.get("two_factor_enabled") is False and doctor.two_factor_enabled
    if turning_2fa_off:
        await limit("password-check", str(doctor.id), 5, 15 * 60)
        if not password or not verify_password(password, doctor.hashed_password):
            raise ReauthRequiredError("Enter your current password to turn off two-factor sign-in.")
    for field, value in changes.items():
        setattr(doctor, field, value)
    await db.commit()
    await db.refresh(doctor)
    if turning_2fa_off:
        try:
            message = two_factor_off_email(doctor.name)
            await get_email_provider().send(
                to=doctor.email, subject=message.subject, text=message.text, html=message.html, images=message.images,
            )
        except Exception:
            logger.warning("Couldn't send the two-factor-off notice to doctor %s", doctor.id)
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
