"""Posts made in the Instagram app appear in stats and in the submitted run after a sync."""

import time
from collections.abc import Callable
from pathlib import Path

import pytest
from statistics_api_supplier.testing import api_stub

from instagram_publisher.cli import main
from tests.fake_api import FakeApi
from tests.helpers import make_files, own_media, own_story, query


def test_sync_shows_and_submits_what_was_posted_in_the_app(
    api: FakeApi, run: Callable[..., list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    now = int(time.time())
    api.feed = [
        own_media("11", 2, "Sunset / beach", now - 40, play_count=120),
        own_media("12", 1, taken_at=now - 30),
        own_media("13", 8, "Two\nlines", now - 20),
    ]
    api.stories = [own_story("14", 2, now - 10)]
    monkeypatch.setenv("IGP_STATISTICS_API_KEY", "supplier-secret")
    with api_stub(201, {"stored": True}) as (url, requests):
        monkeypatch.setenv("IGP_STATISTICS_API_URL", url)
        assert run("sync")[0] == "4 media updated, 0 failed, followers: 1,284"
        # Gone from Instagram: the last numbers stay, and it is no failure.
        api.feed, api.stories = [], []
        assert run("sync")[0] == "0 media updated, 0 failed, followers: 1,284"
    names = [
        "Sunset / beach [DhHpkwuNMXD]",
        "App post (photo) [DhHpkwuNMXD]",
        "Two lines [DhHpkwuNMXD]",
        "App story (video) [DhStory1234]",
    ]
    rows = [line.split(maxsplit=3)[3] for line in run("stats", "--offline")[3:]]
    assert rows == [
        f"{names[0]}  120 views  5 likes  4 replies",
        f"{names[1]}  - views  5 likes  4 replies",
        f"{names[2]}  - views  5 likes  4 replies",
        f"{names[3]}  1 views  1 likes  0 replies",
    ]
    for request in requests:
        assert [post["file_name"] for post in request.body["posts"]] == names
        assert request.body["posts"][0]["file_path"] == "https://www.instagram.com/p/DhHpkwuNMXD/"


def test_publish_completes_a_post_that_sync_found_first(
    api: FakeApi, images: Path, run: Callable[..., list[str]], tmp_path: Path
) -> None:
    api.stories = [own_story("1", 1, int(time.time()))]
    run("sync")
    make_files(images, "1.jpg")
    # The upload gets the media ID 1, as if sync had run between the upload and its record.
    assert run("publish", str(images), "--as", "story") == ["posted  1.jpg"]
    assert main(["publish", str(images), "--as", "story", "--dry-run"]) == 0
    assert query(tmp_path / "cli.sqlite3", "SELECT file_path, title FROM posts") == [
        (str((images / "1.jpg").resolve()), None)
    ]
