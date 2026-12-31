"""The single place that writes diagnostics: one JSON object per line on stderr."""

import json
import logging
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar

from instagram_publisher.constants import AIOGRAPI_LOGGERS

_SUPPRESS_INSTAGRAM_LOGS = ContextVar("suppress_instagram_logs", default=False)


def _allow_instagram_log(_record: logging.LogRecord) -> bool:
    return not _SUPPRESS_INSTAGRAM_LOGS.get()


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {"time": self.formatTime(record), "level": record.levelname, "message": record.getMessage()}
        return json.dumps(entry | getattr(record, "context", {}), ensure_ascii=False, default=str)


class AppLogger:
    """Wraps logging so level and target are set once, in configure()."""

    _logger = logging.getLogger("instagram_publisher")

    @classmethod
    def configure(cls, level: str) -> None:
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(_JsonFormatter())
        cls._logger.handlers = [handler]
        cls._logger.propagate = False
        cls._logger.setLevel(level)
        # stderr must stay one JSON object per line, and below ERROR aiograpi prints whole response bodies.
        for name in AIOGRAPI_LOGGERS:
            logger = logging.getLogger(name)
            logger.handlers = [handler]
            logger.propagate = False
            logger.setLevel(logging.ERROR)

    @staticmethod
    @contextmanager
    def suppress_instagram_logs() -> Iterator[None]:
        """Block aiograpi's raw diagnostics for the current request context."""
        for name in AIOGRAPI_LOGGERS:
            logging.getLogger(name).addFilter(_allow_instagram_log)
        token = _SUPPRESS_INSTAGRAM_LOGS.set(True)
        try:
            yield
        finally:
            _SUPPRESS_INSTAGRAM_LOGS.reset(token)

    @classmethod
    def debug(cls, message: str, **context: object) -> None:
        cls._logger.debug(message, extra={"context": context})

    @classmethod
    def info(cls, message: str, **context: object) -> None:
        cls._logger.info(message, extra={"context": context})

    @classmethod
    def warning(cls, message: str, **context: object) -> None:
        cls._logger.warning(message, extra={"context": context})

    @classmethod
    def error(cls, message: str, **context: object) -> None:
        cls._logger.error(message, extra={"context": context})
