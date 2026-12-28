import json
from dataclasses import replace
from datetime import datetime
from http.client import BadStatusLine
from pathlib import Path
from unittest.mock import patch

import pytest
from statistics_api_supplier import StatisticsApiClient, SupplierConfig
from statistics_api_supplier.testing import api_stub

from instagram_publisher.errors import SubmitError
from instagram_publisher.models import (
    AccountIdentity,
    InstagramRun,
    PostKind,
    Reply,
    Repost,
    RepostKind,
    RunDay,
    RunPost,
    Totals,
)
from instagram_publisher.store import PostStore
from instagram_publisher.submitter import Submitter, build_run
from tests.helpers import OTHER_ACCOUNT, TEST_ACCOUNT, UNLINK_POSTS, make_post, run_sql

FETCHED_AT = "2026-12-22T21:00:00+00:00"
KEY = "supplier-secret"


def at(text: str) -> int:
    return int(datetime.fromisoformat(f"{text}+00:00").timestamp())


def test_follower_days_precede_posts_and_keep_gaps_and_decreases(store: PostStore) -> None:
    owner = TEST_ACCOUNT.account_id
    store.save_followers(owner, 4, at("2026-12-20T09:00:00"))
    store.save_followers(owner, 9, at("2026-12-20T08:30:00"))
    store.save_followers(OTHER_ACCOUNT.account_id, 999, at("2026-12-21T09:00:00"))
    store.save_followers(owner, 0, at("2026-12-22T00:00:00"))
    store.add_post(make_post(posted_at=at("2026-12-22T00:00:00")))
    store.save_totals("AAA", "2026-12-22", Totals(7, 3, 1))
    assert build_run(store, owner, FETCHED_AT).daily == [
        RunDay("2026-12-20", 0, 0, 0, 4),
        RunDay("2026-12-21", 0, 0, 0, None),
        RunDay("2026-12-22", 7, 3, 1, 0),
    ]


def test_follower_only_window_is_30_utc_days(store: PostStore) -> None:
    owner = TEST_ACCOUNT.account_id
    store.save_followers(owner, 5, at("2026-11-22T23:59:59"))
    store.save_followers(owner, 7, at("2026-12-23T00:00:00"))
    assert not build_run(store, owner, FETCHED_AT).daily
    store.save_followers(owner, 4, at("2026-11-23T00:00:00"))
    days = build_run(store, owner, FETCHED_AT).daily
    assert len(days) == 30
    assert days[0] == RunDay("2026-11-23", 0, 0, 0, 4)
    assert days[-1] == RunDay("2026-12-22", 0, 0, 0, None)


def test_run_carries_the_latest_totals_without_any_reply_text(store: PostStore) -> None:
    store.add_post(make_post(file_path="C:/media/01.jpg", posted_at=at("2026-12-21T19:30:00")))
    store.save_reply(Reply("R1", "AAA", "private"))
    store.save_totals("AAA", "2026-12-21", Totals(2, 0, 0))
    store.save_totals("AAA", "2026-12-22", Totals(5, 1, 1))
    run = build_run(store, TEST_ACCOUNT.account_id, FETCHED_AT)
    assert run.posts == [
        RunPost("AAA", PostKind.STORY, "01.jpg", "C:/media/01.jpg", "2026-12-21T19:30:00+00:00", 5, 1, 1)
    ]
    assert run.daily == [RunDay("2026-12-21", 2, 0, 0), RunDay("2026-12-22", 3, 1, 1)]
    assert "private" not in run.to_json()


def test_kind_and_unknown_views_are_written_as_the_contract_names_them(store: PostStore) -> None:
    store.add_post(make_post("STORY", posted_at=at("2026-12-22T10:00:00")))
    store.add_post(make_post("PHOTO", kind=PostKind.POST, posted_at=at("2026-12-22T11:00:00")))
    store.save_totals("STORY", "2026-12-22", Totals(0, 0, 0))
    store.save_totals("PHOTO", "2026-12-22", Totals(None, 3, 0))
    posts = json.loads(build_run(store, TEST_ACCOUNT.account_id, FETCHED_AT).to_json())["posts"]
    assert [(post["kind"], post["views"]) for post in posts] == [("story", 0), ("post", None)]


