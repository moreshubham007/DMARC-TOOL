from fastapi import APIRouter, Response
from prometheus_client import CONTENT_TYPE_LATEST

from app.services import metrics_service

router = APIRouter(tags=["metrics"])


@router.get("/metrics", include_in_schema=False)
def metrics() -> Response:
    """Prometheus scrape target. Internal network only: Nginx answers 404 from outside."""
    return Response(metrics_service.render(), media_type=CONTENT_TYPE_LATEST)
