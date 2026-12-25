"""Access to Instagram; the only module that knows aiograpi and asyncio."""

import asyncio
import io
from collections.abc import Awaitable, Callable, Coroutine
from contextlib import redirect_stdout
from types import TracebackType
from typing import Any, TypeVar, assert_never

from aiograpi import Client
from aiograpi.exceptions import (
    BadPassword,
    ChallengeRequired,
    ClientError,
    ClientThrottledError,
    FeedbackRequired,
    LoginRequired,
    PleaseWaitFewMinutes,
    RateLimitError,
    TwoFactorRequired,
)
from aiograpi.httpx_ext import HTTPError
from aiograpi.mixins.challenge import ChallengeChoice
from pydantic import ValidationError

from instagram_publisher.app_logger import AppLogger
from instagram_publisher.constants import ENV_IG_PASSWORD, REQUEST_DELAY_RANGE
from instagram_publisher.errors import InstagramError
from instagram_publisher.models import PostKind, Upload, is_video
from instagram_publisher.settings import Settings

Answer = TypeVar("Answer")
AskCode = Callable[[str], str]

MAX_ERROR_CHARS = 300
CHALLENGE_MESSAGE = (
    "Instagram asks for a confirmation. Run `start.bat login`; "
    "if it asks again, confirm the login in the Instagram app first."
)
# The first matching row wins; every other error is described by its type and text.
ERROR_MESSAGES: tuple[tuple[tuple[type[Exception], ...], str], ...] = (
    ((TwoFactorRequired,), "A two-factor code is needed. Run `start.bat login --code <code>`"),
    ((ChallengeRequired,), CHALLENGE_MESSAGE),
    ((BadPassword,), f"{ENV_IG_PASSWORD} is wrong"),
    (
        (PleaseWaitFewMinutes, RateLimitError, ClientThrottledError, FeedbackRequired),
        "Instagram asks to wait. Try again later",
    ),
)


def _describe(error: Exception) -> str:
    if isinstance(error, ValidationError):
        # Its text quotes the rejected input, which can be a private message.
        return f"Instagram sent an unusable {error.title}: {error.error_count()} validation errors"
    for types, message in ERROR_MESSAGES:
        if isinstance(error, types):
            return message
    return f"{type(error).__name__}: {str(error)[:MAX_ERROR_CHARS]}"


def _challenge_code_handler(ask_code: AskCode | None) -> Callable[..., Awaitable[str]]:
    async def handler(username: str, choice: ChallengeChoice, **_: object) -> str:
        if ask_code is None:
            raise InstagramError(CHALLENGE_MESSAGE)
        channel = "SMS" if choice is ChallengeChoice.SMS else "email"
        return await asyncio.to_thread(ask_code, f"Enter the code Instagram sent by {channel}: ")

    return handler


async def _refuse_password_change(username: str) -> str:
    raise InstagramError(
        f"Instagram asks for a new password. Change it in the Instagram app, then update {ENV_IG_PASSWORD}"
    )


class InstagramClient:
    """Synchronous facade: owns the event loop and turns every failure into an InstagramError."""

    _runner: asyncio.Runner

    def __init__(self, settings: Settings, api: Client | None = None) -> None:
        self._settings = settings
        self._api = api or Client(delay_range=REQUEST_DELAY_RANGE)
        self._logged_in = False

    def __enter__(self) -> "InstagramClient":
        self._runner = asyncio.Runner()
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, traceback: TracebackType | None
    ) -> None:
        self._runner.close()

    def login(self, code: str = "", ask_code: AskCode | None = None) -> str:
        """Log in, reusing the saved session, and return the user name. Without ask_code nothing prompts."""
        if not self._logged_in:
            self._load_session()
            # aiograpi's own handlers call input().
            self._api.challenge_code_handler = _challenge_code_handler(ask_code)
            self._api.change_password_handler = _refuse_password_change
            if not self._run(self._api.login(self._settings.username, self._settings.password, verification_code=code)):
                raise InstagramError("Instagram did not accept the login")
            self._api.dump_settings(self._settings.session_path)
            self._logged_in = True
        return str(self._api.username)

    def post(self, upload: Upload) -> str:
        """Upload one file and return its media id."""
        operation: Coroutine[Any, Any, Any]
        match upload.kind:
            case PostKind.STORY if is_video(upload.path):
                operation = self._api.video_upload_to_story(upload.path, upload.caption, upload.thumbnail)
            case PostKind.STORY:
                operation = self._api.photo_upload_to_story(upload.path, upload.caption)
            case PostKind.POST if is_video(upload.path):
                operation = self._api.clip_upload(upload.path, upload.caption, upload.thumbnail)
            case PostKind.POST:
                operation = self._api.photo_upload(upload.path, upload.caption)
            case unexpected:
                assert_never(unexpected)
        # aiograpi prints its video analysis, which would mix with the results of the command.
        with redirect_stdout(io.StringIO()):
            return str(self._run(operation).pk)

    def _load_session(self) -> None:
        path = self._settings.session_path
        # Fail before the login: one that cannot be saved looks like a new device next time.
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            return
        try:
            self._api.load_settings(path)
        except ValueError:
            raise InstagramError(f"The session file {path} is damaged. Delete it and log in again") from None
        AppLogger.debug("Session file loaded", path=path)

    def _run(self, operation: Coroutine[Any, Any, Answer]) -> Answer:
        """Run one aiograpi coroutine; the only place that catches aiograpi's exceptions."""
        try:
            return self._runner.run(operation)
        # RuntimeError: aiograpi raises it for a video it cannot read.
        except (ClientError, HTTPError, ValidationError, OSError, RuntimeError) as error:
            if isinstance(error, LoginRequired):
                self._logged_in = False
            # "from None": a traceback of the cause would show response bodies.
            raise InstagramError(_describe(error)) from None
