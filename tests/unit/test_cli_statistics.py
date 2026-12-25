"""The sync, listen and submit commands with a stand-in for Instagram and for the statistics API."""

import time
from collections.abc import Callable, Iterator
from pathlib import Path
from unittest.mock import MagicMock, call, create_autospec, patch

import pytest

from instagram_publisher.cli import main
from instagram_publisher.errors import InstagramError, SubmitError
from instagram_publisher.models import InstagramRun, RunDay, StoryCounts
from instagram_publisher.submitter import Submitter
from tests.helpers import make_post, open_store, query


@pytest.fixture(autouse=True)
def db_path(set_env: Callable[[], Path]) -> Path:
    return set_env()


@pytest.fixture
def client(cli_client: MagicMock) -> MagicMock:
    return cli_client


@pytest.fixture
def live_stories(db_path: Path, client: MagicMock) -> None:
    """Two stories that Instagram still counts, without replies."""
    client.story_replies.return_value = []
    client.story_counts.return_value = StoryCounts(views=3, likes=1)
    with open_store(db_path) as store:
        for media_id in ("1", "2"):
            store.add_post(make_post(media_id, posted_at=int(time.time())))


@pytest.mark.usefixtures("live_stories")
def test_sync_prints_the_number_of_updated_media(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["sync"]) == 0
    assert capsys.readouterr().out == "2 media updated, 0 failed\n"


@pytest.mark.usefixtures("live_stories")
def test_partly_failed_sync_returns_one(client: MagicMock, capsys: pytest.CaptureFixture[str]) -> None:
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


@pytest.mark.usefixtures("client")
def test_sync_submits_once(submitter: MagicMock, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["sync"]) == 0
    assert capsys.readouterr().out == "0 media updated, 0 failed\n0 posts and 2 days submitted\n"
    assert submitter.mock_calls == [call.submit()]


@pytest.mark.usefixtures("live_stories")
def test_partly_failed_sync_is_reported_after_the_submit(
    submitter: MagicMock, client: MagicMock, capsys: pytest.CaptureFixture[str]
) -> None:
    client.story_counts.side_effect = [InstagramError("gone"), StoryCounts(views=3, likes=1)]
    assert main(["sync"]) == 1
    assert capsys.readouterr().out == "1 media updated, 1 failed\n0 posts and 2 days submitted\n"
    # The stored run clears the error, so the report has to follow it.
    assert submitter.mock_calls == [
        call.submit(),
        call.report_error("1 of 2 stories and posts could not be updated"),
    ]


def test_sync_without_a_login_is_reported_and_not_submitted(
    submitter: MagicMock, client: MagicMock, capsys: pytest.CaptureFixture[str]
) -> None:
    client.login.side_effect = InstagramError("IG_PASSWORD is wrong")
    assert main(["sync"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "IG_PASSWORD is wrong" in captured.err
    assert submitter.mock_calls == [call.report_error("IG_PASSWORD is wrong")]


@pytest.mark.parametrize("failed", [0, 1])
@pytest.mark.usefixtures("live_stories")
def test_failed_submit_after_a_sync_keeps_the_figures(
    failed: int, submitter: MagicMock, client: MagicMock, db_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    counts = StoryCounts(views=3, likes=1)
    client.story_counts.side_effect = [InstagramError("gone") if failed else counts, counts]
    submitter.submit.side_effect = SubmitError("API down")
    assert main(["sync"]) == 1
    captured = capsys.readouterr()
    assert captured.out == f"{2 - failed} media updated, {failed} failed\n"
    assert "API down" in captured.err
    assert query(db_path, "SELECT views, likes FROM totals") == [(3, 1)] * (2 - failed)
    reports = [call.report_error("1 of 2 stories and posts could not be updated")] if failed else []
    assert submitter.mock_calls == [call.submit(), *reports]
