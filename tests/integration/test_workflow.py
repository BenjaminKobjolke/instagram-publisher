"""Publish, sync and list posts through the CLI with a stand-in for aiograpi; nothing reaches Instagram."""

import hashlib
import json
from collections.abc import Callable
from pathlib import Path

import pytest
from publisher_library import format_local_time

from instagram_publisher.cli import main
from instagram_publisher.collector import Collector
from instagram_publisher.models import SyncResult
from tests.fake_api import FakeApi
from tests.helpers import (
    LEGACY_DATABASE,
    LEGACY_QUERIES,
    NOW,
    OTHER_USER_ID,
    TEST_USER_ID,
    make_files,
    query,
    run_sql,
)

REEL = "https://www.instagram.com/reel/DhHpkwuNMXD/"


def test_publish_twice_as_story_then_as_post_and_show_stats(
    api: FakeApi, images: Path, run: Callable[..., list[str]]
) -> None:
    make_files(images, "1.jpg", "2.png")
    folder = str(images)
    assert run("publish", folder, "--dry-run") == ["post  1.jpg", "post  2.png"]
    assert api.username == ""
    assert run("publish", folder) == ["posted  1.jpg", "posted  2.png"]
    assert run("publish", folder) == ["skip  1.jpg", "skip  2.png"]
    assert run("publish", folder, "--as", "post", "--caption", "x") == ["posted  1.jpg", "posted  2.png"]
    assert api.uploads == [
        ("photo story", "1.jpg", ""),
        ("photo story", "2.png", ""),
        ("photo", "1.jpg", "x"),
        ("photo", "2.png", "x"),
    ]
    assert api.loaded_sessions == 2
    assert api.logins == 1

    # Without the posting date and time.
    rows = [line.split(maxsplit=4)[2:] for line in run("stats", "--offline")[2:]]
    assert sorted(rows) == [
        ["post", "1.jpg", "not synced yet"],
        ["post", "2.png", "not synced yet"],
        ["story", "1.jpg", "not synced yet"],
        ["story", "2.png", "not synced yet"],
    ]


def test_sync_updates_the_stats_of_a_story_and_a_post(images: Path, run: Callable[..., list[str]]) -> None:
    make_files(images, "1.jpg")
    run("publish", str(images))
    run("publish", str(images), "--as", "post")
    assert run("sync") == ["2 media updated, 0 failed, followers: 1,284"]
    story, post = run("stats", "--offline")[3:]
    assert story.endswith("  1.jpg  1 views  1 likes  1 replies  😂")
    assert post.endswith("  1.jpg  - views  5 likes  4 replies")


