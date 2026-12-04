"""Operator-only commands. Run from the server/container, never exposed over HTTP.

Granting platform admin access is deliberately **not** reachable from any API endpoint:
there is no request an attacker (or a bug) could send to create or escalate to a
platform admin. Only someone with a shell on the deployment - i.e. you - can do it.

Usage (from backend/, with the venv active):
    python -m app.cli grant-platform-admin owner@example.com
    python -m app.cli revoke-platform-admin owner@example.com
    python -m app.cli list-platform-admins
"""

import argparse
import sys

from sqlalchemy import select

from app.database.models import User
from app.database.session import session_scope
from app.services.audit import record_audit
from app.services.email_address import normalize_email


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

    args = parser.parse_args(argv)
    if args.command == "grant-platform-admin":
        return grant_platform_admin(args.email)
    if args.command == "revoke-platform-admin":
        return revoke_platform_admin(args.email)
    if args.command == "list-platform-admins":
        return list_platform_admins()
    parser.error("unknown command")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
