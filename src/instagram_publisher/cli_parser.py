"""Argument definitions and validation for the Instagram Publisher CLI."""

import argparse
from collections.abc import Sequence
from enum import StrEnum
from pathlib import Path

from instagram_publisher.constants import (
    COLLECTION_POSTS_PER_RUN,
    ENV_IG_USERNAME,
    EXIT_AI_LABEL_UNCONFIRMED,
    POLL_SECONDS,
)
from instagram_publisher.models import RepostKind, UploadType
from instagram_publisher.reposter import is_link


class Command(StrEnum):
    STATS = "stats"
    LOGIN = "login"
    LINK_HISTORY = "link-history"
    PUBLISH = "publish"
    SYNC_COLLECTIONS = "sync-collections"
    SYNC = "sync"
    LISTEN = "listen"
    SUBMIT = "submit"


def _positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be a whole number of at least 1")
    return number


def create_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="instagram-publisher",
        description="Log in to Instagram, publish images and videos, share posts, download saved collections, "
        "and collect, show and submit statistics.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    stats = commands.add_parser(
        Command.STATS,
        help="refresh and show followers and post totals for the configured account",
        description="Refresh followers and live posts, submit once if configured, then show this account's statistics.",
    )
    stats.add_argument("--offline", action="store_true", help="read SQLite only, without Instagram or API calls")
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
    publish = commands.add_parser(Command.PUBLISH, help="post images and videos, or share an existing post or Reel")
    publish.add_argument(
        "source",
        help="file, or folder to post in filename order. For story and repost also a link to a post or Reel "
        "without the query string; for repost also a file saved by sync-collections or yt-dlp",
    )
    publish.add_argument(
        "--as",
        dest="kind",
        choices=[*(upload_type.value for upload_type in UploadType), RepostKind.REPOST.value],
        required=True,
        help="reel: videos; story: images, videos or a link; photo: images; "
        "carousel: a folder of images as one post; repost: like the button in the app",
    )
    publish.add_argument(
        "--caption",
        help="text for reel, photo or carousel; a file such as beach.instagram.txt or beach.txt "
        "next to beach.jpg replaces it",
    )
    publish.add_argument(
        "--ai-label",
        action="store_true",
        help=f"mark each reel as AI-generated; exit code {EXIT_AI_LABEL_UNCONFIRMED} if the label is not confirmed",
    )
    publish.add_argument("--dry-run", action="store_true", help="check the source without contacting Instagram")
    publish.add_argument(
        "--again", action="store_true", help="post files whose earlier post expired, or share a post again"
    )
    sync_collections = commands.add_parser(
        Command.SYNC_COLLECTIONS,
        help="download missing posts from one saved collection per run",
        description="Download missing media and captions from one saved collection per run.",
    )
    sync_collections.add_argument("path", type=Path, help="parent folder for the collection folders")
    sync_collections.add_argument(
        "--limit",
        type=_positive_int,
        default=COLLECTION_POSTS_PER_RUN,
        metavar="N",
        help=f"maximum number of posts to attempt (default: {COLLECTION_POSTS_PER_RUN})",
    )
    commands.add_parser(
        Command.SYNC, help="read the follower count and live media totals once and submit them if configured"
    )
    commands.add_parser(
        Command.LISTEN,
        help=f"read them every {POLL_SECONDS // 60} minutes until Ctrl-C; submit hourly if configured",
    )
    commands.add_parser(Command.SUBMIT, help="send saved follower and media totals without contacting Instagram")
    return parser


def parse_arguments(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = create_argument_parser()
    args = parser.parse_args(argv)
    if args.command == Command.PUBLISH:
        if is_link(args.source) and args.kind not in list(RepostKind):
            parser.error(f"--as {args.kind} needs a file or folder, not a link")
        if args.caption is not None and args.kind in list(RepostKind):
            parser.error("--caption needs --as reel, photo or carousel")
        if args.ai_label and args.kind != UploadType.REEL:
            parser.error("--ai-label needs --as reel")
    return args
