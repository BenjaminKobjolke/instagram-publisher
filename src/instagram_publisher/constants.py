"""Fixed values shared by the local Instagram tools."""

# Video encoding constraints retained for the later publishing ticket.
MAX_FILE_BYTES = (50 * 1024 * 1024 - 4096) // 4 * 3
MAX_VIDEO_SHORT_SIDE_PX = 720
AUDIO_BITRATE_BPS = 128_000
MIN_VIDEO_BITRATE_BPS = 300_000
VIDEO_SIZE_FACTOR = 0.9

STORY_LIFETIME_SECONDS = 24 * 60 * 60
POST_TRACK_SECONDS = 30 * 24 * 60 * 60

ENV_DB_PATH = "DB_PATH"
ENV_LOG_LEVEL = "LOG_LEVEL"
