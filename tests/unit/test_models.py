from instagram_publisher.constants import POST_TRACK_SECONDS, STORY_LIFETIME_SECONDS
from instagram_publisher.models import PostKind


def test_post_kind_lifetimes_are_exhaustive() -> None:
    assert PostKind.STORY.value == "story"
    assert PostKind.STORY.lifetime_seconds == STORY_LIFETIME_SECONDS == 86_400
    assert PostKind.POST.value == "post"
    assert PostKind.POST.lifetime_seconds == POST_TRACK_SECONDS == 2_592_000
