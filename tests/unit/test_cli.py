import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock, create_autospec, patch

import pytest

from instagram_publisher.cli import main
from instagram_publisher.errors import InstagramError
from instagram_publisher.instagram_client import InstagramClient
from instagram_publisher.models import InstagramRun, PostKind, RunDay, StoryCounts
from instagram_publisher.store import PostStore
from instagram_publisher.submitter import Submitter
from tests.helpers import TEST_ACCOUNT, make_files, make_post, open_store, query, run_sql

ACCOUNTS = "SELECT account_id, username FROM accounts"


@pytest.fixture(autouse=True)
def db_path(set_env: Callable[[], Path]) -> Path:
    return set_env()


def test_import_has_no_side_effects(tmp_path: Path) -> None:
    result = subprocess.run(
        [sys.executable, "-c", "import instagram_publisher.cli"],
        capture_output=True,
        timeout=30,
        check=True,
        cwd=tmp_path,
    )
    assert result.stdout + result.stderr == b""
    assert list(tmp_path.iterdir()) == []


def test_help_lists_the_commands(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as error:
        main(["--help"])
    assert error.value.code == 0
    assert "{stats,login,link-history,publish,repost,sync,listen,submit}" in capsys.readouterr().out


@pytest.mark.parametrize("argv", [[], ["nope"]])
def test_other_commands_are_not_available(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as error:
        main(argv)
    assert error.value.code == 2


@pytest.fixture
def client() -> Iterator[MagicMock]:
    """The client the CLI opens; nothing in these tests reaches Instagram."""
    opened: MagicMock = create_autospec(InstagramClient, instance=True)
    opened.__enter__.return_value = opened
    opened.__exit__.return_value = None
    opened.login.return_value = "Test_User"
    opened.verified_account = replace(TEST_ACCOUNT, username="Test_User")
    with patch("instagram_publisher.cli.InstagramClient", autospec=True, return_value=opened):
        yield opened


@pytest.mark.parametrize(("argv", "code"), [(["login"], ""), (["login", "--code", "012345"], "012345")])
def test_login_passes_the_code_and_prints_the_user_name(
    argv: list[str], code: str, client: MagicMock, db_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(argv) == 0
    assert capsys.readouterr().out == "logged in as Test_User\n"
    assert client.login.call_args.args[0] == code
    assert query(db_path, ACCOUNTS) == [("7", "test_user")]


def test_login_failure_returns_one_and_registers_nothing(
    client: MagicMock, db_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    client.login.side_effect = InstagramError("IG_PASSWORD is wrong")
    with patch.object(PostStore, "__exit__", autospec=True, side_effect=PostStore.__exit__) as closed:
        assert main(["login"]) == 1
    closed.assert_called_once()
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "IG_PASSWORD is wrong" in captured.err
    assert query(db_path, ACCOUNTS) == []


def test_login_with_an_unknown_database_does_not_contact_instagram(client: MagicMock, db_path: Path) -> None:
    run_sql(db_path, "CREATE TABLE notes (text TEXT);")
    assert main(["login"]) == 1
    client.login.assert_not_called()


def test_login_that_cannot_be_registered_returns_one(
    client: MagicMock, db_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with PostStore(db_path):
        pass
    run_sql(db_path, "CREATE TRIGGER fail BEFORE INSERT ON accounts BEGIN SELECT RAISE(ABORT, 'broken'); END;")
    assert main(["login"]) == 1
    assert capsys.readouterr().out == ""


def test_login_asks_for_a_challenge_code_on_the_terminal(client: MagicMock) -> None:
    client.login.side_effect = lambda code, ask_code: ask_code("Code: ")
    with patch("builtins.input", return_value=" 012345 ") as asked:
        assert main(["login"]) == 0
    asked.assert_called_once_with("Code: ")


def test_login_without_a_terminal_returns_one(client: MagicMock, capsys: pytest.CaptureFixture[str]) -> None:
    client.login.side_effect = lambda code, ask_code: ask_code("Code: ")
    with patch("builtins.input", side_effect=EOFError):
        assert main(["login"]) == 1
    assert "No code was entered" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("arguments", "message"),
    [
        ([], "required: path"),
        (["x.jpg", "--as", "reel"], "invalid choice: 'reel'"),
        (["x.jpg", "--caption", "Hello"], "--caption needs --as post"),
        (["x.jpg", "--as", "story", "--caption", ""], "--caption needs --as post"),
    ],
)
def test_publish_rejects_invalid_arguments(
    arguments: list[str], message: str, client: MagicMock, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as error:
        main(["publish", *arguments])
    assert error.value.code == 2
    assert message in capsys.readouterr().err
    client.login.assert_not_called()


def test_dry_run_lists_the_files_without_login(
    images: Path, shrink: MagicMock, client: MagicMock, capsys: pytest.CaptureFixture[str]
) -> None:
    (images / "1.jpg").write_bytes(b"image")
    for name in ("2.mp4", "3.mp4"):
        (images / name).write_bytes(b"too large")
    assert main(["publish", str(images), "--dry-run"]) == 0
    assert capsys.readouterr().out.splitlines() == ["post  1.jpg", "post  2.mp4  (will be shrunk)", "skip  3.mp4"]
    shrink.assert_not_called()
    client.login.assert_not_called()
    client.post.assert_not_called()


def test_dry_run_shows_the_start_of_each_caption_on_one_line(
    images: Path, client: MagicMock, capsys: pytest.CaptureFixture[str]
) -> None:
    make_files(images, "1.jpg", "2.jpg")
    (images / "1.txt").write_text("First line\nsecond line " + "x" * 40, encoding="utf-8")
    assert main(["publish", str(images), "--as", "post", "--caption", "Hello 😂", "--dry-run"]) == 0
    assert capsys.readouterr().out.splitlines() == [
        "post  1.jpg  First line second line xxxxxxxxxxxxxxxxx",
        "post  2.jpg  Hello 😂",
    ]
    client.login.assert_not_called()


@pytest.mark.parametrize(
    ("options", "kind", "caption"),
    [([], PostKind.STORY, ""), (["--as", "post", "--caption", "Hello"], PostKind.POST, "Hello")],
)
def test_publish_prints_each_post(
    options: list[str],
    kind: PostKind,
    caption: str,
    images: Path,
    client: MagicMock,
    capsys: pytest.CaptureFixture[str],
) -> None:
    make_files(images, "1.jpg", "2.jpg")
    client.post.side_effect = ["11", "12"]
    assert main(["publish", str(images), *options]) == 0
    assert capsys.readouterr().out.splitlines() == ["posted  1.jpg", "posted  2.jpg"]
    client.login.assert_called_once_with()
    uploads = [call.args[0] for call in client.post.call_args_list]
    assert [(upload.path.name, upload.kind, upload.caption) for upload in uploads] == [
        ("1.jpg", kind, caption),
        ("2.jpg", kind, caption),
    ]


def test_failed_publish_returns_one_and_keeps_the_earlier_lines(
    images: Path, client: MagicMock, capsys: pytest.CaptureFixture[str]
) -> None:
    make_files(images, "1.jpg", "2.jpg")
    client.post.side_effect = ["11", InstagramError("no answer")]
    assert main(["publish", str(images)]) == 1
    captured = capsys.readouterr()
    assert captured.out == "posted  1.jpg\n"
    assert "Stopped at 2.jpg: no answer" in captured.err


@pytest.mark.parametrize(
    ("path", "failure", "message"),
    [
        ("jamesclear", {}, "Not a link to an Instagram post or Reel"),
        ("reel/CODE", {"login.side_effect": InstagramError("IG_PASSWORD is wrong")}, "IG_PASSWORD is wrong"),
        ("reel/CODE", {"repost.side_effect": InstagramError("MediaNotFound")}, "MediaNotFound"),
    ],
)
def test_failed_repost_returns_one(
    path: str,
    failure: dict[str, object],
    message: str,
    client: MagicMock,
    capsys: pytest.CaptureFixture[str],
) -> None:
    client.configure_mock(**failure)
    assert main(["repost", f"https://www.instagram.com/{path}/"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert message in captured.err
    assert client.login.called == (path != "jamesclear")


@pytest.fixture
def live_stories(db_path: Path) -> None:
    with open_store(db_path) as store:
        for media_id in ("1", "2"):
            store.add_post(make_post(media_id, posted_at=int(time.time())))


@pytest.mark.usefixtures("live_stories")
def test_sync_prints_the_number_of_updated_media(client: MagicMock, capsys: pytest.CaptureFixture[str]) -> None:
    client.story_replies.return_value = []
    client.story_counts.return_value = StoryCounts(views=3, likes=1)
    assert main(["sync"]) == 0
    assert capsys.readouterr().out == "2 media updated, 0 failed\n"


@pytest.mark.usefixtures("live_stories")
def test_partly_failed_sync_returns_one(client: MagicMock, capsys: pytest.CaptureFixture[str]) -> None:
    client.story_replies.return_value = []
    client.story_counts.side_effect = [InstagramError("gone"), StoryCounts(views=3, likes=1)]
    assert main(["sync"]) == 1
    assert capsys.readouterr().out == "1 media updated, 1 failed\n"


def test_sync_without_a_login_returns_one(client: MagicMock, capsys: pytest.CaptureFixture[str]) -> None:
    client.login.side_effect = InstagramError("IG_PASSWORD is wrong")
    assert main(["sync"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "IG_PASSWORD is wrong" in captured.err


def test_listen_stops_cleanly_on_ctrl_c(
    client: MagicMock, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("LOG_LEVEL", "INFO")
    client.login.side_effect = KeyboardInterrupt
    assert main(["listen"]) == 0
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Stopped" in captured.err
    client.__exit__.assert_called_once()


def test_submit_without_settings_names_both_variables(client: MagicMock, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["submit"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "IGP_STATISTICS_API_URL and IGP_STATISTICS_API_KEY are not set" in captured.err


@pytest.fixture
def submitter(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    """The submitter the CLI creates with complete settings; nothing is sent."""
    monkeypatch.setenv("IGP_STATISTICS_API_URL", "http://api.test")
    monkeypatch.setenv("IGP_STATISTICS_API_KEY", "supplier-secret")
    created: MagicMock = create_autospec(Submitter, instance=True)
    days = [RunDay("2027-01-14", 0, 0, 0), RunDay("2027-01-15", 1, 0, 0)]
    created.submit.return_value = InstagramRun("2027-01-15T08:00:00+00:00", [], days)
    with patch("instagram_publisher.cli.Submitter", autospec=True, return_value=created):
        yield created


def test_submit_prints_the_counts_without_contacting_instagram(
    submitter: MagicMock, client: MagicMock, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["submit"]) == 0
    assert capsys.readouterr().out == "0 posts and 2 days submitted\n"
    client.__enter__.assert_not_called()


def test_listen_submits_with_complete_settings(submitter: MagicMock, client: MagicMock) -> None:
    with patch("instagram_publisher.collector.time.sleep", side_effect=KeyboardInterrupt):
        assert main(["listen"]) == 0
    submitter.submit.assert_called_once_with()


def test_sync_does_not_submit(submitter: MagicMock, client: MagicMock) -> None:
    assert main(["sync"]) == 0
    submitter.submit.assert_not_called()
