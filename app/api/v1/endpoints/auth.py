import logging
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Annotated

import jwt
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import JSONResponse
from sqlalchemy import func, select, update

from app.core.client_platform import detect_client_platform
from app.core.config import settings
from app.core.deps import CurrentDoctor, DbSession, oauth2_scheme
from app.core.exceptions import ReauthRequiredError
from app.core.rate_limit import (
    check_login_lock,
    clear_login_failures,
    ip_limit,
    limit,
    RateLimitedError,
    record_login_failure,
)
from app.core.security import (
    PASSWORD_RESET_MINUTES,
    burn_password_check,
    create_access_token,
    create_password_reset_token,
    create_refresh_token,
    decode_token,
    hash_password,
    reset_fingerprint_matches,
    reset_token_doctor_id,
    verify_password,
)
from app.models.doctor import Doctor, DoctorSession
from app.models.notification import NotificationSettings
from app.models.settings import DEFAULT_BRAND_PREFERENCES, DoctorSettings
from app.schemas.auth import (
    LoginChallengeOut,
    LoginCodeRequest,
    LoginCodeResendRequest,
    LoginCodeVerifyRequest,
    LoginRequest,
    LogoutRequest,
    PasswordChangeRequest,
    PasswordResetConfirm,
    PasswordResetRequest,
    RefreshRequest,
    RegisterRequest,
    SignupChallengeOut,
    TokenResponse,
)
from app.schemas.doctor import DoctorProfile
from app.services import email_verification, two_factor
from app.services.email_templates import password_changed_email, password_reset_email
from app.services.providers.email.registry import get_email_provider
from app.services.week_prep import prepare_week

router = APIRouter(prefix="/auth", tags=["auth"])
logger = logging.getLogger(__name__)

_MINUTE = 60
_HOUR = 3600

REFRESH_REUSE_GRACE = timedelta(seconds=30)
"""A refresh token replaced less than this long ago still works once more: two browser tabs
refreshing at the same moment both present it. Later than that, it means a copy is in use."""

_INVALID_REFRESH = "Invalid refresh token"


def _platform_for(request: Request, explicit: str | None = None, device_label: str | None = None) -> str:
    return detect_client_platform(
        explicit=explicit,
        header=request.headers.get("x-client-platform"),
        device_label=device_label,
        user_agent=request.headers.get("user-agent"),
    )


def _uses_cookie(request: Request) -> bool:
    """The web app (it says so with X-Client-Platform: web) keeps its refresh token in an
    HttpOnly cookie, where no script can read it. The mobile app gets it in the body."""
    return (request.headers.get("x-client-platform") or "").strip().lower() == "web"


def _set_refresh_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        settings.refresh_cookie_name, token,
        max_age=settings.refresh_token_expire_days * 86400,
        path=f"{settings.api_v1_prefix}/auth",
        httponly=True, secure=settings.refresh_cookie_secure, samesite=settings.refresh_cookie_samesite,
    )


def _clear_refresh_cookie(response: Response) -> None:
    response.delete_cookie(
        settings.refresh_cookie_name, path=f"{settings.api_v1_prefix}/auth",
        httponly=True, secure=settings.refresh_cookie_secure, samesite=settings.refresh_cookie_samesite,
    )


def _require_csrf_header(request: Request) -> None:
    """A request that relies on the cookie must carry a header a cross-site form can't send
    (and CORS lets only the listed origins send), on top of the cookie's SameSite."""
    if request.headers.get("x-csrf-protection") != "1":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Missing X-CSRF-Protection header")


