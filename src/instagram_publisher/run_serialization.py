"""Serialize a Statistics run with its optional post insights."""

import json
from dataclasses import asdict
from typing import TYPE_CHECKING

from instagram_publisher.post_insights import PostInsights

if TYPE_CHECKING:
    from instagram_publisher.models import InstagramRun


def _wire_fields(items: list[tuple[str, object]]) -> dict[str, object]:
    # Unavailable insights are omitted, while base counters use null to represent missing values.
    return {
        name: value.model_dump(mode="json", exclude_none=True) if isinstance(value, PostInsights) else value
        for name, value in items
        if name != "insights" or value is not None
    }


def serialize_run(run: "InstagramRun") -> str:
    return json.dumps(asdict(run, dict_factory=_wire_fields))
