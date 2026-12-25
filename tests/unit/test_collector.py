import sqlite3
from pathlib import Path
from unittest.mock import MagicMock, call

import pytest

from instagram_publisher.app_logger import AppLogger
from instagram_publisher.collector import Collector
from instagram_publisher.constants import (
    MAX_WAIT_SECONDS,
    POLL_SECONDS,
    POST_TRACK_SECONDS,
    STORY_LIFETIME_SECONDS,
    SUBMIT_SECONDS,
)
from instagram_publisher.errors import InstagramError, SubmitError
from instagram_publisher.instagram_client import InstagramClient
from instagram_publisher.models import InstagramRun, PostKind, Reply, StoryCounts, SyncResult, Totals
from instagram_publisher.settings import Settings
from instagram_publisher.store import PostStore
from instagram_publisher.submitter import Submitter
from tests.helpers import NOW, make_post

DAY_SECONDS = 24 * 60 * 60


@pytest.fixture(autouse=True)
def clock(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    mock = MagicMock(return_value=NOW)
    monkeypatch.setattr("instagram_publisher.collector.time.time", mock)
    return mock


@pytest.fixture
def sleep(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    mock = MagicMock(return_value=None)
    monkeypatch.setattr("instagram_publisher.collector.time.sleep", mock)
    return mock


@pytest.fixture
def client() -> MagicMock:
    mock = MagicMock(spec=InstagramClient)
    mock.story_replies.return_value = []
    mock.story_counts.return_value = StoryCounts(views=3, likes=1)
    mock.post_totals.return_value = {}
    return mock


@pytest.fixture
def collector(client: MagicMock, store: PostStore, settings: Settings) -> Collector:
    return Collector(client, store, settings)


def _add(store: PostStore, media_id: str, kind: PostKind = PostKind.STORY, age: int = 0) -> None:
    store.add_post(make_post(media_id, "test_user", kind, f"{media_id}.jpg", posted_at=NOW - age))


def _saved(store: PostStore) -> dict[str, Totals | None]:
    return {entry.post.media_id: entry.totals for entry in store.stats()}


def test_sync_saves_the_totals_of_stories_and_posts(collector: Collector, client: MagicMock, store: PostStore) -> None:
    _add(store, "1")
    _add(store, "2", PostKind.POST)
    client.post_totals.return_value = {"2": Totals(None, 5, 4), "not ours": Totals(9, 9, 9)}
    assert collector.sync() == SyncResult(synced=2, failed=0)
    assert _saved(store) == {"1": Totals(3, 1, 0), "2": Totals(None, 5, 4)}
    assert client.mock_calls[0] == ("login", (), {})


def test_sync_keeps_one_row_per_utc_day_with_the_latest_read(
    collector: Collector, client: MagicMock, store: PostStore, clock: MagicMock, tmp_path: Path
) -> None:
    _add(store, "2", PostKind.POST)
    for now, likes in ((NOW, 1), (NOW + 60, 2), (NOW + DAY_SECONDS, 3)):
        clock.return_value = now
        client.post_totals.return_value = {"2": Totals(None, likes, 0)}
        collector.sync()
    connection = sqlite3.connect(tmp_path / "store.sqlite3")
    rows = connection.execute("SELECT media_id, day, likes FROM totals ORDER BY day").fetchall()
    connection.close()
    assert rows == [("2", "2027-01-15", 2), ("2", "2027-01-16", 3)]


def test_sync_skips_media_that_are_no_longer_tracked(collector: Collector, client: MagicMock, store: PostStore) -> None:
    _add(store, "1", age=STORY_LIFETIME_SECONDS)
    _add(store, "2", PostKind.POST, age=POST_TRACK_SECONDS)
    assert collector.sync() == SyncResult(synced=0, failed=0)
    assert _saved(store) == {"1": None, "2": None}
    client.story_replies.assert_not_called()
    client.story_counts.assert_not_called()
    client.post_totals.assert_not_called()


def test_sync_of_posts_does_not_read_the_inbox(collector: Collector, client: MagicMock, store: PostStore) -> None:
    _add(store, "2", PostKind.POST)
    _add(store, "4", PostKind.POST)
    collector.sync()
    client.story_replies.assert_not_called()
    client.post_totals.assert_called_once_with()


def test_sync_of_stories_does_not_read_the_feed(collector: Collector, client: MagicMock, store: PostStore) -> None:
    _add(store, "1")
    _add(store, "3")
    collector.sync()
    client.story_replies.assert_called_once_with()
    client.post_totals.assert_not_called()


def test_sync_continues_after_a_failed_story(collector: Collector, client: MagicMock, store: PostStore) -> None:
    _add(store, "1")
    _add(store, "3")
    _add(store, "2", PostKind.POST)
    client.story_counts.side_effect = [InstagramError("gone"), StoryCounts(views=2, likes=0)]
    client.post_totals.return_value = {"2": Totals(7, 5, 4)}
    assert collector.sync() == SyncResult(synced=2, failed=1)
    assert _saved(store) == {"1": None, "3": Totals(2, 0, 0), "2": Totals(7, 5, 4)}


def test_sync_stores_only_replies_to_own_posts(collector: Collector, client: MagicMock, store: PostStore) -> None:
    _add(store, "1")
    client.story_replies.return_value = [Reply("M1", "1", "hello"), Reply("M2", "elsewhere", "private")]
    collector.sync()
    # The inbox still holds the first reply at the next read.
    assert collector.sync() == SyncResult(synced=1, failed=0)
    (entry,) = store.stats()
    assert entry.reply_texts == ("hello",)
    assert entry.totals == Totals(3, 1, 1)


def test_sync_continues_after_a_failed_inbox(
    collector: Collector, client: MagicMock, store: PostStore, capsys: pytest.CaptureFixture[str]
) -> None:
    AppLogger.configure("WARNING")
    _add(store, "1")
    store.save_reply(Reply("M1", "1", "private words"))
    client.story_replies.side_effect = InstagramError("no answer")
    assert collector.sync() == SyncResult(synced=1, failed=0)
    assert _saved(store) == {"1": Totals(3, 1, 1)}
    log = capsys.readouterr().err
    assert "no answer" in log
    assert "private" not in log


def test_sync_counts_missing_posts_as_failed(collector: Collector, client: MagicMock, store: PostStore) -> None:
    _add(store, "2", PostKind.POST)
    _add(store, "4", PostKind.POST)
    client.post_totals.return_value = {"4": Totals(7, 5, 4)}
    assert collector.sync() == SyncResult(synced=1, failed=1)
    assert _saved(store) == {"2": None, "4": Totals(7, 5, 4)}


def test_sync_counts_all_posts_as_failed_without_the_feed(
    collector: Collector, client: MagicMock, store: PostStore
) -> None:
    _add(store, "1")
    _add(store, "2", PostKind.POST)
    _add(store, "4", PostKind.POST)
    client.post_totals.side_effect = InstagramError("no answer")
    assert collector.sync() == SyncResult(synced=1, failed=2)
    assert _saved(store) == {"1": Totals(3, 1, 0), "2": None, "4": None}


def test_sync_stops_when_the_login_fails(collector: Collector, client: MagicMock, store: PostStore) -> None:
    _add(store, "1")
    client.login.side_effect = InstagramError("IG_PASSWORD is wrong")
    with pytest.raises(InstagramError, match="IG_PASSWORD"):
        collector.sync()
    client.story_counts.assert_not_called()


def test_listen_waits_and_syncs_again_after_an_instagram_error(
    collector: Collector, client: MagicMock, store: PostStore, sleep: MagicMock, capsys: pytest.CaptureFixture[str]
) -> None:
    AppLogger.configure("INFO")
    _add(store, "1")
    client.login.side_effect = [InstagramError("no answer"), "test_user", KeyboardInterrupt]
    with pytest.raises(KeyboardInterrupt):
        collector.listen()
    assert _saved(store) == {"1": Totals(3, 1, 0)}
    # One full wait after the failed round and one after the successful round.
    assert sleep.mock_calls == [call(MAX_WAIT_SECONDS)] * (2 * POLL_SECONDS // MAX_WAIT_SECONDS)
    log = capsys.readouterr().err
    assert "Not synced, next attempt in 15 minutes" in log
    assert "no answer" in log
    assert '"synced": 1, "failed": 0' in log


def test_listen_can_be_interrupted_while_it_waits(collector: Collector, client: MagicMock, sleep: MagicMock) -> None:
    sleep.side_effect = KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        collector.listen()
    client.login.assert_called_once_with()


@pytest.fixture
def submitter() -> MagicMock:
    mock = MagicMock(spec=Submitter)
    mock.submit.return_value = InstagramRun("2027-01-15T08:00:00+00:00", [], [])
    return mock


@pytest.fixture
def waited(monkeypatch: pytest.MonkeyPatch, sleep: MagicMock) -> list[int]:
    """The seconds waited so far; the clock moves only while the collector waits."""
    seconds = [0]

    def wait(duration: int) -> None:
        seconds[0] += duration

    sleep.side_effect = wait
    monkeypatch.setattr("instagram_publisher.collector.time.monotonic", lambda: 1000.0 + seconds[0])
    return seconds


def test_listen_submits_after_the_first_sync_and_then_hourly(
    client: MagicMock, store: PostStore, settings: Settings, submitter: MagicMock, sleep: MagicMock, waited: list[int]
) -> None:
    submitted: list[tuple[int, int]] = []
    result = submitter.submit.return_value

    def submit() -> InstagramRun:
        submitted.append((waited[0], client.login.call_count))
        assert isinstance(result, InstagramRun)
        return result

    submitter.submit.side_effect = submit
    client.login.side_effect = ["test_user"] * 9 + [KeyboardInterrupt]
    with pytest.raises(KeyboardInterrupt):
        Collector(client, store, settings, submitter).listen()
    assert [seconds for seconds, _ in submitted] == [0, SUBMIT_SECONDS, 2 * SUBMIT_SECONDS]
    assert submitted[0][1] == 1
    # Submitting does not lengthen the single waits, between which Windows delivers Ctrl-C.
    assert {wait.args for wait in sleep.call_args_list} == {(MAX_WAIT_SECONDS,)}


@pytest.mark.usefixtures("waited")
def test_failed_submit_does_not_stop_listen(
    client: MagicMock, store: PostStore, settings: Settings, submitter: MagicMock, capsys: pytest.CaptureFixture[str]
) -> None:
    AppLogger.configure("INFO")
    submitter.submit.side_effect = SubmitError("API down")
    client.login.side_effect = ["test_user", "test_user", KeyboardInterrupt]
    with pytest.raises(KeyboardInterrupt):
        Collector(client, store, settings, submitter).listen()
    # Not repeated before the hour is over.
    submitter.submit.assert_called_once_with()
    assert client.login.call_count == 3
    log = capsys.readouterr().err
    assert "API down" in log
    assert "Statistics submitted" not in log


@pytest.mark.usefixtures("waited")
def test_listen_without_a_submitter_says_so_once(
    collector: Collector, client: MagicMock, capsys: pytest.CaptureFixture[str]
) -> None:
    AppLogger.configure("INFO")
    client.login.side_effect = ["test_user", "test_user", KeyboardInterrupt]
    with pytest.raises(KeyboardInterrupt):
        collector.listen()
    log = capsys.readouterr().err
    assert log.count("nothing will be submitted") == 1
    assert "Statistics submitted" not in log
