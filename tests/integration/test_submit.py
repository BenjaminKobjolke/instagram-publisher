"""Submit through the CLI to a local stub of the statistics API."""

import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest
from statistics_api_supplier.testing import api_stub

from instagram_publisher.cli import main
from instagram_publisher.models import PostKind, Reply, Totals
from instagram_publisher.store import PostStore
from tests.helpers import make_post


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
    with PostStore(db_path) as store:
        store.add_post(make_post("1", "test_user", PostKind.POST, "D:/media/beach.jpg", posted_at=now))
        store.save_reply(Reply("M1", "1", "private words"))
        store.save_totals("1", today, Totals(None, 5, 4))
        store.add_post(make_post("2", "other_user", posted_at=now))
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
    assert request.body["daily"] == [{"date": today, "views": 0, "likes": 5, "replies": 4}]
    assert "private words" not in str(request.body)


def test_submit_does_not_send_a_recovered_counter_again(
    db_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fetched_at = "2026-12-22T21:00:00+00:00"
    monkeypatch.setattr("instagram_publisher.submitter.fetched_at_now", lambda: fetched_at)
    posted_at = int(datetime(2026, 12, 19, 10, tzinfo=UTC).timestamp())
    readings = {"2026-12-19": 100, "2026-12-20": 0, "2026-12-21": 100, "2026-12-22": 105}
    with PostStore(db_path) as store:
        store.add_post(make_post("1", "test_user", posted_at=posted_at))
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
        {"date": "2026-12-19", "views": 100, "likes": 3, "replies": 0},
        {"date": "2026-12-20", "views": 0, "likes": 0, "replies": 0},
        {"date": "2026-12-21", "views": 0, "likes": 0, "replies": 0},
        {"date": "2026-12-22", "views": 5, "likes": 0, "replies": 0},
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
