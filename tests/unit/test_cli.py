import sqlite3
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from unittest.mock import patch

import pytest

from instagram_publisher.cli import main
from instagram_publisher.models import PostKind, Reply, Totals
from instagram_publisher.store import PostStore
from tests.helpers import make_post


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


def test_help_lists_only_stats(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as error:
        main(["--help"])
    assert error.value.code == 0
    assert "{stats}" in capsys.readouterr().out


@pytest.mark.parametrize("argv", [[], ["nope"], ["publish"], ["login"], ["sync"], ["listen"], ["submit"]])
def test_only_stats_command_is_available(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as error:
        main(argv)
    assert error.value.code == 2


def test_stats_formats_latest_counters_and_hides_text_replies(
    db_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with PostStore(db_path) as store:
        store.add_post(make_post("story", kind=PostKind.STORY))
        store.add_post(make_post("photo", kind=PostKind.POST, file_path="02.jpg", posted_at=1_800_000_100))
        store.add_post(make_post("new", file_path="03.jpg", posted_at=1_800_000_200))
        store.add_post(make_post("zero", kind=PostKind.POST, file_path="04.jpg", posted_at=1_800_000_300))
        store.save_reply(Reply("emoji", "story", "😂"))
        store.save_reply(Reply("private", "story", "secret words"))
        store.save_reply(Reply("mixed", "story", "nice 🔥"))
        store.save_reply(Reply("feed-message", "photo", "💚"))
        store.save_totals("story", "2026-01-01", Totals(12, 3, 2))
        store.save_totals("photo", "2026-01-01", Totals(11, 30, 4))
        store.save_totals("photo", "2026-01-02", Totals(None, 40, 5))
        store.save_totals("zero", "2026-01-02", Totals(0, 0, 0))
    assert main(["stats"]) == 0
    output = capsys.readouterr().out
    assert "12 views  3 likes  2 replies  😂" in output
    assert "02.jpg  - views  40 likes  5 replies" in output
    assert "30 likes" not in output
    assert "04.jpg  0 views  0 likes  0 replies" in output
    assert "not synced yet" in output
    assert "secret words" not in output
    assert "nice" not in output
    assert "🔥" not in output
    assert "💚" not in output


def test_empty_stats_succeeds_silently(db_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["stats"]) == 0
    assert capsys.readouterr().out == ""


def test_missing_path_and_legacy_database_return_one(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("DB_PATH", raising=False)
    assert main(["stats"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "DB_PATH is not set" in captured.err
    legacy = tmp_path / "legacy.sqlite3"
    connection = sqlite3.connect(legacy)
    connection.execute(
        "CREATE TABLE posts (message_id TEXT PRIMARY KEY, session TEXT NOT NULL, file_path TEXT NOT NULL, "
        "sha256 TEXT NOT NULL, posted_at INTEGER NOT NULL)"
    )
    connection.close()
    monkeypatch.setenv("DB_PATH", str(legacy))
    assert main(["stats"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "old WhatsApp schema" in captured.err


def test_unusable_database_returns_one(db_path: Path) -> None:
    db_path.write_bytes(b"this is not a SQLite database")
    assert main(["stats"]) == 1


def test_interruption_closes_store() -> None:
    with (
        patch.object(PostStore, "stats", side_effect=KeyboardInterrupt),
        patch.object(PostStore, "__exit__", autospec=True, side_effect=PostStore.__exit__) as closed,
    ):
        assert main(["stats"]) == 130
    closed.assert_called_once()
