import sqlite3
from dataclasses import replace
from pathlib import Path

import pytest

from instagram_publisher.constants import POST_TRACK_SECONDS, STORY_LIFETIME_SECONDS
from instagram_publisher.models import AccountIdentity, PostKind, Reply, Repost, RepostKind, RunDay, Totals
from instagram_publisher.store import PostStore
from tests.helpers import NOW, OTHER_ACCOUNT, TEST_ACCOUNT, make_post, open_store


@pytest.mark.parametrize(
    ("kind", "lifetime"),
    [(PostKind.STORY, STORY_LIFETIME_SECONDS), (PostKind.POST, POST_TRACK_SECONDS)],
)
def test_live_posts_use_each_kind_cutoff_and_sort_together(store: PostStore, kind: PostKind, lifetime: int) -> None:
    store.add_post(make_post("outside", kind=kind, posted_at=NOW - lifetime - 1))
    store.add_post(make_post("cutoff", kind=kind, posted_at=NOW - lifetime))
    store.add_post(make_post("inside", kind=kind, posted_at=NOW - lifetime + 1))
    store.add_post(make_post("other-account", account=OTHER_ACCOUNT))
    assert [post.media_id for post in store.live_posts(TEST_ACCOUNT.account_id, NOW)] == ["inside"]


def test_live_posts_keep_oldest_first_for_mixed_kinds(store: PostStore) -> None:
    store.add_post(make_post("later", kind=PostKind.POST, posted_at=NOW + 1))
    store.add_post(make_post("earlier", kind=PostKind.STORY, posted_at=NOW - 1))
    assert [post.media_id for post in store.live_posts(TEST_ACCOUNT.account_id, NOW + 100)] == ["earlier", "later"]


def test_equal_timestamps_keep_insertion_order(store: PostStore) -> None:
    store.add_post(make_post("ZZZ"))
    store.add_post(make_post("AAA"))
    assert [post.media_id for post in store.live_posts(TEST_ACCOUNT.account_id, NOW)] == ["ZZZ", "AAA"]
    assert [entry.post.media_id for entry in store.stats()] == ["ZZZ", "AAA"]


