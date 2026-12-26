import sqlite3
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from publisher_library import format_local_time

from instagram_publisher.constants import STORY_LIFETIME_SECONDS
from instagram_publisher.errors import InstagramError, PublishError
from instagram_publisher.models import AccountIdentity, Repost, RepostKind
from instagram_publisher.reposter import Reposter, downloaded_code, post_code
from instagram_publisher.settings import Settings
from instagram_publisher.store import PostStore
from tests.helpers import NOW, OTHER_ACCOUNT, TEST_ACCOUNT, make_files

CODE = "DhHpkwuNMXD"
EARLIER = NOW - 2 * STORY_LIFETIME_SECONDS


@pytest.fixture
def reposter(client: MagicMock, store: PostStore, settings: Settings, clock: MagicMock) -> Reposter:
    client.repost.return_value = "jamesclear"
    return Reposter(client, store, settings)


def remember(store: PostStore, kind: RepostKind, account: AccountIdentity = TEST_ACCOUNT) -> None:
    store.save_repost(Repost(account.account_id, kind, CODE, EARLIER))


@pytest.mark.parametrize(
    "url",
    [
        f"https://www.instagram.com/reel/{CODE}/",
        f"https://www.instagram.com/reels/{CODE}/",
        f"https://www.instagram.com/p/{CODE}",
        f"https://www.instagram.com/tv/{CODE}/",
        f"http://instagram.com/james.clear_1/reel/{CODE}/",
        f"HTTPS://M.Instagram.COM/p/{CODE}/",
        f"https://www.instagram.com/reel/{CODE}/?igsh=abc&utm_source=x#comments",
        f"https://www.instagram.com/p/{CODE}fS3I2PpqsNkxElV9DXj61vzo5xs0/",
    ],
)
def test_post_code_reads_the_links_of_posts(url: str) -> None:
    assert post_code(url) == CODE


@pytest.mark.parametrize(
    "url",
    [
        "",
        CODE,
        f"www.instagram.com/p/{CODE}/",
        f"ftp://www.instagram.com/p/{CODE}/",
        "https://www.instagram.com/jamesclear/",
        "https://www.instagram.com/stories/jamesclear/3141592653589793238/",
        "https://www.instagram.com/p/",
        f"https://www.instagram.com/p/{CODE}/liked_by/",
        f"https://www.instagram.com/p/{CODE}%20x/",
        f"https://www.instagram.com/p/{CODE}!/",
        f"https://instagram.com.example.org/p/{CODE}/",
        f"https://example.org/p/{CODE}/?u=instagram.com",
        f"https://[instagram.com/p/{CODE}/",
    ],
)
def test_post_code_rejects_other_links(url: str) -> None:
    with pytest.raises(PublishError) as error:
        post_code(url)
    assert str(error.value) == f"Not a link to an Instagram post or Reel, and not a file: {url}"


@pytest.mark.parametrize("path", ["share/reel/BAxyz123", "share/p/BAxyz123/", "share/BAxyz123/"])
def test_post_code_explains_share_links(path: str) -> None:
    with pytest.raises(PublishError, match="Share links are not supported. Open the link in a browser"):
        post_code(f"https://www.instagram.com/{path}")


@pytest.mark.parametrize(
    ("name", "code"),
    [
        (f"Video by jamesclearatomichabits-[{CODE}].mp4", CODE),
        (f"Video by jamesclearatomichabits [{CODE}].mp4", CODE),
        ("Part [abcdefghijk] of 2 [B-fKL9q_eab].jpg", "B-fKL9q_eab"),
    ],
)
def test_post_code_reads_the_names_of_downloaded_files(name: str, code: str, images: Path) -> None:
    make_files(images, name)
    assert post_code(str(images / name)) == code


@pytest.mark.parametrize(
    "name",
    [
        "beach.mp4",
        f"{CODE}.mp4",
        "clip [1080p].mp4",
        "story [3141592653589793238].mp4",
        f"clip [{CODE}] cut.mp4",
        "clip [DhHpkwuNMX!].mp4",
    ],
)
def test_post_code_rejects_files_without_the_id_of_a_post(name: str, images: Path) -> None:
    make_files(images, name)
    with pytest.raises(PublishError) as error:
        post_code(str(images / name))
    assert str(error.value) == f"The file name does not end with the ID of an Instagram post in brackets: {name}"


