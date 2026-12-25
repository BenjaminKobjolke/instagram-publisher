"""Convert generated clips with the real ffmpeg."""

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from instagram_publisher.video_tools import is_available, make_thumbnail, shrink_video, video_duration

pytestmark = pytest.mark.skipif(not is_available(), reason="ffmpeg and ffprobe are not installed")

LIMIT = 400_000


def _make_clip(path: Path, size: str, audio: bool) -> None:
    sound = ["-f", "lavfi", "-i", "sine", "-c:a", "aac"] if audio else []
    picture = ["-f", "lavfi", "-i", f"testsrc2=size={size}:rate=10,noise=alls=40:allf=t"]
    # yuv444p, because yuv420p cannot store odd dimensions
    encoding = ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv444p", "-t", "2"]
    subprocess.run(["ffmpeg", "-v", "error", *picture, *sound, *encoding, str(path)], check=True, timeout=60)


def _probe(path: Path) -> Any:
    command = ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)]
    return json.loads(subprocess.run(command, capture_output=True, check=True, timeout=30).stdout)


@pytest.mark.parametrize(
    ("size", "expected", "audio"),
    [
        ("2560x1440", (1920, 1080), True),
        ("1440x2560", (1080, 1920), True),
        ("321x241", (320, 240), True),
        ("1440x2560", (1080, 1920), False),
    ],
)
def test_result_is_small_and_playable(
    size: str, expected: tuple[int, int], audio: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("instagram_publisher.video_tools.MAX_FILE_BYTES", LIMIT)
    source, target = tmp_path / "source.mp4", tmp_path / "target.mp4"
    _make_clip(source, size, audio)

    shrink_video(source, target)

    assert 0 < target.stat().st_size <= LIMIT
    info = _probe(target)
    video = info["streams"][0]
    assert (video["codec_name"], video["pix_fmt"]) == ("h264", "yuv420p")
    assert (video["width"], video["height"]) == expected
    assert [stream["codec_name"] for stream in info["streams"][1:]] == (["aac"] if audio else [])
    assert float(info["format"]["duration"]) == pytest.approx(2, abs=0.2)


def test_duration_and_thumbnail_of_a_clip(tmp_path: Path) -> None:
    source, target = tmp_path / "source.mp4", tmp_path / "thumbnail.jpg"
    _make_clip(source, "320x240", audio=False)

    assert video_duration(source) == pytest.approx(2, abs=0.2)
    make_thumbnail(source, target)

    assert target.stat().st_size > 0
    picture = _probe(target)["streams"][0]
    assert (picture["codec_name"], picture["width"], picture["height"]) == ("mjpeg", 320, 240)
