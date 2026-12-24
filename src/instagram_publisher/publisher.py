"""Post a single image or video, or those of a folder in filename order, as status."""

import hashlib
import tempfile
import threading
import time
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path

from instagram_publisher.app_logger import AppLogger
from instagram_publisher.constants import IGNORED_FILES, MAX_FILE_BYTES, MEDIA_MIMETYPES, PROGRESS_SECONDS, VIDEO_KIND
from instagram_publisher.errors import PublishError, WahaError
from instagram_publisher.models import Post, SelectedFile
from instagram_publisher.store import StatusStore
from instagram_publisher.video_shrinker import is_available, shrink_video
from instagram_publisher.waha_client import WahaClient


def _find_oversized_videos(paths: Iterable[Path]) -> set[Path]:
    """Return the videos to shrink; raise when any file cannot be posted, naming all of them."""
    can_shrink = is_available()
    oversized = set()
    problems = []
    for path in paths:
        mimetype = MEDIA_MIMETYPES.get(path.suffix.lower())
        if mimetype is None:
            problems.append(f"{path.name}: format is not supported, only {', '.join(MEDIA_MIMETYPES)}")
            continue
        size = path.stat().st_size
        if size <= MAX_FILE_BYTES:
            continue
        is_video = mimetype.split("/")[0] == VIDEO_KIND
        if is_video and can_shrink:
            oversized.add(path)
            continue
        hint = " (install ffmpeg to have it shrunk)" if is_video else ""
        limit = f"{size / 1024**2:.1f} MB of at most {MAX_FILE_BYTES / 1024**2:.1f} MB"
        problems.append(f"{path.name}: too large, {limit}{hint}")
    if problems:
        raise PublishError(f"Nothing was posted. Fix or remove these files: {'; '.join(problems)}")
    return oversized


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


class Publisher:
    def __init__(self, client: WahaClient, store: StatusStore, session: str) -> None:
        self._client = client
        self._store = store
        self._session = session

    def select(self, source: Path) -> list[SelectedFile]:
        """List the file, or the files of the folder in posting order, and mark those that are already online.

        One file that cannot be posted rejects the whole folder, so that a run does not stop halfway.
        """
        if source.is_file():
            paths = [source]
        elif source.is_dir():
            paths = sorted(
                (
                    path
                    for path in source.iterdir()
                    if path.is_file() and not path.name.startswith(".") and path.name.lower() not in IGNORED_FILES
                ),
                key=lambda path: path.name,
            )
        else:
            raise PublishError(f"Not a file or folder: {source}")
        if not paths:
            raise PublishError(f"No {', '.join(MEDIA_MIMETYPES)} files in {source}")
        oversized = _find_oversized_videos(paths)

        seen = {post.sha256 for post in self._store.live_posts(self._session, int(time.time()))}
        selection = []
        for path in paths:
            with path.open("rb") as content:
                sha256 = hashlib.file_digest(content, "sha256").hexdigest()
            selection.append(SelectedFile(path, sha256, sha256 in seen, needs_shrinking=path in oversized))
            seen.add(sha256)
        return selection

    def publish(self, selection: Iterable[SelectedFile]) -> Iterator[Post]:
        """Post each new file and yield it once recorded; stop at the first failure to keep the order.

        Videos are shrunk before the first post, so that a failed conversion posts nothing.
        """
        self._client.require_working()
        files = [file for file in selection if not file.already_posted]
        with tempfile.TemporaryDirectory() as folder:
            shrunk = {file.path: Path(folder, file.path.name) for file in files if file.needs_shrinking}
            for source, target in shrunk.items():
                with _report_progress("Shrinking video", file=source.name):
                    shrink_video(source, target)
                AppLogger.info("Video shrunk", file=source.name, size_mb=round(target.stat().st_size / 1024**2, 1))
            for file in files:
                try:
                    with _report_progress("Sending to WAHA", file=file.path.name):
                        message_id = self._client.post_media(shrunk.get(file.path, file.path))
                except WahaError as error:
                    raise PublishError(
                        f"Stopped at {file.path.name}: {error}. The file may be online anyway, "
                        "so check the status on your phone before you run publish again."
                    ) from error
                post = Post(message_id, self._session, str(file.path.resolve()), file.sha256, int(time.time()))
                self._store.add_post(post)
                yield post
