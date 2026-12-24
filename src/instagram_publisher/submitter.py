"""Send the recent posts and daily views, likes and replies to the statistics API."""

from dataclasses import replace
from datetime import UTC, datetime, time, timedelta
from http.client import HTTPException
from pathlib import Path

from statistics_api_supplier import ApiSubmitError, StatisticsApiClient, SupplierConfig, fetched_at_now

from instagram_publisher.constants import REPLIES_RECORDED_SINCE, SUBMIT_DAYS, SUPPLIER_TYPE
from instagram_publisher.errors import SubmitError
from instagram_publisher.models import RunDay, RunPost, WhatsappRun
from instagram_publisher.store import StatusStore


def _known_replies(count: int | None, day: str) -> int | None:
    """Turn a zero from before replies were recorded into None; ISO dates and times compare as text."""
    return count or (0 if day >= REPLIES_RECORDED_SINCE else None)


def build_run(store: StatusStore, session: str, fetched_at: str) -> WhatsappRun:
    """Collect the last SUBMIT_DAYS UTC days, without any viewer or sender ID or reply text."""
    stats = store.stats(session)
    if not stats:
        return WhatsappRun(fetched_at, [], [])
    today = datetime.fromisoformat(fetched_at).astimezone(UTC).date()
    window_start = today - timedelta(days=SUBMIT_DAYS - 1)
    since = int(datetime.combine(window_start, time.min, UTC).timestamp())
    posts = [
        RunPost(
            message_id=entry.post.message_id,
            file_name=Path(entry.post.file_path).name,
            file_path=entry.post.file_path,
            posted_at=(posted_at := datetime.fromtimestamp(entry.post.posted_at, UTC).isoformat()),
            views=entry.views,
            likes=len(entry.emojis),
            replies=_known_replies(len(entry.replies), posted_at),
        )
        for entry in stats
        if entry.post.posted_at >= since
    ]
    # Zeros are sent too: a withdrawn like must be able to lower a day that is already stored.
    first_day = max(window_start, datetime.fromtimestamp(stats[0].post.posted_at, UTC).date())
    counts = {day.date: day for day in store.daily_counts(session, since)}
    dates = [(first_day + timedelta(days=offset)).isoformat() for offset in range((today - first_day).days + 1)]
    days = [counts.get(date, RunDay(date, 0, 0, 0)) for date in dates]
    return WhatsappRun(fetched_at, posts, [replace(day, replies=_known_replies(day.replies, day.date)) for day in days])


class Submitter:
    def __init__(self, config: SupplierConfig, store: StatusStore, session: str) -> None:
        self._client = StatisticsApiClient(config, SUPPLIER_TYPE)
        self._store = store
        self._session = session

    def submit(self) -> WhatsappRun:
        """Send one run, without a retry, and return it."""
        run = build_run(self._store, self._session, fetched_at_now())
        try:
            self._client.submit_run(run.to_json())
        except (ApiSubmitError, OSError, HTTPException) as error:
            raise SubmitError(f"Nothing submitted: {error}") from error
        return run