def test_never_synced_post_is_left_out(store: PostStore) -> None:
    store.add_post(make_post("UNKNOWN", posted_at=at("2026-12-22T10:00:00")))
    store.add_post(make_post("SYNCED", posted_at=at("2026-12-22T11:00:00")))
    store.save_totals("SYNCED", "2026-12-22", Totals(1, 0, 0))
    assert [post.media_id for post in build_run(store, TEST_ACCOUNT.account_id, FETCHED_AT).posts] == ["SYNCED"]


def test_days_are_zero_filled_from_the_first_post(store: PostStore) -> None:
    store.add_post(make_post(posted_at=at("2026-12-20T23:59:59")))
    store.save_totals("AAA", "2026-12-21", Totals(1, 0, 0))
    assert build_run(store, TEST_ACCOUNT.account_id, FETCHED_AT).daily == [
        RunDay("2026-12-20", 0, 0, 0),
        RunDay("2026-12-21", 1, 0, 0),
        RunDay("2026-12-22", 0, 0, 0),
    ]


def test_withdrawn_like_lowers_its_day_to_zero(store: PostStore) -> None:
    store.add_post(make_post(posted_at=at("2026-12-22T10:00:00")))
    store.save_totals("AAA", "2026-12-22", Totals(0, 1, 0))
    assert build_run(store, TEST_ACCOUNT.account_id, FETCHED_AT).daily == [RunDay("2026-12-22", 0, 1, 0)]
    store.save_totals("AAA", "2026-12-22", Totals(0, 0, 0))
    assert build_run(store, TEST_ACCOUNT.account_id, FETCHED_AT).daily == [RunDay("2026-12-22", 0, 0, 0)]


def test_window_is_the_last_30_utc_days(store: PostStore) -> None:
    store.add_post(make_post("OLD", posted_at=at("2026-11-22T23:59:59")))
    store.add_post(make_post("FIRST", posted_at=at("2026-11-23T00:00:00")))
    store.save_totals("OLD", "2026-11-22", Totals(10, 0, 0))
    store.save_totals("OLD", "2026-11-23", Totals(11, 0, 0))
    store.save_totals("FIRST", "2026-11-24", Totals(0, 0, 0))
    run = build_run(store, TEST_ACCOUNT.account_id, FETCHED_AT)
    assert [post.media_id for post in run.posts] == ["FIRST"]
    assert len(run.daily) == 30
    # The new view counts although its post is older than the window; the ten earlier ones do not.
    assert run.daily[0] == RunDay("2026-11-23", 1, 0, 0)


def test_recovered_counters_are_not_sent_as_new_activity(store: PostStore) -> None:
    store.add_post(make_post(posted_at=at("2026-12-18T10:00:00")))
    store.save_totals("AAA", "2026-12-18", Totals(100, 10, 5))
    store.save_totals("AAA", "2026-12-19", Totals(0, 0, 0))
    store.save_totals("AAA", "2026-12-21", Totals(100, 10, 5))
    store.save_totals("AAA", "2026-12-22", Totals(105, 9, 6))
    run = build_run(store, TEST_ACCOUNT.account_id, FETCHED_AT)
    assert run.daily == [
        RunDay("2026-12-18", 100, 10, 5),
        RunDay("2026-12-19", 0, 0, 0),
        RunDay("2026-12-20", 0, 0, 0),
        RunDay("2026-12-21", 0, 0, 0),
        RunDay("2026-12-22", 5, 0, 1),
    ]
    # The totals are the latest reading, even below an earlier peak.
    assert [(post.views, post.likes, post.replies) for post in run.posts] == [(105, 9, 6)]


def test_peak_before_the_window_still_limits_the_gains(store: PostStore) -> None:
    store.add_post(make_post(posted_at=at("2026-11-01T10:00:00")))
    store.save_totals("AAA", "2026-11-01", Totals(100, 0, 0))
    store.save_totals("AAA", "2026-11-22", Totals(0, 0, 0))
    store.save_totals("AAA", "2026-11-23", Totals(100, 0, 0))
    store.save_totals("AAA", "2026-12-22", Totals(102, 0, 0))
    daily = build_run(store, TEST_ACCOUNT.account_id, FETCHED_AT).daily
    assert len(daily) == 30
    assert [day for day in daily if day.views] == [RunDay("2026-12-22", 2, 0, 0)]


