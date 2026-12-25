"""Reading images and videos, and cutting a video into frames. No database here.

OpenCV brings its own FFmpeg, so nothing else has to be installed on Windows. It is imported inside the
functions, because the mock server does not need it.
"""

from __future__ import annotations

import math
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

THUMB_SIZE = (320, 320)
JPEG_QUALITY = 92
MAX_DURATION_S = 30 * 24 * 3600  # some files state nonsense


class MediaError(Exception):
    """The file cannot be used. The message is shown to the user."""


@dataclass(frozen=True)
class MediaInfo:
    width: int
    height: int
    duration_s: float | None = None


@dataclass(frozen=True)
class ExtractedFrame:
    name: str  # file name inside the output folder
    timestamp_s: float | None
    width: int
    height: int
    phash: str


@dataclass
class Extraction:
    frames: list[ExtractedFrame] = field(default_factory=list)
    read: int = 0  # frames decoded
    sampled: int = 0  # frames picked by the fps setting
    duplicates: int = 0  # sampled frames dropped as near-duplicates
    warning: str = ""


def thumb_path(path: Path) -> Path:
    return path.with_suffix(".thumb.jpg")


def make_thumb(path: Path) -> Path:
    target = thumb_path(path)
    with Image.open(path) as image:
        image.thumbnail(THUMB_SIZE)
        image.convert("RGB").save(target, "JPEG", quality=80)
    return target


# --------------------------------------------------------------------------- near-duplicates


def phash(gray: Any) -> str:
    """64-bit perceptual hash of a 2-D uint8 array, as 16 hex characters."""
    import cv2
    import numpy as np

    small = cv2.resize(gray, (32, 32), interpolation=cv2.INTER_AREA).astype(np.float32)
    low = cv2.dct(small)[:8, :8].flatten()
    low[np.abs(low) < 0.5] = 0  # rounding noise of a flat picture
    bits = low > np.median(low[1:])  # the first value is only the average brightness
    return f"{int(''.join('1' if b else '0' for b in bits), 2):016x}"


def hash_distance(a: str, b: str) -> int:
    return (int(a, 16) ^ int(b, 16)).bit_count()


# --------------------------------------------------------------------------- images


def _open_image(path: Path) -> Image.Image:
    try:
        image = Image.open(path)
        image.load()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise MediaError("not a readable image") from exc
    return image


def probe_image(path: Path) -> MediaInfo:
    """Size as displayed: photos can carry a rotation flag."""
    with _open_image(path) as image:
        upright = ImageOps.exif_transpose(image)
        return MediaInfo(*upright.size)


def extract_image(path: Path, out_dir: Path) -> Extraction:
    import numpy as np

    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / "000001.jpg"
    with _open_image(path) as image:
        turned = image.getexif().get(0x0112, 1) != 1
        upright = ImageOps.exif_transpose(image).convert("RGB")
        if image.format == "JPEG" and image.mode == "RGB" and not turned:
            shutil.copyfile(path, target)  # already what we need: keep every pixel
        else:
            upright.save(target, "JPEG", quality=95)
        frame = ExtractedFrame(target.name, None, *upright.size, phash(np.asarray(upright.convert("L"))))
    make_thumb(target)
    return Extraction(frames=[frame], read=1, sampled=1)


# --------------------------------------------------------------------------- video


def _open_video(path: Path) -> Any:
    import cv2

    video = cv2.VideoCapture(str(path), cv2.CAP_FFMPEG)
    if not video.isOpened():
        video.release()
        raise MediaError("not a readable video")
    return video


def _stated(video: Any, prop: int) -> float:
    value = video.get(prop)
    return value if math.isfinite(value) and value > 0 else 0.0


def _duration(video: Any) -> float | None:
    import cv2

    fps, count = _stated(video, cv2.CAP_PROP_FPS), _stated(video, cv2.CAP_PROP_FRAME_COUNT)
    seconds = count / fps if fps else 0
    return round(seconds, 3) if 0 < seconds < MAX_DURATION_S else None


def probe_video(path: Path) -> MediaInfo:
    """Decodes one frame, so a file whose codec is missing is refused at upload and not later."""
    video = _open_video(path)
    try:
        ok, picture = video.read()
        if not ok:
            raise MediaError("a video without readable frames")
        height, width = picture.shape[:2]
        return MediaInfo(width, height, _duration(video))
    finally:
        video.release()


def extract_video(
    path: Path,
    out_dir: Path,
    *,
    fps: float,
    dedupe_threshold: int | None,
    max_frames: int,
    tick: Callable[[float, int], None] = lambda fraction, kept: None,
) -> Extraction:
    """Write the sampled frames as JPEG. `tick(fraction, kept)` runs for every decoded frame and may raise.

    A frame is a near-duplicate when it looks like the last frame that was kept. `dedupe_threshold=None` keeps all.
    """
    import cv2

    out_dir.mkdir(parents=True, exist_ok=True)
    video = _open_video(path)
    result = Extraction()
    try:
        source_fps = _stated(video, cv2.CAP_PROP_FPS) or 25.0
        duration = _duration(video)
        last_hash: str | None = None
        time_s, next_slot = -1.0 / source_fps, 0
        while video.grab():
            stated = video.get(cv2.CAP_PROP_POS_MSEC) / 1000
            # Some recorders write no usable timestamps; then count frames instead.
            time_s = stated if math.isfinite(stated) and stated > time_s else time_s + 1 / source_fps
            result.read += 1
            tick(min(time_s / duration, 1.0) if duration else 0.0, len(result.frames))
            slot = math.floor(time_s * fps + 1e-6)
            if slot < next_slot:
                continue
            ok, picture = video.retrieve()
            if not ok:
                continue
            next_slot = slot + 1
            result.sampled += 1
            code = phash(cv2.cvtColor(picture, cv2.COLOR_BGR2GRAY))
            if dedupe_threshold is not None and last_hash and hash_distance(code, last_hash) <= dedupe_threshold:
                result.duplicates += 1
                continue
            if len(result.frames) >= max_frames:
                result.warning = f"stopped at the limit of {max_frames} frames, {time_s:.0f} s into the video"
                break
            last_hash = code
            result.frames.append(_write_frame(out_dir, len(result.frames) + 1, picture, time_s, code))
        else:
            if duration and time_s < duration - max(1.0, duration * 0.05):
                result.warning = f"damaged or cut short: only the first {time_s:.0f} of {duration:.0f} s were readable"
    finally:
        video.release()
    if not result.frames:
        raise MediaError("no readable frames")
    return result


def _write_frame(out_dir: Path, number: int, picture: Any, time_s: float, code: str) -> ExtractedFrame:
    import cv2

    # imencode plus write_bytes, because cv2.imwrite cannot handle non-ASCII folders on Windows.
    ok, data = cv2.imencode(".jpg", picture, [cv2.IMWRITE_JPEG_QUALITY, JPEG_QUALITY])
    if not ok:
        raise MediaError("a frame could not be saved as JPEG")
    path = out_dir / f"{number:06d}.jpg"
    path.write_bytes(data.tobytes())
    height, width = picture.shape[:2]
    scale = min(THUMB_SIZE[0] / width, THUMB_SIZE[1] / height, 1.0)
    small = cv2.resize(
        picture, (max(1, round(width * scale)), max(1, round(height * scale))), None, 0, 0, cv2.INTER_AREA
    )
    ok, data = cv2.imencode(".jpg", small, [cv2.IMWRITE_JPEG_QUALITY, 80])
    if ok:
        thumb_path(path).write_bytes(data.tobytes())
    return ExtractedFrame(path.name, round(time_s, 3), width, height, code)