async def _issue_tokens(
    db: DbSession,
    doctor: Doctor,
    device_label: str | None,
    session: DoctorSession | None = None,
    client_platform: str = "unknown",
    *,
    request: Request,
    response: Response,
    keep_refresh: bool = False,
) -> TokenResponse:
    """Issues a fresh access/refresh pair. On login/register, `session` is None and a new
    DoctorSession row is created (one per device). On refresh, the caller passes the
    existing session so it gets its jti rotated and `last_seen_at` bumped in place,
    instead of a brand-new "Unknown device" row piling up on every silent refresh.
    `keep_refresh` hands back the session's current refresh token without rotating it (a
    replaced token used again inside the grace window), so that replaced token stays the
    one the session remembers and reusing it later still ends the session.
    The web app gets its refresh token as an HttpOnly cookie, not in the body."""
    jti = str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    if session is not None and keep_refresh:
        jti = session.refresh_token_jti
        session.last_seen_at = now
    elif session is None:
        session = DoctorSession(
            doctor_id=doctor.id,
            refresh_token_jti=jti,
            device_label=device_label or "Unknown device",
            client_platform=client_platform,
        )
        db.add(session)
        await db.flush()  # assigns session.id for the access token's "sid" claim
    else:
        session.previous_refresh_jti = session.refresh_token_jti
        session.refresh_rotated_at = now
        session.refresh_token_jti = jti
        session.last_seen_at = now

    access_token = create_access_token(str(doctor.id), session_id=session.id)
    refresh_token = create_refresh_token(str(doctor.id), jti)
    await db.commit()
    if _uses_cookie(request):
        _set_refresh_cookie(response, refresh_token)
        refresh_token = None
    return TokenResponse(access_token=access_token, refresh_token=refresh_token, doctor=DoctorProfile.model_validate(doctor))


_PROFILE_FIELDS = (
    "name", "specialization", "sub_speciality", "clinic_name", "phone", "clinic_address", "credential",
    "reception_phone", "reception_email",
)


async def _doctor_by_email(db: DbSession, email: str) -> Doctor | None:
    """Case-insensitive: older accounts may have been saved with capitals."""
    return (await db.execute(select(Doctor).where(func.lower(Doctor.email) == email.strip().lower()))).scalar_one_or_none()


async def _email_taken(db: DbSession, email: str) -> bool:
    return await _doctor_by_email(db, email) is not None


def _signup_out(challenge_id: str, email: str) -> SignupChallengeOut:
    return SignupChallengeOut(
        challenge_id=challenge_id,
        email_hint=two_factor.mask_email(email),
        expires_in=int(email_verification.CODE_TTL.total_seconds()),
        resend_after=int(two_factor.RESEND_COOLDOWN.total_seconds()),
    )


@router.post(
    "/register", response_model=SignupChallengeOut, status_code=status.HTTP_202_ACCEPTED,
    dependencies=[ip_limit("register", 10, _HOUR)],
)
async def register(body: RegisterRequest, request: Request, db: DbSession) -> SignupChallengeOut:
    """Step 1 of sign-up: emails a 6-digit code to the address. No account exists until
    /register/verify confirms the code - so nobody can register an address they can't read.

    An address that already has an account gets the same answer, so the form can't be used
    to find out who has one; its owner is emailed "you already have an account" instead of a code."""
    profile = {field: getattr(body, field) for field in _PROFILE_FIELDS}
    if body.password is None:
        # Passwordless: an unguessable password nobody knows. The account signs in with
        # emailed codes, and "Forgot password" can still set a real one later.
        profile["hashed_password"] = hash_password(secrets.token_urlsafe(32))
        profile["passwordless"] = True
    else:
        profile["hashed_password"] = hash_password(body.password)
    if body.brand is not None:
        profile["brand"] = body.brand.model_dump(exclude_none=True)
    existing = await _doctor_by_email(db, body.email)
    if existing is not None:
        profile = {"name": existing.name, "existing_account": True}
    platform = _platform_for(request, body.client_platform, body.device_label)
    challenge_id, _ = await email_verification.start_signup(db, body.email, profile, body.device_label, platform)
    return _signup_out(challenge_id, body.email)


@router.post(
    "/register/verify", response_model=TokenResponse, status_code=status.HTTP_201_CREATED,
    dependencies=[ip_limit("code-verify", 30, 10 * _MINUTE)],
)
async def verify_registration(
    body: LoginCodeVerifyRequest, request: Request, response: Response, db: DbSession
) -> TokenResponse:
    """Step 2 of sign-up: the emailed code. Creates the account and signs it in."""
    challenge = await email_verification.verify_code(db, body.challenge_id, body.code)
    if challenge.profile.get("existing_account") or await _email_taken(db, challenge.email):
        await db.commit()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already registered")

    profile = challenge.profile
    doctor = Doctor(
        email=challenge.email.strip().lower(),
        hashed_password=profile["hashed_password"],
        **{field: profile.get(field) for field in _PROFILE_FIELDS},
        # The one-page form (with a password) asks for everything up front. The passwordless
        # flow creates the account halfway: clinic, images and consent come after
        # (POST /users/me/onboarding).
        onboarding_completed_at=None if profile.get("passwordless") else datetime.now(timezone.utc),
    )
    db.add(doctor)
    await db.flush()

    # Colours picked on the sign-up form (an older pending sign-up has none).
    db.add(DoctorSettings(doctor_id=doctor.id, brand_preferences={**DEFAULT_BRAND_PREFERENCES, **profile.get("brand", {})}))
    db.add(NotificationSettings(doctor_id=doctor.id))
    tokens = await _issue_tokens(
        db, doctor, device_label=challenge.device_label, client_platform=challenge.client_platform,
        request=request, response=response,
    )
    prepare_week(doctor.id)  # the account is saved now; its first Home is ready sooner
    return tokens


