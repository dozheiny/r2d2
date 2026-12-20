import httpx
import pytest
from conftest import load_fixture

from r2d2.download import BROWSER_UA, download_items, make_client
from r2d2.errors import ExtractError, NotFound
from r2d2.extractors.twitter import parse_fxtwitter
from r2d2.extractors.ytdlp import post_from_info
from r2d2.models import Link, MediaItem, MediaKind, Post, Site

X_LINK = Link(Site.X, "1577855540407197696", "https://x.com/i/status/1577855540407197696")


def mock_client(handler):
    return httpx.AsyncClient(transport=httpx.MockTransport(handler), headers={"User-Agent": BROWSER_UA})


async def test_downloads_in_order_with_variant(tmp_path):
    requested = []

    def handler(req):
        requested.append(str(req.url))
        body = b"vid-2" if req.url.path.endswith(".mp4") else b"img-1"
        return httpx.Response(200, content=body)

    post = parse_fxtwitter(load_fixture("fx_mixed.json"), X_LINK)
    async with mock_client(handler) as client:
        media = await download_items(client, post, tmp_path)

    assert [m.path for m in media] == [tmp_path / "01.jpg", tmp_path / "02.mp4"]
    assert [m.path.read_bytes() for m in media] == [b"img-1", b"vid-2"]
    assert [m.kind for m in media] == [MediaKind.PHOTO, MediaKind.VIDEO]
    assert any(u.endswith("/vid/720x900/Dn3XhZkvCK_gMg0d.mp4?tag=12") for u in requested)
    assert (media[1].width, media[1].height, media[1].duration) == (720, 900, 30.03)
    assert not media[0].from_ytdlp


async def test_photo_extension_follows_url(tmp_path):
    post = Post(X_LINK, "u", None, None, "", [MediaItem(MediaKind.PHOTO, "https://cdn.example/a/b.webp?x=1")], "t")
    async with mock_client(lambda req: httpx.Response(200, content=b"w")) as client:
        [m] = await download_items(client, post, tmp_path)
    assert m.path == tmp_path / "01.webp"


async def test_local_items_pass_through(tmp_path):
    post = post_from_info(load_fixture("ytdlp_x_multi.json"), X_LINK)
    requested = []

    def handler(req):
        requested.append(req)
        return httpx.Response(200)

    async with mock_client(handler) as client:
        media = await download_items(client, post, tmp_path)
    assert len(media) == 4 and all(m.from_ytdlp for m in media) and requested == []
    assert media[0].path.name == "1.mp4" and media[0].duration == 4.266


async def test_cdn_404_is_not_found(tmp_path):
    post = parse_fxtwitter(load_fixture("fx_photo.json"), X_LINK)
    async with mock_client(lambda req: httpx.Response(404)) as client:
        with pytest.raises(NotFound):
            await download_items(client, post, tmp_path)


async def test_cdn_error_is_extract_error(tmp_path):
    post = parse_fxtwitter(load_fixture("fx_photo.json"), X_LINK)

    def handler(req):
        raise httpx.ConnectError("boom")

    async with mock_client(handler) as client:
        with pytest.raises(ExtractError):
            await download_items(client, post, tmp_path)


async def test_make_client_defaults():
    async with make_client() as client:
        assert client.headers["user-agent"] == BROWSER_UA
        assert client.follow_redirects is True


async def test_make_client_accepts_socks_proxy_env(monkeypatch):
    for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ALL_PROXY", "socks5://127.0.0.1:1080")
    async with make_client() as client:
        assert client.follow_redirects is True


async def test_client_goes_through_socks_proxy(socks_proxy):
    async with make_client(socks_proxy.url()) as client:
        response = await client.get("http://media.example/a.jpg")
    assert response.text == "ok"
    assert socks_proxy.seen == [("media.example", 80)]  # name resolved by the proxy (socks5h)
