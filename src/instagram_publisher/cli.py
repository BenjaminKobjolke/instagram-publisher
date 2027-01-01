"""Command line for Instagram login, publishing, reposting, collection downloads and statistics."""

import argparse
import io
import os
import sqlite3
import sys
import unicodedata
from collections.abc import Iterable, Sequence
from decimal import Decimal
from pathlib import Path

from dotenv import load_dotenv
from publisher_library import format_local_time, format_preview

from instagram_publisher.account_history import AccountHistory, quote_names
from instagram_publisher.app_logger import AppLogger
from instagram_publisher.cli_parser import Command, parse_arguments
from instagram_publisher.collection_client import CollectionClient
from instagram_publisher.collection_sync import CollectionSync
from instagram_publisher.collector import Collector
from instagram_publisher.constants import ENV_STATISTICS_API_KEY, ENV_STATISTICS_API_URL, EXIT_AI_LABEL_UNCONFIRMED
from instagram_publisher.errors import AiLabelError, AppError, ConfigError
from instagram_publisher.instagram_client import InstagramClient
from instagram_publisher.models import PostKind, RepostKind, SelectedFile, UploadType
from instagram_publisher.post_insights import PostInsights
from instagram_publisher.publisher import Publisher
from instagram_publisher.reposter import Reposter, is_link, post_code
from instagram_publisher.settings import DEFAULT_LOG_LEVEL, ENV_FILE, Settings
from instagram_publisher.store import PostStore
from instagram_publisher.submitter import Submitter

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_INTERRUPTED = 130

# Categories used for emoji, skin tones, joiners, variants, and spaces.
_EMOJI_CATEGORIES = {"So", "Sk", "Cf", "Mn", "Zs"}


def _is_emoji_only(text: str) -> bool:
    categories = {unicodedata.category(char) for char in text}
    return "So" in categories and categories <= _EMOJI_CATEGORIES


def _print_post_insights(insights: PostInsights) -> None:
    observed_at = insights.observed_at.replace(tzinfo=None).isoformat(sep=" ")
    print(f"  Insights observed at {observed_at} UTC")
    measurements: dict[str, int] = insights.model_dump(exclude={"observed_at"}, exclude_none=True)
    parts = []
    for metric, value in measurements.items():
        label = PostInsights.model_fields[metric].title or metric.replace("_", " ")
        displayed = f"{Decimal(value) / 1000:,.3f} s" if metric == "average_watch_time_ms" else f"{value:,}"
        parts.append(f"{displayed} {label}")
    print("    " + "  ".join(parts))


def _stats(store: PostStore, username: str) -> None:
    account = store.history.confirmed(username)
    latest = store.latest_followers(account.account_id)
    print(f"Instagram: @{account.username}")
    if latest is None:
        print("Followers: not synced yet")
    else:
        print(f"Followers: {latest.followers:,}")
        print(f"Last updated: {format_local_time(latest.observed_at)}")
    for entry in store.stats(account.account_id):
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
        if entry.insights is not None:
            _print_post_insights(entry.insights)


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


def _print_selection(
    selection: Iterable[SelectedFile], dry_run: bool = False, again: bool = False, ai_label: bool = False
) -> None:
    for file in selection:
        if file.already_posted:
            print(f"skip  {file.path.name}")
        elif dry_run:
            preview = format_preview(
                file.path.name, file.expired_post_at, file.needs_shrinking, again=again, caption=file.caption
            )
            print(f"{preview}  (AI label)" if ai_label else preview)


def _publish(publisher: Publisher, args: argparse.Namespace) -> int:
    source = Path(args.source), UploadType(args.kind), args.caption or ""
    if args.dry_run:
        _print_selection(publisher.select(*source), dry_run=True, again=args.again, ai_label=args.ai_label)
        return EXIT_OK
    files = publisher.read_files(*source)
    for post in publisher.publish(files, _print_selection, again=args.again, ai_label=args.ai_label):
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


