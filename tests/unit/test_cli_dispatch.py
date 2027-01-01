"""Characterize which resources the CLI owns for each dispatch path."""

from collections.abc import Callable, Iterator
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

import pytest

from instagram_publisher import cli
from instagram_publisher.constants import ENV_STATISTICS_API_KEY, ENV_STATISTICS_API_URL
from instagram_publisher.errors import InstagramError
from instagram_publisher.models import InstagramRun
from instagram_publisher.store import PostStore
from tests.helpers import LEGACY_DATABASE, open_store, run_sql


@pytest.fixture
def db_path(set_env: Callable[[], Path]) -> Path:
    return set_env()


@pytest.fixture
def submitter_factory(db_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    monkeypatch.setenv(ENV_STATISTICS_API_URL, "https://statistics.example.invalid")
    monkeypatch.setenv(ENV_STATISTICS_API_KEY, "test-key")
    with patch.object(cli, "Submitter", autospec=True) as factory:
        factory.return_value.submit.return_value = InstagramRun("2027-01-01T00:00:00Z", [], [])
        yield factory


@pytest.mark.parametrize("command", [["stats", "--offline"], ["link-history", "--from", "old_name"]])
def test_offline_commands_use_only_the_store(db_path: Path, submitter_factory: MagicMock, command: list[str]) -> None:
    run_sql(db_path, LEGACY_DATABASE)
    with open_store(db_path):
        pass

    with (
        patch.object(cli, "InstagramClient", autospec=True) as client_factory,
        patch.object(PostStore, "__exit__", autospec=True, side_effect=PostStore.__exit__) as close_store,
    ):
        assert cli.main(command) == cli.EXIT_OK

    close_store.assert_called_once()
    client_factory.assert_not_called()
    submitter_factory.assert_not_called()


def test_submit_builds_the_submitter_without_instagram(submitter_factory: MagicMock) -> None:
    with patch.object(cli, "InstagramClient", autospec=True) as client_factory:
        assert cli.main(["submit"]) == cli.EXIT_OK

    submitter_factory.return_value.submit.assert_called_once_with()
    client_factory.assert_not_called()


@pytest.mark.usefixtures("db_path")
def test_collection_downloads_open_instagram_without_the_store(cli_client: MagicMock, tmp_path: Path) -> None:
    with (
        patch.object(cli, "PostStore", autospec=True) as store_factory,
        patch.object(cli, "CollectionSync", autospec=True) as collection_sync,
    ):
        collection_sync.return_value.sync.return_value = None
        assert cli.main(["sync-collections", str(tmp_path)]) == cli.EXIT_OK

    store_factory.assert_not_called()
    cli_client.__enter__.assert_called_once_with()
    cli_client.__exit__.assert_called_once_with(None, None, None)


@pytest.mark.parametrize(
    ("error", "status"),
    [
        pytest.param(None, cli.EXIT_OK, id="success"),
        pytest.param(InstagramError("login failed"), cli.EXIT_FAILED, id="expected-failure"),
        pytest.param(KeyboardInterrupt(), cli.EXIT_INTERRUPTED, id="interruption"),
    ],
)
@pytest.mark.usefixtures("db_path")
def test_online_dispatch_closes_the_client_before_the_store(
    cli_client: MagicMock, error: BaseException | None, status: int
) -> None:
    cli_client.login.side_effect = error
    with (
        patch.object(PostStore, "__enter__", autospec=True, side_effect=PostStore.__enter__) as open_store_context,
        patch.object(PostStore, "__exit__", autospec=True, side_effect=PostStore.__exit__) as close_store,
    ):
        lifecycle = Mock(spec=["open_store", "open_client", "close_client", "close_store"])
        lifecycle.attach_mock(open_store_context, "open_store")
        lifecycle.attach_mock(cli_client.__enter__, "open_client")
        lifecycle.attach_mock(cli_client.__exit__, "close_client")
        lifecycle.attach_mock(close_store, "close_store")

        assert cli.main(["login"]) == status

    assert [call[0] for call in lifecycle.mock_calls] == ["open_store", "open_client", "close_client", "close_store"]
