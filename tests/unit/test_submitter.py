from datetime import datetime
from http.client import BadStatusLine
from unittest.mock import patch

import pytest
from statistics_api_supplier import StatisticsApiClient, SupplierConfig
from statistics_api_supplier.testing import api_stub

from instagram_publisher.errors import SubmitError
from instagram_publisher.models import Reaction, Reply, RunDay, View, WhatsappRun
from instagram_publisher.store import StatusStore
from instagram_publisher.submitter import Submitter, build_run
from tests.helpers import make_post

FETCHED_AT = "2026-12-22T21:00:00+00:00"
KEY = "supplier-secret"


def at(text: str) -> int:
    return int(datetime.fromisoformat(f"{text}+00:00").timestamp())


def test_run_carries_the_posts_without_any_viewer(store: StatusStore) -> None:
    store.add_post(make_post(posted_at=at("2026-12-22T19:30:00")))
    store.save_views([View("AAA", "49123@c.us", at("2026-12-22T19:31:00"))])
    store.save_reaction(Reaction("AAA", "49123@c.us", "💚", at("2026-12-22T19:32:00")))
    store.save_reply(Reply("R1", "AAA", "49123@c.us", "private", at("2026-12-22T19:33:00")))
    run = build_run(store, "test", FETCHED_AT)
    (post,) = run.posts
    assert (post.message_id, post.file_name, post.file_path) == ("AAA", "01.jpg", "01.jpg")
    assert (post.posted_at, post.views, post.likes, post.replies) == ("2026-12-22T19:30:00+00:00", 1, 1, 1)
    assert run.daily == [RunDay("2026-12-22", 1, 1, 1)]
    assert "49123" not in run.to_json() and "private" not in run.to_json()


def test_days_are_zero_filled_from_the_first_post(store: StatusStore) -> None:
    store.add_post(make_post(posted_at=at("2026-12-20T23:59:59")))
    store.save_views([View("AAA", "1", at("2026-12-21T00:00:00"))])
    assert build_run(store, "test", FETCHED_AT).daily == [
        RunDay("2026-12-20", 0, 0, None),
        RunDay("2026-12-21", 1, 0, None),
        RunDay("2026-12-22", 0, 0, None),
    ]


def test_withdrawn_like_lowers_its_day_to_zero(store: StatusStore) -> None:
    store.add_post(make_post(posted_at=at("2026-12-22T10:00:00")))
    store.save_reaction(Reaction("AAA", "1", "💚", at("2026-12-22T11:00:00")))
    assert build_run(store, "test", FETCHED_AT).daily == [RunDay("2026-12-22", 0, 1, None)]
    store.save_reaction(Reaction("AAA", "1", "", at("2026-12-22T12:00:00")))
    assert build_run(store, "test", FETCHED_AT).daily == [RunDay("2026-12-22", 0, 0, None)]


def test_missing_replies_are_unknown_before_they_were_recorded_and_zero_after(store: StatusStore) -> None:
    store.add_post(make_post("BEFORE", posted_at=at("2026-12-24T23:59:59")))
    store.add_post(make_post("AFTER", posted_at=at("2026-12-25T00:00:00")))
    run = build_run(store, "test", "2026-12-25T10:00:00+00:00")
    assert [post.replies for post in run.posts] == [None, 0]
    assert [day.replies for day in run.daily] == [None, 0]


def test_window_is_the_last_30_utc_days(store: StatusStore) -> None:
    store.add_post(make_post("OLD", posted_at=at("2026-11-22T23:59:59")))
    store.add_post(make_post("FIRST", posted_at=at("2026-11-23T00:00:00")))
    store.save_views([View("OLD", "1", at("2026-11-23T08:00:00"))])
    run = build_run(store, "test", FETCHED_AT)
    assert [post.message_id for post in run.posts] == ["FIRST"]
    assert len(run.daily) == 30
    # The view counts although its post is older than the window.
    assert run.daily[0] == RunDay("2026-11-23", 1, 0, None)


def test_other_sessions_are_left_out(store: StatusStore) -> None:
    store.add_post(make_post(session="other", posted_at=at("2026-12-22T10:00:00")))
    assert build_run(store, "test", FETCHED_AT) == WhatsappRun(FETCHED_AT, [], [])


def test_submit_posts_the_run_with_the_key(store: StatusStore) -> None:
    with api_stub(201, {"stored": True}) as (url, requests):
        run = Submitter(SupplierConfig(url, KEY), store, "test").submit()
    (request,) = requests
    assert request.path == "/api/v1/whatsapp/runs"
    headers = {name.lower(): value for name, value in request.headers.items()}
    assert headers["x-supplier-key"] == KEY
    assert headers["content-type"] == "application/json"
    assert request.body == {"fetched_at": run.fetched_at, "posts": [], "daily": []}


@pytest.mark.parametrize("status", [401, 403, 422, 429, 500, 503])
def test_rejected_run_reports_status_and_reason(store: StatusStore, status: int) -> None:
    body = {"error": True, "message": "Refused", "details": {"posts.0.views": "Must be an integer"}}
    with api_stub(status, body) as (url, requests), pytest.raises(SubmitError) as error:
        Submitter(SupplierConfig(url, KEY), store, "test").submit()
    assert len(requests) == 1
    assert str(status) in str(error.value) and "posts.0.views" in str(error.value)
    assert KEY not in str(error.value)


def test_unreachable_api(store: StatusStore) -> None:
    with api_stub(201, {}) as (url, _):
        pass  # the port is closed again
    with pytest.raises(SubmitError):
        Submitter(SupplierConfig(url, KEY), store, "test").submit()


@pytest.mark.parametrize("error", [ConnectionResetError("reset"), BadStatusLine("x")])
def test_broken_answer_is_a_submit_error(store: StatusStore, error: Exception) -> None:
    with patch.object(StatisticsApiClient, "submit_run", side_effect=error), pytest.raises(SubmitError):
        Submitter(SupplierConfig("http://api.test", KEY), store, "test").submit()
