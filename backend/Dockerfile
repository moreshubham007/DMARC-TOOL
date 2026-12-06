# One image for the API, Celery workers, Celery beat, the mailbox collector and migrations;
# docker-compose.prod.yml picks the process with `command`.
FROM python:3.11-slim AS build
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /src
COPY pyproject.toml ./
COPY app ./app
RUN python -m venv /venv && /venv/bin/pip install .

FROM python:3.11-slim
ENV PATH=/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    APP_ENV=production \
    STORAGE_DIR=/data/storage \
    EMAIL_OUTBOX_DIR=/data/outbox
# Unprivileged user; /data is the only writable place (raw report storage).
RUN useradd --system --uid 10001 --home-dir /app app && mkdir -p /data && chown app /data
COPY --from=build /venv /venv
WORKDIR /app
COPY alembic.ini ./
COPY app ./app
USER app
EXPOSE 8000
# Behind Nginx only: trust X-Forwarded-For so rate limits see the real client IP.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
