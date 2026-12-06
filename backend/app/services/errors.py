"""Service-layer errors. The API layer maps these to HTTP responses (app/api/errors.py)."""


class ServiceError(Exception):
    """Base class. `str(exc)` is safe to show to the user."""


class ValidationError(ServiceError):
    pass


class NotFoundError(ServiceError):
    """Also raised for records owned by another tenant, so existence is not leaked."""


class ConflictError(ServiceError):
    pass


class AuthenticationError(ServiceError):
    """Not logged in, bad credentials, or expired session."""


class PermissionDeniedError(ServiceError):
    pass


class RateLimitedError(ServiceError):
    pass


class UnavailableError(ServiceError):
    """A dependency (e.g. the payment provider) is not configured or not responding."""
