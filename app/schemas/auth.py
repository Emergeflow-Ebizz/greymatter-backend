from typing import Literal

from pydantic import BaseModel, EmailStr

from app.schemas.doctor import DoctorProfile, ReceptionEmail, ReceptionPhone
from app.schemas.settings import BrandColors


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str
    name: str
    specialization: str | None = None
    sub_speciality: str | None = None
    clinic_name: str | None = None
    phone: str | None = None
    clinic_address: str | None = None
    credential: str | None = None
    reception_phone: ReceptionPhone = None
    reception_email: ReceptionEmail = None
    """The clinic reception's contact details, shown on every carousel's closing slide."""
    brand: BrandColors | None = None
    """Optional brand colours and gradient from the sign-up colour panel; saved into the new
    account's Brand preferences."""
    device_label: str | None = None
    client_platform: Literal["web", "ios", "android"] | None = None
    """Optional - inferred from device_label / User-Agent when omitted (app/core/client_platform.py)."""


class LoginRequest(BaseModel):
    email: EmailStr
    password: str
    device_label: str | None = None
    client_platform: Literal["web", "ios", "android"] | None = None


class RefreshRequest(BaseModel):
    refresh_token: str


class LoginCodeVerifyRequest(BaseModel):
    challenge_id: str
    code: str


class LoginCodeResendRequest(BaseModel):
    challenge_id: str


class SignupChallengeOut(BaseModel):
    """Body of POST /auth/register (202) and of a resend: the account doesn't exist yet,
    it is created by /auth/register/verify with the emailed code."""

    challenge_id: str
    email_hint: str
    expires_in: int
    resend_after: int


class LoginChallengeOut(BaseModel):
    """Body of the 401 a 2FA login returns (alongside detail/code), and of a resend."""

    challenge_id: str
    email_hint: str
    expires_in: int
    resend_after: int


class LogoutRequest(BaseModel):
    refresh_token: str | None = None
    """Only needed for access tokens issued before they carried a session id ("sid") -
    newer clients can send an empty body and the session is taken from the access token."""


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    doctor: DoctorProfile
    """Never includes the password - only the same fields GET /users/me returns."""
