"""Command line for the Instagram login and the recorded statistics."""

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
from instagram_publisher.errors import AppError
from instagram_publisher.instagram_client import InstagramClient
from instagram_publisher.models import PostKind
from instagram_publisher.settings import DEFAULT_LOG_LEVEL, Settings
from instagram_publisher.store import PostStore

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_INTERRUPTED = 130

# Categories used for emoji, skin tones, joiners, variants, and spaces.
_EMOJI_CATEGORIES = {"So", "Sk", "Cf", "Mn", "Zs"}


def create_argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="instagram-publisher",
        description="Log in to Instagram and show locally recorded story and post statistics.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("stats", help="print the latest recorded totals for each post")
    login = commands.add_parser(
        "login",
        help="log in to Instagram and save the session; the only command that may ask for input",
        description="Log in to Instagram and save the session. "
        "This is the only command that prompts: it asks for a code when Instagram sends one.",
    )
    login.add_argument("--code", default="", help="two-factor authentication code")
    return parser


def _is_emoji_only(text: str) -> bool:
    categories = {unicodedata.category(char) for char in text}
    return "So" in categories and categories <= _EMOJI_CATEGORIES


def _stats(store: PostStore) -> int:
    for entry in store.stats():
        posted_at = datetime.fromtimestamp(entry.post.posted_at).strftime("%Y-%m-%d %H:%M")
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


def _login(client: InstagramClient, code: str) -> int:
    print(f"logged in as {client.login(code, _ask_code)}")
    return EXIT_OK


def _run(args: argparse.Namespace, settings: Settings) -> int:
    if args.command == "login":
        with InstagramClient(settings) as client:
            return _login(client, args.code)
    with PostStore(settings.db_path) as store:
        if args.command == "stats":
            return _stats(store)
        raise AppError(f"Unsupported command: {args.command}")


def main(argv: Sequence[str] | None = None) -> int:
    args = create_argument_parser().parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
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
        AppLogger.warning("Interrupted.")
        return EXIT_INTERRUPTED


if __name__ == "__main__":
    sys.exit(main())
