import hashlib
import hmac
import secrets
from functools import lru_cache
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

import jwt
from passlib.context import CryptContext

from app.core.config import settings

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")


def hash_password(password: str) -> str:
    return pwd_context.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    return pwd_context.verify(plain_password, hashed_password)


def _create_token(
    subject: str,
    expires_delta: timedelta,
    token_type: Literal["access", "refresh"],
    jti: str | None = None,
    session_id: int | None = None,
) -> str:
    now = datetime.now(timezone.utc)
    payload: dict[str, Any] = {"sub": subject, "type": token_type, "iat": now, "exp": now + expires_delta}
    if jti is not None:
        payload["jti"] = jti
    if session_id is not None:
        payload["sid"] = session_id
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def create_access_token(subject: str, session_id: int | None = None) -> str:
    """`session_id` ("sid") ties the access token to its DoctorSession row, so revoking
    a session (or logging out) rejects its access token immediately instead of only once
    it expires and the next refresh fails."""
    return _create_token(
        subject, timedelta(minutes=settings.access_token_expire_minutes), "access", session_id=session_id
    )


def create_refresh_token(subject: str, jti: str) -> str:
    """`jti` ties this token to its DoctorSession row (see auth.issue_tokens), so a
    refresh can find and rotate the same session instead of minting a new one, and a
    revoked session can actually be rejected."""
    return _create_token(subject, timedelta(days=settings.refresh_token_expire_days), "refresh", jti=jti)


def decode_token(token: str) -> dict[str, Any]:
    return jwt.decode(token, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm])


# --- Password rules --------------------------------------------------------------------------

MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_LENGTH = 128
_MAX_PASSWORD_BYTES = 72  # bcrypt ignores anything past 72 bytes, so longer isn't accepted
_COMMON_PASSWORDS = {
    "password1", "password12", "password123", "passw0rd", "12345678a", "123456789a", "qwerty123",
    "qwerty1234", "abc12345", "abcd1234", "welcome1", "welcome123", "iloveyou1", "admin123", "letmein1",
    "doctor123", "docore123", "greymatter123", "changeme1", "test1234", "1q2w3e4r",
}


def password_problem(password: str) -> str | None:
    """Why `password` can't be used as a new password, or None when it can."""
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"Password must be at least {MIN_PASSWORD_LENGTH} characters."
    if len(password) > MAX_PASSWORD_LENGTH or len(password.encode()) > _MAX_PASSWORD_BYTES:
        return "Password is too long (at most 72 bytes)."
    if not any(ch.isalpha() for ch in password) or not any(ch.isdigit() for ch in password):
        return "Password must contain at least one letter and one number."
    if password.strip().lower() in _COMMON_PASSWORDS:
        return "That password is too common. Please choose another."
    return None


def check_new_password(password: str) -> str:
    """For a Pydantic AfterValidator: the password, or a ValueError naming the rule it breaks."""
    problem = password_problem(password)
    if problem:
        raise ValueError(problem)
    return password


# --- Password reset tokens -------------------------------------------------------------------

PASSWORD_RESET_MINUTES = 30


def _password_fingerprint(hashed_password: str) -> str:
    """Changes whenever the password does, so a reset link works once and old links die."""
    return hmac.new(settings.jwt_secret_key.encode(), hashed_password.encode(), hashlib.sha256).hexdigest()[:32]


def create_password_reset_token(doctor_id: int, hashed_password: str) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(doctor_id), "type": "password_reset", "pwf": _password_fingerprint(hashed_password),
        "iat": now, "exp": now + timedelta(minutes=PASSWORD_RESET_MINUTES),
    }
    return jwt.encode(payload, settings.jwt_secret_key, algorithm=settings.jwt_algorithm)


def reset_token_doctor_id(token: str) -> tuple[int, str] | None:
    """(doctor_id, fingerprint) for a valid, unexpired reset token, else None."""
    try:
        payload = decode_token(token)
        if payload.get("type") != "password_reset":
            return None
        return int(payload["sub"]), str(payload["pwf"])
    except (jwt.PyJWTError, KeyError, ValueError):
        return None


def reset_fingerprint_matches(fingerprint: str, hashed_password: str) -> bool:
    return hmac.compare_digest(fingerprint, _password_fingerprint(hashed_password))


# A real bcrypt hash to check against when the email is unknown, so a sign-in takes the same
# time whether or not the account exists.
@lru_cache
def _dummy_hash() -> str:
    return pwd_context.hash(secrets.token_urlsafe(16))


def burn_password_check(password: str) -> None:
    pwd_context.verify(password, _dummy_hash())
