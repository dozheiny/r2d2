"""Live end-to-end check without Telegram: extract, download, prepare and plan one link.

    uv run python scripts/smoke.py URL [--ig-cookies PATH] [--x-cookies PATH] [--keep]
"""

from __future__ import annotations

import argparse
import asyncio
import os
import shutil
import sys
import tempfile
import time
from pathlib import Path

from r2d2.caption import build_caption, utf16_len
from r2d2.download import download_items, make_client
from r2d2.errors import BotError
from r2d2.extractors import ExtractContext, extract
from r2d2.extractors.gallerydl import configure_gallerydl
from r2d2.links import find_links
from r2d2.media import prepare
from r2d2.sender import plan_sends


async def run(url: str, ig_cookies: Path | None, x_cookies: Path | None, keep: bool, proxy: str | None) -> int:
    links = find_links(url)
    if not links:
        print(f"not a supported link: {url}")
        return 1
    link = links[0]
    configure_gallerydl(ig_cookies, x_cookies, proxy)
    workdir = Path(tempfile.mkdtemp(prefix="r2d2-smoke-"))
    started = time.monotonic()
    try:
        async with make_client(proxy) as client:
            post = await extract(link, ExtractContext(client, ig_cookies, x_cookies, proxy), workdir)
            t_extract = time.monotonic() - started
            media = await prepare(await download_items(client, post, workdir), workdir)
        caption = build_caption(post)
        ops = plan_sends(media, caption)
        report(link, post, media, caption, ops, t_extract, time.monotonic() - started)
        if keep:
            print(f"files    {workdir}")
        return 0
    except BotError as exc:
        print(f"{exc.__class__.__name__}: {exc}")
        print(f"reply in group: {exc.user_message!r}")
        return 1
    finally:
        if not keep:
            shutil.rmtree(workdir, ignore_errors=True)


def report(link, post, media, caption, ops, t_extract: float, t_total: float) -> None:
    print(f"link     {link.key}  ->  {post.url}")
    print(f"source   {post.source}  (extract {t_extract:.1f}s, total {t_total:.1f}s)")
    print(f"author   {post.author_name!r} @{post.author_handle}")
    for m in media:
        size = m.path.stat().st_size / 1_048_576 if m.path.exists() else 0
        extra = f" {m.duration:.1f}s thumb={'yes' if m.thumbnail else 'no'}" if m.duration else ""
        doc = " (as document)" if m.as_document else ""
        print(f"  {m.kind:<5} {size:6.2f} MB  {m.width}x{m.height}{extra}{doc}  {m.path.name}")
    print(f"caption  {utf16_len(caption.html)} chars html, overflow messages: {len(caption.overflow)}")
    print(f"plan     {[op.method for op in ops]}")


def _env_path(name: str) -> Path | None:
    value = os.environ.get(name, "").strip()
    return Path(value) if value else None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("url")
    parser.add_argument("--ig-cookies", type=Path, default=_env_path("IG_COOKIES"), help="default: $IG_COOKIES")
    parser.add_argument("--x-cookies", type=Path, default=_env_path("X_COOKIES"), help="default: $X_COOKIES")
    parser.add_argument("--keep", action="store_true", help="keep downloaded files and print their folder")
    parser.add_argument(
        "--proxy",
        default=os.environ.get("PROXY") or None,
        help="e.g. socks5h://127.0.0.1:1080 (default: $PROXY; otherwise HTTPS_PROXY/ALL_PROXY are followed)",
    )
    args = parser.parse_args()
    sys.exit(asyncio.run(run(args.url, args.ig_cookies, args.x_cookies, args.keep, args.proxy)))


if __name__ == "__main__":
    main()
