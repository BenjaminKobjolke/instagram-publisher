import json
import traceback
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from aiograpi.exceptions import (
    BadPassword,
    ChallengeRequired,
    ClientThrottledError,
    ClientUnknownError,
    FeedbackRequired,
    LoginRequired,
    PleaseWaitFewMinutes,
    RateLimitError,
    TwoFactorRequired,
)
from aiograpi.httpx_ext import ReadTimeout
from aiograpi.mixins.challenge import ChallengeChoice
from aiograpi.types import Account
from pydantic import BaseModel, ValidationError

from instagram_publisher.errors import InstagramError
from instagram_publisher.instagram_client import InstagramClient
from instagram_publisher.models import AccountIdentity
from instagram_publisher.settings import Settings
from tests.helpers import OTHER_USER_ID, TEST_USER_ID, make_account


@pytest.fixture
def saved_session(settings: Settings, api: MagicMock) -> Path:
    """A session file that aiograpi accepts; api.account_info tells whose it is."""
    settings.session_path.parent.mkdir()
    settings.session_path.write_text("saved session", encoding="utf-8")
    api.load_settings.side_effect = lambda path: setattr(api, "user_id", TEST_USER_ID)
    api.dump_settings.side_effect = lambda path: path.write_text("new session", encoding="utf-8")
    return settings.session_path


def calls(api: MagicMock) -> list[str]:
    return [call[0] for call in api.method_calls]


@pytest.fixture
def client(settings: Settings, api: MagicMock) -> Iterator[InstagramClient]:
    with InstagramClient(settings, api) as opened:
        yield opened


def assert_no_verified_account(client: InstagramClient) -> None:
    with pytest.raises(InstagramError, match="Not logged in"):
        _ = client.verified_account


def challenge_login(api: MagicMock, handler: Callable[[], Awaitable[object]]) -> list[object]:
    """Let the mocked login run a challenge handler, as aiograpi does, and collect its answers."""
    answers: list[object] = []

    async def login(*args: object, **kwargs: object) -> bool:
        answers.append(await handler())
        api.user_id = TEST_USER_ID
        return True

    api.login.side_effect = login
    return answers


def test_no_verified_account_before_the_login(client: InstagramClient) -> None:
    assert_no_verified_account(client)


def test_first_login_saves_the_session(client: InstagramClient, api: MagicMock, settings: Settings) -> None:
    assert client.login("012345") == "test_user"
    api.load_settings.assert_not_called()
    api.login.assert_awaited_once_with("test_user", "test_password", relogin=False, verification_code="012345")
    assert calls(api) == ["login", "account_info", "dump_settings"]
    api.dump_settings.assert_called_once_with(settings.session_path)
    assert settings.session_path.parent.is_dir()
    assert client.verified_account == AccountIdentity("7", "test_user")


def test_saved_session_is_reused_with_one_request(client: InstagramClient, api: MagicMock, saved_session: Path) -> None:
    assert client.login() == "test_user"
    assert calls(api) == ["load_settings", "account_info", "dump_settings"]
    api.load_settings.assert_called_once_with(saved_session)
    # The challenge flow reads them.
    assert (api.username, api.password) == ("test_user", "test_password")


def test_session_without_an_account_logs_in(client: InstagramClient, api: MagicMock, saved_session: Path) -> None:
    api.load_settings.side_effect = None
    client.login()
    assert calls(api) == ["load_settings", "login", "account_info", "dump_settings"]


@pytest.mark.parametrize("configured", ["TEST_user", " test_user "])
def test_spelling_of_the_user_name_does_not_matter(
    configured: str, settings: Settings, api: MagicMock, saved_session: Path
) -> None:
    with InstagramClient(replace(settings, username=configured), api) as client:
        assert client.login() == "test_user"
    api.login.assert_not_called()


def test_session_of_another_account_is_refused(client: InstagramClient, api: MagicMock, saved_session: Path) -> None:
    api.account_info.return_value = make_account("other_user", OTHER_USER_ID)
    for _ in range(2):
        with pytest.raises(InstagramError, match="'other_user'.*IG_USERNAME is 'test_user'") as raised:
            client.login()
        assert str(saved_session) in str(raised.value)
        assert_no_verified_account(client)
    assert calls(api) == ["load_settings", "account_info"] * 2
    assert saved_session.read_text(encoding="utf-8") == "saved session"


