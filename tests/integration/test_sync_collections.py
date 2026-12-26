"""Saved collections and downloaded repost sources through the offline CLI."""

import re
from collections.abc import Callable
from pathlib import Path

from tests.fake_api import FakeApi


def test_repeat_collection_sync_and_repost_dry_run(api: FakeApi, run: Callable[..., list[str]], tmp_path: Path) -> None:
    parent = tmp_path / "Saved collections"
    first = run("sync-collections", str(parent))
    (downloaded,) = (parent / "Recipes").glob("*.mp4")
    assert re.fullmatch(r"\d{8}_jamesclear \[DhHpkwuNMXD\]\.mp4", downloaded.name)
    assert first == [
        f"downloaded  Recipes  {downloaded.name}",
        "1 posts downloaded, 0 already there, 0 failed",
    ]
    assert downloaded.read_bytes() == b"saved media"
    assert downloaded.with_suffix(".txt").read_text(encoding="utf-8") == "A saved recipe"

    assert run("sync-collections", str(parent)) == ["0 posts downloaded, 1 already there, 0 failed"]
    assert len(api.downloads) == 1

    assert run("repost", str(downloaded), "--dry-run") == ["repost  DhHpkwuNMXD"]
    assert api.shares == []
