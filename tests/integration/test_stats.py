from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest
from publisher_library import format_local_time
from statistics_api_supplier.testing import api_stub

from instagram_publisher.cli import main
from instagram_publisher.models import PostKind, Reply, Totals
from tests.fake_api import FakeApi
from tests.helpers import NOW, OTHER_ACCOUNT, TEST_ACCOUNT, make_post, open_store


def test_stats_reads_real_sqlite_records(set_env: Callable[[], Path], capsys: pytest.CaptureFixture[str]) -> None:
    path = set_env()
    with open_store(path) as store:
        store.add_post(make_post("other", OTHER_ACCOUNT, file_path="other.jpg"))
        store.save_followers(OTHER_ACCOUNT.account_id, 999, NOW)
        store.add_post(make_post("story", kind=PostKind.STORY, file_path="story.jpg"))
        store.add_post(make_post("post", kind=PostKind.POST, file_path="post.jpg", posted_at=1_800_000_100))
        store.add_post(make_post("unsynced", file_path="unsynced.jpg", posted_at=1_800_000_200))
        store.save_reply(Reply("emoji", "story", "❤️"))
        store.save_reply(Reply("text", "story", "private"))
        store.save_totals("story", "2026-01-02", Totals(None, 3, 2))
        store.save_totals("story", "2026-01-01", Totals(7, 1, 1))
        store.save_totals("post", "2026-01-01", Totals(0, 0, 0))
    assert main(["stats", "--offline"]) == 0
    output = capsys.readouterr().out
    assert output.startswith("Instagram: @test_user\nFollowers: not synced yet\n")
    assert "other.jpg" not in output
    assert output.index("story.jpg") < output.index("post.jpg") < output.index("unsynced.jpg")
    assert "- views  3 likes  2 replies  ❤️" in output
    assert "0 views  0 likes  0 replies" in output
    assert "not synced yet" in output
    assert "private" not in output


def test_offline_stats_needs_a_confirmed_identity(
    set_env: Callable[[], Path], capsys: pytest.CaptureFixture[str]
) -> None:
    with open_store(set_env()) as store:
        store.add_post(make_post("other", OTHER_ACCOUNT))
        store.history.register(replace(TEST_ACCOUNT, username="renamed"))
    assert main(["stats", "--offline"]) == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert "start.bat login" in output.err


@pytest.mark.usefixtures("clock")
def test_stats_refreshes_once_even_without_posts(
    api: FakeApi, run: Callable[..., list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("instagram_publisher.submitter.fetched_at_now", lambda: "2027-01-15T10:00:00Z")
    monkeypatch.setenv("IGP_STATISTICS_API_KEY", "supplier-secret")
    with api_stub(201, {"stored": True}) as (url, requests):
        monkeypatch.setenv("IGP_STATISTICS_API_URL", url)
        expected = ["Instagram: @test_user", "Followers: 1,284", f"Last updated: {format_local_time(NOW)}"]
        assert run("stats") == expected
        assert run("stats", "--offline") == expected
        (request,) = requests
        assert request.path == "/api/v1/instagram/runs"
        assert request.body["posts"] == []
        assert request.body["daily"] == [
            {"date": "2027-01-15", "views": 0, "likes": 0, "replies": 0, "followers": 1284}
        ]
        assert run("submit") == ["0 posts and 1 days submitted"]
        assert requests[1].body == request.body
    assert (api.logins, api.loaded_sessions, api.reads) == (1, 0, ["user_info_v1"])
