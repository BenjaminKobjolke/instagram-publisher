import sqlite3
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from instagram_publisher.constants import POST_TRACK_SECONDS, STORY_LIFETIME_SECONDS
from instagram_publisher.errors import AppError
from instagram_publisher.models import PostKind, Reply, RunDay, Totals
from instagram_publisher.store import PostStore
from tests.helpers import NOW, make_post


@pytest.mark.parametrize(
    ("kind", "lifetime"),
    [(PostKind.STORY, STORY_LIFETIME_SECONDS), (PostKind.POST, POST_TRACK_SECONDS)],
)
def test_live_posts_use_each_kind_cutoff_and_sort_together(store: PostStore, kind: PostKind, lifetime: int) -> None:
    store.add_post(make_post("outside", kind=kind, posted_at=NOW - lifetime - 1))
    store.add_post(make_post("cutoff", kind=kind, posted_at=NOW - lifetime))
    store.add_post(make_post("inside", kind=kind, posted_at=NOW - lifetime + 1))
    store.add_post(make_post("other-account", account="other"))
    assert [post.media_id for post in store.live_posts("test", NOW)] == ["inside"]


def test_live_posts_keep_oldest_first_for_mixed_kinds(store: PostStore) -> None:
    store.add_post(make_post("later", kind=PostKind.POST, posted_at=NOW + 1))
    store.add_post(make_post("earlier", kind=PostKind.STORY, posted_at=NOW - 1))
    assert [post.media_id for post in store.live_posts("test", NOW + 100)] == ["earlier", "later"]


def test_equal_timestamps_keep_insertion_order(store: PostStore) -> None:
    store.add_post(make_post("ZZZ"))
    store.add_post(make_post("AAA"))
    assert [post.media_id for post in store.live_posts("test", NOW)] == ["ZZZ", "AAA"]
    assert [entry.post.media_id for entry in store.stats()] == ["ZZZ", "AAA"]


def test_posts_survive_reopening_and_restore_enum(tmp_path: Path) -> None:
    path = tmp_path / "posts.sqlite3"
    with PostStore(path) as first:
        first.add_post(make_post(kind=PostKind.POST))
    with PostStore(path) as second:
        post = second.live_posts("test", NOW)[0]
    assert post == make_post(kind=PostKind.POST)
    assert post.kind is PostKind.POST
    assert post.kind.lifetime_seconds == POST_TRACK_SECONDS


def test_duplicate_posts_keep_primary_key_error(store: PostStore) -> None:
    store.add_post(make_post())
    with pytest.raises(sqlite3.IntegrityError):
        store.add_post(make_post())


def test_replies_are_deduplicated_counted_and_stable(store: PostStore) -> None:
    store.add_post(make_post())
    assert store.save_reply(Reply("R1", "AAA", "😂"))
    assert store.save_reply(Reply("R2", "AAA", "secret words"))
    assert not store.save_reply(Reply("R1", "AAA", "duplicate"))
    assert not store.save_reply(Reply("R3", "missing", "ignored"))
    assert store.count_replies("AAA") == 2
    assert store.count_replies("missing") == 0
    assert store.stats()[0].reply_texts == ("😂", "secret words")


def test_stats_use_latest_cumulative_snapshot_and_distinguish_missing_null_zero(store: PostStore) -> None:
    store.add_post(make_post("AAA"))
    store.add_post(make_post("BBB", account="other", kind=PostKind.POST, posted_at=NOW + 1))
    store.add_post(make_post("CCC", posted_at=NOW + 2))
    store.save_totals("AAA", "2026-01-03", Totals(7, 4, 2))
    store.save_totals("AAA", "2026-01-01", Totals(2, 1, 0))
    store.save_totals("AAA", "2026-01-03", Totals(None, 0, 0))
    store.save_totals("BBB", "2026-01-02", Totals(0, 0, 0))
    results = store.stats()
    assert [entry.post.media_id for entry in results] == ["AAA", "BBB", "CCC"]
    assert results[0].totals == Totals(None, 0, 0)
    assert results[1].totals == Totals(0, 0, 0)
    assert results[2].totals is None
    assert [entry.post.media_id for entry in store.stats("test")] == ["AAA", "CCC"]


