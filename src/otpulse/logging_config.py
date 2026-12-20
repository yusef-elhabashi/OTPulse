"""Structured logging: one JSON object per line in ``logs/otpulse.log``.

Context is passed with ``extra={"import_job_id": 7}``; fields whose name suggests a
secret are redacted before they reach a handler.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

_STANDARD_FIELDS = frozenset(vars(logging.makeLogRecord({}))) | {"message", "asctime", "taskName"}
_SECRET_MARKERS = ("password", "secret", "token", "credential")


class JsonFormatter(logging.Formatter):
    """Format records as single-line JSON."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key, value in vars(record).items():
            if key in _STANDARD_FIELDS:
                continue
            hidden = any(marker in key.lower() for marker in _SECRET_MARKERS)
            payload[key] = "[redacted]" if hidden else value
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str, ensure_ascii=False)


def configure_logging(log_dir: Path, level: str = "INFO") -> None:
    """Attach the rotating JSON file handler to the ``otpulse`` logger (idempotent)."""
    logger = logging.getLogger("otpulse")
    logger.setLevel(level.upper())
    path = (log_dir / "otpulse.log").resolve()
    for handler in list(logger.handlers):
        if isinstance(handler, RotatingFileHandler):
            if Path(handler.baseFilename) == path:
                return
            logger.removeHandler(handler)
            handler.close()
    log_dir.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        path, maxBytes=5_000_000, backupCount=5, encoding="utf-8", delay=True
    )
    handler.setFormatter(JsonFormatter())
    logger.addHandler(handler)
