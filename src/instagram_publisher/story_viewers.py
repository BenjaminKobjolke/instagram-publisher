"""Count who viewed and liked a story."""

import json

from aiograpi import Client
from aiograpi.config import SUPPORTED_CAPABILITIES
from pydantic import AliasChoices, BaseModel, ConfigDict, Field

from instagram_publisher.models import StoryCounts


class _User(BaseModel):
    model_config = ConfigDict(coerce_numbers_to_str=True)

    pk: str = Field(validation_alias=AliasChoices("pk", "id"))


class _Viewer(BaseModel):
    user: _User
    has_liked: bool | None = None


class StoryViewersPage(BaseModel):
    """One page of the viewer list, reduced to what is counted."""

    model_config = ConfigDict(coerce_numbers_to_str=True)

    viewers: list[_Viewer]
    next_max_id: str | None = None


async def read_story_counts(api: Client, media_id: str) -> StoryCounts:
    """Read the whole viewer list, because Instagram provides neither a total count nor a time per viewer."""
    # Not with aiograpi's story_viewers(): one unexpected profile field of one viewer makes it reject the whole list.
    liked: dict[str, bool] = {}
    params = {"supported_capabilities_new": json.dumps(SUPPORTED_CAPABILITIES)}
    while True:
        answer = await api.private_request(f"media/{media_id}/list_reel_media_viewer/", params=dict(params))
        page = StoryViewersPage.model_validate(answer)
        liked |= {viewer.user.pk: bool(viewer.has_liked) for viewer in page.viewers}
        if not page.viewers or not page.next_max_id:
            return StoryCounts(views=len(liked), likes=sum(liked.values()))
        params["max_id"] = page.next_max_id
