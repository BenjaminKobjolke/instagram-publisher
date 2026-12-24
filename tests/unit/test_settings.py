from pathlib import Path

import pytest
from statistics_api_supplier import SupplierConfig

from instagram_publisher.errors import ConfigError
from instagram_publisher.settings import Settings

ENV = {"WAHA_URL": "http://localhost:3001/", "WAHA_API_KEY": "k", "WAHA_SESSION": "s", "DB_PATH": "a.sqlite3"}
STATISTICS_ENV = {"IGP_STATISTICS_API_URL": "http://api.test/", "IGP_STATISTICS_API_KEY": "supplier-secret"}


def test_from_env() -> None:
    settings = Settings.from_env(ENV)
    assert settings == Settings("http://localhost:3001", "k", "s", Path("a.sqlite3"), "INFO")
    assert "'k'" not in repr(settings)

    assert settings.statistics_api is None


def test_statistics_api_settings() -> None:
    settings = Settings.from_env({**ENV, **STATISTICS_ENV})
    assert settings.statistics_api == SupplierConfig("http://api.test", "supplier-secret")
    assert "supplier-secret" not in repr(settings)


def test_blank_statistics_api_settings_mean_off() -> None:
    assert Settings.from_env({**ENV, **dict.fromkeys(STATISTICS_ENV, " ")}).statistics_api is None


@pytest.mark.parametrize("key", list(STATISTICS_ENV))
def test_half_configured_statistics_api_is_an_error(key: str) -> None:
    with pytest.raises(ConfigError, match=key):
        Settings.from_env({**ENV, **STATISTICS_ENV, key: ""})


@pytest.mark.parametrize("key", list(ENV))
def test_missing_value_is_named(key: str) -> None:
    with pytest.raises(ConfigError, match=key):
        Settings.from_env({**ENV, key: ""})


@pytest.mark.parametrize(
    "change",
    [{"WAHA_URL": "localhost:3001"}, {"LOG_LEVEL": "LOUD"}, {**STATISTICS_ENV, "IGP_STATISTICS_API_URL": "api.test"}],
)
def test_invalid_value(change: dict[str, str]) -> None:
    with pytest.raises(ConfigError):
        Settings.from_env({**ENV, **change})
