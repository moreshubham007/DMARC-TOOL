"""Updates a platform admin posts to users, and their acknowledgements.

An update's audience is every active, verified user whose account existed when it was
posted (see app/database/models/announcement.py). The same rule decides what a user sees
and what the admin's "acknowledged by N of M" counts, so the two always agree.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import ColumnElement, and_, exists, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.database.models import Announcement, AnnouncementAcknowledgement, User
from app.database.models.enums import AnnouncementKind
from app.services.audit import record_audit
from app.services.errors import NotFoundError, ValidationError

Ack = AnnouncementAcknowledgement


def _audience(posted_at: Any) -> ColumnElement[bool]:
    """Users an update posted at `posted_at` (a datetime or a column) is for."""
    return and_(
        User.is_active.is_(True),
        User.email_verified_at.is_not(None),
        User.created_at <= posted_at,
    )


def _text(value: str, what: str) -> str:
    value = value.strip()
    if not value:
        raise ValidationError(f"The update needs a {what}.")
    return value


# --------------------------------------------------------------------------- platform admin


def list_with_counts(
    db: Session, announcement_id: uuid.UUID | None = None
) -> list[tuple[Announcement, int, int]]:
    """(update, acknowledged, audience) for every update, newest first, or just one."""
    acknowledged = (
        select(func.count())
        .select_from(Ack)
        .join(User, User.id == Ack.user_id)
        .where(Ack.announcement_id == Announcement.id, _audience(Announcement.created_at))
        .scalar_subquery()
    )
    audience = (
        select(func.count())
        .select_from(User)
        .where(_audience(Announcement.created_at))
        .scalar_subquery()
    )
    query = select(Announcement, acknowledged, audience).order_by(Announcement.created_at.desc())
    if announcement_id is not None:
        query = query.where(Announcement.id == announcement_id)
    # shortcut: not paginated; fine for the few updates an operator posts, page it past ~500.
    return [(a, n, total) for a, n, total in db.execute(query).all()]


def get(db: Session, announcement_id: uuid.UUID) -> Announcement:
    announcement = db.get(Announcement, announcement_id)
    if announcement is None:
        raise NotFoundError("Update not found.")
    return announcement


def create(
    db: Session, *, title: str, body: str, kind: AnnouncementKind, actor: User
) -> Announcement:
    announcement = Announcement(title=_text(title, "title"), body=_text(body, "message"), kind=kind)
    db.add(announcement)
    db.flush()
    record_audit(
        db,
        action="platform.announcement_created",
        organization_id=None,
        actor_user_id=actor.id,
        target_type="announcement",
        target_id=announcement.id,
        details={"title": announcement.title, "kind": kind.value},
    )
    return announcement


def update(
    db: Session,
    announcement_id: uuid.UUID,
    *,
    actor: User,
    title: str | None = None,
    body: str | None = None,
    kind: AnnouncementKind | None = None,
) -> Announcement:
    """Edits keep the acknowledgements: post a new update for news users must see again."""
    announcement = get(db, announcement_id)
    if title is not None:
        announcement.title = _text(title, "title")
    if body is not None:
        announcement.body = _text(body, "message")
    if kind is not None:
        announcement.kind = kind
    db.flush()
    record_audit(
        db,
        action="platform.announcement_updated",
        organization_id=None,
        actor_user_id=actor.id,
        target_type="announcement",
        target_id=announcement.id,
        details={"title": announcement.title},
    )
    return announcement


def delete(db: Session, announcement_id: uuid.UUID, *, actor: User) -> None:
    announcement = get(db, announcement_id)
    record_audit(
        db,
        action="platform.announcement_deleted",
        organization_id=None,
        actor_user_id=actor.id,
        target_type="announcement",
        target_id=announcement.id,
        details={"title": announcement.title},
    )
    db.delete(announcement)  # acknowledgements cascade in the database
    db.flush()


def audience(db: Session, announcement_id: uuid.UUID) -> list[tuple[User, datetime | None]]:
    """Everyone the update is for, with when they acknowledged it (None: not yet)."""
    announcement = get(db, announcement_id)
    rows = db.execute(
        select(User, Ack.created_at)
        .outerjoin(Ack, and_(Ack.user_id == User.id, Ack.announcement_id == announcement.id))
        .where(_audience(announcement.created_at))
        .order_by(User.email)
    ).all()
    # shortcut: lists the whole audience at once; page it once there are thousands of users.
    return [(user, acknowledged_at) for user, acknowledged_at in rows]


# --------------------------------------------------------------------------- users


def list_for_user(db: Session, user: User) -> list[tuple[Announcement, datetime | None]]:
    """The updates `user` gets, newest first, with when they acknowledged each."""
    rows = db.execute(
        select(Announcement, Ack.created_at)
        .outerjoin(Ack, and_(Ack.announcement_id == Announcement.id, Ack.user_id == user.id))
        .where(Announcement.created_at >= user.created_at)
        .order_by(Announcement.created_at.desc())
    ).all()
    return [(announcement, acknowledged_at) for announcement, acknowledged_at in rows]


def count_unacknowledged(db: Session, user: User) -> int:
    acknowledged = exists().where(Ack.announcement_id == Announcement.id, Ack.user_id == user.id)
    return (
        db.scalar(
            select(func.count())
            .select_from(Announcement)
            .where(Announcement.created_at >= user.created_at, ~acknowledged)
        )
        or 0
    )


def acknowledge(
    db: Session, announcement_id: uuid.UUID, user: User
) -> tuple[Announcement, datetime]:
    """Idempotent: acknowledging twice keeps the first time."""
    announcement = db.get(Announcement, announcement_id)
    if announcement is None or announcement.created_at < user.created_at:
        raise NotFoundError("Update not found.")  # posted before they joined: not theirs
    db.execute(
        pg_insert(Ack)
        .values(id=uuid.uuid4(), announcement_id=announcement.id, user_id=user.id)
        .on_conflict_do_nothing(index_elements=["announcement_id", "user_id"])
    )
    acknowledged_at = db.execute(
        select(Ack.created_at).where(Ack.announcement_id == announcement.id, Ack.user_id == user.id)
    ).scalar_one()
    return announcement, acknowledged_at
