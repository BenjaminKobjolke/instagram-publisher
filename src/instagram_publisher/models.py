"""Typed records shared by Instagram storage and command operations."""

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import assert_never

from instagram_publisher.constants import (
    POST_MAX_VIDEO_SECONDS,
    POST_TRACK_SECONDS,
    STORY_LIFETIME_SECONDS,
    STORY_MAX_VIDEO_SECONDS,
)
from instagram_publisher.post_insights import PostInsights
from instagram_publisher.run_serialization import serialize_run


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
    ai_label: bool = False  # only for Reels


@dataclass(frozen=True)
class Post:
    """One row of the posts table; the field names are its columns."""

    media_id: str
    account: str  # the name at the time of the post
    kind: PostKind
    file_path: str  # the link when the post was made in the Instagram app
    sha256: str  # empty when the post was made in the Instagram app
    posted_at: int
    account_id: str | None  # None only for old posts: nobody has confirmed yet whose they are
    title: str | None = None  # stands for the file name when the post was made in the Instagram app

    @property
    def from_app(self) -> bool:
        return not self.sha256

    @property
    def file_name(self) -> str:
        # A title can contain slashes, which are no folders.
        return self.title or Path(self.file_path).name

    def is_live(self, now: int) -> bool:
        return self.posted_at > now - self.kind.lifetime_seconds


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
class NewestPosts:
    """The newest posts in the feed of the account."""

    totals: dict[str, Totals]  # by media id, also of posts by a co-author
    own: list[Post]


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
    insights: PostInsights | None = None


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
    insights: PostInsights | None = None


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
        return serialize_run(self)
