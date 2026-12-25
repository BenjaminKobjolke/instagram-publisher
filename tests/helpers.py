"""Builders shared by the unit and integration tests."""

from pathlib import Path

from instagram_publisher.models import Post, PostKind

NOW = 1_800_000_000


def make_post(
    media_id: str = "AAA",
    account: str = "test",
    kind: PostKind = PostKind.STORY,
    file_path: str = "01.jpg",
    sha256: str = "hash",
    posted_at: int = NOW,
) -> Post:
    return Post(media_id, account, kind, file_path, sha256, posted_at)


def make_files(folder: Path, *names: str) -> None:
    for name in names:
        (folder / name).write_bytes(name.encode())
