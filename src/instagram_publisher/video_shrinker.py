"""Shrink videos that are too large for WAHA with ffmpeg."""

import math
import shutil
import subprocess
from pathlib import Path

from instagram_publisher.constants import (
    AUDIO_BITRATE_BPS,
    MAX_FILE_BYTES,
    MAX_VIDEO_SHORT_SIDE_PX,
    MIN_VIDEO_BITRATE_BPS,
    VIDEO_SIZE_FACTOR,
)
from instagram_publisher.errors import PublishError

FFMPEG = "ffmpeg"
FFPROBE = "ffprobe"

# Multiplying before dividing keeps 720 exact. H.264 in yuv420p needs even dimensions.
_SCALED_SIDE = f"2*trunc({{side}}*min(min(iw,ih),{MAX_VIDEO_SHORT_SIDE_PX})/min(iw,ih)/2)"
_SCALE_FILTER = f"scale=w='{_SCALED_SIDE.format(side='iw')}':h='{_SCALED_SIDE.format(side='ih')}'"


def is_available() -> bool:
    return all(shutil.which(tool) for tool in (FFMPEG, FFPROBE))


def shrink_video(source: Path, target: Path) -> None:
    """Write a copy of the video to target that is small enough for WAHA."""
    bitrate = _video_bitrate(source)
    # The quality (crf) decides the size of short videos, the maximum bitrate that of long ones.
    video = ["-c:v", "libx264", "-crf", "23", "-maxrate", str(bitrate), "-bufsize", str(bitrate)]
    picture = ["-vf", _SCALE_FILTER, "-pix_fmt", "yuv420p"]
    audio = ["-c:a", "aac", "-b:a", str(AUDIO_BITRATE_BPS)]
    streams = ["-map", "0:v:0", "-map", "0:a:0?"]
    _run_tool(
        source,
        [FFMPEG, "-nostdin", "-v", "error", "-y", "-i", str(source)]
        + [*streams, *video, *picture, *audio, "-movflags", "+faststart", str(target)],
    )
    size = target.stat().st_size if target.exists() else 0
    if not 0 < size <= MAX_FILE_BYTES:
        raise PublishError(f"{source.name}: {FFMPEG} wrote {size} bytes, expected 1 to {MAX_FILE_BYTES}")


def _video_bitrate(source: Path) -> int:
    """Return the highest bitrate that keeps the whole video within the size limit."""
    command = [FFPROBE, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(source)]
    output = _run_tool(source, command).strip()
    try:
        duration = float(output)
    except ValueError:
        duration = math.nan
    if not 0 < duration < math.inf:
        raise PublishError(f"{source.name}: {FFPROBE} found no usable duration: {output!r}")
    # The buffer (bufsize) holds one second, which the encoder may use on top of the maximum bitrate.
    bitrate = int(MAX_FILE_BYTES * 8 * VIDEO_SIZE_FACTOR / (duration + 1) - AUDIO_BITRATE_BPS)
    if bitrate < MIN_VIDEO_BITRATE_BPS:
        raise PublishError(
            f"{source.name}: {duration / 60:.1f} minutes are too long to shrink to an acceptable quality"
        )
    return bitrate


def _run_tool(source: Path, command: list[str]) -> str:
    try:
        return subprocess.run(command, capture_output=True, check=True, encoding="utf-8", errors="replace").stdout
    except subprocess.CalledProcessError as error:
        raise PublishError(f"{source.name}: {command[0]} failed: {error.stderr.strip()[-300:]}") from error
    except OSError as error:
        raise PublishError(f"{source.name}: {command[0]} could not be started: {error}") from error
