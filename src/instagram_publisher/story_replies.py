"""Read replies to stories from direct messages."""

import re
from typing import Annotated, Any

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

from instagram_publisher.constants import STORY_REPLY_TYPES
from instagram_publisher.models import Reply


def parse_media_id(raw: Any) -> str:
    """Read the PK from a number or <pk>_<user id> and keep raw input out of logged errors."""
    match = re.fullmatch(r"([0-9]+)(_[0-9]+)?", str(raw)) if isinstance(raw, int | str) else None
    if match is None:
        raise ValueError("media ID is missing or malformed")
    return match[1]


def _parse_shared_media(raw: Any) -> str:
    if not isinstance(raw, dict):
        raise ValueError("media is missing")
    return parse_media_id(raw.get("pk") or raw.get("id"))


class _PrivateModel(BaseModel):
    # Validation errors are logged and must not show the text of private chats.
    model_config = ConfigDict(hide_input_in_errors=True)


class _ReelShare(_PrivateModel):
    type: str
    text: str | None = None
    media_id: Annotated[str, BeforeValidator(_parse_shared_media)] = Field(alias="media")


def parse_story_reply(message_id: str, reel_share: dict[str, Any]) -> Reply | None:
    """Convert the reel_share of a direct message; None when it is not a reply to a story."""
    share = _ReelShare.model_validate(reel_share)
    if share.type not in STORY_REPLY_TYPES:
        return None
    return Reply(message_id, share.media_id, share.text or "")
