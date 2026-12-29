import json
import logging
import secrets
import sys
from pathlib import Path
from traceback import extract_tb

LOGGER_NAME = "cybersim"


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "time": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "event": record.getMessage(),
        }
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict):
            entry.update(fields)
        return json.dumps(entry, ensure_ascii=True, default=str)


def configure_logging() -> None:
    logger = logging.getLogger(LOGGER_NAME)
    if logger.handlers:
        return
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(JsonFormatter())
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False


def log_event(event: str, **fields: object) -> None:
    logging.getLogger(LOGGER_NAME).info(event, extra={"fields": fields})


def log_failure(event: str, error: BaseException) -> str:
    reference = secrets.token_hex(4)
    frames = extract_tb(error.__traceback__)
    location = f"{Path(frames[-1].filename).name}:{frames[-1].lineno}" if frames else "unknown"
    fields = {"reference": reference, "error": type(error).__name__, "location": location}
    logging.getLogger(LOGGER_NAME).error(event, extra={"fields": fields})
    return reference
