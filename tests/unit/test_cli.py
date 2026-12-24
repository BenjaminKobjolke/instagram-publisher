import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from statistics_api_supplier.testing import api_stub

from instagram_publisher.cli import main
from instagram_publisher.collector import Collector
from instagram_publisher.errors import WahaError
from instagram_publisher.models import Reply, SyncResult
from instagram_publisher.store import StatusStore
from tests.helpers import make_files, make_post


@pytest.fixture(autouse=True)
def env(set_env: Callable[[str], Path]) -> Path:
    return set_env("http://waha.test")


def test_import_has_no_side_effects() -> None:
    result = subprocess.run(
        [sys.executable, "-c", "import instagram_publisher.cli"], capture_output=True, timeout=30, check=True
    )
    assert result.stdout + result.stderr == b""


@pytest.mark.parametrize("argv", [[], ["nope"], ["publish"]])
def test_invalid_arguments_exit_2(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as error:
        main(argv)
    assert error.value.code == 2


@pytest.mark.parametrize(("source", "listed"), [("images", ["1.mp4", "2.jpg"]), ("images/2.jpg", ["2.jpg"])])
def test_dry_run_lists_without_posting(
    source: str, listed: list[str], tmp_path: Path, images: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    make_files(images, "2.jpg", "1.mp4")
    with patch("instagram_publisher.waha_client.WahaClient.post_media") as post_media:
        assert main(["publish", str(tmp_path / source), "--dry-run"]) == 0
    post_media.assert_not_called()
    assert [line.split()[-1] for line in capsys.readouterr().out.splitlines()] == listed


def test_dry_run_marks_videos_to_shrink_without_converting(
    images: Path, shrink: MagicMock, capsys: pytest.CaptureFixture[str]
) -> None:
    (images / "1.jpg").write_bytes(b"image")
    for name in ("2.mp4", "3.mp4"):
        (images / name).write_bytes(b"too large")
    assert main(["publish", str(images), "--dry-run"]) == 0
    shrink.assert_not_called()
    assert capsys.readouterr().out.splitlines() == ["post  1.jpg", "post  2.mp4  (will be shrunk)", "skip  3.mp4"]


def test_stats_output(env: Path, capsys: pytest.CaptureFixture[str]) -> None:
    with StatusStore(env) as store:
        store.add_post(make_post())
        for number, text in enumerate(("😂", "❤️ 👍🏽", "😆 was genau", "?!", "")):
            store.save_reply(Reply(f"R{number}", "AAA", "1", text, 1))
    assert main(["stats"]) == 0
    assert capsys.readouterr().out.endswith("  01.jpg  0 views  0 likes  5 replies  😂❤️ 👍🏽\n")


def test_missing_config_exits_1(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("WAHA_API_KEY")
    assert main(["stats"]) == 1


def test_unusable_database_exits_1(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("DB_PATH", str(tmp_path))
    assert main(["stats"]) == 1


@pytest.mark.parametrize(("outcome", "code"), [(SyncResult(1, 0, 3), 0), (SyncResult(1, 1, 3), 1), (WahaError("x"), 1)])
def test_sync_exit_code(outcome: object, code: int) -> None:
    with patch.object(Collector, "sync_views", side_effect=[outcome]):
        assert main(["sync"]) == code


def test_submit_sends_the_stored_posts(
    env: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    with StatusStore(env) as store:
        store.add_post(make_post(posted_at=int(time.time())))
    monkeypatch.setenv("IGP_STATISTICS_API_KEY", "supplier-secret")
    with api_stub(201, {"stored": True}) as (url, requests):
        monkeypatch.setenv("IGP_STATISTICS_API_URL", url)
        assert main(["submit"]) == 0
    assert requests[0].body["posts"][0]["file_name"] == "01.jpg"
    assert "1 posts" in capsys.readouterr().out


def test_submit_without_settings_exits_1(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["submit"]) == 1
    assert "IGP_STATISTICS_API_URL" in capsys.readouterr().err


def test_refused_submit_exits_1_without_showing_the_key(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("IGP_STATISTICS_API_KEY", "supplier-secret")
    with api_stub(401, {"error": True, "message": "Unknown key"}) as (url, _):
        monkeypatch.setenv("IGP_STATISTICS_API_URL", url)
        assert main(["submit"]) == 1
    output = capsys.readouterr()
    assert "Unknown key" in output.err and "supplier-secret" not in output.out + output.err


def test_ctrl_c_ends_listen_cleanly_and_closes_the_store() -> None:
    with (
        patch.object(Collector, "listen", side_effect=KeyboardInterrupt),
        patch.object(StatusStore, "__exit__", autospec=True, side_effect=StatusStore.__exit__) as closed,
    ):
        assert main(["listen"]) == 0
    closed.assert_called_once()
