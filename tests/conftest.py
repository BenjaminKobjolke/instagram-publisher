"""Fixtures shared by the unit and integration tests."""

from collections.abc import Callable, Iterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from aiograpi import Client

from instagram_publisher.constants import ENV_STATISTICS_API_KEY, ENV_STATISTICS_API_URL
from instagram_publisher.instagram_client import InstagramClient
from instagram_publisher.publisher import Publisher
from instagram_publisher.settings import Settings
from instagram_publisher.store import PostStore
from instagram_publisher.video_tools import shrink_video, video_duration
from tests.helpers import make_account


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(tmp_path / "db.sqlite3", "test_user", "test_password", tmp_path / "local" / "session.json")


@pytest.fixture
def store(tmp_path: Path) -> Iterator[PostStore]:
    with PostStore(tmp_path / "store.sqlite3") as opened:
        yield opened


@pytest.fixture
def set_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Callable[[], Path]:
    """Configure the CLI with a temporary local database, dummy credentials and deterministic logging."""

    def apply() -> Path:
        db_path = tmp_path / "cli.sqlite3"
        for key in (ENV_STATISTICS_API_URL, ENV_STATISTICS_API_KEY):
            monkeypatch.delenv(key, raising=False)  # never submit to a real API
        monkeypatch.setenv("DB_PATH", str(db_path))
        monkeypatch.setenv("IG_USERNAME", "test_user")
        monkeypatch.setenv("IG_PASSWORD", "test_password")
        monkeypatch.setenv("SESSION_PATH", str(tmp_path / "session.json"))
        monkeypatch.setenv("LOG_LEVEL", "ERROR")
        return db_path

    return apply


@pytest.fixture
def images(tmp_path: Path) -> Path:
    folder = tmp_path / "images"
    folder.mkdir()
    return folder


@pytest.fixture
def duration(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Pretend that ffmpeg is installed and that every video lasts one second."""
    mock = MagicMock(spec=video_duration, return_value=1.0)
    monkeypatch.setattr("instagram_publisher.publisher.is_available", lambda: True)
    monkeypatch.setattr("instagram_publisher.publisher.video_duration", mock)
    return mock


@pytest.fixture
def shrink(monkeypatch: pytest.MonkeyPatch, duration: MagicMock) -> MagicMock:
    """Limit files to 5 bytes and replace the conversion by one that writes "tiny"."""
    mock = MagicMock(spec=shrink_video, side_effect=lambda source, target: target.write_bytes(b"tiny"))
    monkeypatch.setattr("instagram_publisher.publisher.MAX_FILE_BYTES", 5)
    monkeypatch.setattr("instagram_publisher.publisher.shrink_video", mock)
    return mock


@pytest.fixture
def api() -> MagicMock:
    """A new aiograpi client: it has no account until a login succeeds or a session is loaded."""
    mock = MagicMock(spec=Client)
    mock.user_id = None

    async def login(*args: object, **kwargs: object) -> bool:
        mock.user_id = 7
        return True

    mock.login.side_effect = login
    mock.account_info.return_value = make_account("test_user")
    return mock


@pytest.fixture
def client() -> MagicMock:
    mock = MagicMock(spec=InstagramClient)
    mock.post.side_effect = lambda upload: f"ID-{upload.kind.value}-{upload.path.name}"
    return mock


@pytest.fixture
def publisher(client: MagicMock, store: PostStore, settings: Settings) -> Publisher:
    return Publisher(client, store, settings)
