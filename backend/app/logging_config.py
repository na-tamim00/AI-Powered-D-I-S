import json
import logging
from datetime import datetime, timezone
from logging.config import dictConfig

APP_LOGGER = "document_intelligence"
SAFE_EVENTS = (
    "api_started", "worker_started", "worker_database_not_ready", "worker_database_unavailable",
    "worker_heartbeat_unavailable", "worker_processing_error",
)


class SafeJsonFormatter(logging.Formatter):
    """Emit fixed event names and metadata without formatting raw messages."""

    def format(self, record: logging.LogRecord) -> str:
        event = "runtime_log"
        if record.name == APP_LOGGER and record.msg in SAFE_EVENTS:
            event = record.msg

        return json.dumps(
            {
                "timestamp": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
                "level": record.levelname,
                "event": event,
            }
        )


def configure_logging(level: str) -> None:
    dictConfig(
        {
            "version": 1,
            "disable_existing_loggers": False,
            "formatters": {"safe_json": {"()": SafeJsonFormatter}},
            "handlers": {
                "stderr": {
                    "class": "logging.StreamHandler",
                    "formatter": "safe_json",
                }
            },
            "root": {"handlers": ["stderr"], "level": level},
            "loggers": {
                "uvicorn": {"handlers": [], "propagate": True, "level": level},
                "uvicorn.error": {"handlers": [], "propagate": True, "level": level},
                "uvicorn.access": {"handlers": [], "propagate": False, "level": "CRITICAL"},
            },
        }
    )
