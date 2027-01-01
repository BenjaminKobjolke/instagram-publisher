"""Shared aiograpi session, event loop and error translation for Instagram operations."""

import asyncio
import io
import re
import time
from collections import Counter
from collections.abc import Awaitable, Callable, Coroutine
from contextlib import redirect_stdout
from datetime import UTC, datetime
from types import TracebackType
from typing import Any, TypeVar, assert_never

from aiograpi import Client
from aiograpi.exceptions import ClientError, LoginRequired
from aiograpi.httpx_ext import HTTPError
from aiograpi.mixins.challenge import ChallengeChoice
from aiograpi.types import Account, DirectMessage, DirectThread, Media
from publisher_library import is_video
from pydantic import ValidationError

from instagram_publisher.app_logger import AppLogger
from instagram_publisher.constants import (
    AI_LABEL_FIELDS,
    CHALLENGE_MESSAGE,
    ENV_IG_PASSWORD,
    ENV_IG_USERNAME,
    ENV_SESSION_PATH,
    FEED_PAGE_SIZE,
    INBOX_THREADS,
    MEDIA_TYPE_VIDEO,
    POST_INSIGHTS_UNAVAILABLE,
    REEL_SHARE_ITEM,
    REQUEST_DELAY_RANGE,
)
from instagram_publisher.errors import InstagramError, describe_error
from instagram_publisher.models import (
    AccountIdentity,
    PostKind,
    Reply,
    RepostKind,
    StoryCounts,
    Totals,
    Upload,
    normalize_username,
)
from instagram_publisher.post_insights import (
    PostInsights,
    is_media_pk,
    parse_post_insights,
    post_insights_response_failed,
)
from instagram_publisher.settings import Settings
from instagram_publisher.story_replies import parse_story_reply
from instagram_publisher.story_viewers import read_story_counts

Answer = TypeVar("Answer")
AskCode = Callable[[str], str]

# What aiograpi raises when an answer does not have the shape it expects.
MALFORMED_ANSWER = (LookupError, TypeError, AttributeError)


def _challenge_code_handler(ask_code: AskCode | None) -> Callable[..., Awaitable[str]]:
    async def handler(username: str, choice: ChallengeChoice, **_: object) -> str:
        if ask_code is None:
            raise InstagramError(CHALLENGE_MESSAGE)
        channel = "SMS" if choice is ChallengeChoice.SMS else "email"
        return await asyncio.to_thread(ask_code, f"Enter the code Instagram sent by {channel}: ")

    return handler


def _story_reply(message: DirectMessage) -> Reply | None:
    if message.item_type != REEL_SHARE_ITEM or not message.reel_share or message.is_sent_by_viewer:
        return None
    try:
        return parse_story_reply(message.id, message.reel_share)
    except ValidationError:
        # Only the keys: the values hold the text of a private chat.
        AppLogger.debug("Direct item skipped", item_type=message.item_type, keys=sorted(message.reel_share))
        return None


async def _refuse_password_change(username: str) -> str:
    raise InstagramError(
        f"Instagram asks for a new password. Change it in the Instagram app, then update {ENV_IG_PASSWORD}"
    )


