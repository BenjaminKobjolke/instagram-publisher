"""Which commands still work while it is unclear whose posts the database holds."""

from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from statistics_api_supplier import StatisticsApiClient

from instagram_publisher.cli import main
from tests.helpers import LEGACY_DATABASE, OTHER_ACCOUNT, TEST_ACCOUNT, make_files, make_post, open_store, run_sql


@pytest.fixture(autouse=True)
def db_path(set_env: Callable[[], Path], monkeypatch: pytest.MonkeyPatch) -> Path:
    path = set_env()
    monkeypatch.setenv("IGP_STATISTICS_API_URL", "http://api.test")
    monkeypatch.setenv("IGP_STATISTICS_API_KEY", "supplier-secret")
    return path


@pytest.fixture(autouse=True)
def client(cli_client: MagicMock) -> MagicMock:
    cli_client.post.return_value = "NEW"
    return cli_client


@pytest.fixture(autouse=True)
def submit_run() -> Iterator[MagicMock]:
    with patch.object(StatisticsApiClient, "submit_run", autospec=True) as sent:
        yield sent


@pytest.mark.parametrize("command", ["publish", "publish --dry-run", "publish link", "sync", "stats", "submit"])
def test_unlinked_posts_stop_the_command(
    command: str,
    images: Path,
    db_path: Path,
    client: MagicMock,
    submit_run: MagicMock,
    capsys: pytest.CaptureFixture[str],
) -> None:
    run_sql(db_path, LEGACY_DATABASE)
    make_files(images, "1.jpg")
    arguments = {
        "publish": ["publish", str(images), "--as", "story"],
        "publish --dry-run": ["publish", str(images), "--as", "story", "--dry-run"],
        "publish link": ["publish", "https://www.instagram.com/reel/CODE/", "--as", "repost"],
    }
    with patch.object(StatisticsApiClient, "report_error", autospec=True) as report_error:
        assert main(arguments.get(command, [command])) == 1
    assert report_error.call_count == (1 if command in ("sync", "stats") else 0)
    captured = capsys.readouterr()
    assert captured.out == ""
    message = report_error.call_args.args[-1] if command == "stats" else captured.err
    assert "'old_name', 'Other_User'" in message
    assert "start.bat link-history --from" in message
    client.login.assert_not_called()
    client.post.assert_not_called()
    client.repost.assert_not_called()
    submit_run.assert_not_called()


def test_recovery_commands_work_until_every_name_is_linked(
    db_path: Path, monkeypatch: pytest.MonkeyPatch, client: MagicMock, submit_run: MagicMock
) -> None:
    run_sql(db_path, LEGACY_DATABASE)
    for account, old_name in ((TEST_ACCOUNT, "old_name"), (OTHER_ACCOUNT, "other_user")):
        assert main(["submit"]) == 1
        monkeypatch.setenv("IG_USERNAME", account.username)
        client.verified_account = account
        assert main(["stats", "--offline"]) == 1
        assert main(["login"]) == 0
        assert main(["stats", "--offline"]) == 0
        assert main(["link-history", "--from", old_name, "--apply"]) == 0
    submit_run.assert_not_called()
    assert main(["submit"]) == 0
    submit_run.assert_called_once()


@pytest.mark.parametrize("command", ["publish --dry-run", "submit"])
def test_offline_commands_need_a_confirmed_name(
    command: str, images: Path, db_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with open_store(db_path) as store:
        store.add_post(make_post())
    monkeypatch.setenv("IG_USERNAME", "new_name")
    make_files(images, "1.jpg")
    name, *options = command.split()
    assert main([name, str(images), "--as", "story", *options] if options else [name]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "'new_name' has not been confirmed yet. Run `start.bat login` once" in captured.err


def test_publish_confirms_a_new_name_itself(
    images: Path, db_path: Path, monkeypatch: pytest.MonkeyPatch, client: MagicMock, capsys: pytest.CaptureFixture[str]
) -> None:
    make_files(images, "1.jpg")
    assert main(["publish", str(images), "--as", "story"]) == 0
    monkeypatch.setenv("IG_USERNAME", "new_name")
    client.verified_account = replace(TEST_ACCOUNT, username="new_name")
    assert main(["publish", str(images), "--as", "story"]) == 0
    assert main(["publish", str(images), "--as", "story", "--dry-run"]) == 0
    assert capsys.readouterr().out.splitlines() == ["posted  1.jpg", "skip  1.jpg", "skip  1.jpg"]
    client.post.assert_called_once()