def test_posts_survive_reopening_and_restore_enum(tmp_path: Path) -> None:
    path = tmp_path / "posts.sqlite3"
    with open_store(path) as first:
        first.add_post(make_post(kind=PostKind.POST))
    with PostStore(path) as second:
        post = second.live_posts(TEST_ACCOUNT.account_id, NOW)[0]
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
    store.add_post(make_post("BBB", account=OTHER_ACCOUNT, kind=PostKind.POST, posted_at=NOW + 1))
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
    assert [entry.post.media_id for entry in store.stats(TEST_ACCOUNT.account_id)] == ["AAA", "CCC"]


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
    assert store.daily_counts(TEST_ACCOUNT.account_id, "2026-01-01") == [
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
    assert store.daily_counts(TEST_ACCOUNT.account_id, "2026-01-02") == [RunDay("2026-01-02", 0, 1, 0)]


def test_daily_counts_do_not_recount_totals_from_before_the_limit(store: PostStore) -> None:
    store.add_post(make_post())
    store.save_totals("AAA", "2026-01-01", Totals(100, 10, 5))
    store.save_totals("AAA", "2026-01-02", Totals(101, 12, 5))
    assert store.daily_counts(TEST_ACCOUNT.account_id, "2026-01-02") == [RunDay("2026-01-02", 1, 2, 0)]


def test_daily_counts_add_up_the_posts_of_one_account(store: PostStore) -> None:
    for media_id, account in (("AAA", TEST_ACCOUNT), ("BBB", TEST_ACCOUNT), ("CCC", OTHER_ACCOUNT)):
        store.add_post(make_post(media_id, account=account))
        store.save_totals(media_id, "2026-01-01", Totals(1, 2, 3))
    assert store.daily_counts(TEST_ACCOUNT.account_id, "2026-01-01") == [RunDay("2026-01-01", 2, 4, 6)]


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
    assert store.daily_counts(TEST_ACCOUNT.account_id, days[0]) == [
        RunDay(day, **(zeros | {metric: gain})) for day, gain in zip(days, gains, strict=True)
    ]


def test_daily_counts_compare_with_a_peak_from_before_the_limit(store: PostStore) -> None:
    store.add_post(make_post())
    # Saved out of order and with gaps: only the dates decide what is earlier.
    store.save_totals("AAA", "2026-03-05", Totals(103, 13, 9))
    store.save_totals("AAA", "2026-03-01", Totals(100, 10, 5))
    store.save_totals("AAA", "2026-01-01", Totals(100, 10, 5))
    store.save_totals("AAA", "2026-02-27", Totals(0, 4, 0))
    assert store.daily_counts(TEST_ACCOUNT.account_id, "2026-03-01") == [
        RunDay("2026-03-01", 0, 0, 0),
        RunDay("2026-03-05", 3, 3, 4),
    ]


def test_daily_counts_keep_a_peak_per_metric_and_post(store: PostStore) -> None:
    for media_id, account in (("AAA", TEST_ACCOUNT), ("BBB", TEST_ACCOUNT), ("CCC", OTHER_ACCOUNT)):
        store.add_post(make_post(media_id, account=account))
    store.save_totals("AAA", "2026-01-01", Totals(100, 1, 0))
    store.save_totals("AAA", "2026-01-02", Totals(50, 20, 0))
    store.save_totals("AAA", "2026-01-03", Totals(90, 10, 7))
    store.save_totals("AAA", "2026-01-04", Totals(101, 22, 8))
    store.save_totals("BBB", "2026-01-03", Totals(2, 1, 1))
    store.save_totals("BBB", "2026-01-04", Totals(5, 1, 0))
    store.save_totals("CCC", "2026-01-01", Totals(900, 900, 900))
    store.save_totals("CCC", "2026-01-04", Totals(999, 999, 999))
    assert store.daily_counts(TEST_ACCOUNT.account_id, "2026-01-01") == [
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
    assert [day.views for day in store.daily_counts(TEST_ACCOUNT.account_id, "2026-01-01")] == list(gains)


def test_daily_counts_forget_a_peak_replaced_on_the_same_day(store: PostStore) -> None:
    store.add_post(make_post())
    store.save_totals("AAA", "2026-01-01", Totals(100, 0, 0))
    store.save_totals("AAA", "2026-01-01", Totals(40, 0, 0))
    store.save_totals("AAA", "2026-01-02", Totals(100, 0, 0))
    assert store.daily_counts(TEST_ACCOUNT.account_id, "2026-01-01") == [
        RunDay("2026-01-01", 40, 0, 0),
        RunDay("2026-01-02", 60, 0, 0),
    ]


def test_reposts_are_found_by_account_kind_and_code(store: PostStore) -> None:
    store.save_repost(Repost(TEST_ACCOUNT.account_id, RepostKind.REPOST, "CODE", NOW))

    def find(account: AccountIdentity, kind: RepostKind, code: str) -> int | None:
        return store.last_reposted_at(account.account_id, kind, code)

    assert find(TEST_ACCOUNT, RepostKind.REPOST, "CODE") == NOW
    assert find(OTHER_ACCOUNT, RepostKind.REPOST, "CODE") is None
    assert find(TEST_ACCOUNT, RepostKind.STORY, "CODE") is None
    assert find(TEST_ACCOUNT, RepostKind.REPOST, "code") is None


def test_repeated_repost_updates_the_time(store: PostStore) -> None:
    for reposted_at in (NOW, NOW + 5):
        store.save_repost(Repost(TEST_ACCOUNT.account_id, RepostKind.STORY, "CODE", reposted_at))
    assert store.last_reposted_at(TEST_ACCOUNT.account_id, RepostKind.STORY, "CODE") == NOW + 5


def test_reposts_lists_one_kind_of_one_account_oldest_first(store: PostStore) -> None:
    newer, older = (Repost(TEST_ACCOUNT.account_id, RepostKind.REPOST, code, at) for code, at in (("B", 9), ("A", 5)))
    store.save_repost(newer)
    store.save_repost(older)
    store.save_repost(replace(older, kind=RepostKind.STORY))
    store.save_repost(replace(older, account_id=OTHER_ACCOUNT.account_id))
    reposts = store.reposts(TEST_ACCOUNT.account_id, RepostKind.REPOST)
    assert reposts == [older, newer]
    assert all(isinstance(repost.kind, RepostKind) for repost in reposts)


def test_missing_folder_is_created(tmp_path: Path) -> None:
    path = tmp_path / "new" / "folder" / "posts.sqlite3"
    with PostStore(path):
        pass
    assert path.is_file()


def test_connection_closes_on_exit(tmp_path: Path) -> None:
    with PostStore(tmp_path / "exit.sqlite3") as opened:
        pass
    with pytest.raises(sqlite3.ProgrammingError):
        opened.stats()


@pytest.mark.parametrize(("account_id", "error"), [("8", sqlite3.IntegrityError), (None, ValueError)])
def test_new_posts_need_a_known_account_number(
    store: PostStore, account_id: str | None, error: type[Exception]
) -> None:
    with pytest.raises(error):
        store.add_post(replace(make_post(), account_id=account_id))
    assert store.stats() == []


def test_last_posted_takes_the_newest_post_of_each_kind(store: PostStore) -> None:
    store.add_post(make_post("NEW", sha256="a", posted_at=NOW))
    store.add_post(make_post("OLD", sha256="a", posted_at=NOW - 5))
    store.add_post(make_post("FEED", kind=PostKind.POST, sha256="a", posted_at=1))
    store.add_post(make_post("OTHER", OTHER_ACCOUNT, sha256="b"))
    assert store.last_posted(TEST_ACCOUNT.account_id) == {(PostKind.STORY, "a"): NOW, (PostKind.POST, "a"): 1}
