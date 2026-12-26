"""Command-line output and exit codes for saved-collection downloads."""

from collections.abc import Callable, Iterator
from pathlib import Path
from unittest.mock import MagicMock, patch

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

    def sync(path: Path, report: Callable[[Path], None]) -> DownloadResult:
        assert path == parent
        report(path / "Recipes" / "20261226_jamesclear [DhHpkwuNMXD].mp4")
        return DownloadResult(downloaded=1, skipped=2, failed=failed)

    collection_sync.sync.side_effect = sync
    assert cli.main(["sync-collections", str(parent)]) == exit_code
    assert capsys.readouterr().out.splitlines() == [
        "downloaded  Recipes  20261226_jamesclear [DhHpkwuNMXD].mp4",
        f"1 posts downloaded, 2 already there, {failed} failed",
    ]
    assert not db_path.exists()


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
