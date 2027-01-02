"""Builders shared by the unit and integration tests."""

import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from aiograpi.types import Account, DirectMessage, DirectThread, Media, Story, UserShort

from instagram_publisher.models import (
    AccountIdentity,
    NewestPosts,
    Post,
    PostKind,
    SavedCollection,
    SavedPost,
    Totals,
)
from instagram_publisher.store import PostStore

NOW = 1_800_000_000
TEST_USER_ID = 7
OTHER_USER_ID = 9
TEST_ACCOUNT = AccountIdentity(str(TEST_USER_ID), "test_user")
OTHER_ACCOUNT = AccountIdentity(str(OTHER_USER_ID), "other_user")
REEL = "https://www.instagram.com/reel/DhHpkwuNMXD/"

# Saved collections and their posts, as CollectionClient returns them.
RECIPES = SavedCollection("10", "Recipes")
TRAVEL = SavedCollection("20", "Travel")
PHOTO_URL = "https://example.test/photo.jpg"
VIDEO_URL = "https://example.test/video.mp4"
PHOTO = SavedPost("DabcdefghiJ", "jamesclear", "Crème brûlée", (PHOTO_URL,))
ALBUM = SavedPost("B-fKL9q_eab", "some.user", "Album caption", (PHOTO_URL, VIDEO_URL))
VIDEO = SavedPost("Dsecond1234", "some.user", "", (VIDEO_URL,))

# The tables of a database from before posts had an account number, as that version created them.
LEGACY_POSTS = """
CREATE TABLE posts (
    media_id TEXT PRIMARY KEY,
    account TEXT NOT NULL,
    kind TEXT NOT NULL,
    file_path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    posted_at INTEGER NOT NULL
);
"""
LEGACY_REPLIES = """
CREATE TABLE replies (
    media_id TEXT NOT NULL REFERENCES posts(media_id),
    reply_id TEXT NOT NULL,
    text TEXT NOT NULL,
    PRIMARY KEY (media_id, reply_id)
);
"""
LEGACY_TOTALS = """
CREATE TABLE totals (
    media_id TEXT NOT NULL REFERENCES posts(media_id),
    day TEXT NOT NULL,
    views INTEGER,
    likes INTEGER NOT NULL,
    replies INTEGER NOT NULL,
    PRIMARY KEY (media_id, day)
);
"""
# Two accounts, posts of the same second that are not in alphabetical order, and long expired media.
LEGACY_ROWS = f"""
INSERT INTO posts VALUES
    ('ZZZ', 'old_name', 'story', 'D:/media/z.jpg', 'hash-z', {NOW}),
    ('AAA', 'old_name', 'post', 'D:/media/a.jpg', 'hash-a', {NOW}),
    ('MMM', 'Other_User', 'post', 'D:/media/m.mp4', 'hash-m', {NOW}),
    ('EXPIRED', 'old_name', 'story', 'D:/media/e.jpg', 'hash-e', 1000);
INSERT INTO replies VALUES ('ZZZ', 'R2', 'first words'), ('ZZZ', 'R1', '\U0001f602'), ('MMM', 'R1', 'other');
INSERT INTO totals VALUES
    ('ZZZ', '2026-01-02', 7, 2, 1), ('ZZZ', '2026-01-01', 5, 1, 0),
    ('AAA', '2026-01-02', NULL, 3, 0), ('EXPIRED', '2025-01-01', 100, 9, 4), ('MMM', '2026-01-01', 1, 1, 1);
"""
LEGACY_DATABASE = LEGACY_POSTS + LEGACY_REPLIES + LEGACY_TOTALS + LEGACY_ROWS
# Everything such a database holds; nothing may ever change it.
LEGACY_QUERIES = (
    "SELECT rowid, media_id, account, kind, file_path, sha256, posted_at FROM posts ORDER BY rowid",
    "SELECT rowid, * FROM replies ORDER BY rowid",
    "SELECT rowid, * FROM totals ORDER BY rowid",
)

# Turns stored posts into those of a database from before posts had an account number.
UNLINK_POSTS = "UPDATE posts SET account_id = NULL;"


