import json
import traceback
from collections.abc import Awaitable, Callable, Iterator
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from aiograpi import Client
from aiograpi.exceptions import (
    BadPassword,
    ChallengeRequired,
    ClientThrottledError,
    ClientUnknownError,
    FeedbackRequired,
    LoginRequired,
    PhotoNotUpload,
    PleaseWaitFewMinutes,
    RateLimitError,
    TwoFactorRequired,
)
from aiograpi.httpx_ext import ReadTimeout
from aiograpi.mixins.challenge import ChallengeChoice
from aiograpi.types import Media, Viewer
from pydantic import BaseModel, ValidationError

from instagram_publisher.app_logger import AppLogger
from instagram_publisher.errors import InstagramError
from instagram_publisher.instagram_client import InstagramClient
from instagram_publisher.models import PostKind, Reply, StoryCounts, Totals, Upload
from instagram_publisher.settings import Settings
from tests.helpers import make_thread, story_reply


@pytest.fixture
def api() -> MagicMock:
    mock = MagicMock(spec=Client)
    mock.username = "test_user"
    mock.user_id = 7
    mock.login.return_value = True
    return mock


@pytest.fixture
def client(settings: Settings, api: MagicMock) -> Iterator[InstagramClient]:
    with InstagramClient(settings, api) as opened:
        yield opened


def challenge_login(api: MagicMock, handler: Callable[[], Awaitable[object]]) -> list[object]:
    """Let the mocked login run a challenge handler, as aiograpi does, and collect its answers."""
    answers: list[object] = []

    async def login(*args: object, **kwargs: object) -> bool:
        answers.append(await handler())
        return True

    api.login.side_effect = login
    return answers


def test_first_login_saves_the_session(client: InstagramClient, api: MagicMock, settings: Settings) -> None:
    assert client.login("012345") == "test_user"
    api.load_settings.assert_not_called()
    api.login.assert_awaited_once_with("test_user", "test_password", verification_code="012345")
    api.dump_settings.assert_called_once_with(settings.session_path)
    assert settings.session_path.parent.is_dir()


def test_existing_session_is_loaded_before_the_login(
    client: InstagramClient, api: MagicMock, settings: Settings
) -> None:
    settings.session_path.parent.mkdir()
    settings.session_path.write_text("{}", encoding="utf-8")
    client.login()
    assert [call[0] for call in api.method_calls] == ["load_settings", "login", "dump_settings"]
    api.load_settings.assert_called_once_with(settings.session_path)


def test_damaged_session_names_its_path(client: InstagramClient, api: MagicMock, settings: Settings) -> None:
    settings.session_path.parent.mkdir()
    settings.session_path.write_text("{", encoding="utf-8")
    api.load_settings.side_effect = json.JSONDecodeError("damaged", "{", 1)
    with pytest.raises(InstagramError, match="Delete") as raised:
        client.login()
    assert str(settings.session_path) in str(raised.value)
    api.login.assert_not_called()


def test_second_login_makes_no_call(client: InstagramClient, api: MagicMock) -> None:
    client.login()
    api.reset_mock()
    assert client.login() == "test_user"
    assert api.method_calls == []


def test_rejected_login_is_not_saved(client: InstagramClient, api: MagicMock) -> None:
    api.login.return_value = False
    with pytest.raises(InstagramError, match="did not accept"):
        client.login()
    api.dump_settings.assert_not_called()


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (TwoFactorRequired("x"), "start.bat login --code <code>"),
        (ChallengeRequired("x"), "asks for a confirmation. Run `start.bat login`"),
        (BadPassword("x"), "IG_PASSWORD is wrong"),
        (PleaseWaitFewMinutes("x"), "Try again later"),
        (RateLimitError("x"), "Try again later"),
        (ClientThrottledError("x"), "Try again later"),
        (FeedbackRequired("x"), "Try again later"),
        (LoginRequired("logged out"), "LoginRequired: logged out"),
        (ClientUnknownError("y" * 400), "ClientUnknownError: " + "y" * 300),
        (ConnectionResetError("reset"), "ConnectionResetError: reset"),
        (TimeoutError("slow"), "TimeoutError: slow"),
        (ReadTimeout("slow"), "ReadTimeout: slow"),
    ],
    ids=lambda value: type(value).__name__ if isinstance(value, Exception) else "",
)
def test_failures_become_instagram_errors(
    error: Exception, message: str, client: InstagramClient, api: MagicMock
) -> None:
    api.login.side_effect = error
    with pytest.raises(InstagramError) as raised:
        client.login()
    assert message in str(raised.value)
    assert "y" * 301 not in str(raised.value)
    api.dump_settings.assert_not_called()


