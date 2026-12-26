"""Operator-only commands. Run from the server/container, never exposed over HTTP.

Granting platform admin access is deliberately **not** reachable from any API endpoint:
there is no request an attacker (or a bug) could send to create or escalate to a
platform admin. Only someone with a shell on the deployment - i.e. you - can do it.

Usage (from backend/, with the venv active):
    python -m app.cli grant-platform-admin owner@example.com
    python -m app.cli revoke-platform-admin owner@example.com
    python -m app.cli list-platform-admins
    python -m app.cli failed-jobs [--error-code CODE]
    python -m app.cli retry-jobs (--error-code CODE | JOB_ID ...)
    python -m app.cli rotate-mailbox-keys
"""

import argparse
import sys
import uuid

from sqlalchemy import select

from app.core import crypto
from app.database.models import (
    AiSettings,
    InboxAccount,
    PlatformAiSettings,
    PlatformGoogleSettings,
    User,
)
from app.database.session import get_sessionmaker, session_scope
from app.services.audit import record_audit
from app.services.email_address import normalize_email
from app.workers.jobs import (
    CeleryDispatcher,
    dispatch_jobs,
    failed_job_counts,
    failed_jobs,
    retry_failed_jobs,
)


def grant_platform_admin(email: str) -> int:
    with session_scope() as db:
        normalized = normalize_email(email)
        user = db.scalar(select(User).where(User.email == normalized))
        if user is None:
            print(f"No account found for {normalized}.", file=sys.stderr)
            return 1
        if user.is_platform_admin:
            print(f"{normalized} is already a platform admin.")
            return 0
        user.is_platform_admin = True
        record_audit(
            db,
            action="platform.admin_granted",
            organization_id=None,
            actor_user_id=None,  # operator action via shell access, not an API session
            target_type="user",
            target_id=user.id,
            details={"email": normalized},
        )
    print(f"Granted platform admin access to {normalized}.")
    return 0


def revoke_platform_admin(email: str) -> int:
    with session_scope() as db:
        normalized = normalize_email(email)
        user = db.scalar(select(User).where(User.email == normalized))
        if user is None:
            print(f"No account found for {normalized}.", file=sys.stderr)
            return 1
        if not user.is_platform_admin:
            print(f"{normalized} is not a platform admin.")
            return 0
        user.is_platform_admin = False
        record_audit(
            db,
            action="platform.admin_revoked",
            organization_id=None,
            actor_user_id=None,
            target_type="user",
            target_id=user.id,
            details={"email": normalized},
        )
    print(f"Revoked platform admin access from {normalized}.")
    return 0


def list_platform_admins() -> int:
    with session_scope() as db:
        emails = list(
            db.scalars(select(User.email).where(User.is_platform_admin).order_by(User.email))
        )
    if not emails:
        print("No platform admins yet.")
    for email in emails:
        print(email)
    return 0


def show_failed_jobs(error_code: str | None) -> int:
    with session_scope() as db:
        counts = failed_job_counts(db)
        rows = failed_jobs(db, error_code=error_code)
    if not counts:
        print("No failed jobs.")
        return 0
    print("Failed jobs by error code:")
    for code, count in counts:
        print(f"  {code or '-'}: {count}")
    print()
    print("Most recent:" if error_code is None else f"Most recent with {error_code}:")
    for row in rows:
        finished = row.finished_at.strftime("%Y-%m-%d %H:%M") if row.finished_at else "-"
        file_note = "" if row.has_file else "  (raw file deleted; can't retry)"
        print(f"  {row.id}  {finished}  {row.slug}  {row.filename or '-'}  {row.error_code}")
        if row.last_error:
            print(f"      {row.last_error[:200]}{file_note}")
        elif file_note:
            print(f"     {file_note}")
    return 0


def retry_jobs(job_ids: list[uuid.UUID], error_code: str | None) -> int:
    with session_scope() as db:
        requeued, without_file = retry_failed_jobs(db, job_ids=job_ids, error_code=error_code)
    sent = dispatch_jobs(get_sessionmaker(), CeleryDispatcher(), requeued) if requeued else 0
    print(f"Re-queued {len(requeued)} failed job(s); {sent} sent to the workers now.")
    if len(requeued) > sent:
        print("The rest are sent again automatically within 5 minutes.")
    if without_file:
        print(f"Skipped {without_file}: their raw file was deleted by retention.")
    return 0


