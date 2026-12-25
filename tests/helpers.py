"""Builders shared by the unit and integration tests."""

from datetime import UTC, datetime
from pathlib import Path

from aiograpi.types import Account, DirectMessage, DirectThread

from instagram_publisher.models import Post, PostKind

NOW = 1_800_000_000


def make_post(
    media_id: str = "AAA",
    account: str = "test",
    kind: PostKind = PostKind.STORY,
    file_path: str = "01.jpg",
    sha256: str = "hash",
    posted_at: int = NOW,
) -> Post:
    return Post(media_id, account, kind, file_path, sha256, posted_at)


def make_files(folder: Path, *names: str) -> None:
    for name in names:
        (folder / name).write_bytes(name.encode())


def make_account(username: str) -> Account:
    return Account(
        pk="7",
        username=username,
        full_name="",
        is_private=False,
        profile_pic_url="https://example.invalid/a.jpg",
        is_verified=False,
        is_business=False,
    )


def make_thread(*messages: dict[str, object]) -> DirectThread:
    defaults = {"timestamp": datetime.now(UTC), "user_id": "private sender", "item_type": "reel_share"}
    return DirectThread.model_construct(messages=[DirectMessage(**(defaults | message)) for message in messages])


def story_reply(**fields: object) -> dict[str, object]:
    return {"type": "reply", "text": "private words", "media": {"pk": 123}} | fields
