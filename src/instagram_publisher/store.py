"""SQLite storage for Instagram posts, story replies, and daily totals."""

import json
import sqlite3
from datetime import date
from pathlib import Path
from types import TracebackType
from typing import cast

from instagram_publisher.errors import AppError
from instagram_publisher.models import Post, PostKind, PostStats, Reply, RunDay, Totals

_SCHEMA = """
CREATE TABLE IF NOT EXISTS posts (
    media_id TEXT PRIMARY KEY,
    account TEXT NOT NULL,
    kind TEXT NOT NULL,
    file_path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    posted_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS replies (
    media_id TEXT NOT NULL REFERENCES posts(media_id),
    reply_id TEXT NOT NULL,
    text TEXT NOT NULL,
    PRIMARY KEY (media_id, reply_id)
);
CREATE TABLE IF NOT EXISTS totals (
    media_id TEXT NOT NULL REFERENCES posts(media_id),
    day TEXT NOT NULL,
    views INTEGER,
    likes INTEGER NOT NULL,
    replies INTEGER NOT NULL,
    PRIMARY KEY (media_id, day)
);
"""
_POST_COLUMN_NAMES = ("media_id", "account", "kind", "file_path", "sha256", "posted_at")
_POST_COLUMNS = ", ".join(_POST_COLUMN_NAMES)


class PostStore:
    def __init__(self, path: Path) -> None:
        self._db = sqlite3.connect(path)
        try:
            self._db.execute("PRAGMA foreign_keys = ON")
            columns = self._db.execute("PRAGMA table_info(posts)").fetchall()
            if columns and tuple(row[1] for row in columns) != _POST_COLUMN_NAMES:
                raise AppError("The database has an unknown schema; select a new DB_PATH.")
            self._db.executescript(_SCHEMA)
        except (sqlite3.Error, AppError):
            self._db.close()
            raise

    def __enter__(self) -> "PostStore":
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, traceback: TracebackType | None
    ) -> None:
        self._db.close()

    def add_post(self, post: Post) -> None:
        with self._db:
            self._db.execute(
                f"INSERT INTO posts ({_POST_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?)",
                (post.media_id, post.account, post.kind.value, post.file_path, post.sha256, post.posted_at),
            )

    @staticmethod
    def _post(row: tuple[object, ...]) -> Post:
        media_id, account, kind, file_path, sha256, posted_at = row
        return Post(
            cast(str, media_id),
            cast(str, account),
            PostKind(cast(str, kind)),
            cast(str, file_path),
            cast(str, sha256),
            cast(int, posted_at),
        )

    def live_posts(self, account: str, now: int) -> list[Post]:
        rows = self._db.execute(
            f"SELECT {_POST_COLUMNS} FROM posts WHERE account = ? ORDER BY posted_at, rowid", (account,)
        )
        return [post for row in rows if (post := self._post(row)).posted_at > now - post.kind.lifetime_seconds]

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

    def stats(self, account: str | None = None) -> list[PostStats]:
        rows = self._db.execute(
            f"SELECT {_POST_COLUMNS}, "
            "(SELECT json_array(t.views, t.likes, t.replies) FROM totals t "
            "WHERE t.media_id=p.media_id ORDER BY t.day DESC LIMIT 1), "
            "(SELECT json_group_array(text) FROM (SELECT text FROM replies r "
            "WHERE r.media_id=p.media_id ORDER BY r.rowid)) "
            "FROM posts p WHERE ? IS NULL OR account = ? ORDER BY posted_at, rowid",
            (account, account),
        )
        results: list[PostStats] = []
        for row in rows:
            post = self._post(row[:6])
            totals_row, replies_json = row[6:]
            totals = Totals(*json.loads(totals_row)) if totals_row is not None else None
            reply_texts = tuple(json.loads(replies_json)) if replies_json is not None else ()
            results.append(PostStats(post, totals, reply_texts))
        return results

    def daily_counts(self, account: str, since: str) -> list[RunDay]:
        """Sum the gains of all posts per UTC day from since (YYYY-MM-DD) on; days without a sync are missing."""
        # A gain is what exceeds the highest earlier value: Instagram can report a counter too low for a while,
        # and its recovery is no new activity. A gain is never below 0, so a loss cannot hide another post's gain.
        rows = self._db.execute(
            "WITH gains AS (SELECT day, "
            "MAX(COALESCE(views, 0) - COALESCE(MAX(views) OVER earlier, 0), 0) AS views, "
            "MAX(likes - COALESCE(MAX(likes) OVER earlier, 0), 0) AS likes, "
            "MAX(replies - COALESCE(MAX(replies) OVER earlier, 0), 0) AS replies "
            "FROM totals JOIN posts USING (media_id) WHERE account = ? "
            "WINDOW earlier AS (PARTITION BY media_id ORDER BY day "
            "ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING)) "
            # Limited only here: a peak from before since must still count as an earlier value.
            "SELECT day, SUM(views), SUM(likes), SUM(replies) FROM gains WHERE day >= ? GROUP BY day ORDER BY day",
            (account, since),
        )
        return [RunDay(*row) for row in rows]
