import sqlite3
from collections.abc import Iterator
from pathlib import Path

import pytest

from instagram_publisher.account_history import AccountHistory
from instagram_publisher.errors import AppError
from instagram_publisher.models import AccountIdentity, FollowerCount, HistoryLink, NameGroup, Repost, RepostKind
from instagram_publisher.store import PostStore
from tests.helpers import LEGACY_QUERIES, NOW, TEST_ACCOUNT, query, run_sql

OWNERS = "SELECT media_id, account_id FROM posts ORDER BY rowid"
ACCOUNTS = "SELECT account_id, username FROM accounts ORDER BY account_id"
NO_OWNERS = [("ZZZ", None), ("AAA", None), ("MMM", None), ("EXPIRED", None)]
SEVEN = AccountIdentity("7", "new_name")


@pytest.fixture
def history(legacy_db: Path) -> Iterator[AccountHistory]:
    """The history of legacy_db, whose posts are stored under old_name, OLD_NAME and Other_User."""
    run_sql(legacy_db, "UPDATE posts SET account = ' OLD_NAME ' WHERE media_id = 'EXPIRED';")
    with PostStore(legacy_db) as store:
        yield store.history


def test_registered_name_is_found_in_any_spelling(history: AccountHistory) -> None:
    history.register(AccountIdentity("7", " New_Name "))
    assert history.find("NEW_NAME ") == history.find("new_name") == SEVEN
    assert history.find("old_name") is None


def test_later_names_replace_earlier_ones_and_keep_the_posts(history: AccountHistory, legacy_db: Path) -> None:
    history.register(SEVEN)
    history.link("old_name", "new_name")
    owners = query(legacy_db, OWNERS)
    for name in ("second", "third", "third"):
        history.register(AccountIdentity("7", name))
    assert history.find("third") == AccountIdentity("7", "third")
    assert history.find("new_name") is history.find("second") is None
    assert query(legacy_db, OWNERS) == owners


def test_reused_name_leads_to_the_newer_account_without_moving_posts(history: AccountHistory, legacy_db: Path) -> None:
    history.register(SEVEN)
    history.link("old_name", "new_name")
    owners = query(legacy_db, OWNERS)
    history.register(AccountIdentity("9", "NEW_NAME"))
    assert history.find("new_name") == AccountIdentity("9", "new_name")
    assert query(legacy_db, ACCOUNTS) == [("7", None), ("9", "new_name")]
    assert query(legacy_db, OWNERS) == owners


def test_failed_registration_keeps_the_previous_names(history: AccountHistory, legacy_db: Path) -> None:
    history.register(SEVEN)
    run_sql(legacy_db, "CREATE TRIGGER fail BEFORE INSERT ON accounts BEGIN SELECT RAISE(ABORT, 'broken'); END;")
    with pytest.raises(sqlite3.IntegrityError, match="broken"):
        history.register(AccountIdentity("9", "new_name"))
    assert query(legacy_db, ACCOUNTS) == [("7", "new_name")]


def test_unlinked_lists_each_stored_name(history: AccountHistory) -> None:
    others = [NameGroup("Other_User", None, 1)]
    assert history.unlinked() == [NameGroup("old_name", None, 2), *others, NameGroup(" OLD_NAME ", None, 1)]
    history.register(SEVEN)
    history.link("old_name", "new_name")
    assert history.unlinked() == others


def test_preview_changes_nothing(history: AccountHistory, legacy_db: Path) -> None:
    history.register(SEVEN)
    before = legacy_db.read_bytes()
    assert history.preview_link("Old_Name", " New_Name") == HistoryLink(SEVEN, ("old_name", " OLD_NAME "), 3)
    assert legacy_db.read_bytes() == before


def test_link_sets_only_the_owner_of_all_spellings(history: AccountHistory, legacy_db: Path) -> None:
    before = [query(legacy_db, sql) for sql in LEGACY_QUERIES]
    history.register(SEVEN)
    assert history.link(" Old_Name", "new_name") == HistoryLink(SEVEN, ("old_name", " OLD_NAME "), 3)
    assert query(legacy_db, OWNERS) == [("ZZZ", "7"), ("AAA", "7"), ("MMM", None), ("EXPIRED", "7")]
    assert [query(legacy_db, sql) for sql in LEGACY_QUERIES] == before


