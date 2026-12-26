"""Command line for the Instagram login, publishing, reposting, and collecting, showing and submitting statistics."""

import argparse
import io
import os
import sqlite3
import sys
import unicodedata
from collections.abc import Iterable, Sequence
from enum import StrEnum
from pathlib import Path

from dotenv import load_dotenv
from publisher_library import format_local_time, format_preview

from instagram_publisher.account_history import AccountHistory, quote_names
from instagram_publisher.app_logger import AppLogger
from instagram_publisher.collector import Collector
from instagram_publisher.constants import ENV_IG_USERNAME, ENV_STATISTICS_API_KEY, ENV_STATISTICS_API_URL, POLL_SECONDS
from instagram_publisher.errors import AppError, ConfigError
from instagram_publisher.instagram_client import InstagramClient
from instagram_publisher.models import PostKind, RepostKind, SelectedFile
from instagram_publisher.publisher import Publisher
from instagram_publisher.reposter import Reposter, post_code
from instagram_publisher.settings import DEFAULT_LOG_LEVEL, ENV_FILE, Settings
from instagram_publisher.store import PostStore
from instagram_publisher.submitter import Submitter

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_INTERRUPTED = 130

CAPTION_PREVIEW_CHARS = 40

# Categories used for emoji, skin tones, joiners, variants, and spaces.
_EMOJI_CATEGORIES = {"So", "Sk", "Cf", "Mn", "Zs"}


class Command(StrEnum):
    STATS = "stats"
    LOGIN = "login"
    LINK_HISTORY = "link-history"
    PUBLISH = "publish"
    REPOST = "repost"
    SYNC = "sync"
    LISTEN = "listen"
    SUBMIT = "submit"


def create_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="instagram-publisher",
        description="Log in to Instagram, publish images and videos, share existing posts, "
        "and collect, show and submit statistics.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser(Command.STATS, help="print the latest recorded totals for each post")
    login = commands.add_parser(
        Command.LOGIN,
        help="log in to Instagram and save the session; the only command that may ask for input",
        description="Log in to Instagram and save the session. "
        "This is the only command that prompts: it asks for a code when Instagram sends one.",
    )
    login.add_argument("--code", default="", help="two-factor authentication code")
    link = commands.add_parser(
        Command.LINK_HISTORY,
        help="link posts from before the account number was stored to your account, without contacting Instagram",
        description=f"Link the posts stored under an old name to the account that {ENV_IG_USERNAME} names. "
        "Shows what would be linked; only --apply changes something.",
    )
    link.add_argument(
        "--from", dest="source", metavar="OLD_NAME", required=True, help="name the posts are stored under"
    )
    link.add_argument("--apply", action="store_true", help="link the posts")
    publish = commands.add_parser(Command.PUBLISH, help="post one image or video, or all of a folder in filename order")
    publish.add_argument("path", type=Path, help="file or folder")
    publish.add_argument(
        "--as",
        dest="kind",
        choices=[kind.value for kind in PostKind],
        default=PostKind.STORY.value,
        help="post as stories (default) or to the feed, where videos become Reels",
    )
    publish.add_argument(
        "--caption", help="text for --as post; a text file with the same name next to a file replaces it"
    )
    publish.add_argument("--dry-run", action="store_true", help="list the files without contacting Instagram")
    publish.add_argument("--again", action="store_true", help="post files even if they were posted before and expired")
    repost = commands.add_parser(Command.REPOST, help="share an existing post or Reel of any account")
    repost.add_argument(
        "source", help="link to the post or Reel, without the part from the ? on, or a file downloaded with yt-dlp"
    )
    repost.add_argument(
        "--as",
        dest="kind",
        choices=[kind.value for kind in RepostKind],
        default=RepostKind.REPOST.value,
        help="repost it like the button in the app (default) or show it in your story",
    )
    repost.add_argument(
        "--dry-run", action="store_true", help="check the link or file name without contacting Instagram"
    )
    repost.add_argument("--again", action="store_true", help="share it even if this tool already did")
    commands.add_parser(
        Command.SYNC, help="read the views, likes and replies of live stories and posts once; submit them if configured"
    )
    commands.add_parser(
        Command.LISTEN,
        help=f"read them every {POLL_SECONDS // 60} minutes until Ctrl-C; submit hourly if configured",
    )
    commands.add_parser(Command.SUBMIT, help="send the recorded views, likes and replies to the statistics API once")
    return parser


