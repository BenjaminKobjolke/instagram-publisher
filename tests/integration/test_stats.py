from collections.abc import Callable
from pathlib import Path

import pytest

from instagram_publisher.cli import main
from instagram_publisher.models import PostKind, Reply, Totals
from instagram_publisher.store import PostStore
from tests.helpers import make_post


def test_stats_reads_real_sqlite_records_without_service_credentials(
    set_env: Callable[[], Path], capsys: pytest.CaptureFixture[str]
) -> None:
    path = set_env()
    with PostStore(path) as store:
        store.add_post(make_post("story", kind=PostKind.STORY, file_path="story.jpg"))
        store.add_post(make_post("post", kind=PostKind.POST, file_path="post.jpg", posted_at=1_800_000_100))
        store.add_post(make_post("unsynced", file_path="unsynced.jpg", posted_at=1_800_000_200))
        store.save_reply(Reply("emoji", "story", "❤️"))
        store.save_reply(Reply("text", "story", "private"))
        store.save_totals("story", "2026-01-02", Totals(None, 3, 2))
        store.save_totals("story", "2026-01-01", Totals(7, 1, 1))
        store.save_totals("post", "2026-01-01", Totals(0, 0, 0))
    assert main(["stats"]) == 0
    output = capsys.readouterr().out
    assert output.index("story.jpg") < output.index("post.jpg") < output.index("unsynced.jpg")
    assert "- views  3 likes  2 replies  ❤️" in output
    assert "0 views  0 likes  0 replies" in output
    assert "not synced yet" in output
    assert "private" not in output


def test_fresh_database_creates_schema_and_prints_nothing(
    set_env: Callable[[], Path], capsys: pytest.CaptureFixture[str]
) -> None:
    set_env()
    assert main(["stats"]) == 0
    assert capsys.readouterr().out == ""
