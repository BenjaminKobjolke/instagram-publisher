from pathlib import Path

import pytest

from instagram_publisher.errors import ConfigError
from instagram_publisher.settings import Settings

REQUIRED = {
    "DB_PATH": "db.sqlite3",
    "IG_USERNAME": "test_user",
    "IG_PASSWORD": "test_password",
    "SESSION_PATH": "session.json",
}


def test_from_env_strips_values_and_defaults_the_log_level() -> None:
    settings = Settings.from_env({key: f" {value} " for key, value in REQUIRED.items()})
    assert settings == Settings(Path("db.sqlite3"), "test_user", "test_password", Path("session.json"), "INFO")


@pytest.mark.parametrize("key", REQUIRED)
@pytest.mark.parametrize("value", [None, "", "  "])
def test_missing_or_blank_required_value_is_named(key: str, value: str | None) -> None:
    env = {name: text for name, text in REQUIRED.items() if name != key}
    if value is not None:
        env[key] = value
    with pytest.raises(ConfigError, match=f"^{key} is not set"):
        Settings.from_env(env)


def test_password_is_absent_from_repr() -> None:
    assert "test_password" not in repr(Settings.from_env(REQUIRED))


@pytest.mark.parametrize("level", ["debug", "INFO", "WaRnInG", "ERROR"])
def test_log_level_is_case_insensitive(level: str) -> None:
    assert Settings.from_env(REQUIRED | {"LOG_LEVEL": level}).log_level == level.upper()


def test_invalid_log_level_is_named() -> None:
    with pytest.raises(ConfigError, match="LOG_LEVEL"):
        Settings.from_env(REQUIRED | {"LOG_LEVEL": "LOUD"})