def test_renamed_account_is_reused_once_the_setting_matches(
    client: InstagramClient, settings: Settings, api: MagicMock, saved_session: Path
) -> None:
    api.account_info.return_value = make_account("new_name")
    with pytest.raises(InstagramError, match="new_name"):
        client.login()
    with InstagramClient(replace(settings, username="new_name"), api) as renamed:
        assert renamed.login() == "new_name"
        assert renamed.verified_account == AccountIdentity("7", "new_name")
    api.login.assert_not_called()


def test_new_login_to_another_account_is_not_saved(client: InstagramClient, api: MagicMock) -> None:
    api.account_info.return_value = make_account("other_user", OTHER_USER_ID)
    for _ in range(2):
        with pytest.raises(InstagramError, match="other_user"):
            client.login()
    api.login.assert_awaited_once()
    api.dump_settings.assert_not_called()


@pytest.mark.parametrize("answer", [[make_account("")], [make_account(" ")], KeyError("user"), TypeError("null")])
def test_unusable_account_is_refused(
    answer: list[Account] | Exception, client: InstagramClient, api: MagicMock, saved_session: Path
) -> None:
    api.account_info.side_effect = answer
    with pytest.raises(InstagramError, match="did not say which account"):
        client.login()
    assert calls(api) == ["load_settings", "account_info"]
    assert_no_verified_account(client)


# aiograpi turns a null into the text "None"; without the key it raises a KeyError, which is covered above.
@pytest.mark.parametrize("account_id", ["", "None", "0", "-7", "007", "7.0", "7 ", "7\n", "\u0667"])
def test_unusable_account_number_is_refused(
    account_id: str, client: InstagramClient, api: MagicMock, saved_session: Path
) -> None:
    api.account_info.return_value = make_account("test_user", account_id)
    with pytest.raises(InstagramError, match="did not say which account"):
        client.login()
    assert_no_verified_account(client)
    assert calls(api) == ["load_settings", "account_info"]
    assert saved_session.read_text(encoding="utf-8") == "saved session"


@pytest.mark.parametrize("error", [RateLimitError("x"), ChallengeRequired("x"), ConnectionResetError("x")])
def test_failed_check_of_a_session_does_not_log_in(
    error: Exception, client: InstagramClient, api: MagicMock, saved_session: Path
) -> None:
    api.account_info.side_effect = error
    with pytest.raises(InstagramError):
        client.login()
    assert calls(api) == ["load_settings", "account_info"]
    assert_no_verified_account(client)


def test_expired_session_is_replaced(client: InstagramClient, api: MagicMock, saved_session: Path) -> None:
    api.account_info.side_effect = [LoginRequired("logged out"), make_account("test_user")]
    assert client.login("012345") == "test_user"
    assert calls(api) == ["load_settings", "account_info", "login", "account_info", "dump_settings"]
    api.login.assert_awaited_once_with("test_user", "test_password", relogin=True, verification_code="012345")


@pytest.mark.parametrize(
    "second", [make_account("other_user", OTHER_USER_ID), LoginRequired("logged out")], ids=["other", "expired"]
)
def test_expired_session_is_kept_when_the_new_login_fails_the_check(
    second: Account | Exception, client: InstagramClient, api: MagicMock, saved_session: Path
) -> None:
    api.account_info.side_effect = [LoginRequired("logged out"), second]
    with pytest.raises(InstagramError):
        client.login()
    api.login.assert_awaited_once()
    assert saved_session.read_text(encoding="utf-8") == "saved session"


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
    assert client.verified_account == AccountIdentity("7", "test_user")
    assert api.method_calls == []


def test_unsaved_session_leaves_no_verified_account(client: InstagramClient, api: MagicMock) -> None:
    api.dump_settings.side_effect = PermissionError("read-only")
    with pytest.raises(PermissionError):
        client.login()
    assert_no_verified_account(client)


def test_rejected_login_is_not_saved(client: InstagramClient, api: MagicMock) -> None:
    api.login.side_effect = None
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
