import sqlite3
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock, call

import pytest

from instagram_publisher.app_logger import AppLogger
from instagram_publisher.collector import Collector
from instagram_publisher.constants import (
    POST_TRACK_SECONDS,
    STORY_LIFETIME_SECONDS,
    SUBMIT_SECONDS,
)
from instagram_publisher.errors import AppError, InstagramError
from instagram_publisher.models import (
    FollowerCount,
    PostKind,
    Reply,
    Repost,
    RepostKind,
    RunDay,
    StoryCounts,
    SyncResult,
    Totals,
)
from instagram_publisher.post_insights import PostInsights
from instagram_publisher.settings import Settings
from instagram_publisher.store import PostStore
from tests.helpers import NOW, OTHER_ACCOUNT, TEST_ACCOUNT, UNLINK_POSTS, add_media, make_post, run_sql, saved_totals

DAY_SECONDS = 24 * 60 * 60


def test_follower_observations_roll_over_at_utc_midnight(
    collector: Collector, client: MagicMock, store: PostStore, clock: MagicMock
) -> None:
    midnight = NOW - NOW % DAY_SECONDS
    client.follower_count.side_effect = [10, 9, 0]
    for now in (midnight - 60, midnight - 1, midnight):
        clock.return_value = now
        collector.sync()
    assert client.follower_count.call_count == 3
    assert store.latest_followers(TEST_ACCOUNT.account_id) == FollowerCount(0, midnight)
    assert store.daily_counts(TEST_ACCOUNT.account_id, "2027-01-14") == [
        RunDay("2027-01-14", 0, 0, 0, 9),
        RunDay("2027-01-15", 0, 0, 0, 0),
    ]


def test_sync_saves_the_totals_of_stories_and_posts(collector: Collector, client: MagicMock, store: PostStore) -> None:
    add_media(store, "1")
    add_media(store, "2", PostKind.POST)
    client.post_totals.return_value = {"2": Totals(None, 5, 4), "not ours": Totals(9, 9, 9)}
    assert collector.sync() == SyncResult(synced=2, failed=0, followers=1284)
    assert saved_totals(store) == {"1": Totals(3, 1, 0), "2": Totals(None, 5, 4)}
    assert client.mock_calls[0] == ("login", (), {})


def test_sync_keeps_one_row_per_utc_day_with_the_latest_read(
    collector: Collector, client: MagicMock, store: PostStore, clock: MagicMock, tmp_path: Path
) -> None:
    add_media(store, "2", PostKind.POST)
    for now, likes in ((NOW, 1), (NOW + 60, 2), (NOW + DAY_SECONDS, 3)):
        clock.return_value = now
        client.post_totals.return_value = {"2": Totals(None, likes, 0)}
        collector.sync()
    connection = sqlite3.connect(tmp_path / "store.sqlite3")
    rows = connection.execute("SELECT media_id, day, likes FROM totals ORDER BY day").fetchall()
    connection.close()
    assert rows == [("2", "2027-01-15", 2), ("2", "2027-01-16", 3)]


def test_sync_skips_media_that_are_no_longer_tracked(collector: Collector, client: MagicMock, store: PostStore) -> None:
    add_media(store, "1", age=STORY_LIFETIME_SECONDS)
    add_media(store, "2", PostKind.POST, age=POST_TRACK_SECONDS)
    assert collector.sync() == SyncResult(synced=0, failed=0, followers=1284)
    assert saved_totals(store) == {"1": None, "2": None}
    client.story_replies.assert_not_called()
    client.story_counts.assert_not_called()
    client.post_totals.assert_not_called()


def test_sync_of_posts_does_not_read_the_inbox(collector: Collector, client: MagicMock, store: PostStore) -> None:
    add_media(store, "2", PostKind.POST)
    add_media(store, "4", PostKind.POST)
    collector.sync()
    client.story_replies.assert_not_called()
    client.post_totals.assert_called_once_with()


def test_sync_of_stories_does_not_read_the_feed(collector: Collector, client: MagicMock, store: PostStore) -> None:
    add_media(store, "1")
    add_media(store, "3")
    collector.sync()
    client.story_replies.assert_called_once_with()
    client.post_totals.assert_not_called()


def test_sync_continues_after_a_failed_story(collector: Collector, client: MagicMock, store: PostStore) -> None:
    add_media(store, "1")
    add_media(store, "3")
    add_media(store, "2", PostKind.POST)
    client.story_counts.side_effect = [InstagramError("gone"), StoryCounts(views=2, likes=0)]
    client.post_totals.return_value = {"2": Totals(7, 5, 4)}
    assert collector.sync() == SyncResult(synced=2, failed=1, followers=1284)
    assert saved_totals(store) == {"1": None, "3": Totals(2, 0, 0), "2": Totals(7, 5, 4)}


