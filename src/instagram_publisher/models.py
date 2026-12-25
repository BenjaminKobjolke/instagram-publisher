"""Typed records shared by Instagram storage and command operations."""

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import assert_never

from instagram_publisher.constants import (
    MEDIA_MIMETYPES,
    POST_MAX_VIDEO_SECONDS,
    POST_TRACK_SECONDS,
    STORY_LIFETIME_SECONDS,
    STORY_MAX_VIDEO_SECONDS,
    VIDEO_KIND,
)


def is_video(path: Path) -> bool:
    return MEDIA_MIMETYPES.get(path.suffix.lower(), "").startswith(f"{VIDEO_KIND}/")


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

    @property
    def max_video_seconds(self) -> int:
        match self:
            case PostKind.STORY:
                return STORY_MAX_VIDEO_SECONDS
            case PostKind.POST:
                return POST_MAX_VIDEO_SECONDS
            case unexpected:
                assert_never(unexpected)


@dataclass(frozen=True)
class SelectedFile:
    path: Path
    sha256: str
    kind: PostKind
    caption: str
    already_posted: bool
    needs_shrinking: bool


@dataclass(frozen=True)
class Upload:
    path: Path
    kind: PostKind
    caption: str
    thumbnail: Path | None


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
