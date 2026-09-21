from pydantic import BaseModel, EmailStr


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str
    name: str
    specialization: str | None = None
    clinic_name: str | None = None
    phone: str | None = None
    clinic_address: str | None = None
    credential: str | None = None


class LoginRequest(BaseModel):
    email: EmailStr
    password: str
    device_label: str | None = None


class RefreshRequest(BaseModel):
    refresh_token: str


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
