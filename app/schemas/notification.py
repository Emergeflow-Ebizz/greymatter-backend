from datetime import datetime, time

from pydantic import BaseModel, ConfigDict


class NotificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    text: str
    action_label: str | None
    go_target: str | None
    project_id: int | None = None
    read: bool
    created_at: datetime


class NotificationSettingsOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    push_enabled: bool
    email_enabled: bool
    in_app_enabled: bool
    email_digest_time: time | None
    notify_content_ready: bool
    notify_approval_requests: bool
    notify_usage_warnings: bool
    notify_weekly_plan_digest: bool


class NotificationSettingsUpdate(BaseModel):
    push_enabled: bool | None = None
    email_enabled: bool | None = None
    in_app_enabled: bool | None = None
    email_digest_time: time | None = None
    notify_content_ready: bool | None = None
    notify_approval_requests: bool | None = None
    notify_usage_warnings: bool | None = None
    notify_weekly_plan_digest: bool | None = None


class UnreadCountOut(BaseModel):
    unread: int
