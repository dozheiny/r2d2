"""Find supported Instagram and X post links in message text."""

from __future__ import annotations

import re
from collections.abc import Iterable

from r2d2.models import Link, Site

MAX_LINKS = 5

# Host must not be glued to a preceding word character or dot ("notx.com").
_START = r"(?<![\w.])(?:https?://)?"

_X_RE = re.compile(
    _START
    + r"(?:www\.|mobile\.)?(?:x|twitter|fxtwitter|vxtwitter|fixupx|fixvx)\.com"
    + r"/(?:i/web|[A-Za-z0-9_]{1,15})/status(?:es)?/(?P<id>\d{5,25})",
    re.IGNORECASE,
)

_IG_POST_RE = re.compile(
    _START
    + r"(?:www\.|m\.)?(?:instagram|ddinstagram)\.com"
    + r"/(?:(?!share/|stories/)[A-Za-z0-9_.]{1,30}/)?(?:p|reels?|tv)/(?P<code>[A-Za-z0-9_-]{5,})",
    re.IGNORECASE,
)

_IG_STORY_RE = re.compile(
    _START
    + r"(?:www\.|m\.)?(?:instagram|ddinstagram)\.com"
    + r"/stories/(?!highlights/)(?P<user>[A-Za-z0-9_.]{1,30})/(?P<id>\d{5,25})",
    re.IGNORECASE,
)

# Share links carry a token, not a shortcode: keep the share form so gallery-dl can follow its redirect.
_IG_SHARE_RE = re.compile(
    _START
    + r"(?:www\.|m\.)?(?:instagram|ddinstagram)\.com"
    + r"/share/(?:(?P<kind>p|reels?|tv)/)?(?P<token>[A-Za-z0-9_-]{5,})",
    re.IGNORECASE,
)


def _links_in(text: str) -> list[Link]:
    found: list[tuple[int, Link]] = []
    for m in _X_RE.finditer(text):
        post_id = m["id"]
        found.append((m.start(), Link(Site.X, post_id, f"https://x.com/i/status/{post_id}")))
    for m in _IG_POST_RE.finditer(text):
        code = m["code"]
        found.append((m.start(), Link(Site.INSTAGRAM, code, f"https://www.instagram.com/p/{code}/")))
    for m in _IG_STORY_RE.finditer(text):
        user, story_id = m["user"], m["id"]
        found.append(
            (
                m.start(),
                Link(
                    Site.INSTAGRAM,
                    f"story:{story_id}",
                    f"https://www.instagram.com/stories/{user}/{story_id}/",
                ),
            )
        )
    for m in _IG_SHARE_RE.finditer(text):
        token, kind = m["token"], m["kind"]
        path = f"{kind.lower()}/{token}" if kind else token
        found.append((m.start(), Link(Site.INSTAGRAM, f"share:{token}", f"https://www.instagram.com/share/{path}/")))
    found.sort(key=lambda pair: pair[0])
    return [link for _, link in found]


def find_links(text: str, extra_urls: Iterable[str] = ()) -> list[Link]:
    """Supported links in ``text`` then ``extra_urls``, deduplicated, in order, at most MAX_LINKS."""
    result: list[Link] = []
    seen: set[str] = set()
    for chunk in (text or "", *extra_urls):
        for link in _links_in(chunk):
            if link.key in seen:
                continue
            seen.add(link.key)
            result.append(link)
            if len(result) == MAX_LINKS:
                return result
    return result
