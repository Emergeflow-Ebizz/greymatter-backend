"""Email one-time-code two-factor authentication for sign-in.

Flow: password OK + 2FA on -> `start_challenge` emails a 6-digit code and returns an opaque
challenge id -> the client sends the code to `verify_challenge` -> only then are tokens issued.

Codes come from `secrets`, live 5 minutes, allow 5 wrong guesses, and can be resent after a
60-second cooldown (at most 3 resends). A doctor can start at most 5 challenges per 15
minutes. Nothing usable is stored: the challenge id is SHA-256 hashed, the code HMAC'd.
"""

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.models.doctor import Doctor, LoginChallenge
from app.services.email_templates import no_account_email, password_sign_in_email, sign_in_email
from app.services.providers.email.registry import get_email_provider

CODE_TTL = timedelta(minutes=5)
MAX_FAILED_ATTEMPTS = 5
RESEND_COOLDOWN = timedelta(seconds=60)
MAX_SENDS = 4  # the first email plus 3 resends
CHALLENGE_WINDOW = timedelta(minutes=15)
MAX_CHALLENGES_PER_WINDOW = 5


class TwoFactorError(Exception):
    """A sign-in-code failure the client should show as-is (`message`), with a stable `code`."""

    def __init__(self, status_code: int, code: str, message: str, retry_after: int | None = None):
        self.status_code, self.code, self.message, self.retry_after = status_code, code, message, retry_after


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _hmac_key() -> bytes:
    return (settings.otp_secret_key or settings.jwt_secret_key).encode()


def _hash_challenge(challenge_id: str) -> str:
    return hashlib.sha256(challenge_id.encode()).hexdigest()


def _hash_code(challenge_hash: str, code: str) -> str:
    # Bound to its challenge, so the same code on another challenge hashes differently.
    return hmac.new(_hmac_key(), f"{challenge_hash}:{code}".encode(), hashlib.sha256).hexdigest()


def _new_code() -> str:
    return f"{secrets.randbelow(1_000_000):06d}"


def mask_email(email: str) -> str:
    """d***@example.com - a fixed mask, so the hint doesn't leak the address's length."""
    name, _, domain = email.partition("@")
    return f"{name[:1]}***@{domain}"


def _seconds_left(until: datetime) -> int:
    return max(1, int((until - _now()).total_seconds()) + 1)


