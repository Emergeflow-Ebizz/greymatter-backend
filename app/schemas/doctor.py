from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.models.enums import PlanTier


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
