"""Rows of posts from the Instagram app next to those of published files."""

import sqlite3

import pytest

from instagram_publisher.models import PostKind, RunDay, Totals
from instagram_publisher.store import PostStore
from tests.helpers import NOW, OTHER_ACCOUNT, TEST_ACCOUNT, make_app_post, make_post


@pytest.mark.parametrize("app_first", [True, False])
def test_published_file_wins_over_the_post_from_the_app(store: PostStore, app_first: bool) -> None:
    published = make_post("ID", kind=PostKind.POST, file_path="D:/media/1.jpg", posted_at=NOW + 3)
    found = make_app_post("ID")
    store.add_post(found if app_first else published)
    store.save_totals("ID", "2027-01-15", Totals(5, 1, 0))
    store.add_post(published if app_first else found)
    (entry,) = store.stats()
    assert (entry.post, entry.totals) == (published, Totals(5, 1, 0))
    assert store.last_posted(TEST_ACCOUNT.account_id) == {(PostKind.POST, "hash"): NOW + 3}


def test_a_post_from_the_app_is_recorded_once_with_its_title(store: PostStore) -> None:
    store.add_post(make_app_post(title="first [CODE]"))
    store.add_post(make_app_post(title="changed [CODE]"))
    assert store.live_posts(TEST_ACCOUNT.account_id, NOW) == [make_app_post(title="first [CODE]")]


def test_publishing_never_takes_over_the_row_of_another_account(store: PostStore) -> None:
    found = make_app_post("ID", OTHER_ACCOUNT)
    store.add_post(found)
    with pytest.raises(sqlite3.IntegrityError):
        store.add_post(make_post("ID"))
    assert [entry.post for entry in store.stats()] == [found]


@pytest.mark.parametrize(
    ("first_day", "gains"),
    [
        ("2027-01-15", [RunDay("2027-01-15", 100, 10, 5), RunDay("2027-01-20", 3, 1, 0)]),
        ("2027-01-16", [RunDay("2027-01-16", 0, 0, 0), RunDay("2027-01-20", 3, 1, 0)]),
    ],
    ids=["found-on-its-day", "found-later"],
)
def test_first_reading_of_an_app_post_counts_only_on_its_own_day(
    store: PostStore, first_day: str, gains: list[RunDay]
) -> None:
    store.add_post(make_app_post())  # NOW is on 2027-01-15
    store.save_totals("APP", first_day, Totals(100, 10, 5))
    store.save_totals("APP", "2027-01-20", Totals(103, 11, 5))
    assert store.daily_counts(TEST_ACCOUNT.account_id, "2027-01-01") == gains
    # The starting point also counts when it is older than the window.
    assert store.daily_counts(TEST_ACCOUNT.account_id, "2027-01-17") == gains[1:]
    assert store.stats()[0].totals == Totals(103, 11, 5)
