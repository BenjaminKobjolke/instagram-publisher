"""Posting and reading with InstagramClient; the login has its own tests."""

from collections.abc import Callable
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from aiograpi.exceptions import LoginRequired, MediaNotFound, PhotoNotUpload, RateLimitError
from aiograpi.types import Media, Story, UserShort

from instagram_publisher.app_logger import AppLogger
from instagram_publisher.errors import InstagramError
from instagram_publisher.instagram_client import InstagramClient
from instagram_publisher.models import NewestPosts, PostKind, Reply, RepostKind, StoryCounts, Totals, Upload
from tests.helpers import OTHER_USER_ID, make_account, make_media, make_thread, story_reply

IMAGE = Path("a.jpg")
VIDEO = Path("a.mp4")
THUMBNAIL = Path("a.thumb.jpg")


@pytest.fixture
def client(real_client: InstagramClient) -> InstagramClient:
    return real_client


@pytest.mark.parametrize("count", [None, -1, True, 1.5, "12", 2**63])
def test_rejects_invalid_follower_totals(client: InstagramClient, api: MagicMock, count: object) -> None:
    client.login()
    api.user_info_v1.return_value.follower_count = count
    with pytest.raises(InstagramError, match="follower"):
        client.follower_count()
    api.user_info_v1.assert_awaited_once_with(client.verified_account.account_id)


@pytest.mark.parametrize(
    ("upload", "method", "arguments"),
    [
        (Upload(IMAGE, PostKind.STORY, "", None), "photo_upload_to_story", (IMAGE, "")),
        (Upload(VIDEO, PostKind.STORY, "", THUMBNAIL), "video_upload_to_story", (VIDEO, "", THUMBNAIL)),
        (Upload(IMAGE, PostKind.POST, "words", None), "photo_upload", (IMAGE, "words")),
        (Upload(VIDEO, PostKind.POST, "words", THUMBNAIL), "clip_upload", (VIDEO, "words", THUMBNAIL)),
        (Upload(Path("a"), PostKind.POST, "words", None, (IMAGE, IMAGE)), "album_upload", ([IMAGE, IMAGE], "words")),
    ],
    ids=["story-image", "story-video", "post-image", "post-video", "carousel"],
)
def test_post_picks_the_upload(
    upload: Upload, method: str, arguments: tuple[object, ...], client: InstagramClient, api: MagicMock
) -> None:
    getattr(api, method).return_value.pk = 123
    assert client.post(upload) == "123"
    assert [call[0] for call in api.method_calls] == [method]
    getattr(api, method).assert_awaited_once_with(*arguments)


def test_ai_label_is_sent_with_the_reel(client: InstagramClient, api: MagicMock) -> None:
    client.post(Upload(VIDEO, PostKind.POST, "words", THUMBNAIL, ai_label=True))
    fields = {"gen_ai_detection_method": "SELF_DISCLOSURE_FLOW", "is_gen_ai_self_disclosure": "true"}
    api.clip_upload.assert_awaited_once_with(VIDEO, "words", THUMBNAIL, extra_data=fields)


@pytest.mark.parametrize("error", [PhotoNotUpload("refused"), RuntimeError("refused")], ids=["refused", "unreadable"])
def test_failed_post_becomes_an_instagram_error(error: Exception, client: InstagramClient, api: MagicMock) -> None:
    api.photo_upload.side_effect = error
    with pytest.raises(InstagramError, match=f"{type(error).__name__}: refused"):
        client.post(Upload(IMAGE, PostKind.POST, "", None))


def test_post_hides_the_output_of_the_upload(
    client: InstagramClient, api: MagicMock, capsys: pytest.CaptureFixture[str]
) -> None:
    async def upload(*args: object) -> MagicMock:
        print("Analyzing CLIP file")
        return MagicMock(spec=Media, pk="1")

    api.clip_upload.side_effect = upload
    client.post(Upload(VIDEO, PostKind.POST, "", THUMBNAIL))
    print("visible")
    assert capsys.readouterr().out == "visible\n"


@pytest.fixture
def shares(api: MagicMock) -> list[MagicMock]:
    """Both ways to share, each with a usable answer, for a post that can be found."""
    api.media_pk_from_code.return_value = "123"
    api.media_info_v1.return_value = make_media()
    api.media_note_create.return_value = {"id": "9", "media_id": "123", "status": "ok"}
    api.media_share_to_story.return_value = Story.model_construct(pk="9")
    return [api.media_note_create, api.media_share_to_story]


SHARE_METHODS = [(RepostKind.REPOST, "media_note_create"), (RepostKind.STORY, "media_share_to_story")]


