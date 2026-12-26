"""Sync saved collections with temporary folders and a mocked Instagram session."""

from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from instagram_publisher.app_logger import AppLogger
from instagram_publisher.collection_client import CollectionClient
from instagram_publisher.collection_sync import CollectionSync
from instagram_publisher.errors import InstagramError
from instagram_publisher.models import DownloadResult, SavedCollection, SavedPost

RECIPES = SavedCollection("10", "Recipes")
TRAVEL = SavedCollection("20", "Travel")
PHOTO_URL = "https://example.test/photo.jpg"
VIDEO_URL = "https://example.test/video.mp4"
PHOTO = SavedPost("DabcdefghiJ", "jamesclear", "Crème brûlée", (PHOTO_URL,))
ALBUM = SavedPost("B-fKL9q_eab", "some.user", "Album caption", (PHOTO_URL, VIDEO_URL))
VIDEO = SavedPost("Dsecond1234", "some.user", "", (VIDEO_URL,))
PHOTO_NAME = "20261226_jamesclear [DabcdefghiJ].jpg"


def write_download(url: str, name: str, folder: Path) -> Path:
    path = folder / f"{name}{Path(url).suffix}"
    path.write_text(url, encoding="utf-8")
    return path


@pytest.fixture
def collections() -> MagicMock:
    mock = MagicMock(spec=CollectionClient)
    mock.collections.return_value = [RECIPES]
    mock.posts.side_effect = lambda _: iter([PHOTO])
    mock.download.side_effect = write_download
    return mock


@pytest.fixture
def sync(client: MagicMock, collections: MagicMock) -> CollectionSync:
    return CollectionSync(client, collections)


@pytest.fixture
def local_date() -> Iterator[MagicMock]:
    with patch("instagram_publisher.collection_sync.date", autospec=True) as mock:
        mock.today.return_value = date(2026, 12, 26)
        yield mock


@pytest.fixture
def warning() -> Iterator[MagicMock]:
    with patch.object(AppLogger, "warning", autospec=True) as mock:
        yield mock


def test_sync_saves_single_posts_albums_and_one_utf8_caption_each(
    sync: CollectionSync, collections: MagicMock, tmp_path: Path, local_date: MagicMock, client: MagicMock
) -> None:
    collections.posts.side_effect = None
    collections.posts.return_value = iter([PHOTO, ALBUM, VIDEO])
    reported: list[Path] = []
    parent = tmp_path / "missing" / "parent"
    folder = parent / RECIPES.name
    expected_media = {
        PHOTO_NAME: PHOTO_URL,
        "20261226_some.user 01 [B-fKL9q_eab].jpg": PHOTO_URL,
        "20261226_some.user 02 [B-fKL9q_eab].mp4": VIDEO_URL,
        "20261226_some.user [Dsecond1234].mp4": VIDEO_URL,
    }
    expected_captions = {
        Path(PHOTO_NAME).with_suffix(".txt").name: PHOTO.caption,
        "20261226_some.user 01 [B-fKL9q_eab].txt": ALBUM.caption,
    }

    assert sync.sync(parent, reported.append) == DownloadResult(3, 0, 0)
    assert reported == [folder / name for name in expected_media]
    assert {path.name: path.read_text(encoding="utf-8") for path in folder.iterdir()} == (
        expected_media | expected_captions
    )
    client.login.assert_called_once_with()
    collections.posts.assert_called_once_with(RECIPES.collection_id)


def test_repeat_run_skips_by_code_after_date_and_username_change(
    sync: CollectionSync, collections: MagicMock, tmp_path: Path, local_date: MagicMock
) -> None:
    report: list[Path] = []
    assert sync.sync(tmp_path, report.append) == DownloadResult(1, 0, 0)
    collections.download.reset_mock()
    report.clear()
    local_date.today.return_value = date(2026, 12, 27)
    collections.posts.side_effect = lambda _: iter([replace(PHOTO, username="renamed")])

    assert sync.sync(tmp_path, report.append) == DownloadResult(0, 1, 0)
    assert report == []
    collections.download.assert_not_called()


def test_sync_keeps_streaming_past_known_posts_and_restores_deleted_media(
    sync: CollectionSync, collections: MagicMock, tmp_path: Path, local_date: MagicMock
) -> None:
    report: list[Path] = []
    assert sync.sync(tmp_path, report.append) == DownloadResult(1, 0, 0)
    photo_path = report.pop()
    caption = photo_path.with_suffix(".txt")
    caption.write_text("My notes", encoding="utf-8")
    collections.posts.side_effect = lambda _: iter([PHOTO, VIDEO])

    assert sync.sync(tmp_path, report.append) == DownloadResult(1, 1, 0)
    assert [path.suffix for path in report] == [".mp4"]
    photo_path.unlink()
    report.clear()

    assert sync.sync(tmp_path, report.append) == DownloadResult(1, 1, 0)
    assert report == [photo_path]
    assert caption.read_text(encoding="utf-8") == "My notes"


def test_sync_keeps_a_copy_in_each_collection_and_after_rename(
    sync: CollectionSync, collections: MagicMock, tmp_path: Path, local_date: MagicMock
) -> None:
    collections.collections.return_value = [RECIPES, TRAVEL]
    report: list[Path] = []

    assert sync.sync(tmp_path, report.append) == DownloadResult(2, 0, 0)
    assert [path.parent.name for path in report] == [RECIPES.name, TRAVEL.name]
    assert report[0].name == report[1].name

    collections.collections.return_value = [replace(RECIPES, name="Desserts"), TRAVEL]
    assert sync.sync(tmp_path, report.append) == DownloadResult(1, 1, 0)
    assert report[-1].parent.name == "Desserts"
    assert all(path.is_file() for path in report)


