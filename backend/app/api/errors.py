from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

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
