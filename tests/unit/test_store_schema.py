import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from instagram_publisher.errors import AppError
from instagram_publisher.models import Post, PostKind, PostStats, Repost, RepostKind, Totals
from instagram_publisher.store import PostStore
from tests.helpers import (
    LEGACY_DATABASE,
    LEGACY_POSTS,
    LEGACY_QUERIES,
    LEGACY_REPLIES,
    LEGACY_TOTALS,
    NOW,
    TEST_ACCOUNT,
    make_post,
    open_store,
    query,
    run_sql,
)

SCHEMA_QUERY = "SELECT type, name, tbl_name FROM sqlite_master ORDER BY type, name"
INSIGHT_TABLES = ("post_insights", "post_insight_attempts")
# What the version before the reposts did to an old database, with the posts of both accounts linked.
ACCOUNT_UPGRADE = """
CREATE TABLE accounts (account_id TEXT NOT NULL PRIMARY KEY, username TEXT UNIQUE);
ALTER TABLE posts ADD COLUMN account_id TEXT REFERENCES accounts(account_id);
CREATE INDEX posts_account_id ON posts(account_id);
INSERT INTO accounts VALUES ('7', 'test_user'), ('9', 'other_user');
UPDATE posts SET account_id = CASE account WHEN 'old_name' THEN '7' ELSE '9' END;
"""
WHATSAPP_DATABASE = """
CREATE TABLE posts (
    message_id TEXT PRIMARY KEY,
    session TEXT NOT NULL,
    file_path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    posted_at INTEGER NOT NULL
);
CREATE TABLE replies (
    message_id TEXT NOT NULL REFERENCES posts(message_id),
    reply_id TEXT NOT NULL,
    sender TEXT NOT NULL,
    text TEXT NOT NULL,
    replied_at INTEGER NOT NULL,
    PRIMARY KEY (message_id, reply_id)
);
INSERT INTO posts VALUES ('kept', 'test', 'x', 'h', 1);
"""


def open_and_close(path: Path) -> None:
    with PostStore(path):
        pass


def columns(path: Path, table: str) -> list[tuple[object, ...]]:
    return query(path, f"PRAGMA table_info({table})")


@pytest.fixture
def linked_db(tmp_path: Path) -> Path:
    """A filled database from before reposts were stored, as that version left it after linking its posts."""
    path = tmp_path / "linked.sqlite3"
    run_sql(path, LEGACY_DATABASE + ACCOUNT_UPGRADE)
    return path


@pytest.fixture
def follower_db(linked_db: Path) -> Path:
    """Recreate the last schema before insights, with data in all six tables."""
    with PostStore(linked_db) as store:
        store.save_followers("7", 0, NOW)
        store.save_repost(Repost("7", RepostKind.REPOST, "code", 123))
    for table in INSIGHT_TABLES:
        run_sql(linked_db, f"DROP TABLE IF EXISTS {table};")
    run_sql(linked_db, "ALTER TABLE posts DROP COLUMN title;")
    return linked_db


def test_fresh_and_upgraded_databases_have_the_same_schema(tmp_path: Path, legacy_db: Path, linked_db: Path) -> None:
    fresh = tmp_path / "fresh.sqlite3"
    for path in (fresh, legacy_db, linked_db):
        open_and_close(path)
    for upgraded in (legacy_db, linked_db):
        assert query(fresh, SCHEMA_QUERY) == query(upgraded, SCHEMA_QUERY)
        for table in ("accounts", "posts", "replies", "reposts", "totals", "follower_counts", *INSIGHT_TABLES):
            assert columns(fresh, table) == columns(upgraded, table) != []
    assert ("index", "posts_account_id", "posts") in query(fresh, SCHEMA_QUERY)


def test_upgrade_from_repost_schema_preserves_history(follower_db: Path) -> None:
    run_sql(follower_db, "DROP TABLE follower_counts;")
    with PostStore(follower_db) as store:
        store.save_followers("7", 0, NOW)
        with pytest.raises(sqlite3.IntegrityError):
            store.save_followers("missing", 2, NOW)
    assert query(follower_db, "SELECT * FROM reposts") == [("7", "repost", "code", 123)]
    assert query(follower_db, "SELECT day FROM follower_counts") == [("2027-01-15",)]


