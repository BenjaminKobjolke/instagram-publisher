"""Share existing posts and publish carousels through the CLI; nothing reaches Instagram."""

from collections.abc import Callable
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from publisher_library import format_local_time

from instagram_publisher.cli import main
from tests.fake_api import FakeApi
from tests.helpers import NOW, REEL, make_files, query, run_sql


@pytest.mark.usefixtures("clock")
def test_repost_warns_before_it_shares_the_same_post_twice(
    api: FakeApi, run: Callable[..., list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    shared_before = f"(already shared on {format_local_time(NOW)})"
    assert run("publish", REEL, "--as", "repost", "--dry-run") == ["repost  DhHpkwuNMXD"]
    assert run("publish", REEL, "--as", "story", "--dry-run") == ["story  DhHpkwuNMXD"]
    assert (api.logins, api.reads, api.shares) == (0, [], [])

    assert run("publish", REEL, "--as", "repost") == ["reposted  DhHpkwuNMXD  by jamesclear"]
    checks = (api.logins, api.loaded_sessions)
    assert run("publish", REEL, "--as", "repost", "--dry-run") == [f"repost  DhHpkwuNMXD  {shared_before}"]
    assert run("publish", REEL, "--as", "repost", "--dry-run", "--again") == [f"repost  DhHpkwuNMXD  {shared_before}"]
    assert run("publish", REEL, "--as", "story", "--dry-run") == ["story  DhHpkwuNMXD"]
    assert (api.logins, api.loaded_sessions) == checks

    assert main(["publish", REEL, "--as", "repost"]) == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert f"DhHpkwuNMXD was already reposted on {format_local_time(NOW)}. Add --again" in output.err
    assert (api.reads, api.shares) == (["media_info_v1"], [("repost", "123_55")])

    assert run("publish", REEL, "--as", "repost", "--again") == ["reposted  DhHpkwuNMXD  by jamesclear"]
    assert run("publish", REEL, "--as", "story") == ["shared to story  DhHpkwuNMXD  by jamesclear"]
    assert api.shares == [("repost", "123_55"), ("repost", "123_55"), ("story", "123_55")]
    assert run("stats", "--offline") == ["Instagram: @test_user", "Followers: not synced yet"]


def test_repost_of_a_downloaded_file_shares_the_original_post(
    api: FakeApi, images: Path, run: Callable[..., list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    name = "Video by jamesclear-[DhHpkwuNMXD].mp4"
    make_files(images, name)
    assert run("publish", str(images / name), "--as", "repost", "--dry-run") == ["repost  DhHpkwuNMXD"]
    assert run("publish", str(images / name), "--as", "repost") == ["reposted  DhHpkwuNMXD  by jamesclear"]
    assert (api.shares, api.uploads) == ([("repost", "123_55")], [])
    # The link leads to the same post.
    assert main(["publish", REEL, "--as", "repost"]) == 1
    assert "DhHpkwuNMXD was already reposted" in capsys.readouterr().err


@pytest.mark.usefixtures("duration")
def test_downloaded_file_as_story_is_uploaded(
    api: FakeApi, images: Path, run: Callable[..., list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("instagram_publisher.publisher.make_thumbnail", lambda source, target: None)
    name = "Video by jamesclear-[DhHpkwuNMXD].mp4"
    make_files(images, name)
    assert run("publish", str(images / name), "--as", "story") == [f"posted  {name}"]
    assert (api.shares, api.uploads) == ([], [("video story", name, "")])


def test_carousel_is_one_post_and_its_images_can_still_be_posted(
    api: FakeApi, tmp_path: Path, run: Callable[..., list[str]]
) -> None:
    # The name of a folder must not make it a video.
    folder = tmp_path / "album.mp4"
    folder.mkdir()
    make_files(folder, "2.png", "1.jpg")
    command = ("publish", str(folder), "--as", "carousel", "--caption", "x")
    assert run(*command, "--dry-run") == ["post  album.mp4  x"]
    assert (api.logins, api.uploads) == (0, [])
    assert run(*command) == ["posted  album.mp4"]
    assert run(*command) == ["skip  album.mp4"]
    assert api.albums == [["1.jpg", "2.png"]]
    assert run("publish", str(folder / "1.jpg"), "--as", "photo") == ["posted  1.jpg"]
    assert api.uploads == [("album", "album.mp4", "x"), ("photo", "1.jpg", "")]
    assert query(tmp_path / "cli.sqlite3", "SELECT kind, file_path FROM posts ORDER BY rowid") == [
        ("post", str(folder.resolve())),
        ("post", str((folder / "1.jpg").resolve())),
    ]


def test_repost_that_cannot_be_saved_is_reported_as_shared(
    api: FakeApi, tmp_path: Path, run: Callable[..., list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    run("login")
    trigger = "CREATE TRIGGER fail BEFORE INSERT ON reposts BEGIN SELECT RAISE(ABORT, 'broken'); END;"
    run_sql(tmp_path / "cli.sqlite3", trigger)
    assert main(["publish", REEL, "--as", "repost"]) == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert "DhHpkwuNMXD was reposted, but the tool could not remember it: broken" in output.err
    assert api.shares == [("repost", "123_55")]


@pytest.fixture
def reels(images: Path, duration: MagicMock, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr("instagram_publisher.publisher.make_thumbnail", lambda source, target: None)
    make_files(images, "1.mp4", "2.mp4")
    return images


def test_ai_label_is_requested_and_checked_for_each_reel(
    api: FakeApi, reels: Path, run: Callable[..., list[str]]
) -> None:
    command = ("publish", str(reels), "--as", "reel", "--caption", "x", "--ai-label")
    assert run(*command, "--dry-run") == ["post  1.mp4  x  (AI label)", "post  2.mp4  x  (AI label)"]
    assert (api.logins, api.uploads, api.reads) == (0, [], [])
    assert run(*command) == ["posted  1.mp4", "posted  2.mp4"]
    assert (api.labeled, api.reads) == (["1.mp4", "2.mp4"], ["media/1/info/", "media/2/info/"])


def test_reel_without_the_option_has_no_label(api: FakeApi, reels: Path, run: Callable[..., list[str]]) -> None:
    assert run("publish", str(reels / "1.mp4"), "--as", "reel") == ["posted  1.mp4"]
    assert (api.uploads, api.labeled, api.reads) == ([("clip", "1.mp4", "")], [], [])


@pytest.mark.parametrize(
    ("answer", "message"),
    [({}, "without the AI label"), ({"ai_label_info": "?"}, "could not be checked")],
    ids=["missing", "unreadable"],
)
def test_reel_without_its_label_is_recorded_and_has_its_own_exit_code(
    answer: dict[str, object],
    message: str,
    api: FakeApi,
    reels: Path,
    tmp_path: Path,
    run: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    api.label_answer = answer
    assert main(["publish", str(reels), "--as", "reel", "--ai-label"]) == 3
    output = capsys.readouterr()
    assert output.out == "posted  1.mp4\n"
    assert "1.mp4 is online as media 1" in output.err
    assert message in output.err
    assert query(tmp_path / "cli.sqlite3", "SELECT media_id FROM posts") == [("1",)]
    assert run("publish", str(reels / "1.mp4"), "--as", "reel", "--ai-label", "--again") == ["skip  1.mp4"]
    assert [name for _, name, _ in api.uploads] == ["1.mp4"]
