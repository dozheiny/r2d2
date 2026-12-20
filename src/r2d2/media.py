"""ffmpeg/ffprobe steps that make downloaded files play well in Telegram and fit its limits."""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass, replace
from pathlib import Path

from r2d2.errors import TooLarge
from r2d2.models import LocalMedia, MediaKind

log = logging.getLogger(__name__)

TG_FILE_LIMIT = 52_428_800  # 50 MiB per file for bots
TG_PHOTO_LIMIT = 10_485_760  # 10 MiB per photo
THUMB_MAX_BYTES = 200 * 1024
_MIN_VIDEO_BPS = 250_000
_AUDIO_BPS = 128_000


@dataclass(frozen=True)
class VideoInfo:
    width: int
    height: int
    duration: float


async def _run(*args: str, timeout: float | None = None) -> tuple[int, bytes, bytes]:
    proc = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
    except TimeoutError:
        proc.kill()
        await proc.wait()
        raise
    return proc.returncode, out, err


def _tail(err: bytes) -> str:
    return err.decode(errors="replace").strip()[-500:]


async def probe(path: Path) -> VideoInfo:
    rc, out, err = await _run(
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=width,height:format=duration", "-of", "json", str(path),
    )
    if rc != 0:
        raise RuntimeError(f"ffprobe failed for {path.name}: {_tail(err)}")
    data = json.loads(out or b"{}")
    streams = data.get("streams") or []
    if not streams or not streams[0].get("width"):
        raise RuntimeError(f"ffprobe found no video stream in {path.name}")
    try:
        duration = float((data.get("format") or {}).get("duration") or 0)
    except ValueError:
        duration = 0.0
    return VideoInfo(int(streams[0]["width"]), int(streams[0]["height"]), duration)


async def make_thumbnail(video: Path, out: Path, duration: float) -> Path | None:
    at = min(1.0, duration / 2) if duration > 0 else 0.0
    rc, _, err = await _run(
        "ffmpeg", "-v", "error", "-y", "-ss", f"{at:.3f}", "-i", str(video), "-frames:v", "1",
        "-vf", "scale=320:320:force_original_aspect_ratio=decrease", "-q:v", "5", str(out),
    )
    if rc != 0 or not out.exists():
        log.debug("thumbnail failed for %s: %s", video.name, _tail(err))
        return None
    if out.stat().st_size > THUMB_MAX_BYTES:
        return None
    return out


async def faststart(path: Path) -> Path:
    out = path.with_name(f"{path.stem}.fs.mp4")
    rc, _, err = await _run(
        "ffmpeg", "-v", "error", "-y", "-i", str(path), "-c", "copy", "-movflags", "+faststart", str(out)
    )
    if rc != 0:
        raise RuntimeError(f"faststart remux failed for {path.name}: {_tail(err)}")
    return out


def shrink_bitrate(duration: float, limit: int = TG_FILE_LIMIT) -> int | None:
    """Video bitrate (bits/s) that keeps a re-encode under ``limit``; None if it would look awful."""
    if duration <= 0:
        return None
    bps = int(limit * 47 / 50 * 8 / duration - _AUDIO_BPS)
    return bps if bps >= _MIN_VIDEO_BPS else None


async def shrink_to_fit(path: Path, duration: float, limit: int = TG_FILE_LIMIT, timeout: float = 180) -> Path:
    bps = shrink_bitrate(duration, limit)
    if bps is None:
        raise TooLarge(f"{path.name}: {duration:.0f}s cannot fit {limit} bytes at a watchable bitrate")
    out = path.with_name(f"{path.stem}.small.mp4")
    try:
        rc, _, err = await _run(
            "ffmpeg", "-v", "error", "-y", "-i", str(path),
            "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2",
            "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
            "-b:v", str(bps), "-maxrate", str(bps), "-bufsize", str(2 * bps),
            "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart", str(out),
            timeout=timeout,
        )
    except TimeoutError:
        raise TooLarge(f"{path.name}: re-encode took longer than {timeout:.0f}s") from None
    if rc != 0:
        raise RuntimeError(f"re-encode failed for {path.name}: {_tail(err)}")
    if out.stat().st_size > limit:
        raise TooLarge(f"{path.name}: re-encode still {out.stat().st_size} bytes")
    return out


async def _prepare_video(m: LocalMedia, workdir: Path) -> LocalMedia:
    path = await faststart(m.path) if m.from_ytdlp else m.path
    if path.stat().st_size > TG_FILE_LIMIT:
        duration = m.duration or (await probe(path)).duration
        path = await shrink_to_fit(path, duration)
    info = await probe(path)
    thumb = await make_thumbnail(path, workdir / f"{path.stem}.thumb.jpg", info.duration)
    return replace(m, path=path, width=info.width, height=info.height, duration=info.duration, thumbnail=thumb)


async def _prepare_photo(m: LocalMedia) -> LocalMedia | None:
    size = m.path.stat().st_size
    width, height = m.width, m.height
    if not (width and height):
        info = await probe(m.path)
        width, height = info.width, info.height
    as_document = (
        size > TG_PHOTO_LIMIT
        or width + height > 10_000
        or max(width, height) / max(1, min(width, height)) > 20
    )
    if as_document and size > TG_FILE_LIMIT:
        log.warning("dropping %s: %d bytes is over the 50 MB document limit", m.path.name, size)
        return None
    return replace(m, width=width, height=height, as_document=as_document)


async def prepare(media: list[LocalMedia], workdir: Path) -> list[LocalMedia]:
    async def one(m: LocalMedia) -> LocalMedia | None:
        if m.kind is MediaKind.PHOTO:
            return await _prepare_photo(m)
        return await _prepare_video(m, workdir)

    prepared = await asyncio.gather(*(one(m) for m in media))
    return [m for m in prepared if m is not None]
