"""Rows and counters for what the account posted, also in the Instagram app."""

from collections.abc import Iterable

from aiograpi import Client
from aiograpi.types import Media, Story
from publisher_library.constants import CAPTION_PREVIEW_CHARS

from instagram_publisher.constants import (
    FEED_PAGE_SIZE,
    MEDIA_TYPE_ALBUM,
    MEDIA_TYPE_PHOTO,
    MEDIA_TYPE_VIDEO,
    POST_LINK,
    SHORT_CODE_CHARS,
)
from instagram_publisher.errors import MALFORMED_ANSWER, InstagramError
from instagram_publisher.models import AccountIdentity, NewestPosts, Post, PostKind, Totals

_TYPE_NAMES = {MEDIA_TYPE_PHOTO: "photo", MEDIA_TYPE_VIDEO: "video", MEDIA_TYPE_ALBUM: "carousel"}


def _app_post(media: Media | Story, kind: PostKind, account: AccountIdentity) -> Post:
    """Describe the media like a post from the app; the store keeps what publish recorded."""
    code = media.code[:SHORT_CODE_CHARS]
    # Instagram sends no caption with a story.
    caption = " ".join(media.caption_text.split()) if isinstance(media, Media) else ""
    label = caption[:CAPTION_PREVIEW_CHARS].rstrip()
    if not label:
        label = f"App {kind.value} ({_TYPE_NAMES.get(media.media_type, 'media')})"
    return Post(
        media_id=str(media.pk),
        account=account.username,
        kind=kind,
        file_path=POST_LINK.format(code=code),
        sha256="",
        posted_at=int(media.taken_at.timestamp()),
        account_id=account.account_id,
        title=f"{label} [{code}]",
    )


def _own_posts(medias: Iterable[Media | Story], kind: PostKind, account: AccountIdentity) -> list[Post]:
    """Leave out the media of others, such as posts that name the account as a co-author."""
    return [_app_post(media, kind, account) for media in medias if str(media.user.pk) == account.account_id]


async def read_stories(api: Client, account: AccountIdentity) -> list[Post]:
    try:
        return _own_posts(await api.user_stories_v1(account.account_id), PostKind.STORY, account)
    except MALFORMED_ANSWER:
        raise InstagramError("Instagram sent an unusable list of stories") from None


async def read_newest_posts(api: Client, account: AccountIdentity) -> NewestPosts:
    # shortcut: only the newest FEED_PAGE_SIZE own posts are refreshed; Instagram has no request for the
    # counters of given ids. Read posts one by one with media_info if tool posts fall off the first page.
    try:
        medias, _ = await api.user_medias_paginated_v1(api.user_id, FEED_PAGE_SIZE)
        totals = {
            str(media.pk): Totals(
                # A missing play count can arrive as 0.
                views=(media.play_count or media.view_count or 0) if media.media_type == MEDIA_TYPE_VIDEO else None,
                likes=media.like_count,
                replies=media.comment_count or 0,
            )
            for media in medias
        }
        return NewestPosts(totals, _own_posts(medias, PostKind.POST, account))
    except MALFORMED_ANSWER:
        raise InstagramError("Instagram sent an unusable list of posts") from None