def test_post_dated_after_today_is_left_out(store: PostStore) -> None:
    store.add_post(make_post("LAST", posted_at=at("2026-12-22T23:59:59")))
    store.add_post(make_post("FUTURE", posted_at=at("2026-12-23T00:00:00")))
    store.save_totals("LAST", "2026-12-22", Totals(1, 0, 0))
    store.save_totals("FUTURE", "2026-12-22", Totals(1, 0, 0))
    assert [post.media_id for post in build_run(store, TEST_ACCOUNT.account_id, FETCHED_AT).posts] == ["LAST"]


def test_other_accounts_are_left_out(store: PostStore) -> None:
    store.add_post(make_post(account=OTHER_ACCOUNT, posted_at=at("2026-12-22T10:00:00")))
    store.save_totals("AAA", "2026-12-22", Totals(1, 1, 1))
    assert build_run(store, TEST_ACCOUNT.account_id, FETCHED_AT) == InstagramRun(FETCHED_AT, [], [])


def share(
    store: PostStore,
    code: str,
    reposted_at: str,
    kind: RepostKind = RepostKind.REPOST,
    account: AccountIdentity = TEST_ACCOUNT,
) -> None:
    store.save_repost(Repost(account.account_id, kind, code, at(reposted_at)))


def test_repost_is_sent_without_any_post_and_without_figures(store: PostStore) -> None:
    share(store, "DhHpkwuNMXD", "2026-12-21T19:30:00")
    link = "https://www.instagram.com/p/DhHpkwuNMXD/"
    shared_at = "2026-12-21T19:30:00+00:00"
    assert build_run(store, TEST_ACCOUNT.account_id, FETCHED_AT) == InstagramRun(
        FETCHED_AT,
        [RunPost("repost:DhHpkwuNMXD", RepostKind.REPOST, "DhHpkwuNMXD", link, shared_at, None, 0, 0)],
        [],
    )


def test_repost_does_not_change_the_days_of_the_posts(store: PostStore) -> None:
    store.add_post(make_post(posted_at=at("2026-12-22T10:00:00")))
    store.save_totals("AAA", "2026-12-22", Totals(5, 1, 0))
    share(store, "CODE", "2026-12-20T10:00:00")
    run = build_run(store, TEST_ACCOUNT.account_id, FETCHED_AT)
    assert [post.media_id for post in run.posts] == ["AAA", "repost:CODE"]
    assert run.daily == [RunDay("2026-12-22", 5, 1, 0)]


def test_only_recent_reposts_of_the_account_are_sent(store: PostStore) -> None:
    share(store, "OLD", "2026-11-22T23:59:59")
    share(store, "FIRST", "2026-11-23T00:00:00")
    share(store, "LAST", "2026-12-22T23:59:59")
    share(store, "FUTURE", "2026-12-23T00:00:00")
    share(store, "STORY", "2026-12-22T10:00:00", kind=RepostKind.STORY)
    share(store, "OTHER", "2026-12-22T10:00:00", account=OTHER_ACCOUNT)
    posts = build_run(store, TEST_ACCOUNT.account_id, FETCHED_AT).posts
    assert [post.file_name for post in posts] == ["FIRST", "LAST"]


