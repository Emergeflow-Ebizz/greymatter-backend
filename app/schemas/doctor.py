from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, EmailStr, Field, model_validator

from app.core.config import settings
from app.models.enums import PlanTier
from app.services.providers.storage.registry import get_storage_provider

_URL_PREFIXES = ("http://", "https://", "file://")


# The only storage keys a profile can hold: what POST /users/me/photo and /logo wrote.
_PROFILE_KEY_PREFIXES = ("doctor-photos", "clinic-logos")


def owns_profile_key(doctor_id: int, key: str | None) -> bool:
    """Whether `key` is one of this doctor's own photo or logo objects."""
    if not key or key.startswith(_URL_PREFIXES) or ".." in key:
        return False
    return any(key.startswith(f"{prefix}/{doctor_id}/") for prefix in _PROFILE_KEY_PREFIXES)


def _resolve_display_url(value: str | None, doctor_id: int) -> str | None:
    """`Doctor.photo_url`/`logo_url` store a bare storage key (e.g.
    "doctor-photos/5/<uuid>.png"), not a URL - this turns it into something a client can
    actually load from, generating a fresh presigned S3 URL on every read.

    Only the doctor's own photo and logo keys are signed; anything else stored there is
    dropped, so a profile can never be used to read another doctor's files. Rows written
    before keys were used may hold a full URL - those pass through unchanged."""
    if not value:
        return None
    if value.startswith(_URL_PREFIXES):
        return value
    if not owns_profile_key(doctor_id, value):
        return None
    return get_storage_provider().get_display_url(value)


def _blank_to_none(value: object) -> object:
    """An empty optional field on a form arrives as "": treat it as not given."""
    return None if isinstance(value, str) and not value.strip() else value


ReceptionPhone = Annotated[Annotated[str, Field(min_length=6, max_length=30)] | None, BeforeValidator(_blank_to_none)]
"""The clinic reception's phone number, as written (spaces, +, dashes allowed)."""
ReceptionEmail = Annotated[Annotated[EmailStr, Field(max_length=255)] | None, BeforeValidator(_blank_to_none)]

# Text limits match the database columns (app/models/doctor.py), so a long value is a 422
# naming the field instead of a database error.
Text30 = Annotated[str, Field(max_length=30)]
Text100 = Annotated[str, Field(max_length=100)]
Text255 = Annotated[str, Field(max_length=255)]
Text500 = Annotated[str, Field(max_length=500)]


class PublicDoctorProfile(BaseModel):
    """What the public approval page needs to draw the content: the doctor's name and clinic,
    the images, and the reception contact the closing slide shows. Never the doctor's own
    phone or email, registration number or account details."""

    model_config = ConfigDict(from_attributes=True)

    name: str
    specialization: str | None
    sub_speciality: str | None
    credential: str | None
    clinic_name: str | None
    clinic_address: str | None
    photo_url: str | None
    logo_url: str | None
    reception_phone: str | None = None
    reception_email: str | None = None
    id: int = Field(exclude=True)
    """Read to check the image keys belong to this doctor; never sent to the page."""

    @model_validator(mode="after")
    def _resolve_image_urls(self) -> "PublicDoctorProfile":
        self.photo_url = _resolve_display_url(self.photo_url, self.id)
        self.logo_url = _resolve_display_url(self.logo_url, self.id)
        return self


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
    onboarding_completed_at: datetime | None = None
    """Empty while a new account still has the sign-up flow's last steps to do."""
    privacy_consent_at: datetime | None = None

    @model_validator(mode="after")
    def _resolve_image_urls(self) -> "DoctorProfile":
        self.photo_url = _resolve_display_url(self.photo_url, self.id)
        self.logo_url = _resolve_display_url(self.logo_url, self.id)
        return self


class DoctorProfileUpdate(BaseModel):
    name: Text255 | None = None
    specialization: Text255 | None = None
    sub_speciality: Text255 | None = None
    credential: Text100 | None = None
    registration_number: Text100 | None = None
    clinic_name: Text255 | None = None
    clinic_address: Text500 | None = None
    phone: Text30 | None = None
    # photo_url and logo_url are not here: only the upload routes set them, so a doctor can
    # never point their profile at another doctor's stored file.
    patient_mix: Text255 | None = None
    reception_phone: ReceptionPhone = None
    reception_email: ReceptionEmail = None


class OnboardingComplete(BaseModel):
    privacy_consent: Literal[True]
    """The privacy policy box on the last step: it must be ticked to finish."""


class SecuritySettingsUpdate(BaseModel):
    passcode_lock_enabled: bool | None = None
    two_factor_enabled: bool | None = None
    current_password: Annotated[str, Field(max_length=256)] | None = None
    """Required to turn two-factor sign-in off."""


class SessionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    device_label: str
    created_at: datetime
    last_seen_at: datetime
    revoked: bool
