"""Post a single image or video, or those of a folder in filename order, as stories or feed posts."""

import hashlib
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

from instagram_publisher.app_logger import AppLogger
from instagram_publisher.confirmed_login import log_in
from instagram_publisher.constants import (
    CAPTION_SUFFIX,
    IGNORED_FILES,
    MAX_CAPTION_CHARS,
    MAX_FILE_BYTES,
    MEDIA_MIMETYPES,
    PROGRESS_SECONDS,
)
from instagram_publisher.errors import InstagramError, PublishError
from instagram_publisher.instagram_client import InstagramClient
from instagram_publisher.models import AccountIdentity, Post, PostKind, SelectedFile, Upload, is_video
from instagram_publisher.settings import Settings
from instagram_publisher.store import PostStore
from instagram_publisher.video_tools import is_available, make_thumbnail, shrink_video, video_duration


def _is_candidate(path: Path) -> bool:
    ignored = path.name.startswith(".") or path.name.lower() in IGNORED_FILES or path.suffix.lower() == CAPTION_SUFFIX
    return path.is_file() and not ignored


def _check_video(path: Path, kind: PostKind) -> None:
    if not is_available():
        raise PublishError(f"{path.name}: videos need ffmpeg and ffprobe on the PATH")
    duration = video_duration(path)
    limit = kind.max_video_seconds
    if duration > limit:
        raise PublishError(
            f"{path.name}: {duration:.2f} s is too long, a {kind.value} video may last at most {limit} s"
        )


def _check_media(path: Path, kind: PostKind) -> None:
    if path.suffix.lower() not in MEDIA_MIMETYPES:
        raise PublishError(f"{path.name}: format is not supported, only {', '.join(MEDIA_MIMETYPES)}")
    if is_video(path):
        _check_video(path, kind)
        return
    size = path.stat().st_size
    if size > MAX_FILE_BYTES:
        limit = f"{size / 1024**2:.1f} MB of at most {MAX_FILE_BYTES / 1024**2:.1f} MB"
        raise PublishError(f"{path.name}: too large, {limit}")


def _read_caption(path: Path, kind: PostKind, fallback: str) -> str:
    if kind is PostKind.STORY:
        return ""
    caption = fallback
    caption_file = path.with_suffix(CAPTION_SUFFIX)
    if caption_file.is_file():
        try:
            # "-sig" also accepts the byte order mark that some Windows editors write.
            caption = caption_file.read_text(encoding="utf-8-sig").strip()
        except UnicodeDecodeError:
            raise PublishError(f"{caption_file.name}: the caption file is not UTF-8") from None
    if len(caption) > MAX_CAPTION_CHARS:
        raise PublishError(f"{path.name}: the caption has {len(caption)} characters, at most {MAX_CAPTION_CHARS} fit")
    return caption


def _validate_files(paths: Iterable[Path], kind: PostKind, fallback: str) -> dict[Path, str]:
    """Return the caption of each file; raise when any file cannot be posted, naming all of them."""
    captions = {}
    problems = []
    for path in paths:
        try:
            _check_media(path, kind)
            captions[path] = _read_caption(path, kind, fallback)
        except PublishError as error:
            problems.append(str(error))
    if problems:
        raise PublishError(f"Nothing was posted. Fix or remove these files: {'; '.join(problems)}")
    return captions


@contextmanager
def _report_progress(message: str, *, file: str) -> Iterator[None]:
    """Log the start of a blocking operation and, while it runs, the elapsed time."""
    started = time.monotonic()
    stop = threading.Event()

    def report() -> None:
        while not stop.wait(PROGRESS_SECONDS):
            AppLogger.info(f"{message}, still running", file=file, seconds=int(time.monotonic() - started))

    AppLogger.info(message, file=file)
    thread = threading.Thread(target=report, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()


def _prepare_upload(file: SelectedFile, folder: Path) -> Upload:
    """Write the shrunk copy and the thumbnail that a video needs to folder."""
    if not is_video(file.path):
        return Upload(file.path, file.kind, file.caption, None)
    video = file.path
    if file.needs_shrinking:
        video = folder / file.path.name
        with _report_progress("Shrinking video", file=file.path.name):
            shrink_video(file.path, video)
        AppLogger.info("Video shrunk", file=file.path.name, size_mb=round(video.stat().st_size / 1024**2, 1))
    thumbnail = folder / f"{file.path.name}.jpg"
    make_thumbnail(video, thumbnail)
    return Upload(video, file.kind, file.caption, thumbnail)


class Publisher:
    def __init__(self, client: InstagramClient, store: PostStore, settings: Settings) -> None:
        self._client = client
        self._store = store
        self._settings = settings

    def select(self, source: Path, kind: PostKind, caption: str = "") -> list[SelectedFile]:
        """List the files like read_files and mark those that are already online, without contacting Instagram."""
        account = self._store.history.resolve(self._settings.username)
        return self._mark_posted(self.read_files(source, kind, caption), account)

    def read_files(self, source: Path, kind: PostKind, caption: str = "") -> list[SelectedFile]:
        """List the file, or the files of the folder in posting order; none is marked as already online.

        One file that cannot be posted rejects the whole folder, so that a run does not stop halfway.
        A text file next to a feed post's file replaces the given caption; stories have none.
        """
        if source.is_file():
            paths = [source]
        elif source.is_dir():
            paths = sorted(filter(_is_candidate, source.iterdir()), key=lambda path: path.name)
        else:
            raise PublishError(f"Not a file or folder: {source}")
        if not paths:
            raise PublishError(f"No {', '.join(MEDIA_MIMETYPES)} files in {source}")
        captions = _validate_files(paths, kind, caption)

        files = []
        for path in paths:
            with path.open("rb") as content:
                sha256 = hashlib.file_digest(content, "sha256").hexdigest()
            # Images above the limit were rejected, so only videos can be too large here.
            needs_shrinking = path.stat().st_size > MAX_FILE_BYTES
            files.append(SelectedFile(path, sha256, kind, captions[path], False, needs_shrinking))
        return files

    def _mark_posted(self, files: Iterable[SelectedFile], account: AccountIdentity | None) -> list[SelectedFile]:
        """Mark the files that are online on the account or come twice; the earlier marks do not count."""
        live_posts = self._store.live_posts(account.account_id, int(time.time())) if account else []
        seen = {(post.kind, post.sha256) for post in live_posts}
        marked = []
        for file in files:
            key = (file.kind, file.sha256)
            marked.append(replace(file, already_posted=key in seen))
            seen.add(key)
        return marked

    def publish(
        self, selection: Iterable[SelectedFile], report: Callable[[Sequence[SelectedFile]], None] | None = None
    ) -> Iterator[Post]:
        """Post each new file and yield it once recorded; stop at the first failure to keep the order.

        Which files are new is decided after the login, for the confirmed account; report gets the result.
        Videos are shrunk and get their thumbnail before the first post, so that a failed conversion posts nothing.
        """
        account = log_in(self._client, self._store)
        marked = self._mark_posted(selection, account)
        if report:
            report(marked)
        files = [file for file in marked if not file.already_posted]
        with tempfile.TemporaryDirectory() as folder:
            uploads = [_prepare_upload(file, Path(folder)) for file in files]
            for file, upload in zip(files, uploads, strict=True):
                try:
                    with _report_progress("Sending to Instagram", file=file.path.name):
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
