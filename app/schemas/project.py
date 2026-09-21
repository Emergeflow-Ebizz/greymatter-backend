from datetime import datetime

from pydantic import BaseModel, ConfigDict

from app.models.enums import AssetKey, AssetStatus, ContentType, Language, ProjectStatus


class ProjectCreate(BaseModel):
    name: str
    topic: str
    content_type: ContentType
    language: Language = Language.ENGLISH
    audience: str = "Patients (general)"
    tone: str = "Educational"
    template_id: int | None = None
    weekly_plan_day_id: int | None = None


class AssetOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    key: AssetKey
    status: AssetStatus
    content: dict | None
    file_url: str | None


class ProjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    topic: str
    content_type: ContentType
    language: Language
    audience: str
    tone: str
    status: ProjectStatus
    strategy_text: str | None
    strategy_approved: bool
    reviewed: bool
    created_at: datetime
    updated_at: datetime
    assets: list[AssetOut] = []


class ProjectListOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    topic: str
    content_type: ContentType
    language: Language
    status: ProjectStatus
    updated_at: datetime


class MarkReviewedRequest(BaseModel):
    reviewed: bool = True


class ExportRequest(BaseModel):
    destinations: list[str]
    """Values from ExportDestination: 'instagram', 'facebook', 'device'."""
