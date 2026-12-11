from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, BeforeValidator, EmailStr, Field

from app.core.security import check_new_password
from app.schemas.doctor import DoctorProfile, ReceptionEmail, ReceptionPhone, Text30, Text100, Text255, Text500
from app.schemas.settings import BrandColors


def _lower(value: object) -> object:
    return value.strip().lower() if isinstance(value, str) else value


Email = Annotated[EmailStr, BeforeValidator(_lower), Field(max_length=255)]
"""Emails are compared without case: Alice@x.com and alice@x.com are one account."""
NewPassword = Annotated[str, AfterValidator(check_new_password)]
"""8 to 128 characters (at most 72 bytes) with a letter and a number, not a common one."""
Password = Annotated[str, Field(max_length=256)]
"""A password being checked, not chosen: no rules, just a sane length."""


class RegisterRequest(BaseModel):
    email: Email
    password: NewPassword | None = None
    """Optional: without one the account signs in with emailed codes (POST /auth/login/code),
    and can set a password later through "Forgot password"."""
    name: Text255
    specialization: Text255 | None = None
    sub_speciality: Text255 | None = None
    clinic_name: Text255 | None = None
    phone: Text30 | None = None
    clinic_address: Text500 | None = None
    credential: Text100 | None = None
    reception_phone: ReceptionPhone = None
    reception_email: ReceptionEmail = None
    """The clinic reception's contact details, shown on every carousel's closing slide."""
    brand: BrandColors | None = None
    """Optional brand colours and gradient from the sign-up colour panel; saved into the new
    account's Brand preferences."""
    device_label: Text255 | None = None
    client_platform: Literal["web", "ios", "android"] | None = None
    """Optional - inferred from device_label / User-Agent when omitted (app/core/client_platform.py)."""


class LoginRequest(BaseModel):
    email: Email
    password: Password
    device_label: Text255 | None = None
    client_platform: Literal["web", "ios", "android"] | None = None


class LoginCodeRequest(BaseModel):
    """Passwordless sign-in: email a 6-digit code to this address."""

    email: Email
    device_label: Text255 | None = None
    client_platform: Literal["web", "ios", "android"] | None = None


class RefreshRequest(BaseModel):
    refresh_token: str | None = None
    """The mobile app sends it here. The web app leaves it out: its refresh token is the
    HttpOnly cookie, sent with the X-CSRF-Protection header."""


class PasswordChangeRequest(BaseModel):
    current_password: Password
    new_password: NewPassword


class PasswordResetRequest(BaseModel):
    email: Email


class PasswordResetConfirm(BaseModel):
    token: Annotated[str, Field(max_length=2048)]
    new_password: NewPassword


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
    refresh_token: str | None
    """None for the web app, whose refresh token is set as an HttpOnly cookie instead."""
    token_type: str = "bearer"
    doctor: DoctorProfile
    """Never includes the password - only the same fields GET /users/me returns."""
