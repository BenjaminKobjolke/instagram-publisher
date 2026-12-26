"""Command-line output and exit codes for saved-collection downloads."""

from collections.abc import Callable, Iterator
from pathlib import Path
from unittest.mock import ANY, MagicMock, patch

import pytest

from instagram_publisher import cli
from instagram_publisher.collection_sync import CollectionSync
from instagram_publisher.errors import InstagramError
from instagram_publisher.models import DownloadResult


@pytest.fixture
def collection_sync(cli_client: MagicMock) -> Iterator[MagicMock]:
    sync = MagicMock(spec=CollectionSync)
    with patch.object(cli, "CollectionSync", autospec=True, return_value=sync):
        yield sync


@pytest.mark.parametrize(("failed", "exit_code"), [(0, 0), (1, 1)])
def test_sync_collections_prints_downloads_and_totals(
    collection_sync: MagicMock,
    set_env: Callable[[], Path],
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    failed: int,
    exit_code: int,
) -> None:
    db_path = set_env()
    parent = tmp_path / "Saved collections"

    def sync(path: Path, limit: int, report: Callable[[Path], None]) -> DownloadResult:
        assert path == parent
        assert limit == 5
        report(path / "Recipes" / "20261226_jamesclear [DhHpkwuNMXD].mp4")
        return DownloadResult(collection="Recipes", downloaded=1, failed=failed, limit_reached=False)

    collection_sync.sync.side_effect = sync
    assert cli.main(["sync-collections", str(parent)]) == exit_code
    assert capsys.readouterr().out.splitlines() == [
        "downloaded  Recipes  20261226_jamesclear [DhHpkwuNMXD].mp4",
        f"Recipes: 1 posts downloaded, {failed} failed",
    ]
    assert not db_path.exists()


def test_sync_collections_passes_explicit_limit_and_reports_when_reached(
    collection_sync: MagicMock, set_env: Callable[[], Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    set_env()
    collection_sync.sync.return_value = DownloadResult("Travel", 1, 0, True)

    assert cli.main(["sync-collections", str(tmp_path), "--limit", "1"]) == 0
    collection_sync.sync.assert_called_once_with(tmp_path, 1, ANY)
    assert capsys.readouterr().out == "Travel: 1 posts downloaded, 0 failed, limit reached\n"


def test_sync_collections_reports_no_collections(
    collection_sync: MagicMock, set_env: Callable[[], Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    set_env()
    collection_sync.sync.return_value = None

    assert cli.main(["sync-collections", str(tmp_path)]) == 0
    assert capsys.readouterr().out == "no collections found\n"


@pytest.mark.parametrize("value", ["0", "-1", "x", "1.5"])
def test_sync_collections_rejects_invalid_limit(
    value: str, collection_sync: MagicMock, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with pytest.raises(SystemExit) as error:
        cli.main(["sync-collections", str(tmp_path), "--limit", value])

    assert error.value.code == 2
    assert "argument --limit:" in capsys.readouterr().err
    collection_sync.sync.assert_not_called()


def test_sync_collections_help_describes_one_collection_per_run(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as error:
        cli.main(["sync-collections", "--help"])

    assert error.value.code == 0
    output = capsys.readouterr().out
    assert "one saved collection per run" in output
    assert "--limit" in output


def test_sync_collections_list_error_returns_one(
    collection_sync: MagicMock, set_env: Callable[[], Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    set_env()
    collection_sync.sync.side_effect = InstagramError("Instagram sent no usable collection list")

    assert cli.main(["sync-collections", str(tmp_path)]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Instagram sent no usable collection list" in captured.err


def test_sync_collections_requires_a_path(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as error:
        cli.main(["sync-collections"])

    assert error.value.code == 2
    assert "required: path" in capsys.readouterr().err
