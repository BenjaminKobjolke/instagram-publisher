"""SQLite storage for Instagram posts, story replies, daily totals, followers and reposts."""

import json
import sqlite3
from collections.abc import Sequence
from dataclasses import asdict, astuple, fields, replace
from datetime import UTC, date, datetime
from pathlib import Path
from types import TracebackType
from typing import Any, cast

from instagram_publisher.account_history import AccountHistory
from instagram_publisher.errors import AppError
from instagram_publisher.insight_store import InsightStore
from instagram_publisher.models import (
    FollowerCount,
    Post,
    PostKind,
    PostStats,
    Reply,
    Repost,
    RepostKind,
    RunDay,
    Totals,
)
from instagram_publisher.post_insights import PostInsights
from instagram_publisher.store_schema import prepare_schema

_POST_FIELDS = tuple(field.name for field in fields(Post))
_POST_COLUMNS = ", ".join(_POST_FIELDS)


class PostStore:
    def __init__(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path)
        try:
            self._db.execute("PRAGMA foreign_keys = ON")
            prepare_schema(self._db)
        except (sqlite3.Error, AppError):
            self._db.close()
            raise
        self.history = AccountHistory(self._db)
        self.insights = InsightStore(self._db)

    def __enter__(self) -> "PostStore":
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, traceback: TracebackType | None
    ) -> None:
        self._db.close()

    def add_post(self, post: Post) -> None:
        """Record a post; a published file replaces what sync found of it, and not the other way round."""
        if post.account_id is None:
            raise ValueError("a new post needs the number of its account")
        insert = f"INSERT INTO posts ({_POST_COLUMNS}) VALUES ({', '.join('?' * len(_POST_FIELDS))})"
        with self._db:
            if post.from_app:
                self._db.execute(f"{insert} ON CONFLICT (media_id) DO NOTHING", astuple(post))
                return
            # listen can find the post online before publish records it here.
            completed = self._db.execute(
                "UPDATE posts SET file_path = :file_path, sha256 = :sha256, posted_at = :posted_at, title = :title "
                "WHERE media_id = :media_id AND account_id = :account_id AND sha256 = ''",
                asdict(post),
            )
            if not completed.rowcount:
                self._db.execute(insert, astuple(post))

    @staticmethod
    def _post(row: Sequence[Any]) -> Post:
        post = Post(*row)
        return replace(post, kind=PostKind(post.kind))

    def live_posts(self, account_id: str, now: int) -> list[Post]:
        rows = self._db.execute(
            f"SELECT {_POST_COLUMNS} FROM posts WHERE account_id = ? ORDER BY posted_at, rowid", (account_id,)
        )
        return [post for row in rows if (post := self._post(row)).is_live(now)]

    def last_posted(self, account_id: str) -> dict[tuple[PostKind, str], int]:
        """Return when each file, identified by its hash, was last posted as each kind; expired posts count too."""
        rows = self._db.execute(
            "SELECT kind, sha256, MAX(posted_at) FROM posts WHERE account_id = ? GROUP BY kind, sha256", (account_id,)
        )
        return {(PostKind(kind), sha256): posted_at for kind, sha256, posted_at in rows}

    def save_reply(self, reply: Reply) -> bool:
        if self._db.execute("SELECT 1 FROM posts WHERE media_id = ?", (reply.media_id,)).fetchone() is None:
            return False
        with self._db:
            cursor = self._db.execute(
                "INSERT INTO replies (media_id, reply_id, text) VALUES (?, ?, ?) ON CONFLICT DO NOTHING",
                (reply.media_id, reply.reply_id, reply.text),
            )
        return cursor.rowcount > 0

    def count_replies(self, media_id: str) -> int:
        row = self._db.execute("SELECT COUNT(*) FROM replies WHERE media_id = ?", (media_id,)).fetchone()
        return cast(int, row[0])

    def save_totals(self, media_id: str, day: str, totals: Totals) -> None:
        try:
            if date.fromisoformat(day).isoformat() != day:
                raise ValueError
        except ValueError as error:
            raise ValueError("day must be a canonical YYYY-MM-DD date") from error
        with self._db:
            self._db.execute(
                "INSERT INTO totals (media_id, day, views, likes, replies) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT (media_id, day) DO UPDATE SET views=excluded.views, "
                "likes=excluded.likes, replies=excluded.replies",
                (media_id, day, totals.views, totals.likes, totals.replies),
            )

    def save_followers(self, account_id: str, followers: int, observed_at: int) -> None:
        day = datetime.fromtimestamp(observed_at, UTC).date().isoformat()
        with self._db:
            self._db.execute(
                "INSERT INTO follower_counts (account_id, day, followers, observed_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT (account_id, day) DO UPDATE SET followers=excluded.followers, "
                "observed_at=excluded.observed_at WHERE excluded.observed_at >= follower_counts.observed_at",
                (account_id, day, followers, observed_at),
            )

    def latest_followers(self, account_id: str) -> FollowerCount | None:
        row = self._db.execute(
            "SELECT followers, observed_at FROM follower_counts WHERE account_id = ? ORDER BY day DESC LIMIT 1",
            (account_id,),
        ).fetchone()
        return FollowerCount(*row) if row else None

    def last_reposted_at(self, account_id: str, kind: RepostKind, code: str) -> int | None:
        row = self._db.execute(
            "SELECT reposted_at FROM reposts WHERE account_id = ? AND kind = ? AND code = ?", (account_id, kind, code)
        ).fetchone()
        return cast(int, row[0]) if row else None

    def reposts(self, account_id: str, kind: RepostKind) -> list[Repost]:
        rows = self._db.execute(
            "SELECT account_id, code, reposted_at FROM reposts WHERE account_id = ? AND kind = ? "
            "ORDER BY reposted_at, rowid",
            (account_id, kind),
        )
        return [Repost(owner, kind, code, reposted_at) for owner, code, reposted_at in rows]

    def save_repost(self, repost: Repost) -> None:
        with self._db:
            self._db.execute(
                "INSERT INTO reposts (account_id, kind, code, reposted_at) "
                "VALUES (:account_id, :kind, :code, :reposted_at) "
                "ON CONFLICT (account_id, kind, code) DO UPDATE SET reposted_at = excluded.reposted_at",
                asdict(repost),
            )

    def stats(self, account_id: str | None = None) -> list[PostStats]:
        rows = self._db.execute(
            f"SELECT {_POST_COLUMNS}, "
            "(SELECT json_array(t.views, t.likes, t.replies) FROM totals t "
            "WHERE t.media_id=p.media_id ORDER BY t.day DESC LIMIT 1), "
            "(SELECT json_group_array(text) FROM (SELECT text FROM replies r "
            "WHERE r.media_id=p.media_id ORDER BY r.rowid)), "
            "(SELECT json_set(i.metrics_json, '$.observed_at', i.observed_at) FROM post_insights i "
            "WHERE i.media_id=p.media_id ORDER BY i.day DESC LIMIT 1) "
            "FROM posts p WHERE ?1 IS NULL OR account_id = ?1 ORDER BY posted_at, rowid",
            (account_id,),
        )
        results: list[PostStats] = []
        for row in rows:
            *post_row, totals_row, replies_json, insights_json = row
            totals = Totals(*json.loads(totals_row)) if totals_row is not None else None
            reply_texts = tuple(json.loads(replies_json)) if replies_json is not None else ()
            insights = PostInsights.model_validate_json(insights_json) if insights_json is not None else None
            results.append(PostStats(self._post(post_row), totals, reply_texts, insights))
        return results

    def daily_counts(self, account_id: str, since: str) -> list[RunDay]:
        """Return engagement gains and the single follower snapshot per UTC day from since (YYYY-MM-DD) on."""
        # A gain is what exceeds the highest earlier value: Instagram can report a counter too low for a while,
        # and its recovery is no new activity. A gain is never below 0, so a loss cannot hide another post's gain.
        # A post from the app can be found long after it was made. Its first reading is then only the starting point.
        rows = self._db.execute(
            "WITH gains AS (SELECT day, "
            "sha256 <> '' OR day = date(posted_at, 'unixepoch') OR COUNT(*) OVER earlier > 0 AS counted, "
            "MAX(COALESCE(views, 0) - COALESCE(MAX(views) OVER earlier, 0), 0) AS views, "
            "MAX(likes - COALESCE(MAX(likes) OVER earlier, 0), 0) AS likes, "
            "MAX(replies - COALESCE(MAX(replies) OVER earlier, 0), 0) AS replies "
            "FROM totals JOIN posts USING (media_id) WHERE account_id = ?1 "
            "WINDOW earlier AS (PARTITION BY media_id ORDER BY day "
            "ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING)), "
            # Limited only here: a peak from before since must still count as an earlier value.
            "readings AS (SELECT day, views * counted AS views, likes * counted AS likes, "
            "replies * counted AS replies, NULL AS followers FROM gains WHERE day >= ?2 "
            "UNION ALL SELECT day, 0, 0, 0, followers FROM follower_counts WHERE account_id = ?1 AND day >= ?2) "
            "SELECT day, SUM(views), SUM(likes), SUM(replies), MAX(followers) FROM readings GROUP BY day ORDER BY day",
            (account_id, since),
        )
        return [RunDay(*row) for row in rows]
