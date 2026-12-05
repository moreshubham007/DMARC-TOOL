"""Updates ("announcements" in the code).

- `/platform/announcements/...`: a platform admin posts, edits and deletes updates and
  sees who acknowledged each. Needs PlatformAdmin, like the rest of /platform.
- `/announcements/...`: any verified user lists the updates meant for them and
  acknowledges them. Not scoped to an organization: an update goes to users, not tenants.
"""

import uuid
from datetime import datetime

from fastapi import APIRouter, Response, status

from app.api.deps import DbSession, PlatformAdmin, VerifiedAuth
from app.database.models import Announcement
from app.schemas.announcements import (
    AnnouncementOut,
    AudienceMemberOut,
    CreateAnnouncementRequest,
    PlatformAnnouncementOut,
    UpdateAnnouncementRequest,
)
from app.services import announcement_service as announcements

router = APIRouter(tags=["announcements"])


def _out(announcement: Announcement, acknowledged_at: datetime | None) -> AnnouncementOut:
    return AnnouncementOut(
        id=announcement.id,
        title=announcement.title,
        body=announcement.body,
        kind=announcement.kind,
        created_at=announcement.created_at,
        acknowledged_at=acknowledged_at,
    )


def _platform_out(row: tuple[Announcement, int, int]) -> PlatformAnnouncementOut:
    a, acknowledged, audience = row
    return PlatformAnnouncementOut(
        id=a.id,
        title=a.title,
        body=a.body,
        kind=a.kind,
        created_at=a.created_at,
        acknowledged_count=acknowledged,
        audience_count=audience,
    )


# --------------------------------------------------------------------------- users


@router.get("/announcements", response_model=list[AnnouncementOut])
def list_my_announcements(auth: VerifiedAuth, db: DbSession) -> list[AnnouncementOut]:
    return [_out(a, at) for a, at in announcements.list_for_user(db, auth.user)]


@router.post("/announcements/{announcement_id}/acknowledge", response_model=AnnouncementOut)
def acknowledge(announcement_id: uuid.UUID, auth: VerifiedAuth, db: DbSession) -> AnnouncementOut:
    announcement, acknowledged_at = announcements.acknowledge(db, announcement_id, auth.user)
    db.commit()
    return _out(announcement, acknowledged_at)


# --------------------------------------------------------------------------- platform admin


@router.get("/platform/announcements", response_model=list[PlatformAnnouncementOut])
def list_announcements(admin: PlatformAdmin, db: DbSession) -> list[PlatformAnnouncementOut]:
    return [_platform_out(row) for row in announcements.list_with_counts(db)]


@router.post(
    "/platform/announcements",
    status_code=status.HTTP_201_CREATED,
    response_model=PlatformAnnouncementOut,
)
def create_announcement(
    body: CreateAnnouncementRequest, admin: PlatformAdmin, db: DbSession
) -> PlatformAnnouncementOut:
    announcement = announcements.create(db, actor=admin, **body.model_dump())
    db.commit()
    [row] = announcements.list_with_counts(db, announcement.id)
    return _platform_out(row)


@router.patch("/platform/announcements/{announcement_id}", response_model=PlatformAnnouncementOut)
def update_announcement(
    announcement_id: uuid.UUID,
    body: UpdateAnnouncementRequest,
    admin: PlatformAdmin,
    db: DbSession,
) -> PlatformAnnouncementOut:
    announcements.update(db, announcement_id, actor=admin, **body.model_dump(exclude_unset=True))
    db.commit()
    [row] = announcements.list_with_counts(db, announcement_id)
    return _platform_out(row)


@router.delete("/platform/announcements/{announcement_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_announcement(
    announcement_id: uuid.UUID, admin: PlatformAdmin, db: DbSession
) -> Response:
    announcements.delete(db, announcement_id, actor=admin)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/platform/announcements/{announcement_id}/audience",
    response_model=list[AudienceMemberOut],
)
def announcement_audience(
    announcement_id: uuid.UUID, admin: PlatformAdmin, db: DbSession
) -> list[AudienceMemberOut]:
    return [
        AudienceMemberOut(email=u.email, full_name=u.full_name, acknowledged_at=at)
        for u, at in announcements.audience(db, announcement_id)
    ]
