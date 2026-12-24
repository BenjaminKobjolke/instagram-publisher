"""Fixed values shared by the local Instagram tools."""

# Video encoding constraints retained for the later publishing ticket.
MAX_FILE_BYTES = (50 * 1024 * 1024 - 4096) // 4 * 3
MAX_VIDEO_SHORT_SIDE_PX = 720
AUDIO_BITRATE_BPS = 128_000
MIN_VIDEO_BITRATE_BPS = 300_000
VIDEO_SIZE_FACTOR = 0.9

STORY_LIFETIME_SECONDS = 24 * 60 * 60
POST_TRACK_SECONDS = 30 * 24 * 60 * 60

# aiograpi waits this many seconds between requests, so that the account does not look automated.
REQUEST_DELAY_RANGE = [1, 3]
AIOGRAPI_LOGGERS = ("aiograpi", "private_request", "public_request", "graphql_request")

ENV_DB_PATH = "DB_PATH"
ENV_IG_USERNAME = "IG_USERNAME"
ENV_IG_PASSWORD = "IG_PASSWORD"
ENV_SESSION_PATH = "SESSION_PATH"
ENV_LOG_LEVEL = "LOG_LEVEL"
