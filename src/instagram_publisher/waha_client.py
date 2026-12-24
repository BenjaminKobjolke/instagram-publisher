"""HTTP access to WAHA."""

import base64
from pathlib import Path
from types import TracebackType
from typing import TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from instagram_publisher.constants import (
    API_KEY_HEADER,
    MEDIA_MIMETYPES,
    MEDIA_STATUS_PATH,
    REQUEST_TIMEOUT_SECONDS,
    SESSION_PATH,
    SESSION_WORKING,
    STATUS_MESSAGE_PATH,
    VIDEO_KIND,
    VIDEO_TIMEOUT_SECONDS,
)
from instagram_publisher.errors import WahaError
from instagram_publisher.models import MessageResponse, SentMessage, SessionInfo, View
from instagram_publisher.settings import Settings

ResponseModel = TypeVar("ResponseModel", bound=BaseModel)


class WahaClient:
    def __init__(self, settings: Settings, transport: httpx.BaseTransport | None = None) -> None:
        self._session = settings.session
        self._http = httpx.Client(
            base_url=settings.waha_url,
            headers={API_KEY_HEADER: settings.api_key},
            transport=transport,
        )

    def __enter__(self) -> "WahaClient":
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, traceback: TracebackType | None
    ) -> None:
        self._http.close()

    def require_working(self) -> None:
        """Raise unless the session is logged in to WhatsApp."""
        status = self._request("GET", SESSION_PATH.format(session=self._session), SessionInfo).status
        if status != SESSION_WORKING:
            raise WahaError(
                f"Session {self._session} is {status}, not {SESSION_WORKING}. "
                "Start it in the WAHA dashboard and scan the QR code."
            )

    def post_media(self, path: Path) -> str:
        """Post an image or video as status and return its message ID."""
        mimetype = MEDIA_MIMETYPES[path.suffix.lower()]
        kind = mimetype.split("/")[0]
        file = {
            "mimetype": mimetype,
            "filename": path.name,
            "data": base64.b64encode(path.read_bytes()).decode("ascii"),
        }
        body: dict[str, object] = {"file": file}
        timeout = REQUEST_TIMEOUT_SECONDS
        if kind == VIDEO_KIND:
            body["convert"] = True  # WhatsApp plays only H.264 mp4
            timeout = VIDEO_TIMEOUT_SECONDS
        url = MEDIA_STATUS_PATH.format(session=self._session, kind=kind)
        return self._request("POST", url, SentMessage, body, timeout).id

    def get_views(self, message_id: str) -> list[View]:
        path = STATUS_MESSAGE_PATH.format(session=self._session, message_id=message_id)
        views = self._request("GET", path, MessageResponse).views(message_id)
        if views is None:
            raise WahaError(f"WAHA could not read the receipts of {message_id}")
        return views

    def _request(
        self,
        method: str,
        path: str,
        model: type[ResponseModel],
        body: dict[str, object] | None = None,
        timeout: int = REQUEST_TIMEOUT_SECONDS,
    ) -> ResponseModel:
        try:
            response = self._http.request(method, path, json=body, timeout=timeout)
            response.raise_for_status()
            return model.model_validate_json(response.content)
        except httpx.HTTPStatusError as error:
            detail = error.response.text[:300]
            raise WahaError(f"{method} {path} failed: HTTP {error.response.status_code} {detail}") from error
        except httpx.HTTPError as error:
            raise WahaError(f"{method} {path} failed: {type(error).__name__} {error}") from error
        except ValidationError as error:
            raise WahaError(f"{method} {path} sent an unexpected answer: {error}") from error
