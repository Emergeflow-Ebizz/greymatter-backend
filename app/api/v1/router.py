from fastapi import APIRouter

from app.api.v1.endpoints import (
    approvals,
    auth,
    internal,
    notifications,
    places,
    plans,
    projects,
    settings,
    studio,
    templates,
    trending,
    users,
    weekly_plan,
)

api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(users.router)
api_router.include_router(plans.router)
api_router.include_router(weekly_plan.router)
api_router.include_router(projects.router)
api_router.include_router(templates.router)
api_router.include_router(trending.router)
api_router.include_router(notifications.router)
api_router.include_router(settings.router)
api_router.include_router(studio.router)
api_router.include_router(approvals.router)
api_router.include_router(internal.router)
api_router.include_router(places.router)
