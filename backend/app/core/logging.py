"""Logging for the API, workers and collector.

Production (or LOG_FORMAT=json) writes one JSON object per line, so log tools can filter on
fields; development keeps readable text. Values of fields whose names look secret are
replaced before anything is written.
"""

import json
import logging
import re
from datetime import UTC, datetime
from typing import Any

from app.core.config import Settings

# Attributes every LogRecord has; anything else came from `extra=` and is logged as a field.
_STANDARD = set(vars(logging.makeLogRecord({}))) | {"message", "asctime"}
_SECRET_NAME = re.compile(
    r"pass(word)?|secret|token|authorization|cookie|api_?key|dsn|credential", re.I
)
REDACTED = "[redacted]"


def _redact(value: Any, key: str = "") -> Any:
    if key and _SECRET_NAME.search(key):
        return REDACTED
    if isinstance(value, dict):
        return {k: _redact(v, str(k)) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [_redact(v) for v in value]
    return value


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname.lower(),
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key, value in vars(record).items():
            if key not in _STANDARD and not key.startswith("_"):
                entry[key] = _redact(value, key)
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, default=str)


class TextFormatter(logging.Formatter):
    """Readable lines for development, with `extra=` fields appended (redacted too)."""

    def __init__(self) -> None:
        super().__init__("%(asctime)s %(levelname)s %(name)s %(message)s")

    def format(self, record: logging.LogRecord) -> str:
        line = super().format(record)
        extras = {
            k: _redact(v, k)
            for k, v in vars(record).items()
            if k not in _STANDARD and not k.startswith("_")
        }
        return f"{line} {extras}" if extras else line


def configure_logging(settings: Settings) -> None:
    """Replace the root handler. Safe to call more than once."""
    use_json = settings.log_format == "json" or (
        settings.log_format == "auto" and settings.is_production
    )
    handler = logging.StreamHandler()
    handler.setFormatter(JsonFormatter() if use_json else TextFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(settings.log_level.upper())
    # Uvicorn's loggers get their own handlers at start-up; send them through ours instead.
    for name in ("uvicorn", "uvicorn.error"):
        logging.getLogger(name).handlers.clear()
        logging.getLogger(name).propagate = True
    # Its access log duplicates the request line the API writes itself.
    logging.getLogger("uvicorn.access").disabled = True
