"""Email verification for new accounts.

Flow: POST /auth/register validates the form and emails a 6-digit code -> the client
sends it to /auth/register/verify -> only then is the account created and signed in.
Until then nothing exists but a SignupChallenge, holding the form with the password
already hashed.

Same rules as sign-in codes (app/services/two_factor.py): codes from `secrets`, 10 minutes
to use them, 5 wrong guesses, resend after 60 seconds (3 times), at most 5 sign-ups per
email address per 15 minutes, and only hashes stored.
"""

import logging
import secrets
from datetime import timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.doctor import SignupChallenge
from app.core.config import settings
from app.services.email_templates import account_exists_email, verification_email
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
    use_attempt,
)

logger = logging.getLogger("medscribe.email")

CODE_TTL = timedelta(minutes=10)


async def _send_code(email: str, name: str, code: str, existing_account: bool = False) -> None:
    """The sign-up code, or, when the address already has an account, a note saying so
    instead (no code): the form's answer is the same either way, so it reveals nothing."""
    minutes = int(CODE_TTL.total_seconds() // 60)
    try:
        if existing_account:
            web = settings.web_app_url.rstrip("/")
            message = account_exists_email(name, f"{web}/", f"{web}/forgot-password")
        else:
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
        await _send_code(email, profile.get("name") or "there", code, bool(profile.get("existing_account")))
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
    challenge.sends += 1  # the wrong-guess budget carries over: a resend gives no more guesses
    challenge.last_sent_at = now
    try:
        await _send_code(
            challenge.email, challenge.profile.get("name") or "there", code, bool(challenge.profile.get("existing_account"))
        )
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
    await use_attempt(
        db, challenge, code,
        ended_message="This sign-up has ended. Please fill in the form again.",
        locked_message="Too many incorrect codes. Please fill in the form again.",
    )
    return challenge
