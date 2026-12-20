"""X/Twitter posts via the FxTwitter API (one request: text, author, media, all video bitrates)."""

from __future__ import annotations

import httpx

from r2d2.errors import ExtractError, NotFound
from r2d2.models import Link, MediaItem, MediaKind, Post, Variant

FX_API = "https://api.fxtwitter.com/status/{id}"
FX_HEADERS = {"User-Agent": "r2d2-telegram-bot"}
VARIANT_BUDGET = 48 * 1024 * 1024

_KINDS = {"photo": MediaKind.PHOTO, "video": MediaKind.VIDEO, "gif": MediaKind.GIF}


def _orig_photo(url: str) -> str:
    if "name=" in url:
        return url
    return f"{url}{'&' if '?' in url else '?'}name=orig"


def _media_item(entry: dict) -> MediaItem | None:
    kind = _KINDS.get(entry.get("type", ""))
    url = entry.get("url")
    if kind is None or not url:
        return None
    variants = [
        Variant(v["url"], int(v.get("bitrate") or 0))
        for v in entry.get("variants") or []
        if v.get("content_type") == "video/mp4" and v.get("url")
    ]
    return MediaItem(
        kind=kind,
        url=_orig_photo(url) if kind is MediaKind.PHOTO else url,
        width=entry.get("width"),
        height=entry.get("height"),
        duration=entry.get("duration") or None,
        variants=variants if kind is MediaKind.VIDEO else [],
    )


def parse_fxtwitter(data: dict, link: Link) -> Post:
    if data.get("code") == 404:
        raise NotFound(f"fxtwitter: {link.post_id} not found")
    tweet = data.get("tweet")
    if not isinstance(tweet, dict):
        raise ExtractError(f"fxtwitter: unexpected response for {link.post_id}: {data.get('message')}")
    author = tweet.get("author") or {}
    entries = (tweet.get("media") or {}).get("all") or []
    items = [item for item in map(_media_item, entries) if item is not None]
    return Post(
        link=link,
        url=tweet.get("url") or link.url,
        author_name=author.get("name"),
        author_handle=author.get("screen_name"),
        text=tweet.get("text") or "",
        items=items,
        source="fxtwitter",
    )


def select_variant(item: MediaItem) -> str:
    """Best mp4 whose estimated size fits the upload budget; the smallest one if none fits."""
    if not item.variants:
        return item.url or ""
    by_quality = sorted(item.variants, key=lambda v: v.bitrate, reverse=True)
    if item.duration is None:
        return by_quality[0].url
    for variant in by_quality:
        if variant.bitrate * item.duration / 8 * 1.1 <= VARIANT_BUDGET:
            return variant.url
    return by_quality[-1].url


async def fetch_fxtwitter(client: httpx.AsyncClient, link: Link) -> Post:
    url = FX_API.format(id=link.post_id)
    try:
        response = await client.get(url, headers=FX_HEADERS, timeout=10)
    except httpx.HTTPError as exc:
        raise ExtractError(f"fxtwitter request failed: {exc!r}") from exc
    if response.status_code == 404:
        raise NotFound(f"fxtwitter: {link.post_id} not found")
    if response.status_code != 200:
        raise ExtractError(f"fxtwitter returned HTTP {response.status_code}")
    try:
        data = response.json()
    except ValueError as exc:
        raise ExtractError("fxtwitter returned invalid JSON") from exc
    return parse_fxtwitter(data, link)
