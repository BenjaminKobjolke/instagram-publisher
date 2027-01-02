"""Fixed values shared by the local Instagram tools."""

CAPTION_SUFFIX = ".txt"
# The first file that exists is the caption, so that other platforms can have a text of their own.
CAPTION_SUFFIXES = (".instagram.txt", CAPTION_SUFFIX)
# Keep each collection sync to a small batch of Instagram downloads.
COLLECTION_POSTS_PER_RUN = 5

# Assumed: no real upload has confirmed the size and the two durations yet.
# Larger videos are shrunk; larger images are rejected.
MAX_FILE_BYTES = 100 * 1024 * 1024
STORY_MAX_VIDEO_SECONDS = 60
POST_MAX_VIDEO_SECONDS = 15 * 60

CAROUSEL_MIN_ITEMS = 2
# Assumed: the limit of the app, not confirmed by a real upload yet.
CAROUSEL_MAX_ITEMS = 20

# Instagram shows at most 1080 pixels.
MAX_VIDEO_SHORT_SIDE_PX = 1080

# Instagram's caption limit.
MAX_CAPTION_CHARS = 2200

# What the Android app sends with a Reel when its author turns on the AI label.
AI_LABEL_METHOD = "SELF_DISCLOSURE_FLOW"
AI_LABEL_FIELDS = {"gen_ai_detection_method": AI_LABEL_METHOD, "is_gen_ai_self_disclosure": "true"}
# The Reel is online, unlike after every other error; argparse uses 2.
EXIT_AI_LABEL_UNCONFIRMED = 3

INSTAGRAM_HOSTS = frozenset({"instagram.com", "www.instagram.com", "m.instagram.com"})
POST_LINK = "https://www.instagram.com/p/{code}/"
# Links to private posts have a longer code; aiograpi also reads only this part.
SHORT_CODE_CHARS = 11

STORY_LIFETIME_SECONDS = 24 * 60 * 60
POST_TRACK_SECONDS = 30 * 24 * 60 * 60

# The third known type, a mention, is not a reply to a story.
STORY_REPLY_TYPES = frozenset({"reply", "reaction"})
REEL_SHARE_ITEM = "reel_share"
MEDIA_TYPE_PHOTO = 1
MEDIA_TYPE_VIDEO = 2
MEDIA_TYPE_ALBUM = 8

# Chats per inbox call and own posts per poll: one page each, to keep the number of requests low.
INBOX_THREADS = 20
FEED_PAGE_SIZE = 30
POST_INSIGHTS_PER_REFRESH = 2
POST_INSIGHTS_COOLDOWN_SECONDS = 60 * 60
POST_INSIGHTS_UNAVAILABLE = "Post insights unavailable"

# Reading more often could get the account flagged as automated.
POLL_SECONDS = 15 * 60
# Windows delivers Ctrl-C only between two waits.
MAX_WAIT_SECONDS = 1

# aiograpi waits this many seconds between requests, so that the account does not look automated.
REQUEST_DELAY_RANGE = [1, 3]
AIOGRAPI_LOGGERS = ("aiograpi", "private_request", "public_request", "graphql_request")

# Named in messages that tell the user what to run.
LOGIN_COMMAND = "start.bat login"
LINK_COMMAND = "start.bat link-history --from OLD_NAME"

CHALLENGE_MESSAGE = (
    f"Instagram asks for a confirmation. Run `{LOGIN_COMMAND}`; "
    "if it asks again, confirm the login in the Instagram app first."
)
MAX_ERROR_CHARS = 300

ENV_DB_PATH = "DB_PATH"
ENV_IG_USERNAME = "IG_USERNAME"
ENV_IG_PASSWORD = "IG_PASSWORD"
ENV_SESSION_PATH = "SESSION_PATH"
ENV_LOG_LEVEL = "LOG_LEVEL"
ENV_STATISTICS_API_URL = "IGP_STATISTICS_API_URL"
ENV_STATISTICS_API_KEY = "IGP_STATISTICS_API_KEY"
ENV_SUBMIT_POST_INSIGHTS = "IGP_SUBMIT_POST_INSIGHTS"

SUPPLIER_TYPE = "instagram"
# UTC days sent per run, today included.
SUBMIT_DAYS = 30
SUBMIT_SECONDS = 60 * 60
