from pydantic import BaseModel, ConfigDict


class DoctorSettingsOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    preferred_languages: list[str]
    default_content_type: str
    default_tone: str
    always_append_citations: bool
    disclaimer_text: str
    brand_preferences: dict
    app_preferences: dict


class DoctorSettingsUpdate(BaseModel):
    preferred_languages: list[str] | None = None
    default_content_type: str | None = None
    default_tone: str | None = None
    always_append_citations: bool | None = None
    disclaimer_text: str | None = None
    brand_preferences: dict | None = None
    app_preferences: dict | None = None
