"""yt-dlp fallback: downloads videos itself (reels without cookies, X when FxTwitter is down)."""

from __future__ import annotations

import asyncio
import logging
import shutil
from pathlib import Path

from yt_dlp import YoutubeDL

from r2d2.errors import BotError, ExtractError, LoginRequired, NoMedia, NotFound
from r2d2.models import Link, MediaItem, MediaKind, Post

YTDLP_FORMAT = "bv*[filesize<?48M]+ba/b[filesize<?48M]/bv*+ba/b"

_log = logging.getLogger("yt_dlp")


class _QuietLogger:
    """yt-dlp prints errors to stderr even when quiet; failures already surface as exceptions."""

    def debug(self, msg: str) -> None:
        _log.debug(msg)

    info = warning = error = debug


def ytdlp_options(workdir: Path, cookies: Path | None, proxy: str | None = None) -> dict:
    options = {
        "format": YTDLP_FORMAT,
        "outtmpl": str(workdir / "ytdlp_%(autonumber)s.%(ext)s"),
        "merge_output_format": "mp4",
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "playlist_items": "1:10",
        "socket_timeout": 20,
        "retries": 2,
        "logger": _QuietLogger(),
    }
    if cookies is not None:
        options["cookiefile"] = str(cookies)
    if proxy is not None:
        options["proxy"] = proxy
    return options


def _downloaded_path(entry: dict) -> Path | None:
    downloads = entry.get("requested_downloads") or []
    if downloads and downloads[0].get("filepath"):
        return Path(downloads[0]["filepath"])
    return None


def post_from_info(info: dict, link: Link) -> Post:
    entries = info.get("entries") if info.get("_type") == "playlist" else [info]
    entries = [e for e in entries or [] if e]
    items = []
    for entry in entries:
        path = _downloaded_path(entry)
        if path is None:
            continue
        items.append(
            MediaItem(
                kind=MediaKind.VIDEO,
                url=None,
                local_path=path,
                width=entry.get("width"),
                height=entry.get("height"),
                duration=entry.get("duration"),
            )
        )
    first = entries[0] if entries else {}
    text = info.get("description") or first.get("description") or ""
    return Post(
        link=link,
        url=info.get("webpage_url") or link.url,
        author_name=info.get("uploader") or first.get("uploader"),
        author_handle=info.get("channel") or info.get("uploader_id") or first.get("channel") or first.get("uploader_id"),
        text=text,
        items=items,
        source="yt-dlp",
    )


def ytdlp_error(exc: BaseException) -> BotError:
    message = str(exc)
    lowered = message.lower()
    if "no video" in lowered:
        return NoMedia(message)
    if "login" in lowered or "cookies" in lowered:
        return LoginRequired(message)
    if any(word in lowered for word in ("404", "not exist", "unavailable", "private")):
        return NotFound(message)
    return ExtractError(f"yt-dlp: {message}")


def _download(link: Link, workdir: Path, cookies: Path | None, proxy: str | None) -> Post:
    with YoutubeDL(ytdlp_options(workdir, cookies, proxy)) as ydl:
        info = ydl.extract_info(link.url, download=True)
    return post_from_info(info, link)


async def fetch_ytdlp(link: Link, workdir: Path, cookies: Path | None, proxy: str | None = None) -> Post:
    if cookies is not None:
        # yt-dlp writes its cookie jar back on exit (and may drop an expired session from it):
        # give it a private copy so the owner's file is never modified, even when mounted read-only.
        private = workdir / "ytdlp-cookies.txt"
        shutil.copyfile(cookies, private)
        cookies = private
    try:
        return await asyncio.to_thread(_download, link, workdir, cookies, proxy)
    except BotError:
        raise
    except Exception as exc:
        raise ytdlp_error(exc) from exc
