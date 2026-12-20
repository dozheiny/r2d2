import pytest

from r2d2.links import find_links
from r2d2.models import Link, Site


def X(i):
    return Link(Site.X, i, f"https://x.com/i/status/{i}")


def IG(c):
    return Link(Site.INSTAGRAM, c, f"https://www.instagram.com/p/{c}/")


@pytest.mark.parametrize(
    "url",
    [
        "https://x.com/someone/status/1577719286659006464?s=20",
        "https://twitter.com/someone/status/1577719286659006464",
        "http://mobile.twitter.com/someone/status/1577719286659006464",
        "https://www.twitter.com/someone/statuses/1577719286659006464",
        "https://fxtwitter.com/someone/status/1577719286659006464",
        "https://vxtwitter.com/someone/status/1577719286659006464/photo/1",
        "https://fixupx.com/someone/status/1577719286659006464",
        "https://fixvx.com/someone/status/1577719286659006464",
        "https://x.com/i/web/status/1577719286659006464",
        "x.com/someone/status/1577719286659006464",
    ],
)
def test_x_forms(url):
    assert find_links(f"look {url} lol") == [X("1577719286659006464")]


@pytest.mark.parametrize(
    "url",
    [
        "https://www.instagram.com/p/DAbCdEfGhIj/",
        "https://instagram.com/reel/DAbCdEfGhIj/?igsh=abc123",
        "https://www.instagram.com/reels/DAbCdEfGhIj",
        "https://www.instagram.com/tv/DAbCdEfGhIj/",
        "https://m.instagram.com/some.user/p/DAbCdEfGhIj/",
        "https://www.instagram.com/some.user/reel/DAbCdEfGhIj/",
        "https://www.ddinstagram.com/p/DAbCdEfGhIj/",
    ],
)
def test_instagram_forms(url):
    assert find_links(url) == [IG("DAbCdEfGhIj")]


def test_instagram_story():
    assert find_links("https://www.instagram.com/stories/some.user/3500000000000000000/") == [
        Link(
            Site.INSTAGRAM,
            "story:3500000000000000000",
            "https://www.instagram.com/stories/some.user/3500000000000000000/",
        )
    ]


@pytest.mark.parametrize(
    "text",
    [
        "https://x.com/someone",
        "https://www.instagram.com/some.user/",
        "https://example.com/p/DAbCdEfGhIj/",
        "https://notx.com/a/status/123456",
        "hello world",
        "",
    ],
)
def test_no_match(text):
    assert find_links(text) == []


def test_dedupe_and_order():
    text = (
        "https://www.instagram.com/p/AAAAAAA/ https://x.com/a/status/111111 "
        "https://fxtwitter.com/a/status/111111 https://instagram.com/reel/AAAAAAA/"
    )
    assert find_links(text) == [IG("AAAAAAA"), X("111111")]


def test_x_before_instagram_follows_text_order():
    assert find_links("https://x.com/a/status/111111 then https://www.instagram.com/p/AAAAAAA/") == [
        X("111111"),
        IG("AAAAAAA"),
    ]


def test_extra_urls_and_cap():
    links = find_links(
        "x.com/a/status/100001",
        extra_urls=[f"https://x.com/a/status/10000{i}" for i in range(2, 9)],
    )
    assert [link.post_id for link in links] == ["100001", "100002", "100003", "100004", "100005"]


@pytest.mark.parametrize(
    "url,expected",
    [
        ("https://www.instagram.com/share/reel/BAJkZ3xYz1/", "https://www.instagram.com/share/reel/BAJkZ3xYz1/"),
        ("https://instagram.com/share/p/BAJkZ3xYz1?igsh=x", "https://www.instagram.com/share/p/BAJkZ3xYz1/"),
        ("https://www.instagram.com/share/BAJkZ3xYz1/", "https://www.instagram.com/share/BAJkZ3xYz1/"),
    ],
)
def test_instagram_share_links_keep_share_form(url, expected):
    # share tokens are not shortcodes: gallery-dl must follow the share redirect itself
    assert find_links(url) == [Link(Site.INSTAGRAM, "share:BAJkZ3xYz1", expected)]


def test_story_highlights_are_out_of_scope():
    assert find_links("https://www.instagram.com/stories/highlights/17900000000000000/") == []
