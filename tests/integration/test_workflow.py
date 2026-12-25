"""Publish, sync and list posts through the CLI with a stand-in for aiograpi; nothing reaches Instagram."""

import json
from collections.abc import Callable
from itertools import count
from pathlib import Path
from types import SimpleNamespace

import pytest
from aiograpi.types import Account, DirectThread, Media, Viewer

from instagram_publisher.cli import main
from instagram_publisher.collector import Collector
from instagram_publisher.models import SyncResult
from tests.helpers import make_account, make_files, make_thread, story_reply

TEST_USER_ID = 7
OTHER_USER_ID = 9


class FakeApi:
    """The part of aiograpi's Client that InstagramClient calls."""

    def __init__(self) -> None:
        self.username = ""
        self.user_id: int | None = None
        # The current names on Instagram, whatever the tool is configured with.
        self.names = {TEST_USER_ID: "test_user", OTHER_USER_ID: "other_user"}
        self.logins = 0
        self.reads: list[str] = []
        self.uploads: list[tuple[str, str, str]] = []
        self.loaded_sessions = 0
        self._media_ids = count(1)

    def load_settings(self, path: Path) -> None:
        self.loaded_sessions += 1
        self.user_id = json.loads(path.read_text(encoding="utf-8"))["user_id"]

    def dump_settings(self, path: Path) -> None:
        path.write_text(json.dumps({"user_id": self.user_id}), encoding="utf-8")

    async def login(self, username: str, password: str, relogin: bool = False, verification_code: str = "") -> bool:
        self.logins += 1
        self.username = username
        self.user_id = next(user_id for user_id, name in self.names.items() if name == username)
        return True

    async def account_info(self) -> Account:
        assert self.user_id is not None
        return make_account(self.names[self.user_id])

    async def photo_upload_to_story(self, path: Path, caption: str = "") -> SimpleNamespace:
        return self._upload("photo story", path, caption)

    async def video_upload_to_story(self, path: Path, caption: str, thumbnail: Path) -> SimpleNamespace:
        return self._upload("video story", path, caption)

    async def photo_upload(self, path: Path, caption: str) -> SimpleNamespace:
        return self._upload("photo", path, caption)

    async def clip_upload(self, path: Path, caption: str, thumbnail: Path) -> SimpleNamespace:
        return self._upload("clip", path, caption)

    async def story_viewers(self, story_pk: str) -> list[Viewer]:
        self.reads.append("story_viewers")
        return [Viewer(pk="8", has_liked=True)]

    async def user_medias_paginated_v1(self, user_id: int, amount: int) -> tuple[list[Media], str]:
        self.reads.append("user_medias_paginated_v1")
        return [Media.model_construct(pk="2", media_type=1, like_count=5, comment_count=4)], ""

    async def direct_threads(self, amount: int) -> list[DirectThread]:
        self.reads.append("direct_threads")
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

    def new_client(delay_range: list[int]) -> FakeApi:
        # Each command starts signed out; only the session file carries the account over.
        fake.user_id = None
        return fake

    monkeypatch.setattr("instagram_publisher.instagram_client.Client", new_client)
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
    assert api.logins == 1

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


@pytest.mark.parametrize("command", ["login", "publish", "sync"])
def test_session_of_another_account_stops_the_command(
    command: str,
    api: FakeApi,
    images: Path,
    tmp_path: Path,
    run: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    make_files(images, "1.jpg")
    # A live story, so that sync would have something to read.
    run("publish", str(images))
    rows, uploads = run("stats"), list(api.uploads)
    session_path = tmp_path / "session.json"
    foreign_session = f'{{"user_id":   {OTHER_USER_ID}}}'
    session_path.write_text(foreign_session, encoding="utf-8")

    argv = [command, str(images), "--as", "post"] if command == "publish" else [command]
    assert main(argv) == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert "other_user" in output.err
    # The log is JSON, which doubles the backslashes of the path.
    assert json.dumps(str(session_path))[1:-1] in output.err
    assert (api.uploads, api.reads, api.logins) == (uploads, [], 1)
    assert session_path.read_text(encoding="utf-8") == foreign_session
    assert run("stats") == rows


def test_renamed_account_keeps_its_session(
    api: FakeApi, images: Path, run: Callable[..., list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    make_files(images, "1.jpg")
    assert run("login") == ["logged in as test_user"]
    api.names[TEST_USER_ID] = "new_name"
    assert main(["login"]) == 1
    monkeypatch.setenv("IG_USERNAME", "new_name")
    assert run("login") == ["logged in as new_name"]
    assert run("publish", str(images)) == ["posted  1.jpg"]
    assert run("sync") == ["1 media updated, 0 failed"]
    assert api.logins == 1
