"""Fixtures that run whole commands against a stand-in for aiograpi."""

import socket
from collections.abc import Callable
from pathlib import Path

import pytest

from instagram_publisher.cli import main
from tests.fake_api import FakeApi


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Refuse to look up any host but this computer, where the stub of the statistics API runs."""
    original = socket.getaddrinfo

    def look_up(host: str | None, *args: object, **kwargs: object) -> object:
        assert host in ("127.0.0.1", "localhost"), f"network access to {host}"
        return original(host, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(socket, "getaddrinfo", look_up)


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch, set_env: Callable[[], Path]) -> FakeApi:
    set_env()
    fake = FakeApi()

    def new_client(delay_range: list[int]) -> FakeApi:
        # Each command starts signed out; only the session file carries the account over.
        fake.user_id = None
        return fake

    monkeypatch.setattr("instagram_publisher.instagram_client.Client", new_client)
    return fake


@pytest.fixture
def run(api: FakeApi, capsys: pytest.CaptureFixture[str]) -> Callable[..., list[str]]:
    """Run a command that must succeed and return its output lines."""

    def execute(*argv: str) -> list[str]:
        assert main(argv) == 0
        return capsys.readouterr().out.splitlines()

    return execute


@pytest.fixture
def use_account(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Callable[[str, int], None]:
    """Change the settings like a user who enters a name and the session file that belongs to the account."""

    def apply(username: str, account_id: int) -> None:
        monkeypatch.setenv("IG_USERNAME", username)
        monkeypatch.setenv("SESSION_PATH", str(tmp_path / f"session-{account_id}.json"))

    return apply
