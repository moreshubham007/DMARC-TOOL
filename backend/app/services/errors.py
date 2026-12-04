"""Service-layer errors. The API layer (Phase 2+) maps these to HTTP responses."""


class ServiceError(Exception):
    """Base class. `str(exc)` is safe to show to the user."""


class ValidationError(ServiceError):
    pass


class NotFoundError(ServiceError):
    """Also raised for records owned by another tenant, so existence is not leaked."""


class ConflictError(ServiceError):
    pass