@router.post(
    "/register/resend", response_model=SignupChallengeOut, dependencies=[ip_limit("code-resend", 10, 10 * _MINUTE)]
)
async def resend_registration_code(body: LoginCodeResendRequest, db: DbSession) -> SignupChallengeOut:
    challenge = await email_verification.resend_code(db, body.challenge_id)
    return _signup_out(body.challenge_id, challenge.email)


@router.post("/login", response_model=TokenResponse, dependencies=[ip_limit("login", 30, 10 * _MINUTE)])
async def login(body: LoginRequest, request: Request, response: Response, db: DbSession) -> TokenResponse:
    """Wrong passwords for one email pause its sign-in, longer each time (app/core/rate_limit.py).
    An unknown email takes as long to refuse as a wrong password, and reads the same."""
    await check_login_lock(body.email)
    doctor = await _doctor_by_email(db, body.email)
    if doctor is None:
        burn_password_check(body.password)
    if doctor is None or not verify_password(body.password, doctor.hashed_password) or not doctor.is_active:
        await record_login_failure(body.email)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password")
    await clear_login_failures(body.email)

    platform = _platform_for(request, body.client_platform, body.device_label)
    # The password is right: get the week ready while the doctor finishes signing in.
    prepare_week(doctor.id)
    if not doctor.two_factor_enabled:
        return await _issue_tokens(
            db, doctor, device_label=body.device_label, client_platform=platform, request=request, response=response
        )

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


@router.post("/login/verify", response_model=TokenResponse, dependencies=[ip_limit("code-verify", 30, 10 * _MINUTE)])
async def verify_login_code(
    body: LoginCodeVerifyRequest, request: Request, response: Response, db: DbSession
) -> TokenResponse:
    """The emailed code for a challenge from /login (2FA) or /login/code (passwordless).
    Tokens - and the device's session - are created only here."""
    challenge = await two_factor.verify_challenge(db, body.challenge_id, body.code)
    doctor = await db.get(Doctor, challenge.doctor_id) if challenge.doctor_id is not None else None
    if doctor is None or not doctor.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password")
    return await _issue_tokens(
        db, doctor, device_label=challenge.device_label, client_platform=challenge.client_platform,
        request=request, response=response,
    )


@router.post("/login/resend", response_model=LoginChallengeOut, dependencies=[ip_limit("code-resend", 10, 10 * _MINUTE)])
async def resend_login_code(body: LoginCodeResendRequest, db: DbSession) -> LoginChallengeOut:
    challenge = await two_factor.resend_code(db, body.challenge_id)
    doctor = await db.get(Doctor, challenge.doctor_id) if challenge.doctor_id is not None else None
    return _challenge_out(body.challenge_id, doctor.email if doctor is not None else challenge.email or "")


def _challenge_out(challenge_id: str, email: str) -> LoginChallengeOut:
    return LoginChallengeOut(
        challenge_id=challenge_id,
        email_hint=two_factor.mask_email(email),
        expires_in=int(two_factor.CODE_TTL.total_seconds()),
        resend_after=int(two_factor.RESEND_COOLDOWN.total_seconds()),
    )


