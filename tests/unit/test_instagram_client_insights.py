"""Test the optional insights request against synthetic aiograpi responses."""

from datetime import UTC, datetime
from logging import getLogger
from unittest.mock import MagicMock

import pytest
from aiograpi.exceptions import MediaError

from instagram_publisher.app_logger import AppLogger
from instagram_publisher.errors import InstagramError
from instagram_publisher.instagram_client import InstagramClient
from instagram_publisher.post_insights import PostInsights
from tests.helpers import NOW, TEST_USER_ID


def test_post_insights_keeps_response_time_and_logs_only_known_types(
    real_client: InstagramClient, api: MagicMock, clock: MagicMock, capsys: pytest.CaptureFixture[str]
) -> None:
    real_client.login()
    AppLogger.configure("DEBUG")
    response_time = NOW + 12.25

    async def read(_media_id: str) -> dict[str, object]:
        clock.return_value = response_time
        return {
            "instagram_media_id": "123",
            "instagram_media_owner_id": TEST_USER_ID,
            "save_count": 85753,
            "private_key": "private text",
            "inline_insights_node": {"metrics": {"owner_account_follows_count": 0, "reach_count": "private text"}},
        }

    api.insights_media.side_effect = read
    expected = PostInsights(observed_at=datetime.fromtimestamp(response_time, UTC), saves=85753, follows=0)
    assert real_client.post_insights("123") == expected
    api.insights_media.assert_awaited_once_with("123")
    log = capsys.readouterr().err
    assert '"saves": "integer"' in log
    assert '"reach": "string"' in log
    assert not any(private in log for private in ("private_key", "private text", "85753", "123", "test_user"))


@pytest.mark.parametrize("media_id", ["", "0", "0123", "123_7", "-1", " 123 ", "１２３", "repost:abc"])
def test_post_insights_skips_ids_that_are_not_numeric_pks(
    real_client: InstagramClient, api: MagicMock, media_id: str
) -> None:
    assert real_client.post_insights(media_id) is None
    api.insights_media.assert_not_awaited()


@pytest.mark.parametrize("error_type", [MediaError, RuntimeError, TypeError])
def test_post_insights_redacts_request_failures(
    real_client: InstagramClient, api: MagicMock, capsys: pytest.CaptureFixture[str], error_type: type[Exception]
) -> None:
    real_client.login()
    AppLogger.configure("DEBUG")

    async def fail(_media_id: str) -> dict[str, object]:
        # aiograpi can log the entire private response at ERROR before raising.
        getLogger("aiograpi").error("private response body")
        raise error_type("private error text")

    api.insights_media.side_effect = fail
    with pytest.raises(InstagramError, match="insights") as caught:
        real_client.post_insights("123")
    getLogger("aiograpi").error("outside the insights request")
    assert "private" not in str(caught.value)
    log = capsys.readouterr().err
    assert "private" not in log
    assert "outside the insights request" in log


@pytest.mark.parametrize(
    "answer",
    [
        {"errors": ["private service error"], "inline_insights_node": {"metrics": {"reach_count": 1}}},
        {"inline_insights_node": {"error": "private service error"}},
    ],
)
def test_post_insights_treats_reported_service_errors_as_failed_requests(
    real_client: InstagramClient, api: MagicMock, answer: dict[str, object]
) -> None:
    real_client.login()
    api.insights_media.return_value = answer
    with pytest.raises(InstagramError, match="^Post insights unavailable$"):
        real_client.post_insights("123")
