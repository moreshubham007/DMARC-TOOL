"""Cloudflare Turnstile: is the visitor who signs up a person? Off until both keys are set.

Docs: https://developers.cloudflare.com/turnstile/get-started/server-side-validation/
"""

import logging

import httpx

from app.core.config import get_settings
from app.services.errors import ValidationError

log = logging.getLogger(__name__)

VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
TIMEOUT_SECONDS = 5.0
# Cloudflare's trouble, or a wrong secret key: not the visitor's doing. Any other code
# refuses, so nothing a visitor sends as a token can get them let through.
NOT_THE_VISITOR = {"internal-error", "missing-input-secret", "invalid-input-secret"}


def site_key() -> str | None:
    """The public key for the sign-up form's check, or None when the check is off."""
    settings = get_settings()
    return (
        settings.turnstile_secret_key.get_secret_value() and settings.turnstile_site_key
    ) or None


def check(token: str) -> None:
    """Raise unless Cloudflare vouches for `token`. If Cloudflare can't answer, the visitor is
    let through: the sign-up limits still apply. It is asked even without a token, because
    during an outage the form can't get one, and a bot that sends none must be refused."""
    if site_key() is None:
        return
    secret = get_settings().turnstile_secret_key.get_secret_value()
    try:
        resp = httpx.post(
            VERIFY_URL, data={"secret": secret, "response": token}, timeout=TIMEOUT_SECONDS
        )
    except httpx.HTTPError as exc:
        log.warning("Turnstile unreachable; allowing sign-up", extra={"error": type(exc).__name__})
        return
    if resp.status_code >= 500:
        log.warning("Turnstile is down; allowing sign-up", extra={"status": resp.status_code})
        return
    try:
        result = resp.json()
        passed, codes = result["success"] is True, set(result.get("error-codes", []))
    except (ValueError, LookupError, TypeError, AttributeError):
        passed, codes = False, set()
    if passed:
        return
    if codes and codes <= NOT_THE_VISITOR:
        log.error("Turnstile can't check sign-ups; allowing them", extra={"codes": sorted(codes)})
        return
    log.info("Turnstile refused a sign-up", extra={"codes": sorted(codes)})
    raise ValidationError(
        "We couldn't confirm that you're not a bot. Wait for the security check to finish, then "
        "try again. If it doesn't appear, pause your ad blocker for this page and reload it."
    )
