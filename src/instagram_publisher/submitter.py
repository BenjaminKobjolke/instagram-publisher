"""Send the recent posts and daily views, likes and replies to the statistics API."""

from datetime import UTC, datetime, timedelta
from http.client import HTTPException
from pathlib import Path

from statistics_api_supplier import ApiSubmitError, StatisticsApiClient, SupplierConfig, fetched_at_now

from instagram_publisher.constants import SUBMIT_DAYS, SUPPLIER_TYPE
from instagram_publisher.errors import SubmitError
from instagram_publisher.models import InstagramRun, RunDay, RunPost
from instagram_publisher.store import PostStore


def build_run(store: PostStore, account: str, fetched_at: str) -> InstagramRun:
    """Collect the last SUBMIT_DAYS UTC days, without any reply text; never-synced posts are left out."""
    stats = store.stats(account)
    if not stats:
        return InstagramRun(fetched_at, [], [])
    today = datetime.fromisoformat(fetched_at).astimezone(UTC).date()
    window_start = today - timedelta(days=SUBMIT_DAYS - 1)
    posts = [
        RunPost(
            media_id=entry.post.media_id,
            kind=entry.post.kind,
            file_name=Path(entry.post.file_path).name,
            file_path=entry.post.file_path,
            posted_at=datetime.fromtimestamp(entry.post.posted_at, UTC).isoformat(),
            views=entry.totals.views,
            likes=entry.totals.likes,
            replies=entry.totals.replies,
        )
        for entry in stats
        if entry.totals is not None
        and window_start <= datetime.fromtimestamp(entry.post.posted_at, UTC).date() <= today
    ]
    # Zeros are sent too: a withdrawn like must be able to lower a day that is already stored.
    first_day = max(window_start, datetime.fromtimestamp(stats[0].post.posted_at, UTC).date())
    counts = {day.date: day for day in store.daily_counts(account, window_start.isoformat())}
    dates = [(first_day + timedelta(days=offset)).isoformat() for offset in range((today - first_day).days + 1)]
    return InstagramRun(fetched_at, posts, [counts.get(date, RunDay(date, 0, 0, 0)) for date in dates])


class Submitter:
    def __init__(self, config: SupplierConfig, store: PostStore, account: str) -> None:
        self._client = StatisticsApiClient(config, SUPPLIER_TYPE)
        self._store = store
        self._account = account

    def submit(self) -> InstagramRun:
        """Send one run, without a retry, and return it."""
        run = build_run(self._store, self._account, fetched_at_now())
        try:
            self._client.submit_run(run.to_json())
        except (ApiSubmitError, OSError, HTTPException) as error:
            raise SubmitError(f"Nothing submitted: {error}") from error
        return run
