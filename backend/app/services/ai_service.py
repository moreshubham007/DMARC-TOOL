"""AI for an organization: its AI settings, Inbox Fairy's own key (Inbox Fairy AI) and the
monthly allowance every answer made with it counts toward, summarizing one inbox reply, and
running an AI request a member asked for (explanations, questions).
app/ai/providers.py talks to providers.

AI is off until an owner or admin turns it on, and each feature has its own switch: they
send different data (mail content, report numbers) to an AI provider.
"""

import logging
import textwrap
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import TypeVar

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from app.ai import providers
from app.core import crypto
from app.core.config import get_settings
from app.core.rate_limit import RateLimiter, get_rate_limiter
from app.database.models import (
    AiSettings,
    AiUsage,
    InboxMessage,
    Organization,
    PlatformAiSettings,
    User,
)
from app.database.models.enums import AiMode, AiProvider, AiStatus, OrganizationStatus
from app.inbox import ai
from app.schemas.ai import AiSettingsOut, AiTestOut, PlatformAiOut
from app.services import billing_service
from app.services.audit import record_audit
from app.services.errors import (
    ConflictError,
    RateLimitedError,
    UnavailableError,
    ValidationError,
)
from app.services.org_service import OrgContext

logger = logging.getLogger(__name__)

T = TypeVar("T")
AiClientFactory = Callable[[AiProvider, str, str], providers.AiClient]
# Own keys have no quota; this only stops a mail loop from running up the organization's bill.
OWN_KEY_HOURLY_LIMIT = 2000
KEY_TESTS_PER_HOUR = 10  # every test costs the organization, and we mustn't be a key checker
# Explanations and questions, per person: the allowance is the organization's, shared.
MEMBER_HOURLY_LIMIT = 30
INSIGHTS_OFF = (
    "AI explanations and Ask AI are off. An owner or admin can turn them on under Settings → AI."
)
TEST_EMAIL = ai.email_prompt(
    sender="Priya Shah <priya@example.com>",
    subject="Re: Quick question",
    body="Thanks for the details. Could we do a 20-minute call on Tuesday afternoon to go "
    "through pricing?",
)


def _month(now: datetime) -> date:
    return now.date().replace(day=1)


def _next_month(now: datetime) -> datetime:
    first = _month(now)
    year, month = (first.year + 1, 1) if first.month == 12 else (first.year, first.month + 1)
    return datetime(year, month, 1, tzinfo=UTC)


def _row(db: Session, organization_id: uuid.UUID) -> AiSettings | None:
    return db.scalar(select(AiSettings).where(AiSettings.organization_id == organization_id))


def used_this_month(db: Session, organization_id: uuid.UUID, now: datetime) -> int:
    """AI uses made with Inbox Fairy's key this calendar month (UTC)."""
    used = db.scalar(
        select(AiUsage.summaries).where(
            AiUsage.organization_id == organization_id, AiUsage.month == _month(now)
        )
    )
    return used or 0


def get_ai_settings(db: Session, ctx: OrgContext) -> AiSettingsOut:
    now = datetime.now(UTC)
    org_id = ctx.organization.id
    row = _row(db, org_id)
    return AiSettingsOut(
        enabled=bool(row and row.enabled),
        reply_summaries=row.reply_summaries if row else True,
        insights=bool(row and row.insights),
        monthly_summary=bool(row and row.monthly_summary),
        mode=row.mode if row else AiMode.PLATFORM,
        provider=row.provider if row else None,
        model=row.model if row else None,
        has_key=bool(row and row.api_key_encrypted),
        platform_available=platform_key(db) is not None,
        used_this_month=used_this_month(db, org_id, now),
        monthly_limit=_allowance(db, org_id),
        resets_at=_next_month(now),
    )


def insights_on(db: Session, organization_id: uuid.UUID) -> bool:
    """AI explanations and questions: on only while AI is on too."""
    row = _row(db, organization_id)
    return bool(row and row.enabled and row.insights)


