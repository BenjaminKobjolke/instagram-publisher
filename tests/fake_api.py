"""A stand-in for aiograpi's Client, so that whole commands run without Instagram."""

import json
from itertools import count
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

from aiograpi.types import Account, DirectThread, Media, Story
from pydantic import HttpUrl

from instagram_publisher.constants import MEDIA_TYPE_VIDEO
from tests.helpers import OTHER_USER_ID, TEST_USER_ID, make_account, make_media, make_thread, story_reply

_SAVED_POST_CODE = "DhHpkwuNMXD"
_SAVED_COLLECTIONS = {
    "10": ("Recipes", [(_SAVED_POST_CODE, "recipe", "A saved recipe"), ("DabcdefghiJ", "dessert", "")]),
    "20": ("Travel", [("Dsecond1234", "travel", "")]),
}


class FakeApi:
    """The part of aiograpi's Client that InstagramClient calls."""

    def __init__(self) -> None:
        self.username = ""
        self.user_id: int | None = None
        # The current names on Instagram, whatever the tool is configured with.
        self.names = {TEST_USER_ID: "test_user", OTHER_USER_ID: "other_user"}
        self.logins = 0
        self.reads: list[str] = []
        self.post_insight_responses: dict[str, dict[str, object] | Exception] = {}
        # The counters of post 2 always arrive; its author is somebody else, so that it is never recorded.
        self.feed = [make_media(pk="2", media_type=1, like_count=5, comment_count=4)]
        self.stories: list[Story] = []
        self.uploads: list[tuple[str, str, str]] = []
        self.albums: list[list[str]] = []
        self.labeled: list[str] = []
        # What Instagram answers about the label of a labeled Reel.
        self.label_answer: dict[str, object] = {"ai_label_info": {"gen_ai_detection_method": "SELF_DISCLOSURE_FLOW"}}
        self.shares: list[tuple[str, str]] = []
        self.downloads: list[str] = []
        self.collection_pages: list[tuple[str, str]] = []
        self.loaded_sessions = 0
        self._media_ids = count(1)

    def load_settings(self, path: Path) -> None:
        self.loaded_sessions += 1
        self.user_id = json.loads(path.read_text(encoding="utf-8"))["user_id"]

    def dump_settings(self, path: Path) -> None:
        path.write_text(json.dumps({"user_id": self.user_id}), encoding="utf-8")

    async def login(self, username: str, password: str, relogin: bool = False, verification_code: str = "") -> bool:
        self.logins += 1
        self.username = username
        self.user_id = next(user_id for user_id, name in self.names.items() if name == username)
        return True

    async def account_info(self) -> Account:
        assert self.user_id is not None
        return make_account(self.names[self.user_id], self.user_id)

    async def user_info_v1(self, user_id: str) -> SimpleNamespace:
        assert user_id == str(self.user_id)
        self.reads.append("user_info_v1")
        return SimpleNamespace(follower_count=1284)

    async def photo_upload_to_story(self, path: Path, caption: str = "") -> SimpleNamespace:
        return self._upload("photo story", path, caption)

    async def video_upload_to_story(self, path: Path, caption: str, thumbnail: Path) -> SimpleNamespace:
        return self._upload("video story", path, caption)

    async def photo_upload(self, path: Path, caption: str) -> SimpleNamespace:
        return self._upload("photo", path, caption)

    async def clip_upload(
        self, path: Path, caption: str, thumbnail: Path, extra_data: dict[str, str] | None = None
    ) -> SimpleNamespace:
        if extra_data:
            self.labeled.append(path.name)
        return self._upload("clip", path, caption)

    async def album_upload(self, paths: list[Path], caption: str) -> SimpleNamespace:
        self.albums.append([path.name for path in paths])
        return self._upload("album", paths[0].parent, caption)

    def media_pk_from_code(self, code: str) -> str:
        return {_SAVED_POST_CODE: "123"}[code]

    async def media_info_v1(self, media_pk: str) -> Media:
        self.reads.append("media_info_v1")
        return make_media(pk=media_pk, id=f"{media_pk}_55")

    async def media_note_create(self, media_id: str) -> dict[str, str]:
        self.shares.append(("repost", media_id))
        return {"id": str(next(self._media_ids)), "media_id": media_id, "status": "ok"}

    async def media_share_to_story(self, media_id: str) -> SimpleNamespace:
        self.shares.append(("story", media_id))
        return SimpleNamespace(pk=next(self._media_ids))

    async def user_medias_paginated_v1(self, user_id: int, amount: int) -> tuple[list[Media], str]:
        self.reads.append("user_medias_paginated_v1")
        return self.feed, ""

    async def user_stories_v1(self, user_id: str) -> list[Story]:
        assert user_id == str(self.user_id)
        self.reads.append("user_stories_v1")
        return self.stories

    async def insights_media(self, media_pk: str) -> dict[str, object] | None:
        self.reads.append("insights_media")
        response = self.post_insight_responses.get(media_pk)
        if isinstance(response, Exception):
            raise response
        return response

    async def direct_threads(self, amount: int) -> list[DirectThread]:
        self.reads.append("direct_threads")
        return [make_thread({"id": "M1", "reel_share": story_reply(text="😂", media={"id": "1_7"})})]

    async def direct_pending_inbox(self, amount: int) -> list[DirectThread]:
        return []

    async def private_request(self, endpoint: str, params: dict[str, str] | None = None) -> dict[str, object]:
        if endpoint.endswith("/info/"):
            self.reads.append(endpoint)
            return {"items": [self.label_answer]}
        if endpoint.endswith("/list_reel_media_viewer/"):
            self.reads.append("story_viewers")
            return {"viewers": [{"user": {"pk": 8}, "has_liked": True}]}
        assert endpoint == "collections/list/"
        assert params is not None and params["max_id"] == ""
        return {
            "items": [
                {
                    "collection_id": collection_id,
                    "collection_name": name,
                    "collection_type": "MEDIA",
                    "collection_media_count": len(posts),
                }
                for collection_id, (name, posts) in _SAVED_COLLECTIONS.items()
            ]
        }

    async def collection_medias_v1_chunk(self, collection_pk: str, max_id: str = "") -> tuple[list[Media], str]:
        self.collection_pages.append((collection_pk, max_id))
        _, posts = _SAVED_COLLECTIONS[collection_pk]
        index = int(max_id) if max_id else 0
        code, name, caption = posts[index]
        media = make_media(
            code=code,
            media_type=MEDIA_TYPE_VIDEO,
            video_url=HttpUrl(f"https://example.test/{name}.mp4"),
            caption_text=caption,
        )
        cursor = str(index + 1) if index + 1 < len(posts) else ""
        return [media], cursor

    async def video_download_by_url(self, url: str, filename: str, folder: Path) -> Path:
        path = folder / f"{filename}{Path(urlsplit(url).path).suffix}"
        path.write_bytes(b"saved media")
        self.downloads.append(url)
        return path

    def _upload(self, method: str, path: Path, caption: str) -> SimpleNamespace:
        self.uploads.append((method, path.name, caption))
        return SimpleNamespace(pk=next(self._media_ids))
