"""Typed records shared by Instagram storage and command operations."""

import json
import re
from dataclasses import asdict, dataclass
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any, assert_never

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

from instagram_publisher.constants import (
    POST_MAX_VIDEO_SECONDS,
    POST_TRACK_SECONDS,
    STORY_LIFETIME_SECONDS,
    STORY_MAX_VIDEO_SECONDS,
    STORY_REPLY_TYPES,
)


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


class UploadType(StrEnum):
    """What publish makes out of local files."""

    REEL = "reel"
    STORY = "story"
    PHOTO = "photo"
    CAROUSEL = "carousel"

    @property
    def kind(self) -> PostKind:
        """The kind under which the result is stored, counted and submitted."""
        match self:
            case UploadType.STORY:
                return PostKind.STORY
            case UploadType.REEL | UploadType.PHOTO | UploadType.CAROUSEL:
                return PostKind.POST
            case unexpected:
                assert_never(unexpected)


class RepostKind(StrEnum):
    """How an existing post is shared."""

    REPOST = "repost"
    STORY = "story"

    @property
    def past_tense(self) -> str:
        match self:
            case RepostKind.REPOST:
                return "reposted"
            case RepostKind.STORY:
                return "shared to story"
            case unexpected:
                assert_never(unexpected)


def normalize_username(name: str) -> str:
    """The form in which two spellings of the same Instagram name are equal."""
    return name.strip().casefold()


@dataclass(frozen=True)
class AccountIdentity:
    account_id: str  # Instagram's permanent number, in decimal; the name can change
    username: str


@dataclass(frozen=True)
class NameGroup:
    """Posts that were stored under the same name and have the same account number."""

    name: str
    account_id: str | None
    posts: int


@dataclass(frozen=True)
class HistoryLink:
    """What linking old posts to an account changes."""

    target: AccountIdentity
    names: tuple[str, ...]  # as stored; their spelling can differ
    posts: int  # without those that already belong to the account


@dataclass(frozen=True)
class SelectedFile:
    path: Path
    sha256: str
    kind: PostKind
    caption: str
    already_posted: bool
    needs_shrinking: bool
    expired_post_at: int | None = None  # set when the file was posted before, but is no longer online
    items: tuple[Path, ...] = ()  # the images of a carousel in order; path is their folder


@dataclass(frozen=True)
class Upload:
    path: Path
    kind: PostKind
    caption: str
    thumbnail: Path | None
    items: tuple[Path, ...] = ()  # as in SelectedFile


@dataclass(frozen=True)
class Post:
    """One row of the posts table; the field names are its columns."""

    media_id: str
    account: str  # the name at the time of the post
    kind: PostKind
    file_path: str
    sha256: str
    posted_at: int
    account_id: str | None  # None only for old posts: nobody has confirmed yet whose they are


@dataclass(frozen=True)
class Repost:
    """One row of the reposts table; the field names are its columns."""

    account_id: str
    kind: RepostKind
    code: str  # the short code in the link of the post
    reposted_at: int


@dataclass(frozen=True)
class SavedCollection:
    """A named Instagram collection belonging to the signed-in account."""

    collection_id: str
    name: str


@dataclass(frozen=True)
class SavedPost:
    """A saved post with its media links in display order."""

    code: str
    username: str
    caption: str
    urls: tuple[str, ...]


@dataclass(frozen=True)
class DownloadResult:
    """The selected collection folder and its download totals for this run."""

    collection: str
    downloaded: int
    failed: int
    limit_reached: bool


@dataclass(frozen=True)
class Totals:
    views: int | None
    likes: int
    replies: int


@dataclass(frozen=True)
class StoryCounts:
    views: int
    likes: int


@dataclass(frozen=True)
class FollowerCount:
    followers: int
    observed_at: int


@dataclass(frozen=True)
class SyncResult:
    synced: int
    failed: int
    followers: int | None

    @property
    def failure(self) -> str | None:
        """The message for the statistics API, or None when nothing failed."""
        failures = []
        if self.failed:
            failures.append(f"{self.failed} of {self.synced + self.failed} stories and posts could not be updated")
        if self.followers is None:
            failures.append("Follower count could not be updated")
        return ". ".join(failures) or None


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


@dataclass(frozen=True)
class RunPost:
    media_id: str
    kind: PostKind | RepostKind
    file_name: str
    file_path: str
    posted_at: str
    views: int | None  # None: Instagram reports none
    likes: int
    replies: int


@dataclass(frozen=True)
class RunDay:
    date: str
    views: int
    likes: int
    replies: int
    followers: int | None = None


@dataclass(frozen=True)
class InstagramRun:
    """Body of POST /api/v1/instagram/runs; the field names of these three classes are the wire format."""

    fetched_at: str
    posts: list[RunPost]
    daily: list[RunDay]

    def to_json(self) -> str:
        return json.dumps(asdict(self))


def parse_media_id(raw: Any) -> str:
    """Reduce a media ID, which can be a number or <pk>_<user id>, to its pk."""
    match = re.fullmatch(r"([0-9]+)(_[0-9]+)?", str(raw)) if isinstance(raw, int | str) else None
    if match is None:
        # Without the value: this text ends up in validation errors, which are logged.
        raise ValueError("media ID is missing or malformed")
    return match[1]


def _parse_shared_media(raw: Any) -> str:
    if not isinstance(raw, dict):
        raise ValueError("media is missing")
    return parse_media_id(raw.get("pk") or raw.get("id"))


class _PrivateModel(BaseModel):
    # Validation errors are logged and must not show the text of private chats.
    model_config = ConfigDict(hide_input_in_errors=True)


class _ReelShare(_PrivateModel):
    type: str
    text: str | None = None
    media_id: Annotated[str, BeforeValidator(_parse_shared_media)] = Field(alias="media")


def parse_story_reply(message_id: str, reel_share: dict[str, Any]) -> Reply | None:
    """Convert the reel_share of a direct message; None when it is not a reply to a story."""
    share = _ReelShare.model_validate(reel_share)
    if share.type not in STORY_REPLY_TYPES:
        return None
    return Reply(message_id, share.media_id, share.text or "")
