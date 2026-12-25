"""Publish, sync and list posts through the CLI with a stand-in for aiograpi; nothing reaches Instagram."""

from collections.abc import Callable
from itertools import count
from pathlib import Path
from types import SimpleNamespace

import pytest
from aiograpi.types import DirectThread, Media, Viewer

from instagram_publisher.cli import main
from instagram_publisher.collector import Collector
from instagram_publisher.models import SyncResult
from tests.helpers import make_files, make_thread, story_reply


class FakeApi:
    """The part of aiograpi's Client that InstagramClient calls."""

    def __init__(self) -> None:
        self.username = ""
        self.user_id = 7
        self.uploads: list[tuple[str, str, str]] = []
        self.loaded_sessions = 0
        self._media_ids = count(1)

    def load_settings(self, path: Path) -> None:
        self.loaded_sessions += 1

    def dump_settings(self, path: Path) -> None:
        path.write_text("{}", encoding="utf-8")

    async def login(self, username: str, password: str, verification_code: str = "") -> bool:
        self.username = username
        return True

    async def photo_upload_to_story(self, path: Path, caption: str = "") -> SimpleNamespace:
        return self._upload("photo story", path, caption)

    async def video_upload_to_story(self, path: Path, caption: str, thumbnail: Path) -> SimpleNamespace:
        return self._upload("video story", path, caption)

    async def photo_upload(self, path: Path, caption: str) -> SimpleNamespace:
        return self._upload("photo", path, caption)

    async def clip_upload(self, path: Path, caption: str, thumbnail: Path) -> SimpleNamespace:
        return self._upload("clip", path, caption)

    async def story_viewers(self, story_pk: str) -> list[Viewer]:
        return [Viewer(pk="8", has_liked=True)]

    async def user_medias_paginated_v1(self, user_id: int, amount: int) -> tuple[list[Media], str]:
        return [Media.model_construct(pk="2", media_type=1, like_count=5, comment_count=4)], ""

    async def direct_threads(self, amount: int) -> list[DirectThread]:
        return [make_thread({"id": "M1", "reel_share": story_reply(text="😂", media={"id": "1_7"})})]

    async def direct_pending_inbox(self, amount: int) -> list[DirectThread]:
        return []

    def _upload(self, method: str, path: Path, caption: str) -> SimpleNamespace:
        self.uploads.append((method, path.name, caption))
        return SimpleNamespace(pk=next(self._media_ids))


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch, set_env: Callable[[], Path]) -> FakeApi:
    set_env()
    fake = FakeApi()
    monkeypatch.setattr("instagram_publisher.instagram_client.Client", lambda delay_range: fake)
    return fake


@pytest.fixture
def run(api: FakeApi, capsys: pytest.CaptureFixture[str]) -> Callable[..., list[str]]:
    """Run a command that must succeed and return its output lines."""

    def execute(*argv: str) -> list[str]:
        assert main(argv) == 0
        return capsys.readouterr().out.splitlines()

    return execute


def test_publish_twice_as_story_then_as_post_and_show_stats(
    api: FakeApi, images: Path, run: Callable[..., list[str]]
) -> None:
    make_files(images, "1.jpg", "2.png")
    folder = str(images)
    assert run("publish", folder, "--dry-run") == ["post  1.jpg", "post  2.png"]
    assert api.username == ""
    assert run("publish", folder) == ["posted  1.jpg", "posted  2.png"]
    assert run("publish", folder) == ["skip  1.jpg", "skip  2.png"]
    assert run("publish", folder, "--as", "post", "--caption", "x") == ["posted  1.jpg", "posted  2.png"]
    assert api.uploads == [
        ("photo story", "1.jpg", ""),
        ("photo story", "2.png", ""),
        ("photo", "1.jpg", "x"),
        ("photo", "2.png", "x"),
    ]
    assert api.loaded_sessions == 2

    # Without the posting date and time.
    rows = [line.split(maxsplit=4)[2:] for line in run("stats")]
    assert sorted(rows) == [
        ["post", "1.jpg", "not synced yet"],
        ["post", "2.png", "not synced yet"],
        ["story", "1.jpg", "not synced yet"],
        ["story", "2.png", "not synced yet"],
    ]


def test_sync_updates_the_stats_of_a_story_and_a_post(images: Path, run: Callable[..., list[str]]) -> None:
    make_files(images, "1.jpg")
    run("publish", str(images))
    run("publish", str(images), "--as", "post")
    assert run("sync") == ["2 media updated, 0 failed"]
    story, post = run("stats")
    assert story.endswith("  1.jpg  1 views  1 likes  1 replies  😂")
    assert post.endswith("  1.jpg  - views  5 likes  4 replies")


def test_listen_updates_the_stats_until_ctrl_c(
    images: Path, run: Callable[..., list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    make_files(images, "1.jpg")
    run("publish", str(images))
    original = Collector.sync

    def sync_once(self: Collector) -> SyncResult:
        original(self)
        # Ctrl-C cannot be sent to one test, so the end of the first round raises it instead.
        raise KeyboardInterrupt

    monkeypatch.setattr(Collector, "sync", sync_once)
    assert run("listen") == []
    (story,) = run("stats")
    assert story.endswith("  1.jpg  1 views  1 likes  1 replies  😂")
