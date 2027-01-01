"""Check that a posted Reel carries Instagram's AI label."""

from pathlib import Path

from aiograpi import Client
from pydantic import BaseModel

from instagram_publisher.constants import AI_LABEL_METHOD
from instagram_publisher.errors import AiLabelError, InstagramError
from instagram_publisher.instagram_client import InstagramClient
from instagram_publisher.models import Post


class _LabelInfo(BaseModel):
    gen_ai_detection_method: str | None = None


class _DetectionMethod(BaseModel):
    detection_method: str | None = None


class _Media(BaseModel):
    """Both places where Instagram has been seen to name the label."""

    ai_label_info: _LabelInfo | None = None
    gen_ai_detection_method: _DetectionMethod | None = None


class MediaDetails(BaseModel):
    """The details of one post, reduced to its label."""

    items: tuple[_Media]


async def _has_ai_label(api: Client, media_id: str) -> bool:
    # Not with aiograpi's media_info_v1(): its Media drops the label.
    (media,) = MediaDetails.model_validate(await api.private_request(f"media/{media_id}/info/")).items
    return AI_LABEL_METHOD in (
        media.ai_label_info and media.ai_label_info.gen_ai_detection_method,
        media.gen_ai_detection_method and media.gen_ai_detection_method.detection_method,
    )


def require_ai_label(client: InstagramClient, post: Post) -> None:
    """Raise when Instagram does not confirm the label, because it can ignore the field without an error."""
    online = f"{Path(post.file_path).name} is online as media {post.media_id}"
    try:
        labeled = client.run(_has_ai_label(client.api, post.media_id))
    except InstagramError as error:
        raise AiLabelError(
            f"{online}, but its AI label could not be checked: {error}. "
            "Check it in the Instagram app and do not publish the file again"
        ) from error
    if not labeled:
        raise AiLabelError(
            f"{online} without the AI label. Set it in the Instagram app and do not publish the file again"
        )