def test_sync_stores_only_replies_to_own_posts(collector: Collector, client: MagicMock, store: PostStore) -> None:
    add_media(store, "1")
    client.story_replies.return_value = [Reply("M1", "1", "hello"), Reply("M2", "elsewhere", "private")]
    collector.sync()
    # The inbox still holds the first reply at the next read.
    assert collector.sync() == SyncResult(synced=1, failed=0, followers=1284)
    (entry,) = store.stats()
    assert entry.reply_texts == ("hello",)
    assert entry.totals == Totals(3, 1, 1)


def test_sync_continues_after_a_failed_inbox(
    collector: Collector, client: MagicMock, store: PostStore, capsys: pytest.CaptureFixture[str]
) -> None:
    AppLogger.configure("WARNING")
    add_media(store, "1")
    store.save_reply(Reply("M1", "1", "private words"))
    client.story_replies.side_effect = InstagramError("no answer")
    assert collector.sync() == SyncResult(synced=1, failed=0, followers=1284)
    assert saved_totals(store) == {"1": Totals(3, 1, 1)}
    log = capsys.readouterr().err
    assert "no answer" in log
    assert "private" not in log


def test_sync_counts_missing_posts_as_failed(collector: Collector, client: MagicMock, store: PostStore) -> None:
    add_media(store, "2", PostKind.POST)
    add_media(store, "4", PostKind.POST)
    client.post_totals.return_value = {"4": Totals(7, 5, 4)}
    assert collector.sync() == SyncResult(synced=1, failed=1, followers=1284)
    assert saved_totals(store) == {"2": None, "4": Totals(7, 5, 4)}


def test_sync_counts_all_posts_as_failed_without_the_feed(
    collector: Collector, client: MagicMock, store: PostStore
) -> None:
    add_media(store, "1")
    add_media(store, "2", PostKind.POST)
    add_media(store, "4", PostKind.POST)
    client.post_totals.side_effect = InstagramError("no answer")
    assert collector.sync() == SyncResult(synced=1, failed=2, followers=1284)
    assert saved_totals(store) == {"1": Totals(3, 1, 0), "2": None, "4": None}


def test_sync_stops_when_the_login_fails(collector: Collector, client: MagicMock, store: PostStore) -> None:
    add_media(store, "1")
    client.login.side_effect = InstagramError("IG_PASSWORD is wrong")
    with pytest.raises(InstagramError, match="IG_PASSWORD"):
        collector.sync()
    client.story_counts.assert_not_called()


def test_sync_after_a_rename_updates_the_earlier_media_of_the_account(
    collector: Collector, client: MagicMock, store: PostStore
) -> None:
    add_media(store, "1")
    add_media(store, "2", PostKind.POST)
    store.add_post(make_post("3", OTHER_ACCOUNT))
    renamed = replace(TEST_ACCOUNT, username="new_name")
    client.verified_account = renamed
    client.post_totals.return_value = {"2": Totals(None, 5, 4)}
    assert collector.sync() == SyncResult(synced=2, failed=0, followers=1284)
    assert saved_totals(store) == {"1": Totals(3, 1, 0), "2": Totals(None, 5, 4), "3": None}
    assert store.history.find("new_name") == renamed


def test_unlinked_posts_stop_sync_before_the_login(
    collector: Collector, client: MagicMock, store: PostStore, tmp_path: Path
) -> None:
    add_media(store, "1")
    run_sql(tmp_path / "store.sqlite3", UNLINK_POSTS)
    with pytest.raises(AppError, match="'test_user'.*link-history"):
        collector.sync()
    assert client.mock_calls == []


def test_post_insights_rotate_through_the_live_feed_across_restart(
    collector: Collector, client: MagicMock, store: PostStore, settings: Settings, clock: MagicMock, tmp_path: Path
) -> None:
    for age, media_id in enumerate(("11", "12", "13", "14", "15")):
        add_media(store, media_id, PostKind.POST, age)
    reading = PostInsights(observed_at=datetime.fromtimestamp(NOW + 0.125, UTC), saves=0)
    totals = Totals(7, 5, 4)
    client.post_totals.return_value = dict.fromkeys(("11", "12", "13", "14", "15"), totals)

    def read(_media_id: str) -> PostInsights:
        assert saved_totals(store) == dict.fromkeys(client.post_totals.return_value, totals)
        return reading

    client.post_insights.side_effect = read
    expected = SyncResult(synced=5, failed=0, followers=1284)
    assert collector.sync() == expected
    assert client.post_insights.call_args_list == [call("11"), call("12")]

    clock.return_value = NOW + 600
    with PostStore(tmp_path / "store.sqlite3") as reopened:
        restarted = Collector(client, reopened, settings)
        assert restarted.sync() == expected
        assert restarted.sync() == expected
        assert restarted.sync() == expected
        assert client.post_insights.call_args_list == [call("11"), call("12"), call("13"), call("14"), call("15")]
        assert all(entry.insights == reading for entry in reopened.stats(TEST_ACCOUNT.account_id))

        clock.return_value = NOW + SUBMIT_SECONDS - 1
        restarted.sync()
        assert client.post_insights.call_count == 5
        clock.return_value = NOW + SUBMIT_SECONDS
        restarted.sync()
        assert client.post_insights.call_args_list[-2:] == [call("11"), call("12")]
        assert client.post_insights.call_count == 7
    assert client.post_totals.call_count == 6


