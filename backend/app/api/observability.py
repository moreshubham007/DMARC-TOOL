"""Request ID, one structured log line per request, and request metrics."""

import logging
import re
import time
import uuid
from collections.abc import Awaitable, Callable

from fastapi import FastAPI, Request, Response

from app.services.metrics_service import HTTP_DURATION, HTTP_REQUESTS

logger = logging.getLogger("app.request")
REQUEST_ID_HEADER = "X-Request-ID"
_VALID_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
# Polled constantly by health checks and Prometheus; logging them would drown real traffic.
_QUIET = {"/api/v1/health", "/api/v1/health/ready", "/api/v1/metrics"}


def _route(request: Request) -> str:
    """Route template (`/api/v1/domains/{domain_id}`), so metrics have bounded labels.

    The matched route only knows its path inside its own router (`/domains/{domain_id}`),
    so the outer prefix is taken from the real path: everything before the route's segments.
    """
    template = getattr(request.scope.get("route"), "path", None)
    if not isinstance(template, str) or not template:
        return "unmatched"
    segments = request.url.path.rstrip("/").split("/")
    prefix = segments[: len(segments) - len(template.rstrip("/").split("/")) + 1]
    return "/".join(prefix) + template


def install(app: FastAPI) -> None:
    @app.middleware("http")
    async def observe(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        # Nginx sends its own ID; keep it only if it looks like one (it ends up in logs).
        incoming = request.headers.get(REQUEST_ID_HEADER, "")
        request_id = incoming if _VALID_ID.match(incoming) else uuid.uuid4().hex
        request.state.request_id = request_id
        start = time.perf_counter()
        status = 500
        try:
            response = await call_next(request)
            status = response.status_code
        finally:
            elapsed = time.perf_counter() - start
            route = _route(request)
            HTTP_REQUESTS.labels(request.method, route, str(status)).inc()
            HTTP_DURATION.labels(request.method, route).observe(elapsed)
            if request.url.path not in _QUIET:
                # Path only: query strings can carry tokens.
                logger.info(
                    "%s %s %s",
                    request.method,
                    request.url.path,
                    status,
                    extra={
                        "request_id": request_id,
                        "method": request.method,
                        "path": request.url.path,
                        "route": route,
                        "status": status,
                        "duration_ms": round(elapsed * 1000, 1),
                        "client_ip": request.client.host if request.client else None,
                    },
                )
        response.headers[REQUEST_ID_HEADER] = request_id
        return response
