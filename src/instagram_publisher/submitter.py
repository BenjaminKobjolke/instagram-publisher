"""Send recent posts, reposts, daily engagement and follower totals to the statistics API."""

from datetime import UTC, datetime, timedelta
from http.client import HTTPException

from statistics_api_supplier import ApiSubmitError, StatisticsApiClient, SupplierConfig, fetched_at_now

from instagram_publisher.constants import POST_LINK, SUBMIT_DAYS, SUPPLIER_TYPE
from instagram_publisher.errors import AppError, SubmitError
from instagram_publisher.models import InstagramRun, PostKind, RepostKind, RunDay, RunPost
from instagram_publisher.store import PostStore


def _utc(timestamp: int) -> datetime:
    return datetime.fromtimestamp(timestamp, UTC)


def build_run(
    store: PostStore, account_id: str, fetched_at: str, *, submit_post_insights: bool = False
) -> InstagramRun:
    """Collect the last SUBMIT_DAYS UTC days, without any reply text; never-synced posts are left out."""
    today = datetime.fromisoformat(fetched_at).astimezone(UTC).date()
    window_start = today - timedelta(days=SUBMIT_DAYS - 1)

    def is_recent(timestamp: int) -> bool:
        return window_start <= _utc(timestamp).date() <= today

    stats = store.stats(account_id)
    posts = [
        RunPost(
            media_id=entry.post.media_id,
            kind=entry.post.kind,
            file_name=entry.post.file_name,
            file_path=entry.post.file_path,
            posted_at=_utc(entry.post.posted_at).isoformat(),
            views=entry.totals.views,
            likes=entry.totals.likes,
            replies=entry.totals.replies,
            insights=entry.insights if submit_post_insights and entry.post.kind is PostKind.POST else None,
        )
        for entry in stats
        if entry.totals is not None and is_recent(entry.post.posted_at)
    ]
    posts += [
        RunPost(
            # Not the number of the original: that one is already in the run when this tool posted it.
            media_id=f"{repost.kind}:{repost.code}",
            kind=repost.kind,
            file_name=repost.code,
            file_path=POST_LINK.format(code=repost.code),
            posted_at=_utc(repost.reposted_at).isoformat(),
            # The contract defines these three as not measured.
            views=None,
            likes=0,
            replies=0,
        )
        for repost in store.reposts(account_id, RepostKind.REPOST)
        if is_recent(repost.reposted_at)
    ]
    counts = {day.date: day for day in store.daily_counts(account_id, window_start.isoformat())}
    # Nobody read the numbers before a post from the app was found, so its age says nothing about those days.
    first_post = next((_utc(entry.post.posted_at).date() for entry in stats if not entry.post.from_app), None)
    daily: list[RunDay] = []
    for offset in range(SUBMIT_DAYS):
        day = window_start + timedelta(days=offset)
        key = day.isoformat()
        # Keep gaps after the first published post or reading. Zero gains can correct a previously submitted like.
        if daily or key in counts or (first_post and day >= first_post):
            daily.append(counts.get(key, RunDay(key, 0, 0, 0)))
    return InstagramRun(fetched_at, posts, daily)


class Submitter:
    def __init__(
        self, config: SupplierConfig, store: PostStore, username: str, *, submit_post_insights: bool = False
    ) -> None:
        self._client = StatisticsApiClient(config, SUPPLIER_TYPE)
        self._store = store
        self._username = username
        self._submit_post_insights = submit_post_insights

    def submit(self) -> InstagramRun:
        """Send one run, without a retry, and return it."""
        try:
            # Looked up here and not before: listen creates the submitter before its first login.
            account = self._store.history.resolve(self._username)
            fetched_at = fetched_at_now()
            run = (
                build_run(self._store, account.account_id, fetched_at, submit_post_insights=self._submit_post_insights)
                if account
                else InstagramRun(fetched_at, [], [])
            )
            self._client.submit_run(run.to_json())
        except (AppError, ApiSubmitError, OSError, HTTPException) as error:
            raise SubmitError(f"Nothing submitted: {error}") from error
        return run

    def report_error(self, message: str) -> None:
        """Show the message on the dashboard until the next stored run; never raises."""
        self._client.report_error(message)
