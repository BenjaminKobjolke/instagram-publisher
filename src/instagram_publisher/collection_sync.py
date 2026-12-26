"""Save missing posts from each named Instagram collection to a local folder."""

import re
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import ExitStack
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from instagram_publisher.app_logger import AppLogger
from instagram_publisher.collection_client import CollectionClient
from instagram_publisher.constants import CAPTION_SUFFIX
from instagram_publisher.errors import InstagramError
from instagram_publisher.instagram_client import InstagramClient
from instagram_publisher.models import DownloadResult, SavedCollection, SavedPost
from instagram_publisher.reposter import downloaded_code

_WINDOWS_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f\x7f-\x9f]')
_WINDOWS_RESERVED = re.compile(r"CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]", re.IGNORECASE | re.ASCII)


def _folder_name(name: str) -> str:
    cleaned = _WINDOWS_INVALID.sub("_", name).rstrip(" .")
    base = cleaned.partition(".")[0].rstrip()
    return f"_{cleaned}" if not cleaned or _WINDOWS_RESERVED.fullmatch(base) else cleaned


def _collection_folders(collections: list[SavedCollection]) -> Iterator[tuple[str, str]]:
    names = [(collection.collection_id, _folder_name(collection.name)) for collection in collections]
    counts = Counter(name.casefold() for _, name in names)
    used = set(counts)
    for collection_id, name in names:
        if counts[name.casefold()] > 1:
            suffix = f" [{collection_id}]"
            name += suffix
            while name.casefold() in used:
                # The suffixed name may already be a collection's literal name.
                name += suffix
            used.add(name.casefold())
        yield collection_id, name


def _known_codes(folder: Path) -> set[str]:
    return {
        code
        for path in folder.iterdir()
        if path.suffix.casefold() != CAPTION_SUFFIX and path.is_file() and (code := downloaded_code(path)) is not None
    }


def _move_new(source: Path, folder: Path, rollback: ExitStack) -> Path:
    target = folder / source.name
    if target.exists() or target.is_symlink():
        raise FileExistsError(f"A collection download already exists at {target}")
    source.rename(target)
    rollback.callback(target.unlink, missing_ok=True)
    return target


def _place_downloads(media: list[Path], caption: str, folder: Path) -> list[Path]:
    # A failed move must leave no media that the next run could mistake for a complete album.
    with ExitStack() as rollback:
        if caption:
            sidecar = media[0].with_suffix(CAPTION_SUFFIX)
            target = folder / sidecar.name
            if not (target.exists() or target.is_symlink()):
                sidecar.write_text(caption, encoding="utf-8")
                _move_new(sidecar, folder, rollback)
        paths = [_move_new(path, folder, rollback) for path in media]
        rollback.pop_all()
        return paths


class CollectionSync:
    """Download saved posts using the signed-in account and local file names."""

    def __init__(self, client: InstagramClient, collections: CollectionClient) -> None:
        self._client = client
        self._collections = collections

    def sync(self, parent: Path, report: Callable[[Path], None]) -> DownloadResult:
        """Download missing posts into the parent and report each saved media file."""
        parent.mkdir(parents=True, exist_ok=True)
        self._client.login()
        downloaded = skipped = failed = 0
        for collection_id, name in _collection_folders(self._collections.collections()):
            folder = parent / name
            folder.mkdir(exist_ok=True)
            known = _known_codes(folder)
            for post in self._collections.posts(collection_id):
                if post.code in known:
                    skipped += 1
                    continue
                paths = self._download_post(post, folder)
                if not paths:
                    failed += 1
                    continue
                known.add(post.code)
                downloaded += 1
                for path in paths:
                    report(path)
        return DownloadResult(downloaded, skipped, failed)

    def _download_post(self, post: SavedPost, folder: Path) -> list[Path]:
        if not post.urls:
            AppLogger.warning("Saved post has no media links", collection=folder.name, code=post.code)
            return []
        prefix = f"{date.today():%Y%m%d}_{post.username}"
        media: list[Path] = []
        with TemporaryDirectory(dir=folder) as temporary:
            staging = Path(temporary)
            for index, url in enumerate(post.urls, start=1):
                number = f" {index:02d}" if len(post.urls) > 1 else ""
                name = f"{prefix}{number} [{post.code}]"
                try:
                    media.append(self._collections.download(url, name, staging))
                except InstagramError:
                    AppLogger.warning("Saved post download failed", collection=folder.name, code=post.code)
                    return []
            return _place_downloads(media, post.caption, folder)
