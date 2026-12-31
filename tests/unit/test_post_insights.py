"""Validate one post's aggregate insights from synthetic Instagram responses."""

import json
from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from instagram_publisher.post_insights import PostInsights, parse_post_insights

MEDIA_ID = "123"
ACCOUNT_ID = "456"
OBSERVED_AT = datetime(2026, 12, 30, 12, 30, 1, 125000, tzinfo=UTC)
MAX_COUNT = 9007199254740991
PRIVATE_TEXT = "Private Instagram response text"


def _read(response: object) -> PostInsights | None:
    return parse_post_insights(response, media_id=MEDIA_ID, account_id=ACCOUNT_ID, observed_at=OBSERVED_AT)


def test_sparse_reading_preserves_measured_zero_and_omits_share_rate() -> None:
    result = _read(
        {
            "id": "different-graph-id",
            "instagram_media_id": int(MEDIA_ID),
            "instagram_media_owner_id": ACCOUNT_ID,
            "save_count": 4,
            "inline_insights_node": {
                "metrics": {
                    "owner_account_follows_count": 0,
                    "owner_profile_views_count": 3,
                    "share_rate": 1.6,
                    "share_count": {"story": {"value": 20}, "direct": {"value": 37}},
                    "audience_details": PRIVATE_TEXT,
                }
            },
        }
    )

    assert result is not None
    assert result.observed_at == OBSERVED_AT
    assert json.loads(result.model_dump_json(exclude_none=True)) == {
        "observed_at": "2026-12-30T12:30:01.125000Z",
        "saves": 4,
        "profile_visits": 3,
        "follows": 0,
    }


def test_reading_recognizes_each_explicit_path() -> None:
    result = _read(
        {
            "save_count": MAX_COUNT,
            "inline_insights_node": {
                "metrics": {
                    "reach_count": MAX_COUNT,
                    "share_count": {"post": {"value": 8}, "story": {"value": 33}},
                    "owner_profile_views_count": 6,
                    "owner_account_follows_count": 5,
                    "repost_count": 2,
                    "average_watch_time_ms": 1300,
                }
            },
        }
    )

    assert result == PostInsights(
        observed_at=OBSERVED_AT,
        reach=MAX_COUNT,
        saves=MAX_COUNT,
        shares=8,
        profile_visits=6,
        follows=5,
        reposts=2,
        average_watch_time_ms=1300,
    )


@pytest.mark.parametrize("invalid", [True, False, -1, MAX_COUNT + 1, 2.0, "4", "--", None, {"value": 4}])
def test_bad_count_does_not_discard_valid_siblings(invalid: object) -> None:
    result = _read(
        {
            "save_count": invalid,
            "inline_insights_node": {
                "metrics": {"reach_count": invalid, "owner_account_follows_count": 0},
            },
        }
    )

    assert result == PostInsights(observed_at=OBSERVED_AT, follows=0)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("instagram_media_id", "999"),
        ("instagram_media_owner_id", 999),
        ("instagram_media_id", f"{MEDIA_ID}_{ACCOUNT_ID}"),
        ("instagram_media_id", None),
        ("instagram_media_owner_id", True),
    ],
)
def test_rejects_mismatched_or_invalid_explicit_id(field: str, value: object) -> None:
    assert _read({"inline_insights_node": {"metrics": {"reach_count": 8}}, field: value}) is None


@pytest.mark.parametrize("node", [None, [], {}, PRIVATE_TEXT])
def test_missing_or_malformed_inline_node_is_unavailable(node: object) -> None:
    assert _read({"save_count": 4, "inline_insights_node": node}) is None


def test_missing_inline_node_is_unavailable_even_with_save_count() -> None:
    assert _read({"save_count": 4}) is None


def test_extra_values_cannot_stand_in_for_aggregate_counts() -> None:
    assert (
        _read(
            {
                "viewer_has_saved": True,
                "viewer_can_reshare": True,
                "inline_insights_node": {
                    "metrics": {
                        "impressions": 500,
                        "viewers": 400,
                        "average_watch_time": 14,
                        "average_watch_time_seconds": 9,
                        "duration": 30,
                        "viewer_has_reposted": True,
                        "share_count": {"post": {"rate": 1.6}},
                    }
                },
            }
        )
        is None
    )


def test_malformed_nested_groups_do_not_discard_top_level_count() -> None:
    assert _read(
        {
            "save_count": 4,
            "inline_insights_node": {"metrics": {"share_count": {"post": [PRIVATE_TEXT]}}},
        }
    ) == PostInsights(observed_at=OBSERVED_AT, saves=4)
    assert _read(
        {
            "save_count": 4,
            "inline_insights_node": {"metrics": [PRIVATE_TEXT]},
        }
    ) == PostInsights(observed_at=OBSERVED_AT, saves=4)


def test_errored_media_and_inline_nodes_are_unavailable(capsys: pytest.CaptureFixture[str]) -> None:
    inline_node = {"metrics": {"reach_count": 9}}
    assert _read({"inline_insights_node": inline_node, "errors": [PRIVATE_TEXT], "save_count": 4}) is None
    assert _read({"inline_insights_node": {**inline_node, "error": PRIVATE_TEXT}, "save_count": 4}) is None
    captured = capsys.readouterr()
    assert PRIVATE_TEXT not in captured.err
    assert PRIVATE_TEXT not in captured.out


def test_errored_share_node_does_not_discard_sibling_metrics() -> None:
    result = _read(
        {
            "inline_insights_node": {
                "metrics": {
                    "reach_count": 8,
                    "share_count": {"post": {"errors": [PRIVATE_TEXT], "value": 9}},
                }
            },
        }
    )

    assert result == PostInsights(observed_at=OBSERVED_AT, reach=8)


def test_reading_normalizes_observation_to_utc_and_is_immutable() -> None:
    offset_time = OBSERVED_AT.replace(microsecond=0).astimezone(timezone(timedelta(hours=2)))
    result = PostInsights(observed_at=offset_time, saves=0)

    assert json.loads(result.model_dump_json(exclude_none=True)) == {
        "observed_at": "2026-12-30T12:30:01Z",
        "saves": 0,
    }
    with pytest.raises(ValidationError, match="frozen"):
        result.saves = 1


def test_reading_requires_a_measured_count_and_an_aware_observation_time() -> None:
    with pytest.raises(ValidationError, match="measurement"):
        PostInsights(observed_at=OBSERVED_AT)
    with pytest.raises(ValidationError, match="timezone"):
        PostInsights(observed_at=OBSERVED_AT.replace(tzinfo=None), reach=0)


def test_validation_error_hides_private_input() -> None:
    with pytest.raises(ValidationError) as error:
        PostInsights.model_validate({"observed_at": OBSERVED_AT, "reach": PRIVATE_TEXT})

    assert PRIVATE_TEXT not in str(error.value)
