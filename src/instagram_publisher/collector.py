"""Collect views (polled), reactions and replies (websocket events) and submit them hourly."""

import math
import time
from urllib.parse import urlencode

from pydantic import ValidationError
from websockets.exceptions import ConnectionClosed, WebSocketException
from websockets.sync.client import ClientConnection, connect

from instagram_publisher.app_logger import AppLogger
from instagram_publisher.constants import (
    API_KEY_HEADER,
    EVENT_MESSAGE,
    EVENT_REACTION,
    MAX_RECEIVE_WAIT_SECONDS,
    RECONNECT_DELAY_SECONDS,
    SUBMIT_SECONDS,
    VIEW_POLL_SECONDS,
    WEBSOCKET_PATH,
    WS_POLICY_VIOLATION,
)
from instagram_publisher.errors import SubmitError, WahaError
from instagram_publisher.models import Reaction, Reply, SyncResult, parse_event
from instagram_publisher.settings import Settings
from instagram_publisher.store import StatusStore
from instagram_publisher.submitter import Submitter
from instagram_publisher.waha_client import WahaClient


class Collector:
    def __init__(
        self, client: WahaClient, store: StatusStore, settings: Settings, submitter: Submitter | None = None
    ) -> None:
        self._client = client
        self._store = store
        self._settings = settings
        self._submitter = submitter
        self._next_poll = 0.0
        self._next_submit = 0.0 if submitter else math.inf

    def sync_views(self) -> SyncResult:
        """Fetch the viewers of all live posts; one failing post does not stop the others."""
        self._client.require_working()
        synced = failed = total = 0
        for post in self._store.live_posts(self._settings.session, int(time.time())):
            try:
                views = self._client.get_views(post.message_id)
                self._store.save_views(views)
                synced += 1
                total += len(views)
            except WahaError as error:
                failed += 1
                AppLogger.warning("Views not updated", file=post.file_path, error=error)
        return SyncResult(synced, failed, total)

    def listen(self) -> None:
        """Store reactions and replies, poll views and submit until interrupted."""
        if self._submitter is None:
            AppLogger.info("Statistics API is not configured, nothing will be submitted")
        query = urlencode(
            {
                API_KEY_HEADER: self._settings.api_key,
                "session": self._settings.session,
                "events": [EVENT_REACTION, EVENT_MESSAGE],
            },
            doseq=True,
        )
        url = f"{self._settings.ws_url}{WEBSOCKET_PATH}?{query}"
        while True:
            try:
                with connect(url) as connection:
                    AppLogger.info("Listening for likes and replies", session=self._settings.session)
                    self._receive(connection)
            except (OSError, WebSocketException) as error:
                if isinstance(error, ConnectionClosed) and error.rcvd and error.rcvd.code == WS_POLICY_VIOLATION:
                    raise WahaError(f"WAHA refused the websocket: {error}") from error
                # Likes and replies of the gap are lost: WAHA does not replay events.
                AppLogger.warning("Connection lost, reconnecting", error=error)
                time.sleep(RECONNECT_DELAY_SECONDS)

    def _receive(self, connection: ClientConnection) -> None:
        while True:
            if time.monotonic() >= self._next_poll:
                self._poll_views()
                self._next_poll = time.monotonic() + VIEW_POLL_SECONDS
            if self._submitter and time.monotonic() >= self._next_submit:
                self._submit(self._submitter)
                self._next_submit = time.monotonic() + SUBMIT_SECONDS
            try:
                remaining = min(self._next_poll, self._next_submit) - time.monotonic()
                message = connection.recv(timeout=min(max(0.0, remaining), MAX_RECEIVE_WAIT_SECONDS))
            except TimeoutError:
                continue
            self._handle(message)

    def _poll_views(self) -> None:
        try:
            result = self.sync_views()
            AppLogger.info("Views updated", posts=result.synced, failed=result.failed, views=result.views)
        except WahaError as error:
            AppLogger.warning("Views not updated", error=error)

    def _submit(self, submitter: Submitter) -> None:
        try:
            run = submitter.submit()
            AppLogger.info("Statistics submitted", posts=len(run.posts), days=len(run.daily))
        except SubmitError as error:
            AppLogger.warning("Statistics not submitted, next attempt in an hour", error=error)

    def _handle(self, message: str | bytes) -> None:
        try:
            event = parse_event(message)
        except ValidationError as error:
            AppLogger.warning("Unreadable event skipped", error=error)
            return
        if isinstance(event, Reaction) and self._store.save_reaction(event):
            AppLogger.info("Reaction stored", message_id=event.message_id, emoji=event.emoji)
        elif isinstance(event, Reply) and self._store.save_reply(event):
            AppLogger.info("Reply stored", message_id=event.message_id)
