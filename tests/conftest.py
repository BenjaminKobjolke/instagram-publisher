"""Fixtures shared by the unit and integration tests."""

from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from instagram_publisher.store import PostStore


@pytest.fixture
def store(tmp_path: Path) -> Iterator[PostStore]:
    with PostStore(tmp_path / "store.sqlite3") as opened:
        yield opened


@pytest.fixture
def set_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Callable[[], Path]:
    """Configure the CLI with a temporary local database, dummy credentials and deterministic logging."""

    def apply() -> Path:
        db_path = tmp_path / "cli.sqlite3"
        monkeypatch.setenv("DB_PATH", str(db_path))
        monkeypatch.setenv("IG_USERNAME", "test_user")
        monkeypatch.setenv("IG_PASSWORD", "test_password")
        monkeypatch.setenv("SESSION_PATH", str(tmp_path / "session.json"))
        monkeypatch.setenv("LOG_LEVEL", "ERROR")
        return db_path

    return apply