def _parse_arguments(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = create_argument_parser()
    args = parser.parse_args(argv)
    if args.command == Command.PUBLISH and args.kind == PostKind.STORY and args.caption is not None:
        parser.error("--caption needs --as post, stories have no caption")
    return args


def _is_emoji_only(text: str) -> bool:
    categories = {unicodedata.category(char) for char in text}
    return "So" in categories and categories <= _EMOJI_CATEGORIES


def _stats(store: PostStore) -> int:
    for entry in store.stats():
        posted_at = format_local_time(entry.post.posted_at)
        kind = entry.post.kind.value
        name = Path(entry.post.file_path).name
        line = f"{posted_at}  {kind:<5}  {name}"
        if entry.totals is not None:
            views = "-" if entry.totals.views is None else str(entry.totals.views)
            line += f"  {views} views  {entry.totals.likes} likes  {entry.totals.replies} replies"
            if entry.post.kind is PostKind.STORY:
                emojis = "".join(text for text in entry.reply_texts if _is_emoji_only(text))
                if emojis:
                    line += f"  {emojis}"
        else:
            line += "  not synced yet"
        print(line)
    return EXIT_OK


def _ask_code(prompt: str) -> str:
    try:
        return input(prompt).strip()
    except EOFError:
        raise AppError("No code was entered. Run the login command in a terminal") from None


def _login(client: InstagramClient, store: PostStore, code: str) -> int:
    name = client.login(code, _ask_code)
    store.history.register(client.verified_account)
    print(f"logged in as {name}")
    return EXIT_OK


def _link_history(history: AccountHistory, username: str, args: argparse.Namespace) -> int:
    link = (history.link if args.apply else history.preview_link)(args.source, username)
    print(f"from  {args.source}  (stored as {quote_names(link.names)})")
    print(f"to    {link.target.username}  (account number {link.target.account_id})")
    if args.apply:
        print(f"{link.posts} posts linked")
    else:
        print(f"{link.posts} posts to link, nothing changed yet. Add --apply to link")
    return EXIT_OK


def _print_selection(selection: Iterable[SelectedFile], dry_run: bool = False, again: bool = False) -> None:
    for file in selection:
        if file.already_posted:
            print(f"skip  {file.path.name}")
        elif dry_run:
            line = format_preview(file.path.name, file.expired_post_at, file.needs_shrinking, again=again)
            if file.caption:
                # Captions may have several lines; each file gets one.
                line += f"  {' '.join(file.caption.split())[:CAPTION_PREVIEW_CHARS]}"
            print(line)


def _publish(publisher: Publisher, args: argparse.Namespace) -> int:
    source = args.path, PostKind(args.kind), args.caption or ""
    if args.dry_run:
        _print_selection(publisher.select(*source), dry_run=True, again=args.again)
        return EXIT_OK
    for post in publisher.publish(publisher.read_files(*source), _print_selection, again=args.again):
        print(f"posted  {Path(post.file_path).name}", flush=True)
    return EXIT_OK


def _repost(reposter: Reposter, args: argparse.Namespace) -> int:
    code, kind = post_code(args.source), RepostKind(args.kind)
    if args.dry_run:
        line = f"{kind.value}  {code}"
        earlier = reposter.preview(code, kind)
        if earlier is not None:
            line += f"  (already shared on {format_local_time(earlier)})"
        print(line)
        return EXIT_OK
    author = reposter.repost(code, kind, args.again)
    print(f"{kind.past_tense}  {code}  by {author}")
    return EXIT_OK


def _sync(collector: Collector, submitter: Submitter | None) -> int:
    try:
        result = collector.sync()
    except AppError as error:
        if submitter:
            submitter.report_error(str(error))
        raise
    print(f"{result.synced} media updated, {result.failed} failed")
    if submitter:
        try:
            _submit(submitter)
        finally:
            # After the submit: the stored run clears the error.
            if failure := result.failure:
                submitter.report_error(failure)
    return EXIT_FAILED if result.failed else EXIT_OK


def _listen(collector: Collector) -> int:
    try:
        collector.listen()
    except KeyboardInterrupt:
        AppLogger.info("Stopped")
    return EXIT_OK


def _submit(submitter: Submitter | None) -> int:
    if submitter is None:
        raise ConfigError(f"{ENV_STATISTICS_API_URL} and {ENV_STATISTICS_API_KEY} are not set, see .env.example")
    run = submitter.submit()
    print(f"{len(run.posts)} posts and {len(run.daily)} days submitted")
    return EXIT_OK


def _run(args: argparse.Namespace, settings: Settings) -> int:
    with PostStore(settings.db_path) as store:
        if args.command == Command.STATS:
            return _stats(store)
        if args.command == Command.LINK_HISTORY:
            return _link_history(store.history, settings.username, args)
        api = settings.statistics_api
        submitter = Submitter(api, store, settings.username) if api else None
        if args.command == Command.SUBMIT:
            return _submit(submitter)
        with InstagramClient(settings) as client:
            if args.command == Command.LOGIN:
                return _login(client, store, args.code)
            if args.command == Command.PUBLISH:
                return _publish(Publisher(client, store, settings), args)
            if args.command == Command.REPOST:
                return _repost(Reposter(client, store, settings), args)
            if args.command == Command.SYNC:
                return _sync(Collector(client, store, settings), submitter)
            if args.command == Command.LISTEN:
                return _listen(Collector(client, store, settings, submitter))
        raise AppError(f"Unsupported command: {args.command}")


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_arguments(argv)
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8")
    AppLogger.configure(DEFAULT_LOG_LEVEL)
    try:
        # No interpolation: a password may contain ${...}.
        load_dotenv(ENV_FILE, override=False, interpolate=False)
        settings = Settings.from_env(os.environ)
        AppLogger.configure(settings.log_level)
        return _run(args, settings)
    except (AppError, OSError, sqlite3.Error) as error:
        AppLogger.error(str(error), kind=type(error).__name__)
        return EXIT_FAILED
    except KeyboardInterrupt:
        AppLogger.warning("Interrupted.")
        return EXIT_INTERRUPTED


if __name__ == "__main__":
    sys.exit(main())
