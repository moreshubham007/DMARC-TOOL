"""Razorpay: create orders and verify signatures. Nothing else talks to Razorpay.

Uses the REST API directly over httpx (already a dependency) instead of the SDK: we need
one call and two HMAC checks. Docs: https://razorpay.com/docs/api/orders/ and
https://razorpay.com/docs/payments/server-integration/python/payment-gateway/build-integration/
"""

import hashlib
import hmac
import logging

import httpx

from app.core.config import get_settings
from app.services.errors import UnavailableError

log = logging.getLogger(__name__)

ORDERS_URL = "https://api.razorpay.com/v1/orders"
TIMEOUT_SECONDS = 10.0


def key_id() -> str:
    """The public key the browser's Checkout needs. Raises if payments are off."""
    settings = get_settings()
    if not settings.razorpay_key_id or not settings.razorpay_key_secret.get_secret_value():
        raise UnavailableError("Online payments are not set up yet. Contact support.")
    return settings.razorpay_key_id


def create_order(*, amount_minor: int, currency: str, receipt: str, notes: dict[str, str]) -> str:
    """Create an order and return its id (order_...). The amount is fixed server-side:
    the browser can only pay this order, never choose what it pays."""
    settings = get_settings()
    try:
        resp = httpx.post(
            ORDERS_URL,
            auth=(key_id(), settings.razorpay_key_secret.get_secret_value()),
            json={
                "amount": amount_minor,
                "currency": currency,
                "receipt": receipt,
                "notes": notes,
            },
            timeout=TIMEOUT_SECONDS,
        )
    except httpx.HTTPError as exc:
        log.warning("razorpay order request failed: %s", exc)
        raise UnavailableError("The payment provider is not responding. Try again.") from exc
    if resp.status_code != 200:
        # Body is Razorpay's error description; it never contains our credentials.
        log.warning("razorpay order rejected: %s %s", resp.status_code, resp.text[:500])
        raise UnavailableError("The payment provider refused the request. Try again later.")
    order_id = resp.json().get("id")
    if not isinstance(order_id, str):
        raise UnavailableError("The payment provider sent an unexpected reply.")
    return order_id


def _hmac_ok(secret: str, message: bytes, signature: str | None) -> bool:
    if not secret or not signature:
        return False
    expected = hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature)


def payment_signature_valid(order_id: str, payment_id: str, signature: str | None) -> bool:
    """Checkout's handler signature: HMAC-SHA256(order_id|payment_id, key_secret)."""
    secret = get_settings().razorpay_key_secret.get_secret_value()
    return _hmac_ok(secret, f"{order_id}|{payment_id}".encode(), signature)


def webhook_signature_valid(raw_body: bytes, signature: str | None) -> bool:
    """X-Razorpay-Signature: HMAC-SHA256 of the raw request body, webhook secret."""
    secret = get_settings().razorpay_webhook_secret.get_secret_value()
    if not secret:
        raise UnavailableError("Webhooks are not configured.")
    return _hmac_ok(secret, raw_body, signature)
