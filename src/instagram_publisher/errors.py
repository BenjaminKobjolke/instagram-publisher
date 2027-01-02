"""Expected failures; the CLI turns them into exit code 1, and AiLabelError into one of its own."""

from aiograpi.exceptions import (
    BadPassword,
    ChallengeRequired,
    ClientThrottledError,
    FeedbackRequired,
    PleaseWaitFewMinutes,
    RateLimitError,
    TwoFactorRequired,
)
from publisher_library import AppError, PublishError
from pydantic import ValidationError

from instagram_publisher.constants import CHALLENGE_MESSAGE, ENV_IG_PASSWORD, LOGIN_COMMAND, MAX_ERROR_CHARS

__all__ = [
    "MALFORMED_ANSWER",
    "AiLabelError",
    "AppError",
    "ConfigError",
    "InstagramError",
    "PublishError",
    "SubmitError",
    "describe_error",
]

# What aiograpi raises when an answer does not have the shape it expects.
MALFORMED_ANSWER = (LookupError, TypeError, AttributeError)

# The first matching row wins; every other error is described by its type and text.
ERROR_MESSAGES: tuple[tuple[tuple[type[Exception], ...], str], ...] = (
    ((TwoFactorRequired,), f"A two-factor code is needed. Run `{LOGIN_COMMAND} --code <code>`"),
    ((ChallengeRequired,), CHALLENGE_MESSAGE),
    ((BadPassword,), f"{ENV_IG_PASSWORD} is wrong"),
    (
        (PleaseWaitFewMinutes, RateLimitError, ClientThrottledError, FeedbackRequired),
        "Instagram asks to wait. Try again later",
    ),
)


class ConfigError(AppError):
    """A setting is missing or invalid."""


class InstagramError(AppError):
    """Instagram is unreachable, refused a request or sent an unusable answer."""


class AiLabelError(PublishError):
    """A post is online and recorded, but Instagram did not confirm its AI label."""


class SubmitError(AppError):
    """The statistics API did not store the run."""


def describe_error(error: Exception) -> str:
    """Say what an exception of aiograpi means, without private data."""
    if isinstance(error, ValidationError):
        # Its text quotes the rejected input, which can be a private message.
        return f"Instagram sent an unusable {error.title}: {error.error_count()} validation errors"
    for types, message in ERROR_MESSAGES:
        if isinstance(error, types):
            return message
    return f"{type(error).__name__}: {str(error)[:MAX_ERROR_CHARS]}"
