from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, Enum, ForeignKey, Integer, String, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.db import Base
from app.models.enums import PlanTier
from app.models.mixins import TimestampMixin


class Doctor(TimestampMixin, Base):
    __tablename__ = "doctors"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    hashed_password: Mapped[str] = mapped_column(String(255))

    name: Mapped[str] = mapped_column(String(255))
    specialization: Mapped[str | None] = mapped_column(String(255))
    sub_speciality: Mapped[str | None] = mapped_column(String(255))
    credential: Mapped[str | None] = mapped_column(String(100))
    registration_number: Mapped[str | None] = mapped_column(String(100))
    clinic_name: Mapped[str | None] = mapped_column(String(255))
    clinic_address: Mapped[str | None] = mapped_column(String(500))
    phone: Mapped[str | None] = mapped_column(String(30))
    photo_url: Mapped[str | None] = mapped_column(String(500))
    logo_url: Mapped[str | None] = mapped_column(String(500))
    patient_mix: Mapped[str | None] = mapped_column(String(255))
    reception_phone: Mapped[str | None] = mapped_column(String(30))
    reception_email: Mapped[str | None] = mapped_column(String(255))
    """The clinic reception's contact details, for the closing slide of every carousel."""

    plan_tier: Mapped[PlanTier] = mapped_column(Enum(PlanTier, name="plan_tier"), default=PlanTier.FREE)

    passcode_lock_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    two_factor_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    two_factor_secret: Mapped[str | None] = mapped_column(String(255))

    is_active: Mapped[bool] = mapped_column(Boolean, default=True)

    onboarding_completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """Set when the sign-up flow's last step is done. A new passwordless account is created
    halfway through (once the email code verifies); the web app sends it back to finish."""
    privacy_consent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """When the doctor agreed to the privacy policy on the sign-up flow's last step."""

    settings: Mapped["DoctorSettings"] = relationship(back_populates="doctor", uselist=False, cascade="all, delete-orphan")
    notification_settings: Mapped["NotificationSettings"] = relationship(
        back_populates="doctor", uselist=False, cascade="all, delete-orphan"
    )
    sessions: Mapped[list["DoctorSession"]] = relationship(back_populates="doctor", cascade="all, delete-orphan")


class DoctorSession(Base):
    """An active login session/device, surfaced on the Security settings screen."""

    __tablename__ = "doctor_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    doctor_id: Mapped[int] = mapped_column(ForeignKey("doctors.id", ondelete="CASCADE"))
    refresh_token_jti: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    device_label: Mapped[str] = mapped_column(String(255), default="Unknown device")
    client_platform: Mapped[str] = mapped_column(String(16), default="unknown", server_default="unknown")
    """'web', 'ios', 'android' or 'unknown' - decided once at login (see
    app/core/client_platform.py) and used to keep web-only features, like the Content
    Studio, off the mobile app."""
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    revoked: Mapped[bool] = mapped_column(Boolean, default=False)
    previous_refresh_jti: Mapped[str | None] = mapped_column(String(64), index=True)
    """The refresh token this session replaced last. Presented again after a short grace
    period, it means a copy of an old token is in use, and the session is revoked."""
    refresh_rotated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    doctor: Mapped["Doctor"] = relationship(back_populates="sessions")


class LoginChallenge(Base):
    """A password-verified sign-in waiting on its emailed 6-digit code (two-factor
    authentication). Only hashes are stored: the opaque challenge id the client holds is
    SHA-256 hashed, and the code is HMAC-SHA256'd with the server's OTP key, so a database
    read never reveals a usable code. Tokens are issued only once the code verifies."""

    __tablename__ = "login_challenges"

    id: Mapped[int] = mapped_column(primary_key=True)
    doctor_id: Mapped[int | None] = mapped_column(ForeignKey("doctors.id", ondelete="CASCADE"), index=True)
    """Empty for an email-code sign-in to an address with no account: a stand-in challenge
    that behaves like a real one but that no code opens (see two_factor.start_decoy)."""
    email: Mapped[str | None] = mapped_column(String(255))
    """Only on a stand-in challenge: the address it was asked for, for the resend hint."""
    challenge_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    code_hash: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    failed_attempts: Mapped[int] = mapped_column(Integer, default=0)
    sends: Mapped[int] = mapped_column(Integer, default=1)
    last_sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    """Set when the code verifies (or the challenge locks) - a challenge works only once."""
    device_label: Mapped[str | None] = mapped_column(String(255))
    client_platform: Mapped[str] = mapped_column(String(16), default="unknown")
    """Captured at the password step so the session created after verification matches it."""
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SignupChallenge(Base):
    """A registration waiting on its emailed 6-digit code. The account itself is created
    only when the code verifies; until then the sign-up form lives here (`profile`, with
    the password already hashed). Hashed like LoginChallenge, so a database read never
    reveals a usable code."""

    __tablename__ = "signup_challenges"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), index=True)
    profile: Mapped[dict] = mapped_column(JSON)
    """The RegisterRequest fields minus the password, plus `hashed_password`."""
    challenge_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    code_hash: Mapped[str] = mapped_column(String(64))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    failed_attempts: Mapped[int] = mapped_column(Integer, default=0)
    sends: Mapped[int] = mapped_column(Integer, default=1)
    last_sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    device_label: Mapped[str | None] = mapped_column(String(255))
    client_platform: Mapped[str] = mapped_column(String(16), default="unknown")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
