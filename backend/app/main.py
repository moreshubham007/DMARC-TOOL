from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import observability
from app.api.errors import register_error_handlers
from app.api.v1.router import api_router
from app.core.config import get_settings
from app.core.logging import configure_logging


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings)

    app = FastAPI(
        title="DMARC Analyzer API",
        version="0.1.0",
        # Hide interactive docs in production
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None,
        openapi_url=None if settings.is_production else "/openapi.json",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE"],
        allow_headers=["Content-Type", "X-CSRF-Token"],
    )
    observability.install(app)
    register_error_handlers(app)
    app.include_router(api_router)
    return app


app = create_app()