@router.post(
    "/login/code", response_model=LoginChallengeOut, status_code=status.HTTP_202_ACCEPTED,
    dependencies=[ip_limit("login", 30, 10 * _MINUTE)],
)
async def request_login_code(body: LoginCodeRequest, request: Request, db: DbSession) -> LoginChallengeOut:
    """Passwordless sign-in, step 1: emails a 6-digit code; /login/verify exchanges it for
    tokens. Works for every account without two-step sign-in, with or without a password.

    An address with no account gets the same answer (a stand-in challenge no code opens), so
    the form can't be used to find out who has one; its owner is emailed "sign up" instead.
    So does an account with two-step sign-in on: a code alone would skip its password, so
    its owner is emailed "sign in with your password" instead."""
    platform = _platform_for(request, body.client_platform, body.device_label)
    doctor = await _doctor_by_email(db, body.email)
    if doctor is None or not doctor.is_active:
        challenge_id = await two_factor.start_decoy(db, body.email, body.device_label, platform)
        return _challenge_out(challenge_id, body.email)
    if doctor.two_factor_enabled:
        challenge_id = await two_factor.start_decoy(db, doctor.email, body.device_label, platform, doctor=doctor)
        return _challenge_out(challenge_id, doctor.email)
    challenge_id, _ = await two_factor.start_challenge(db, doctor, body.device_label, platform)
    prepare_week(doctor.id)  # get the week ready while the doctor opens their email
    return _challenge_out(challenge_id, doctor.email)


def _refresh_token_from(request: Request, body: RefreshRequest | LogoutRequest | None) -> str | None:
    """The refresh token in the body (mobile, or a web app migrating from storage), else the
    web app's cookie, which then needs the CSRF header."""
    if body is not None and body.refresh_token:
        return body.refresh_token
    cookie = request.cookies.get(settings.refresh_cookie_name)
    if cookie:
        _require_csrf_header(request)
    return cookie


@router.post("/refresh", response_model=TokenResponse, dependencies=[ip_limit("refresh", 120, 10 * _MINUTE)])
async def refresh(request: Request, response: Response, db: DbSession, body: RefreshRequest | None = None) -> TokenResponse:
    token = _refresh_token_from(request, body)
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=_INVALID_REFRESH)
    try:
        payload = decode_token(token)
        if payload.get("type") != "refresh":
            raise ValueError("wrong token type")
        doctor_id = int(payload["sub"])
        jti = str(payload["jti"])  # every refresh token names its session; older ones have expired
    except (jwt.PyJWTError, KeyError, ValueError) as exc:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=_INVALID_REFRESH) from exc

    doctor = await db.get(Doctor, doctor_id)
    if doctor is None or not doctor.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=_INVALID_REFRESH)

    session = (
        await db.execute(
            select(DoctorSession).where(DoctorSession.refresh_token_jti == jti, DoctorSession.doctor_id == doctor_id)
            .with_for_update()
        )
    ).scalar_one_or_none()
    replaced_token = session is None
    if session is None:
        # Not the current token: maybe the one this session just replaced.
        session = (
            await db.execute(
                select(DoctorSession).where(
                    DoctorSession.previous_refresh_jti == jti, DoctorSession.doctor_id == doctor_id
                ).with_for_update()
            )
        ).scalar_one_or_none()
        if session is None:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=_INVALID_REFRESH)
        rotated_at = session.refresh_rotated_at
        if not session.revoked and (rotated_at is None or datetime.now(timezone.utc) - rotated_at > REFRESH_REUSE_GRACE):
            # An old refresh token came back long after it was replaced: someone holds a copy.
            # End the session for everyone; the owner signs in again.
            session.revoked = True
            await db.commit()
            logger.warning("Refresh token reuse: session %s of doctor %s revoked", session.id, doctor_id)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="This session was ended for your security. Please sign in again."
            )
    if session.revoked:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Session has been revoked")

    return await _issue_tokens(
        db, doctor, device_label=None, session=session, client_platform=_platform_for(request),
        request=request, response=response, keep_refresh=replaced_token,
    )