def _saved_key(row: AiSettings | PlatformAiSettings | None, provider: AiProvider) -> str | None:
    if row is None or row.api_key_encrypted is None or row.provider != provider:
        return None  # a key is only good for the provider it was given for
    try:
        return crypto.decrypt(row.api_key_encrypted)
    except crypto.DecryptionError:
        return None


def _check(
    who: str,  # an organization's id, or "platform"
    provider: AiProvider,
    model: str,
    api_key: str,
    make_client: AiClientFactory,
    limiter: RateLimiter,
) -> ai.ReplySummary:
    limiter.hit("ai-key-test", who, limit=KEY_TESTS_PER_HOUR, window_seconds=3600)
    assert TEST_EMAIL is not None  # noqa: S101  # a fixed, non-empty email
    try:
        return ai.summarize(make_client(provider, model, api_key), TEST_EMAIL)
    except providers.AiError as exc:
        raise ValidationError(str(exc)) from exc


def try_key(
    db: Session,
    ctx: OrgContext,
    *,
    provider: AiProvider,
    model: str,
    api_key: str | None,
    make_client: AiClientFactory = providers.client_for,
    limiter: RateLimiter | None = None,
) -> AiTestOut:
    org_id = ctx.organization.id
    return _try(_row(db, org_id), str(org_id), provider, model, api_key, make_client, limiter)


def _try(
    row: AiSettings | PlatformAiSettings | None,
    who: str,
    provider: AiProvider,
    model: str,
    api_key: str | None,
    make_client: AiClientFactory,
    limiter: RateLimiter | None,
) -> AiTestOut:
    """Summarize the sample email with this key, or the saved one."""
    key = api_key or _saved_key(row, provider)
    if not key:
        raise ValidationError("Paste your API key.")
    result = _check(who, provider, model, key, make_client, limiter or get_rate_limiter())
    return AiTestOut(summary=_shorten(result.summary), label=result.label)


def update_ai_settings(
    db: Session,
    ctx: OrgContext,
    *,
    enabled: bool,
    mode: AiMode,
    reply_summaries: bool = True,
    insights: bool = False,
    monthly_summary: bool = False,
    provider: AiProvider | None = None,
    model: str | None = None,
    api_key: str | None = None,
    make_client: AiClientFactory = providers.client_for,
    limiter: RateLimiter | None = None,
) -> AiSettingsOut:
    row = _row(db, ctx.organization.id)
    if row is None:
        row = AiSettings(organization_id=ctx.organization.id)
        db.add(row)
    if mode == AiMode.OWN:
        provider = provider or row.provider
        model = model or row.model
        if provider is None or not model:
            raise ValidationError("Choose a provider and a model.")
        key = api_key or _saved_key(row, provider)
        if not key:
            raise ValidationError("Paste your API key.")
        if api_key or (provider, model) != (row.provider, row.model):
            # Saved only once it has worked.
            who = str(ctx.organization.id)
            _check(who, provider, model, key, make_client, limiter or get_rate_limiter())
        if api_key:
            row.api_key_encrypted = crypto.encrypt(api_key)
        row.provider, row.model = provider, model
    else:
        if enabled and platform_key(db) is None:
            raise ValidationError(
                "Inbox Fairy AI isn't set up on this server. Use your own API key instead."
            )
        # The organization's own key isn't kept once it stops using it.
        row.provider = row.model = row.api_key_encrypted = None
    row.enabled, row.mode, row.updated_by_user_id = enabled, mode, ctx.user.id
    row.reply_summaries, row.insights = reply_summaries, insights
    row.monthly_summary = monthly_summary
    db.flush()
    record_audit(
        db,
        action="organization.ai_settings_updated",
        organization_id=ctx.organization.id,
        actor_user_id=ctx.user.id,
        target_type="ai_settings",
        target_id=row.id,
        details={
            "enabled": enabled,
            "reply_summaries": reply_summaries,
            "insights": insights,
            "monthly_summary": monthly_summary,
            "mode": mode.value,
            "provider": row.provider.value if row.provider else None,
            "model": row.model,
            "new_key": bool(api_key),
        },
    )
    db.flush()
    return get_ai_settings(db, ctx)


