"""Fixtures shared by the unit and integration tests."""

import time
from collections.abc import Callable, Iterator
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, create_autospec, patch

import pytest
from aiograpi import Client
from publisher_library import shrink_video, video_duration

from instagram_publisher.app_logger import AppLogger
from instagram_publisher.collection_client import CollectionClient
from instagram_publisher.collection_sync import CollectionSync
from instagram_publisher.collector import Collector
from instagram_publisher.constants import ENV_STATISTICS_API_KEY, ENV_STATISTICS_API_URL, ENV_SUBMIT_POST_INSIGHTS
from instagram_publisher.instagram_client import InstagramClient
from instagram_publisher.models import StoryCounts
from instagram_publisher.publisher import Publisher
from instagram_publisher.settings import Settings
from instagram_publisher.store import PostStore
from tests.helpers import (
    LEGACY_DATABASE,
    NOW,
    PHOTO,
    RECIPES,
    TEST_ACCOUNT,
    TEST_USER_ID,
    make_account,
    newest,
    open_store,
    run_sql,
    write_download,
)


@pytest.fixture(autouse=True)
def env_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Keep the developer's .env, with the real account and API key, out of every test."""
    path = tmp_path / ".env"
    monkeypatch.setattr("instagram_publisher.cli.ENV_FILE", path)
    return path


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(tmp_path / "db.sqlite3", "test_user", "test_password", tmp_path / "local" / "session.json")


@pytest.fixture
def store(tmp_path: Path) -> Iterator[PostStore]:
    with open_store(tmp_path / "store.sqlite3") as opened:
        yield opened


@pytest.fixture
def legacy_db(tmp_path: Path) -> Path:
    """A database with the history of two accounts from before posts had an account number."""
    path = tmp_path / "legacy.sqlite3"
    run_sql(path, LEGACY_DATABASE)
    return path


@pytest.fixture
def set_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Callable[[], Path]:
    """Configure the CLI with a temporary local database, dummy credentials and deterministic logging."""

    def apply() -> Path:
        db_path = tmp_path / "cli.sqlite3"
        for key in (ENV_STATISTICS_API_URL, ENV_STATISTICS_API_KEY):
            monkeypatch.delenv(key, raising=False)  # never submit to a real API
        monkeypatch.delenv(ENV_SUBMIT_POST_INSIGHTS, raising=False)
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
    mock = MagicMock(spec=shrink_video, side_effect=lambda source, target, **_: target.write_bytes(b"tiny"))
    monkeypatch.setattr("instagram_publisher.publisher.MAX_FILE_BYTES", 5)
    monkeypatch.setattr("instagram_publisher.publisher.shrink_video", mock)
    return mock


@pytest.fixture
def api() -> MagicMock:
    """A new aiograpi client: it has no account until a login succeeds or a session is loaded."""
    mock = MagicMock(spec=Client)
    mock.user_id = None

    async def login(*args: object, **kwargs: object) -> bool:
        mock.user_id = TEST_USER_ID
        return True

    mock.login.side_effect = login
    mock.account_info.return_value = make_account("test_user")
    mock.insights_media.return_value = None
    return mock


@pytest.fixture
def real_client(settings: Settings, api: MagicMock) -> Iterator[InstagramClient]:
    with InstagramClient(settings, api) as opened:
        yield opened


@pytest.fixture
def client() -> MagicMock:
    mock = MagicMock(spec=InstagramClient)
    mock.verified_account = TEST_ACCOUNT
    mock.follower_count.return_value = 1284
    mock.post.side_effect = lambda upload: f"ID-{upload.kind.value}-{upload.path.name}"
    mock.story_replies.return_value = []
    mock.story_counts.return_value = StoryCounts(views=3, likes=1)
    mock.stories.return_value = []
    mock.newest_posts.return_value = newest({})
    mock.post_insights.return_value = None
    return mock


@pytest.fixture
def cli_client() -> Iterator[MagicMock]:
    """The client the CLI opens; nothing in the tests that use it reaches Instagram."""
    opened: MagicMock = create_autospec(InstagramClient, instance=True)
    opened.__enter__.return_value = opened
    opened.__exit__.return_value = None
    opened.login.return_value = TEST_ACCOUNT.username
    opened.verified_account = TEST_ACCOUNT
    opened.follower_count.return_value = 1284
    opened.stories.return_value = []
    opened.newest_posts.return_value = newest({})
    opened.post_insights.return_value = None
    with patch("instagram_publisher.cli.InstagramClient", autospec=True, return_value=opened):
        yield opened


@pytest.fixture
def publisher(client: MagicMock, store: PostStore, settings: Settings) -> Publisher:
    return Publisher(client, store, settings)


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Let every sync happen at NOW."""
    mock = MagicMock(spec=time.time, return_value=NOW)
    monkeypatch.setattr("instagram_publisher.collector.time.time", mock)
    return mock


@pytest.fixture
def collector(client: MagicMock, store: PostStore, settings: Settings, clock: MagicMock) -> Collector:
    return Collector(client, store, settings)


@pytest.fixture
def collections() -> MagicMock:
    mock = MagicMock(spec=CollectionClient)
    mock.collections.return_value = [RECIPES]
    mock.posts.side_effect = lambda _: iter([PHOTO])
    mock.download.side_effect = write_download
    return mock


@pytest.fixture
def sync(client: MagicMock, collections: MagicMock) -> CollectionSync:
    return CollectionSync(client, collections)


@pytest.fixture
def local_date() -> Iterator[MagicMock]:
    with patch("instagram_publisher.collection_sync.date", autospec=True) as mock:
        mock.today.return_value = date(2026, 12, 26)
        yield mock


@pytest.fixture
def warning() -> Iterator[MagicMock]:
    with patch.object(AppLogger, "warning", autospec=True) as mock:
        yield mock