def _signed_in_as(token: str | None, token_type: str) -> dict | None:
    """The token's claims when it is a valid, unexpired token of that type, else None."""
    if not token:
        return None
    try:
        payload = decode_token(token)
        if payload.get("type") != token_type:
            return None
        int(payload["sub"])
    except (jwt.PyJWTError, KeyError, ValueError):
        return None
    return payload


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    request: Request,
    response: Response,
    db: DbSession,
    token: Annotated[str | None, Depends(oauth2_scheme)],
    body: LogoutRequest | None = None,
) -> None:
    """Revokes the caller's own session: its refresh token stops working, its access
    token is rejected from the next request on, and the device stays listed as revoked on
    Active sessions. The web app's refresh cookie is cleared.

    The session is found from the access token, or from the refresh token (body or cookie)
    when the access token has expired. Holding the refresh token is proof enough: it could
    mint a new access token anyway. Neither token valid is a 401."""
    _clear_refresh_cookie(response)
    access = _signed_in_as(token, "access")
    refresh = _signed_in_as(_refresh_token_from(request, body), "refresh")
    if access is None and refresh is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate credentials",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if access is not None and access.get("sid") is not None:
        query = select(DoctorSession).where(
            DoctorSession.doctor_id == int(access["sub"]), DoctorSession.id == access["sid"]
        )
    elif refresh is not None and refresh.get("jti"):
        query = select(DoctorSession).where(
            DoctorSession.doctor_id == int(refresh["sub"]), DoctorSession.refresh_token_jti == refresh["jti"]
        )
    else:
        return

    session = (await db.execute(query)).scalar_one_or_none()
    if session is not None and not session.revoked:
        session.revoked = True
        await db.commit()


# --- Passwords ---------------------------------------------------------------------------------

async def _revoke_sessions(db: DbSession, doctor_id: int, keep_session_id: int | None = None) -> None:
    query = update(DoctorSession).where(DoctorSession.doctor_id == doctor_id, DoctorSession.revoked.is_(False))
    if keep_session_id is not None:
        query = query.where(DoctorSession.id != keep_session_id)
    await db.execute(query.values(revoked=True).execution_options(synchronize_session=False))


async def _send_quietly(doctor: Doctor, message) -> None:
    """Security notices are best effort: a mail failure never undoes the change."""
    try:
        await get_email_provider().send(
            to=doctor.email, subject=message.subject, text=message.text, html=message.html, images=message.images,
        )
    except Exception:
        logger.warning("Couldn't send a security email to doctor %s", doctor.id)


@router.post("/password/change", status_code=status.HTTP_204_NO_CONTENT)
async def change_password(
    body: PasswordChangeRequest, doctor: CurrentDoctor, db: DbSession, token: Annotated[str | None, Depends(oauth2_scheme)]
) -> None:
    """Needs the current password. Every other device is signed out; this one stays in."""
    await limit("password-change", str(doctor.id), 5, 15 * _MINUTE)
    if not verify_password(body.current_password, doctor.hashed_password):
        raise ReauthRequiredError()
    doctor.hashed_password = hash_password(body.new_password)
    payload = _signed_in_as(token, "access") or {}
    await _revoke_sessions(db, doctor.id, keep_session_id=payload.get("sid"))
    await db.commit()
    await _send_quietly(doctor, password_changed_email(doctor.name))


_RESET_ANSWER = {"detail": "If an account exists for that email, we've sent a link to reset the password."}


@router.post("/password/reset", status_code=status.HTTP_202_ACCEPTED, dependencies=[ip_limit("password-reset", 5, _HOUR)])
async def request_password_reset(body: PasswordResetRequest, db: DbSession) -> dict[str, str]:
    """Emails a reset link when the account exists. The answer is the same either way."""
    try:
        await limit("password-reset-email", body.email, 3, _HOUR)
    except RateLimitedError:
        return _RESET_ANSWER  # over the per-address limit: same answer, nothing sent
    doctor = await _doctor_by_email(db, body.email)
    if doctor is not None and doctor.is_active:
        token = create_password_reset_token(doctor.id, doctor.hashed_password)
        url = f"{settings.web_app_url.rstrip('/')}/reset-password#token={token}"
        await _send_quietly(doctor, password_reset_email(doctor.name, url, PASSWORD_RESET_MINUTES))
    return _RESET_ANSWER


@router.post(
    "/password/reset/confirm", status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[ip_limit("password-reset-confirm", 10, 10 * _MINUTE)],
)
async def confirm_password_reset(body: PasswordResetConfirm, db: DbSession) -> None:
    """Sets the new password and signs out every device. The link works once: the token is
    bound to the old password, so it stops working the moment the password changes."""
    claims = reset_token_doctor_id(body.token)
    doctor = await db.get(Doctor, claims[0]) if claims else None
    if doctor is None or not doctor.is_active or not reset_fingerprint_matches(claims[1], doctor.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="This reset link has expired or was already used. Request a new one."
        )
    doctor.hashed_password = hash_password(body.new_password)
    await _revoke_sessions(db, doctor.id)
    await db.commit()
    await clear_login_failures(doctor.email)
    await _send_quietly(doctor, password_changed_email(doctor.name))

