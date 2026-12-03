"""Email verification for new accounts.

Flow: POST /auth/register validates the form and emails a 6-digit code -> the client
sends it to /auth/register/verify -> only then is the account created and signed in.
Until then nothing exists but a SignupChallenge, holding the form with the password
already hashed.

Same rules as sign-in codes (app/services/two_factor.py): codes from `secrets`, 10 minutes
to use them, 5 wrong guesses, resend after 60 seconds (3 times), at most 5 sign-ups per
email address per 15 minutes, and only hashes stored.
"""

import hmac
import logging
import secrets
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger("medscribe.email")

from app.models.doctor import SignupChallenge
from app.services.email_templates import verification_email
from app.services.providers.email.registry import get_email_provider
from app.services.two_factor import (
    CHALLENGE_WINDOW,
    MAX_CHALLENGES_PER_WINDOW,
    MAX_FAILED_ATTEMPTS,
    MAX_SENDS,
    RESEND_COOLDOWN,
    TwoFactorError,
    _hash_challenge,
    _hash_code,
    _new_code,
    _now,
    _seconds_left,
)

logger = logging.getLogger("medscribe.email")

CODE_TTL = timedelta(minutes=10)


async def _send_code(email: str, name: str, code: str) -> None:
    minutes = int(CODE_TTL.total_seconds() // 60)
    try:
        message = verification_email(name, code, minutes)
        await get_email_provider().send(
            to=email, subject=message.subject, text=message.text, html=message.html, images=message.images,
        )
    except Exception as exc:
        logger.exception("Verification code email failed: %s: %s", type(exc).__name__, exc)
        raise TwoFactorError(
            503, "code_not_sent", "We couldn't send your verification code. Please check the email address and try again."
        ) from exc


async def start_signup(
    db: AsyncSession, email: str, profile: dict, device_label: str | None, client_platform: str
) -> tuple[str, SignupChallenge]:
    """Emails a code for this sign-up and returns (challenge_id, challenge). Commits only
    once the email went out, so a failed send leaves nothing behind."""
    since = _now() - CHALLENGE_WINDOW
    recent = await db.scalar(
        select(func.count()).select_from(SignupChallenge).where(
            SignupChallenge.email == email, SignupChallenge.created_at > since
        )
    )
    if (recent or 0) >= MAX_CHALLENGES_PER_WINDOW:
        oldest = await db.scalar(
            select(func.min(SignupChallenge.created_at)).where(
                SignupChallenge.email == email, SignupChallenge.created_at > since
            )
        )
        raise TwoFactorError(
            429, "too_many_signups", "Too many sign-up attempts for this email. Please wait a few minutes and try again.",
            retry_after=_seconds_left(oldest + CHALLENGE_WINDOW) if oldest else int(CHALLENGE_WINDOW.total_seconds()),
        )

    challenge_id = secrets.token_urlsafe(32)
    challenge_hash = _hash_challenge(challenge_id)
    code = _new_code()
    now = _now()
    challenge = SignupChallenge(
        email=email,
        profile=profile,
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
        await _send_code(email, profile.get("name") or "there", code)
    except TwoFactorError:
        await db.rollback()
        raise
    await db.commit()
    return challenge_id, challenge


async def _open(db: AsyncSession, challenge_id: str) -> SignupChallenge:
    challenge = await db.scalar(
        select(SignupChallenge).where(SignupChallenge.challenge_hash == _hash_challenge(challenge_id))
    )
    if challenge is None or challenge.consumed_at is not None:
        raise TwoFactorError(400, "challenge_invalid", "This sign-up has ended. Please fill in the form again.")
    return challenge


async def resend_code(db: AsyncSession, challenge_id: str) -> SignupChallenge:
    challenge = await _open(db, challenge_id)
    next_allowed = challenge.last_sent_at + RESEND_COOLDOWN
    if _now() < next_allowed:
        wait = _seconds_left(next_allowed)
        raise TwoFactorError(429, "resend_too_soon", f"Please wait {wait} seconds before requesting a new code.", wait)
    if challenge.sends >= MAX_SENDS:
        raise TwoFactorError(429, "too_many_codes", "Too many codes requested. Please fill in the form again.")

    code = _new_code()
    now = _now()
    challenge.code_hash = _hash_code(challenge.challenge_hash, code)
    challenge.expires_at = now + CODE_TTL
    challenge.failed_attempts = 0
    challenge.sends += 1
    challenge.last_sent_at = now
    try:
        await _send_code(challenge.email, challenge.profile.get("name") or "there", code)
    except TwoFactorError:
        await db.rollback()
        raise
    await db.commit()
    return challenge


async def verify_code(db: AsyncSession, challenge_id: str, code: str) -> SignupChallenge:
    """Marks the sign-up used and returns it; the caller creates the account (and commits).
    Every failure path commits its own state change before raising."""
    challenge = await _open(db, challenge_id)
    if _now() >= challenge.expires_at:
        raise TwoFactorError(400, "code_expired", "This code has expired. Request a new one.")

    entered = "".join(code.split())
    if not (len(entered) == 6 and entered.isdigit()) or not hmac.compare_digest(
        _hash_code(challenge.challenge_hash, entered), challenge.code_hash
    ):
        challenge.failed_attempts += 1
        left = MAX_FAILED_ATTEMPTS - challenge.failed_attempts
        if left <= 0:
            challenge.consumed_at = _now()
            await db.commit()
            raise TwoFactorError(429, "too_many_attempts", "Too many incorrect codes. Please fill in the form again.")
        await db.commit()
        raise TwoFactorError(
            400, "code_incorrect", f"That code isn't right. {left} attempt{'s' if left != 1 else ''} left."
        )

    challenge.consumed_at = _now()
    return challenge
