"""Submit through the CLI to a local stub of the statistics API."""

import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from statistics_api_supplier.testing import api_stub

from instagram_publisher.cli import main
from instagram_publisher.models import PostKind, Reply, Totals
from tests.fake_api import FakeApi
from tests.helpers import (
    LEGACY_POSTS,
    LEGACY_REPLIES,
    LEGACY_TOTALS,
    NOW,
    OTHER_ACCOUNT,
    OTHER_USER_ID,
    TEST_USER_ID,
    make_files,
    make_post,
    open_store,
    query,
    run_sql,
)

# One expired story of each of two accounts, posted two days before NOW and stored by an earlier version of the tool.
OLD_STORIES = f"""
INSERT INTO posts VALUES
    ('OLD', 'test_user', 'story', 'D:/media/old.jpg', 'hash-old', {NOW - 2 * 86400}),
    ('OTHER', 'other_user', 'story', 'D:/media/other.jpg', 'hash-other', {NOW - 2 * 86400});
INSERT INTO totals VALUES
    ('OLD', '2027-01-13', 10, 1, 0), ('OLD', '2027-01-14', 12, 2, 1),
    ('OTHER', '2027-01-13', 500, 50, 5), ('OTHER', '2027-01-14', 900, 90, 9);
"""


@pytest.fixture
def db_path(set_env: Callable[[], Path], monkeypatch: pytest.MonkeyPatch) -> Path:
    path = set_env()
    monkeypatch.setenv("IGP_STATISTICS_API_KEY", "supplier-secret")
    return path


