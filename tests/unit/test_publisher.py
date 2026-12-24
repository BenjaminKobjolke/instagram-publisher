import hashlib
import threading
import time
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import MagicMock, call

import pytest

from instagram_publisher.app_logger import AppLogger
from instagram_publisher.constants import STATUS_LIFETIME_SECONDS
from instagram_publisher.errors import PublishError, WahaError
from instagram_publisher.publisher import Publisher, _report_progress
from instagram_publisher.store import StatusStore
from instagram_publisher.waha_client import WahaClient
from tests.helpers import make_files, make_post


@pytest.fixture
def client() -> MagicMock:
    mock = MagicMock(spec=WahaClient)
    mock.post_media.side_effect = lambda path: f"ID-{path.name}"
    return mock


@pytest.fixture
def info(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    mock = MagicMock(spec=AppLogger.info)
    monkeypatch.setattr(AppLogger, "info", mock)
    return mock


def _publisher(client: MagicMock, store: StatusStore) -> Publisher:
    return Publisher(client, store, "test")


def test_select_filters_and_orders(client: MagicMock, store: StatusStore, images: Path) -> None:
    make_files(images, "10.jpg", "03.MP4", "02.PNG", "01.jpeg", "Thumbs.db", "DESKTOP.INI", ".photo.jpg")
    (images / "04.jpg").mkdir()
    selection = _publisher(client, store).select(images)
    assert [item.path.name for item in selection] == ["01.jpeg", "02.PNG", "03.MP4", "10.jpg"]
    assert not any(item.already_posted for item in selection)
    assert client.mock_calls == []
    assert store.stats() == []


def test_select_single_file_ignores_the_rest_of_the_folder(client: MagicMock, store: StatusStore, images: Path) -> None:
    make_files(images, "1.jpg", "2.jpg", "3.mov")
    selection = _publisher(client, store).select(images / "2.jpg")
    assert [item.path.name for item in selection] == ["2.jpg"]


def test_unsupported_and_oversized_files_are_all_named(
    client: MagicMock, store: StatusStore, images: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("instagram_publisher.publisher.MAX_FILE_BYTES", 5)
    monkeypatch.setattr("instagram_publisher.publisher.is_available", lambda: False)
    (images / "1.jpg").write_bytes(b"12345")
    publisher = _publisher(client, store)
    assert [item.path.name for item in publisher.select(images)] == ["1.jpg"]

    (images / "2.mp4").write_bytes(b"123456")
    make_files(images, "3.mov")
    with pytest.raises(PublishError, match=r"2\.mp4: .*too large.*install ffmpeg.*; 3\.mov: .*not supported") as error:
        publisher.select(images)
    assert "1.jpg" not in str(error.value)
    with pytest.raises(PublishError, match="not supported"):
        publisher.select(images / "3.mov")


def test_oversized_image_is_rejected_even_with_ffmpeg(
    client: MagicMock, store: StatusStore, images: Path, shrink: MagicMock
) -> None:
    (images / "1.jpg").write_bytes(b"123456")
    with pytest.raises(PublishError, match="too large") as error:
        _publisher(client, store).select(images)
    assert "ffmpeg" not in str(error.value)


def test_oversized_video_is_posted_as_a_shrunk_copy(
    client: MagicMock, store: StatusStore, images: Path, shrink: MagicMock, info: MagicMock
) -> None:
    (images / "1.jpg").write_bytes(b"image")
    (images / "2.MP4").write_bytes(b"original")
    (images / "3.mp4").write_bytes(b"original")
    sent: list[tuple[Path, bytes]] = []

    def post_media(path: Path) -> str:
        sent.append((path, path.read_bytes()))
        return f"ID-{path.name}"

    client.post_media.side_effect = post_media
    publisher = _publisher(client, store)
    selection = publisher.select(images)
    assert [item.needs_shrinking for item in selection] == [False, True, True]
    posts = list(publisher.publish(selection))

    assert [(path.name, data) for path, data in sent] == [("1.jpg", b"image"), ("2.MP4", b"tiny")]
    assert not sent[1][0].exists()
    assert (images / "2.MP4").read_bytes() == b"original"
    assert posts[1].file_path == str((images / "2.MP4").resolve())
    assert posts[1].sha256 == hashlib.sha256(b"original").hexdigest()
    assert info.mock_calls == [
        call("Shrinking video", file="2.MP4"),
        call("Video shrunk", file="2.MP4", size_mb=0.0),
        call("Sending to WAHA", file="1.jpg"),
        call("Sending to WAHA", file="2.MP4"),
    ]

    assert list(publisher.publish(publisher.select(images))) == []
    shrink.assert_called_once()


def test_failed_shrinking_posts_nothing(client: MagicMock, store: StatusStore, images: Path, shrink: MagicMock) -> None:
    make_files(images, "1.jpg")
    (images / "2.mp4").write_bytes(b"original 2")
    (images / "3.mp4").write_bytes(b"original 3")
    targets: list[Path] = []

    def fail_second(source: Path, target: Path) -> None:
        if targets:
            raise PublishError("too long")
        target.write_bytes(b"tiny")
        targets.append(target)

    shrink.side_effect = fail_second
    publisher = _publisher(client, store)
    with pytest.raises(PublishError, match="too long"):
        list(publisher.publish(iter(publisher.select(images))))
    client.post_media.assert_not_called()
    assert store.stats() == []
    assert not targets[0].exists()


def test_empty_or_missing_folder_is_an_error(client: MagicMock, store: StatusStore, images: Path) -> None:
    make_files(images, "Thumbs.db")
    with pytest.raises(PublishError):
        _publisher(client, store).select(images)
    with pytest.raises(PublishError):
        _publisher(client, store).select(images / "missing")


def test_duplicate_file_in_folder_is_skipped(client: MagicMock, store: StatusStore, images: Path) -> None:
    (images / "1.jpg").write_bytes(b"same")
    (images / "2.jpg").write_bytes(b"same")
    selection = _publisher(client, store).select(images)
    assert [item.already_posted for item in selection] == [False, True]


def test_publish_records_in_order_and_rerun_skips(client: MagicMock, store: StatusStore, images: Path) -> None:
    make_files(images, "2.jpg", "1.jpg")
    publisher = _publisher(client, store)
    list(publisher.publish(publisher.select(images)))
    assert [s.post.message_id for s in store.stats()] == ["ID-1.jpg", "ID-2.jpg"]
    assert all(item.already_posted for item in publisher.select(images))
    assert list(publisher.publish(publisher.select(images))) == []


def test_expired_post_can_be_posted_again(client: MagicMock, store: StatusStore, images: Path) -> None:
    make_files(images, "1.jpg")
    publisher = _publisher(client, store)
    sha256 = publisher.select(images)[0].sha256
    store.add_post(make_post(sha256=sha256, posted_at=int(time.time()) - STATUS_LIFETIME_SECONDS - 1))
    assert not publisher.select(images)[0].already_posted


def test_logged_out_session_posts_nothing(client: MagicMock, store: StatusStore, images: Path) -> None:
    make_files(images, "1.jpg")
    client.require_working.side_effect = WahaError("SCAN_QR_CODE")
    publisher = _publisher(client, store)
    with pytest.raises(WahaError):
        list(publisher.publish(publisher.select(images)))
    client.post_media.assert_not_called()


def test_failure_stops_without_retry_and_keeps_earlier_posts(
    client: MagicMock, store: StatusStore, images: Path
) -> None:
    make_files(images, "1.jpg", "2.jpg", "3.jpg")
    client.post_media.side_effect = ["ID1", WahaError("timeout"), "ID3"]
    publisher = _publisher(client, store)
    with pytest.raises(PublishError, match="2.jpg.*phone"):
        list(publisher.publish(publisher.select(images)))
    assert client.post_media.call_count == 2
    assert [item.already_posted for item in publisher.select(images)] == [True, False, False]


@pytest.mark.parametrize("failure", [None, PublishError("x"), KeyboardInterrupt()])
def test_progress_is_logged_until_the_operation_ends(
    failure: BaseException | None, info: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("instagram_publisher.publisher.PROGRESS_SECONDS", 0.01)
    updated_twice = threading.Event()
    info.side_effect = lambda *_, **__: updated_twice.set() if info.call_count >= 3 else None
    threads = threading.active_count()

    with pytest.raises(type(failure)) if failure else nullcontext():
        with _report_progress("Working", file="1.mp4"):
            assert updated_twice.wait(timeout=5)
            if failure:
                raise failure
    assert threading.active_count() == threads
    assert info.mock_calls[:2] == [
        call("Working", file="1.mp4"),
        call("Working, still running", file="1.mp4", seconds=0),
    ]
