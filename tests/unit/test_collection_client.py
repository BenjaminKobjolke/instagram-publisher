"""Saved-collection reads and downloads through a mocked aiograpi client."""

from collections.abc import Iterator
from pathlib import Path
from unittest.mock import MagicMock, call

import pytest
from aiograpi.exceptions import RateLimitError
from aiograpi.types import Media, Resource, UserShort
from pydantic import HttpUrl

from instagram_publisher.collection_client import CollectionClient
from instagram_publisher.constants import MEDIA_TYPE_VIDEO
from instagram_publisher.errors import InstagramError
from instagram_publisher.instagram_client import InstagramClient
from instagram_publisher.models import SavedCollection, SavedPost
from instagram_publisher.settings import Settings
from tests.helpers import make_media

COLLECTION_TYPES = '["ALL_MEDIA_AUTO_COLLECTION","PRODUCT_AUTO_COLLECTION","MEDIA"]'
PHOTO_URL = HttpUrl("https://example.test/photo.jpg")
VIDEO_URL = HttpUrl("https://example.test/video.mp4")


@pytest.fixture
def collections(settings: Settings, api: MagicMock) -> Iterator[CollectionClient]:
    with InstagramClient(settings, api) as client:
        yield CollectionClient(client)


def collection_item(collection_id: str, name: str, kind: str = "MEDIA") -> dict[str, str | int]:
    return {
        "collection_id": collection_id,
        "collection_name": name,
        "collection_type": kind,
        "collection_media_count": 1,
    }


def saved_media(**fields: object) -> Media:
    defaults = {"code": "DabcdefghiJ", "media_type": 1, "caption_text": "a caption", "thumbnail_url": PHOTO_URL}
    return make_media(**(defaults | fields))


def test_collections_page_through_named_numeric_collections(collections: CollectionClient, api: MagicMock) -> None:
    api.private_request.side_effect = [
        {
            "items": [
                collection_item("10", "Recipes"),
                collection_item("all", "All posts", "ALL_MEDIA_AUTO_COLLECTION"),
                collection_item("99", "Products", "PRODUCT_AUTO_COLLECTION"),
            ],
            "more_available": True,
            "next_max_id": "next-page",
        },
        {
            "items": [collection_item("bad-id", "Invalid"), collection_item("20", " ")],
            "more_available": True,
            "max_id": "last-page",
        },
        {"items": [collection_item("30", "Travel")], "more_available": False, "next_max_id": "unused"},
    ]

    assert collections.collections() == [SavedCollection("10", "Recipes"), SavedCollection("30", "Travel")]
    assert api.private_request.await_args_list == [
        call("collections/list/", params={"collection_types": COLLECTION_TYPES, "max_id": cursor})
        for cursor in ("", "next-page", "last-page")
    ]


def test_collections_stop_when_cursor_is_missing(collections: CollectionClient, api: MagicMock) -> None:
    api.private_request.return_value = {"items": [], "more_available": True}

    assert collections.collections() == []
    api.private_request.assert_awaited_once()


def test_posts_read_the_next_page_only_after_yielding_the_current_page(
    collections: CollectionClient, api: MagicMock
) -> None:
    api.collection_medias_v1_chunk.side_effect = [
        ([saved_media(), saved_media(code="Dsecond1234")], "next-page"),
        ([saved_media(code="Dthird_1234")], "last-page"),
        ([], "unused"),
    ]

    posts = collections.posts("10")
    api.collection_medias_v1_chunk.assert_not_awaited()
    assert next(posts) == SavedPost("DabcdefghiJ", "jamesclear", "a caption", (str(PHOTO_URL),))
    assert next(posts).code == "Dsecond1234"
    api.collection_medias_v1_chunk.assert_awaited_once_with("10", "")
    assert [post.code for post in posts] == ["Dthird_1234"]
    assert api.collection_medias_v1_chunk.await_args_list == [
        call("10", ""),
        call("10", "next-page"),
        call("10", "last-page"),
    ]


