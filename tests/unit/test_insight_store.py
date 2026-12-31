import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from threading import Barrier

import pytest

from instagram_publisher.constants import SUBMIT_SECONDS
from instagram_publisher.models import AccountIdentity, PostKind, Totals
from instagram_publisher.post_insights import PostInsights
from instagram_publisher.store import PostStore
from tests.helpers import OTHER_ACCOUNT, TEST_ACCOUNT, add_media, make_post, open_store, query

OBSERVED_AT = datetime(2026, 12, 31, 23, 59, 59, tzinfo=UTC)


@pytest.fixture
def feed_db(tmp_path: Path) -> Path:
    path = tmp_path / "post-insights.sqlite3"
    with open_store(path) as store:
        add_media(store, "feed", kind=PostKind.POST)
    return path


def test_most_recent_success_is_scoped_and_keeps_its_own_time(feed_db: Path) -> None:
    first = PostInsights(observed_at=OBSERVED_AT, saves=4, follows=0)
    other = PostInsights(observed_at=OBSERVED_AT, reach=90)
    totals = Totals(100, 8, 2)
    with PostStore(feed_db) as store:
        store.add_post(make_post("other", account=OTHER_ACCOUNT, kind=PostKind.POST))
        store.save_totals("feed", "2026-12-31", Totals(90, 8, 1))
        gains = store.daily_counts(TEST_ACCOUNT.account_id, "2026-12-31")
        store.insights.save("feed", first)
        store.insights.save("other", other)
        assert store.daily_counts(TEST_ACCOUNT.account_id, "2026-12-31") == gains
        store.save_totals("feed", "2027-01-01", totals)
        # A failed or empty response records only the attempt.
        attempted_at = int(OBSERVED_AT.timestamp()) + 3600
        store.insights.record_attempt("feed", attempted_at)
        store.insights.record_attempt("feed", attempted_at - 1)
        store.history.register(AccountIdentity(TEST_ACCOUNT.account_id, "renamed"))

    with PostStore(feed_db) as store:
        [stats] = store.stats(TEST_ACCOUNT.account_id)
        assert stats.totals == totals
        assert stats.insights == first
        [other_stats] = store.stats(OTHER_ACCOUNT.account_id)
        assert other_stats.insights == other
        assert other_stats.totals is None
        assert store.insights.last_attempt("feed") == attempted_at
        assert store.insights.last_attempt("other") is None


def test_only_newer_observation_replaces_the_whole_day(feed_db: Path) -> None:
    first = PostInsights(observed_at=OBSERVED_AT, saves=4, follows=0)
    equal = PostInsights(observed_at=OBSERVED_AT, reach=100)
    older = PostInsights(observed_at=OBSERVED_AT - timedelta(microseconds=1), shares=1)
    newer = PostInsights(observed_at=OBSERVED_AT + timedelta(microseconds=1), reach=0)
    with PostStore(feed_db) as store:
        store.insights.save("feed", first)
        store.insights.save("feed", equal)
        store.insights.save("feed", older)
        assert store.stats(TEST_ACCOUNT.account_id)[0].insights == first

        store.insights.save("feed", newer)
        store.insights.save("feed", first)
        assert store.stats(TEST_ACCOUNT.account_id)[0].insights == newer
    assert query(feed_db, "SELECT day FROM post_insights") == [("2026-12-31",)]


def test_day_uses_utc_and_late_previous_day_does_not_hide_latest(feed_db: Path) -> None:
    midnight = OBSERVED_AT + timedelta(seconds=1)
    offset = timezone(timedelta(hours=-2))
    latest = PostInsights(observed_at=midnight.astimezone(offset), reach=61)
    previous = PostInsights(observed_at=OBSERVED_AT, reach=60)
    with PostStore(feed_db) as store:
        store.insights.save("feed", latest)
        store.insights.save("feed", previous)
        assert store.stats(TEST_ACCOUNT.account_id)[0].insights == latest
    assert query(feed_db, "SELECT day FROM post_insights ORDER BY day") == [("2026-12-31",), ("2027-01-01",)]


def test_attempt_without_a_success_has_no_reading(feed_db: Path) -> None:
    attempted_at = int(OBSERVED_AT.timestamp())
    with PostStore(feed_db) as store:
        store.insights.record_attempt("feed", attempted_at)
        assert store.insights.last_attempt("feed") == attempted_at
        assert store.stats(TEST_ACCOUNT.account_id)[0].insights is None
    assert query(feed_db, "SELECT * FROM post_insights") == []


def test_insights_require_a_tracked_media_id(feed_db: Path) -> None:
    with PostStore(feed_db) as store:
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            store.insights.save("missing", PostInsights(observed_at=OBSERVED_AT, saves=0))
        with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
            store.insights.record_attempt("missing", int(OBSERVED_AT.timestamp()))
        assert store.insights.last_attempt("missing") is None


def test_concurrent_connections_can_only_claim_one_attempt_for_the_same_post(feed_db: Path) -> None:
    attempted_at = int(OBSERVED_AT.timestamp())
    ready = Barrier(2)

    def claim() -> str | None:
        with PostStore(feed_db) as store:
            ready.wait(timeout=5)
            return store.insights.claim_next_attempt(("feed",), attempted_at)

    with ThreadPoolExecutor(2) as pool:
        attempts = (pool.submit(claim), pool.submit(claim))
        assert {attempt.result(timeout=10) for attempt in attempts} == {"feed", None}
    with PostStore(feed_db) as store:
        assert store.insights.last_attempt("feed") == attempted_at


def test_claim_uses_never_attempted_then_least_recently_attempted_posts(feed_db: Path) -> None:
    attempted_at = int(OBSERVED_AT.timestamp())
    with PostStore(feed_db) as store:
        add_media(store, "recent", PostKind.POST)
        add_media(store, "never", PostKind.POST, age=2)
        store.insights.record_attempt("feed", attempted_at - SUBMIT_SECONDS - 1)
        store.insights.record_attempt("recent", attempted_at - SUBMIT_SECONDS)
        candidates = ("recent", "feed", "never")
        for expected in ("never", "feed", "recent", None):
            assert store.insights.claim_next_attempt(candidates, attempted_at) == expected