def test_submit_sends_a_repost_from_a_database_without_posts(store: PostStore, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("instagram_publisher.submitter.fetched_at_now", lambda: FETCHED_AT)
    share(store, "CODE", "2026-12-22T10:00:00")
    with patch.object(StatisticsApiClient, "submit_run") as sent:
        run = Submitter(SupplierConfig("http://api.test", KEY), store, TEST_ACCOUNT.username).submit()
    sent.assert_called_once_with(run.to_json())
    assert [post.file_name for post in run.posts] == ["CODE"]


def test_submit_posts_the_run_with_the_key(store: PostStore) -> None:
    with api_stub(201, {"stored": True}) as (url, requests):
        run = Submitter(SupplierConfig(url, KEY), store, TEST_ACCOUNT.username).submit()
    (request,) = requests
    assert request.path == "/api/v1/instagram/runs"
    headers = {name.lower(): value for name, value in request.headers.items()}
    assert headers["x-supplier-key"] == KEY
    assert headers["content-type"] == "application/json"
    assert request.body == {"fetched_at": run.fetched_at, "posts": [], "daily": []}


@pytest.mark.parametrize("status", [401, 403, 422, 429, 500, 503])
def test_rejected_run_reports_status_and_reason(store: PostStore, status: int) -> None:
    body = {"error": True, "message": "Refused", "details": {"posts.0.views": "Must be an integer"}}
    with api_stub(status, body) as (url, requests), pytest.raises(SubmitError) as error:
        Submitter(SupplierConfig(url, KEY), store, TEST_ACCOUNT.username).submit()
    assert len(requests) == 1
    assert str(status) in str(error.value) and "posts.0.views" in str(error.value)
    assert KEY not in str(error.value)


def test_unreachable_api(store: PostStore) -> None:
    with api_stub(201, {}) as (url, _):
        pass  # the port is closed again
    with pytest.raises(SubmitError):
        Submitter(SupplierConfig(url, KEY), store, TEST_ACCOUNT.username).submit()


@pytest.mark.parametrize("error", [ConnectionResetError("reset"), BadStatusLine("x")])
def test_broken_answer_is_a_submit_error(store: PostStore, error: Exception) -> None:
    with patch.object(StatisticsApiClient, "submit_run", side_effect=error), pytest.raises(SubmitError):
        Submitter(SupplierConfig("http://api.test", KEY), store, TEST_ACCOUNT.username).submit()


def test_submit_after_a_rename_sends_the_earlier_posts(store: PostStore, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("instagram_publisher.submitter.fetched_at_now", lambda: FETCHED_AT)
    renamed = replace(TEST_ACCOUNT, username="new_name")
    submitter = Submitter(SupplierConfig("http://api.test", KEY), store, "New_Name")
    store.add_post(make_post("OLD", posted_at=at("2026-12-21T10:00:00")))
    store.history.register(renamed)
    store.add_post(make_post("NEW", renamed, posted_at=at("2026-12-22T10:00:00")))
    # The old name now belongs to someone else.
    store.history.register(replace(OTHER_ACCOUNT, username="test_user"))
    store.add_post(make_post("OTHER", OTHER_ACCOUNT, posted_at=at("2026-12-22T10:00:00")))
    for media_id, day, views in (("OLD", "2026-12-21", 100), ("OLD", "2026-12-22", 105), ("NEW", "2026-12-22", 1)):
        store.save_totals(media_id, day, Totals(views, 0, 0))
    store.save_totals("OTHER", "2026-12-22", Totals(999, 0, 0))
    with patch.object(StatisticsApiClient, "submit_run") as sent:
        run = submitter.submit()
    sent.assert_called_once_with(run.to_json())
    assert [(post.media_id, post.views) for post in run.posts] == [("OLD", 105), ("NEW", 1)]
    assert run.daily == [RunDay("2026-12-21", 100, 0, 0), RunDay("2026-12-22", 6, 0, 0)]


@pytest.mark.parametrize(
    ("username", "script", "message"),
    [
        ("new_name", "", "Nothing submitted: .*'new_name' has not been confirmed yet.*start.bat login"),
        ("test_user", UNLINK_POSTS, "Nothing submitted: .*'test_user'.*start.bat link-history"),
    ],
)
def test_unclear_ownership_submits_nothing(
    store: PostStore, tmp_path: Path, username: str, script: str, message: str
) -> None:
    store.add_post(make_post())
    run_sql(tmp_path / "store.sqlite3", script)
    with patch.object(StatisticsApiClient, "submit_run") as sent, pytest.raises(SubmitError, match=message):
        Submitter(SupplierConfig("http://api.test", KEY), store, username).submit()
    sent.assert_not_called()


def test_empty_database_submits_without_a_confirmed_account(store: PostStore) -> None:
    with patch.object(StatisticsApiClient, "submit_run") as sent:
        run = Submitter(SupplierConfig("http://api.test", KEY), store, "unknown").submit()
    sent.assert_called_once_with(run.to_json())
    assert (run.posts, run.daily) == ([], [])


def test_error_report_names_the_whole_supplier(store: PostStore) -> None:
    with api_stub(201, {"stored": True}) as (url, requests):
        Submitter(SupplierConfig(url, KEY), store, TEST_ACCOUNT.username).report_error("Down")
    (request,) = requests
    assert request.path == "/api/v1/supplier-errors"
    assert request.body == {"source_key": None, "source_name": None, "message": "Down"}