def test_validation_error_hides_the_private_input(client: InstagramClient, api: MagicMock) -> None:
    class DirectMessage(BaseModel):
        likes: int

    with pytest.raises(ValidationError) as invalid:
        DirectMessage.model_validate({"likes": "private words"})
    api.login.side_effect = invalid.value
    with pytest.raises(InstagramError, match="DirectMessage.*1") as raised:
        client.login()
    assert "private words" not in "".join(traceback.format_exception(raised.value))


def test_login_required_makes_the_next_call_log_in_again(client: InstagramClient, api: MagicMock) -> None:
    client.login()
    api.account_info.side_effect = LoginRequired("logged out")
    with pytest.raises(InstagramError):
        client._run(api.account_info())
    client.login()
    assert api.login.await_count == 2


@pytest.mark.parametrize(("choice", "channel"), [(ChallengeChoice.SMS, "SMS"), (ChallengeChoice.EMAIL, "email")])
def test_challenge_handler_returns_the_answer(
    choice: ChallengeChoice, channel: str, client: InstagramClient, api: MagicMock
) -> None:
    prompts: list[str] = []

    def ask_code(prompt: str) -> str:
        prompts.append(prompt)
        return "012345"

    answers = challenge_login(api, lambda: api.challenge_code_handler("test_user", choice, challenge_url="/x/"))
    client.login(ask_code=ask_code)
    assert answers == ["012345"]
    assert len(prompts) == 1
    assert channel in prompts[0]


def test_challenge_without_a_prompt_raises(client: InstagramClient, api: MagicMock) -> None:
    challenge_login(api, lambda: api.challenge_code_handler("test_user", ChallengeChoice.SMS))
    with pytest.raises(InstagramError, match="Run `start.bat login`"):
        client.login()


def test_requested_password_change_raises(client: InstagramClient, api: MagicMock) -> None:
    challenge_login(api, lambda: api.change_password_handler("test_user"))
    with pytest.raises(InstagramError, match="update IG_PASSWORD"):
        client.login(ask_code=lambda prompt: "012345")


IMAGE = Path("a.jpg")
VIDEO = Path("a.mp4")
THUMBNAIL = Path("a.thumb.jpg")


@pytest.mark.parametrize(
    ("upload", "method", "arguments"),
    [
        (Upload(IMAGE, PostKind.STORY, "", None), "photo_upload_to_story", (IMAGE, "")),
        (Upload(VIDEO, PostKind.STORY, "", THUMBNAIL), "video_upload_to_story", (VIDEO, "", THUMBNAIL)),
        (Upload(IMAGE, PostKind.POST, "words", None), "photo_upload", (IMAGE, "words")),
        (Upload(VIDEO, PostKind.POST, "words", THUMBNAIL), "clip_upload", (VIDEO, "words", THUMBNAIL)),
    ],
    ids=["story-image", "story-video", "post-image", "post-video"],
)
def test_post_picks_the_upload(
    upload: Upload, method: str, arguments: tuple[object, ...], client: InstagramClient, api: MagicMock
) -> None:
    getattr(api, method).return_value.pk = 123
    assert client.post(upload) == "123"
    assert [call[0] for call in api.method_calls] == [method]
    getattr(api, method).assert_awaited_once_with(*arguments)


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


def test_story_counts_counts_viewers_and_likes(client: InstagramClient, api: MagicMock) -> None:
    api.story_viewers.return_value = [Viewer(pk="1", has_liked=True), Viewer(pk="2"), Viewer(pk="3", has_liked=True)]
    assert client.story_counts("123") == StoryCounts(views=3, likes=2)
    api.story_viewers.assert_awaited_once_with("123")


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
def test_post_totals(fields: dict[str, object], totals: Totals, client: InstagramClient, api: MagicMock) -> None:
    api.user_medias_paginated_v1.return_value = ([Media.model_construct(pk=123, like_count=5, **fields)], "next page")
    assert client.post_totals() == {"123": totals}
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
    ("story_viewers", lambda client: client.story_counts("123")),
    ("user_medias_paginated_v1", lambda client: client.post_totals()),
    ("direct_threads", lambda client: client.story_replies()),
    ("direct_pending_inbox", lambda client: client.story_replies()),
]


@pytest.mark.parametrize(("method", "read"), READS)
def test_failed_reads_become_instagram_errors(
    method: str, read: Callable[[InstagramClient], object], client: InstagramClient, api: MagicMock
) -> None:
    api.direct_threads.return_value = []
    getattr(api, method).side_effect = RateLimitError("x")
    with pytest.raises(InstagramError, match="Try again later"):
        read(client)
