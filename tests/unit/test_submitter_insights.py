"""Verify that Statistics submission sends only opted-in, eligible feed insights."""

import json
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from statistics_api_supplier import StatisticsApiClient

from instagram_publisher.cli import main
from instagram_publisher.models import PostKind, Repost, RepostKind, Totals
from instagram_publisher.post_insights import PostInsights
from instagram_publisher.store import PostStore
from instagram_publisher.submitter import build_run
from tests.helpers import NOW, OTHER_ACCOUNT, TEST_ACCOUNT, make_post, newest, open_store

OBSERVED_AT = "2027-01-15T07:59:45.123456Z"
FETCHED_AT = "2027-01-15T09:00:00+00:00"
TODAY = "2027-01-15"
TOTALS = Totals(None, 3, 0)
READING = PostInsights(observed_at=datetime.fromisoformat(OBSERVED_AT), saves=4, follows=0)
WIRE_READING = {"observed_at": OBSERVED_AT, "saves": 4, "follows": 0}


def test_opted_in_run_adds_only_the_latest_reading_for_eligible_posts(store: PostStore) -> None:
    owner = TEST_ACCOUNT.account_id
    store.add_post(make_post("feed", kind=PostKind.POST, posted_at=NOW - 29 * 86400))
    store.add_post(make_post("empty", kind=PostKind.POST))
    store.add_post(make_post("story"))
    store.add_post(make_post("unsynced", kind=PostKind.POST))
    store.add_post(make_post("expired", kind=PostKind.POST, posted_at=NOW - 30 * 86400))
    store.add_post(make_post("future", kind=PostKind.POST, posted_at=NOW + 86400))
    store.add_post(make_post("other", account=OTHER_ACCOUNT, kind=PostKind.POST))
    for media_id in ("feed", "empty", "story", "other"):
        store.save_totals(media_id, TODAY, TOTALS)
    store.save_totals("expired", "2026-12-16", TOTALS)
    store.save_totals("future", "2027-01-16", TOTALS)
    for media_id in ("feed", "story", "unsynced", "expired", "future", "other"):
        store.insights.save(media_id, READING)
    earlier = PostInsights(observed_at=READING.observed_at - timedelta(days=1), shares=6)
    store.insights.save("feed", earlier)
    store.save_repost(Repost(owner, RepostKind.REPOST, "CODE", NOW))

    legacy = json.loads(build_run(store, owner, FETCHED_AT).to_json())
    enabled = json.loads(build_run(store, owner, FETCHED_AT, submit_post_insights=True).to_json())
    assert [row["media_id"] for row in enabled["posts"]] == ["feed", "empty", "story", "repost:CODE"]
    assert enabled["posts"][0].pop("insights") == WIRE_READING
    assert all("insights" not in row for row in legacy["posts"])
    assert enabled == legacy
    assert legacy["posts"][0]["views"] is None
    assert legacy["daily"][-1] == {"date": TODAY, "views": 0, "likes": 9, "replies": 0, "followers": None}


@pytest.mark.usefixtures("clock")
@pytest.mark.parametrize("command", ["submit", "sync", "stats", "listen"])
@pytest.mark.parametrize("opt_in", ["0", "1"])
def test_cli_submission_honors_the_insights_setting(
    command: str,
    opt_in: str,
    set_env: Callable[[], Path],
    cli_client: MagicMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_path = set_env()
    monkeypatch.setenv("IGP_STATISTICS_API_URL", "http://api.test")
    monkeypatch.setenv("IGP_STATISTICS_API_KEY", "supplier-secret")
    monkeypatch.setenv("IGP_SUBMIT_POST_INSIGHTS", opt_in)
    monkeypatch.setattr("instagram_publisher.submitter.fetched_at_now", lambda: FETCHED_AT)
    with open_store(db_path) as store:
        store.add_post(make_post("1", kind=PostKind.POST, posted_at=NOW - 60))
        store.save_totals("1", TODAY, TOTALS)
        store.insights.save("1", READING)

    cli_client.newest_posts.return_value = newest({"1": TOTALS})
    with (
        patch.object(StatisticsApiClient, "submit_run", autospec=True) as sent,
        patch.object(time, "sleep", autospec=True, side_effect=KeyboardInterrupt),
    ):
        assert main([command]) == 0
    sent.assert_called_once()
    payload = json.loads(sent.call_args.args[1])
    (row,) = payload["posts"]
    assert payload["fetched_at"] == FETCHED_AT
    assert (row["media_id"], row["views"], row["likes"]) == ("1", None, 3)
    if opt_in == "1":
        assert row["insights"] == WIRE_READING
    else:
        assert "insights" not in row
    if command == "submit":
        assert cli_client.mock_calls == []


def test_insights_opt_in_does_not_configure_a_supplier(
    set_env: Callable[[], Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    set_env()
    monkeypatch.setenv("IGP_SUBMIT_POST_INSIGHTS", "1")
    with patch.object(StatisticsApiClient, "submit_run", autospec=True) as sent:
        assert main(["submit"]) == 1
    sent.assert_not_called()
    assert "IGP_STATISTICS_API_URL and IGP_STATISTICS_API_KEY are not set" in capsys.readouterr().err
