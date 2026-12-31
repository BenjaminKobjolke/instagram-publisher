"""Validated aggregate measurements from a single feed post observation."""

import re
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Annotated, Self

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    ValidationError,
    field_validator,
    model_validator,
)

from instagram_publisher.app_logger import AppLogger

_MAX_INSIGHT_COUNT = 9_007_199_254_740_991
_InsightCount = Annotated[int, Field(strict=True, ge=0, le=_MAX_INSIGHT_COUNT)]
_COUNT_VALIDATOR: TypeAdapter[int] = TypeAdapter(_InsightCount, config=ConfigDict(hide_input_in_errors=True))
_MEDIA_PK = re.compile(r"[1-9][0-9]*")
_MISSING = object()
_JSON_TYPE_NAMES = {
    bool: "boolean",
    dict: "object",
    float: "number",
    int: "integer",
    list: "array",
    str: "string",
    type(None): "null",
}


def _has_errors(value: object) -> bool:
    return isinstance(value, dict) and bool(value.get("error") or value.get("errors"))


class PostInsights(BaseModel):
    """Keep the original observation time and distinguish missing metrics from measured zeros."""

    model_config = ConfigDict(frozen=True, strict=True, hide_input_in_errors=True, extra="forbid")

    observed_at: AwareDatetime
    reach: _InsightCount | None = Field(default=None, title="accounts reached")
    saves: _InsightCount | None = Field(default=None, title="saves")
    shares: _InsightCount | None = Field(default=None, title="shares")
    profile_visits: _InsightCount | None = Field(default=None, title="profile visits")
    follows: _InsightCount | None = Field(default=None, title="new follows from this post")
    reposts: _InsightCount | None = Field(default=None, title="reposts by others")
    average_watch_time_ms: _InsightCount | None = Field(default=None, title="average watch time")

    @field_validator("observed_at")
    @classmethod
    def _normalize_observation(cls, value: datetime) -> datetime:
        return value.astimezone(UTC)

    @model_validator(mode="after")
    def _require_measurement(self) -> Self:
        if not self.model_dump(exclude={"observed_at"}, exclude_none=True):
            raise ValueError("An insights observation needs at least one measurement.")
        return self


def is_media_pk(media_id: str) -> bool:
    """Accept the canonical positive decimal form used for feed post IDs."""
    return _MEDIA_PK.fullmatch(media_id) is not None


def post_insights_response_failed(response: object) -> bool:
    """Distinguish a reported service error from an omitted measurement."""
    return isinstance(response, dict) and (_has_errors(response) or _has_errors(response.get("inline_insights_node")))


def _insight_object(value: object) -> Mapping[str, object]:
    if not isinstance(value, dict) or _has_errors(value):
        return {}
    return value


def _matches_id(response: Mapping[str, object], key: str, expected: str) -> bool:
    if key not in response:
        return True
    value = response[key]
    return value == expected or (type(value) is int and str(value) == expected)


def _value_type(value: object) -> str:
    if value is _MISSING:
        return "absent"
    return _JSON_TYPE_NAMES.get(type(value), "unknown")


def _validate_reading(observed_at: datetime, raw_metrics: Mapping[str, object]) -> PostInsights | None:
    measurements: dict[str, int] = {}
    for metric, value in raw_metrics.items():
        if value is _MISSING or value is None:
            continue
        try:
            measurements[metric] = _COUNT_VALIDATOR.validate_python(value)
        except ValidationError:
            continue
    return PostInsights.model_validate({"observed_at": observed_at, **measurements}) if measurements else None


def parse_post_insights(
    response: object, *, media_id: str, account_id: str, observed_at: datetime
) -> PostInsights | None:
    """Read known aggregate fields, using the time the caller received the response."""
    media = _insight_object(response)
    if not _matches_id(media, "instagram_media_id", media_id) or not _matches_id(
        media, "instagram_media_owner_id", account_id
    ):
        return None

    inline_node = media.get("inline_insights_node", _MISSING)
    inline = _insight_object(inline_node)
    metrics_node = inline.get("metrics", _MISSING)
    metrics = _insight_object(metrics_node)
    share_node = metrics.get("share_count", _MISSING)
    share = _insight_object(_insight_object(share_node).get("post"))
    raw_metrics = {
        "reach": metrics.get("reach_count", _MISSING),
        "saves": media.get("save_count", _MISSING),
        "shares": share.get("value", _MISSING),
        "profile_visits": metrics.get("owner_profile_views_count", _MISSING),
        "follows": metrics.get("owner_account_follows_count", _MISSING),
        "reposts": metrics.get("repost_count", _MISSING),
        "average_watch_time_ms": metrics.get("average_watch_time_ms", _MISSING),
    }
    AppLogger.debug(
        "Post insight field types",
        inline_insights=_value_type(inline_node),
        metrics=_value_type(metrics_node),
        share_count=_value_type(share_node),
        measurements={metric: _value_type(value) for metric, value in raw_metrics.items() if value is not _MISSING},
    )
    return _validate_reading(observed_at, raw_metrics) if inline else None