def test_repeated_link_changes_nothing_even_after_a_rename(history: AccountHistory, legacy_db: Path) -> None:
    history.register(SEVEN)
    history.link("old_name", "new_name")
    owners = query(legacy_db, OWNERS)
    history.register(AccountIdentity("7", "third"))
    link = history.link("old_name", "third")
    assert (link.target.account_id, link.posts) == ("7", 0)
    assert query(legacy_db, OWNERS) == owners


@pytest.mark.parametrize(
    ("source", "target", "message"),
    [
        ("old_name", "unknown", "'unknown'.*start.bat login"),
        ("missing", "new_name", "No posts are stored under 'missing'.*'old_name', 'Other_User', ' OLD_NAME '"),
        ("old%", "new_name", "No posts are stored under 'old%'"),
    ],
)
def test_unknown_names_are_refused(
    source: str, target: str, message: str, history: AccountHistory, legacy_db: Path
) -> None:
    history.register(SEVEN)
    for action in (history.preview_link, history.link):
        with pytest.raises(AppError, match=message):
            action(source, target)
    assert query(legacy_db, OWNERS) == NO_OWNERS


def test_posts_of_another_account_refuse_the_whole_group(history: AccountHistory, legacy_db: Path) -> None:
    history.register(SEVEN)
    assert history.preview_link("old_name", "new_name").posts == 3
    # Another process links one of the posts between the preview and the link.
    run_sql(
        legacy_db,
        "INSERT INTO accounts VALUES ('9', 'other'); UPDATE posts SET account_id = '9' WHERE media_id = 'EXPIRED';",
    )
    owners = query(legacy_db, OWNERS)
    for action in (history.link, history.preview_link):
        with pytest.raises(AppError, match="' OLD_NAME ' already belong to account 9"):
            action("old_name", "new_name")
    assert query(legacy_db, OWNERS) == owners


def test_failed_link_is_rolled_back(history: AccountHistory, legacy_db: Path) -> None:
    history.register(SEVEN)
    # The second stored name fails after the first one was linked.
    run_sql(
        legacy_db,
        "CREATE TRIGGER fail BEFORE UPDATE ON posts WHEN OLD.media_id = 'EXPIRED' "
        "BEGIN SELECT RAISE(ABORT, 'broken'); END;",
    )
    with pytest.raises(sqlite3.IntegrityError, match="broken"):
        history.link("old_name", "new_name")
    assert query(legacy_db, OWNERS) == NO_OWNERS


def test_unlinked_posts_block_until_every_name_is_linked(history: AccountHistory) -> None:
    history.register(SEVEN)
    history.register(AccountIdentity("9", "other_user"))
    names = "'old_name', 'Other_User', ' OLD_NAME '.*start.bat login.*start.bat link-history --from"
    with pytest.raises(AppError, match=names):
        history.require_linked()
    with pytest.raises(AppError, match=names):
        history.resolve("new_name")
    history.link("old_name", "new_name")
    with pytest.raises(AppError, match=": 'Other_User'\\."):
        history.require_linked()
    history.link("other_user", "other_user")
    history.require_linked()
    assert history.resolve(" New_Name") == SEVEN
    with pytest.raises(AppError, match="'old_name' has not been confirmed yet.*start.bat login"):
        history.resolve("old_name")


def test_empty_database_needs_no_confirmed_account(store: PostStore) -> None:
    store.history.require_linked()
    assert store.history.resolve("unknown") is None


def test_follower_only_history_survives_rename(store: PostStore) -> None:
    store.save_followers(TEST_ACCOUNT.account_id, 10, NOW)
    store.history.register(SEVEN)
    assert store.history.resolve("new_name") == SEVEN
    assert store.latest_followers(SEVEN.account_id) == FollowerCount(10, NOW)
    with pytest.raises(AppError, match="has not been confirmed"):
        store.history.resolve(TEST_ACCOUNT.username)


def test_database_with_only_a_repost_needs_a_confirmed_account(store: PostStore) -> None:
    store.save_repost(Repost(TEST_ACCOUNT.account_id, RepostKind.REPOST, "CODE", NOW))
    assert store.history.resolve("test_user") == TEST_ACCOUNT
    with pytest.raises(AppError, match="'unknown' has not been confirmed yet"):
        store.history.resolve("unknown")