# --------------------------------------------------------------------------- Inbox Fairy AI


def _platform_row(db: Session) -> PlatformAiSettings | None:
    return db.scalar(select(PlatformAiSettings))  # one row at most


def platform_key(db: Session) -> tuple[AiProvider, str, str] | None:
    """Inbox Fairy AI's provider, model and key: as saved by a platform admin, else
    AI_PLATFORM_* from the environment. None while neither has a key."""
    row = _platform_row(db)
    if row is not None:
        key = _saved_key(row, row.provider)
        if key is None:
            logger.warning("Cannot decrypt the saved Inbox Fairy AI key: save it again")
            return None
        return row.provider, row.model, key
    config = get_settings()
    key = config.ai_platform_api_key.get_secret_value()
    return (config.ai_platform_provider, config.ai_platform_model, key) if key else None


def get_platform_ai(db: Session) -> PlatformAiOut:
    row = _platform_row(db)
    config = get_settings()
    environment_key = bool(config.ai_platform_api_key.get_secret_value())
    provider: AiProvider | None = None
    model: str | None = None
    if row is not None:
        provider, model = row.provider, row.model
    elif environment_key:
        provider, model = config.ai_platform_provider, config.ai_platform_model
    return PlatformAiOut(
        saved=row is not None,
        environment_key=environment_key,
        provider=provider,
        model=model,
        updated_at=row.updated_at if row is not None else None,
    )


def try_platform_key(
    db: Session,
    *,
    provider: AiProvider,
    model: str,
    api_key: str | None,
    make_client: AiClientFactory = providers.client_for,
    limiter: RateLimiter | None = None,
) -> AiTestOut:
    return _try(_platform_row(db), "platform", provider, model, api_key, make_client, limiter)


def update_platform_ai(
    db: Session,
    *,
    provider: AiProvider,
    model: str,
    api_key: str | None,
    actor: User,
    make_client: AiClientFactory = providers.client_for,
    limiter: RateLimiter | None = None,
) -> PlatformAiOut:
    """Save Inbox Fairy AI's provider, model and key; without a new key the saved one stays."""
    row = _platform_row(db)
    key = api_key or _saved_key(row, provider)
    if not key:
        raise ValidationError("Paste your API key.")
    if row is None or api_key or (provider, model) != (row.provider, row.model):
        # Saved only once it has worked: every organization on Inbox Fairy AI uses it.
        _check("platform", provider, model, key, make_client, limiter or get_rate_limiter())
    if row is None:
        row = PlatformAiSettings()
        db.add(row)
    if api_key:
        row.api_key_encrypted = crypto.encrypt(api_key)
    row.provider, row.model, row.updated_by_user_id = provider, model, actor.id
    db.flush()
    record_audit(
        db,
        action="platform.ai_settings_updated",
        organization_id=None,
        actor_user_id=actor.id,
        target_type="platform_ai_settings",
        details={"provider": provider.value, "model": model, "new_key": bool(api_key)},
    )
    return get_platform_ai(db)


def remove_platform_ai(db: Session, *, actor: User) -> PlatformAiOut:
    """Back to AI_PLATFORM_* from the environment, or no Inbox Fairy AI without a key there."""
    row = _platform_row(db)
    if row is not None:
        db.delete(row)
        db.flush()
        record_audit(
            db,
            action="platform.ai_settings_removed",
            organization_id=None,
            actor_user_id=actor.id,
            target_type="platform_ai_settings",
            details={"provider": row.provider.value, "model": row.model},
        )
    return get_platform_ai(db)


# --------------------------------------------------------------------------- summaries


def queue_summaries(message_ids: list[uuid.UUID]) -> None:
    from app.workers.celery_app import MAILSYNC_QUEUE, SUMMARIZE_TASK_NAME, celery_app

    for message_id in message_ids:
        try:
            celery_app.send_task(SUMMARIZE_TASK_NAME, args=[str(message_id)], queue=MAILSYNC_QUEUE)
        except Exception:  # the reply is saved; it just won't get a summary
            logger.warning("Could not queue a reply summary", exc_info=True)


