"""SQLite storage of posts, views, reactions and replies."""

import json
import sqlite3
from collections.abc import Iterable
from pathlib import Path
from types import TracebackType

from instagram_publisher.constants import STATUS_LIFETIME_SECONDS
from instagram_publisher.models import Post, PostStats, Reaction, Reply, RunDay, View

_SCHEMA = """
CREATE TABLE IF NOT EXISTS posts (
    message_id TEXT PRIMARY KEY,
    session TEXT NOT NULL,
    file_path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    posted_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS views (
    message_id TEXT NOT NULL REFERENCES posts(message_id),
    viewer TEXT NOT NULL,
    viewed_at INTEGER NOT NULL,
    PRIMARY KEY (message_id, viewer)
);
CREATE TABLE IF NOT EXISTS reactions (
    message_id TEXT NOT NULL REFERENCES posts(message_id),
    sender TEXT NOT NULL,
    emoji TEXT NOT NULL,
    reacted_at INTEGER NOT NULL,
    PRIMARY KEY (message_id, sender)
);
CREATE TABLE IF NOT EXISTS replies (
    message_id TEXT NOT NULL REFERENCES posts(message_id),
    reply_id TEXT NOT NULL,
    sender TEXT NOT NULL,
    text TEXT NOT NULL,
    replied_at INTEGER NOT NULL,
    PRIMARY KEY (message_id, reply_id)
);
"""
_POST_COLUMNS = "message_id, session, file_path, sha256, posted_at"


class StatusStore:
    def __init__(self, path: Path) -> None:
        self._db = sqlite3.connect(path)
        try:
            self._db.execute("PRAGMA foreign_keys = ON")
            self._db.executescript(_SCHEMA)
        except sqlite3.Error:
            self._db.close()
            raise

    def __enter__(self) -> "StatusStore":
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, traceback: TracebackType | None
    ) -> None:
        self._db.close()

    def add_post(self, post: Post) -> None:
        with self._db:
            self._db.execute(
                f"INSERT INTO posts ({_POST_COLUMNS}) VALUES (?, ?, ?, ?, ?)",
                (post.message_id, post.session, post.file_path, post.sha256, post.posted_at),
            )

    def live_posts(self, session: str, now: int) -> list[Post]:
        """Return the posts WhatsApp still shows, oldest first."""
        rows = self._db.execute(
            f"SELECT {_POST_COLUMNS} FROM posts WHERE session = ? AND posted_at > ? ORDER BY posted_at, rowid",
            (session, now - STATUS_LIFETIME_SECONDS),
        )
        return [Post(*row) for row in rows]

    def save_views(self, views: Iterable[View]) -> None:
        with self._db:
            self._db.executemany(
                "INSERT INTO views (message_id, viewer, viewed_at) VALUES (?, ?, ?) "
                "ON CONFLICT DO UPDATE SET viewed_at = excluded.viewed_at",
                [(view.message_id, view.viewer, view.viewed_at) for view in views],
            )

    def _has_post(self, message_id: str) -> bool:
        return self._db.execute("SELECT 1 FROM posts WHERE message_id = ?", (message_id,)).fetchone() is not None

    def save_reaction(self, reaction: Reaction) -> bool:
        """Store, change or remove a reaction; False when the post is not ours."""
        if not self._has_post(reaction.message_id):
            return False
        with self._db:
            if reaction.emoji:
                self._db.execute(
                    "INSERT INTO reactions (message_id, sender, emoji, reacted_at) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT DO UPDATE SET emoji = excluded.emoji, reacted_at = excluded.reacted_at",
                    (reaction.message_id, reaction.sender, reaction.emoji, reaction.reacted_at),
                )
            else:
                self._db.execute(
                    "DELETE FROM reactions WHERE message_id = ? AND sender = ?",
                    (reaction.message_id, reaction.sender),
                )
        return True

    def save_reply(self, reply: Reply) -> bool:
        """Store a reply; False when the post is not ours or the reply is already stored."""
        if not self._has_post(reply.message_id):
            return False
        with self._db:
            cursor = self._db.execute(
                "INSERT INTO replies (message_id, reply_id, sender, text, replied_at) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT DO NOTHING",
                (reply.message_id, reply.reply_id, reply.sender, reply.text, reply.replied_at),
            )
        return cursor.rowcount > 0

    def stats(self, session: str | None = None) -> list[PostStats]:
        """Return the posts of one or all sessions, oldest first, with their views, reactions and replies."""
        rows = self._db.execute(
            f"SELECT {_POST_COLUMNS}, "
            "(SELECT COUNT(*) FROM views v WHERE v.message_id = p.message_id), "
            "(SELECT json_group_array(emoji) FROM reactions r WHERE r.message_id = p.message_id), "
            "(SELECT json_group_array(text) FROM replies a WHERE a.message_id = p.message_id) "
            "FROM posts p WHERE ?1 IS NULL OR session = ?1 ORDER BY posted_at, rowid",
            (session,),
        )
        return [
            PostStats(Post(*post), views, tuple(json.loads(emojis)), tuple(json.loads(replies)))
            for *post, views, emojis, replies in rows
        ]

    def daily_counts(self, session: str, since: int) -> list[RunDay]:
        """Count views, likes and replies per UTC day on which they were given; days without any are missing."""
        rows = self._db.execute(
            "SELECT date(at, 'unixepoch') AS day, SUM(kind = 'view'), SUM(kind = 'like'), SUM(kind = 'reply') FROM ("
            "SELECT message_id, viewed_at AS at, 'view' AS kind FROM views "
            "UNION ALL SELECT message_id, reacted_at, 'like' FROM reactions "
            "UNION ALL SELECT message_id, replied_at, 'reply' FROM replies"
            ") JOIN posts USING (message_id) WHERE session = ? AND at >= ? GROUP BY day ORDER BY day",
            (session, since),
        )
        return [RunDay(*row) for row in rows]