async def _send_code(doctor: Doctor, code: str, device_label: str | None = None) -> None:
    minutes = int(CODE_TTL.total_seconds() // 60)
    try:
        # An account with 2FA signs in with its password first; any other gets here by code alone.
        message = sign_in_email(doctor.name, code, minutes, device=device_label, passwordless=not doctor.two_factor_enabled)
        await get_email_provider().send(
            to=doctor.email, subject=message.subject, text=message.text, html=message.html, images=message.images,
        )
    except Exception as exc:
        raise TwoFactorError(
            503, "code_not_sent", "We couldn't send your sign-in code. Please try again in a moment."
        ) from exc


async def start_challenge(
    db: AsyncSession, doctor: Doctor, device_label: str | None, client_platform: str
) -> tuple[str, LoginChallenge]:
    """Emails a fresh code and returns (challenge_id, challenge). Commits only once the
    email went out, so a failed send leaves nothing behind."""
    since = _now() - CHALLENGE_WINDOW
    recent = await db.scalar(
        select(func.count()).select_from(LoginChallenge).where(
            LoginChallenge.doctor_id == doctor.id, LoginChallenge.created_at > since
        )
    )
    if (recent or 0) >= MAX_CHALLENGES_PER_WINDOW:
        oldest = await db.scalar(
            select(func.min(LoginChallenge.created_at)).where(
                LoginChallenge.doctor_id == doctor.id, LoginChallenge.created_at > since
            )
        )
        raise TwoFactorError(
            429, "too_many_sign_ins", "Too many sign-in attempts. Please wait a few minutes and try again.",
            retry_after=_seconds_left(oldest + CHALLENGE_WINDOW) if oldest else int(CHALLENGE_WINDOW.total_seconds()),
        )

    challenge_id = secrets.token_urlsafe(32)
    challenge_hash = _hash_challenge(challenge_id)
    code = _new_code()
    now = _now()
    challenge = LoginChallenge(
        doctor_id=doctor.id,
        challenge_hash=challenge_hash,
        code_hash=_hash_code(challenge_hash, code),
        expires_at=now + CODE_TTL,
        failed_attempts=0,
        sends=1,
        last_sent_at=now,
        device_label=device_label,
        client_platform=client_platform,
        created_at=now,
    )
    db.add(challenge)
    await db.flush()
    try:
        await _send_code(doctor, code, device_label)
    except TwoFactorError:
        await db.rollback()
        raise
    await db.commit()
    return challenge_id, challenge


async def start_decoy(
    db: AsyncSession, email: str, device_label: str | None, client_platform: str, doctor: Doctor | None = None
) -> str:
    """An email-code sign-in that must not open: for an address with no account, or (with
    `doctor`) for an account with two-step sign-in on, where a code alone would skip the
    password. Stored and handled like a real challenge (the same answers, attempt counting,
    resend rules and lock), but its code is never sent, so no code opens it. The address gets
    a short email instead ("sign up", or "sign in with your password"), so its owner isn't
    left waiting. Returns the challenge id."""
    since = _now() - CHALLENGE_WINDOW
    recent = await db.scalar(
        select(func.count()).select_from(LoginChallenge).where(
            LoginChallenge.email == email, LoginChallenge.created_at > since
        )
    )
    if (recent or 0) >= MAX_CHALLENGES_PER_WINDOW:
        raise TwoFactorError(
            429, "too_many_sign_ins", "Too many sign-in attempts. Please wait a few minutes and try again.",
            retry_after=int(CHALLENGE_WINDOW.total_seconds()),
        )
    challenge_id = secrets.token_urlsafe(32)
    challenge_hash = _hash_challenge(challenge_id)
    now = _now()
    db.add(LoginChallenge(
        doctor_id=None,
        email=email,
        challenge_hash=challenge_hash,
        code_hash=_hash_code(challenge_hash, secrets.token_hex(16)),  # not a 6-digit code: nothing matches it
        expires_at=now + CODE_TTL,
        failed_attempts=0,
        sends=1,
        last_sent_at=now,
        device_label=device_label,
        client_platform=client_platform,
        created_at=now,
    ))
    await db.commit()
    try:
        base = settings.web_app_url.rstrip('/')
        message = (
            password_sign_in_email(doctor.name, f"{base}/login") if doctor is not None
            else no_account_email(f"{base}/register")
        )
        await get_email_provider().send(
            to=email, subject=message.subject, text=message.text, html=message.html, images=message.images,
        )
    except Exception:
        pass  # a real sign-in would have answered the same; nothing to tell the caller
    return challenge_id


async def _open_challenge(db: AsyncSession, challenge_id: str) -> LoginChallenge:
    challenge = await db.scalar(
        select(LoginChallenge).where(LoginChallenge.challenge_hash == _hash_challenge(challenge_id))
    )
    if challenge is None or challenge.consumed_at is not None:
        raise TwoFactorError(400, "challenge_invalid", "This sign-in has ended. Please sign in again.")
    return challenge


async def resend_code(db: AsyncSession, challenge_id: str) -> LoginChallenge:
    """New code, new 5-minute window - after the cooldown, a few times. The wrong-guess
    budget is the challenge's, not the code's: a resend never gives more guesses."""
    challenge = await _open_challenge(db, challenge_id)
    next_allowed = challenge.last_sent_at + RESEND_COOLDOWN
    if _now() < next_allowed:
        wait = _seconds_left(next_allowed)
        raise TwoFactorError(429, "resend_too_soon", f"Please wait {wait} seconds before requesting a new code.", wait)
    if challenge.sends >= MAX_SENDS:
        raise TwoFactorError(429, "too_many_codes", "Too many codes requested. Please sign in again.")

    now = _now()
    if challenge.doctor_id is None:
        # A stand-in (start_decoy): the same answer as a real resend, and still no code.
        challenge.expires_at = now + CODE_TTL
        challenge.sends += 1
        challenge.last_sent_at = now
        await db.commit()
        return challenge

    doctor = await db.get(Doctor, challenge.doctor_id)
    code = _new_code()
    challenge.code_hash = _hash_code(challenge.challenge_hash, code)
    challenge.expires_at = now + CODE_TTL
    challenge.sends += 1
    challenge.last_sent_at = now
    try:
        await _send_code(doctor, code, challenge.device_label)
    except TwoFactorError:
        await db.rollback()
        raise
    await db.commit()
    return challenge


async def use_attempt(
    db: AsyncSession, challenge, code: str, *, ended_message: str, locked_message: str
) -> None:
    """Checks `code` against a LoginChallenge or SignupChallenge, atomically.

    Every guess first takes one attempt from the challenge's budget in a single UPDATE, so
    guesses sent at the same time are counted one by one (the row stays locked until this
    request commits) and no more than MAX_FAILED_ATTEMPTS are ever compared. A right code
    marks the challenge used in a second conditional UPDATE, so two requests can't both
    redeem it. Wrong-guess paths commit before raising; a right one leaves the commit to
    the caller, which issues tokens or creates the account in the same transaction."""
    model = type(challenge)
    used = await db.scalar(
        update(model)
        .where(model.id == challenge.id, model.consumed_at.is_(None))
        .values(failed_attempts=model.failed_attempts + 1)
        .returning(model.failed_attempts)
        .execution_options(synchronize_session=False)
    )
    if used is None:
        await db.rollback()
        raise TwoFactorError(400, "challenge_invalid", ended_message)

    async def lock() -> None:
        await db.execute(
            update(model).where(model.id == challenge.id).values(consumed_at=_now())
            .execution_options(synchronize_session=False)
        )
        await db.commit()
        raise TwoFactorError(429, "too_many_attempts", locked_message)

    if used > MAX_FAILED_ATTEMPTS:
        await lock()

    entered = "".join(code.split())
    right = len(entered) == 6 and entered.isdigit() and hmac.compare_digest(
        _hash_code(challenge.challenge_hash, entered), challenge.code_hash
    )
    if not right:
        left = MAX_FAILED_ATTEMPTS - used
        if left <= 0:
            await lock()
        await db.commit()
        raise TwoFactorError(
            400, "code_incorrect", f"That code isn't right. {left} attempt{'s' if left != 1 else ''} left."
        )

    now = _now()
    redeemed = await db.scalar(
        update(model)
        .where(model.id == challenge.id, model.consumed_at.is_(None))
        .values(consumed_at=now)
        .returning(model.id)
        .execution_options(synchronize_session=False)
    )
    if redeemed is None:
        await db.rollback()
        raise TwoFactorError(400, "challenge_invalid", ended_message)
    # Keep the loaded object in step with the row (the UPDATEs above bypassed it).
    challenge.failed_attempts, challenge.consumed_at = used, now


async def verify_challenge(db: AsyncSession, challenge_id: str, code: str) -> LoginChallenge:
    """Marks the challenge used and returns it; the caller issues tokens (and commits).
    Every failure path commits its own state change before raising."""
    challenge = await _open_challenge(db, challenge_id)
    if _now() >= challenge.expires_at:
        raise TwoFactorError(400, "code_expired", "This code has expired. Request a new one.")
    await use_attempt(
        db, challenge, code,
        ended_message="This sign-in has ended. Please sign in again.",
        locked_message="Too many incorrect codes. Please sign in again.",
    )
    return challenge
