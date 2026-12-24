"""Command line entry point."""

import argparse
import io
import os
import sqlite3
import sys
import unicodedata
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

from instagram_publisher.app_logger import AppLogger
from instagram_publisher.collector import Collector
from instagram_publisher.constants import ENV_STATISTICS_API_KEY, ENV_STATISTICS_API_URL
from instagram_publisher.errors import AppError, ConfigError
from instagram_publisher.publisher import Publisher
from instagram_publisher.settings import DEFAULT_LOG_LEVEL, Settings
from instagram_publisher.store import StatusStore
from instagram_publisher.submitter import Submitter
from instagram_publisher.waha_client import WahaClient

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_INTERRUPTED = 130

# Unicode categories an emoji-only text consists of: symbols, skin tones, joiners, variants and spaces.
_EMOJI_CATEGORIES = {"So", "Sk", "Cf", "Mn", "Zs"}


def create_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="instagram-publisher",
        description="Publish images and videos to WhatsApp status and record views, likes and replies.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    publish = commands.add_parser("publish", help="post one image or video, or all of a folder in filename order")
    publish.add_argument("path", type=Path, help="file or folder")
    publish.add_argument("--dry-run", action="store_true", help="list the files without posting them")
    commands.add_parser("sync", help="fetch the views of all live posts once")
    commands.add_parser("listen", help="record likes, replies and views until Ctrl-C; submit hourly")
    commands.add_parser("submit", help="send the recorded views, likes and replies to the statistics API once")
    commands.add_parser("stats", help="print views, likes and replies per post")
    return parser


def _publish(publisher: Publisher, path: Path, dry_run: bool) -> int:
    selection = publisher.select(path)
    for file in selection:
        if file.already_posted:
            print(f"skip  {file.path.name}")
        elif dry_run:
            print(f"post  {file.path.name}{'  (will be shrunk)' if file.needs_shrinking else ''}")
    if not dry_run:
        for post in publisher.publish(selection):
            print(f"posted  {Path(post.file_path).name}", flush=True)
    return EXIT_OK


def _sync(collector: Collector) -> int:
    result = collector.sync_views()
    print(f"{result.synced} posts updated, {result.failed} failed, {result.views} views in total")
    return EXIT_FAILED if result.failed else EXIT_OK


def _is_emoji_only(text: str) -> bool:
    categories = {unicodedata.category(char) for char in text}
    return "So" in categories and categories <= _EMOJI_CATEGORIES


def _stats(store: StatusStore) -> int:
    for entry in store.stats():
        posted_at = datetime.fromtimestamp(entry.post.posted_at).strftime("%Y-%m-%d %H:%M")
        name = Path(entry.post.file_path).name
        likes = f"{len(entry.emojis)} likes  {''.join(entry.emojis)}".rstrip()
        # Replies with words are private messages and only counted.
        replies = f"{len(entry.replies)} replies  {''.join(filter(_is_emoji_only, entry.replies))}".rstrip()
        print(f"{posted_at}  {name}  {entry.views} views  {likes}  {replies}")
    return EXIT_OK


def _submit(submitter: Submitter | None) -> int:
    if submitter is None:
        raise ConfigError(f"{ENV_STATISTICS_API_URL} and {ENV_STATISTICS_API_KEY} are not set, see .env.example")
    run = submitter.submit()
    print(f"{len(run.posts)} posts and {len(run.daily)} days submitted")
    return EXIT_OK


def _run(args: argparse.Namespace, settings: Settings) -> int:
    with StatusStore(settings.db_path) as store, WahaClient(settings) as client:
        if args.command == "publish":
            return _publish(Publisher(client, store, settings.session), args.path, args.dry_run)
        if args.command == "stats":
            return _stats(store)
        api = settings.statistics_api
        submitter = Submitter(api, store, settings.session) if api else None
        if args.command == "submit":
            return _submit(submitter)
        collector = Collector(client, store, settings, submitter)
        if args.command == "sync":
            return _sync(collector)
        try:
            collector.listen()
        except KeyboardInterrupt:
            AppLogger.info("Stopped")
        return EXIT_OK


def main(argv: Sequence[str] | None = None) -> int:
    args = create_argument_parser().parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        # Emojis cannot be encoded in the default code page of a redirected Windows stream.
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")
    AppLogger.configure(DEFAULT_LOG_LEVEL)
    try:
        settings = Settings.from_env(os.environ)
        AppLogger.configure(settings.log_level)
        return _run(args, settings)
    except (AppError, OSError, sqlite3.Error) as error:
        AppLogger.error(str(error), kind=type(error).__name__)
        return EXIT_FAILED
    except KeyboardInterrupt:
        AppLogger.warning("Interrupted. A file being sent may still go online, check your phone.")
        return EXIT_INTERRUPTED


if __name__ == "__main__":
    sys.exit(main())
