import uuid
from datetime import datetime, timezone

import jwt
from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import JSONResponse
from sqlalchemy import select

from app.core.client_platform import detect_client_platform
from app.core.deps import AccessPayload, CurrentDoctor, DbSession
from app.core.security import create_access_token, create_refresh_token, decode_token, hash_password, verify_password
from app.models.doctor import Doctor, DoctorSession
from app.models.notification import NotificationSettings
from app.models.settings import DEFAULT_BRAND_PREFERENCES, DoctorSettings
from app.schemas.auth import (
    LoginChallengeOut,
    LoginCodeResendRequest,
    LoginCodeVerifyRequest,
    LoginRequest,
    LogoutRequest,
    RefreshRequest,
    RegisterRequest,
    SignupChallengeOut,
    TokenResponse,
)
from app.schemas.doctor import DoctorProfile
from app.services import email_verification, two_factor
from app.services.week_prep import prepare_week

router = APIRouter(prefix="/auth", tags=["auth"])


def _platform_for(request: Request, explicit: str | None = None, device_label: str | None = None) -> str:
    return detect_client_platform(
        explicit=explicit,
        header=request.headers.get("x-client-platform"),
        device_label=device_label,
        user_agent=request.headers.get("user-agent"),
    )


async def _issue_tokens(
    db: DbSession,
    doctor: Doctor,
    device_label: str | None,
    session: DoctorSession | None = None,
    client_platform: str = "unknown",
) -> TokenResponse:
    """Issues a fresh access/refresh pair. On login/register, `session` is None and a new
    DoctorSession row is created (one per device). On refresh, the caller passes the
    existing session so it gets its jti rotated and `last_seen_at` bumped in place,
    instead of a brand-new "Unknown device" row piling up on every silent refresh."""
    jti = str(uuid.uuid4())
    if session is None:
        session = DoctorSession(
            doctor_id=doctor.id,
            refresh_token_jti=jti,
            device_label=device_label or "Unknown device",
            client_platform=client_platform,
        )
        db.add(session)
        await db.flush()  # assigns session.id for the access token's "sid" claim
    else:
        session.refresh_token_jti = jti
        session.last_seen_at = datetime.now(timezone.utc)

    access_token = create_access_token(str(doctor.id), session_id=session.id)
    refresh_token = create_refresh_token(str(doctor.id), jti)
    await db.commit()
    return TokenResponse(access_token=access_token, refresh_token=refresh_token, doctor=DoctorProfile.model_validate(doctor))


_PROFILE_FIELDS = (
    "name", "specialization", "sub_speciality", "clinic_name", "phone", "clinic_address", "credential",
    "reception_phone", "reception_email",
)


async def _email_taken(db: DbSession, email: str) -> bool:
    return (await db.execute(select(Doctor.id).where(Doctor.email == email))).scalar_one_or_none() is not None


def _signup_out(challenge_id: str, email: str) -> SignupChallengeOut:
    return SignupChallengeOut(
        challenge_id=challenge_id,
        email_hint=two_factor.mask_email(email),
        expires_in=int(email_verification.CODE_TTL.total_seconds()),
        resend_after=int(two_factor.RESEND_COOLDOWN.total_seconds()),
    )


@router.post("/register", response_model=SignupChallengeOut, status_code=status.HTTP_202_ACCEPTED)
async def register(body: RegisterRequest, request: Request, db: DbSession) -> SignupChallengeOut:
    """Step 1 of sign-up: emails a 6-digit code to the address. No account exists until
    /register/verify confirms the code - so nobody can register an address they can't read."""
    if await _email_taken(db, body.email):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already registered")

    profile = {field: getattr(body, field) for field in _PROFILE_FIELDS}
    profile["hashed_password"] = hash_password(body.password)
    if body.brand is not None:
        profile["brand"] = body.brand.model_dump(exclude_none=True)
    platform = _platform_for(request, body.client_platform, body.device_label)
    challenge_id, _ = await email_verification.start_signup(db, body.email, profile, body.device_label, platform)
    return _signup_out(challenge_id, body.email)


