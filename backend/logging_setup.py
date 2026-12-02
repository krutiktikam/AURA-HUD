"""Structured JSON logging configuration with request ID context and secret redaction."""
import json
import logging
import os
import re
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any, Dict

request_id_var: ContextVar[str] = ContextVar("request_id", default="-")

_EXTRA_KEYS = (
    "event",
    "method",
    "path",
    "status",
    "duration_ms",
    "error_type",
)

_BEARER_RE = re.compile(r"(?i)bearer\s+[A-Za-z0-9._-]{16,}")
_HEX64_RE = re.compile(r"\b[0-9a-fA-F]{64}\b")

_STANDARD_RECORD_ATTRS = frozenset({
    "name",
    "msg",
    "args",
    "levelname",
    "levelno",
    "pathname",
    "filename",
    "module",
    "exc_info",
    "exc_text",
    "stack_info",
    "lineno",
    "funcName",
    "created",
    "msecs",
    "relativeCreated",
    "thread",
    "threadName",
    "processName",
    "process",
    "message",
    "asctime",
    "taskName",
})

_LOG_LEVELS = {
    "CRITICAL": logging.CRITICAL,
    "ERROR": logging.ERROR,
    "WARNING": logging.WARNING,
    "WARN": logging.WARNING,
    "INFO": logging.INFO,
    "DEBUG": logging.DEBUG,
}

_DEFAULT_RECORD_FACTORY = logging.getLogRecordFactory()


def _request_id_record_factory(*args: Any, **kwargs: Any) -> logging.LogRecord:
    record = _DEFAULT_RECORD_FACTORY(*args, **kwargs)
    if not hasattr(record, "request_id"):
        record.request_id = request_id_var.get()
    return record


class RedactFilter(logging.Filter):
    """Mask bearer tokens, 64-char hex secrets, and AURA_API_TOKEN values in log records."""

    @staticmethod
    def _redact_str(text: str) -> str:
        redacted = _BEARER_RE.sub("[REDACTED]", text)
        redacted = _HEX64_RE.sub("[REDACTED]", redacted)
        api_token = os.environ.get("AURA_API_TOKEN")
        if api_token:
            redacted = redacted.replace(api_token, "[REDACTED]")
        return redacted

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            formatted = record.getMessage()
        except Exception:
            formatted = str(record.msg)
        record.msg = self._redact_str(formatted)
        record.args = None

        for key in list(record.__dict__.keys()):
            if key in _STANDARD_RECORD_ATTRS:
                continue
            val = record.__dict__.get(key)
            if isinstance(val, str):
                record.__dict__[key] = self._redact_str(val)

        return True


class JsonFormatter(logging.Formatter):
    """Format log records as single-line JSON objects with UTC timestamps and request IDs."""

    def format(self, record: logging.LogRecord) -> str:
        ts = (
            datetime.fromtimestamp(record.created, tz=timezone.utc)
            .isoformat()
            .replace("+00:00", "Z")
        )
        payload: Dict[str, Any] = {
            "ts": ts,
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
            "request_id": getattr(record, "request_id", None) or request_id_var.get(),
        }
        for key in _EXTRA_KEYS:
            if hasattr(record, key):
                val = getattr(record, key)
                if val is not None:
                    payload[key] = val
        return json.dumps(payload)


def configure_logging(level: str = "INFO") -> None:
    """Idempotently configure root logger with one JSON StreamHandler and RedactFilter."""
    level_name = level.strip().upper() if isinstance(level, str) else "INFO"
    resolved_level = _LOG_LEVELS.get(level_name, logging.INFO)

    logging.setLogRecordFactory(_request_id_record_factory)

    root = logging.getLogger()
    for existing in list(root.handlers):
        root.removeHandler(existing)
        try:
            existing.close()
        except Exception:
            pass

    handler = logging.StreamHandler()
    handler.setLevel(resolved_level)
    handler.setFormatter(JsonFormatter())
    handler.addFilter(RedactFilter())

    root.setLevel(resolved_level)
    root.addHandler(handler)