def test_post_code_needs_an_existing_file(images: Path) -> None:
    folder = images / f"clip [{CODE}]"
    folder.mkdir()
    for path in (folder, images / f"missing [{CODE}].mp4"):
        with pytest.raises(PublishError, match="and not a file"):
            post_code(str(path))


def test_downloaded_code_returns_none_without_a_code_in_the_name() -> None:
    assert downloaded_code(Path("clip [1080p].mp4")) is None


def test_preview_works_offline_and_without_any_post(reposter: Reposter, client: MagicMock, store: PostStore) -> None:
    assert reposter.preview(CODE, RepostKind.REPOST) is None
    remember(store, RepostKind.REPOST)
    assert reposter.preview(CODE, RepostKind.REPOST) == EARLIER
    assert reposter.preview(CODE, RepostKind.STORY) is None
    client.login.assert_not_called()
    client.repost.assert_not_called()


def test_preview_of_an_unknown_account_finds_nothing(client: MagicMock, store: PostStore, settings: Settings) -> None:
    remember(store, RepostKind.REPOST)
    assert Reposter(client, store, replace(settings, username="new_name")).preview(CODE, RepostKind.REPOST) is None


@pytest.mark.parametrize("kind", list(RepostKind))
def test_repost_returns_the_author_and_remembers_the_time(
    kind: RepostKind, reposter: Reposter, client: MagicMock, store: PostStore
) -> None:
    assert reposter.repost(CODE, kind, again=False) == "jamesclear"
    client.login.assert_called_once_with()
    client.repost.assert_called_once_with(CODE, kind)
    assert store.last_reposted_at(TEST_ACCOUNT.account_id, kind, CODE) == NOW


@pytest.mark.parametrize(("kind", "verb"), [(RepostKind.REPOST, "reposted"), (RepostKind.STORY, "shared to story")])
def test_repeated_repost_stops_before_it_contacts_the_post(
    kind: RepostKind, verb: str, reposter: Reposter, client: MagicMock, store: PostStore
) -> None:
    remember(store, kind)
    with pytest.raises(PublishError) as error:
        reposter.repost(CODE, kind, again=False)
    when = format_local_time(EARLIER)
    assert str(error.value) == f"{CODE} was already {verb} on {when}. Add --again to do it anyway"
    client.repost.assert_not_called()

    assert reposter.repost(CODE, kind, again=True) == "jamesclear"
    assert store.last_reposted_at(TEST_ACCOUNT.account_id, kind, CODE) == NOW


def test_other_kinds_and_accounts_do_not_stop_a_repost(reposter: Reposter, client: MagicMock, store: PostStore) -> None:
    remember(store, RepostKind.STORY)
    remember(store, RepostKind.REPOST, OTHER_ACCOUNT)
    reposter.repost(CODE, RepostKind.REPOST, again=False)
    client.repost.assert_called_once()


def test_failed_repost_keeps_the_earlier_time(reposter: Reposter, client: MagicMock, store: PostStore) -> None:
    remember(store, RepostKind.REPOST)
    client.repost.side_effect = InstagramError("no answer")
    with pytest.raises(InstagramError, match="no answer"):
        reposter.repost(CODE, RepostKind.REPOST, again=True)
    assert store.last_reposted_at(TEST_ACCOUNT.account_id, RepostKind.REPOST, CODE) == EARLIER


def test_repost_that_cannot_be_saved_is_reported_as_shared(
    reposter: Reposter, client: MagicMock, store: PostStore
) -> None:
    with (
        patch.object(store, "save_repost", autospec=True, side_effect=sqlite3.OperationalError("database is locked")),
        pytest.raises(PublishError, match="was reposted, but .*database is locked.* shares it a second time"),
    ):
        reposter.repost(CODE, RepostKind.REPOST, again=False)
    client.repost.assert_called_once()
