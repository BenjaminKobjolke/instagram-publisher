"""Creates the database tables and upgrades databases from earlier versions."""

import sqlite3
from contextlib import closing

from instagram_publisher.errors import AppError

# The tables of the first version. Never change any of the statements: they are how an old database is recognized.
_LEGACY_STATEMENTS = (
    """
    CREATE TABLE posts (
        media_id TEXT PRIMARY KEY,
        account TEXT NOT NULL,
        kind TEXT NOT NULL,
        file_path TEXT NOT NULL,
        sha256 TEXT NOT NULL,
        posted_at INTEGER NOT NULL
    )
    """,
    """
    CREATE TABLE replies (
        media_id TEXT NOT NULL REFERENCES posts(media_id),
        reply_id TEXT NOT NULL,
        text TEXT NOT NULL,
        PRIMARY KEY (media_id, reply_id)
    )
    """,
    """
    CREATE TABLE totals (
        media_id TEXT NOT NULL REFERENCES posts(media_id),
        day TEXT NOT NULL,
        views INTEGER,
        likes INTEGER NOT NULL,
        replies INTEGER NOT NULL,
        PRIMARY KEY (media_id, day)
    )
    """,
)
# accounts.username is NULL once the name belongs to another account.
# posts.account_id is NULL while nobody has confirmed whose post it is; posts.account keeps the name of that time.
_UPGRADE_STATEMENTS = (
    "CREATE TABLE accounts (account_id TEXT NOT NULL PRIMARY KEY, username TEXT UNIQUE)",
    "ALTER TABLE posts ADD COLUMN account_id TEXT REFERENCES accounts(account_id)",
    "CREATE INDEX posts_account_id ON posts(account_id)",
)
_REPOST_STATEMENTS = (
    """
    CREATE TABLE reposts (
        account_id TEXT NOT NULL REFERENCES accounts(account_id),
        kind TEXT NOT NULL,
        code TEXT NOT NULL,
        reposted_at INTEGER NOT NULL,
        PRIMARY KEY (account_id, kind, code)
    )
    """,
)
_ACCOUNT_STATEMENTS = _LEGACY_STATEMENTS + _UPGRADE_STATEMENTS
_WITH_REPOSTS = _ACCOUNT_STATEMENTS + _REPOST_STATEMENTS
_WITH_FOLLOWERS = _WITH_REPOSTS + (
    """
    CREATE TABLE follower_counts (
        account_id TEXT NOT NULL REFERENCES accounts(account_id),
        day TEXT NOT NULL,
        followers INTEGER NOT NULL CHECK (followers >= 0),
        observed_at INTEGER NOT NULL,
        PRIMARY KEY (account_id, day)
    )
    """,
)
_WITH_INSIGHTS = _WITH_FOLLOWERS + (
    """
    CREATE TABLE post_insights (
        media_id TEXT NOT NULL REFERENCES posts(media_id),
        day TEXT NOT NULL,
        observed_at TEXT NOT NULL,
        metrics_json TEXT NOT NULL,
        PRIMARY KEY (media_id, day)
    )
    """,
    """
    CREATE TABLE post_insight_attempts (
        media_id TEXT NOT NULL PRIMARY KEY REFERENCES posts(media_id),
        attempted_at INTEGER NOT NULL
    )
    """,
)
# posts.title is NULL for published files.
_ALL_STATEMENTS = _WITH_INSIGHTS + ("ALTER TABLE posts ADD COLUMN title TEXT",)

_Tables = dict[str, tuple[list[tuple[object, ...]], list[tuple[object, ...]]]]


def prepare_schema(db: sqlite3.Connection) -> None:
    """Create or upgrade the tables, all or nothing; a database of another kind is an error and stays unchanged."""
    with db:
        # One transaction for all reads: otherwise an upgrade by another process could be seen half done.
        db.execute("BEGIN")
        if not _missing_statements(db):
            return
    with db:
        # Python opens no transaction for CREATE and ALTER by itself.
        db.execute("BEGIN IMMEDIATE")
        # Read again under the lock: another process may have done the upgrade in the meantime.
        for statement in _missing_statements(db):
            db.execute(statement)


def _missing_statements(db: sqlite3.Connection) -> tuple[str, ...]:
    tables = _tables(db)
    # The current version first, then the earlier ones, down to an empty database.
    stages = (_WITH_INSIGHTS, _WITH_FOLLOWERS, _WITH_REPOSTS, _ACCOUNT_STATEMENTS, _LEGACY_STATEMENTS, ())
    for done in (_ALL_STATEMENTS, *stages):
        if tables == _tables_after(done):
            return _ALL_STATEMENTS[len(done) :]
    raise AppError("The database has an unknown schema; select a new DB_PATH.")


def _tables_after(statements: tuple[str, ...]) -> _Tables:
    with closing(sqlite3.connect(":memory:")) as db:
        for statement in statements:
            db.execute(statement)
        return _tables(db)


def _tables(db: sqlite3.Connection) -> _Tables:
    """The columns and foreign keys of every table."""
    names = db.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite!_%' ESCAPE '!'")
    return {
        name: (
            db.execute("SELECT * FROM pragma_table_info(?)", (name,)).fetchall(),
            db.execute("SELECT * FROM pragma_foreign_key_list(?)", (name,)).fetchall(),
        )
        for (name,) in names.fetchall()
    }