def test_submit_sends_the_stored_posts(
    db_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    now = int(time.time())
    today = datetime.fromtimestamp(now, UTC).date().isoformat()
    with open_store(db_path) as store:
        store.add_post(make_post("1", kind=PostKind.POST, file_path="D:/media/beach.jpg", posted_at=now))
        store.save_reply(Reply("M1", "1", "private words"))
        store.save_totals("1", today, Totals(None, 5, 4))
        store.add_post(make_post("2", OTHER_ACCOUNT, posted_at=now))
        store.save_totals("2", today, Totals(9, 9, 9))
    with api_stub(201, {"stored": True}) as (url, requests):
        monkeypatch.setenv("IGP_STATISTICS_API_URL", url)
        assert main(["submit"]) == 0
    assert capsys.readouterr().out == "1 posts and 1 days submitted\n"
    (request,) = requests
    assert request.path == "/api/v1/instagram/runs"
    headers = {name.lower(): value for name, value in request.headers.items()}
    assert headers["x-supplier-key"] == "supplier-secret"
    assert request.body["posts"] == [
        {
            "media_id": "1",
            "kind": "post",
            "file_name": "beach.jpg",
            "file_path": "D:/media/beach.jpg",
            "posted_at": datetime.fromtimestamp(now, UTC).isoformat(),
            "views": None,
            "likes": 5,
            "replies": 4,
        }
    ]
    assert request.body["daily"] == [{"date": today, "views": 0, "likes": 5, "replies": 4, "followers": None}]
    assert "private words" not in str(request.body)


def test_submit_does_not_send_a_recovered_counter_again(
    db_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fetched_at = "2026-12-22T21:00:00+00:00"
    monkeypatch.setattr("instagram_publisher.submitter.fetched_at_now", lambda: fetched_at)
    posted_at = int(datetime(2026, 12, 19, 10, tzinfo=UTC).timestamp())
    readings = {"2026-12-19": 100, "2026-12-20": 0, "2026-12-21": 100, "2026-12-22": 105}
    with open_store(db_path) as store:
        store.add_post(make_post("1", posted_at=posted_at))
        for day, views in readings.items():
            store.save_totals("1", day, Totals(views, 3, 0))
    with api_stub(201, {"stored": True}) as (url, requests):
        monkeypatch.setenv("IGP_STATISTICS_API_URL", url)
        assert main(["submit"]) == 0
    assert capsys.readouterr().out == "1 posts and 4 days submitted\n"
    (request,) = requests
    assert request.path == "/api/v1/instagram/runs"
    assert {name.lower(): value for name, value in request.headers.items()}["x-supplier-key"] == "supplier-secret"
    assert set(request.body) == {"fetched_at", "posts", "daily"}
    assert request.body["fetched_at"] == fetched_at
    assert [(post["views"], post["likes"]) for post in request.body["posts"]] == [(105, 3)]
    assert request.body["daily"] == [
        {"date": "2026-12-19", "views": 100, "likes": 3, "replies": 0, "followers": None},
        {"date": "2026-12-20", "views": 0, "likes": 0, "replies": 0, "followers": None},
        {"date": "2026-12-21", "views": 0, "likes": 0, "replies": 0, "followers": None},
        {"date": "2026-12-22", "views": 5, "likes": 0, "replies": 0, "followers": None},
    ]


@pytest.mark.usefixtures("db_path")
def test_refused_submit_returns_one_without_showing_the_key(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with api_stub(401, {"error": True, "message": "Unknown key"}) as (url, _):
        monkeypatch.setenv("IGP_STATISTICS_API_URL", url)
        assert main(["submit"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Unknown key" in captured.err
    assert "supplier-secret" not in captured.err


@pytest.mark.usefixtures("clock")
def test_sync_sends_a_repost_from_a_database_without_posts(
    run: Callable[..., list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    shared_at = datetime.fromtimestamp(NOW, UTC).isoformat()
    monkeypatch.setattr("instagram_publisher.submitter.fetched_at_now", lambda: shared_at)
    run("publish", "https://www.instagram.com/reel/DhHpkwuNMXD/", "--as", "repost")
    with api_stub(201, {"stored": True}) as (url, requests):
        monkeypatch.setenv("IGP_STATISTICS_API_URL", url)
        monkeypatch.setenv("IGP_STATISTICS_API_KEY", "supplier-secret")
        assert run("sync") == ["0 media updated, 0 failed, followers: 1,284", "1 posts and 1 days submitted"]
    (request,) = requests
    repost = {
        "media_id": "repost:DhHpkwuNMXD",
        "kind": "repost",
        "file_name": "DhHpkwuNMXD",
        "file_path": "https://www.instagram.com/p/DhHpkwuNMXD/",
        "posted_at": shared_at,
        "views": None,
        "likes": 0,
        "replies": 0,
    }
    day = {"date": "2027-01-15", "views": 0, "likes": 0, "replies": 0, "followers": 1284}
    assert request.body == {"fetched_at": shared_at, "posts": [repost], "daily": [day]}


@pytest.mark.usefixtures("clock")
def test_submit_sends_old_and_new_posts_of_a_renamed_account(
    api: FakeApi,
    images: Path,
    tmp_path: Path,
    run: Callable[..., list[str]],
    use_account: Callable[[str, int], None],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fetched_at = datetime.fromtimestamp(NOW, UTC).isoformat()
    monkeypatch.setattr("instagram_publisher.submitter.fetched_at_now", lambda: fetched_at)
    monkeypatch.setenv("IGP_STATISTICS_API_KEY", "supplier-secret")
    make_files(images, "new.jpg")
    run_sql(tmp_path / "cli.sqlite3", LEGACY_POSTS + LEGACY_REPLIES + LEGACY_TOTALS + OLD_STORIES)
    with api_stub(201, {"stored": True}) as (url, requests):
        monkeypatch.setenv("IGP_STATISTICS_API_URL", url)
        for name, account_id in (("other_user", OTHER_USER_ID), ("test_user", TEST_USER_ID)):
            assert main(["submit"]) == 1
            use_account(name, account_id)
            run("login")
            run("link-history", "--from", name, "--apply")
        assert requests == []
        assert run("submit") == ["1 posts and 3 days submitted"]

        api.names[TEST_USER_ID] = "new_name"
        use_account("new_name", TEST_USER_ID)
        assert run("publish", str(images), "--as", "story") == ["posted  new.jpg"]
        assert run("sync") == ["1 media updated, 0 failed, followers: 1,284", "2 posts and 3 days submitted"]
        signed_in = (api.logins, api.loaded_sessions)
        assert run("submit") == ["2 posts and 3 days submitted"]
        assert (api.logins, api.loaded_sessions) == signed_in

    keys = [{name.lower(): value for name, value in request.headers.items()}["x-supplier-key"] for request in requests]
    assert keys == ["supplier-secret"] * 3
    old_post, old_days = ("OLD", 12, 2, 1), [("2027-01-13", 10, 1, 0), ("2027-01-14", 2, 1, 1)]
    posts, days = (
        [
            [tuple(row[field] for field in (key, "views", "likes", "replies")) for row in request.body[part]]
            for request in requests[:2]
        ]
        for part, key in (("posts", "media_id"), ("daily", "date"))
    )
    assert posts == [[old_post], [old_post, ("1", 1, 1, 1)]]
    assert days == [[*old_days, ("2027-01-15", 0, 0, 0)], [*old_days, ("2027-01-15", 1, 1, 1)]]
    assert requests[2].body == requests[1].body


def test_submit_preserves_the_original_reading_after_an_optional_failure(
    api: FakeApi,
    clock: MagicMock,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    path = tmp_path / "cli.sqlite3"
    with open_store(path) as store:
        store.add_post(make_post("2", kind=PostKind.POST))

    audience_detail = "synthetic-individual-audience-detail"
    failure_detail = "synthetic-private-insights-error"
    api.post_insight_responses["2"] = {
        "save_count": 4,
        "inline_insights_node": {
            "metrics": {"owner_account_follows_count": 0, "reach_count": audience_detail, "share_rate": 1.6},
            "audience_detail": {"viewer": audience_detail},
        },
    }
    monkeypatch.setenv("LOG_LEVEL", "DEBUG")
    assert main(["sync"]) == 0
    captured = capsys.readouterr()
    assert captured.out == "1 media updated, 0 failed, followers: 1,284\n"
    assert "Post insight field types" in captured.err
    assert audience_detail not in captured.err
    assert "audience_detail" not in captured.err

    clock.return_value = NOW + 86_400
    api.post_insight_responses["2"] = RuntimeError(failure_detail)
    monkeypatch.setattr(
        "instagram_publisher.submitter.fetched_at_now",
        lambda: datetime.fromtimestamp(clock.return_value, UTC).isoformat(),
    )
    monkeypatch.setenv("IGP_STATISTICS_API_KEY", "supplier-secret")
    monkeypatch.setenv("IGP_SUBMIT_POST_INSIGHTS", "1")
    with api_stub(201, {"stored": True}) as (url, requests):
        monkeypatch.setenv("IGP_STATISTICS_API_URL", url)
        assert main(["sync"]) == 0
        captured = capsys.readouterr()
        assert captured.out.splitlines() == [
            "1 media updated, 0 failed, followers: 1,284",
            "1 posts and 2 days submitted",
        ]
        assert "Post insights unavailable" in captured.err
        assert failure_detail not in captured.err
        assert api.reads.count("insights_media") == 2
        instagram_activity = (api.logins, api.loaded_sessions, api.reads.copy())

        clock.return_value += 60
        assert main(["submit"]) == 0
        monkeypatch.setenv("IGP_SUBMIT_POST_INSIGHTS", "0")
        assert main(["submit"]) == 0
        assert main(["stats", "--offline"]) == 0
        assert (api.logins, api.loaded_sessions, api.reads) == instagram_activity
        assert "Insights observed at 2027-01-15 08:00:00 UTC" in capsys.readouterr().out

    refreshed, submitted, disabled = requests
    assert [request.path for request in requests] == ["/api/v1/instagram/runs"] * 3
    assert refreshed.body["fetched_at"] == "2027-01-16T08:00:00+00:00"
    assert submitted.body["fetched_at"] == disabled.body["fetched_at"] == "2027-01-16T08:01:00+00:00"
    assert refreshed.body["posts"] == submitted.body["posts"]
    (post,) = submitted.body["posts"]
    assert post["insights"] == {"observed_at": "2027-01-15T08:00:00Z", "saves": 4, "follows": 0}
    assert disabled.body["posts"] == [{key: value for key, value in post.items() if key != "insights"}]
    expected_days = [
        {"date": "2027-01-15", "views": 0, "likes": 5, "replies": 4, "followers": 1284},
        {"date": "2027-01-16", "views": 0, "likes": 0, "replies": 0, "followers": 1284},
    ]
    assert submitted.body["daily"] == refreshed.body["daily"] == disabled.body["daily"] == expected_days
    assert query(path, "SELECT media_id, attempted_at FROM post_insight_attempts") == [("2", NOW + 86_400)]
    assert query(path, "SELECT media_id, day FROM post_insights") == [("2", "2027-01-15")]
    stored_bytes = path.read_bytes()
    for private_text in (audience_detail, failure_detail):
        assert private_text.encode() not in stored_bytes
        assert all(private_text not in str(request.body) for request in requests)
