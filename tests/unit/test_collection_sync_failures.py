"""Failures and interruptions while CollectionSync saves collections; the normal runs have their own tests."""

import os
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock, call

import pytest

from instagram_publisher.collection_sync import CollectionSync
from instagram_publisher.errors import InstagramError
from instagram_publisher.models import DownloadResult, SavedPost
from tests.helpers import ALBUM, PHOTO, RECIPES, TRAVEL, VIDEO, VIDEO_URL, write_download

LIMIT = 5


def test_failed_download_uses_limit_but_missing_links_do_not(
    sync: CollectionSync, collections: MagicMock, tmp_path: Path, warning: MagicMock
) -> None:
    collections.posts.side_effect = lambda _: iter([replace(ALBUM, urls=()), PHOTO, VIDEO])
    collections.download.side_effect = InstagramError("download disconnected")
    report: list[Path] = []

    assert sync.sync(tmp_path, 1, report.append) == DownloadResult(RECIPES.name, 0, 2, True)
    collections.download.assert_called_once()
    assert warning.call_count == 2
    assert report == []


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

    assert sync.sync(tmp_path, LIMIT, report.append) == DownloadResult(RECIPES.name, 1, 1, False)
    assert len(report) == 1
    photo = report[0]
    assert set(photo.parent.iterdir()) == {photo, photo.with_suffix(".txt")}
    warning.assert_called_once()

    collections.download.side_effect = write_download
    report.clear()
    assert sync.sync(tmp_path, LIMIT, report.append) == DownloadResult(RECIPES.name, 1, 0, False)
    assert [path.suffix for path in report] == [".jpg", ".mp4"]


def test_sync_counts_missing_links_as_one_failed_post(
    sync: CollectionSync, collections: MagicMock, tmp_path: Path, warning: MagicMock
) -> None:
    collections.posts.side_effect = lambda _: iter([replace(ALBUM, urls=())])
    report: list[Path] = []

    assert sync.sync(tmp_path, LIMIT, report.append) == DownloadResult(RECIPES.name, 0, 1, False)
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
        sync.sync(tmp_path, LIMIT, report.append)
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
        sync.sync(tmp_path, LIMIT, report.append)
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
        sync.sync(tmp_path, LIMIT, report.append)
    collections.posts.assert_called_once_with(RECIPES.collection_id)
    assert len(report) == 1 and report[0].is_file()
    assert not (tmp_path / TRAVEL.name).exists()


def test_folder_turn_is_marked_before_reading_posts_even_if_listing_fails(
    sync: CollectionSync, collections: MagicMock, tmp_path: Path
) -> None:
    collections.collections.return_value = [RECIPES, TRAVEL]
    for collection, timestamp in [(RECIPES, 10), (TRAVEL, 20)]:
        folder = tmp_path / collection.name
        folder.mkdir()
        os.utime(folder, (timestamp, timestamp))

    def read_posts(collection_id: str) -> Iterator[SavedPost]:
        if collection_id == RECIPES.collection_id:
            assert (tmp_path / RECIPES.name).stat().st_mtime > 20
            raise InstagramError("first page offline")
        return iter(())

    collections.posts.side_effect = read_posts
    report: list[Path] = []

    with pytest.raises(InstagramError, match="first page offline"):
        sync.sync(tmp_path, LIMIT, report.append)
    assert sync.sync(tmp_path, LIMIT, report.append) == DownloadResult(TRAVEL.name, 0, 0, False)
    assert collections.posts.call_args_list == [call(RECIPES.collection_id), call(TRAVEL.collection_id)]


def test_error_listing_collections_stops_the_run(sync: CollectionSync, collections: MagicMock, tmp_path: Path) -> None:
    collections.collections.side_effect = InstagramError("collection list offline")
    report: list[Path] = []

    with pytest.raises(InstagramError, match="collection list offline"):
        sync.sync(tmp_path, LIMIT, report.append)
    collections.posts.assert_not_called()
    assert report == []


def test_bad_parent_fails_before_login(sync: CollectionSync, client: MagicMock, tmp_path: Path) -> None:
    parent = tmp_path / "file"
    parent.touch()
    report: list[Path] = []

    with pytest.raises(FileExistsError):
        sync.sync(parent, LIMIT, report.append)
    client.login.assert_not_called()


def test_nonpositive_limit_fails_before_login(sync: CollectionSync, client: MagicMock, tmp_path: Path) -> None:
    report: list[Path] = []

    with pytest.raises(ValueError, match="at least 1"):
        sync.sync(tmp_path, 0, report.append)
    client.login.assert_not_called()