@pytest.mark.usefixtures("shares")
@pytest.mark.parametrize(("kind", "method"), SHARE_METHODS)
def test_repost_shares_the_post_once_and_returns_the_author(
    kind: RepostKind, method: str, client: InstagramClient, api: MagicMock, monkeypatch: pytest.MonkeyPatch
) -> None:
    info = MagicMock(spec=AppLogger.info)
    monkeypatch.setattr(AppLogger, "info", info)
    assert client.repost("CODE", kind) == "jamesclear"
    assert [call[0] for call in api.method_calls] == ["media_pk_from_code", "media_info_v1", method]
    api.media_pk_from_code.assert_called_once_with("CODE")
    api.media_info_v1.assert_awaited_once_with("123")
    getattr(api, method).assert_awaited_once_with("123_55")
    info.assert_called_once_with("Shared on Instagram", code="CODE", kind=kind.value, share_id="9")


@pytest.mark.parametrize(
    ("lookup", "message"),
    [
        ({"side_effect": MediaNotFound("gone")}, "MediaNotFound"),
        ({"side_effect": IndexError("pop from empty list")}, "no usable details"),
        ({"side_effect": KeyError("items")}, "no usable details"),
        ({"side_effect": TypeError("private words")}, "no usable details"),
        ({"side_effect": AttributeError("private words")}, "no usable details"),
        ({"return_value": make_media(user=UserShort(pk="55"))}, "no usable details"),
        ({"return_value": make_media(id="123")}, "no usable details"),
        ({"return_value": make_media(id="124_55")}, "no usable details"),
    ],
    ids=["missing", "empty", "no-items", "wrong-type", "no-user", "no-name", "no-owner", "other-post"],
)
def test_repost_without_usable_details_shares_nothing(
    lookup: dict[str, object], message: str, client: InstagramClient, api: MagicMock, shares: list[MagicMock]
) -> None:
    api.media_info_v1.configure_mock(**lookup)
    with pytest.raises(InstagramError, match=message) as error:
        client.repost("CODE", RepostKind.REPOST)
    assert "may be online" not in str(error.value)
    assert "private" not in str(error.value)
    for share in shares:
        share.assert_not_called()


@pytest.mark.usefixtures("shares")
@pytest.mark.parametrize(("kind", "method"), SHARE_METHODS)
@pytest.mark.parametrize(
    "result",
    [
        {"side_effect": RateLimitError("x")},
        {"side_effect": KeyError("media")},
        {"return_value": None},
        {"return_value": {"status": "ok"}},
        {"return_value": {"id": None}},
        {"return_value": Story.model_construct(pk="")},
    ],
    ids=["refused", "malformed", "nothing", "no-id", "empty-id", "empty-pk"],
)
def test_unclear_repost_advises_to_check_instagram(
    kind: RepostKind, method: str, result: dict[str, object], client: InstagramClient, api: MagicMock
) -> None:
    getattr(api, method).configure_mock(**result)
    with pytest.raises(InstagramError, match="may be online anyway, so check Instagram before you run publish again"):
        client.repost("CODE", kind)
    getattr(api, method).assert_awaited_once()


@pytest.mark.usefixtures("shares")
def test_repost_hides_the_output_of_the_upload(
    client: InstagramClient, api: MagicMock, capsys: pytest.CaptureFixture[str]
) -> None:
    async def share(media_id: str) -> Story:
        print("Uploading")
        return Story.model_construct(pk="9")

    api.media_share_to_story.side_effect = share
    client.repost("CODE", RepostKind.STORY)
    assert capsys.readouterr().out == ""


def test_story_counts_counts_each_viewer_of_all_pages_once(client: InstagramClient, api: MagicMock) -> None:
    api.private_request.side_effect = [
        {"viewers": [{"user": {"pk": 1}, "has_liked": True}, {"user": {"id": "2"}}], "next_max_id": 50},
        {"viewers": [{"user": {"pk": "2"}}, {"user": {"pk": 3}, "has_liked": True}], "next_max_id": None},
    ]
    assert client.story_counts("123") == StoryCounts(views=3, likes=2)
    first, second = api.private_request.await_args_list
    assert first.args == second.args == ("media/123/list_reel_media_viewer/",)
    assert "max_id" not in first.kwargs["params"]
    assert second.kwargs["params"]["max_id"] == "50"


def test_story_counts_ignores_unexpected_profile_fields(client: InstagramClient, api: MagicMock) -> None:
    # aiograpi's story_viewers() rejects the whole list for each of these.
    user = {"pk": 1, "friendship_status": {"following": False}, "account_badges": None}
    api.private_request.return_value = {"viewers": [{"user": user, "has_liked": None, "reply_text": None}]}
    assert client.story_counts("123") == StoryCounts(views=1, likes=0)