def run_sql(path: Path, script: str) -> None:
    """Change a database file without PostStore."""
    with closing(sqlite3.connect(path)) as connection:
        connection.executescript(script)


def query(path: Path, sql: str) -> list[tuple[object, ...]]:
    with closing(sqlite3.connect(path)) as connection:
        return connection.execute(sql).fetchall()


def open_store(path: Path) -> PostStore:
    """Open a store that knows both test accounts, so that it accepts their posts."""
    store = PostStore(path)
    for account in (TEST_ACCOUNT, OTHER_ACCOUNT):
        store.history.register(account)
    return store


def make_post(
    media_id: str = "AAA",
    account: AccountIdentity = TEST_ACCOUNT,
    kind: PostKind = PostKind.STORY,
    file_path: str = "01.jpg",
    sha256: str = "hash",
    posted_at: int = NOW,
) -> Post:
    return Post(media_id, account.username, kind, file_path, sha256, posted_at, account.account_id)


def make_app_post(
    media_id: str = "APP",
    account: AccountIdentity = TEST_ACCOUNT,
    kind: PostKind = PostKind.POST,
    posted_at: int = NOW,
    title: str = "Sunset at the beach [DhHpkwuNMXD]",
) -> Post:
    """A row of a post that was made in the Instagram app."""
    link = "https://www.instagram.com/p/DhHpkwuNMXD/"
    return Post(media_id, account.username, kind, link, "", posted_at, account.account_id, title)


def newest(totals: dict[str, Totals], *own: Post) -> NewestPosts:
    return NewestPosts(totals, list(own))


def add_media(store: PostStore, media_id: str, kind: PostKind = PostKind.STORY, age: int = 0) -> None:
    store.add_post(make_post(media_id, kind=kind, file_path=f"{media_id}.jpg", posted_at=NOW - age))


def saved_totals(store: PostStore) -> dict[str, Totals | None]:
    return {entry.post.media_id: entry.totals for entry in store.stats()}


def make_files(folder: Path, *names: str) -> None:
    for name in names:
        (folder / name).write_bytes(name.encode())


def make_account(username: str, account_id: int | str = TEST_USER_ID) -> Account:
    return Account(
        pk=str(account_id),
        username=username,
        full_name="",
        is_private=False,
        profile_pic_url="https://example.invalid/a.jpg",
        is_verified=False,
        is_business=False,
    )


def make_media(**fields: object) -> Media:
    """A post of somebody else, as a lookup finds it."""
    author = UserShort(pk="55", username="jamesclear")
    return Media.model_construct(**({"pk": "123", "id": "123_55", "user": author} | fields))


def own_media(pk: str, media_type: int, caption: str = "", taken_at: int = NOW, **fields: object) -> Media:
    """A feed post that the test account made in the Instagram app."""
    user = UserShort(pk=str(TEST_USER_ID), username="test_user")
    values = {
        "code": "DhHpkwuNMXD",
        "user": user,
        "taken_at": datetime.fromtimestamp(taken_at, UTC),
        "caption_text": caption,
        "like_count": 5,
        "comment_count": 4,
    } | fields
    return Media.model_construct(pk=pk, media_type=media_type, **values)


def own_story(pk: str, media_type: int, taken_at: int = NOW, **fields: object) -> Story:
    user = UserShort(pk=str(TEST_USER_ID), username="test_user")
    values = {"code": "DhStory1234", "user": user, "taken_at": datetime.fromtimestamp(taken_at, UTC)} | fields
    return Story.model_construct(pk=pk, media_type=media_type, **values)


def make_thread(*messages: dict[str, object]) -> DirectThread:
    defaults = {"timestamp": datetime.now(UTC), "user_id": "private sender", "item_type": "reel_share"}
    return DirectThread.model_construct(messages=[DirectMessage(**(defaults | message)) for message in messages])


def story_reply(**fields: object) -> dict[str, object]:
    return {"type": "reply", "text": "private words", "media": {"pk": 123}} | fields


def write_download(url: str, name: str, folder: Path) -> Path:
    path = folder / f"{name}{Path(url).suffix}"
    path.write_text(url, encoding="utf-8")
    return path
