"""Email address normalization shared by registration, login and invitations."""

from email_validator import EmailNotValidError, validate_email

from app.services.errors import ValidationError


def normalize_email(raw: str) -> str:
    """Syntax-check and normalize (trim, IDNA domain, lowercase). No DNS lookups."""
    try:
        result = validate_email(raw.strip(), check_deliverability=False)
    except EmailNotValidError as exc:
        raise ValidationError("Enter a valid email address.") from exc
    return result.normalized.lower()
