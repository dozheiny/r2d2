import html
import re

from r2d2.caption import CAPTION_LIMIT, MESSAGE_LIMIT, build_caption, utf16_len
from r2d2.models import Link, Post, Site


def post(text, name="The Ellen Show", handle="TheEllenShow", site=Site.X):
    link = Link(site, "1", "https://x.com/i/status/1")
    return Post(link, "https://x.com/TheEllenShow/status/1", name, handle, text, [], "fxtwitter")


def visible(html_text):
    return html.unescape(re.sub(r"<[^>]+>", "", html_text))


def test_limits():
    assert (CAPTION_LIMIT, MESSAGE_LIMIT) == (1024, 4096)


def test_utf16_len_counts_astral_chars_twice():
    assert utf16_len("abc") == 3 and utf16_len("😀") == 2


def test_short_caption():
    c = build_caption(post("Hello <world> & co"))
    assert c.html == (
        "Hello &lt;world&gt; &amp; co\n\n— <b>The Ellen Show</b> (@TheEllenShow) · "
        '<a href="https://x.com/TheEllenShow/status/1">X</a>'
    )
    assert c.overflow == []


def test_empty_text_footer_only_and_instagram_label():
    c = build_caption(post("", name=None, handle="some.user", site=Site.INSTAGRAM))
    assert c.html == '— @some.user · <a href="https://x.com/TheEllenShow/status/1">Instagram</a>'


def test_name_only():
    c = build_caption(post("", name="Some <User>", handle=None))
    assert c.html.startswith("— <b>Some &lt;User&gt;</b> · <a href=")


def test_no_author():
    assert build_caption(post("", name=None, handle=None)).html.startswith("— <a href=")


def test_long_text_truncated_with_overflow():
    body = "word " * 600
    c = build_caption(post(body))
    assert utf16_len(visible(c.html)) <= 1024
    assert "…\n\n— <b>The Ellen Show</b>" in c.html
    assert c.overflow == [body]


def test_emoji_counts_as_two_units():
    body = "😀" * 600
    c = build_caption(post(body))
    assert utf16_len(visible(c.html)) <= 1024 and c.overflow == [body]
    assert "\ud83d" not in c.html  # no lone surrogate halves


def test_html_chars_near_limit_still_fit():
    body = "&<>" * 400
    c = build_caption(post(body))
    assert utf16_len(visible(c.html)) <= 1024 and "&amp;" in c.html


def test_text_exactly_at_limit_is_not_truncated():
    footer_visible = "\n\n— The Ellen Show (@TheEllenShow) · X"
    body = "a" * (1024 - utf16_len(footer_visible))
    c = build_caption(post(body))
    assert c.overflow == [] and utf16_len(visible(c.html)) == 1024


def test_overflow_chunks():
    body = "line of text\n" * 800
    c = build_caption(post(body))
    assert "".join(c.overflow) == body
    assert all(utf16_len(ch) <= 4096 for ch in c.overflow) and len(c.overflow) == 3


def test_overflow_without_whitespace_still_splits():
    body = "x" * 9000
    c = build_caption(post(body))
    assert "".join(c.overflow) == body and all(utf16_len(ch) <= 4096 for ch in c.overflow)
