import time
from unittest.mock import DEFAULT, MagicMock, patch

import pytest
from websockets.exceptions import ConnectionClosedError
from websockets.frames import Close
from websockets.sync.client import ClientConnection

from instagram_publisher import collector as collector_module
from instagram_publisher.app_logger import AppLogger
from instagram_publisher.collector import Collector
from instagram_publisher.errors import SubmitError, WahaError
from instagram_publisher.models import SyncResult, View, WhatsappRun
from instagram_publisher.store import StatusStore
from instagram_publisher.submitter import Submitter
from instagram_publisher.waha_client import WahaClient
from tests.helpers import SETTINGS, make_post, reaction_event, reply_event


@pytest.fixture(autouse=True)
def live_post(store: StatusStore) -> None:
    store.add_post(make_post(posted_at=int(time.time())))


@pytest.fixture
def client() -> MagicMock:
    mock = MagicMock(spec=WahaClient)
    mock.get_views.side_effect = lambda message_id: [View(message_id, "1", 1)]
    return mock


def _connection(*received: object) -> MagicMock:
    connection = MagicMock(spec=ClientConnection)
    connection.__enter__.return_value = connection
    connection.recv.side_effect = received
    return connection


def _listen(collector: Collector, *connections: object) -> None:
    with (
        patch.object(collector_module, "connect", side_effect=connections),
        patch.object(collector_module, "RECONNECT_DELAY_SECONDS", 0),
        pytest.raises(KeyboardInterrupt),
    ):
        collector.listen()


def test_sync_continues_after_one_failed_post(client: MagicMock, store: StatusStore) -> None:
    store.add_post(make_post("BBB", posted_at=int(time.time()) + 1))
    client.get_views.side_effect = [WahaError("gone"), [View("BBB", "1", 1), View("BBB", "2", 1)]]
    assert Collector(client, store, SETTINGS).sync_views() == SyncResult(synced=1, failed=1, views=2)
    assert [s.views for s in store.stats()] == [0, 2]


def test_listen_stores_reactions_and_survives_bad_messages(client: MagicMock, store: StatusStore) -> None:
    connection = _connection("garbage", '{"event": "message.reaction"}', reaction_event(), KeyboardInterrupt())
    _listen(Collector(client, store, SETTINGS), connection)
    assert store.stats()[0].emojis == ("💚",)
    connection.__exit__.assert_called_once()


def test_listen_stores_only_replies_to_own_posts_and_logs_no_text(
    client: MagicMock, store: StatusStore, capsys: pytest.CaptureFixture[str]
) -> None:
    AppLogger.configure("DEBUG")
    malformed = '{"event": "message", "payload": {"body": "private"}}'
    other_chat = reply_event("ELSEWHERE", "private")
    connection = _connection(malformed, other_chat, reply_event(text="private reply"), KeyboardInterrupt())
    _listen(Collector(client, store, SETTINGS), connection)
    assert store.stats()[0].replies == ("private reply",)
    log = capsys.readouterr().err
    assert log.count("Reply stored") == 1 and "private" not in log


def test_listen_reconnects(client: MagicMock, store: StatusStore) -> None:
    dropped = _connection(ConnectionClosedError(None, None))
    _listen(
        Collector(client, store, SETTINGS), OSError("down"), dropped, _connection(reaction_event(), KeyboardInterrupt())
    )
    assert store.stats()[0].emojis == ("💚",)


def test_listen_stops_when_key_is_rejected(client: MagicMock, store: StatusStore) -> None:
    rejected = _connection(ConnectionClosedError(Close(1008, "Unauthorized"), None))
    with patch.object(collector_module, "connect", return_value=rejected), pytest.raises(WahaError, match="1008"):
        Collector(client, store, SETTINGS).listen()


def test_listen_polls_views_despite_constant_messages(client: MagicMock, store: StatusStore) -> None:
    connection = _connection(reaction_event(), reaction_event(), KeyboardInterrupt())
    with patch.object(collector_module, "VIEW_POLL_SECONDS", 0):
        _listen(Collector(client, store, SETTINGS), connection)
    assert client.get_views.call_count == 3


def test_listen_waits_briefly_so_that_ctrl_c_works_on_windows(client: MagicMock, store: StatusStore) -> None:
    connection = _connection(TimeoutError(), reaction_event(), KeyboardInterrupt())
    _listen(Collector(client, store, SETTINGS), connection)
    assert all(call.kwargs["timeout"] <= 1 for call in connection.recv.call_args_list)
    assert client.get_views.call_count == 1
    assert store.stats()[0].emojis == ("💚",)


def test_listen_keeps_running_when_session_is_logged_out(client: MagicMock, store: StatusStore) -> None:
    client.require_working.side_effect = WahaError("SCAN_QR_CODE")
    _listen(Collector(client, store, SETTINGS), _connection(reaction_event(), KeyboardInterrupt()))
    assert store.stats()[0].emojis == ("💚",)


@pytest.fixture
def submitter() -> MagicMock:
    mock = MagicMock(spec=Submitter)
    mock.submit.return_value = WhatsappRun("2026-12-22T21:00:00+00:00", [], [])
    return mock


def test_listen_submits_after_the_first_poll_then_hourly(
    client: MagicMock, store: StatusStore, submitter: MagicMock
) -> None:
    now = 1000.0
    polls_before_submit: list[int] = []
    messages: list[str | None] = [reaction_event(), reaction_event(), reaction_event(), None]

    def submit() -> object:
        polls_before_submit.append(client.get_views.call_count)
        return DEFAULT

    def receive(timeout: float) -> str:
        nonlocal now
        now += 1800  # half an hour per message
        message = messages.pop(0)
        if message is None:
            raise KeyboardInterrupt
        return message

    submitter.submit.side_effect = submit
    connection = _connection()
    connection.recv.side_effect = receive
    with patch("instagram_publisher.collector.time.monotonic", side_effect=lambda: now):
        _listen(Collector(client, store, SETTINGS, submitter), connection)
    assert polls_before_submit == [1, 3]  # at 0 and 60 minutes, not at 30 and 90


def test_failed_submit_neither_ends_listen_nor_repeats_after_a_reconnect(
    client: MagicMock, store: StatusStore, submitter: MagicMock
) -> None:
    submitter.submit.side_effect = SubmitError("API down")
    dropped = _connection(ConnectionClosedError(None, None))
    _listen(Collector(client, store, SETTINGS, submitter), dropped, _connection(reaction_event(), KeyboardInterrupt()))
    submitter.submit.assert_called_once()
    assert store.stats()[0].emojis == ("💚",)
