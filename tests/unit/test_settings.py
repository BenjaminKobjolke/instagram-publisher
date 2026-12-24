from pathlib import Path

import pytest

from instagram_publisher.errors import ConfigError
from instagram_publisher.settings import Settings


def test_from_env_needs_only_database_path() -> None:
    settings = Settings.from_env({"DB_PATH": " local.sqlite3 "})
    assert settings == Settings(Path("local.sqlite3"), "INFO")


@pytest.mark.parametrize("value", [None, "", "  "])
def test_missing_or_blank_database_path_is_named(value: str | None) -> None:
    env = {} if value is None else {"DB_PATH": value}
    with pytest.raises(ConfigError, match="DB_PATH"):
        Settings.from_env(env)


@pytest.mark.parametrize("level", ["debug", "INFO", "WaRnInG", "ERROR"])
def test_log_level_is_case_insensitive(level: str) -> None:
    assert Settings.from_env({"DB_PATH": "db.sqlite3", "LOG_LEVEL": level}).log_level == level.upper()


def test_invalid_log_level_is_named() -> None:
    with pytest.raises(ConfigError, match="LOG_LEVEL"):
        Settings.from_env({"DB_PATH": "db.sqlite3", "LOG_LEVEL": "LOUD"})
