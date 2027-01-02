import os
import sqlite3
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from instagram_publisher.cli import main
from instagram_publisher.constants import ENV_STATISTICS_API_KEY, ENV_STATISTICS_API_URL
from instagram_publisher.models import PostKind, Reply, Totals
from instagram_publisher.post_insights import PostInsights
from instagram_publisher.store import PostStore
from tests.helpers import NOW, make_post, newest, open_store


@pytest.fixture(autouse=True)
def db_path(set_env: Callable[[], Path]) -> Path:
    return set_env()


def test_stats_formats_latest_counters_and_hides_text_replies(
    db_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with open_store(db_path) as store:
        store.add_post(make_post("story", kind=PostKind.STORY))
        store.add_post(make_post("photo", kind=PostKind.POST, file_path="02.jpg", posted_at=1_800_000_100))
        store.add_post(make_post("new", file_path="03.jpg", posted_at=1_800_000_200))
        store.add_post(make_post("zero", kind=PostKind.POST, file_path="04.jpg", posted_at=1_800_000_300))
        store.save_reply(Reply("emoji", "story", "😂"))
        store.save_reply(Reply("private", "story", "secret words"))
        store.save_reply(Reply("mixed", "story", "nice 🔥"))
        store.save_reply(Reply("feed-message", "photo", "💚"))
        store.save_totals("story", "2026-01-01", Totals(12, 3, 2))
        store.save_totals("photo", "2026-01-01", Totals(11, 30, 4))
        store.save_totals("photo", "2026-01-02", Totals(None, 40, 5))
        store.save_totals("zero", "2026-01-02", Totals(0, 0, 0))
    assert main(["stats", "--offline"]) == 0
    output = capsys.readouterr().out
    assert "12 views  3 likes  2 replies  😂" in output
    assert "02.jpg  - views  40 likes  5 replies" in output
    assert "30 likes" not in output
    assert "04.jpg  0 views  0 likes  0 replies" in output
    assert "not synced yet" in output
    assert "secret words" not in output
    assert "nice" not in output
    assert "🔥" not in output
    assert "💚" not in output


@pytest.mark.usefixtures("clock")
@pytest.mark.parametrize("offline", [True, False], ids=["offline", "online"])
def test_stats_shows_the_original_post_insights_observation(
    db_path: Path,
    cli_client: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    offline: bool,
) -> None:
    observation = PostInsights(
        observed_at=datetime(2027, 1, 14, 8, 4, 5, 123456, UTC),
        reach=3026,
        saves=4,
        profile_visits=3,
        follows=0,
        reposts=2,
        average_watch_time_ms=1234,
    )
    with open_store(db_path) as store:
        store.add_post(make_post("11", kind=PostKind.POST, file_path="reel.mp4", posted_at=NOW - 86_460))
        store.add_post(make_post("12", kind=PostKind.POST, file_path="photo.jpg"))
        store.insights.save("11", observation)
        store.save_totals("11", "2027-01-15", Totals(3484, 7, 2))
        store.save_totals("12", "2027-01-15", Totals(None, 3, 0))
    cli_client.newest_posts.return_value = newest({"11": Totals(3572, 8, 3), "12": Totals(None, 3, 0)})
    monkeypatch.setenv(ENV_STATISTICS_API_URL, "https://statistics.example.invalid")
    monkeypatch.setenv(ENV_STATISTICS_API_KEY, "test-key")

    with patch("instagram_publisher.cli.Submitter", autospec=True) as submitter:
        assert main(["stats", "--offline"] if offline else ["stats"]) == 0
    if offline:
        assert cli_client.mock_calls == []
        submitter.assert_not_called()
        reel_totals = "3484 views  7 likes  2 replies"
    else:
        cli_client.newest_posts.assert_called_once_with()
        submitter.return_value.submit.assert_called_once_with()
        reel_totals = "3572 views  8 likes  3 replies"

    lines = capsys.readouterr().out.splitlines()
    reel, observed, measurements, photo = lines[-4:]
    assert observed == "  Insights observed at 2027-01-14 08:04:05.123456 UTC"
    assert reel.endswith(f"reel.mp4  {reel_totals}")
    assert measurements == (
        "    3,026 accounts reached  4 saves  3 profile visits  0 new follows from this post  "
        "2 reposts by others  1.234 s average watch time"
    )
    assert photo.endswith("photo.jpg  - views  3 likes  0 replies")


def test_unknown_account_shows_no_data(db_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with patch.object(PostStore, "stats") as stats:
        assert main(["stats", "--offline"]) == 1
    stats.assert_not_called()
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "start.bat login" in captured.err


def test_missing_path_and_legacy_database_return_one(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("DB_PATH", raising=False)
    assert main(["stats", "--offline"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "DB_PATH is not set" in captured.err
    legacy = tmp_path / "legacy.sqlite3"
    connection = sqlite3.connect(legacy)
    connection.execute(
        "CREATE TABLE posts (message_id TEXT PRIMARY KEY, session TEXT NOT NULL, file_path TEXT NOT NULL, "
        "sha256 TEXT NOT NULL, posted_at INTEGER NOT NULL)"
    )
    connection.close()
    monkeypatch.setenv("DB_PATH", str(legacy))
    assert main(["stats", "--offline"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "unknown schema" in captured.err


def test_env_file_fills_in_what_the_environment_lacks(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, env_file: Path
) -> None:
    for key in ("DB_PATH", "IG_PASSWORD"):
        monkeypatch.delenv(key)
    db_path = tmp_path / "from_file.sqlite3"
    env_file.write_text(f"DB_PATH='{db_path}'\nIG_PASSWORD='a${{b}}#c'\nIG_USERNAME=from_file\n", encoding="utf-8")
    assert main(["stats", "--offline"]) == 1
    assert db_path.exists()
    assert os.environ["IG_PASSWORD"] == "a${b}#c"
    assert os.environ["IG_USERNAME"] == "test_user"


def test_unusable_database_returns_one(db_path: Path) -> None:
    db_path.write_bytes(b"this is not a SQLite database")
    assert main(["stats", "--offline"]) == 1


def test_interruption_closes_store(db_path: Path) -> None:
    with open_store(db_path):
        pass
    with (
        patch.object(PostStore, "stats", side_effect=KeyboardInterrupt),
        patch.object(PostStore, "__exit__", autospec=True, side_effect=PostStore.__exit__) as closed,
    ):
        assert main(["stats", "--offline"]) == 130
    closed.assert_called_once()
