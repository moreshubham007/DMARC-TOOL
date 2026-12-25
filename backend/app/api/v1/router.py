from fastapi import APIRouter

from app.api.v1 import (
    ai,
    analytics,
    announcements,
    auth,
    billing,
    domains,
    health,
    inbox,
    metrics,
    organizations,
    platform,
    support,
)

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
api_router.include_router(metrics.router)
api_router.include_router(auth.router)
api_router.include_router(organizations.router)
api_router.include_router(domains.router)
api_router.include_router(analytics.router)
api_router.include_router(platform.router)
api_router.include_router(billing.router)
api_router.include_router(announcements.router)
api_router.include_router(support.router)
api_router.include_router(inbox.router)
api_router.include_router(ai.router)
