"""Settings read from environment variables; see .env.example."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from statistics_api_supplier import SupplierConfig

from instagram_publisher.constants import ENV_STATISTICS_API_KEY, ENV_STATISTICS_API_URL
from instagram_publisher.errors import ConfigError

DEFAULT_LOG_LEVEL = "INFO"
LOG_LEVELS = ("DEBUG", DEFAULT_LOG_LEVEL, "WARNING", "ERROR")


@dataclass(frozen=True)
class Settings:
    waha_url: str
    api_key: str = field(repr=False)
    session: str
    db_path: Path
    log_level: str = DEFAULT_LOG_LEVEL
    statistics_api: SupplierConfig | None = None  # None: nothing is submitted

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "Settings":
        def required(key: str) -> str:
            value = env.get(key, "").strip()
            if not value:
                raise ConfigError(f"{key} is not set, see .env.example")
            return value

        def required_url(key: str) -> str:
            url = required(key).rstrip("/")
            if not url.startswith(("http://", "https://")):
                raise ConfigError(f"{key} must start with http:// or https://")
            return url

        url = required_url("WAHA_URL")
        log_level = env.get("LOG_LEVEL", DEFAULT_LOG_LEVEL).upper()
        if log_level not in LOG_LEVELS:
            raise ConfigError(f"LOG_LEVEL must be one of {', '.join(LOG_LEVELS)}")
        statistics_api = None
        if any(env.get(key, "").strip() for key in (ENV_STATISTICS_API_URL, ENV_STATISTICS_API_KEY)):
            statistics_api = SupplierConfig(required_url(ENV_STATISTICS_API_URL), required(ENV_STATISTICS_API_KEY))
        return cls(
            url,
            required("WAHA_API_KEY"),
            required("WAHA_SESSION"),
            Path(required("DB_PATH")),
            log_level,
            statistics_api,
        )

    @property
    def ws_url(self) -> str:
        return "ws" + self.waha_url.removeprefix("http")