def test_totals_reject_bad_dates_and_orphans(store: PostStore) -> None:
    store.add_post(make_post())
    with pytest.raises(ValueError):
        store.save_totals("AAA", "2026-1-01", Totals(1, 2, 3))
    with pytest.raises(sqlite3.IntegrityError):
        store.save_totals("missing", "2026-01-01", Totals(1, 2, 3))


def test_daily_counts_are_the_gains_between_days(store: PostStore) -> None:
    store.add_post(make_post())
    store.save_totals("AAA", "2026-01-01", Totals(5, 1, 0))
    store.save_totals("AAA", "2026-01-02", Totals(8, 1, 2))
    store.save_totals("AAA", "2026-01-04", Totals(9, 3, 2))
    assert store.daily_counts("test", "2026-01-01") == [
        RunDay("2026-01-01", 5, 1, 0),
        RunDay("2026-01-02", 3, 0, 2),
        RunDay("2026-01-04", 1, 2, 0),
    ]


def test_daily_counts_are_never_negative_and_unknown_views_count_as_zero(store: PostStore) -> None:
    store.add_post(make_post("AAA"))
    store.add_post(make_post("PHOTO", kind=PostKind.POST))
    store.save_totals("AAA", "2026-01-01", Totals(5, 3, 1))
    store.save_totals("AAA", "2026-01-02", Totals(4, 2, 0))
    store.save_totals("PHOTO", "2026-01-02", Totals(None, 1, 0))
    # The loss of one post must not reduce the gain of another.
    assert store.daily_counts("test", "2026-01-02") == [RunDay("2026-01-02", 0, 1, 0)]


def test_daily_counts_do_not_recount_totals_from_before_the_limit(store: PostStore) -> None:
    store.add_post(make_post())
    store.save_totals("AAA", "2026-01-01", Totals(100, 10, 5))
    store.save_totals("AAA", "2026-01-02", Totals(101, 12, 5))
    assert store.daily_counts("test", "2026-01-02") == [RunDay("2026-01-02", 1, 2, 0)]


def test_daily_counts_add_up_the_posts_of_one_account(store: PostStore) -> None:
    for media_id, account in (("AAA", "test"), ("BBB", "test"), ("CCC", "other")):
        store.add_post(make_post(media_id, account=account))
        store.save_totals(media_id, "2026-01-01", Totals(1, 2, 3))
    assert store.daily_counts("test", "2026-01-01") == [RunDay("2026-01-01", 2, 4, 6)]


@pytest.mark.parametrize("metric", ["views", "likes", "replies"])
@pytest.mark.parametrize(
    ("readings", "gains"),
    [((100, 0, 100, 105), (100, 0, 0, 5)), ((100, 60, 80, 110), (100, 0, 0, 10))],
)
def test_daily_counts_only_count_above_the_highest_earlier_value(
    store: PostStore, metric: str, readings: tuple[int, ...], gains: tuple[int, ...]
) -> None:
    zeros = {"views": 0, "likes": 0, "replies": 0}
    days = [f"2026-01-0{number}" for number in range(1, 5)]
    store.add_post(make_post())
    for day, reading in zip(days, readings, strict=True):
        store.save_totals("AAA", day, Totals(**(zeros | {metric: reading})))
    assert store.daily_counts("test", days[0]) == [
        RunDay(day, **(zeros | {metric: gain})) for day, gain in zip(days, gains, strict=True)
    ]


def test_daily_counts_compare_with_a_peak_from_before_the_limit(store: PostStore) -> None:
    store.add_post(make_post())
    # Saved out of order and with gaps: only the dates decide what is earlier.
    store.save_totals("AAA", "2026-03-05", Totals(103, 13, 9))
    store.save_totals("AAA", "2026-03-01", Totals(100, 10, 5))
    store.save_totals("AAA", "2026-01-01", Totals(100, 10, 5))
    store.save_totals("AAA", "2026-02-27", Totals(0, 4, 0))
    assert store.daily_counts("test", "2026-03-01") == [
        RunDay("2026-03-01", 0, 0, 0),
        RunDay("2026-03-05", 3, 3, 4),
    ]


