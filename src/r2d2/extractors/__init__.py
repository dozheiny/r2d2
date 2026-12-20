"""Per-site extraction chains: try the best source first, fall back on failure."""

from __future__ import annotations

import logging
from collections.abc import Awaitable
from dataclasses import dataclass
from pathlib import Path

import httpx

from r2d2.errors import BotError, ExtractError, NoMedia, NotFound
from r2d2.extractors import gallerydl, twitter, ytdlp
from r2d2.models import Link, Post, Site

log = logging.getLogger(__name__)


@dataclass
class ExtractContext:
    client: httpx.AsyncClient
    ig_cookies: Path | None
    x_cookies: Path | None
    proxy: str | None = None


async def _attempt(name: str, link: Link, call: Awaitable[Post]) -> Post | BotError:
    """Run one source; return its Post, or the BotError it failed with."""
    try:
        return await call
    except BotError as exc:
        log.info("%s: %s failed: %s: %s", link.key, name, exc.__class__.__name__, exc)
        return exc
    except Exception as exc:
        log.warning("%s: %s crashed", link.key, name, exc_info=True)
        return ExtractError(f"{name} crashed: {exc!r}")


async def _extract_x(link: Link, ctx: ExtractContext, workdir: Path) -> Post:
    result = await _attempt("fxtwitter", link, twitter.fetch_fxtwitter(ctx.client, link))
    if isinstance(result, Post):
        if not result.items:
            raise NoMedia(f"{link.key}: tweet has no media")
        return result
    if isinstance(result, NotFound):
        raise result

    errors = [result]
    for name, call in (
        ("gallery-dl", lambda: gallerydl.fetch_gallerydl(link)),
        ("yt-dlp", lambda: ytdlp.fetch_ytdlp(link, workdir, ctx.x_cookies, proxy=ctx.proxy)),
    ):
        result = await _attempt(name, link, call())
        if isinstance(result, Post):
            if result.items:
                return result
            errors.append(NoMedia(f"{name}: no media"))
        else:
            errors.append(result)

    # The LoginRequired copy talks about Instagram, so X never surfaces it:
    # not found if any source says so, silent if both fallbacks agree there is
    # no media, otherwise the generic failure.
    if any(isinstance(e, NotFound) for e in errors):
        raise next(e for e in errors if isinstance(e, NotFound))
    if all(isinstance(e, NoMedia) for e in errors[1:]):
        raise errors[-1]
    raise ExtractError("; ".join(f"{e.__class__.__name__}: {e}" for e in errors))


async def _extract_instagram(link: Link, ctx: ExtractContext, workdir: Path) -> Post:
    first = await _attempt("gallery-dl", link, gallerydl.fetch_gallerydl(link))
    if isinstance(first, Post) and first.items:
        return first

    second = await _attempt("yt-dlp", link, ytdlp.fetch_ytdlp(link, workdir, ctx.ig_cookies, proxy=ctx.proxy))
    if isinstance(second, Post) and second.items:
        return second

    if isinstance(first, BotError):
        raise first
    raise NoMedia(f"{link.key}: post has no media")


async def extract(link: Link, ctx: ExtractContext, workdir: Path) -> Post:
    if link.site is Site.X:
        return await _extract_x(link, ctx, workdir)
    return await _extract_instagram(link, ctx, workdir)
