"""Read the counters and story replies of live media, store them per UTC day and submit them hourly."""

import time
from collections.abc import Sequence
from datetime import UTC, datetime

from instagram_publisher.app_logger import AppLogger
from instagram_publisher.confirmed_login import log_in
from instagram_publisher.constants import MAX_WAIT_SECONDS, POLL_SECONDS, SUBMIT_SECONDS
from instagram_publisher.errors import AppError, InstagramError, SubmitError
from instagram_publisher.instagram_client import InstagramClient
from instagram_publisher.models import Post, PostKind, SyncResult, Totals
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
        self._sync_failure: str | None = None

    def sync(self) -> SyncResult:
        """Read all live media once; one failing story or post does not stop the others."""
        account = log_in(self._client, self._store)
        now = int(time.time())
        day = datetime.fromtimestamp(now, UTC).date().isoformat()
        live = self._store.live_posts(account.account_id, now)
        synced = self._sync_stories([post for post in live if post.kind is PostKind.STORY], day)
        synced += self._sync_posts([post for post in live if post.kind is PostKind.POST], day)
        return SyncResult(synced, len(live) - synced)

    def listen(self) -> None:
        """Sync every POLL_SECONDS and submit hourly until interrupted; the caller handles the KeyboardInterrupt."""
        AppLogger.info("Listening for views, likes and replies", username=self._settings.username)
        if self._submitter is None:
            AppLogger.info("Statistics API is not configured, nothing will be submitted")
        next_submit = time.monotonic()
        while True:
            try:
                result = self.sync()
                AppLogger.info("Media updated", synced=result.synced, failed=result.failed)
                total = result.synced + result.failed
                self._sync_failure = (
                    f"{result.failed} of {total} stories and posts could not be updated" if result.failed else None
                )
            # Not only InstagramError: posts that are not linked yet can be linked while this waits.
            except AppError as error:
                AppLogger.warning(f"Not synced, next attempt in {POLL_SECONDS // 60} minutes", error=error)
                self._sync_failure = str(error)
            for _ in range(POLL_SECONDS // MAX_WAIT_SECONDS):
                if self._submitter and time.monotonic() >= next_submit:
                    self._submit(self._submitter)
                    next_submit = time.monotonic() + SUBMIT_SECONDS
                time.sleep(MAX_WAIT_SECONDS)

    def _submit(self, submitter: Submitter) -> None:
        try:
            run = submitter.submit()
            AppLogger.info("Statistics submitted", posts=len(run.posts), days=len(run.daily))
        except SubmitError as error:
            AppLogger.warning(f"Statistics not submitted, next attempt in {SUBMIT_SECONDS // 60} minutes", error=error)
        # After the submit: the stored run holds old figures and clears the error.
        if self._sync_failure:
            submitter.report_error(self._sync_failure)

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

    def _sync_posts(self, posts: Sequence[Post], day: str) -> int:
        if not posts:
            return 0
        try:
            totals = self._client.post_totals()
        except InstagramError as error:
            AppLogger.warning("Posts not updated", error=error)
            return 0
        synced = 0
        for post in posts:
            if post.media_id not in totals:
                AppLogger.warning("Post not found among the newest posts of the account", file=post.file_path)
                continue
            self._store.save_totals(post.media_id, day, totals[post.media_id])
            synced += 1
        return synced
