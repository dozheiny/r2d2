from pathlib import Path

import pytest

from r2d2 import extractors
from r2d2.errors import ExtractError, LoginRequired, NoMedia, NotFound
from r2d2.extractors import ExtractContext, extract
from r2d2.models import Link, MediaItem, MediaKind, Post, Site

X_LINK = Link(Site.X, "1", "https://x.com/i/status/1")
IG_LINK = Link(Site.INSTAGRAM, "abcde", "https://www.instagram.com/p/abcde/")
CTX = ExtractContext(client=None, ig_cookies=Path("/ig.txt"), x_cookies=Path("/x.txt"))


def make_post(link, source, items=1):
    return Post(link, link.url, None, None, "", [MediaItem(MediaKind.PHOTO, "u")] * items, source)


def stub(monkeypatch, fx=None, gdl=None, ytdl=None):
    """Install fake fetchers. Each outcome is a Post to return or an exception instance to raise."""
    calls = []

    def outcome(name, value):
        calls.append(name)
        if isinstance(value, BaseException):
            raise value
        return value

    async def fake_fx(client, link):
        return outcome("fx", fx)

    async def fake_gdl(link):
        return outcome("gdl", gdl)

    async def fake_ytdl(link, workdir, cookies, proxy=None):
        calls.append(("cookies", cookies))
        calls.append(("proxy", proxy))
        return outcome("ytdl", ytdl)

    monkeypatch.setattr(extractors.twitter, "fetch_fxtwitter", fake_fx)
    monkeypatch.setattr(extractors.gallerydl, "fetch_gallerydl", fake_gdl)
    monkeypatch.setattr(extractors.ytdlp, "fetch_ytdlp", fake_ytdl)
    return calls


def names(calls):
    return [c for c in calls if isinstance(c, str)]


async def test_x_fx_success_skips_fallbacks(monkeypatch, tmp_path):
    calls = stub(monkeypatch, fx=make_post(X_LINK, "fxtwitter"))
    assert (await extract(X_LINK, CTX, tmp_path)).source == "fxtwitter"
    assert names(calls) == ["fx"]


async def test_x_fx_error_uses_gallerydl(monkeypatch, tmp_path):
    calls = stub(monkeypatch, fx=ExtractError("down"), gdl=make_post(X_LINK, "gallery-dl"))
    assert (await extract(X_LINK, CTX, tmp_path)).source == "gallery-dl"
    assert names(calls) == ["fx", "gdl"]


async def test_x_gallerydl_empty_uses_ytdlp_with_x_cookies(monkeypatch, tmp_path):
    calls = stub(monkeypatch, fx=ExtractError("down"), gdl=make_post(X_LINK, "gallery-dl", 0), ytdl=make_post(X_LINK, "yt-dlp"))
    assert (await extract(X_LINK, CTX, tmp_path)).source == "yt-dlp"
    assert ("cookies", Path("/x.txt")) in calls


async def test_x_not_found_no_fallback(monkeypatch, tmp_path):
    calls = stub(monkeypatch, fx=NotFound("gone"))
    with pytest.raises(NotFound):
        await extract(X_LINK, CTX, tmp_path)
    assert names(calls) == ["fx"]


async def test_x_text_only_is_no_media(monkeypatch, tmp_path):
    calls = stub(monkeypatch, fx=make_post(X_LINK, "fxtwitter", 0))
    with pytest.raises(NoMedia):
        await extract(X_LINK, CTX, tmp_path)
    assert names(calls) == ["fx"]


async def test_x_login_failure_is_generic_not_instagram_copy(monkeypatch, tmp_path):
    stub(monkeypatch, fx=ExtractError("down"), gdl=LoginRequired("401"), ytdl=NoMedia("no video"))
    with pytest.raises(ExtractError):
        await extract(X_LINK, CTX, tmp_path)


async def test_x_fallbacks_agree_no_media(monkeypatch, tmp_path):
    stub(monkeypatch, fx=ExtractError("down"), gdl=make_post(X_LINK, "gallery-dl", 0), ytdl=NoMedia("no video"))
    with pytest.raises(NoMedia):
        await extract(X_LINK, CTX, tmp_path)


async def test_x_fallback_not_found_wins(monkeypatch, tmp_path):
    stub(monkeypatch, fx=ExtractError("down"), gdl=NotFound("404"), ytdl=ExtractError("y"))
    with pytest.raises(NotFound):
        await extract(X_LINK, CTX, tmp_path)


async def test_x_all_fail_generic(monkeypatch, tmp_path):
    stub(monkeypatch, fx=ExtractError("down"), gdl=ExtractError("x"), ytdl=ExtractError("y"))
    with pytest.raises(ExtractError):
        await extract(X_LINK, CTX, tmp_path)


async def test_ig_success_skips_ytdlp(monkeypatch, tmp_path):
    calls = stub(monkeypatch, gdl=make_post(IG_LINK, "gallery-dl"))
    assert (await extract(IG_LINK, CTX, tmp_path)).source == "gallery-dl"
    assert names(calls) == ["gdl"]


async def test_ig_login_required_reel_via_ytdlp(monkeypatch, tmp_path):
    calls = stub(monkeypatch, gdl=LoginRequired("401"), ytdl=make_post(IG_LINK, "yt-dlp"))
    assert (await extract(IG_LINK, CTX, tmp_path)).source == "yt-dlp"
    assert ("cookies", Path("/ig.txt")) in calls


async def test_ig_photo_without_cookies(monkeypatch, tmp_path):
    stub(monkeypatch, gdl=LoginRequired("401"), ytdl=NoMedia("There is no video in this post"))
    with pytest.raises(LoginRequired):
        await extract(IG_LINK, CTX, tmp_path)


async def test_ig_empty_gdl_falls_back(monkeypatch, tmp_path):
    calls = stub(monkeypatch, gdl=make_post(IG_LINK, "gallery-dl", 0), ytdl=make_post(IG_LINK, "yt-dlp"))
    assert (await extract(IG_LINK, CTX, tmp_path)).source == "yt-dlp"
    assert names(calls) == ["gdl", "ytdl"]


async def test_ig_empty_everywhere_is_no_media(monkeypatch, tmp_path):
    stub(monkeypatch, gdl=make_post(IG_LINK, "gallery-dl", 0), ytdl=NoMedia("no video"))
    with pytest.raises(NoMedia):
        await extract(IG_LINK, CTX, tmp_path)


@pytest.mark.parametrize("link", [X_LINK, IG_LINK])
async def test_proxy_reaches_ytdlp(monkeypatch, tmp_path, link):
    calls = stub(monkeypatch, fx=ExtractError("down"), gdl=ExtractError("down"), ytdl=make_post(link, "yt-dlp"))
    ctx = ExtractContext(client=None, ig_cookies=None, x_cookies=None, proxy="socks5h://127.0.0.1:1080")
    assert (await extract(link, ctx, tmp_path)).source == "yt-dlp"
    assert ("proxy", "socks5h://127.0.0.1:1080") in calls
