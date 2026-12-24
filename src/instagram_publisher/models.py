"""Typed records shared by Instagram storage and command operations."""

from dataclasses import dataclass
from enum import StrEnum
from typing import assert_never

from instagram_publisher.constants import POST_TRACK_SECONDS, STORY_LIFETIME_SECONDS


class PostKind(StrEnum):
    STORY = "story"
    POST = "post"

    @property
    def lifetime_seconds(self) -> int:
        match self:
            case PostKind.STORY:
                return STORY_LIFETIME_SECONDS
            case PostKind.POST:
                return POST_TRACK_SECONDS
            case unexpected:
                assert_never(unexpected)


@dataclass(frozen=True)
class Post:
    media_id: str
    account: str
    kind: PostKind
    file_path: str
    sha256: str
    posted_at: int


@dataclass(frozen=True)
class Totals:
    views: int | None
    likes: int
    replies: int


@dataclass(frozen=True)
class Reply:
    reply_id: str
    media_id: str
    text: str


@dataclass(frozen=True)
class PostStats:
    post: Post
    totals: Totals | None
    reply_texts: tuple[str, ...]
