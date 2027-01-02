"""Sync finds and tracks what was posted in the Instagram app."""

from unittest.mock import MagicMock

import pytest

from instagram_publisher.app_logger import AppLogger
from instagram_publisher.collector import Collector
from instagram_publisher.constants import POST_TRACK_SECONDS, STORY_LIFETIME_SECONDS
from instagram_publisher.errors import InstagramError
from instagram_publisher.models import PostKind, Reply, SyncResult, Totals
from instagram_publisher.store import PostStore
from tests.helpers import NOW, add_media, make_app_post, make_post, newest, saved_totals

TOTALS = Totals(7, 5, 4)


def test_sync_records_and_updates_posts_and_stories_of_an_empty_database(
    collector: Collector, client: MagicMock, store: PostStore
) -> None:
    client.stories.return_value = [make_app_post("1", kind=PostKind.STORY)]
    client.newest_posts.return_value = newest({"2": TOTALS}, make_app_post("2"))
    client.story_replies.return_value = [Reply("M1", "1", "hello")]
    expected = SyncResult(synced=2, failed=0, followers=1284)
    assert collector.sync() == expected
    assert collector.sync() == expected
    assert saved_totals(store) == {"1": Totals(3, 1, 1), "2": TOTALS}
    client.post_insights.assert_called_once_with("2")


def test_each_round_reads_every_list_once(collector: Collector, client: MagicMock) -> None:
    assert collector.sync() == SyncResult(synced=0, failed=0, followers=1284)
    client.stories.assert_called_once_with()
    client.newest_posts.assert_called_once_with()
    client.story_replies.assert_not_called()
    client.story_counts.assert_not_called()


@pytest.mark.parametrize(
    ("kind", "lifetime"), [(PostKind.STORY, STORY_LIFETIME_SECONDS), (PostKind.POST, POST_TRACK_SECONDS)]
)
def test_sync_records_only_live_media(
    kind: PostKind, lifetime: int, collector: Collector, client: MagicMock, store: PostStore
) -> None:
    found = [
        make_app_post("1", kind=kind, posted_at=NOW - lifetime),
        make_app_post("2", kind=kind, posted_at=NOW - lifetime + 1),
    ]
    if kind is PostKind.STORY:
        client.stories.return_value = found
    else:
        client.newest_posts.return_value = newest({"1": TOTALS, "2": TOTALS}, *found)
    collector.sync()
    assert [entry.post.media_id for entry in store.stats()] == ["2"]


def test_sync_keeps_a_published_post_as_it_is(collector: Collector, client: MagicMock, store: PostStore) -> None:
    published = make_post("2", kind=PostKind.POST, file_path="D:/media/2.jpg")
    store.add_post(published)
    client.newest_posts.return_value = newest({"2": TOTALS}, make_app_post("2", posted_at=NOW - 5))
    collector.sync()
    (entry,) = store.stats()
    assert (entry.post, entry.totals) == (published, TOTALS)


def test_missing_app_posts_are_only_logged(
    collector: Collector, client: MagicMock, store: PostStore, capsys: pytest.CaptureFixture[str]
) -> None:
    AppLogger.configure("INFO")
    store.add_post(make_app_post("1", kind=PostKind.STORY))
    store.add_post(make_app_post("2"))
    client.story_counts.side_effect = InstagramError("gone")
    result = collector.sync()
    assert result == SyncResult(synced=0, failed=0, followers=1284)
    assert result.failure is None
    assert capsys.readouterr().err.count("no longer listed") == 2


def test_missing_published_media_still_fail(collector: Collector, client: MagicMock, store: PostStore) -> None:
    add_media(store, "1")
    add_media(store, "2", PostKind.POST)
    client.story_counts.side_effect = InstagramError("gone")
    assert collector.sync() == SyncResult(synced=0, failed=2, followers=1284)


def test_sync_updates_known_media_when_the_story_list_fails(
    collector: Collector, client: MagicMock, store: PostStore, warning: MagicMock
) -> None:
    add_media(store, "1")
    store.add_post(make_app_post("2", kind=PostKind.STORY))
    client.stories.side_effect = InstagramError("no answer")
    client.newest_posts.return_value = newest({"3": TOTALS}, make_app_post("3"))
    assert collector.sync() == SyncResult(synced=3, failed=0, followers=1284)
    assert saved_totals(store) == {"1": Totals(3, 1, 0), "2": Totals(3, 1, 0), "3": TOTALS}
    assert warning.call_args_list[0].args == ("Stories from the app not searched",)


def test_sync_finds_stories_when_the_feed_fails(collector: Collector, client: MagicMock, store: PostStore) -> None:
    store.add_post(make_app_post("2"))
    client.stories.return_value = [make_app_post("1", kind=PostKind.STORY)]
    client.newest_posts.side_effect = InstagramError("no answer")
    # Unlike a missing post, a feed that cannot be read is a failure.
    assert collector.sync() == SyncResult(synced=1, failed=1, followers=1284)
    assert saved_totals(store) == {"1": Totals(3, 1, 0), "2": None}
