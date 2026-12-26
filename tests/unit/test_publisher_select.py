import time
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from instagram_publisher.constants import (
    MAX_CAPTION_CHARS,
    POST_MAX_VIDEO_SECONDS,
    STORY_MAX_VIDEO_SECONDS,
)
from instagram_publisher.errors import AppError, PublishError
from instagram_publisher.models import PostKind
from instagram_publisher.publisher import Publisher
from instagram_publisher.settings import Settings
from instagram_publisher.store import PostStore
from tests.helpers import OTHER_ACCOUNT, TEST_ACCOUNT, UNLINK_POSTS, make_files, make_post, run_sql


def test_select_filters_and_orders(
    publisher: Publisher, client: MagicMock, store: PostStore, images: Path, duration: MagicMock
) -> None:
    make_files(images, "10.jpg", "03.MP4", "02.PNG", "01.jpeg", "Thumbs.db", "DESKTOP.INI", ".photo.jpg")
    (images / "04.jpg").mkdir()
    selection = publisher.select(images, PostKind.STORY)
    assert [item.path.name for item in selection] == ["01.jpeg", "02.PNG", "03.MP4", "10.jpg"]
    assert all(item.kind is PostKind.STORY for item in selection)
    assert not any(item.already_posted or item.needs_shrinking for item in selection)
    assert client.mock_calls == []
    assert store.stats() == []


def test_select_single_file_ignores_the_rest_of_the_folder(publisher: Publisher, images: Path) -> None:
    make_files(images, "1.jpg", "2.jpg", "3.mov")
    selection = publisher.select(images / "2.jpg", PostKind.STORY)
    assert [item.path.name for item in selection] == ["2.jpg"]


def test_empty_or_missing_folder_is_an_error(publisher: Publisher, images: Path) -> None:
    make_files(images, "Thumbs.db", "1.txt")
    with pytest.raises(PublishError, match="No .jpg"):
        publisher.select(images, PostKind.STORY)
    with pytest.raises(PublishError, match="Not a file or folder"):
        publisher.select(images / "missing", PostKind.STORY)


def test_all_bad_files_are_named_before_any_login(
    publisher: Publisher, client: MagicMock, images: Path, duration: MagicMock, shrink: MagicMock
) -> None:
    (images / "1.jpg").write_bytes(b"12345")
    (images / "2.jpg").write_bytes(b"123456")
    make_files(images, "3.mov", "4.mp4", "5.mp4", "6.png")
    (images / "6.txt").write_text("x" * (MAX_CAPTION_CHARS + 1), encoding="utf-8")
    duration.side_effect = [POST_MAX_VIDEO_SECONDS + 1, PublishError("5.mp4: ffprobe failed")]
    with pytest.raises(PublishError) as error:
        publisher.select(images, PostKind.POST)
    message = str(error.value)
    assert "1.jpg" not in message
    expected = (
        "2.jpg: too large",
        "3.mov: format is not supported",
        "4.mp4: 901.00 s",
        "5.mp4: ffprobe",
        "6.png: the cap",
    )
    positions = [message.index(text) for text in expected]
    assert positions == sorted(positions)
    assert client.mock_calls == []


