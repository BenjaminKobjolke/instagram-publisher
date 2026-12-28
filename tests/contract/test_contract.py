"""Contract: the JSON this tool submits matches the instagramSubmitRun request schema."""

import json
from pathlib import Path

import pytest
from statistics_api_supplier.testing import validate_against_contract

from instagram_publisher.models import PostKind, Repost, RepostKind, Totals
from instagram_publisher.store import PostStore
from instagram_publisher.submitter import build_run
from tests.helpers import NOW, TEST_ACCOUNT, make_post

OPENAPI = Path(__file__).parents[2] / "contract" / "openapi.json"


@pytest.mark.skipif(not OPENAPI.exists(), reason="contract/ is not checked out")
def test_submitted_run_matches_the_contract(store: PostStore) -> None:
    store.add_post(make_post("1"))
    store.add_post(make_post("2", kind=PostKind.POST))
    store.save_totals("1", "2027-01-15", Totals(3, 2, 1))
    store.save_totals("2", "2027-01-15", Totals(None, 2, 1))
    store.save_repost(Repost(TEST_ACCOUNT.account_id, RepostKind.REPOST, "DhHpkwuNMXD", NOW))
    store.save_followers(TEST_ACCOUNT.account_id, 0, NOW - 2 * 86400)
    store.save_followers(TEST_ACCOUNT.account_id, 1284, NOW)
    run = build_run(store, TEST_ACCOUNT.account_id, "2027-01-15T10:00:00+00:00")
    assert len(run.posts) == 3
    assert [day.followers for day in run.daily] == [0, None, 1284]
    validate_against_contract(json.loads(run.to_json()), OPENAPI, "instagramSubmitRun")
