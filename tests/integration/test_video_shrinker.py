"""Convert generated clips with the real ffmpeg."""

import json
import subprocess
from pathlib import Path

import pytest

from instagram_publisher.video_shrinker import is_available, shrink_video

pytestmark = pytest.mark.skipif(not is_available(), reason="ffmpeg and ffprobe are not installed")

LIMIT = 400_000


@pytest.mark.parametrize(
    ("size", "expected", "audio"),
    [
        ("1920x1080", (1280, 720), True),
        ("1080x1920", (720, 1280), True),
        ("321x241", (320, 240), True),
        ("1080x1920", (720, 1280), False),
    ],
)
def test_result_is_small_and_playable(
    size: str, expected: tuple[int, int], audio: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("instagram_publisher.video_shrinker.MAX_FILE_BYTES", LIMIT)
    source, target = tmp_path / "source.mp4", tmp_path / "target.mp4"
    sound = ["-f", "lavfi", "-i", "sine", "-c:a", "aac"] if audio else []
    picture = ["-f", "lavfi", "-i", f"testsrc2=size={size}:rate=10,noise=alls=40:allf=t"]
    # yuv444p, because yuv420p cannot store odd dimensions
    encoding = ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv444p", "-t", "2"]
    subprocess.run(["ffmpeg", "-v", "error", *picture, *sound, *encoding, str(source)], check=True, timeout=60)

    shrink_video(source, target)

    assert 0 < target.stat().st_size <= LIMIT
    probe = ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(target)]
    info = json.loads(subprocess.run(probe, capture_output=True, check=True, timeout=30).stdout)
    video = info["streams"][0]
    assert (video["codec_name"], video["pix_fmt"]) == ("h264", "yuv420p")
    assert (video["width"], video["height"]) == expected
    assert [stream["codec_name"] for stream in info["streams"][1:]] == (["aac"] if audio else [])
    assert float(info["format"]["duration"]) == pytest.approx(2, abs=0.2)