def test_posts_select_photo_video_and_album_links(collections: CollectionClient, api: MagicMock) -> None:
    photo = saved_media()
    video = saved_media(media_type=MEDIA_TYPE_VIDEO, video_url=VIDEO_URL)
    resources = [
        Resource(pk="1", media_type=MEDIA_TYPE_VIDEO, thumbnail_url=PHOTO_URL, video_url=VIDEO_URL),
        Resource(pk="2", media_type=1, thumbnail_url=PHOTO_URL),
    ]
    album = saved_media(code="DabcdefghiJextra", media_type=8, resources=resources)
    api.collection_medias_v1_chunk.return_value = ([photo, video, album], "")

    posts = list(collections.posts("10"))

    assert [post.urls for post in posts] == [(str(PHOTO_URL),), (str(VIDEO_URL),), (str(VIDEO_URL), str(PHOTO_URL))]
    assert posts[2].code == "DabcdefghiJ"
    api.collection_medias_v1_chunk.assert_awaited_once()


@pytest.mark.parametrize(
    "fields",
    [
        {"thumbnail_url": None},
        {"media_type": MEDIA_TYPE_VIDEO},
        {
            "media_type": 8,
            "resources": [Resource(pk="1", media_type=1, thumbnail_url=PHOTO_URL), Resource(pk="2", media_type=1)],
        },
        {"media_type": 8},
    ],
    ids=["photo", "video", "album-item", "album-without-resources"],
)
def test_posts_with_missing_links_have_no_urls(
    fields: dict[str, object], collections: CollectionClient, api: MagicMock
) -> None:
    api.collection_medias_v1_chunk.return_value = ([saved_media(**fields)], "")

    assert next(collections.posts("10")).urls == ()


@pytest.mark.parametrize(
    "fields",
    [{"code": "DabcdefghiJ/"}, {"user": UserShort(pk="55", username="folder/name")}],
    ids=["code", "username"],
)
def test_posts_reject_unsafe_file_name_parts(
    fields: dict[str, object], collections: CollectionClient, api: MagicMock
) -> None:
    api.collection_medias_v1_chunk.return_value = ([saved_media(**fields)], "")

    with pytest.raises(InstagramError, match="no usable details of a saved post"):
        list(collections.posts("10"))


def test_posts_reject_non_numeric_collection_ids_before_requesting(
    collections: CollectionClient, api: MagicMock
) -> None:
    with pytest.raises(InstagramError, match="collection ID"):
        list(collections.posts("all"))
    api.collection_medias_v1_chunk.assert_not_awaited()


def test_malformed_collection_answer_becomes_an_instagram_error(collections: CollectionClient, api: MagicMock) -> None:
    api.private_request.return_value = {"items": {"unexpected": "private words"}}

    with pytest.raises(InstagramError) as error:
        collections.collections()
    assert "private words" not in str(error.value)


def test_malformed_posts_answer_becomes_an_instagram_error(collections: CollectionClient, api: MagicMock) -> None:
    api.collection_medias_v1_chunk.side_effect = KeyError("private words")

    with pytest.raises(InstagramError, match="no usable details of a saved post") as error:
        list(collections.posts("10"))
    assert "private words" not in str(error.value)


def test_collection_error_during_pagination_propagates(collections: CollectionClient, api: MagicMock) -> None:
    api.private_request.side_effect = [
        {"items": [collection_item("10", "Recipes")], "more_available": True, "next_max_id": "next-page"},
        RateLimitError("refused"),
    ]

    with pytest.raises(InstagramError, match="Try again later"):
        collections.collections()


def test_post_read_network_error_propagates(collections: CollectionClient, api: MagicMock) -> None:
    api.collection_medias_v1_chunk.side_effect = OSError("offline")

    with pytest.raises(InstagramError, match="OSError: offline"):
        list(collections.posts("10"))


@pytest.mark.parametrize(("url", "extension"), [(PHOTO_URL, "jpg"), (VIDEO_URL, "mp4")])
def test_download_uses_the_same_api_for_photos_and_videos(
    url: HttpUrl, extension: str, collections: CollectionClient, api: MagicMock, tmp_path: Path
) -> None:
    api.video_download_by_url.return_value = tmp_path / f"saved.{extension}"

    assert collections.download(str(url), "saved", tmp_path) == tmp_path / f"saved.{extension}"
    api.video_download_by_url.assert_awaited_once_with(str(url), "saved", tmp_path)


@pytest.mark.parametrize("failure", [OSError("offline"), IndexError("URL without an extension")])
def test_download_errors_become_instagram_errors(
    failure: Exception, collections: CollectionClient, api: MagicMock, tmp_path: Path
) -> None:
    api.video_download_by_url.side_effect = failure

    with pytest.raises(InstagramError):
        collections.download(str(PHOTO_URL), "saved", tmp_path)
