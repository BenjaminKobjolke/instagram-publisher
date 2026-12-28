"""Saved collections and downloaded repost sources through the offline CLI."""

import re
from collections.abc import Callable
from pathlib import Path

from tests.fake_api import FakeApi


def test_collection_sync_rotates_and_resumes_then_repost_dry_run(
    api: FakeApi, run: Callable[..., list[str]], tmp_path: Path
) -> None:
    parent = tmp_path / "Saved collections"
    command = ("sync-collections", str(parent))
    first = run(*command, "--limit", "1")
    (downloaded,) = (parent / "Recipes").glob("*.mp4")
    assert {folder.name for folder in parent.iterdir()} == {"Recipes"}
    assert re.fullmatch(r"\d{8}_jamesclear \[DhHpkwuNMXD\]\.mp4", downloaded.name)
    assert first == [
        f"downloaded  Recipes  {downloaded.name}",
        "Recipes: 1 posts downloaded, 0 failed, limit reached",
    ]
    assert api.collection_pages == [("10", "")]
    assert downloaded.read_bytes() == b"saved media"
    assert downloaded.with_suffix(".txt").read_text(encoding="utf-8") == "A saved recipe"

    travel = run(*command)
    (travel_clip,) = (parent / "Travel").glob("*.mp4")
    assert travel == [f"downloaded  Travel  {travel_clip.name}", "Travel: 1 posts downloaded, 0 failed"]

    recipes = run(*command)
    (dessert,) = set((parent / "Recipes").glob("*.mp4")) - {downloaded}
    assert recipes == [f"downloaded  Recipes  {dessert.name}", "Recipes: 1 posts downloaded, 0 failed"]

    assert run(*command) == ["Travel: 0 posts downloaded, 0 failed"]
    assert run(*command) == ["Recipes: 0 posts downloaded, 0 failed"]
    assert api.collection_pages == [
        ("10", ""),
        ("20", ""),
        ("10", ""),
        ("10", "1"),
        ("20", ""),
        ("10", ""),
        ("10", "1"),
    ]
    assert api.downloads == [
        "https://example.test/recipe.mp4",
        "https://example.test/travel.mp4",
        "https://example.test/dessert.mp4",
    ]

    assert run("publish", str(downloaded), "--as", "repost", "--dry-run") == ["repost  DhHpkwuNMXD"]
    assert api.shares == []
