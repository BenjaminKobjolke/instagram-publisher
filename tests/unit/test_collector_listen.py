import json
import time
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock, call, patch

import pytest
from statistics_api_supplier import StatisticsApiClient, SupplierConfig

from instagram_publisher.app_logger import AppLogger
from instagram_publisher.collector import Collector
from instagram_publisher.constants import (
    MAX_WAIT_SECONDS,
    POLL_SECONDS,
    SUBMIT_SECONDS,
)
from instagram_publisher.errors import InstagramError, SubmitError
from instagram_publisher.models import InstagramRun, PostKind, Totals
from instagram_publisher.settings import Settings
from instagram_publisher.store import PostStore
from instagram_publisher.submitter import Submitter
from tests.helpers import NOW, TEST_ACCOUNT, UNLINK_POSTS, add_media, newest, run_sql, saved_totals

pytestmark = pytest.mark.usefixtures("clock")


@pytest.fixture
def sleep(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    mock = MagicMock(spec=time.sleep, return_value=None)
    monkeypatch.setattr("instagram_publisher.collector.time.sleep", mock)
    return mock


@pytest.fixture
def submitter() -> MagicMock:
    mock = MagicMock(spec=Submitter)
    mock.submit.return_value = InstagramRun("2027-01-15T08:00:00+00:00", [], [])
    return mock


@pytest.fixture
def waited(monkeypatch: pytest.MonkeyPatch, sleep: MagicMock) -> list[int]:
    """The seconds waited so far; the clock moves only while the collector waits."""
    seconds = [0]

    def wait(duration: int) -> None:
        seconds[0] += duration

    sleep.side_effect = wait
    monkeypatch.setattr("instagram_publisher.collector.time.monotonic", lambda: 1000.0 + seconds[0])
    return seconds


def test_listen_waits_and_syncs_again_after_an_instagram_error(
    collector: Collector, client: MagicMock, store: PostStore, sleep: MagicMock, capsys: pytest.CaptureFixture[str]
) -> None:
    AppLogger.configure("INFO")
    add_media(store, "1")
    client.login.side_effect = [InstagramError("no answer"), "test_user", KeyboardInterrupt]
    with pytest.raises(KeyboardInterrupt):
        collector.listen()
    assert saved_totals(store) == {"1": Totals(3, 1, 0)}
    # One full wait after the failed round and one after the successful round.
    assert sleep.mock_calls == [call(MAX_WAIT_SECONDS)] * (2 * POLL_SECONDS // MAX_WAIT_SECONDS)
    log = capsys.readouterr().err
    assert "Not synced, next attempt in 15 minutes" in log
    assert "no answer" in log
    assert '"synced": 1, "failed": 0, "followers": 1284' in log


def test_listen_can_be_interrupted_while_it_waits(collector: Collector, client: MagicMock, sleep: MagicMock) -> None:
    sleep.side_effect = KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        collector.listen()
    client.login.assert_called_once_with()


def test_listen_submits_after_the_first_sync_and_then_hourly(
    client: MagicMock, store: PostStore, settings: Settings, submitter: MagicMock, sleep: MagicMock, waited: list[int]
) -> None:
    submitted: list[tuple[int, int]] = []
    result = submitter.submit.return_value

    def submit() -> InstagramRun:
        submitted.append((waited[0], client.login.call_count))
        assert isinstance(result, InstagramRun)
        return result

    submitter.submit.side_effect = submit
    client.login.side_effect = ["test_user"] * 9 + [KeyboardInterrupt]
    with pytest.raises(KeyboardInterrupt):
        Collector(client, store, settings, submitter).listen()
    assert [seconds for seconds, _ in submitted] == [0, SUBMIT_SECONDS, 2 * SUBMIT_SECONDS]
    assert submitted[0][1] == 1
    assert client.follower_count.call_count == 9
    # Submitting does not lengthen the single waits, between which Windows delivers Ctrl-C.
    assert {wait.args for wait in sleep.call_args_list} == {(MAX_WAIT_SECONDS,)}


@pytest.mark.usefixtures("waited")
def test_failed_submit_does_not_stop_listen(
    client: MagicMock, store: PostStore, settings: Settings, submitter: MagicMock, capsys: pytest.CaptureFixture[str]
) -> None:
    AppLogger.configure("INFO")
    submitter.submit.side_effect = SubmitError("API down")
    client.login.side_effect = ["test_user", "test_user", KeyboardInterrupt]
    with pytest.raises(KeyboardInterrupt):
        Collector(client, store, settings, submitter).listen()
    # Not repeated before the hour is over.
    submitter.submit.assert_called_once_with()
    assert client.login.call_count == 3
    log = capsys.readouterr().err
    assert "API down" in log
    assert "Statistics submitted" not in log


@pytest.mark.usefixtures("waited")
def test_listen_without_a_submitter_says_so_once(
    collector: Collector, client: MagicMock, capsys: pytest.CaptureFixture[str]
) -> None:
    AppLogger.configure("INFO")
    client.login.side_effect = ["test_user", "test_user", KeyboardInterrupt]
    with pytest.raises(KeyboardInterrupt):
        collector.listen()
    log = capsys.readouterr().err
    assert log.count("nothing will be submitted") == 1
    assert "Statistics submitted" not in log


def test_listen_continues_once_the_posts_are_linked(
    collector: Collector,
    client: MagicMock,
    store: PostStore,
    waited: list[int],
    sleep: MagicMock,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    AppLogger.configure("WARNING")
    add_media(store, "1")
    run_sql(tmp_path / "store.sqlite3", UNLINK_POSTS)
    wait = sleep.side_effect

    def link_during_the_first_wait(duration: int) -> None:
        if not waited[0]:
            store.history.link("test_user", "test_user")
        wait(duration)

    sleep.side_effect = link_during_the_first_wait
    client.login.side_effect = ["test_user", KeyboardInterrupt]
    with pytest.raises(KeyboardInterrupt):
        collector.listen()
    assert saved_totals(store) == {"1": Totals(3, 1, 0)}
    log = capsys.readouterr().err
    assert log.count("Not synced, next attempt in 15 minutes") == 1
    assert "start.bat link-history" in log


@pytest.mark.usefixtures("waited")
def test_first_submit_uses_the_account_that_the_first_sync_confirmed(
    client: MagicMock, store: PostStore, settings: Settings
) -> None:
    add_media(store, "1")
    renamed = replace(settings, username="new_name")
    client.verified_account = replace(TEST_ACCOUNT, username="new_name")
    client.login.side_effect = ["new_name", KeyboardInterrupt]
    submitter = Submitter(SupplierConfig("http://api.test", "key"), store, renamed.username)
    with pytest.raises(SubmitError, match="'new_name' has not been confirmed yet"):
        submitter.submit()
    with (
        patch("instagram_publisher.submitter.fetched_at_now", return_value="2027-01-15T10:00:00+00:00"),
        patch.object(StatisticsApiClient, "submit_run") as sent,
        pytest.raises(KeyboardInterrupt),
    ):
        Collector(client, store, renamed, submitter).listen()
    (body,) = sent.call_args.args
    assert [post["media_id"] for post in json.loads(body)["posts"]] == ["1"]


@pytest.mark.usefixtures("waited")
def test_login_failure_reports_without_submitting_until_recovery(
    client: MagicMock, store: PostStore, settings: Settings, submitter: MagicMock
) -> None:
    # Four syncs per hour: the first hour fails, the second one works.
    client.login.side_effect = [InstagramError("no answer")] * 4 + ["test_user"] * 4 + [KeyboardInterrupt]
    with pytest.raises(KeyboardInterrupt):
        Collector(client, store, settings, submitter).listen()
    assert submitter.mock_calls == [call.report_error("no answer"), call.submit()]


@pytest.mark.usefixtures("waited")
def test_follower_failure_is_reported_separately_and_listen_recovers(
    client: MagicMock, store: PostStore, settings: Settings, submitter: MagicMock
) -> None:
    client.follower_count.side_effect = [InstagramError("unavailable"), 0, KeyboardInterrupt]
    with pytest.raises(KeyboardInterrupt):
        Collector(client, store, settings, submitter).listen()
    assert submitter.mock_calls == [call.submit(), call.report_error("Follower count could not be updated")]
    latest = store.latest_followers(TEST_ACCOUNT.account_id)
    assert latest is not None and latest.followers == 0


def test_listen_submits_on_schedule_after_post_insights_fail(
    client: MagicMock,
    store: PostStore,
    settings: Settings,
    submitter: MagicMock,
    clock: MagicMock,
    waited: list[int],
) -> None:
    add_media(store, "11", PostKind.POST)
    clock.side_effect = lambda: NOW + waited[0]
    client.newest_posts.return_value = newest({"11": Totals(7, 5, 4)})
    client.post_insights.side_effect = InstagramError("private error text")
    client.login.side_effect = ["test_user"] * 5 + [KeyboardInterrupt]
    submitted_at: list[int] = []
    run = submitter.submit.return_value

    def submit() -> InstagramRun:
        submitted_at.append(waited[0])
        assert saved_totals(store) == {"11": Totals(7, 5, 4)}
        assert isinstance(run, InstagramRun)
        return run

    submitter.submit.side_effect = submit
    with pytest.raises(KeyboardInterrupt):
        Collector(client, store, settings, submitter).listen()
    assert submitted_at == [0, SUBMIT_SECONDS]
    assert client.post_insights.call_args_list == [call("11"), call("11")]
    assert store.insights.last_attempt("11") == NOW + SUBMIT_SECONDS
    submitter.report_error.assert_not_called()


@pytest.mark.usefixtures("waited")
def test_media_that_were_not_updated_are_reported(
    client: MagicMock, store: PostStore, settings: Settings, submitter: MagicMock
) -> None:
    add_media(store, "1")
    client.story_counts.side_effect = InstagramError("gone")
    client.login.side_effect = ["test_user", KeyboardInterrupt]
    with pytest.raises(KeyboardInterrupt):
        Collector(client, store, settings, submitter).listen()
    submitter.report_error.assert_called_once_with("1 of 1 stories and posts could not be updated")
