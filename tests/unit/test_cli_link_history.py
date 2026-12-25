from collections.abc import Callable, Iterator
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from instagram_publisher.cli import main
from instagram_publisher.models import AccountIdentity
from instagram_publisher.store import PostStore
from tests.helpers import LEGACY_DATABASE, query, run_sql

LINKED = "SELECT COUNT(account_id) FROM posts"


@pytest.fixture(autouse=True)
def db_path(set_env: Callable[[], Path], monkeypatch: pytest.MonkeyPatch) -> Path:
    path = set_env()
    monkeypatch.setenv("IG_USERNAME", "New_Name")
    monkeypatch.setenv("IGP_STATISTICS_API_URL", "http://api.test")
    monkeypatch.setenv("IGP_STATISTICS_API_KEY", "supplier-secret")
    run_sql(path, LEGACY_DATABASE + "UPDATE posts SET account = 'OLD_NAME' WHERE media_id = 'EXPIRED';")
    return path


@pytest.fixture(autouse=True)
def services() -> Iterator[list[MagicMock]]:
    """Neither client may be created, even when both are configured."""
    with (
        patch("instagram_publisher.cli.InstagramClient", autospec=True) as client,
        patch("instagram_publisher.cli.Submitter", autospec=True) as submitter,
    ):
        yield [client, submitter]
        client.assert_not_called()
        submitter.assert_not_called()


@pytest.fixture
def verified(db_path: Path) -> None:
    with PostStore(db_path) as store:
        store.history.register(AccountIdentity("7", "new_name"))


def test_help_describes_the_options(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as error:
        main(["link-history", "--help"])
    assert error.value.code == 0
    output = capsys.readouterr().out
    assert "--from OLD_NAME" in output
    assert "--apply" in output


def test_source_is_required(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as error:
        main(["link-history", "--apply"])
    assert error.value.code == 2
    assert "required: --from" in capsys.readouterr().err


@pytest.mark.usefixtures("verified")
def test_preview_then_apply_then_repeat(db_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    command = ["link-history", "--from", "old_name"]
    names = ["from  old_name  (stored as 'old_name', 'OLD_NAME')", "to    new_name  (account number 7)"]
    assert main(command) == 0
    assert capsys.readouterr().out.splitlines() == [*names, "3 posts to link, nothing changed yet. Add --apply to link"]
    assert query(db_path, LINKED) == [(0,)]
    for count in (3, 0):
        assert main([*command, "--apply"]) == 0
        assert capsys.readouterr().out.splitlines() == [*names, f"{count} posts linked"]
        assert query(db_path, LINKED) == [(3,)]


@pytest.mark.parametrize("options", [[], ["--apply"]])
def test_unverified_account_returns_one(options: list[str], db_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["link-history", "--from", "old_name", *options]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "start.bat login" in captured.err
    assert query(db_path, LINKED) == [(0,)]


@pytest.mark.usefixtures("verified")
def test_unknown_source_returns_one(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["link-history", "--from", "missing", "--apply"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "No posts are stored under 'missing'" in captured.err