def test_listen_updates_the_stats_until_ctrl_c(
    images: Path, run: Callable[..., list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    make_files(images, "1.jpg")
    run("publish", str(images))
    original = Collector.sync

    def sync_once(self: Collector) -> SyncResult:
        original(self)
        # Ctrl-C cannot be sent to one test, so the end of the first round raises it instead.
        raise KeyboardInterrupt

    monkeypatch.setattr(Collector, "sync", sync_once)
    assert run("listen") == []
    (story,) = run("stats", "--offline")[3:]
    assert story.endswith("  1.jpg  1 views  1 likes  1 replies  😂")


@pytest.mark.usefixtures("clock")
def test_repost_warns_before_it_shares_the_same_post_twice(
    api: FakeApi, run: Callable[..., list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    shared_before = f"(already shared on {format_local_time(NOW)})"
    assert run("repost", REEL, "--dry-run") == ["repost  DhHpkwuNMXD"]
    assert run("repost", REEL, "--as", "story", "--dry-run") == ["story  DhHpkwuNMXD"]
    assert (api.logins, api.reads, api.shares) == (0, [], [])

    assert run("repost", REEL) == ["reposted  DhHpkwuNMXD  by jamesclear"]
    checks = (api.logins, api.loaded_sessions)
    assert run("repost", REEL, "--dry-run") == [f"repost  DhHpkwuNMXD  {shared_before}"]
    assert run("repost", REEL, "--dry-run", "--again") == [f"repost  DhHpkwuNMXD  {shared_before}"]
    assert run("repost", REEL, "--as", "story", "--dry-run") == ["story  DhHpkwuNMXD"]
    assert (api.logins, api.loaded_sessions) == checks

    assert main(["repost", REEL]) == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert f"DhHpkwuNMXD was already reposted on {format_local_time(NOW)}. Add --again" in output.err
    assert (api.reads, api.shares) == (["media_info_v1"], [("repost", "123_55")])

    assert run("repost", REEL, "--again") == ["reposted  DhHpkwuNMXD  by jamesclear"]
    assert run("repost", REEL, "--as", "story") == ["shared to story  DhHpkwuNMXD  by jamesclear"]
    assert api.shares == [("repost", "123_55"), ("repost", "123_55"), ("story", "123_55")]
    assert run("stats", "--offline") == ["Instagram: @test_user", "Followers: not synced yet"]


def test_repost_of_a_downloaded_file_shares_the_original_post(
    api: FakeApi, images: Path, run: Callable[..., list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    name = "Video by jamesclear-[DhHpkwuNMXD].mp4"
    make_files(images, name)
    assert run("repost", str(images / name), "--dry-run") == ["repost  DhHpkwuNMXD"]
    assert run("repost", str(images / name)) == ["reposted  DhHpkwuNMXD  by jamesclear"]
    assert (api.shares, api.uploads) == ([("repost", "123_55")], [])
    # The link leads to the same post.
    assert main(["repost", REEL]) == 1
    assert "DhHpkwuNMXD was already reposted" in capsys.readouterr().err


def test_repost_that_cannot_be_saved_is_reported_as_shared(
    api: FakeApi, tmp_path: Path, run: Callable[..., list[str]], capsys: pytest.CaptureFixture[str]
) -> None:
    run("login")
    trigger = "CREATE TRIGGER fail BEFORE INSERT ON reposts BEGIN SELECT RAISE(ABORT, 'broken'); END;"
    run_sql(tmp_path / "cli.sqlite3", trigger)
    assert main(["repost", REEL]) == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert "DhHpkwuNMXD was reposted, but the tool could not remember it: broken" in output.err
    assert api.shares == [("repost", "123_55")]


@pytest.mark.parametrize("command", ["login", "publish", "repost", "sync"])
def test_session_of_another_account_stops_the_command(
    command: str,
    api: FakeApi,
    images: Path,
    tmp_path: Path,
    run: Callable[..., list[str]],
    capsys: pytest.CaptureFixture[str],
) -> None:
    make_files(images, "1.jpg")
    # A live story, so that sync would have something to read.
    run("publish", str(images))
    rows, uploads = run("stats", "--offline"), list(api.uploads)
    session_path = tmp_path / "session.json"
    foreign_session = f'{{"user_id":   {OTHER_USER_ID}}}'
    session_path.write_text(foreign_session, encoding="utf-8")

    options = {"publish": [str(images), "--as", "post"], "repost": [REEL]}
    assert main([command, *options.get(command, [])]) == 1
    output = capsys.readouterr()
    assert output.out == ""
    assert "other_user" in output.err
    # The log is JSON, which doubles the backslashes of the path.
    assert json.dumps(str(session_path))[1:-1] in output.err
    assert (api.uploads, api.shares, api.reads, api.logins) == (uploads, [], [], 1)
    assert session_path.read_text(encoding="utf-8") == foreign_session
    assert run("stats", "--offline") == rows


def test_renamed_account_keeps_its_session(
    api: FakeApi, images: Path, run: Callable[..., list[str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    make_files(images, "1.jpg")
    assert run("login") == ["logged in as test_user"]
    api.names[TEST_USER_ID] = "new_name"
    assert main(["login"]) == 1
    monkeypatch.setenv("IG_USERNAME", "new_name")
    assert run("login") == ["logged in as new_name"]
    assert run("publish", str(images)) == ["posted  1.jpg"]
    assert run("sync") == ["1 media updated, 0 failed, followers: 1,284"]
    assert api.logins == 1


def test_renamed_account_keeps_its_history(
    api: FakeApi, images: Path, tmp_path: Path, run: Callable[..., list[str]], use_account: Callable[[str, int], None]
) -> None:
    make_files(images, "1.jpg")
    folder = str(images)
    use_account("test_user", TEST_USER_ID)
    run("publish", folder)
    run("publish", folder, "--as", "post")
    run("sync")
    rows = run("stats", "--offline")[3:]
    assert rows[0].endswith("  1 views  1 likes  1 replies  😂")

    # Instagram shows the new name in another spelling than the settings.
    for current, configured in (("New_Name", " new_name "), ("newer_name", "Newer_Name")):
        api.names[TEST_USER_ID] = current
        use_account(configured, TEST_USER_ID)
        # No login command in between: publish confirms the new name itself.
        assert run("publish", folder) == ["skip  1.jpg"]
        assert run("publish", folder, "--as", "post", "--dry-run") == ["skip  1.jpg"]
        assert run("sync") == ["2 media updated, 0 failed, followers: 1,284"]
        assert run("stats", "--offline")[3:] == rows
    assert len(api.uploads) == 2

    make_files(images, "2.jpg")
    assert run("publish", folder) == ["skip  1.jpg", "posted  2.jpg"]
    assert query(tmp_path / "cli.sqlite3", "SELECT account, account_id FROM posts ORDER BY rowid") == [
        ("test_user", "7"),
        ("test_user", "7"),
        ("newer_name", "7"),
    ]
    assert query(tmp_path / "cli.sqlite3", "SELECT * FROM accounts") == [("7", "newer_name")]


def test_name_taken_over_by_another_account_does_not_mix_their_posts(
    api: FakeApi,
    images: Path,
    run: Callable[..., list[str]],
    use_account: Callable[[str, int], None],
    capsys: pytest.CaptureFixture[str],
) -> None:
    make_files(images, "1.jpg")
    folder = str(images)
    use_account("test_user", TEST_USER_ID)
    run("publish", folder)
    api.names = {TEST_USER_ID: "new_name", OTHER_USER_ID: "test_user"}

    use_account("test_user", OTHER_USER_ID)
    # Offline, the name still stands for the account that last confirmed it.
    assert run("publish", folder, "--dry-run") == ["skip  1.jpg"]
    # The login finds out that it is another account now, which has not posted the file yet.
    assert run("publish", folder) == ["posted  1.jpg"]
    assert run("sync") == ["1 media updated, 0 failed, followers: 1,284"]
    assert [row.endswith("not synced yet") for row in run("stats", "--offline")[3:]] == [False]

    use_account("new_name", TEST_USER_ID)
    assert main(["publish", folder, "--dry-run"]) == 1
    assert "start.bat login" in capsys.readouterr().err
    assert run("login") == ["logged in as new_name"]
    assert run("publish", folder, "--dry-run") == ["skip  1.jpg"]
    assert run("publish", folder) == ["skip  1.jpg"]


@pytest.mark.usefixtures("clock")
def test_old_database_is_linked_once_and_survives_the_next_rename(
    api: FakeApi,
    images: Path,
    tmp_path: Path,
    run: Callable[..., list[str]],
    use_account: Callable[[str, int], None],
    capsys: pytest.CaptureFixture[str],
) -> None:
    make_files(images, "1.jpg")
    folder = str(images)
    path = tmp_path / "cli.sqlite3"
    run_sql(path, LEGACY_DATABASE)
    sha256 = hashlib.sha256(b"1.jpg").hexdigest()
    run_sql(path, f"UPDATE posts SET sha256 = '{sha256}' WHERE media_id = 'ZZZ'")
    before = [query(path, sql) for sql in LEGACY_QUERIES]
    assert main(["stats", "--offline"]) == 1
    assert capsys.readouterr().out == ""
    owners = "SELECT media_id, account_id FROM posts ORDER BY rowid"

    use_account("test_user", TEST_USER_ID)
    assert run("login") == ["logged in as test_user"]
    signed_in = (api.logins, api.loaded_sessions)
    link = ("link-history", "--from", " OLD_name ")
    assert run(*link)[-1] == "3 posts to link, nothing changed yet. Add --apply to link"
    assert {account_id for _, account_id in query(path, owners)} == {None}
    assert run(*link, "--apply")[-1] == "3 posts linked"
    assert run(*link, "--apply")[-1] == "0 posts linked"
    # The posts of the other account are still unclear.
    assert main(["publish", folder, "--dry-run"]) == 1
    assert "stored under: 'Other_User'." in capsys.readouterr().err
    assert (api.logins, api.loaded_sessions) == signed_in

    use_account("other_user", OTHER_USER_ID)
    run("login")
    assert main([*link, "--apply"]) == 1
    assert "already belong to account 7" in capsys.readouterr().err
    assert run("link-history", "--from", "other_user", "--apply")[-1] == "1 posts linked"
    linked = [("ZZZ", "7"), ("AAA", "7"), ("MMM", "9"), ("EXPIRED", "7")]
    assert query(path, owners) == linked
    assert run("publish", folder, "--dry-run") == ["post  1.jpg"]

    api.names[TEST_USER_ID] = "new_name"
    use_account("new_name", TEST_USER_ID)
    assert run("publish", folder) == ["skip  1.jpg"]
    assert api.uploads == []
    assert query(path, owners) == linked
    assert [query(path, sql) for sql in LEGACY_QUERIES] == before
    rows = run("stats", "--offline")
    assert rows[:2] == ["Instagram: @new_name", "Followers: not synced yet"]
    assert [row.split()[3] for row in rows[2:]] == ["e.jpg", "z.jpg", "a.jpg"]
