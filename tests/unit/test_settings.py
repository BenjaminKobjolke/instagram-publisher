from pathlib import Path

import pytest
from statistics_api_supplier import SupplierConfig

from instagram_publisher.errors import ConfigError
from instagram_publisher.settings import Settings

REQUIRED = {
    "DB_PATH": "db.sqlite3",
    "IG_USERNAME": "test_user",
    "IG_PASSWORD": "test_password",
    "SESSION_PATH": "session.json",
}
STATISTICS = {"IGP_STATISTICS_API_URL": "http://api.test/", "IGP_STATISTICS_API_KEY": "supplier-secret"}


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


def test_statistics_api_settings() -> None:
    settings = Settings.from_env(REQUIRED | STATISTICS)
    assert settings.statistics_api == SupplierConfig("http://api.test", "supplier-secret")
    assert "supplier-secret" not in repr(settings)


@pytest.mark.parametrize("env", [{}, dict.fromkeys(STATISTICS, " ")])
def test_without_statistics_api_settings_nothing_is_submitted(env: dict[str, str]) -> None:
    assert Settings.from_env(REQUIRED | env).statistics_api is None


@pytest.mark.parametrize("key", STATISTICS)
def test_half_configured_statistics_api_is_an_error(key: str) -> None:
    with pytest.raises(ConfigError, match=f"^{key} is not set"):
        Settings.from_env(REQUIRED | STATISTICS | {key: ""})


def test_statistics_api_url_needs_a_scheme() -> None:
    with pytest.raises(ConfigError, match="^IGP_STATISTICS_API_URL must start with http"):
        Settings.from_env(REQUIRED | STATISTICS | {"IGP_STATISTICS_API_URL": "api.test"})


@pytest.mark.parametrize(("value", "enabled"), [(None, False), ("0", False), ("1", True)])
def test_post_insights_submission_is_opt_in(value: str | None, enabled: bool) -> None:
    env = REQUIRED | STATISTICS
    if value is not None:
        env["IGP_SUBMIT_POST_INSIGHTS"] = value
    assert Settings.from_env(env).submit_post_insights is enabled


@pytest.mark.parametrize("value", ["", " ", "true", "false", "2", "-1", "01", " 1 "])
def test_invalid_post_insights_option_is_a_config_error(value: str) -> None:
    with pytest.raises(ConfigError, match="^IGP_SUBMIT_POST_INSIGHTS must be 0 or 1"):
        Settings.from_env(REQUIRED | {"IGP_SUBMIT_POST_INSIGHTS": value})
