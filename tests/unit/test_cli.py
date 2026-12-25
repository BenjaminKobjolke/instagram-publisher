import sqlite3
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from unittest.mock import MagicMock, create_autospec, patch

import pytest

from instagram_publisher.cli import main
from instagram_publisher.errors import InstagramError
from instagram_publisher.instagram_client import InstagramClient
from instagram_publisher.models import PostKind, Reply, StoryCounts, Totals
from instagram_publisher.store import PostStore
from tests.helpers import make_files, make_post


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
    assert "{stats,login,publish,sync,listen}" in capsys.readouterr().out


@pytest.mark.parametrize("argv", [[], ["nope"], ["submit"]])
def test_other_commands_are_not_available(argv: list[str]) -> None:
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


@pytest.fixture
def client() -> Iterator[MagicMock]:
    """The client the CLI opens; nothing in these tests reaches Instagram."""
    opened: MagicMock = create_autospec(InstagramClient, instance=True)
    opened.__enter__.return_value = opened
    opened.__exit__.return_value = None
    opened.login.return_value = "test_user"
    with patch("instagram_publisher.cli.InstagramClient", autospec=True, return_value=opened):
        yield opened


@pytest.mark.parametrize(("argv", "code"), [(["login"], ""), (["login", "--code", "012345"], "012345")])
def test_login_passes_the_code_and_prints_the_user_name(
    argv: list[str], code: str, client: MagicMock, db_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(argv) == 0
    assert capsys.readouterr().out == "logged in as test_user\n"
    assert client.login.call_args.args[0] == code
    assert not db_path.exists()


def test_login_failure_returns_one(client: MagicMock, capsys: pytest.CaptureFixture[str]) -> None:
    client.login.side_effect = InstagramError("IG_PASSWORD is wrong")
    assert main(["login"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "IG_PASSWORD is wrong" in captured.err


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


@pytest.fixture
def live_stories(db_path: Path) -> None:
    with PostStore(db_path) as store:
        for media_id in ("1", "2"):
            store.add_post(make_post(media_id, "test_user", posted_at=int(time.time())))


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
