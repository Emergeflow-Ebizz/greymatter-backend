from fastapi import APIRouter, HTTPException, status
from sqlalchemy import func, select, update

from app.core.deps import CurrentDoctor, DbSession
from app.models.notification import Notification, NotificationSettings
from app.schemas.notification import NotificationOut, NotificationSettingsOut, NotificationSettingsUpdate, UnreadCountOut

router = APIRouter(prefix="/notifications", tags=["notifications"])


@router.get("", response_model=list[NotificationOut])
async def list_notifications(doctor: CurrentDoctor, db: DbSession) -> list[NotificationOut]:
    result = await db.execute(
        select(Notification).where(Notification.doctor_id == doctor.id).order_by(Notification.created_at.desc())
    )
    return [NotificationOut.model_validate(n) for n in result.scalars().all()]


@router.get("/unread-count", response_model=UnreadCountOut)
async def unread_count(doctor: CurrentDoctor, db: DbSession) -> UnreadCountOut:
    """Cheap badge count for the bell icon, so clients don't fetch the whole list per screen."""
    count = await db.scalar(
        select(func.count()).select_from(Notification).where(Notification.doctor_id == doctor.id, Notification.read.is_(False))
    )
    return UnreadCountOut(unread=count or 0)


@router.post("/read-all", response_model=list[NotificationOut])
async def mark_all_read(doctor: CurrentDoctor, db: DbSession) -> list[NotificationOut]:
    await db.execute(
        update(Notification)
        .where(Notification.doctor_id == doctor.id, Notification.read.is_(False))
        .values(read=True)
        .execution_options(synchronize_session="fetch")
    )
    await db.commit()
    return await list_notifications(doctor, db)


@router.post("/{notification_id}/read", response_model=NotificationOut)
async def mark_read(notification_id: int, doctor: CurrentDoctor, db: DbSession) -> NotificationOut:
    result = await db.execute(
        select(Notification).where(Notification.id == notification_id, Notification.doctor_id == doctor.id)
    )
    notification = result.scalar_one_or_none()
    if notification is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Notification not found")
    notification.read = True
    await db.commit()
    await db.refresh(notification)
    return NotificationOut.model_validate(notification)


@router.get("/settings", response_model=NotificationSettingsOut)
async def get_notification_settings(doctor: CurrentDoctor, db: DbSession) -> NotificationSettingsOut:
    result = await db.execute(select(NotificationSettings).where(NotificationSettings.doctor_id == doctor.id))
    settings_row = result.scalar_one()
    return NotificationSettingsOut.model_validate(settings_row)


@router.patch("/settings", response_model=NotificationSettingsOut)
async def update_notification_settings(
    body: NotificationSettingsUpdate, doctor: CurrentDoctor, db: DbSession
) -> NotificationSettingsOut:
    result = await db.execute(select(NotificationSettings).where(NotificationSettings.doctor_id == doctor.id))
    settings_row = result.scalar_one()
    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(settings_row, field, value)
    await db.commit()
    await db.refresh(settings_row)
    return NotificationSettingsOut.model_validate(settings_row)
