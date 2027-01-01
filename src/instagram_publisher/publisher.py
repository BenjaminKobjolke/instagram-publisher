"""Post images and videos as stories, Reels or photos in filename order, or a folder of images as one carousel."""

import hashlib
import tempfile
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import replace
from pathlib import Path

from publisher_library import (
    check_files,
    check_format,
    check_repeat,
    check_size,
    hash_file,
    is_available,
    is_video,
    list_media,
    make_thumbnail,
    read_caption,
    reject_repeats,
    report_progress,
    shrink_video,
    video_duration,
)

from instagram_publisher.ai_label import require_ai_label
from instagram_publisher.app_logger import AppLogger
from instagram_publisher.confirmed_login import log_in
from instagram_publisher.constants import (
    CAPTION_SUFFIX,
    CAPTION_SUFFIXES,
    CAROUSEL_MAX_ITEMS,
    CAROUSEL_MIN_ITEMS,
    MAX_CAPTION_CHARS,
    MAX_FILE_BYTES,
    MAX_VIDEO_SHORT_SIDE_PX,
)
from instagram_publisher.errors import InstagramError, PublishError
from instagram_publisher.instagram_client import InstagramClient
from instagram_publisher.models import AccountIdentity, Post, PostKind, SelectedFile, Upload, UploadType
from instagram_publisher.settings import Settings
from instagram_publisher.store import PostStore


def _check_video(path: Path, kind: PostKind) -> None:
    if not is_available():
        raise PublishError(f"{path.name}: videos need ffmpeg and ffprobe on the PATH")
    duration = video_duration(path)
    limit = kind.max_video_seconds
    if duration > limit:
        raise PublishError(
            f"{path.name}: {duration:.2f} s is too long, a {kind.value} video may last at most {limit} s"
        )


def _check_media(path: Path, upload_type: UploadType) -> None:
    check_format(path)
    needs_video = upload_type is UploadType.REEL
    if upload_type is not UploadType.STORY and is_video(path) is not needs_video:
        raise PublishError(f"{path.name}: a {upload_type.value} needs {'a video' if needs_video else 'an image'}")
    if is_video(path):
        _check_video(path, upload_type.kind)
    else:
        check_size(path, MAX_FILE_BYTES)


def _read_caption(path: Path, kind: PostKind, fallback: str) -> str:
    if kind is PostKind.STORY:
        return ""
    caption = read_caption(path, CAPTION_SUFFIXES)
    if caption is None:
        caption = fallback
    if len(caption) > MAX_CAPTION_CHARS:
        raise PublishError(f"{path.name}: the caption has {len(caption)} characters, at most {MAX_CAPTION_CHARS} fit")
    return caption


def _validate_files(paths: Sequence[Path], upload_type: UploadType, fallback: str) -> dict[Path, str]:
    """Return the caption of each file; raise when any file cannot be posted, naming all of them."""

    def check(path: Path) -> str:
        _check_media(path, upload_type)
        if upload_type is UploadType.CAROUSEL and path != paths[0]:
            return ""  # a carousel has one caption, that of its first image
        return _read_caption(path, upload_type.kind, fallback)

    return check_files(paths, check)


def _carousel(folder: Path, captions: dict[Path, str]) -> SelectedFile:
    """Combine the images of the folder; the first one has the caption, as in the files of sync-collections."""
    if not CAROUSEL_MIN_ITEMS <= len(captions) <= CAROUSEL_MAX_ITEMS:
        raise PublishError(
            f"{folder.name}: a carousel needs {CAROUSEL_MIN_ITEMS} to {CAROUSEL_MAX_ITEMS} images, "
            f"found {len(captions)}"
        )
    items = tuple(captions)
    sha256 = hashlib.sha256("".join(map(hash_file, items)).encode()).hexdigest()
    return SelectedFile(
        folder, sha256, UploadType.CAROUSEL.kind, captions[items[0]], False, needs_shrinking=False, items=items
    )


