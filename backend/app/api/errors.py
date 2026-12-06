import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError

from app.services.errors import (
    AuthenticationError,
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitedError,
    ServiceError,
    UnavailableError,
    ValidationError,
)

logger = logging.getLogger(__name__)

_STATUS: list[tuple[type[ServiceError], int]] = [
    (ValidationError, 400),
    (AuthenticationError, 401),
    (PermissionDeniedError, 403),
    (NotFoundError, 404),
    (ConflictError, 409),
    (RateLimitedError, 429),
    (UnavailableError, 503),
]


def register_error_handlers(app: FastAPI) -> None:
    async def handle(request: Request, exc: Exception) -> JSONResponse:
        for cls, status in _STATUS:
            if isinstance(exc, cls):
                return JSONResponse({"detail": str(exc)}, status_code=status)
        return JSONResponse({"detail": "Request failed."}, status_code=400)

    app.add_exception_handler(ServiceError, handle)

    async def database_unavailable(request: Request, exc: Exception) -> JSONResponse:
        # The database is restarting or unreachable: a temporary condition, not a bug, so
        # one warning instead of a traceback (the driver's message can contain the DSN).
        logger.warning("Database unavailable", extra={"error": type(exc).__name__})
        return JSONResponse(
            {"detail": "The service is temporarily unavailable. Please try again shortly."},
            status_code=503,
            headers={"Retry-After": "5"},
        )

    app.add_exception_handler(OperationalError, database_unavailable)
