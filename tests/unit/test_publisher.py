import hashlib
import time
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock, call

import pytest
from publisher_library import make_thumbnail

from instagram_publisher.app_logger import AppLogger
from instagram_publisher.errors import AppError, InstagramError, PublishError
from instagram_publisher.models import PostKind, SelectedFile, Upload, UploadType
from instagram_publisher.publisher import Publisher
from instagram_publisher.settings import Settings
from instagram_publisher.store import PostStore
from tests.helpers import OTHER_ACCOUNT, TEST_ACCOUNT, UNLINK_POSTS, make_files, make_post, run_sql


@pytest.fixture
def thumbnail(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Replace the thumbnail by a copy of the video, so that a test can tell which file it came from."""
    mock = MagicMock(spec=make_thumbnail, side_effect=lambda source, target: target.write_bytes(source.read_bytes()))
    monkeypatch.setattr("instagram_publisher.publisher.make_thumbnail", mock)
    return mock


@pytest.fixture
def info(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    mock = MagicMock(spec=AppLogger.info)
    monkeypatch.setattr(AppLogger, "info", mock)
    return mock


def test_publish_records_in_order_and_rerun_skips(
    publisher: Publisher, client: MagicMock, store: PostStore, images: Path
) -> None:
    make_files(images, "2.jpg", "1.jpg")
    before = int(time.time())
    posts = list(publisher.publish(publisher.select(images, UploadType.STORY)))
    assert [entry.post for entry in store.stats()] == posts
    assert [post.media_id for post in posts] == ["ID-story-1.jpg", "ID-story-2.jpg"]
    assert all(
        (post.account, post.account_id) == ("test_user", "7") and before <= post.posted_at <= time.time()
        for post in posts
    )
    assert client.mock_calls[0] == call.login()

    assert list(publisher.publish(publisher.select(images, UploadType.STORY))) == []
    assert client.post.call_count == 2


def test_same_file_is_posted_once_per_kind(
    publisher: Publisher, client: MagicMock, store: PostStore, images: Path
) -> None:
    make_files(images, "1.jpg")
    for upload_type in (UploadType.STORY, UploadType.PHOTO) * 2:
        list(publisher.publish(publisher.select(images, upload_type, "hello")))
    path = images / "1.jpg"
    assert client.post.mock_calls == [
        call(Upload(path, PostKind.STORY, "", None)),
        call(Upload(path, PostKind.POST, "hello", None)),
    ]
    assert [entry.post.kind for entry in store.stats()] == [PostKind.STORY, PostKind.POST]


def test_videos_are_posted_with_a_thumbnail_and_oversized_ones_as_a_shrunk_copy(
    publisher: Publisher, client: MagicMock, images: Path, shrink: MagicMock, thumbnail: MagicMock, info: MagicMock
) -> None:
    (images / "1.jpg").write_bytes(b"image")
    (images / "2.MP4").write_bytes(b"original")
    (images / "3.mp4").write_bytes(b"original")
    (images / "4.mp4").write_bytes(b"small")
    sent: list[tuple[str, bytes, bytes | None]] = []
    temporary: list[Path] = []

    def post(upload: Upload) -> str:
        frame = upload.thumbnail.read_bytes() if upload.thumbnail else None
        sent.append((upload.path.name, upload.path.read_bytes(), frame))
        temporary.extend(path for path in (upload.path, upload.thumbnail) if path and path.parent != images)
        return f"ID-{upload.path.name}"

    client.post.side_effect = post
    posts = list(publisher.publish(publisher.select(images, UploadType.STORY)))

    assert sent == [("1.jpg", b"image", None), ("2.MP4", b"tiny", b"tiny"), ("4.mp4", b"small", b"small")]
    assert len(temporary) == 3
    assert not any(path.exists() for path in temporary)
    assert (images / "2.MP4").read_bytes() == b"original"
    assert posts[1].file_path == str((images / "2.MP4").resolve())
    assert posts[1].sha256 == hashlib.sha256(b"original").hexdigest()
    shrink.assert_called_once()
    assert info.mock_calls == [
        call("Sending to Instagram", file="1.jpg"),
        call("Sending to Instagram", file="2.MP4"),
        call("Sending to Instagram", file="4.mp4"),
    ]


@pytest.mark.parametrize("failing_step", ["shrink", "thumbnail"])
def test_failed_preparation_posts_nothing(
    publisher: Publisher,
    client: MagicMock,
    store: PostStore,
    images: Path,
    shrink: MagicMock,
    thumbnail: MagicMock,
    failing_step: str,
) -> None:
    make_files(images, "1.jpg")
    (images / "2.mp4").write_bytes(b"original 2")
    (images / "3.mp4").write_bytes(b"original 3")
    targets: list[Path] = []

    def fail_second(source: Path, target: Path, **_: object) -> None:
        if targets:
            raise PublishError("ffmpeg failed")
        target.write_bytes(b"tiny")
        targets.append(target)

    {"shrink": shrink, "thumbnail": thumbnail}[failing_step].side_effect = fail_second
    with pytest.raises(PublishError, match="ffmpeg failed"):
        list(publisher.publish(publisher.select(images, UploadType.STORY)))
    client.post.assert_not_called()
    assert store.stats() == []
    assert not targets[0].exists()


def test_failed_login_posts_nothing(
    publisher: Publisher, client: MagicMock, images: Path, shrink: MagicMock, thumbnail: MagicMock
) -> None:
    (images / "1.mp4").write_bytes(b"original")
    client.login.side_effect = InstagramError("wrong password")
    with pytest.raises(InstagramError, match="wrong password"):
        list(publisher.publish(publisher.select(images, UploadType.STORY)))
    client.post.assert_not_called()
    shrink.assert_not_called()


def test_failure_stops_without_retry_and_keeps_earlier_posts(
    publisher: Publisher, client: MagicMock, store: PostStore, images: Path
) -> None:
    make_files(images, "1.jpg", "2.jpg", "3.jpg")
    client.post.side_effect = ["ID1", InstagramError("timeout"), "ID3"]
    with pytest.raises(PublishError) as error:
        list(publisher.publish(publisher.select(images, UploadType.STORY)))
    assert str(error.value) == (
        "Stopped at 2.jpg: timeout. The file may be online anyway, so check Instagram before you run publish again."
    )
    assert client.post.call_count == 2
    assert [entry.post.media_id for entry in store.stats()] == ["ID1"]
    assert [item.already_posted for item in publisher.select(images, UploadType.STORY)] == [True, False, False]


def test_publish_recalculates_both_flags_for_the_confirmed_account(
    publisher: Publisher, client: MagicMock, store: PostStore, images: Path
) -> None:
    # The name last belonged to another account, whose posts select therefore compares with.
    store.history.register(replace(OTHER_ACCOUNT, username=TEST_ACCOUNT.username))
    for name, content in (("1.jpg", b"theirs"), ("2.jpg", b"ours"), ("3.jpg", b"theirs")):
        (images / name).write_bytes(content)
    now = int(time.time())
    for media_id, account, content in (("A", OTHER_ACCOUNT, b"theirs"), ("B", TEST_ACCOUNT, b"ours")):
        store.add_post(make_post(media_id, account, sha256=hashlib.sha256(content).hexdigest(), posted_at=now))
    selection = publisher.select(images, UploadType.STORY)
    assert [file.already_posted for file in selection] == [True, False, True]

    reported: list[SelectedFile] = []
    posts = list(publisher.publish(selection, reported.extend))
    assert [file.already_posted for file in reported] == [False, True, True]
    assert [post.media_id for post in posts] == ["ID-story-1.jpg"]
    client.post.assert_called_once()
    assert store.history.find("test_user") == TEST_ACCOUNT


def test_publish_after_a_rename_needs_no_earlier_login(
    client: MagicMock, store: PostStore, settings: Settings, images: Path
) -> None:
    make_files(images, "1.jpg", "2.jpg")
    renamed = replace(TEST_ACCOUNT, username="new_name")
    client.verified_account = renamed
    publisher = Publisher(client, store, replace(settings, username="new_name"))
    files = publisher.read_files(images, UploadType.STORY)
    store.add_post(make_post(sha256=files[0].sha256, posted_at=int(time.time())))
    (post,) = publisher.publish(files)
    assert (Path(post.file_path).name, post.account, post.account_id) == ("2.jpg", "new_name", "7")
    assert store.history.find("new_name") == renamed
    assert store.history.find("test_user") is None


def test_unlinked_posts_stop_publish_before_the_login(
    publisher: Publisher, client: MagicMock, store: PostStore, images: Path, tmp_path: Path
) -> None:
    make_files(images, "1.jpg")
    files = publisher.read_files(images, UploadType.STORY)
    store.add_post(make_post())
    run_sql(tmp_path / "store.sqlite3", UNLINK_POSTS)
    with pytest.raises(AppError, match="'test_user'.*link-history"):
        list(publisher.publish(files))
    assert client.mock_calls == []


@pytest.fixture
def mixed(store: PostStore, images: Path) -> Path:
    """1.jpg is new, 2.jpg online, 3.mp4 expired, 4.mp4 a copy of 3.mp4."""
    now = int(time.time())
    for name, content in (("1.jpg", b"new"), ("2.jpg", b"live"), ("3.mp4", b"expired"), ("4.mp4", b"expired")):
        (images / name).write_bytes(content)
    for content, age in ((b"live", 0), (b"expired", PostKind.STORY.lifetime_seconds)):
        sha256 = hashlib.sha256(content).hexdigest()
        store.add_post(make_post(content.decode(), sha256=sha256, posted_at=now - age))
    return images


def test_expired_post_of_the_confirmed_account_stops_the_whole_run(
    publisher: Publisher, client: MagicMock, store: PostStore, mixed: Path, shrink: MagicMock, thumbnail: MagicMock
) -> None:
    # The files are not marked yet: only the login tells whose posts count.
    files = publisher.read_files(mixed, UploadType.STORY)
    reported: list[SelectedFile] = []
    with pytest.raises(PublishError, match=r"^Nothing was posted\. Already posted before: 3\.mp4 on [^;]*--again"):
        list(publisher.publish(files, reported.extend))
    assert [file.already_posted for file in reported] == [False, True, False, True]
    client.login.assert_called_once_with()
    client.post.assert_not_called()
    shrink.assert_not_called()
    thumbnail.assert_not_called()
    assert len(store.stats()) == 2


def test_repeat_of_another_account_does_not_stop_the_run(publisher: Publisher, store: PostStore, images: Path) -> None:
    make_files(images, "1.jpg")
    selection = [replace(file, expired_post_at=1) for file in publisher.read_files(images, UploadType.STORY)]
    store.add_post(make_post("theirs", OTHER_ACCOUNT, sha256=selection[0].sha256, posted_at=1))
    assert len(list(publisher.publish(selection))) == 1


@pytest.mark.usefixtures("shrink", "thumbnail")
def test_again_posts_expired_files_but_no_live_ones(publisher: Publisher, client: MagicMock, mixed: Path) -> None:
    files = publisher.read_files(mixed, UploadType.STORY)
    client.post.side_effect = ["ID1", InstagramError("timeout"), "ID3"]
    with pytest.raises(PublishError, match=r"Stopped at 3\.mp4"):
        list(publisher.publish(files, again=True))
    # The same command continues after the file that was posted.
    posts = list(publisher.publish(files, again=True))
    assert [(post.media_id, Path(post.file_path).name) for post in posts] == [("ID3", "3.mp4")]
    assert list(publisher.publish(files, again=True)) == []
    assert client.post.call_count == 3