def _sync_collections(sync: CollectionSync, parent: Path, limit: int) -> int:
    def report(path: Path) -> None:
        print(f"downloaded  {path.parent.name}  {path.name}", flush=True)

    result = sync.sync(parent, limit, report)
    if result is None:
        print("no collections found")
        return EXIT_OK
    status = ", limit reached" if result.limit_reached else ""
    print(f"{result.collection}: {result.downloaded} posts downloaded, {result.failed} failed{status}")
    return EXIT_FAILED if result.failed else EXIT_OK


def _sync(collector: Collector, submitter: Submitter | None, *, summary: bool = True) -> int:
    try:
        result = collector.sync()
    except AppError as error:
        if submitter:
            submitter.report_error(str(error))
        raise
    if summary:
        followers = "unavailable" if result.followers is None else f"{result.followers:,}"
        print(f"{result.synced} media updated, {result.failed} failed, followers: {followers}")
    failure = result.failure
    if submitter:
        try:
            _submit(submitter, summary=summary)
        finally:
            # After the submit: the stored run clears the error.
            if failure:
                submitter.report_error(failure)
    return EXIT_FAILED if failure else EXIT_OK


def _listen(collector: Collector) -> int:
    try:
        collector.listen()
    except KeyboardInterrupt:
        AppLogger.info("Stopped")
    return EXIT_OK


def _submit(submitter: Submitter | None, *, summary: bool = True) -> int:
    if submitter is None:
        raise ConfigError(f"{ENV_STATISTICS_API_URL} and {ENV_STATISTICS_API_KEY} are not set, see .env.example")
    run = submitter.submit()
    if summary:
        print(f"{len(run.posts)} posts and {len(run.daily)} days submitted")
    return EXIT_OK


def _run(args: argparse.Namespace, settings: Settings) -> int:
    if args.command == Command.SYNC_COLLECTIONS:
        with InstagramClient(settings) as client:
            return _sync_collections(CollectionSync(client, CollectionClient(client)), args.path, args.limit)

    with PostStore(settings.db_path) as store:
        if args.command == Command.STATS and args.offline:
            _stats(store, settings.username)
            return EXIT_OK
        if args.command == Command.LINK_HISTORY:
            return _link_history(store.history, settings.username, args)
        api = settings.statistics_api
        submitter = (
            Submitter(api, store, settings.username, submit_post_insights=settings.submit_post_insights)
            if api
            else None
        )
        if args.command == Command.SUBMIT:
            return _submit(submitter)
        return _run_online(args, settings, store, submitter)


def _run_online(args: argparse.Namespace, settings: Settings, store: PostStore, submitter: Submitter | None) -> int:
    with InstagramClient(settings) as client:
        if args.command == Command.LOGIN:
            return _login(client, store, args.code)
        if args.command == Command.PUBLISH:
            if args.kind == RepostKind.REPOST or is_link(args.source):
                return _repost(Reposter(client, store, settings), args)
            return _publish(Publisher(client, store, settings), args)
        if args.command == Command.SYNC:
            return _sync(Collector(client, store, settings), submitter)
        if args.command == Command.STATS:
            try:
                status = _sync(Collector(client, store, settings), submitter, summary=False)
            except (AppError, OSError) as error:
                AppLogger.warning("Statistics refresh failed, showing saved data", error=error)
                status = EXIT_FAILED
            _stats(store, settings.username)
            return status
        if args.command == Command.LISTEN:
            return _listen(Collector(client, store, settings, submitter))
    raise AppError(f"Unsupported command: {args.command}")


def main(argv: Sequence[str] | None = None) -> int:
    args = parse_arguments(argv)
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
        return EXIT_AI_LABEL_UNCONFIRMED if isinstance(error, AiLabelError) else EXIT_FAILED
    except KeyboardInterrupt:
        AppLogger.warning("Interrupted.")
        return EXIT_INTERRUPTED


if __name__ == "__main__":
    sys.exit(main())