def _shorten(summary: str) -> str:
    return textwrap.shorten(summary, 300, placeholder="…")


def _finish(db: Session, message_id: uuid.UUID, status: AiStatus, **values: object) -> None:
    """Only a message still waiting; one deleted meanwhile is simply gone."""
    db.execute(
        update(InboxMessage)
        .where(InboxMessage.id == message_id, InboxMessage.ai_status == AiStatus.PENDING)
        .values(ai_status=status, **values)
    )
    db.commit()


def _claim(db: Session, organization_id: uuid.UUID, month: date, limit: int | None) -> bool:
    """Count one platform summary, atomically; False once the month's limit is reached."""
    counted = db.execute(
        insert(AiUsage)
        .values(organization_id=organization_id, month=month, summaries=1)
        .on_conflict_do_update(
            index_elements=["organization_id", "month"],
            set_={"summaries": AiUsage.summaries + 1},
            where=AiUsage.summaries < limit if limit is not None else None,
        )
        .returning(AiUsage.summaries)
    ).first()
    db.commit()  # not held during the AI call, which may take seconds
    return counted is not None


def _refund(db: Session, organization_id: uuid.UUID, month: date) -> None:
    db.execute(
        update(AiUsage)
        .where(
            AiUsage.organization_id == organization_id,
            AiUsage.month == month,
            AiUsage.summaries > 0,
        )
        .values(summaries=AiUsage.summaries - 1)
    )
    db.commit()


@dataclass(frozen=True)
class OrgKey:
    provider: AiProvider
    model: str
    key: str
    platform: bool  # Inbox Fairy's key: each answer counts toward the plan's allowance


def _org_key(db: Session, settings: AiSettings, limiter: RateLimiter) -> OrgKey | None:
    """The provider, model and key the organization's AI uses: None when Inbox Fairy AI
    isn't set up, or the own key can't be decrypted. Own keys count toward an hourly
    safety limit (RateLimitedError)."""
    if settings.mode == AiMode.PLATFORM:
        platform = platform_key(db)
        return OrgKey(*platform, platform=True) if platform else None
    encrypted = settings.api_key_encrypted
    # ck_ai_settings_own_key_complete guarantees all three in own mode.
    assert settings.provider and settings.model and encrypted  # noqa: S101
    limiter.hit(
        "ai-own-key", str(settings.organization_id), limit=OWN_KEY_HOURLY_LIMIT, window_seconds=3600
    )
    try:
        key = crypto.decrypt(encrypted)
    except crypto.DecryptionError:
        return None
    return OrgKey(settings.provider, settings.model, key, platform=False)


def _allowance(db: Session, organization_id: uuid.UUID) -> int | None:
    return billing_service.limits_for(db, organization_id).max_ai_summaries_per_month


def run_for_member(
    db: Session,
    ctx: OrgContext,
    call: Callable[[providers.AiClient], T],
    *,
    make_client: AiClientFactory = providers.client_for,
    limiter: RateLimiter | None = None,
    now: datetime | None = None,
) -> tuple[T, AiProvider, str]:
    """Run one AI request a member asked for (an explanation, a question) on the
    organization's AI, once the feature is on and within the member's hourly limit."""
    settings = _row(db, ctx.organization.id)
    if settings is None or not (settings.enabled and settings.insights):
        raise ConflictError(INSIGHTS_OFF)
    limiter = limiter or get_rate_limiter()
    try:
        limiter.hit("ai-insight", str(ctx.user.id), limit=MEMBER_HOURLY_LIMIT, window_seconds=3600)
    except RateLimitedError as exc:
        raise RateLimitedError(
            f"You can ask AI {MEMBER_HOURLY_LIMIT} times an hour. Try again later."
        ) from exc
    return run_for_organization(
        db, settings, call, make_client=make_client, limiter=limiter, now=now
    )


