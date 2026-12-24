from pathlib import Path

from instagram_publisher.constants import STATUS_LIFETIME_SECONDS
from instagram_publisher.models import Reaction, Reply, RunDay, View
from instagram_publisher.store import StatusStore
from tests.helpers import NOW, make_post


def test_live_posts_cutoff_and_session(store: StatusStore) -> None:
    store.add_post(make_post("OLD", posted_at=NOW - STATUS_LIFETIME_SECONDS))
    store.add_post(make_post("LIVE", posted_at=NOW - STATUS_LIFETIME_SECONDS + 1))
    store.add_post(make_post("OTHER", session="other"))
    assert [post.message_id for post in store.live_posts("test", NOW)] == ["LIVE"]


def test_posts_survive_reopening(tmp_path: Path) -> None:
    with StatusStore(tmp_path / "a.sqlite3") as first:
        first.add_post(make_post())
    with StatusStore(tmp_path / "a.sqlite3") as second:
        assert second.live_posts("test", NOW) == [make_post()]


def test_repeated_view_sync_does_not_duplicate(store: StatusStore) -> None:
    store.add_post(make_post())
    store.save_views([View("AAA", "1", NOW)])
    store.save_views([View("AAA", "1", NOW), View("AAA", "2", NOW)])
    assert store.stats()[0].views == 2


def test_reaction_add_change_remove(store: StatusStore) -> None:
    store.add_post(make_post())
    assert store.save_reaction(Reaction("AAA", "1", "💚", NOW))
    assert store.save_reaction(Reaction("AAA", "1", "😂", NOW + 1))
    assert store.stats()[0].emojis == ("😂",)
    assert store.save_reaction(Reaction("AAA", "1", "", NOW + 2))
    assert store.stats()[0].emojis == ()


def test_reaction_to_unknown_post_is_ignored(store: StatusStore) -> None:
    assert not store.save_reaction(Reaction("NOPE", "1", "💚", NOW))


def test_replies_count_per_message_and_only_once(store: StatusStore) -> None:
    store.add_post(make_post())
    assert store.save_reply(Reply("R1", "AAA", "1", "😂", NOW))
    assert store.save_reply(Reply("R2", "AAA", "1", 'two words, "quoted"', NOW))
    assert not store.save_reply(Reply("R1", "AAA", "1", "😂", NOW))
    assert store.stats()[0].replies == ("😂", 'two words, "quoted"')


def test_reply_to_unknown_post_is_ignored(store: StatusStore) -> None:
    assert not store.save_reply(Reply("R1", "NOPE", "1", "😂", NOW))


def test_stats_counts_are_independent(store: StatusStore) -> None:
    store.add_post(make_post("AAA"))
    store.add_post(make_post("BBB", posted_at=NOW + 1))
    store.save_views([View("AAA", "1", NOW), View("AAA", "2", NOW)])
    for sender in ("1", "2", "3"):
        store.save_reaction(Reaction("AAA", sender, "💚", NOW))
    for reply_id in ("R1", "R2", "R3", "R4"):
        store.save_reply(Reply(reply_id, "AAA", "1", "😂", NOW))
    stats = store.stats()
    assert [(s.post.message_id, s.views, len(s.emojis), len(s.replies)) for s in stats] == [
        ("AAA", 2, 3, 4),
        ("BBB", 0, 0, 0),
    ]


def test_stats_can_be_limited_to_a_session(store: StatusStore) -> None:
    store.add_post(make_post("AAA"))
    store.add_post(make_post("OTHER", session="other"))
    assert [s.post.message_id for s in store.stats("test")] == ["AAA"]
    assert len(store.stats()) == 2


def test_daily_counts_by_utc_day_and_session(store: StatusStore) -> None:
    midnight = NOW - NOW % 86400
    store.add_post(make_post("AAA"))
    store.add_post(make_post("BBB"))
    store.add_post(make_post("OTHER", session="other"))
    store.save_views([View("AAA", "1", midnight - 1), View("AAA", "2", midnight), View("BBB", "1", midnight)])
    store.save_views([View("AAA", "old", midnight - 86401), View("OTHER", "1", midnight)])
    store.save_reaction(Reaction("AAA", "1", "💚", midnight))
    for number, post in enumerate(("AAA", "AAA", "BBB", "OTHER")):
        store.save_reply(Reply(f"R{number}", post, "1", "😂", midnight))
    assert store.daily_counts("test", midnight - 86400) == [
        RunDay("2027-01-14", views=1, likes=0, replies=0),
        RunDay("2027-01-15", views=2, likes=1, replies=3),
    ]
