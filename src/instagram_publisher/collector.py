"""Collect follower totals and live media statistics per UTC day and submit them hourly."""

import sqlite3
import time
from collections.abc import Sequence
from datetime import UTC, datetime

from instagram_publisher.app_logger import AppLogger
from instagram_publisher.confirmed_login import log_in
from instagram_publisher.constants import (
    MAX_WAIT_SECONDS,
    POLL_SECONDS,
    POST_INSIGHTS_PER_REFRESH,
    POST_INSIGHTS_UNAVAILABLE,
    SUBMIT_SECONDS,
)
from instagram_publisher.errors import AppError, InstagramError, SubmitError
from instagram_publisher.instagram_client import InstagramClient
from instagram_publisher.models import Post, PostKind, SyncResult, Totals
from instagram_publisher.post_insights import is_media_pk
from instagram_publisher.settings import Settings
from instagram_publisher.store import PostStore
from instagram_publisher.submitter import Submitter


class Collector:
    def __init__(
        self, client: InstagramClient, store: PostStore, settings: Settings, submitter: Submitter | None = None
    ) -> None:
        self._client = client
        self._store = store
        self._settings = settings
        self._submitter = submitter

    def sync(self) -> SyncResult:
        """Read followers and live media independently so one failed read does not stop the others."""
        account = log_in(self._client, self._store)
        try:
            followers = self._client.follower_count()
        except InstagramError as error:
            AppLogger.warning("Follower count not updated", error=error)
            followers = None
        now = int(time.time())
        if followers is not None:
            self._store.save_followers(account.account_id, followers, now)
        day = datetime.fromtimestamp(now, UTC).date().isoformat()
        live = self._store.live_posts(account.account_id, now)
        synced = self._sync_stories([post for post in live if post.kind is PostKind.STORY], day)
        matched_posts = self._sync_posts([post for post in live if post.kind is PostKind.POST], day)
        self._sync_post_insights(matched_posts)
        synced += len(matched_posts)
        return SyncResult(synced, len(live) - synced, followers)

    def listen(self) -> None:
        """Sync every POLL_SECONDS and submit hourly until interrupted; the caller handles the KeyboardInterrupt."""
        AppLogger.info("Listening for followers, views, likes and replies", username=self._settings.username)
        if self._submitter is None:
            AppLogger.info("Statistics API is not configured, nothing will be submitted")
        next_submit = time.monotonic()
        while True:
            try:
                result = self.sync()
                AppLogger.info("Media updated", synced=result.synced, failed=result.failed, followers=result.followers)
                failure = result.failure
            # Not only InstagramError: posts that are not linked yet can be linked while this waits.
            except AppError as error:
                AppLogger.warning(f"Not synced, next attempt in {POLL_SECONDS // 60} minutes", error=error)
                result = None
                failure = str(error)
            for _ in range(POLL_SECONDS // MAX_WAIT_SECONDS):
                if self._submitter and time.monotonic() >= next_submit:
                    if result is not None:
                        self._submit(self._submitter)
                    # A stored run clears the error, so report partial failures afterwards.
                    if failure:
                        self._submitter.report_error(failure)
                    next_submit = time.monotonic() + SUBMIT_SECONDS
                time.sleep(MAX_WAIT_SECONDS)

    @staticmethod
    def _submit(submitter: Submitter) -> None:
        try:
            run = submitter.submit()
            AppLogger.info("Statistics submitted", posts=len(run.posts), days=len(run.daily))
        except SubmitError as error:
            AppLogger.warning(f"Statistics not submitted, next attempt in {SUBMIT_SECONDS // 60} minutes", error=error)

    def _sync_stories(self, stories: Sequence[Post], day: str) -> int:
        if not stories:
            return 0
        self._save_replies()
        synced = 0
        for story in stories:
            try:
                counts = self._client.story_counts(story.media_id)
            except InstagramError as error:
                AppLogger.warning("Story not updated", file=story.file_path, error=error)
                continue
            replies = self._store.count_replies(story.media_id)
            self._store.save_totals(story.media_id, day, Totals(counts.views, counts.likes, replies))
            synced += 1
        return synced

    def _save_replies(self) -> None:
        try:
            replies = self._client.story_replies()
        except InstagramError as error:
            # Not a failure of a story: Instagram keeps the replies, so a later sync usually still finds them.
            AppLogger.warning("Replies not updated", error=error)
            return
        for reply in replies:
            self._store.save_reply(reply)

    def _sync_posts(self, posts: Sequence[Post], day: str) -> list[str]:
        if not posts:
            return []
        try:
            totals = self._client.post_totals()
        except InstagramError as error:
            AppLogger.warning("Posts not updated", error=error)
            return []
        matched: list[str] = []
        for post in posts:
            reading = totals.get(post.media_id)
            if reading is None:
                AppLogger.warning("Post not found among the newest posts of the account", file=post.file_path)
                continue
            self._store.save_totals(post.media_id, day, reading)
            matched.append(post.media_id)
        return matched

    def _sync_post_insights(self, matched_posts: Sequence[str]) -> None:
        candidates = [media_id for media_id in matched_posts if is_media_pk(media_id)]
        try:
            for _ in range(min(POST_INSIGHTS_PER_REFRESH, len(candidates))):
                media_id = self._store.insights.claim_next_attempt(candidates, int(time.time()))
                if media_id is None:
                    return
                candidates.remove(media_id)
                reading = self._client.post_insights(media_id)
                if reading is None:
                    AppLogger.warning(POST_INSIGHTS_UNAVAILABLE)
                else:
                    self._store.insights.save(media_id, reading)
        except (InstagramError, sqlite3.Error):
            AppLogger.warning(POST_INSIGHTS_UNAVAILABLE)
