"""Sync saved collections with temporary folders and a mocked Instagram session."""

import os
from collections.abc import Iterator
from dataclasses import replace
from datetime import date
from pathlib import Path
from unittest.mock import MagicMock, call

import pytest

from instagram_publisher.collection_sync import CollectionSync
from instagram_publisher.models import DownloadResult, SavedCollection, SavedPost
from tests.helpers import ALBUM, PHOTO, PHOTO_URL, RECIPES, TRAVEL, VIDEO, VIDEO_URL

BOOKS = SavedCollection("30", "Books")
LIMIT = 5
PHOTO_NAME = "20261226_jamesclear [DabcdefghiJ].jpg"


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

    assert sync.sync(parent, LIMIT, reported.append) == DownloadResult(RECIPES.name, 3, 0, False)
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
    assert sync.sync(tmp_path, LIMIT, report.append) == DownloadResult(RECIPES.name, 1, 0, False)
    collections.download.reset_mock()
    report.clear()
    local_date.today.return_value = date(2026, 12, 27)
    collections.posts.side_effect = lambda _: iter([replace(PHOTO, username="renamed")])

    assert sync.sync(tmp_path, LIMIT, report.append) == DownloadResult(RECIPES.name, 0, 0, False)
    assert report == []
    collections.download.assert_not_called()


def test_sync_keeps_streaming_past_known_posts_and_restores_deleted_media(
    sync: CollectionSync, collections: MagicMock, tmp_path: Path, local_date: MagicMock
) -> None:
    report: list[Path] = []
    assert sync.sync(tmp_path, LIMIT, report.append) == DownloadResult(RECIPES.name, 1, 0, False)
    photo_path = report.pop()
    caption = photo_path.with_suffix(".txt")
    caption.write_text("My notes", encoding="utf-8")
    collections.posts.side_effect = lambda _: iter([PHOTO, VIDEO])

    assert sync.sync(tmp_path, LIMIT, report.append) == DownloadResult(RECIPES.name, 1, 0, False)
    assert [path.suffix for path in report] == [".mp4"]
    photo_path.unlink()
    report.clear()

    assert sync.sync(tmp_path, LIMIT, report.append) == DownloadResult(RECIPES.name, 1, 0, False)
    assert report == [photo_path]
    assert caption.read_text(encoding="utf-8") == "My notes"


def test_sync_keeps_a_copy_in_each_collection_and_after_rename(
    sync: CollectionSync, collections: MagicMock, tmp_path: Path, local_date: MagicMock
) -> None:
    collections.collections.return_value = [RECIPES, TRAVEL]
    report: list[Path] = []

    assert sync.sync(tmp_path, LIMIT, report.append) == DownloadResult(RECIPES.name, 1, 0, False)
    assert not (tmp_path / TRAVEL.name).exists()
    assert sync.sync(tmp_path, LIMIT, report.append) == DownloadResult(TRAVEL.name, 1, 0, False)
    assert [path.parent.name for path in report] == [RECIPES.name, TRAVEL.name]
    assert report[0].name == report[1].name

    collections.collections.return_value = [replace(RECIPES, name="Desserts"), TRAVEL]
    assert sync.sync(tmp_path, LIMIT, report.append) == DownloadResult("Desserts", 1, 0, False)
    assert report[-1].parent.name == "Desserts"
    assert all(path.is_file() for path in report)


def test_new_collection_goes_first_then_oldest_folder(
    sync: CollectionSync, collections: MagicMock, tmp_path: Path
) -> None:
    collections.collections.return_value = [RECIPES, TRAVEL, BOOKS]
    collections.posts.side_effect = lambda _: iter(())
    for collection, timestamp in [(RECIPES, 20), (TRAVEL, 10)]:
        folder = tmp_path / collection.name
        folder.mkdir()
        os.utime(folder, (timestamp, timestamp))
    report: list[Path] = []

    for collection in (BOOKS, TRAVEL, RECIPES):
        assert sync.sync(tmp_path, LIMIT, report.append) == DownloadResult(collection.name, 0, 0, False)

    assert collections.posts.call_args_list == [
        call(BOOKS.collection_id),
        call(TRAVEL.collection_id),
        call(RECIPES.collection_id),
    ]


def test_seven_new_posts_are_downloaded_over_three_runs(
    sync: CollectionSync, collections: MagicMock, tmp_path: Path
) -> None:
    posts = [replace(PHOTO, code=f"D{i:010d}") for i in range(7)]
    collections.posts.side_effect = lambda _: iter(posts)
    report: list[Path] = []

    for count, limit_reached in [(5, True), (2, False), (0, False)]:
        assert sync.sync(tmp_path, LIMIT, report.append) == DownloadResult(RECIPES.name, count, 0, limit_reached)

    assert len(set(report)) == len(report) == collections.download.call_count == len(posts)


def test_limit_stops_before_requesting_the_next_page(
    sync: CollectionSync, collections: MagicMock, tmp_path: Path
) -> None:
    def posts_with_unread_page(_: str) -> Iterator[SavedPost]:
        yield ALBUM
        pytest.fail("The next page was requested after the limit")

    collections.posts.side_effect = posts_with_unread_page
    report: list[Path] = []

    assert sync.sync(tmp_path, 1, report.append) == DownloadResult(RECIPES.name, 1, 0, True)
    assert len(report) == collections.download.call_count == 2


def test_no_collections_skips_posts_and_folders(sync: CollectionSync, collections: MagicMock, tmp_path: Path) -> None:
    collections.collections.return_value = []
    report: list[Path] = []

    assert sync.sync(tmp_path, LIMIT, report.append) is None
    collections.posts.assert_not_called()
    assert not list(tmp_path.iterdir())
    assert report == []


def test_sync_creates_windows_safe_folders_and_disambiguates_collisions(
    sync: CollectionSync, collections: MagicMock, tmp_path: Path
) -> None:
    names = ['A<>:"/\\|?*\x01\x7fZ. ', "CON", "lpt9.jpg", "... ", "Trip?", "trip*", "trip_ [5]", "COM0"]
    collections.collections.return_value = [SavedCollection(str(i), name) for i, name in enumerate(names, 1)]
    collections.posts.side_effect = lambda _: iter(())
    report: list[Path] = []

    expected_names = [
        "A___________Z",
        "_CON",
        "_lpt9.jpg",
        "_",
        "Trip_ [5] [5]",
        "trip_ [6]",
        "trip_ [5]",
        "COM0",
    ]
    for name in expected_names:
        assert sync.sync(tmp_path, LIMIT, report.append) == DownloadResult(name, 0, 0, False)
    assert {path.name for path in tmp_path.iterdir()} == set(expected_names)
