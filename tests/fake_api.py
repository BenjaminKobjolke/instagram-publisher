"""A stand-in for aiograpi's Client, so that whole commands run without Instagram."""

import json
from itertools import count
from pathlib import Path
from types import SimpleNamespace

from aiograpi.types import Account, DirectThread, Media, Viewer

from tests.helpers import OTHER_USER_ID, TEST_USER_ID, make_account, make_media, make_thread, story_reply


class FakeApi:
    """The part of aiograpi's Client that InstagramClient calls."""

    def __init__(self) -> None:
        self.username = ""
        self.user_id: int | None = None
        # The current names on Instagram, whatever the tool is configured with.
        self.names = {TEST_USER_ID: "test_user", OTHER_USER_ID: "other_user"}
        self.logins = 0
        self.reads: list[str] = []
        self.uploads: list[tuple[str, str, str]] = []
        self.shares: list[tuple[str, str]] = []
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

    async def photo_upload_to_story(self, path: Path, caption: str = "") -> SimpleNamespace:
        return self._upload("photo story", path, caption)

    async def video_upload_to_story(self, path: Path, caption: str, thumbnail: Path) -> SimpleNamespace:
        return self._upload("video story", path, caption)

    async def photo_upload(self, path: Path, caption: str) -> SimpleNamespace:
        return self._upload("photo", path, caption)

    async def clip_upload(self, path: Path, caption: str, thumbnail: Path) -> SimpleNamespace:
        return self._upload("clip", path, caption)

    def media_pk_from_code(self, code: str) -> str:
        return {"DhHpkwuNMXD": "123"}[code]

    async def media_info_v1(self, media_pk: str) -> Media:
        self.reads.append("media_info_v1")
        return make_media(pk=media_pk, id=f"{media_pk}_55")

    async def media_note_create(self, media_id: str) -> dict[str, str]:
        self.shares.append(("repost", media_id))
        return {"id": str(next(self._media_ids)), "media_id": media_id, "status": "ok"}

    async def media_share_to_story(self, media_id: str) -> SimpleNamespace:
        self.shares.append(("story", media_id))
        return SimpleNamespace(pk=next(self._media_ids))

    async def story_viewers(self, story_pk: str) -> list[Viewer]:
        self.reads.append("story_viewers")
        return [Viewer(pk="8", has_liked=True)]

    async def user_medias_paginated_v1(self, user_id: int, amount: int) -> tuple[list[Media], str]:
        self.reads.append("user_medias_paginated_v1")
        return [Media.model_construct(pk="2", media_type=1, like_count=5, comment_count=4)], ""

    async def direct_threads(self, amount: int) -> list[DirectThread]:
        self.reads.append("direct_threads")
        return [make_thread({"id": "M1", "reel_share": story_reply(text="😂", media={"id": "1_7"})})]

    async def direct_pending_inbox(self, amount: int) -> list[DirectThread]:
        return []

    def _upload(self, method: str, path: Path, caption: str) -> SimpleNamespace:
        self.uploads.append((method, path.name, caption))
        return SimpleNamespace(pk=next(self._media_ids))
