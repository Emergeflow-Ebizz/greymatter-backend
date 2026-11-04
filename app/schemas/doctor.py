from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, ConfigDict, EmailStr, Field, model_validator

from app.core.config import settings
from app.models.enums import PlanTier
from app.services.providers.storage.registry import get_storage_provider

_URL_PREFIXES = ("http://", "https://", "file://")


def _resolve_display_url(value: str | None) -> str | None:
    """`Doctor.photo_url`/`logo_url` store a bare storage key (e.g.
    "doctor-photos/5/<uuid>.png"), not a URL - this turns it into something a client can
    actually load from, generating a fresh presigned S3 URL on every read.

    Rows written before this change (or set directly via PATCH /users/me with an
    arbitrary external URL) may already hold a full URL - those pass through unchanged
    rather than being mistaken for a storage key."""
    if not value or value.startswith(_URL_PREFIXES):
        return value
    return get_storage_provider().get_display_url(value)


def _blank_to_none(value: object) -> object:
    """An empty optional field on a form arrives as "": treat it as not given."""
    return None if isinstance(value, str) and not value.strip() else value


ReceptionPhone = Annotated[Annotated[str, Field(min_length=6, max_length=30)] | None, BeforeValidator(_blank_to_none)]
"""The clinic reception's phone number, as written (spaces, +, dashes allowed)."""
ReceptionEmail = Annotated[Annotated[EmailStr, Field(max_length=255)] | None, BeforeValidator(_blank_to_none)]


class DoctorProfile(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    name: str
    specialization: str | None
    sub_speciality: str | None
    credential: str | None
    registration_number: str | None
    clinic_name: str | None
    clinic_address: str | None
    phone: str | None
    photo_url: str | None
    logo_url: str | None
    patient_mix: str | None
    reception_phone: str | None = None
    reception_email: str | None = None
    plan_tier: PlanTier
    beta: bool = Field(default_factory=lambda: settings.beta_mode)
    """Plans and billing are off for beta testing (every feature open, no limits)."""
    passcode_lock_enabled: bool
    two_factor_enabled: bool

    @model_validator(mode="after")
    def _resolve_image_urls(self) -> "DoctorProfile":
        self.photo_url = _resolve_display_url(self.photo_url)
        self.logo_url = _resolve_display_url(self.logo_url)
        return self


class DoctorProfileUpdate(BaseModel):
    name: str | None = None
    specialization: str | None = None
    sub_speciality: str | None = None
    credential: str | None = None
    registration_number: str | None = None
    clinic_name: str | None = None
    clinic_address: str | None = None
    phone: str | None = None
    photo_url: str | None = None
    logo_url: str | None = None
    patient_mix: str | None = None
    reception_phone: ReceptionPhone = None
    reception_email: ReceptionEmail = None


class SecuritySettingsUpdate(BaseModel):
    passcode_lock_enabled: bool | None = None
    two_factor_enabled: bool | None = None


class SessionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    device_label: str
    created_at: datetime
    last_seen_at: datetime
    revoked: bool
