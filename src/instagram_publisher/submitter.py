"""Send the recent posts, reposts and daily views, likes and replies to the statistics API."""

from datetime import UTC, datetime, timedelta
from http.client import HTTPException
from pathlib import Path

from statistics_api_supplier import ApiSubmitError, StatisticsApiClient, SupplierConfig, fetched_at_now

from instagram_publisher.constants import POST_LINK, SUBMIT_DAYS, SUPPLIER_TYPE
from instagram_publisher.errors import AppError, SubmitError
from instagram_publisher.models import InstagramRun, RepostKind, RunDay, RunPost
from instagram_publisher.store import PostStore


def _utc(timestamp: int) -> datetime:
    return datetime.fromtimestamp(timestamp, UTC)


def build_run(store: PostStore, account_id: str, fetched_at: str) -> InstagramRun:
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
            file_name=Path(entry.post.file_path).name,
            file_path=entry.post.file_path,
            posted_at=_utc(entry.post.posted_at).isoformat(),
            views=entry.totals.views,
            likes=entry.totals.likes,
            replies=entry.totals.replies,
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
    if not stats:
        return InstagramRun(fetched_at, posts, [])
    # Zeros are sent too: a withdrawn like must be able to lower a day that is already stored.
    first_day = max(window_start, _utc(stats[0].post.posted_at).date())
    counts = {day.date: day for day in store.daily_counts(account_id, window_start.isoformat())}
    dates = [(first_day + timedelta(days=offset)).isoformat() for offset in range((today - first_day).days + 1)]
    return InstagramRun(fetched_at, posts, [counts.get(date, RunDay(date, 0, 0, 0)) for date in dates])


class Submitter:
    def __init__(self, config: SupplierConfig, store: PostStore, username: str) -> None:
        self._client = StatisticsApiClient(config, SUPPLIER_TYPE)
        self._store = store
        self._username = username

    def submit(self) -> InstagramRun:
        """Send one run, without a retry, and return it."""
        try:
            # Looked up here and not before: listen creates the submitter before its first login.
            account = self._store.history.resolve(self._username)
            fetched_at = fetched_at_now()
            run = (
                build_run(self._store, account.account_id, fetched_at) if account else InstagramRun(fetched_at, [], [])
            )
            self._client.submit_run(run.to_json())
        except (AppError, ApiSubmitError, OSError, HTTPException) as error:
            raise SubmitError(f"Nothing submitted: {error}") from error
        return run

    def report_error(self, message: str) -> None:
        """Show the message on the dashboard until the next stored run; never raises."""
        self._client.report_error(message)