def rotate_mailbox_keys() -> int:
    """Re-encrypt stored mailbox sign-in details with the first MAILBOX_ENCRYPTION_KEYS key.
    Restart every service with the new key list first, so none writes with the old key."""
    rotated = rotated_keys = rotated_google = failed = 0
    with session_scope() as db:
        for account in db.scalars(select(InboxAccount).with_for_update()):
            try:
                account.credentials_encrypted = crypto.rotate(account.credentials_encrypted)
                rotated += 1
            except crypto.DecryptionError:
                failed += 1
                print(f"Cannot decrypt {account.email_address} ({account.id}).", file=sys.stderr)
        keys = db.scalars(
            select(AiSettings).where(AiSettings.api_key_encrypted.is_not(None)).with_for_update()
        )
        for settings in keys:
            assert settings.api_key_encrypted is not None  # noqa: S101  # filtered above
            try:
                settings.api_key_encrypted = crypto.rotate(settings.api_key_encrypted)
                rotated_keys += 1
            except crypto.DecryptionError:
                failed += 1
                print(
                    f"Cannot decrypt the AI key of organization {settings.organization_id}.",
                    file=sys.stderr,
                )
        platform_ai = db.scalar(select(PlatformAiSettings).with_for_update())
        if platform_ai is not None:
            try:
                platform_ai.api_key_encrypted = crypto.rotate(platform_ai.api_key_encrypted)
                rotated_keys += 1
            except crypto.DecryptionError:
                failed += 1
                print("Cannot decrypt the Inbox Fairy AI key.", file=sys.stderr)
        google = db.scalar(select(PlatformGoogleSettings).with_for_update())
        if google is not None:
            try:
                google.client_secret_encrypted = crypto.rotate(google.client_secret_encrypted)
                rotated_google += 1
            except crypto.DecryptionError:
                failed += 1
                print("Cannot decrypt the Google client secret.", file=sys.stderr)
    print(
        f"Re-encrypted {rotated} mailbox(es), {rotated_keys} AI key(s) and {rotated_google} "
        "Google client secret(s) with the first key."
    )
    if failed:
        print(
            f"{failed} saved secret(s) match no configured key: keep the old key, or "
            "reconnect the mailbox and save the AI key or Google client secret again.",
            file=sys.stderr,
        )
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    grant = sub.add_parser(
        "grant-platform-admin", help="Grant platform admin access to an existing user"
    )
    grant.add_argument("email")

    revoke = sub.add_parser("revoke-platform-admin", help="Revoke platform admin access")
    revoke.add_argument("email")

    sub.add_parser("list-platform-admins", help="List every current platform admin")

    failed = sub.add_parser("failed-jobs", help="Show failed report-processing jobs")
    failed.add_argument("--error-code", help="Only jobs with this error code")

    retry = sub.add_parser(
        "retry-jobs", help="Re-queue failed report-processing jobs (safe to repeat)"
    )
    retry.add_argument("job_ids", nargs="*", type=uuid.UUID, metavar="JOB_ID")
    retry.add_argument("--error-code", help="Every failed job with this error code")

    sub.add_parser(
        "rotate-mailbox-keys",
        help="Re-encrypt mailbox sign-in details and AI keys with the first key",
    )

    args = parser.parse_args(argv)
    if args.command == "grant-platform-admin":
        return grant_platform_admin(args.email)
    if args.command == "revoke-platform-admin":
        return revoke_platform_admin(args.email)
    if args.command == "list-platform-admins":
        return list_platform_admins()
    if args.command == "failed-jobs":
        return show_failed_jobs(args.error_code)
    if args.command == "retry-jobs":
        if not args.job_ids and args.error_code is None:
            parser.error("retry-jobs needs job ids or --error-code")
        return retry_jobs(args.job_ids, args.error_code)
    if args.command == "rotate-mailbox-keys":
        return rotate_mailbox_keys()
    parser.error("unknown command")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
