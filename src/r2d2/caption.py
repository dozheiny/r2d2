"""Build the HTML caption for a post, within Telegram's length rules."""

from __future__ import annotations

import html
from dataclasses import dataclass

from r2d2.models import Post, Site

CAPTION_LIMIT = 1024
MESSAGE_LIMIT = 4096

_SEPARATOR = "\n\n"
_LABELS = {Site.X: "X", Site.INSTAGRAM: "Instagram"}


@dataclass(frozen=True)
class Caption:
    html: str  # for parse_mode="HTML"
    overflow: list[str]  # plain-text follow-up messages with the full text


def utf16_len(s: str) -> int:
    """Length as Telegram counts it (UTF-16 code units)."""
    return len(s.encode("utf-16-le")) // 2


def _prefix_utf16(s: str, limit: int) -> str:
    """Longest prefix of ``s`` whose UTF-16 length is at most ``limit`` (never splits a character)."""
    used = 0
    for i, ch in enumerate(s):
        used += 2 if ord(ch) > 0xFFFF else 1
        if used > limit:
            return s[:i]
    return s


def _footer(post: Post) -> tuple[str, str]:
    """(html, visible text) of the attribution line."""
    label = _LABELS.get(post.link.site, "Source")
    href = html.escape(post.url, quote=True)
    link_html, link_vis = f'<a href="{href}">{label}</a>', label

    parts_html, parts_vis = [], []
    if post.author_name:
        parts_html.append(f"<b>{html.escape(post.author_name, quote=False)}</b>")
        parts_vis.append(post.author_name)
    if post.author_handle:
        handle = f"@{post.author_handle}"
        parts_html.append(f"({html.escape(handle, quote=False)})" if post.author_name else html.escape(handle, quote=False))
        parts_vis.append(f"({handle})" if post.author_name else handle)

    if parts_html:
        return f"— {' '.join(parts_html)} · {link_html}", f"— {' '.join(parts_vis)} · {link_vis}"
    return f"— {link_html}", f"— {link_vis}"


def _split_message(text: str, limit: int = MESSAGE_LIMIT) -> list[str]:
    """Split into chunks of at most ``limit`` UTF-16 units, preferring newline/space boundaries."""
    chunks: list[str] = []
    rest = text
    while utf16_len(rest) > limit:
        piece = _prefix_utf16(rest, limit)
        cut = max(piece.rfind("\n"), piece.rfind(" "))
        if cut > 0:
            piece = piece[: cut + 1]
        chunks.append(piece)
        rest = rest[len(piece) :]
    if rest:
        chunks.append(rest)
    return chunks


def build_caption(post: Post) -> Caption:
    footer_html, footer_vis = _footer(post)
    text = (post.text or "").strip()
    if not text:
        return Caption(footer_html, [])

    budget = CAPTION_LIMIT - utf16_len(_SEPARATOR + footer_vis)
    if utf16_len(text) <= budget:
        return Caption(html.escape(text, quote=False) + _SEPARATOR + footer_html, [])

    overflow = _split_message(post.text)
    if budget < 2:
        return Caption(footer_html, overflow)

    cut = _prefix_utf16(text, budget - 1)
    space = max(cut.rfind(" "), cut.rfind("\n"))
    if space > 0:
        cut = cut[:space]
    cut = cut.rstrip() + "…"
    return Caption(html.escape(cut, quote=False) + _SEPARATOR + footer_html, overflow)
