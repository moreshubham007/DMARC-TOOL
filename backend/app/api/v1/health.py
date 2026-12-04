import logging
from typing import Literal

import redis
from fastapi import APIRouter, Response, status
from pydantic import BaseModel
from sqlalchemy import text

from app.core.config import get_settings
from app.database.session import get_engine

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/health", tags=["health"])

CheckStatus = Literal["ok", "error"]


class LivenessResponse(BaseModel):
    status: Literal["ok"]


class ReadinessResponse(BaseModel):
    status: CheckStatus
    database: CheckStatus
    redis: CheckStatus


@router.get("", response_model=LivenessResponse)
def liveness() -> LivenessResponse:
    """Process is up. Does not touch dependencies."""
    return LivenessResponse(status="ok")


def _check_database() -> CheckStatus:
    try:
        with get_engine().connect() as conn:
            conn.execute(text("SELECT 1"))
        return "ok"
    except Exception:
        # Log the failure type only; connection errors can include the DSN.
        logger.warning("Database readiness check failed", exc_info=False)
        return "error"


def _check_redis() -> CheckStatus:
    try:
        client = redis.Redis.from_url(
            str(get_settings().redis_url), socket_connect_timeout=2, socket_timeout=2
        )
        try:
            client.ping()
        finally:
            client.close()
        return "ok"
    except Exception:
        logger.warning("Redis readiness check failed", exc_info=False)
        return "error"


@router.get("/ready", response_model=ReadinessResponse)
def readiness(response: Response) -> ReadinessResponse:
    """Dependencies reachable: PostgreSQL and Redis."""
    db = _check_database()
    rd = _check_redis()
    overall: CheckStatus = "ok" if db == "ok" and rd == "ok" else "error"
    if overall != "ok":
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ReadinessResponse(status=overall, database=db, redis=rd)
