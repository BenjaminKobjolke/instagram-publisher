import pytest
from pydantic import ValidationError

from instagram_publisher.constants import (
    POST_MAX_VIDEO_SECONDS,
    POST_TRACK_SECONDS,
    STORY_LIFETIME_SECONDS,
    STORY_MAX_VIDEO_SECONDS,
)
from instagram_publisher.models import PostKind, Reply, UploadType
from instagram_publisher.story_replies import parse_media_id, parse_story_reply


def test_post_kind_lifetimes_are_exhaustive() -> None:
    assert PostKind.STORY.value == "story"
    assert PostKind.STORY.lifetime_seconds == STORY_LIFETIME_SECONDS == 86_400
    assert PostKind.POST.value == "post"
    assert PostKind.POST.lifetime_seconds == POST_TRACK_SECONDS == 2_592_000


def test_post_kind_video_limits() -> None:
    assert PostKind.STORY.max_video_seconds == STORY_MAX_VIDEO_SECONDS == 60
    assert PostKind.POST.max_video_seconds == POST_MAX_VIDEO_SECONDS == 900


def test_only_a_story_upload_is_stored_as_a_story() -> None:
    assert {upload_type.value: upload_type.kind for upload_type in UploadType} == {
        "reel": PostKind.POST,
        "story": PostKind.STORY,
        "photo": PostKind.POST,
        "carousel": PostKind.POST,
    }


@pytest.mark.parametrize("raw", [123, "123", "123_456"])
def test_parse_media_id_returns_the_bare_id(raw: object) -> None:
    assert parse_media_id(raw) == "123"


@pytest.mark.parametrize("raw", [None, "", True, -1, 1.5, {}, "abc", "_456", "123_", "123_abc", "123_456_7", "123\n"])
def test_parse_media_id_rejects_everything_else(raw: object) -> None:
    with pytest.raises(ValueError, match="media ID"):
        parse_media_id(raw)


@pytest.mark.parametrize("media", [{"pk": 123}, {"pk": "123"}, {"id": "123_456"}, {"pk": None, "id": "123_456"}])
def test_parse_story_reply_reads_the_media_id(media: dict[str, object]) -> None:
    share = {"type": "reply", "text": "hello", "media": media}
    assert parse_story_reply("M1", share) == Reply("M1", "123", "hello")


def test_parse_story_reply_accepts_a_reaction() -> None:
    share = {"type": "reaction", "text": "💚", "media": {"pk": 123}}
    assert parse_story_reply("M1", share) == Reply("M1", "123", "💚")


@pytest.mark.parametrize("text", [{}, {"text": None}])
def test_parse_story_reply_without_text(text: dict[str, object]) -> None:
    assert parse_story_reply("M1", {"type": "reply", "media": {"pk": 123}, **text}) == Reply("M1", "123", "")


def test_parse_story_reply_ignores_a_mention() -> None:
    assert parse_story_reply("M1", {"type": "mention", "text": "hello", "media": {"pk": 123}}) is None


@pytest.mark.parametrize(
    "share",
    [
        {"type": "reply", "text": "private"},
        {"type": "reply", "text": "private", "media": None},
        {"type": "reply", "text": "private", "media": {}},
        {"type": "reply", "text": "private", "media": {"pk": "private"}},
        {"type": "reply", "text": ["private"], "media": {"pk": 123}},
        {"text": "private", "media": {"pk": 123}},
    ],
)
def test_story_reply_errors_do_not_show_the_text(share: dict[str, object]) -> None:
    with pytest.raises(ValidationError) as error:
        parse_story_reply("M1", share)
    assert "private" not in str(error.value)
