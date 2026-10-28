from datetime import datetime

from pydantic import BaseModel, ConfigDict, model_validator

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
    plan_tier: PlanTier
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
