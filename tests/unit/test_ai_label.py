"""The check that a posted Reel carries the AI label; nothing reaches Instagram."""

from unittest.mock import MagicMock

import pytest
from aiograpi.exceptions import ClientError

from instagram_publisher.ai_label import require_ai_label
from instagram_publisher.errors import AiLabelError
from instagram_publisher.instagram_client import InstagramClient
from tests.helpers import make_post

POST = make_post("123", file_path="D:/media/clip.mp4")


@pytest.mark.parametrize(
    "media",
    [
        {"ai_label_info": {"gen_ai_detection_method": "SELF_DISCLOSURE_FLOW"}},
        {"gen_ai_detection_method": {"detection_method": "SELF_DISCLOSURE_FLOW"}},
    ],
    ids=["current", "earlier"],
)
def test_label_is_found_in_both_forms_of_the_answer(
    media: dict[str, object], real_client: InstagramClient, api: MagicMock
) -> None:
    api.private_request.return_value = {"items": [media]}
    require_ai_label(real_client, POST)
    api.private_request.assert_awaited_once_with("media/123/info/")


@pytest.mark.parametrize(
    "media",
    [{}, {"ai_label_info": None}, {"gen_ai_detection_method": {"detection_method": "NONE"}}],
    ids=["absent", "null", "none"],
)
def test_missing_label_says_that_the_post_is_online(
    media: dict[str, object], real_client: InstagramClient, api: MagicMock
) -> None:
    api.private_request.return_value = {"items": [media]}
    with pytest.raises(AiLabelError, match="clip.mp4 is online as media 123 without the AI label.*do not publish"):
        require_ai_label(real_client, POST)


@pytest.mark.parametrize(
    "answer",
    [{"return_value": {"items": []}}, {"return_value": {}}, {"side_effect": ClientError("no answer")}],
    ids=["no-post", "malformed", "failed"],
)
def test_unreadable_label_says_that_the_post_is_online(
    answer: dict[str, object], real_client: InstagramClient, api: MagicMock
) -> None:
    api.private_request.configure_mock(**answer)
    with pytest.raises(
        AiLabelError, match="clip.mp4 is online as media 123, but .* could not be checked.*do not publish"
    ):
        require_ai_label(real_client, POST)