def test_sync_cleans_up_a_failed_album_continues_and_retries_it_on_the_next_run(
    sync: CollectionSync, collections: MagicMock, tmp_path: Path, warning: MagicMock
) -> None:
    collections.posts.side_effect = lambda _: iter([ALBUM, PHOTO])

    def fail_video(url: str, name: str, folder: Path) -> Path:
        path = write_download(url, name, folder)
        if url == VIDEO_URL:
            raise InstagramError("download disconnected")
        return path

    collections.download.side_effect = fail_video
    report: list[Path] = []

    assert sync.sync(tmp_path, report.append) == DownloadResult(1, 0, 1)
    assert len(report) == 1
    photo = report[0]
    assert set(photo.parent.iterdir()) == {photo, photo.with_suffix(".txt")}
    warning.assert_called_once()

    collections.download.side_effect = write_download
    report.clear()
    assert sync.sync(tmp_path, report.append) == DownloadResult(1, 1, 0)
    assert [path.suffix for path in report] == [".jpg", ".mp4"]


def test_sync_counts_missing_links_as_one_failed_post(
    sync: CollectionSync, collections: MagicMock, tmp_path: Path, warning: MagicMock
) -> None:
    collections.posts.side_effect = lambda _: iter([replace(ALBUM, urls=())])
    report: list[Path] = []

    assert sync.sync(tmp_path, report.append) == DownloadResult(0, 0, 1)
    assert not list((tmp_path / RECIPES.name).iterdir())
    assert report == []
    collections.download.assert_not_called()
    warning.assert_called_once()


def test_sync_cleans_up_when_a_download_is_interrupted(
    sync: CollectionSync, collections: MagicMock, tmp_path: Path
) -> None:
    collections.posts.side_effect = lambda _: iter([ALBUM])

    def interrupt_video(url: str, name: str, folder: Path) -> Path:
        path = write_download(url, name, folder)
        if url == VIDEO_URL:
            raise KeyboardInterrupt
        return path

    collections.download.side_effect = interrupt_video
    report: list[Path] = []

    with pytest.raises(KeyboardInterrupt):
        sync.sync(tmp_path, report.append)
    assert not list((tmp_path / RECIPES.name).iterdir())
    assert report == []


def test_sync_rolls_back_an_album_if_a_destination_is_occupied(
    sync: CollectionSync, collections: MagicMock, tmp_path: Path, local_date: MagicMock
) -> None:
    occupied = tmp_path / RECIPES.name / "20261226_some.user 02 [B-fKL9q_eab].mp4"
    occupied.mkdir(parents=True)
    collections.posts.side_effect = lambda _: iter([ALBUM])
    report: list[Path] = []

    with pytest.raises(FileExistsError):
        sync.sync(tmp_path, report.append)
    assert set(occupied.parent.iterdir()) == {occupied}
    assert occupied.is_dir()
    assert report == []


def test_error_listing_posts_stops_the_run_after_already_saved_posts(
    sync: CollectionSync, collections: MagicMock, tmp_path: Path
) -> None:
    def fail_after_one_post(_: str) -> Iterator[SavedPost]:
        yield PHOTO
        raise InstagramError("next page offline")

    collections.collections.return_value = [RECIPES, TRAVEL]
    collections.posts.side_effect = fail_after_one_post
    report: list[Path] = []

    with pytest.raises(InstagramError, match="next page offline"):
        sync.sync(tmp_path, report.append)
    collections.posts.assert_called_once_with(RECIPES.collection_id)
    assert len(report) == 1 and report[0].is_file()
    assert not (tmp_path / TRAVEL.name).exists()


def test_error_listing_collections_stops_the_run(sync: CollectionSync, collections: MagicMock, tmp_path: Path) -> None:
    collections.collections.side_effect = InstagramError("collection list offline")
    report: list[Path] = []

    with pytest.raises(InstagramError, match="collection list offline"):
        sync.sync(tmp_path, report.append)
    collections.posts.assert_not_called()
    assert report == []


def test_sync_creates_windows_safe_folders_and_disambiguates_collisions(
    sync: CollectionSync, collections: MagicMock, tmp_path: Path
) -> None:
    names = ['A<>:"/\\|?*\x01\x7fZ. ', "CON", "lpt9.jpg", "... ", "Trip?", "trip*", "trip_ [5]", "COM0"]
    collections.collections.return_value = [SavedCollection(str(i), name) for i, name in enumerate(names, 1)]
    collections.posts.side_effect = lambda _: iter(())
    report: list[Path] = []

    assert sync.sync(tmp_path, report.append) == DownloadResult(0, 0, 0)
    assert {path.name for path in tmp_path.iterdir()} == {
        "A___________Z",
        "_CON",
        "_lpt9.jpg",
        "_",
        "Trip_ [5] [5]",
        "trip_ [6]",
        "trip_ [5]",
        "COM0",
    }


def test_bad_parent_fails_before_login(sync: CollectionSync, client: MagicMock, tmp_path: Path) -> None:
    parent = tmp_path / "file"
    parent.touch()
    report: list[Path] = []

    with pytest.raises(FileExistsError):
        sync.sync(parent, report.append)
    client.login.assert_not_called()
