import base64
import json
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest

from instagram_publisher.errors import WahaError
from instagram_publisher.models import View
from instagram_publisher.waha_client import WahaClient
from tests.helpers import NOW, SETTINGS, make_files


def _client(handler: Callable[[httpx.Request], httpx.Response]) -> WahaClient:
    return WahaClient(SETTINGS, transport=httpx.MockTransport(handler))


def test_require_working_accepts_working_session() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["x-api-key"] == "secret"
        assert request.url.path == "/api/sessions/test"
        return httpx.Response(200, json={"status": "WORKING"})

    with _client(handler) as client:
        client.require_working()


def test_require_working_names_the_actual_status() -> None:
    with _client(lambda _: httpx.Response(200, json={"status": "SCAN_QR_CODE"})) as client:
        with pytest.raises(WahaError, match="SCAN_QR_CODE"):
            client.require_working()


@pytest.mark.parametrize(
    ("name", "kind", "mimetype", "extra", "timeout"),
    [("a.png", "image", "image/png", {}, 120), ("a.MP4", "video", "video/mp4", {"convert": True}, 600)],
)
def test_post_media_sends_base64_file(
    tmp_path: Path, name: str, kind: str, mimetype: str, extra: dict[str, bool], timeout: int
) -> None:
    make_files(tmp_path, name)

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == f"/api/test/status/{kind}"
        assert request.extensions["timeout"]["read"] == timeout
        body = json.loads(request.content)
        file = body.pop("file")
        assert (file["mimetype"], file["filename"]) == (mimetype, name)
        assert base64.b64decode(file["data"]) == (tmp_path / name).read_bytes()
        assert body == extra
        return httpx.Response(201, json={"id": {"id": "AAA"}})

    with _client(handler) as client:
        assert client.post_media(tmp_path / name) == "AAA"


def test_get_views() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/test/chats/status@broadcast/messages/AAA"
        return httpx.Response(200, json={"_data": {"receipts": {"read": [{"id": "1", "t": NOW}]}}})

    with _client(handler) as client:
        assert client.get_views("AAA") == [View("AAA", "1", NOW)]


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(401, json={}),
        httpx.Response(200, text="not json"),
        httpx.Response(200, json=None),
        httpx.Response(200, json={"_data": {"receipts": None}}),
    ],
)
def test_bad_responses_become_waha_errors(response: httpx.Response) -> None:
    with _client(lambda _: response) as client:
        with pytest.raises(WahaError):
            client.get_views("AAA")


def test_connection_failure_becomes_waha_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    with _client(handler) as client:
        with pytest.raises(WahaError, match="refused"):
            client.require_working()
