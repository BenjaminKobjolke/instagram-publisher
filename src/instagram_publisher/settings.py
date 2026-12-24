"""Local settings read from environment variables; see .env.example."""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from instagram_publisher.constants import ENV_DB_PATH, ENV_LOG_LEVEL
from instagram_publisher.errors import ConfigError

DEFAULT_LOG_LEVEL = "INFO"
LOG_LEVELS = ("DEBUG", DEFAULT_LOG_LEVEL, "WARNING", "ERROR")


@dataclass(frozen=True)
class Settings:
    db_path: Path
    log_level: str = DEFAULT_LOG_LEVEL

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> "Settings":
        db_path = env.get(ENV_DB_PATH, "").strip()
        if not db_path:
            raise ConfigError(f"{ENV_DB_PATH} is not set, see .env.example")
        log_level = env.get(ENV_LOG_LEVEL, DEFAULT_LOG_LEVEL).strip().upper()
        if log_level not in LOG_LEVELS:
            raise ConfigError(f"{ENV_LOG_LEVEL} must be one of {', '.join(LOG_LEVELS)}")
        return cls(Path(db_path), log_level)
