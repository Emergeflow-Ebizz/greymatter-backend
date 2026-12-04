from typing import Annotated, Any

import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.client_platform import ClientPlatform, detect_client_platform
from app.core.config import settings
from app.core.db import get_db
from app.core.exceptions import WebOnlyFeatureError
from app.core.security import decode_token
from app.models.doctor import Doctor, DoctorSession
from app.services import admin_events

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login", auto_error=False)

_CREDENTIALS_ERROR = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="Could not validate credentials",
    headers={"WWW-Authenticate": "Bearer"},
)


async def get_access_payload(token: Annotated[str | None, Depends(oauth2_scheme)]) -> dict[str, Any]:
    if token is None:
        raise _CREDENTIALS_ERROR
    try:
        payload = decode_token(token)
        if payload.get("type") != "access":
            raise _CREDENTIALS_ERROR
        int(payload["sub"])
    except (jwt.PyJWTError, KeyError, ValueError) as exc:
        raise _CREDENTIALS_ERROR from exc
    return payload


async def get_current_doctor(
    payload: Annotated[dict[str, Any], Depends(get_access_payload)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Doctor:
    doctor_id = int(payload["sub"])
    result = await db.execute(select(Doctor).where(Doctor.id == doctor_id))
    doctor = result.scalar_one_or_none()
    if doctor is None or not doctor.is_active:
        raise _CREDENTIALS_ERROR

    # Every access token names its session ("sid"), so signing out or revoking a device takes
    # effect at once. Tokens from before sessions existed have long expired: none is accepted.
    session_id = payload.get("sid")
    if not isinstance(session_id, int):
        raise _CREDENTIALS_ERROR
    session_result = await db.execute(
        select(DoctorSession.revoked).where(DoctorSession.id == session_id, DoctorSession.doctor_id == doctor_id)
    )
    revoked = session_result.scalar_one_or_none()
    if revoked is None or revoked:
        raise _CREDENTIALS_ERROR
    # AI calls made while serving this request are reported to the admin panel under this doctor.
    admin_events.attribute(doctor_id=doctor.id)
    return doctor


async def get_client_platform(
    request: Request,
    payload: Annotated[dict[str, Any], Depends(get_access_payload)],
    doctor: Annotated[Doctor, Depends(get_current_doctor)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> ClientPlatform:
    """The platform recorded on the caller's session at login; if that's 'unknown' (or
    the token predates sessions in tokens), decided from this request's own headers."""
    session_id = payload.get("sid")
    if session_id is not None:
        recorded = await db.scalar(
            select(DoctorSession.client_platform).where(
                DoctorSession.id == session_id, DoctorSession.doctor_id == doctor.id
            )
        )
        if recorded and recorded != "unknown":
            return recorded  # type: ignore[return-value]
    return detect_client_platform(
        header=request.headers.get("x-client-platform"), user_agent=request.headers.get("user-agent")
    )


def web_only_message(feature: str) -> str:
    return (
        f"{feature} is available on the web only. Please sign in to DoCore on the web at "
        f"{settings.web_app_url} to use it."
    )


async def require_web_client(platform: Annotated[ClientPlatform, Depends(get_client_platform)]) -> None:
    if platform != "web":
        raise WebOnlyFeatureError(web_only_message("The Content Studio"), settings.web_app_url)


CurrentDoctor = Annotated[Doctor, Depends(get_current_doctor)]
CurrentPlatform = Annotated[ClientPlatform, Depends(get_client_platform)]
AccessPayload = Annotated[dict[str, Any], Depends(get_access_payload)]
DbSession = Annotated[AsyncSession, Depends(get_db)]