@router.post("/register/verify", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
async def verify_registration(body: LoginCodeVerifyRequest, db: DbSession) -> TokenResponse:
    """Step 2 of sign-up: the emailed code. Creates the account and signs it in."""
    challenge = await email_verification.verify_code(db, body.challenge_id, body.code)
    if await _email_taken(db, challenge.email):
        await db.commit()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already registered")

    profile = challenge.profile
    doctor = Doctor(
        email=challenge.email,
        hashed_password=profile["hashed_password"],
        **{field: profile.get(field) for field in _PROFILE_FIELDS},
    )
    db.add(doctor)
    await db.flush()

    # Colours picked on the sign-up form (an older pending sign-up has none).
    db.add(DoctorSettings(doctor_id=doctor.id, brand_preferences={**DEFAULT_BRAND_PREFERENCES, **profile.get("brand", {})}))
    db.add(NotificationSettings(doctor_id=doctor.id))
    tokens = await _issue_tokens(db, doctor, device_label=challenge.device_label, client_platform=challenge.client_platform)
    prepare_week(doctor.id)  # the account is saved now; its first Home is ready sooner
    return tokens


@router.post("/register/resend", response_model=SignupChallengeOut)
async def resend_registration_code(body: LoginCodeResendRequest, db: DbSession) -> SignupChallengeOut:
    challenge = await email_verification.resend_code(db, body.challenge_id)
    return _signup_out(body.challenge_id, challenge.email)


@router.post("/login", response_model=TokenResponse)
async def login(body: LoginRequest, request: Request, db: DbSession) -> TokenResponse:
    result = await db.execute(select(Doctor).where(Doctor.email == body.email))
    doctor = result.scalar_one_or_none()
    if doctor is None or not verify_password(body.password, doctor.hashed_password):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password")

    platform = _platform_for(request, body.client_platform, body.device_label)
    # The password is right: get the week ready while the doctor finishes signing in.
    prepare_week(doctor.id)
    if not doctor.two_factor_enabled:
        return await _issue_tokens(db, doctor, device_label=body.device_label, client_platform=platform)

    # 2FA on: no tokens yet. A 401 (not a 200 without tokens) so a client that predates 2FA
    # shows `detail` as an error instead of mistaking this for a signed-in response.
    challenge_id, _ = await two_factor.start_challenge(db, doctor, body.device_label, platform)
    hint = two_factor.mask_email(doctor.email)
    return JSONResponse(
        status_code=status.HTTP_401_UNAUTHORIZED,
        content={
            "detail": f"Enter the 6-digit code we emailed to {hint}.",
            "code": "two_factor_required",
            **LoginChallengeOut(
                challenge_id=challenge_id,
                email_hint=hint,
                expires_in=int(two_factor.CODE_TTL.total_seconds()),
                resend_after=int(two_factor.RESEND_COOLDOWN.total_seconds()),
            ).model_dump(),
        },
    )


@router.post("/login/verify", response_model=TokenResponse)
async def verify_login_code(body: LoginCodeVerifyRequest, db: DbSession) -> TokenResponse:
    """Second step of a 2FA sign-in: the emailed code for the challenge from /login.
    Tokens - and the device's session - are created only here."""
    challenge = await two_factor.verify_challenge(db, body.challenge_id, body.code)
    doctor = await db.get(Doctor, challenge.doctor_id)
    if doctor is None or not doctor.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password")
    return await _issue_tokens(
        db, doctor, device_label=challenge.device_label, client_platform=challenge.client_platform
    )


@router.post("/login/resend", response_model=LoginChallengeOut)
async def resend_login_code(body: LoginCodeResendRequest, db: DbSession) -> LoginChallengeOut:
    challenge = await two_factor.resend_code(db, body.challenge_id)
    doctor = await db.get(Doctor, challenge.doctor_id)
    return LoginChallengeOut(
        challenge_id=body.challenge_id,
        email_hint=two_factor.mask_email(doctor.email),
        expires_in=int(two_factor.CODE_TTL.total_seconds()),
        resend_after=int(two_factor.RESEND_COOLDOWN.total_seconds()),
    )


@router.post("/refresh", response_model=TokenResponse)
async def refresh(body: RefreshRequest, request: Request, db: DbSession) -> TokenResponse:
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

    session: DoctorSession | None = None
    jti = payload.get("jti")
    if jti is not None:
        session_result = await db.execute(
            select(DoctorSession).where(DoctorSession.refresh_token_jti == jti, DoctorSession.doctor_id == doctor_id)
        )
        session = session_result.scalar_one_or_none()
        if session is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid refresh token")
        if session.revoked:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session has been revoked")
    # jti-less tokens predate session rotation (issued before this fix) - fall through
    # and mint a fresh session for them rather than hard-failing a still-valid refresh token.

    return await _issue_tokens(db, doctor, device_label=None, session=session, client_platform=_platform_for(request))


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    payload: AccessPayload, doctor: CurrentDoctor, db: DbSession, body: LogoutRequest | None = None
) -> None:
    """Revokes the caller's own session: its refresh token stops working, its access
    token is rejected from the next request on, and the device stays listed as revoked on
    Active sessions. A legacy (sid-less) token with no matching refresh token is a no-op 204."""
    query = select(DoctorSession).where(DoctorSession.doctor_id == doctor.id)
    session_id = payload.get("sid")
    if session_id is not None:
        query = query.where(DoctorSession.id == session_id)
    else:
        jti = None
        if body is not None and body.refresh_token:
            try:
                jti = decode_token(body.refresh_token).get("jti")
            except jwt.PyJWTError:
                jti = None
        if jti is None:
            return
        query = query.where(DoctorSession.refresh_token_jti == jti)

    session = (await db.execute(query)).scalar_one_or_none()
    if session is not None and not session.revoked:
        session.revoked = True
        await db.commit()
