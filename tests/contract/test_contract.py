"""Contract: the JSON this tool submits matches the instagramSubmitRun request schema."""

import json
from datetime import datetime
from pathlib import Path

import pytest
from statistics_api_supplier.testing import validate_against_contract

from instagram_publisher.models import PostKind, Repost, RepostKind, Totals
from instagram_publisher.post_insights import PostInsights
from instagram_publisher.store import PostStore
from instagram_publisher.submitter import build_run
from tests.helpers import NOW, TEST_ACCOUNT, make_post

OPENAPI = Path(__file__).parents[2] / "contract" / "openapi.json"


@pytest.mark.skipif(not OPENAPI.exists(), reason="contract/ is not checked out")
@pytest.mark.parametrize(
    ("opted_in", "observed_at", "metrics"),
    [
        (False, "2027-01-15T08:30:01Z", {"saves": 4}),
        (True, "2027-01-15T08:30:01.123456Z", {"saves": 4, "follows": 0}),
        (
            True,
            "2027-01-15T08:30:01Z",
            {
                "reach": 9_007_199_254_740_991,
                "saves": 4,
                "shares": 1,
                "profile_visits": 3,
                "follows": 0,
                "reposts": 2,
                "average_watch_time_ms": 1250,
            },
        ),
    ],
    ids=["legacy", "sparse", "full"],
)
def test_submitted_run_matches_the_contract(
    store: PostStore, opted_in: bool, observed_at: str, metrics: dict[str, int]
) -> None:
    store.add_post(make_post("1"))
    store.add_post(make_post("2", kind=PostKind.POST))
    store.save_totals("1", "2027-01-15", Totals(3, 2, 1))
    store.save_totals("2", "2027-01-15", Totals(None, 2, 1))
    store.save_repost(Repost(TEST_ACCOUNT.account_id, RepostKind.REPOST, "DhHpkwuNMXD", NOW))
    store.save_followers(TEST_ACCOUNT.account_id, 0, NOW - 2 * 86400)
    store.save_followers(TEST_ACCOUNT.account_id, 1284, NOW)
    store.insights.save(
        "2", PostInsights.model_validate({"observed_at": datetime.fromisoformat(observed_at), **metrics})
    )
    fetched_at = "2027-01-15T10:00:00+00:00"
    run = (
        build_run(store, TEST_ACCOUNT.account_id, fetched_at, submit_post_insights=True)
        if opted_in
        else build_run(store, TEST_ACCOUNT.account_id, fetched_at)
    )
    assert len(run.posts) == 3
    assert [day.followers for day in run.daily] == [0, None, 1284]
    payload = json.loads(run.to_json())
    validate_against_contract(payload, OPENAPI, "instagramSubmitRun")
    insight_posts = {post["media_id"]: post["insights"] for post in payload["posts"] if "insights" in post}
    assert insight_posts == ({"2": {"observed_at": observed_at, **metrics}} if opted_in else {})
