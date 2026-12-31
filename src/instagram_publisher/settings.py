"""Local settings read from environment variables and .env; see .env.example."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from statistics_api_supplier import SupplierConfig

from instagram_publisher.constants import (
    ENV_DB_PATH,
    ENV_IG_PASSWORD,
    ENV_IG_USERNAME,
    ENV_LOG_LEVEL,
    ENV_SESSION_PATH,
    ENV_STATISTICS_API_KEY,
    ENV_STATISTICS_API_URL,
    ENV_SUBMIT_POST_INSIGHTS,
)
from instagram_publisher.errors import ConfigError

# In the project folder, so the tool finds it from any working directory.
ENV_FILE = Path(__file__).resolve().parents[2] / ".env"
DEFAULT_LOG_LEVEL = "INFO"
LOG_LEVELS = ("DEBUG", DEFAULT_LOG_LEVEL, "WARNING", "ERROR")


@dataclass(frozen=True)
class Settings:
    db_path: Path
    username: str
    password: str = field(repr=False)
    session_path: Path
    log_level: str = DEFAULT_LOG_LEVEL
    statistics_api: SupplierConfig | None = None  # None: nothing is submitted
    submit_post_insights: bool = False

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

        log_level = env.get(ENV_LOG_LEVEL, DEFAULT_LOG_LEVEL).strip().upper()
        if log_level not in LOG_LEVELS:
            raise ConfigError(f"{ENV_LOG_LEVEL} must be one of {', '.join(LOG_LEVELS)}")
        statistics_api = None
        if any(env.get(key, "").strip() for key in (ENV_STATISTICS_API_URL, ENV_STATISTICS_API_KEY)):
            statistics_api = SupplierConfig(required_url(ENV_STATISTICS_API_URL), required(ENV_STATISTICS_API_KEY))
        submit_post_insights = env.get(ENV_SUBMIT_POST_INSIGHTS, "0")
        if submit_post_insights not in ("0", "1"):
            raise ConfigError(f"{ENV_SUBMIT_POST_INSIGHTS} must be 0 or 1")
        return cls(
            Path(required(ENV_DB_PATH)),
            required(ENV_IG_USERNAME),
            required(ENV_IG_PASSWORD),
            Path(required(ENV_SESSION_PATH)),
            log_level,
            statistics_api,
            submit_post_insights == "1",
        )
