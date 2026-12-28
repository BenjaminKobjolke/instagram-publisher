"""Argument definitions and validation for the Instagram Publisher CLI."""

import argparse
from collections.abc import Sequence
from enum import StrEnum
from pathlib import Path

from instagram_publisher.constants import COLLECTION_POSTS_PER_RUN, ENV_IG_USERNAME, POLL_SECONDS
from instagram_publisher.models import PostKind, RepostKind


class Command(StrEnum):
    STATS = "stats"
    LOGIN = "login"
    LINK_HISTORY = "link-history"
    PUBLISH = "publish"
    REPOST = "repost"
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
        "source",
        help="link to the post or Reel without the query string, or a file saved by sync-collections or yt-dlp",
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
    if args.command == Command.PUBLISH and args.kind == PostKind.STORY and args.caption is not None:
        parser.error("--caption needs --as post, stories have no caption")
    return args