def test_upgrade_from_follower_schema_preserves_history(follower_db: Path) -> None:
    queries = (
        *LEGACY_QUERIES,
        "SELECT media_id, account_id FROM posts ORDER BY rowid",
        "SELECT * FROM accounts",
        "SELECT * FROM reposts",
        "SELECT * FROM follower_counts",
    )
    before = [query(follower_db, sql) for sql in queries]
    with PostStore(follower_db) as store:
        assert all(entry.insights is None for entry in store.stats())
        assert store.insights.last_attempt("AAA") is None
    assert [query(follower_db, sql) for sql in queries] == before
    for table in INSIGHT_TABLES:
        assert columns(follower_db, table)
        assert query(follower_db, f"SELECT * FROM {table}") == []
    assert query(follower_db, "PRAGMA foreign_key_check") == []


def test_upgrade_from_insight_schema_adds_empty_titles_and_keeps_all_rows(linked_db: Path) -> None:
    open_and_close(linked_db)
    run_sql(linked_db, "ALTER TABLE posts DROP COLUMN title;")
    run_sql(linked_db, "INSERT INTO post_insights VALUES ('AAA', '2026-01-02', '2026-01-02T00:00:00Z', '{}');")
    queries = (*LEGACY_QUERIES, "SELECT media_id, account_id FROM posts", "SELECT * FROM post_insights")
    before = [query(linked_db, sql) for sql in queries]
    open_and_close(linked_db)
    assert [query(linked_db, sql) for sql in queries] == before
    assert query(linked_db, "SELECT DISTINCT title FROM posts") == [(None,)]


def test_failed_insight_migration_rolls_back_both_tables(follower_db: Path) -> None:
    run_sql(follower_db, "CREATE INDEX post_insight_attempts ON posts(account);")
    before = follower_db.read_bytes()
    with pytest.raises(sqlite3.OperationalError, match="post_insight_attempts"):
        open_and_close(follower_db)
    assert follower_db.read_bytes() == before
    assert columns(follower_db, "post_insights") == []

    run_sql(follower_db, "DROP INDEX post_insight_attempts;")
    open_and_close(follower_db)
    assert all(columns(follower_db, table) for table in INSIGHT_TABLES)


def test_concurrent_opens_upgrade_the_follower_schema(follower_db: Path) -> None:
    with ThreadPoolExecutor(4) as pool:
        assert list(pool.map(open_and_close, [follower_db] * 8)) == [None] * 8
    assert all(columns(follower_db, table) for table in INSIGHT_TABLES)
    assert query(follower_db, "SELECT * FROM reposts") == [("7", "repost", "code", 123)]
    assert query(follower_db, "SELECT followers FROM follower_counts") == [(0,)]


def test_upgrade_keeps_every_row_in_order_without_an_owner(legacy_db: Path) -> None:
    before = [query(legacy_db, sql) for sql in LEGACY_QUERIES]
    with PostStore(legacy_db) as store:
        stats = store.stats()
    assert [query(legacy_db, sql) for sql in LEGACY_QUERIES] == before
    assert query(legacy_db, "SELECT DISTINCT account_id FROM posts") == [(None,)]
    assert query(legacy_db, "SELECT * FROM accounts") == []
    assert query(legacy_db, "PRAGMA foreign_key_check") == []
    assert [entry.post.media_id for entry in stats] == ["EXPIRED", "ZZZ", "AAA", "MMM"]
    assert stats[1] == PostStats(
        Post("ZZZ", "old_name", PostKind.STORY, "D:/media/z.jpg", "hash-z", NOW, None),
        Totals(7, 2, 1),
        ("first words", "\U0001f602"),
    )


def test_adding_the_reposts_keeps_accounts_and_linked_posts(linked_db: Path) -> None:
    queries = (*LEGACY_QUERIES, "SELECT * FROM accounts", "SELECT media_id, account_id FROM posts ORDER BY rowid")
    before = [query(linked_db, sql) for sql in queries]
    with PostStore(linked_db) as store:
        assert [post.media_id for post in store.live_posts("7", NOW)] == ["ZZZ", "AAA"]
    assert [query(linked_db, sql) for sql in queries] == before
    assert query(linked_db, "SELECT * FROM reposts") == []
    assert query(linked_db, "PRAGMA foreign_key_check") == []