@pytest.mark.parametrize("answer", [{}, {"viewers": None}, {"viewers": [{"user": {"username": "private_name"}}]}])
def test_unusable_story_viewers_become_an_instagram_error(
    answer: dict[str, object], client: InstagramClient, api: MagicMock
) -> None:
    api.private_request.return_value = answer
    with pytest.raises(InstagramError, match="unusable") as caught:
        client.story_counts("123")
    assert "private_name" not in str(caught.value)


@pytest.mark.parametrize(
    ("fields", "totals"),
    [
        ({"media_type": 2, "play_count": 9, "view_count": 4, "comment_count": 3}, Totals(9, 5, 3)),
        ({"media_type": 2, "play_count": 0, "view_count": 4, "comment_count": 3}, Totals(4, 5, 3)),
        ({"media_type": 2, "play_count": None, "view_count": None, "comment_count": None}, Totals(0, 5, 0)),
        ({"media_type": 1, "play_count": 0, "view_count": 0, "comment_count": 3}, Totals(None, 5, 3)),
        ({"media_type": 8, "play_count": 0, "view_count": 0, "comment_count": 3}, Totals(None, 5, 3)),
    ],
    ids=["video", "video-without-plays", "video-without-counters", "photo", "album"],
)
def test_newest_posts_reads_the_counters(
    fields: dict[str, object], totals: Totals, client: InstagramClient, api: MagicMock
) -> None:
    client.login()
    api.user_medias_paginated_v1.return_value = ([make_media(pk=123, like_count=5, **fields)], "next page")
    # Somebody else's post on the page is updated when it is known, but never recorded.
    assert client.newest_posts() == NewestPosts({"123": totals}, [])
    api.user_medias_paginated_v1.assert_awaited_once_with(7, 30)


@pytest.fixture
def debug_log(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    mock = MagicMock(spec=AppLogger.debug)
    monkeypatch.setattr(AppLogger, "debug", mock)
    return mock


def test_story_replies_reads_both_inboxes(client: InstagramClient, api: MagicMock, debug_log: MagicMock) -> None:
    api.direct_threads.return_value = [
        make_thread(
            {"id": "M1", "reel_share": story_reply(), "is_sent_by_viewer": False},
            {"id": "M2", "reel_share": story_reply(), "is_sent_by_viewer": True},
            {"id": "M3", "reel_share": story_reply(type="mention")},
            {"id": "M4", "item_type": "text", "text": "private words"},
            {"id": "M5", "item_type": "story_share", "reel_share": story_reply()},
            {"id": "M6"},
        )
    ]
    api.direct_pending_inbox.return_value = [make_thread({"id": "M7", "reel_share": story_reply(type="reaction")})]
    assert client.story_replies() == [Reply("M1", "123", "private words"), Reply("M7", "123", "private words")]
    api.direct_threads.assert_awaited_once_with(amount=20)
    api.direct_pending_inbox.assert_awaited_once_with(20)
    debug_log.assert_called_once_with("Direct messages read", item_types={"reel_share": 5, "text": 1, "story_share": 1})


def test_invalid_story_reply_is_skipped_and_logged_without_its_text(
    client: InstagramClient, api: MagicMock, debug_log: MagicMock
) -> None:
    thread = make_thread({"id": "M1", "reel_share": story_reply(media=None)}, {"id": "M2", "reel_share": story_reply()})
    api.direct_threads.return_value = [thread]
    api.direct_pending_inbox.return_value = []
    assert client.story_replies() == [Reply("M2", "123", "private words")]
    debug_log.assert_any_call("Direct item skipped", item_type="reel_share", keys=["media", "text", "type"])
    assert "private" not in str(debug_log.mock_calls)


READS = [
    ("private_request", lambda client: client.story_counts("123")),
    ("user_medias_paginated_v1", lambda client: client.newest_posts()),
    ("user_stories_v1", lambda client: client.stories()),
    ("direct_threads", lambda client: client.story_replies()),
    ("direct_pending_inbox", lambda client: client.story_replies()),
]


@pytest.mark.parametrize(("method", "read"), READS)
def test_failed_reads_become_instagram_errors(
    method: str, read: Callable[[InstagramClient], object], client: InstagramClient, api: MagicMock
) -> None:
    client.login()
    api.direct_threads.return_value = []
    getattr(api, method).side_effect = RateLimitError("x")
    with pytest.raises(InstagramError, match="Try again later"):
        read(client)


def test_login_required_makes_the_next_call_check_the_account_again(client: InstagramClient, api: MagicMock) -> None:
    client.login()
    api.private_request.side_effect = LoginRequired("logged out")
    with pytest.raises(InstagramError):
        client.story_counts("123")
    with pytest.raises(InstagramError, match="Not logged in"):
        _ = client.verified_account
    api.account_info.return_value = make_account("other_user", OTHER_USER_ID)
    with pytest.raises(InstagramError, match="other_user"):
        client.login()
