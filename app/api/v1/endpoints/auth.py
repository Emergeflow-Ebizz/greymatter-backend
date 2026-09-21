import uuid

import jwt
from fastapi import APIRouter, HTTPException, status
from sqlalchemy import select

from app.core.deps import DbSession
from app.core.security import create_access_token, create_refresh_token, decode_token, hash_password, verify_password
from app.models.doctor import Doctor, DoctorSession
from app.models.notification import NotificationSettings
from app.models.settings import DoctorSettings
from app.schemas.auth import LoginRequest, RefreshRequest, RegisterRequest, TokenResponse

router = APIRouter(prefix="/auth", tags=["auth"])


async def _issue_tokens(db: DbSession, doctor: Doctor, device_label: str | None) -> TokenResponse:
    access_token = create_access_token(str(doctor.id))
    refresh_token = create_refresh_token(str(doctor.id))
    jti = str(uuid.uuid4())
    db.add(
        DoctorSession(
            doctor_id=doctor.id,
            refresh_token_jti=jti,
            device_label=device_label or "Unknown device",
        )
    )
    await db.commit()
    return TokenResponse(access_token=access_token, refresh_token=refresh_token)


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
async def register(body: RegisterRequest, db: DbSession) -> TokenResponse:
    existing = await db.execute(select(Doctor).where(Doctor.email == body.email))
    if existing.scalar_one_or_none() is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already registered")

    doctor = Doctor(
        email=body.email,
        hashed_password=hash_password(body.password),
        name=body.name,
        specialization=body.specialization,
        clinic_name=body.clinic_name,
        phone=body.phone,
        clinic_address=body.clinic_address,
        credential=body.credential,
    )
    db.add(doctor)
    await db.flush()

    db.add(DoctorSettings(doctor_id=doctor.id))
    db.add(NotificationSettings(doctor_id=doctor.id))

    return await _issue_tokens(db, doctor, device_label=None)


@router.post("/login", response_model=TokenResponse)
async def login(body: LoginRequest, db: DbSession) -> TokenResponse:
    result = await db.execute(select(Doctor).where(Doctor.email == body.email))
    doctor = result.scalar_one_or_none()
    if doctor is None or not verify_password(body.password, doctor.hashed_password):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password")

    return await _issue_tokens(db, doctor, device_label=body.device_label)


@router.post("/refresh", response_model=TokenResponse)
async def refresh(body: RefreshRequest, db: DbSession) -> TokenResponse:
    try:
        payload = decode_token(body.refresh_token)
        if payload.get("type") != "refresh":
            raise ValueError("wrong token type")
        doctor_id = int(payload["sub"])
    except (jwt.PyJWTError, KeyError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token") from exc

    result = await db.execute(select(Doctor).where(Doctor.id == doctor_id))
    doctor = result.scalar_one_or_none()
    if doctor is None or not doctor.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token")

    return await _issue_tokens(db, doctor, device_label=None)
