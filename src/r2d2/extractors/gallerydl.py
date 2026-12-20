"""gallery-dl in-process: Instagram's primary extractor and X's first fallback."""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from pathlib import Path

from gallery_dl import config as gdl_config
from gallery_dl import exception as gdl_exc
from gallery_dl.job import DataJob

from r2d2.errors import BotError, ExtractError, LoginRequired, NotFound
from r2d2.models import Link, MediaItem, MediaKind, Post

_URL_MESSAGE = 3
_AUDIO_EXTENSIONS = {"m4a", "mp3", "aac", "opus", "ogg"}
_VIDEO_EXTENSIONS = {"mp4", "mov", "webm", "m4v"}
_X_TYPES = {"photo": MediaKind.PHOTO, "video": MediaKind.VIDEO, "animated_gif": MediaKind.GIF}


def configure_gallerydl(ig_cookies: Path | None, x_cookies: Path | None, proxy: str | None = None) -> None:
    gdl_config.set(("extractor",), "timeout", 20)
    gdl_config.set(("extractor",), "proxy", proxy)  # None: follow HTTPS_PROXY / ALL_PROXY from the environment
    # Defaults are built for bulk scraping (Instagram: 6-12 s between requests, 4 x 60 s on HTTP 429).
    # A chat bot fetches one post at a time and must answer in seconds; still pace Instagram a little
    # to limit the risk of the cookie account being flagged.
    gdl_config.set(("extractor",), "retries", 1)
    gdl_config.set(("extractor",), "sleep-429", 10)
    gdl_config.set(("extractor", "instagram"), "sleep-request", "2.0-4.0")
    # "merged": progressive mp4 that already contains the sound, no DASH/ytdl step.
    gdl_config.set(("extractor", "instagram"), "videos", "merged")
    gdl_config.set(("extractor", "instagram"), "audio", False)
    if ig_cookies is not None:
        gdl_config.set(("extractor", "instagram"), "cookies", str(ig_cookies))
    if x_cookies is not None:
        gdl_config.set(("extractor", "twitter"), "cookies", str(x_cookies))


def run_gallerydl(url: str) -> tuple[list, BaseException | None]:
    """Collect gallery-dl's metadata messages for ``url`` without downloading anything."""
    try:
        job = DataJob(url, file=None)
        job.run()
    except Exception as exc:  # unsupported URL and other setup failures
        return [], exc
    return job.data, job.exception


def _instagram_item(url: str, meta: dict) -> MediaItem | None:
    extension = (meta.get("extension") or "").lower()
    if url.startswith("ytdl:") or extension in _AUDIO_EXTENSIONS:
        return None
    is_video = bool(meta.get("video_url")) or extension in _VIDEO_EXTENSIONS
    return MediaItem(
        kind=MediaKind.VIDEO if is_video else MediaKind.PHOTO,
        url=url,
        width=meta.get("width") or None,
        height=meta.get("height") or None,
        duration=meta.get("duration") or None,
    )


def _twitter_item(url: str, meta: dict) -> MediaItem | None:
    extension = (meta.get("extension") or "").lower()
    kind = _X_TYPES.get(meta.get("type", ""))
    if kind is None:
        kind = MediaKind.VIDEO if extension in _VIDEO_EXTENSIONS else MediaKind.PHOTO
    return MediaItem(
        kind=kind,
        url=url,
        width=meta.get("width") or None,
        height=meta.get("height") or None,
        duration=meta.get("duration") or None,
    )


def parse_gallerydl(messages: Sequence[Sequence], link: Link) -> Post:
    url_messages = [m for m in messages if m and m[0] == _URL_MESSAGE]
    items: list[MediaItem] = []
    text, name, handle, post_url = "", None, None, link.url

    for _, url, meta in url_messages:
        if meta.get("category") == "twitter":
            author = meta.get("author") or {}
            handle, name, text = author.get("name"), author.get("nick"), meta.get("content") or ""
            if handle and meta.get("tweet_id"):
                post_url = f"https://x.com/{handle}/status/{meta['tweet_id']}"
            item = _twitter_item(url, meta)
        else:
            handle, name = meta.get("username"), meta.get("fullname")
            text, post_url = meta.get("description") or "", meta.get("post_url") or link.url
            item = _instagram_item(url, meta)
        if item is not None:
            items.append(item)

    return Post(
        link=link,
        url=post_url,
        author_name=name,
        author_handle=handle,
        text=text,
        items=items,
        source="gallery-dl",
    )


def gallerydl_error(exc: BaseException) -> BotError:
    message = str(exc)
    if isinstance(exc, (gdl_exc.AuthenticationError, gdl_exc.AuthorizationError, gdl_exc.ChallengeError)):
        return LoginRequired(message)
    if isinstance(exc, gdl_exc.NotFoundError):
        return NotFound(message)
    if isinstance(exc, gdl_exc.AbortExtraction) and ("login" in message.lower() or "challenge" in message.lower()):
        return LoginRequired(message)  # Instagram bounced the session to its login/challenge page
    if isinstance(exc, gdl_exc.HttpError):
        status = getattr(exc, "status", 0)
        if status in (401, 403) or message.startswith(("'401", "'403")):
            return LoginRequired(message)
        if status == 404 or message.startswith("'404"):
            return NotFound(message)
    return ExtractError(f"gallery-dl: {exc.__class__.__name__}: {message}")


async def fetch_gallerydl(link: Link) -> Post:
    data, exc = await asyncio.to_thread(run_gallerydl, link.url)
    if exc is not None:
        raise gallerydl_error(exc) from exc
    return parse_gallerydl(data, link)
