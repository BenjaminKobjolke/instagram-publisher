"""Fixtures shared by the unit and integration tests."""

from collections.abc import Callable, Iterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from instagram_publisher.constants import ENV_STATISTICS_API_KEY, ENV_STATISTICS_API_URL
from instagram_publisher.store import StatusStore
from instagram_publisher.video_shrinker import shrink_video


@pytest.fixture
def store(tmp_path: Path) -> Iterator[StatusStore]:
    with StatusStore(tmp_path / "store.sqlite3") as opened:
        yield opened


@pytest.fixture
def set_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Callable[[str], Path]:
    """Return a function that configures the CLI for a WAHA URL and returns the database path."""

    def apply(waha_url: str) -> Path:
        db_path = tmp_path / "cli.sqlite3"
        values = {"WAHA_URL": waha_url, "WAHA_API_KEY": "k", "WAHA_SESSION": "test", "DB_PATH": str(db_path)}
        for key in (ENV_STATISTICS_API_URL, ENV_STATISTICS_API_KEY):
            monkeypatch.delenv(key, raising=False)  # never submit to a real API
        for key, value in values.items():
            monkeypatch.setenv(key, value)
        return db_path

    return apply


@pytest.fixture
def images(tmp_path: Path) -> Path:
    folder = tmp_path / "images"
    folder.mkdir()
    return folder


@pytest.fixture
def shrink(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Limit files to 5 bytes and replace the conversion by one that writes "tiny"."""
    mock = MagicMock(spec=shrink_video, side_effect=lambda source, target: target.write_bytes(b"tiny"))
    monkeypatch.setattr("instagram_publisher.publisher.MAX_FILE_BYTES", 5)
    monkeypatch.setattr("instagram_publisher.publisher.is_available", lambda: True)
    monkeypatch.setattr("instagram_publisher.publisher.shrink_video", mock)
    return mock