class InstagramClient:
    """Synchronous facade: owns the event loop and turns every failure into an InstagramError."""

    def __init__(self, settings: Settings, api: Client | None = None) -> None:
        self._settings = settings
        self.api = api or Client(delay_range=REQUEST_DELAY_RANGE)
        self._account: AccountIdentity | None = None

    def __enter__(self) -> "InstagramClient":
        self._runner = asyncio.Runner()
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, traceback: TracebackType | None
    ) -> None:
        self._runner.close()

    def login(self, code: str = "", ask_code: AskCode | None = None) -> str:
        """Log in, reusing the saved session, and return the name of the account. Without ask_code nothing prompts."""
        if self._account is None:
            self._load_session()
            # aiograpi's own handlers call input().
            self.api.challenge_code_handler = _challenge_code_handler(ask_code)
            self.api.change_password_handler = _refuse_password_change
            account = self.run(self._authenticate(code))
            self.api.dump_settings(self._settings.session_path)
            self._account = account
        return self.verified_account.username

    @property
    def verified_account(self) -> AccountIdentity:
        """The account that the last successful login confirmed."""
        if self._account is None:
            raise InstagramError("Not logged in to Instagram")
        return self._account

    def post(self, upload: Upload) -> str:
        """Upload one file or carousel and return its media id."""
        operation: Coroutine[Any, Any, Any]
        match upload.kind:
            case PostKind.STORY if is_video(upload.path):
                operation = self.api.video_upload_to_story(upload.path, upload.caption, upload.thumbnail)
            case PostKind.STORY:
                operation = self.api.photo_upload_to_story(upload.path, upload.caption)
            case PostKind.POST if upload.items:
                operation = self.api.album_upload(list(upload.items), upload.caption)
            case PostKind.POST if is_video(upload.path):
                label = {"extra_data": AI_LABEL_FIELDS} if upload.ai_label else {}
                operation = self.api.clip_upload(upload.path, upload.caption, upload.thumbnail, **label)
            case PostKind.POST:
                operation = self.api.photo_upload(upload.path, upload.caption)
            case unexpected:
                assert_never(unexpected)
        # aiograpi prints its video analysis, which would mix with the results of the command.
        with redirect_stdout(io.StringIO()):
            return str(self.run(operation).pk)

    def repost(self, code: str, kind: RepostKind) -> str:
        """Share the post with this short code once and return the name of its author."""
        media = self._find_media(code)
        operation: Coroutine[Any, Any, Any]
        match kind:
            case RepostKind.REPOST:
                operation = self.api.media_note_create(media.id)
            case RepostKind.STORY:
                operation = self.api.media_share_to_story(media.id)
            case unexpected:
                assert_never(unexpected)
        try:
            with redirect_stdout(io.StringIO()):
                answer = self.run(operation)
            share_id = answer["id"] if kind is RepostKind.REPOST else answer.pk
            problem = "" if share_id else "Instagram did not confirm it"
        except MALFORMED_ANSWER:
            problem = "Instagram sent an unusable answer"
        except InstagramError as error:
            problem = str(error)
        if problem:
            raise InstagramError(f"{problem}. It may be online anyway, so check Instagram before you run publish again")
        AppLogger.info("Shared on Instagram", code=code, kind=kind.value, share_id=share_id)
        return str(media.user.username)

    def _find_media(self, code: str) -> Media:
        pk = self.api.media_pk_from_code(code)
        try:
            media: Media = self.run(self.api.media_info_v1(pk))
            usable = media.user.username and media.id == f"{pk}_{media.user.pk}"
        except MALFORMED_ANSWER:
            usable = False
        if not usable:
            raise InstagramError("Instagram sent no usable details of the post")
        return media

    def follower_count(self) -> int:
        try:
            count: object = self.run(self.api.user_info_v1(self.verified_account.account_id)).follower_count
        except (*MALFORMED_ANSWER, ValueError):
            count = None
        if type(count) is not int or not 0 <= count < 2**63:
            raise InstagramError("Instagram sent an unusable follower count")
        return count

    def story_counts(self, media_id: str) -> StoryCounts:
        return self.run(read_story_counts(self.api, media_id))

    def post_totals(self) -> dict[str, Totals]:
        """Read the counters of the newest own posts, by media id."""
        # shortcut: only the newest FEED_PAGE_SIZE own posts are refreshed; Instagram has no request for the
        # counters of given ids. Read posts one by one with media_info if tool posts fall off the first page.
        medias: list[Media]
        medias, _ = self.run(self.api.user_medias_paginated_v1(self.api.user_id, FEED_PAGE_SIZE))
        return {
            str(media.pk): Totals(
                # A missing play count can arrive as 0.
                views=(media.play_count or media.view_count or 0) if media.media_type == MEDIA_TYPE_VIDEO else None,
                likes=media.like_count,
                replies=media.comment_count or 0,
            )
            for media in medias
        }

    def post_insights(self, media_id: str) -> PostInsights | None:
        """Read optional aggregate insights for one confirmed account's feed post."""
        if not is_media_pk(media_id):
            return None
        account_id = self.verified_account.account_id

        async def read() -> object:
            with AppLogger.suppress_instagram_logs():
                return await self.api.insights_media(media_id)

        try:
            response = self.run(read())
        except (InstagramError, *MALFORMED_ANSWER, ValueError):
            raise InstagramError(POST_INSIGHTS_UNAVAILABLE) from None
        observed_at = datetime.fromtimestamp(time.time(), UTC)
        if post_insights_response_failed(response):
            raise InstagramError(POST_INSIGHTS_UNAVAILABLE)
        return parse_post_insights(response, media_id=media_id, account_id=account_id, observed_at=observed_at)

    def story_replies(self) -> list[Reply]:
        """Read the replies to stories from the inbox and the message requests."""
        threads: list[DirectThread] = [
            *self.run(self.api.direct_threads(amount=INBOX_THREADS)),
            *self.run(self.api.direct_pending_inbox(INBOX_THREADS)),
        ]
        messages = [message for thread in threads for message in thread.messages]
        AppLogger.debug("Direct messages read", item_types=dict(Counter(message.item_type for message in messages)))
        return [reply for message in messages if (reply := _story_reply(message)) is not None]

    def _load_session(self) -> None:
        path = self._settings.session_path
        # Fail before the login: one that cannot be saved looks like a new device next time.
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            return
        try:
            self.api.load_settings(path)
        except ValueError:
            raise InstagramError(f"The session file {path} is damaged. Delete it and log in again") from None
        AppLogger.debug("Session file loaded", path=path)

    async def _authenticate(self, code: str) -> AccountIdentity:
        """Reuse the loaded session or log in, and return the verified account."""
        username, password = self._settings.username.strip(), self._settings.password
        expired = False
        if self.api.user_id:
            # aiograpi's login would send the same request but ignore whose account answers.
            # The challenge flow reads both values.
            self.api.username, self.api.password = username, password
            try:
                return await self._verify_account()
            except LoginRequired:
                expired = True
        if not await self.api.login(username, password, relogin=expired, verification_code=code):
            raise InstagramError("Instagram did not accept the login")
        return await self._verify_account()

    async def _verify_account(self) -> AccountIdentity:
        """Ask Instagram whose account is signed in; any other than the configured one is an error."""
        try:
            account: Account = await self.api.account_info()
        except (KeyError, TypeError):
            # aiograpi reads the answer without checking its shape.
            account_id = name = ""
        else:
            account_id, name = account.pk, account.username.strip()
        if not name or not re.fullmatch(r"[1-9][0-9]*", account_id):
            raise InstagramError("Instagram did not say which account is signed in. Try again later")
        configured = self._settings.username.strip()
        if normalize_username(name) != normalize_username(configured):
            raise InstagramError(
                f"Instagram is signed in as '{name}', but {ENV_IG_USERNAME} is '{configured}'. "
                f"Correct {ENV_IG_USERNAME}, or set {ENV_SESSION_PATH} to another file for another account. "
                f"Session file: {self._settings.session_path}"
            )
        return AccountIdentity(account_id, name)

    def run(self, operation: Coroutine[Any, Any, Answer]) -> Answer:
        """Run one aiograpi coroutine; the only place that catches aiograpi's exceptions."""
        try:
            return self._runner.run(operation)
        # RuntimeError: aiograpi raises it for a video it cannot read.
        except (ClientError, HTTPError, ValidationError, OSError, RuntimeError) as error:
            if isinstance(error, LoginRequired):
                self._account = None
            # "from None": a traceback of the cause would show response bodies.
            raise InstagramError(describe_error(error)) from None
