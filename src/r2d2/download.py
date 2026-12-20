"""Download every item of a post concurrently into the job's temp folder."""

from __future__ import annotations

import asyncio
from pathlib import Path
from urllib.parse import urlparse

import httpx

from r2d2.errors import ExtractError, NotFound
from r2d2.extractors.twitter import select_variant
from r2d2.models import LocalMedia, MediaItem, MediaKind, Post

BROWSER_UA = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)


def make_client(proxy: str | None = None) -> httpx.AsyncClient:
    """Shared HTTP client; without ``proxy`` it follows HTTPS_PROXY / ALL_PROXY from the environment."""
    return httpx.AsyncClient(
        proxy=proxy,
        follow_redirects=True,
        timeout=httpx.Timeout(60, connect=10),
        limits=httpx.Limits(max_connections=20),
        headers={"User-Agent": BROWSER_UA},
    )


def _extension(item: MediaItem, url: str) -> str:
    if item.kind is not MediaKind.PHOTO:
        return ".mp4"
    path = urlparse(url).path.lower()
    for ext in (".png", ".webp"):
        if path.endswith(ext):
            return ext
    return ".jpg"


async def _fetch(client: httpx.AsyncClient, url: str, target: Path) -> None:
    try:
        async with client.stream("GET", url) as response:
            if response.status_code in (404, 410):
                raise NotFound(f"media gone: HTTP {response.status_code} for {url}")
            response.raise_for_status()
            with target.open("wb") as fh:
                async for chunk in response.aiter_bytes(1 << 16):
                    fh.write(chunk)
    except httpx.HTTPError as exc:
        raise ExtractError(f"download failed for {url}: {exc!r}") from exc


async def _download_one(client: httpx.AsyncClient, item: MediaItem, index: int, workdir: Path) -> LocalMedia:
    if item.local_path is not None:
        return LocalMedia(
            item.kind, item.local_path, item.width, item.height, item.duration, from_ytdlp=True
        )
    url = select_variant(item) if item.kind is MediaKind.VIDEO and item.variants else item.url
    if not url:
        raise ExtractError(f"item {index} has no URL")
    target = workdir / f"{index:02d}{_extension(item, url)}"
    await _fetch(client, url, target)
    return LocalMedia(item.kind, target, item.width, item.height, item.duration)


async def download_items(client: httpx.AsyncClient, post: Post, workdir: Path) -> list[LocalMedia]:
    return list(
        await asyncio.gather(
            *(_download_one(client, item, i, workdir) for i, item in enumerate(post.items, start=1))
        )
    )