def test_daily_counts_keep_a_peak_per_metric_and_post(store: PostStore) -> None:
    for media_id, account in (("AAA", "test"), ("BBB", "test"), ("CCC", "other")):
        store.add_post(make_post(media_id, account=account))
    store.save_totals("AAA", "2026-01-01", Totals(100, 1, 0))
    store.save_totals("AAA", "2026-01-02", Totals(50, 20, 0))
    store.save_totals("AAA", "2026-01-03", Totals(90, 10, 7))
    store.save_totals("AAA", "2026-01-04", Totals(101, 22, 8))
    store.save_totals("BBB", "2026-01-03", Totals(2, 1, 1))
    store.save_totals("BBB", "2026-01-04", Totals(5, 1, 0))
    store.save_totals("CCC", "2026-01-01", Totals(900, 900, 900))
    store.save_totals("CCC", "2026-01-04", Totals(999, 999, 999))
    assert store.daily_counts("test", "2026-01-01") == [
        RunDay("2026-01-01", 100, 1, 0),
        RunDay("2026-01-02", 0, 19, 0),
        RunDay("2026-01-03", 2, 1, 8),
        RunDay("2026-01-04", 4, 2, 1),
    ]


@pytest.mark.parametrize(
    ("views", "gains"),
    [((None, None, None), (0, 0, 0)), ((None, 4, 6), (0, 4, 2)), ((10, None, 12), (10, 0, 2))],
)
def test_daily_counts_treat_unknown_views_as_zero_without_losing_the_peak(
    store: PostStore, views: tuple[int | None, ...], gains: tuple[int, ...]
) -> None:
    store.add_post(make_post())
    for number, value in enumerate(views, start=1):
        store.save_totals("AAA", f"2026-01-0{number}", Totals(value, 0, 0))
        assert store.stats()[0].totals == Totals(value, 0, 0)
    assert [day.views for day in store.daily_counts("test", "2026-01-01")] == list(gains)


def test_daily_counts_forget_a_peak_replaced_on_the_same_day(store: PostStore) -> None:
    store.add_post(make_post())
    store.save_totals("AAA", "2026-01-01", Totals(100, 0, 0))
    store.save_totals("AAA", "2026-01-01", Totals(40, 0, 0))
    store.save_totals("AAA", "2026-01-02", Totals(100, 0, 0))
    assert store.daily_counts("test", "2026-01-01") == [
        RunDay("2026-01-01", 40, 0, 0),
        RunDay("2026-01-02", 60, 0, 0),
    ]


def test_connection_closes_on_exit_and_on_failed_initialization(tmp_path: Path) -> None:
    with PostStore(tmp_path / "exit.sqlite3") as opened:
        pass
    with pytest.raises(sqlite3.ProgrammingError):
        opened.stats()

    connection = MagicMock(spec=sqlite3.Connection)
    connection.executescript.side_effect = sqlite3.DatabaseError("broken")
    connection.execute.return_value.fetchall.return_value = []
    with (
        patch("instagram_publisher.store.sqlite3.connect", return_value=connection),
        pytest.raises(sqlite3.DatabaseError),
    ):
        PostStore(tmp_path / "failed.sqlite3")
    connection.close.assert_called_once_with()


def test_legacy_schema_is_rejected_without_changing_data(tmp_path: Path) -> None:
    path = tmp_path / "legacy.sqlite3"
    connection = sqlite3.connect(path)
    connection.executescript(
        "CREATE TABLE posts (message_id TEXT PRIMARY KEY, session TEXT NOT NULL, file_path TEXT NOT NULL, "
        "sha256 TEXT NOT NULL, posted_at INTEGER NOT NULL); INSERT INTO posts VALUES ('kept', 'test', 'x', 'h', 1);"
    )
    connection.close()
    before = sqlite3.connect(path).execute("SELECT name, sql FROM sqlite_master ORDER BY name").fetchall()
    with pytest.raises(AppError, match="new DB_PATH"):
        PostStore(path)
    connection = sqlite3.connect(path)
    after = connection.execute("SELECT name, sql FROM sqlite_master ORDER BY name").fetchall()
    row = connection.execute("SELECT message_id FROM posts").fetchone()
    connection.close()
    assert after == before
    assert row == ("kept",)