def test_video_without_ffmpeg_is_rejected(
    publisher: Publisher, images: Path, duration: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("instagram_publisher.publisher.is_available", lambda: False)
    make_files(images, "1.jpg", "2.mp4")
    with pytest.raises(PublishError, match="2.mp4: videos need ffmpeg and ffprobe on the PATH"):
        publisher.select(images, PostKind.STORY)
    duration.assert_not_called()
    assert len(publisher.select(images / "1.jpg", PostKind.STORY)) == 1


@pytest.mark.parametrize(
    ("kind", "limit"), [(PostKind.STORY, STORY_MAX_VIDEO_SECONDS), (PostKind.POST, POST_MAX_VIDEO_SECONDS)]
)
def test_video_length_limit_depends_on_the_kind(
    publisher: Publisher, images: Path, duration: MagicMock, kind: PostKind, limit: int
) -> None:
    make_files(images, "1.mp4")
    duration.return_value = float(limit)
    assert len(publisher.select(images, kind)) == 1
    duration.return_value = limit + 0.5
    with pytest.raises(PublishError, match=f"1.mp4: {limit}.50 s.*at most {limit} s"):
        publisher.select(images, kind)


def test_only_oversized_videos_are_marked_for_shrinking(
    publisher: Publisher, images: Path, duration: MagicMock, shrink: MagicMock
) -> None:
    for name, content in (("1.jpg", b"12345"), ("2.mp4", b"12345"), ("3.MP4", b"123456")):
        (images / name).write_bytes(content)
    selection = publisher.select(images, PostKind.STORY)
    assert [item.needs_shrinking for item in selection] == [False, False, True]


def test_caption_file_wins_over_the_shared_caption(publisher: Publisher, images: Path) -> None:
    make_files(images, "1.jpg", "2.v2.jpg", "3.jpg", "4.jpg")
    (images / "2.v2.txt").write_text("\n Grüße 💚\nzwei \n", encoding="utf-8")
    (images / "3.txt").write_text("notepad", encoding="utf-8-sig")
    (images / "4.txt").touch()
    selection = publisher.select(images, PostKind.POST, "shared")
    assert [item.caption for item in selection] == ["shared", "Grüße 💚\nzwei", "notepad", ""]


def test_story_ignores_captions(publisher: Publisher, images: Path) -> None:
    make_files(images, "1.jpg")
    (images / "1.txt").write_bytes(b"\xff")
    assert [item.caption for item in publisher.select(images, PostKind.STORY, "shared")] == [""]


def test_caption_length_limit(publisher: Publisher, images: Path) -> None:
    make_files(images, "1.jpg")
    assert len(publisher.select(images, PostKind.POST, "x" * MAX_CAPTION_CHARS)) == 1
    with pytest.raises(PublishError, match="1.jpg: the caption has 2201 characters"):
        publisher.select(images, PostKind.POST, "x" * (MAX_CAPTION_CHARS + 1))


def test_caption_file_that_is_not_utf8_is_named(publisher: Publisher, images: Path) -> None:
    make_files(images, "1.jpg")
    (images / "1.txt").write_bytes("Grüße".encode("latin-1"))
    with pytest.raises(PublishError, match="1.txt: the caption file is not UTF-8"):
        publisher.select(images, PostKind.POST)


def test_duplicate_file_in_folder_is_skipped(publisher: Publisher, images: Path) -> None:
    (images / "1.jpg").write_bytes(b"same")
    (images / "2.jpg").write_bytes(b"same")
    selection = publisher.select(images, PostKind.STORY)
    assert [item.already_posted for item in selection] == [False, True]


def test_live_post_blocks_only_its_own_kind_and_account(publisher: Publisher, store: PostStore, images: Path) -> None:
    make_files(images, "1.jpg")
    sha256 = publisher.select(images, PostKind.STORY)[0].sha256
    now = int(time.time())
    store.add_post(make_post("other", OTHER_ACCOUNT, PostKind.POST, sha256=sha256, posted_at=now))
    store.add_post(make_post("mine", sha256=sha256, posted_at=now))
    assert publisher.select(images, PostKind.STORY)[0].already_posted
    assert not publisher.select(images, PostKind.POST)[0].already_posted


@pytest.mark.parametrize("kind", PostKind)
def test_expired_post_is_marked_for_its_own_kind(
    publisher: Publisher, store: PostStore, images: Path, kind: PostKind
) -> None:
    make_files(images, "1.jpg")
    (file,) = publisher.read_files(images, kind)
    expired = int(time.time()) - kind.lifetime_seconds
    store.add_post(make_post(kind=kind, sha256=file.sha256, posted_at=expired))
    store.add_post(make_post("other", OTHER_ACCOUNT, kind, sha256=file.sha256, posted_at=expired + 5))
    marks = {
        other: [(item.already_posted, item.expired_post_at) for item in publisher.select(images, other)]
        for other in PostKind
    }
    assert marks == {other: [(False, expired if other is kind else None)] for other in PostKind}


@pytest.fixture
def live_story(store: PostStore, publisher: Publisher, images: Path) -> None:
    """1.jpg is online as a story of the test account."""
    make_files(images, "1.jpg")
    (file,) = publisher.read_files(images, PostKind.STORY)
    store.add_post(make_post(sha256=file.sha256, posted_at=int(time.time())))


@pytest.mark.usefixtures("live_story")
def test_renamed_account_still_knows_its_posts(
    client: MagicMock, store: PostStore, settings: Settings, images: Path
) -> None:
    store.history.register(replace(TEST_ACCOUNT, username="new_name"))
    renamed = Publisher(client, store, replace(settings, username="New_Name"))
    assert renamed.select(images, PostKind.STORY)[0].already_posted
    assert client.mock_calls == []


@pytest.mark.usefixtures("live_story")
def test_reused_name_does_not_inherit_the_posts(publisher: Publisher, store: PostStore, images: Path) -> None:
    store.history.register(replace(OTHER_ACCOUNT, username=TEST_ACCOUNT.username))
    assert not publisher.select(images, PostKind.STORY)[0].already_posted


@pytest.mark.usefixtures("live_story")
def test_select_refuses_an_unconfirmed_name(
    client: MagicMock, store: PostStore, settings: Settings, images: Path
) -> None:
    with pytest.raises(AppError, match="'new_name' has not been confirmed yet"):
        Publisher(client, store, replace(settings, username="new_name")).select(images, PostKind.STORY)


@pytest.mark.usefixtures("live_story")
def test_select_refuses_unlinked_posts(publisher: Publisher, images: Path, tmp_path: Path) -> None:
    run_sql(tmp_path / "store.sqlite3", UNLINK_POSTS)
    with pytest.raises(AppError, match="'test_user'.*link-history"):
        publisher.select(images, PostKind.STORY)
