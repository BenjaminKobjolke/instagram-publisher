"""SQLite persistence for post insight readings and request attempts."""

import json
import sqlite3
from collections.abc import Sequence
from typing import cast

from instagram_publisher.constants import POST_INSIGHTS_COOLDOWN_SECONDS
from instagram_publisher.post_insights import PostInsights

_UPDATE_ATTEMPT = (
    "ON CONFLICT (media_id) DO UPDATE SET attempted_at = excluded.attempted_at "
    "WHERE excluded.attempted_at > post_insight_attempts.attempted_at"
)


class InsightStore:
    """Track insights on the same connection as their parent posts."""

    def __init__(self, db: sqlite3.Connection) -> None:
        self._db = db

    def save(self, media_id: str, reading: PostInsights) -> None:
        """Save the latest complete reading for its UTC day."""
        day = reading.observed_at.date().isoformat()
        # Fixed-width UTC text orders observations exactly, including times a microsecond apart.
        observed_at = reading.observed_at.isoformat(timespec="microseconds")
        metrics = reading.model_dump_json(exclude={"observed_at"}, exclude_none=True)
        with self._db:
            self._db.execute(
                "INSERT INTO post_insights (media_id, day, observed_at, metrics_json) VALUES (?, ?, ?, ?) "
                "ON CONFLICT (media_id, day) DO UPDATE SET "
                "observed_at = excluded.observed_at, metrics_json = excluded.metrics_json "
                "WHERE excluded.observed_at > post_insights.observed_at",
                (media_id, day, observed_at, metrics),
            )

    def record_attempt(self, media_id: str, attempted_at: int) -> None:
        """Record the attempt time in Unix seconds even when no reading arrives."""
        with self._db:
            self._db.execute(
                "INSERT INTO post_insight_attempts (media_id, attempted_at) VALUES (?, ?) " + _UPDATE_ATTEMPT,
                (media_id, attempted_at),
            )

    def claim_next_attempt(self, media_ids: Sequence[str], attempted_at: int) -> str | None:
        """Claim the next eligible post and commit the attempt before returning it."""
        with self._db:
            # The write statement locks before selecting, so two refreshes cannot claim the same post.
            row = self._db.execute(
                "INSERT INTO post_insight_attempts (media_id, attempted_at) "
                "SELECT p.media_id, ? FROM json_each(?) AS candidate "
                "JOIN posts p ON p.media_id = candidate.value "
                "LEFT JOIN post_insight_attempts a ON a.media_id = p.media_id "
                "WHERE a.attempted_at IS NULL OR a.attempted_at <= ? "
                "ORDER BY a.attempted_at, p.posted_at DESC, p.rowid DESC LIMIT 1 "
                + _UPDATE_ATTEMPT
                + " RETURNING media_id",
                (attempted_at, json.dumps(list(media_ids)), attempted_at - POST_INSIGHTS_COOLDOWN_SECONDS),
            ).fetchone()
        return cast(str, row[0]) if row else None

    def last_attempt(self, media_id: str) -> int | None:
        row = self._db.execute(
            "SELECT attempted_at FROM post_insight_attempts WHERE media_id = ?", (media_id,)
        ).fetchone()
        return cast(int, row[0]) if row else None
