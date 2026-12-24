import json
import logging
from collections.abc import Iterator

import pytest

from instagram_publisher.app_logger import AppLogger
from instagram_publisher.constants import AIOGRAPI_LOGGERS


@pytest.fixture(autouse=True)
def restore_aiograpi_loggers() -> Iterator[None]:
    loggers = [logging.getLogger(name) for name in AIOGRAPI_LOGGERS]
    saved = [(logger.handlers, logger.propagate, logger.level) for logger in loggers]
    yield
    for logger, (handlers, propagate, level) in zip(loggers, saved, strict=True):
        logger.handlers, logger.propagate = handlers, propagate
        logger.setLevel(level)


def test_debug_is_written_only_at_debug_level(capsys: pytest.CaptureFixture[str]) -> None:
    AppLogger.configure("INFO")
    AppLogger.debug("hidden")
    AppLogger.configure("DEBUG")
    AppLogger.debug("shown", step=1)
    entry = json.loads(capsys.readouterr().err)
    assert (entry["level"], entry["message"], entry["step"]) == ("DEBUG", "shown", 1)


@pytest.mark.parametrize("name", ["aiograpi.extractors", "private_request", "public_request", "graphql_request"])
def test_aiograpi_writes_errors_as_one_json_line_and_nothing_below(
    name: str, capsys: pytest.CaptureFixture[str]
) -> None:
    AppLogger.configure("DEBUG")
    logging.getLogger(name).warning("whole response body")
    logging.getLogger(name).error("request failed: %s", "first\nsecond")
    entry = json.loads(capsys.readouterr().err)
    assert (entry["level"], entry["message"]) == ("ERROR", "request failed: first\nsecond")