def run_for_organization(
    db: Session,
    settings: AiSettings,
    call: Callable[[providers.AiClient], T],
    *,
    make_client: AiClientFactory = providers.client_for,
    limiter: RateLimiter | None = None,
    now: datetime | None = None,
) -> tuple[T, AiProvider, str]:
    """Run one AI request on the organization's AI: the answer, and the provider and model
    that gave it. With Inbox Fairy's key it counts toward the month's allowance, refunded
    when the provider is busy (UnavailableError)."""
    org_id = settings.organization_id
    org_key = _org_key(db, settings, limiter or get_rate_limiter())
    if org_key is None:
        raise ConflictError(
            "Inbox Fairy AI isn't available on this server right now."
            if settings.mode == AiMode.PLATFORM
            else "Your organization's API key can't be read. An owner or admin can save it "
            "again under Settings → AI."
        )
    now = now or datetime.now(UTC)
    month = _month(now)
    if org_key.platform and not _claim(db, org_id, month, _allowance(db, org_id)):
        resets = _next_month(now)
        raise RateLimitedError(
            f"This month's AI uses are used up. They reset on {resets.day} {resets:%B}."
        )
    try:
        answer = call(make_client(org_key.provider, org_key.model, org_key.key))
    except providers.AiUnavailableError as exc:
        if org_key.platform:
            _refund(db, org_id, month)
        raise UnavailableError("The AI provider is busy. Try again in a minute.") from exc
    except providers.AiError as exc:
        raise ValidationError(str(exc)) from exc
    return answer, org_key.provider, org_key.model


def summarize_message(
    sessions: sessionmaker[Session],
    message_id: uuid.UUID,
    *,
    make_client: AiClientFactory = providers.client_for,
    limiter: RateLimiter | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> None:
    """Summarize one waiting reply. Raises AiUnavailableError or RateLimitedError when it
    should be tried again later; anything else ends as done, skipped, over_quota or failed."""
    with sessions() as db:
        row = db.execute(
            select(InboxMessage, Organization.status)
            .join(Organization, Organization.id == InboxMessage.organization_id)
            .where(InboxMessage.id == message_id, InboxMessage.ai_status == AiStatus.PENDING)
        ).first()
        if row is None:
            return  # removed, or already done
        message, org_status = row
        org_id = message.organization_id
        settings = _row(db, org_id)
        sender = (
            f"{message.from_name} <{message.from_address}>"
            if message.from_name
            else message.from_address or ""
        )
        email = ai.email_prompt(
            sender=sender, subject=message.subject or "", body=message.body_text or ""
        )
        if (
            email is None
            or settings is None
            or not (settings.enabled and settings.reply_summaries)
            or org_status != OrganizationStatus.ACTIVE
        ):
            _finish(db, message_id, AiStatus.SKIPPED)
            return

        month = _month(now())
        org_key = _org_key(db, settings, limiter or get_rate_limiter())
        if org_key is None:  # Inbox Fairy AI was taken down, or the own key can't be read
            failed = settings.mode == AiMode.OWN
            _finish(db, message_id, AiStatus.FAILED if failed else AiStatus.SKIPPED)
            return
        if org_key.platform and not _claim(db, org_id, month, _allowance(db, org_id)):
            _finish(db, message_id, AiStatus.OVER_QUOTA)
            return

        try:
            result = ai.summarize(make_client(org_key.provider, org_key.model, org_key.key), email)
        except providers.AiUnavailableError:
            if org_key.platform:
                _refund(db, org_id, month)
            raise
        except providers.AiError as exc:
            logger.info(
                "Reply summary failed: %s",
                type(exc).__name__,
                extra={"message_id": str(message_id)},
            )
            _finish(db, message_id, AiStatus.FAILED)
            return
        _finish(
            db,
            message_id,
            AiStatus.DONE,
            ai_summary=_shorten(result.summary),
            ai_label=result.label,
            ai_summarized_at=now(),
        )


def give_up(sessions: sessionmaker[Session], message_id: uuid.UUID) -> None:
    """After the last retry."""
    with sessions() as db:
        _finish(db, message_id, AiStatus.FAILED)