def test_post_insights_require_a_matched_live_post_of_the_confirmed_account(
    collector: Collector, client: MagicMock, store: PostStore
) -> None:
    add_media(store, "11", PostKind.POST, age=60)
    add_media(store, "12", PostKind.POST, age=POST_TRACK_SECONDS)
    add_media(store, "13", PostKind.POST)
    add_media(store, "14")
    add_media(store, "invalid_pk", PostKind.POST)
    store.add_post(make_post("15", OTHER_ACCOUNT, PostKind.POST))
    store.save_repost(Repost(TEST_ACCOUNT.account_id, RepostKind.REPOST, "16", NOW))
    client.verified_account = replace(TEST_ACCOUNT, username="new_name")
    client.post_totals.return_value = dict.fromkeys(("11", "12", "14", "15", "16", "invalid_pk"), Totals(7, 5, 4))

    assert collector.sync() == SyncResult(synced=3, failed=1, followers=1284)
    client.post_insights.assert_called_once_with("11")
    assert store.insights.last_attempt("11") == NOW
    excluded = ("12", "13", "14", "15", "16", "invalid_pk")
    assert all(store.insights.last_attempt(media_id) is None for media_id in excluded)
    assert store.history.find("new_name") == client.verified_account

    client.verified_account = OTHER_ACCOUNT
    assert collector.sync() == SyncResult(synced=1, failed=0, followers=1284)
    assert client.post_insights.call_args_list == [call("11"), call("15")]
    assert store.insights.last_attempt("15") == NOW


def test_post_insights_claim_is_committed_before_the_network_read(
    collector: Collector, client: MagicMock, store: PostStore, settings: Settings, tmp_path: Path
) -> None:
    add_media(store, "11", PostKind.POST)
    client.post_totals.return_value = {"11": Totals(7, 5, 4)}

    def concurrent_sync(media_id: str) -> None:
        client.post_insights.side_effect = AssertionError("Another refresh requested the already claimed post")
        with PostStore(tmp_path / "store.sqlite3") as other:
            assert other.insights.last_attempt(media_id) == NOW
            assert Collector(client, other, settings).sync() == SyncResult(synced=1, failed=0, followers=1284)

    client.post_insights.side_effect = concurrent_sync
    assert collector.sync() == SyncResult(synced=1, failed=0, followers=1284)
    client.post_insights.assert_called_once_with("11")


def test_failed_post_insights_stop_the_round_and_keep_the_previous_observation(
    collector: Collector, client: MagicMock, store: PostStore, capsys: pytest.CaptureFixture[str]
) -> None:
    AppLogger.configure("DEBUG")
    add_media(store, "11", PostKind.POST)
    add_media(store, "12", PostKind.POST, age=1)
    add_media(store, "13", PostKind.POST, age=2)
    reading = PostInsights(observed_at=datetime.fromtimestamp(NOW - SUBMIT_SECONDS, UTC), saves=4)
    store.insights.save("11", reading)
    client.post_totals.return_value = {"11": Totals(7, 5, 4), "12": Totals(11, 6, 2), "13": Totals(3, 2, 1)}
    newest = PostInsights(observed_at=datetime.fromtimestamp(NOW, UTC), reach=3)
    client.post_insights.side_effect = [InstagramError("private error text"), None, newest]

    expected = SyncResult(synced=3, failed=0, followers=1284)
    assert collector.sync() == expected
    client.post_insights.assert_called_once_with("11")
    assert store.insights.last_attempt("11") == NOW
    assert store.insights.last_attempt("12") is None

    assert collector.sync() == expected
    assert client.post_insights.call_args_list == [call("11"), call("12"), call("13")]
    assert {entry.post.media_id: entry.insights for entry in store.stats()} == {"11": reading, "12": None, "13": newest}
    assert saved_totals(store) == client.post_totals.return_value
    log = capsys.readouterr().err
    assert "Post insights unavailable" in log
    assert "private error text" not in log
