"""Share an existing post of any account, as a repost or in the own story."""

import re
import sqlite3
import time
from urllib.parse import urlsplit

from instagram_publisher.confirmed_login import log_in
from instagram_publisher.constants import INSTAGRAM_HOSTS, SHORT_CODE_CHARS
from instagram_publisher.errors import PublishError
from instagram_publisher.instagram_client import InstagramClient
from instagram_publisher.models import Repost, RepostKind, format_local_time
from instagram_publisher.settings import Settings
from instagram_publisher.store import PostStore

# A user name can come before the type of the post.
_POST_PATH = re.compile(r"(?:/[A-Za-z0-9_.]+)?/(?:p|reel|reels|tv)/([A-Za-z0-9_-]+)/?")


def post_code(url: str) -> str:
    """Read the short code from the link of a post or Reel."""
    try:
        parts = urlsplit(url)
        known = parts.scheme in ("http", "https") and parts.hostname in INSTAGRAM_HOSTS
    except ValueError:
        known = False
    if known and parts.path.lower().startswith("/share/"):
        # Its token looks like a short code, but it would lead to a different post.
        raise PublishError("Share links are not supported. Open the link in a browser and copy the address it leads to")
    match = _POST_PATH.fullmatch(parts.path) if known else None
    if match is None:
        raise PublishError(f"Not a link to an Instagram post or Reel: {url}")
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
                "Running repost again shares it a second time"
            ) from error
        return author
