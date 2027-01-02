"""Rows for what the account posted in the Instagram app."""

from collections.abc import Callable
from unittest.mock import MagicMock

import pytest
from aiograpi.types import Media, Story, UserShort

from instagram_publisher.errors import InstagramError
from instagram_publisher.instagram_client import InstagramClient
from instagram_publisher.models import Post, PostKind, Totals
from tests.helpers import NOW, OTHER_USER_ID, TEST_ACCOUNT, TEST_USER_ID, make_media, own_media, own_story

LINK = "https://www.instagram.com/p/DhHpkwuNMXD/"


@pytest.fixture
def client(real_client: InstagramClient, api: MagicMock) -> InstagramClient:
    real_client.login()
    api.user_stories_v1.return_value = []
    api.user_medias_paginated_v1.return_value = ([], "")
    return real_client


def test_a_post_from_the_app_becomes_a_complete_row(client: InstagramClient, api: MagicMock) -> None:
    api.user_medias_paginated_v1.return_value = ([own_media("1", 1, "Sunset at the beach")], "")
    (post,) = client.newest_posts().own
    title = "Sunset at the beach [DhHpkwuNMXD]"
    assert post == Post("1", "test_user", PostKind.POST, LINK, "", NOW, TEST_ACCOUNT.account_id, title)
    assert post.from_app
    assert post.file_name == title


@pytest.mark.parametrize(
    ("media", "title"),
    [
        (own_media("1", 2, "a\n\n b\tc"), "a b c [DhHpkwuNMXD]"),
        (own_media("1", 2, "x" * 41), f"{'x' * 40} [DhHpkwuNMXD]"),
        (own_media("1", 2, f"{'x' * 39} yz"), f"{'x' * 39} [DhHpkwuNMXD]"),
        (own_media("1", 1, "24/7 and/or"), "24/7 and/or [DhHpkwuNMXD]"),
        (own_media("1", 1), "App post (photo) [DhHpkwuNMXD]"),
        (own_media("1", 2, " \n "), "App post (video) [DhHpkwuNMXD]"),
        (own_media("1", 8), "App post (carousel) [DhHpkwuNMXD]"),
        (own_media("1", 99), "App post (media) [DhHpkwuNMXD]"),
        (own_media("1", 1, "x", code="DhHpkwuNMXDprivatepart"), "x [DhHpkwuNMXD]"),
        (own_story("1", 1), "App story (photo) [DhStory1234]"),
        (own_story("1", 2), "App story (video) [DhStory1234]"),
    ],
)
def test_title(media: Media | Story, title: str, client: InstagramClient, api: MagicMock) -> None:
    if isinstance(media, Story):
        api.user_stories_v1.return_value = [media]
    else:
        api.user_medias_paginated_v1.return_value = ([media], "")
    (post,) = [*client.stories(), *client.newest_posts().own]
    assert post.file_name == title


def test_newest_posts_keeps_all_counters_but_only_own_posts(client: InstagramClient, api: MagicMock) -> None:
    # The feed also shows posts of others that name the account as a co-author.
    shared = make_media(pk="2", media_type=1, like_count=1, comment_count=0)
    numeric_owner = own_media("3", 1, user=UserShort.model_construct(pk=7))
    api.user_medias_paginated_v1.return_value = ([own_media("1", 2, play_count=9), shared, numeric_owner], "")
    result = client.newest_posts()
    assert result.totals == {"1": Totals(9, 5, 4), "2": Totals(None, 1, 0), "3": Totals(None, 5, 4)}
    assert [post.media_id for post in result.own] == ["1", "3"]


@pytest.mark.parametrize("error", [KeyError("private words"), TypeError("x"), AttributeError("x")])
@pytest.mark.parametrize(
    ("method", "read"),
    [
        ("user_medias_paginated_v1", lambda client: client.newest_posts()),
        ("user_stories_v1", lambda client: client.stories()),
    ],
)
def test_malformed_lists_become_instagram_errors(
    method: str, read: Callable[[InstagramClient], object], error: Exception, client: InstagramClient, api: MagicMock
) -> None:
    getattr(api, method).side_effect = error
    with pytest.raises(InstagramError, match="unusable list") as caught:
        read(client)
    assert "private" not in str(caught.value)


def test_stories_are_those_of_the_signed_in_account(client: InstagramClient, api: MagicMock) -> None:
    foreign = own_story("2", 1, user=UserShort(pk=str(OTHER_USER_ID)))
    api.user_stories_v1.return_value = [own_story("1", 1), foreign]
    (story,) = client.stories()
    assert (story.media_id, story.kind) == ("1", PostKind.STORY)
    api.user_stories_v1.assert_awaited_once_with(str(TEST_USER_ID))
