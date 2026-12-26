"""Read and download saved Instagram media through the shared session."""

import re
from collections.abc import Iterator
from pathlib import Path

from aiograpi.extractors import extract_collection
from aiograpi.types import Collection, Media, Resource
from pydantic import BaseModel

from instagram_publisher.constants import MEDIA_TYPE_VIDEO, SHORT_CODE_CHARS
from instagram_publisher.errors import InstagramError
from instagram_publisher.instagram_client import MALFORMED_ANSWER, InstagramClient
from instagram_publisher.models import SavedCollection, SavedPost

_COLLECTIONS_ENDPOINT = "collections/list/"
_COLLECTION_TYPES = '["ALL_MEDIA_AUTO_COLLECTION","PRODUCT_AUTO_COLLECTION","MEDIA"]'
_NAMED_COLLECTION_TYPE = "MEDIA"
_COLLECTION_ID = re.compile(r"[0-9]+")
_POST_CODE = re.compile(r"[A-Za-z0-9_-]+")
_USERNAME = re.compile(r"[A-Za-z0-9_.]+")
_MEDIA_TYPE_ALBUM = 8
_UNUSABLE_POST = "Instagram sent no usable details of a saved post"


class _CollectionPage(BaseModel):
    """The envelope returned by the saved-collection list endpoint."""

    items: list[dict[str, object]]
    more_available: bool = False
    next_max_id: str | None = None
    max_id: str | None = None


def _media_urls(media: Media) -> tuple[str, ...]:
    parts: list[Media | Resource] = [*media.resources] if media.media_type == _MEDIA_TYPE_ALBUM else [media]
    urls: list[str] = []
    for part in parts:
        url = part.video_url if part.media_type == MEDIA_TYPE_VIDEO else part.thumbnail_url
        if not url:
            return ()
        urls.append(str(url))
    return tuple(urls)


def _saved_post(media: Media) -> SavedPost:
    username = media.user.username
    if not _POST_CODE.fullmatch(media.code) or not _USERNAME.fullmatch(username):
        raise InstagramError(_UNUSABLE_POST)
    return SavedPost(media.code[:SHORT_CODE_CHARS], username, media.caption_text, _media_urls(media))


class CollectionClient:
    """Read named collections and their media using the signed-in client."""

    def __init__(self, client: InstagramClient) -> None:
        self._client = client

    def collections(self) -> list[SavedCollection]:
        """List the account's named collections in Instagram's order."""
        saved: list[SavedCollection] = []
        cursor = ""
        while True:
            try:
                page, cursor = self._client.run(self._read_collections_page(cursor))
            except MALFORMED_ANSWER:
                raise InstagramError("Instagram sent no usable collection list") from None
            saved.extend(page)
            if not cursor:
                return saved

    def posts(self, collection_id: str) -> Iterator[SavedPost]:
        """Yield posts one page at a time so their links can be used before they expire."""
        if not _COLLECTION_ID.fullmatch(collection_id):
            # aiograpi can read all saved posts if given an invalid collection ID.
            raise InstagramError("A saved collection ID must be numeric")
        cursor = ""
        while True:
            try:
                page: list[Media]
                page, cursor = self._client.run(self._client.api.collection_medias_v1_chunk(collection_id, cursor))
                for media in page:
                    yield _saved_post(media)
            except MALFORMED_ANSWER:
                raise InstagramError(_UNUSABLE_POST) from None
            if not page or not cursor:
                return

    def download(self, url: str, name: str, folder: Path) -> Path:
        """Download a listing's media link under the given file name stem."""
        try:
            # Both aiograpi methods fetch the URL and append its extension in the same way.
            path: Path = self._client.run(self._client.api.video_download_by_url(url, name, folder))
        except MALFORMED_ANSWER:
            raise InstagramError("Instagram sent an unusable download link") from None
        return path

    async def _read_collections_page(self, cursor: str) -> tuple[list[SavedCollection], str]:
        # aiograpi's collections() can return a partial list when a later request fails.
        response = await self._client.api.private_request(
            _COLLECTIONS_ENDPOINT, params={"collection_types": _COLLECTION_TYPES, "max_id": cursor}
        )
        page = _CollectionPage.model_validate(response)
        saved = []
        for item in page.items:
            collection: Collection = extract_collection(item)
            if (
                collection.type == _NAMED_COLLECTION_TYPE
                and collection.name.strip()
                and _COLLECTION_ID.fullmatch(collection.id)
            ):
                saved.append(SavedCollection(collection.id, collection.name))
        cursor = (page.next_max_id or page.max_id or "") if page.more_available else ""
        return saved, cursor
