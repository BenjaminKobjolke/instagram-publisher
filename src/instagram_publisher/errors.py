"""Expected failures; the CLI turns them into exit code 1."""

from publisher_library import AppError, PublishError

__all__ = ["AppError", "ConfigError", "InstagramError", "PublishError", "SubmitError"]


class ConfigError(AppError):
    """A setting is missing or invalid."""


class InstagramError(AppError):
    """Instagram is unreachable, refused a request or sent an unusable answer."""


class SubmitError(AppError):
    """The statistics API did not store the run."""