def test_linked_posts_are_live_in_their_old_order(legacy_db: Path) -> None:
    with open_store(legacy_db) as store:
        store.history.link("old_name", TEST_ACCOUNT.username)
        assert [post.media_id for post in store.live_posts(TEST_ACCOUNT.account_id, NOW)] == ["ZZZ", "AAA"]


def test_upgraded_database_still_enforces_foreign_keys(legacy_db: Path) -> None:
    with open_store(legacy_db) as store:
        store.add_post(make_post("NEW"))
        with pytest.raises(sqlite3.IntegrityError):
            store.save_totals("missing", "2026-01-01", Totals(1, 2, 3))


@pytest.mark.parametrize("script", ["", LEGACY_DATABASE], ids=["fresh", "upgraded"])
def test_reopening_changes_nothing(tmp_path: Path, script: str) -> None:
    path = tmp_path / "posts.sqlite3"
    run_sql(path, script)
    open_and_close(path)
    # An owner that was assigned after the upgrade must survive as well.
    run_sql(path, "INSERT INTO accounts VALUES ('7', 'new_name'); UPDATE posts SET account_id = '7';")
    before = path.read_bytes()
    for _ in range(2):
        with PostStore(path) as store:
            assert {entry.post.account_id for entry in store.stats()} <= {"7"}
    assert path.read_bytes() == before


@pytest.mark.parametrize(
    "script",
    [
        WHATSAPP_DATABASE,
        LEGACY_POSTS,
        LEGACY_POSTS + LEGACY_REPLIES,
        LEGACY_REPLIES + LEGACY_TOTALS,
        LEGACY_DATABASE + "ALTER TABLE posts ADD COLUMN account_id TEXT;",
        LEGACY_DATABASE + "CREATE TABLE accounts (account_id TEXT PRIMARY KEY, username TEXT UNIQUE);",
        LEGACY_DATABASE + "CREATE TABLE reposts (code TEXT);",
        LEGACY_DATABASE + ACCOUNT_UPGRADE + "CREATE TABLE reposts (code TEXT);",
        LEGACY_DATABASE.replace("posted_at INTEGER", "posted_at TEXT"),
        LEGACY_DATABASE.replace("media_id TEXT NOT NULL REFERENCES posts(media_id)", "media_id TEXT NOT NULL"),
        "CREATE TABLE notes (text TEXT);",
    ],
    ids=[
        "whatsapp",
        "only posts",
        "no totals",
        "no posts",
        "owner without registry",
        "registry without owner",
        "reposts without accounts",
        "other reposts",
        "other type",
        "no foreign keys",
        "unrelated",
    ],
)
def test_unknown_schema_is_rejected_without_changing_the_file(tmp_path: Path, script: str) -> None:
    path = tmp_path / "unknown.sqlite3"
    run_sql(path, script)
    before = path.read_bytes()
    with pytest.raises(AppError, match="new DB_PATH"):
        PostStore(path)
    assert path.read_bytes() == before


def test_failed_upgrade_leaves_the_database_as_it_was(legacy_db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # The name of the new index is taken, so the last step of the upgrade fails after the others succeeded.
    run_sql(legacy_db, "CREATE INDEX posts_account_id ON posts(account);")
    before = legacy_db.read_bytes()
    connections: list[sqlite3.Connection] = []
    connect = sqlite3.connect

    def remember(path: Path) -> sqlite3.Connection:
        connections.append(connect(path))
        return connections[-1]

    with monkeypatch.context() as patched:
        patched.setattr("instagram_publisher.store.sqlite3.connect", remember)
        with pytest.raises(sqlite3.OperationalError, match="posts_account_id"):
            PostStore(legacy_db)
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        connections[0].execute("SELECT 1")
    assert legacy_db.read_bytes() == before

    run_sql(legacy_db, "DROP INDEX posts_account_id;")
    with PostStore(legacy_db) as store:
        assert len(store.stats()) == 4


def test_simultaneous_first_opens_upgrade_once(tmp_path: Path) -> None:
    def count_posts(path: Path) -> int:
        with PostStore(path) as store:
            return len(store.stats())

    # Several databases, because only some rounds would hit a gap between two reads of the schema.
    for number in range(20):
        path = tmp_path / f"{number}.sqlite3"
        run_sql(path, LEGACY_DATABASE)
        with ThreadPoolExecutor(4) as pool:
            assert list(pool.map(count_posts, [path] * 8)) == [4] * 8
