from pathlib import Path

import pytest

from instagram_publisher.constants import (
    POST_MAX_VIDEO_SECONDS,
    POST_TRACK_SECONDS,
    STORY_LIFETIME_SECONDS,
    STORY_MAX_VIDEO_SECONDS,
)
from instagram_publisher.models import PostKind, is_video


def test_post_kind_lifetimes_are_exhaustive() -> None:
    assert PostKind.STORY.value == "story"
    assert PostKind.STORY.lifetime_seconds == STORY_LIFETIME_SECONDS == 86_400
    assert PostKind.POST.value == "post"
    assert PostKind.POST.lifetime_seconds == POST_TRACK_SECONDS == 2_592_000


def test_post_kind_video_limits() -> None:
    assert PostKind.STORY.max_video_seconds == STORY_MAX_VIDEO_SECONDS == 60
    assert PostKind.POST.max_video_seconds == POST_MAX_VIDEO_SECONDS == 900


@pytest.mark.parametrize(
    ("name", "expected"),
    [("a.mp4", True), ("a.MP4", True), ("a.jpg", False), ("a.jpeg", False), ("a.png", False), ("a.txt", False)],
)
def test_is_video(name: str, expected: bool) -> None:
    assert is_video(Path(name)) is expected
