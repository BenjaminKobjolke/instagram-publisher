import subprocess
from collections.abc import Callable
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from instagram_publisher.errors import PublishError
from instagram_publisher.video_shrinker import shrink_video

SOURCE = Path("clip.mp4")
LIMIT = 1_000_000


@pytest.fixture
def run(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    monkeypatch.setattr("instagram_publisher.video_shrinker.MAX_FILE_BYTES", LIMIT)
    mock = MagicMock(spec=subprocess.run)
    monkeypatch.setattr("instagram_publisher.video_shrinker.subprocess.run", mock)
    return mock


def _tools(duration: str, output: bytes | None = b"video") -> Callable[..., subprocess.CompletedProcess[str]]:
    """Fake ffprobe, which prints the duration, and ffmpeg, which writes the output to its last argument."""

    def fake(command: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        if command[0] == "ffmpeg" and output is not None:
            Path(command[-1]).write_bytes(output)
        return subprocess.CompletedProcess(command, 0, stdout=duration, stderr="")

    return fake


def test_bitrate_fits_the_size_limit(run: MagicMock, tmp_path: Path) -> None:
    run.side_effect = _tools("10.0\n")
    shrink_video(SOURCE, tmp_path / "out.mp4")
    command = run.call_args.args[0]
    # 1 MB * 8 * 0.9 / (10 s + 1 s of buffer) - 128 kbit/s of audio
    assert command[command.index("-maxrate") + 1] == "526545"


@pytest.mark.parametrize("duration", ["", "N/A", "nan", "inf", "0", "-1"])
def test_unusable_duration_is_an_error(run: MagicMock, tmp_path: Path, duration: str) -> None:
    run.side_effect = _tools(duration)
    with pytest.raises(PublishError, match="clip.mp4.*duration"):
        shrink_video(SOURCE, tmp_path / "out.mp4")
    run.assert_called_once()


def test_too_long_video_is_not_converted(run: MagicMock, tmp_path: Path) -> None:
    run.side_effect = _tools("17")
    with pytest.raises(PublishError, match="clip.mp4.*too long"):
        shrink_video(SOURCE, tmp_path / "out.mp4")
    run.assert_called_once()


@pytest.mark.parametrize("output", [None, b"", b"x" * (LIMIT + 1)])
def test_missing_empty_or_oversized_result_is_an_error(run: MagicMock, tmp_path: Path, output: bytes | None) -> None:
    run.side_effect = _tools("10", output)
    with pytest.raises(PublishError, match="clip.mp4"):
        shrink_video(SOURCE, tmp_path / "out.mp4")


@pytest.mark.parametrize(
    ("failure", "message"),
    [
        (subprocess.CalledProcessError(1, "ffprobe", stderr="Invalid data"), "Invalid data"),
        (FileNotFoundError("no such program"), "no such program"),
    ],
)
def test_tool_failure_names_the_reason(run: MagicMock, tmp_path: Path, failure: Exception, message: str) -> None:
    run.side_effect = failure
    with pytest.raises(PublishError, match=f"clip.mp4.*ffprobe.*{message}"):
        shrink_video(SOURCE, tmp_path / "out.mp4")
