"""What a run contains for posts from the Instagram app."""

from datetime import datetime

from instagram_publisher.models import PostKind, RunDay, RunPost, Totals
from instagram_publisher.store import PostStore
from instagram_publisher.submitter import build_run
from tests.helpers import TEST_ACCOUNT, make_app_post, make_post

FETCHED_AT = "2026-12-22T21:00:00+00:00"


def at(text: str) -> int:
    return int(datetime.fromisoformat(f"{text}+00:00").timestamp())


def test_app_post_found_later_adds_neither_gains_nor_days(store: PostStore) -> None:
    store.add_post(make_app_post(posted_at=at("2026-12-10T10:00:00"), title="24/7 open [DhHpkwuNMXD]"))
    store.save_totals("APP", "2026-12-20", Totals(5000, 90, 7))
    store.save_totals("APP", "2026-12-22", Totals(5010, 90, 8))
    run = build_run(store, TEST_ACCOUNT.account_id, FETCHED_AT)
    link = "https://www.instagram.com/p/DhHpkwuNMXD/"
    posted_at = "2026-12-10T10:00:00+00:00"
    assert run.posts == [RunPost("APP", PostKind.POST, "24/7 open [DhHpkwuNMXD]", link, posted_at, 5010, 90, 8)]
    assert run.daily == [
        RunDay("2026-12-20", 0, 0, 0),
        RunDay("2026-12-21", 0, 0, 0),
        RunDay("2026-12-22", 10, 0, 1),
    ]


def test_older_app_post_does_not_add_days_before_the_first_published_post(store: PostStore) -> None:
    store.add_post(make_app_post(posted_at=at("2026-12-10T10:00:00")))
    store.add_post(make_post(posted_at=at("2026-12-21T10:00:00")))
    store.save_totals("AAA", "2026-12-22", Totals(1, 0, 0))
    store.save_totals("APP", "2026-12-22", Totals(5000, 90, 7))
    assert build_run(store, TEST_ACCOUNT.account_id, FETCHED_AT).daily == [
        RunDay("2026-12-21", 0, 0, 0),
        RunDay("2026-12-22", 1, 0, 0),
    ]
