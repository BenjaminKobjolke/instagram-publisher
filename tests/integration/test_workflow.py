"""Publish and list posts through the CLI with a stand-in for aiograpi; nothing reaches Instagram."""

from collections.abc import Callable
from itertools import count
from pathlib import Path
from types import SimpleNamespace

import pytest

from instagram_publisher.cli import main
from tests.helpers import make_files


class FakeApi:
    """The part of aiograpi's Client that InstagramClient calls."""

    def __init__(self) -> None:
        self.username = ""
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

    def _upload(self, method: str, path: Path, caption: str) -> SimpleNamespace:
        self.uploads.append((method, path.name, caption))
        return SimpleNamespace(pk=next(self._media_ids))


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch, set_env: Callable[[], Path]) -> FakeApi:
    set_env()
    fake = FakeApi()
    monkeypatch.setattr("instagram_publisher.instagram_client.Client", lambda delay_range: fake)
    return fake


def test_publish_twice_as_story_then_as_post_and_show_stats(
    api: FakeApi, images: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    make_files(images, "1.jpg", "2.png")

    def run(*argv: str) -> list[str]:
        assert main(argv) == 0
        return capsys.readouterr().out.splitlines()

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
