"""Share an existing post of any account, as a repost or in the own story."""

import re
import sqlite3
import time
from pathlib import Path
from urllib.parse import urlsplit

from publisher_library import format_local_time

from instagram_publisher.confirmed_login import log_in
from instagram_publisher.constants import INSTAGRAM_HOSTS, SHORT_CODE_CHARS
from instagram_publisher.errors import PublishError
from instagram_publisher.instagram_client import InstagramClient
from instagram_publisher.models import Repost, RepostKind
from instagram_publisher.settings import Settings
from instagram_publisher.store import PostStore

# A user name can come before the type of the post.
_POST_PATH = re.compile(r"(?:/[A-Za-z0-9_.]+)?/(?:p|reel|reels|tv)/([A-Za-z0-9_-]+)/?")
# Exactly the length of a code, so that endings such as [1080p] are not taken for one.
_DOWNLOAD_NAME = re.compile(rf".*\[([A-Za-z0-9_-]{{{SHORT_CODE_CHARS}}})\]")


def downloaded_code(path: Path) -> str | None:
    """Read the bracketed post code at the end of a download's file name stem."""
    match = _DOWNLOAD_NAME.fullmatch(path.stem)
    return match[1] if match else None


def is_link(source: str) -> bool:
    return source.lower().startswith(("http://", "https://"))


def post_code(source: str) -> str:
    """Read the short code from the link of a post or Reel, or from the name of a file that yt-dlp downloaded."""
    path = Path(source)
    if path.is_file():
        code = downloaded_code(path)
        if code is None:
            raise PublishError(f"The file name does not end with the ID of an Instagram post in brackets: {path.name}")
        return code
    try:
        parts = urlsplit(source)
        known = parts.scheme in ("http", "https") and parts.hostname in INSTAGRAM_HOSTS
    except ValueError:
        known = False
    if known and parts.path.lower().startswith("/share/"):
        # Its token looks like a short code, but it would lead to a different post.
        raise PublishError("Share links are not supported. Open the link in a browser and copy the address it leads to")
    match = _POST_PATH.fullmatch(parts.path) if known else None
    if match is None:
        raise PublishError(f"Not a link to an Instagram post or Reel, and not a file: {source}")
    return match[1][:SHORT_CODE_CHARS]


class Reposter:
    def __init__(self, client: InstagramClient, store: PostStore, settings: Settings) -> None:
        self._client = client
        self._store = store
        self._settings = settings

    def preview(self, code: str, kind: RepostKind) -> int | None:
        """Tell when the post was last shared this way, without contacting Instagram."""
        account = self._store.history.find(self._settings.username)
        return self._store.last_reposted_at(account.account_id, kind, code) if account else None

    def repost(self, code: str, kind: RepostKind, again: bool) -> str:
        """Share the post and return the name of its author; a repeated share is an error without again."""
        account = log_in(self._client, self._store)
        earlier = self._store.last_reposted_at(account.account_id, kind, code)
        if earlier is not None and not again:
            when = format_local_time(earlier)
            raise PublishError(f"{code} was already {kind.past_tense} on {when}. Add --again to do it anyway")
        author = self._client.repost(code, kind)
        try:
            self._store.save_repost(Repost(account.account_id, kind, code, int(time.time())))
        except sqlite3.Error as error:
            raise PublishError(
                f"{code} was {kind.past_tense}, but the tool could not remember it: {error}. "
                "Running publish again shares it a second time"
            ) from error
        return author
