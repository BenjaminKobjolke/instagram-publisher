"""Expected failures; the CLI turns them into exit code 1."""


class AppError(Exception):
    """Base of all expected failures."""


class ConfigError(AppError):
    """A setting is missing or invalid."""


class InstagramError(AppError):
    """Instagram is unreachable, refused a request or sent an unusable answer."""


class PublishError(AppError):
    """Files could not be selected or posted."""


class SubmitError(AppError):
    """The statistics API did not store the run."""