def _prepare_upload(file: SelectedFile, folder: Path) -> Upload:
    """Write the shrunk copy and the thumbnail that a video needs to folder."""
    # items first: the name of a carousel's folder can look like a video.
    if file.items or not is_video(file.path):
        return Upload(file.path, file.kind, file.caption, None, file.items)
    video = file.path
    if file.needs_shrinking:
        video = folder / file.path.name
        shrink_video(
            file.path,
            video,
            max_bytes=MAX_FILE_BYTES,
            max_short_side_px=MAX_VIDEO_SHORT_SIDE_PX,
            log=AppLogger.info,
        )
    thumbnail = folder / f"{file.path.name}.jpg"
    make_thumbnail(video, thumbnail)
    return Upload(video, file.kind, file.caption, thumbnail)


class Publisher:
    def __init__(self, client: InstagramClient, store: PostStore, settings: Settings) -> None:
        self._client = client
        self._store = store
        self._settings = settings

    def select(self, source: Path, upload_type: UploadType, caption: str = "") -> list[SelectedFile]:
        """List the files like read_files and mark those that were already posted, without contacting Instagram."""
        account = self._store.history.resolve(self._settings.username)
        return self._mark_posted(self.read_files(source, upload_type, caption), account)

    def read_files(self, source: Path, upload_type: UploadType, caption: str = "") -> list[SelectedFile]:
        """List the file, or the files of the folder in posting order; none is marked as already posted.

        A carousel is one entry for the whole folder.
        A text file next to a feed post's file replaces the given caption; stories have none.
        """
        captions = _validate_files(list_media(source, {CAPTION_SUFFIX}), upload_type, caption)
        if upload_type is UploadType.CAROUSEL:
            return [_carousel(source.resolve(), captions)]
        files = []
        for path, text in captions.items():
            # Images above the limit were rejected, so only videos can be too large here.
            needs_shrinking = path.stat().st_size > MAX_FILE_BYTES
            files.append(SelectedFile(path, hash_file(path), upload_type.kind, text, False, needs_shrinking))
        return files

    def _mark_posted(self, files: Iterable[SelectedFile], account: AccountIdentity | None) -> list[SelectedFile]:
        """Mark the files that were posted to the account or come twice; the earlier marks do not count."""
        last_posted = self._store.last_posted(account.account_id) if account else {}
        now = int(time.time())
        seen: set[tuple[PostKind, str]] = set()
        marked = []
        for file in files:
            key = (file.kind, file.sha256)
            already_posted, expired_post_at = check_repeat(
                key, seen, last_posted.get(key), now - file.kind.lifetime_seconds
            )
            marked.append(replace(file, already_posted=already_posted, expired_post_at=expired_post_at))
        return marked

    def publish(
        self,
        selection: Iterable[SelectedFile],
        report: Callable[[Sequence[SelectedFile]], None] | None = None,
        *,
        again: bool = False,
        ai_label: bool = False,
    ) -> Iterator[Post]:
        """Post each new file and yield it once recorded; stop at the first failure to keep the order.

        Which files are new is decided after the login, for the confirmed account; report gets the result.
        Videos are shrunk and get their thumbnail before the first post, so that a failed conversion posts nothing.
        A file whose earlier post has expired is an error without again, before anything is posted.
        With ai_label, a post whose label Instagram does not confirm is an error after it was recorded and yielded.
        """
        account = log_in(self._client, self._store)
        marked = self._mark_posted(selection, account)
        if report:
            report(marked)
        files = [file for file in marked if not file.already_posted]
        if not again:
            reject_repeats((file.path.name, file.expired_post_at) for file in files)
        with tempfile.TemporaryDirectory() as folder:
            uploads = [replace(_prepare_upload(file, Path(folder)), ai_label=ai_label) for file in files]
            for file, upload in zip(files, uploads, strict=True):
                try:
                    with report_progress(AppLogger.info, "Sending to Instagram", file=file.path.name):
                        media_id = self._client.post(upload)
                except InstagramError as error:
                    raise PublishError(
                        f"Stopped at {file.path.name}: {error}. The file may be online anyway, "
                        "so check Instagram before you run publish again."
                    ) from error
                file_path = str(file.path.resolve())
                now = int(time.time())
                post = Post(media_id, account.username, file.kind, file_path, file.sha256, now, account.account_id)
                self._store.add_post(post)
                yield post
                if upload.ai_label:
                    require_ai_label(self._client, post)
