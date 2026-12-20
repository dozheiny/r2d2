import httpx
import pytest
from conftest import load_fixture

from r2d2.errors import ExtractError, NotFound
from r2d2.extractors.twitter import fetch_fxtwitter, parse_fxtwitter, select_variant
from r2d2.models import Link, MediaItem, MediaKind, Site, Variant


def LINK(i):
    return Link(Site.X, i, f"https://x.com/i/status/{i}")


def test_photo():
    p = parse_fxtwitter(load_fixture("fx_photo.json"), LINK("440322224407314432"))
    assert p.text == "If only Bradley's arm was longer. Best photo ever. #oscars"
    assert (p.author_name, p.author_handle) == ("The Ellen Show", "TheEllenShow")
    assert p.url == "https://x.com/TheEllenShow/status/440322224407314432"
    assert p.source == "fxtwitter"
    assert [(i.kind, i.url, i.width, i.height) for i in p.items] == [
        (MediaKind.PHOTO, "https://pbs.twimg.com/media/BhxWutnCEAAtEQ6.jpg?name=orig", 1920, 1080)
    ]


def test_photo_without_name_param_gets_orig():
    data = load_fixture("fx_photo.json")
    data["tweet"]["media"]["all"][0]["url"] = "https://pbs.twimg.com/media/BhxWutnCEAAtEQ6.jpg"
    p = parse_fxtwitter(data, LINK("440322224407314432"))
    assert p.items[0].url == "https://pbs.twimg.com/media/BhxWutnCEAAtEQ6.jpg?name=orig"


def test_mixed_and_variant_choice():
    p = parse_fxtwitter(load_fixture("fx_mixed.json"), LINK("1577855540407197696"))
    assert [i.kind for i in p.items] == [MediaKind.PHOTO, MediaKind.VIDEO]
    v = p.items[1]
    assert [x.bitrate for x in v.variants] == [632000, 950000, 2176000] and v.duration == 30.03
    assert (v.width, v.height) == (720, 900)
    assert select_variant(v).endswith("/vid/720x900/Dn3XhZkvCK_gMg0d.mp4?tag=12")


def test_gif_and_multi():
    g = parse_fxtwitter(load_fixture("fx_gif.json"), LINK("1575199173472927762"))
    assert [(i.kind, i.duration) for i in g.items] == [(MediaKind.GIF, None)]
    assert g.items[0].url == "https://video.twimg.com/tweet_video/Fdw7SzOXwAQQ-fA.mp4"
    m = parse_fxtwitter(load_fixture("fx_multi_video.json"), LINK("1577719286659006464"))
    assert m.text == "Test" and [i.kind for i in m.items] == [MediaKind.VIDEO] * 4


def test_no_media_and_not_found():
    assert parse_fxtwitter(load_fixture("fx_no_media.json"), LINK("665052190608723968")).items == []
    with pytest.raises(NotFound):
        parse_fxtwitter(load_fixture("fx_not_found.json"), LINK("1"))


@pytest.mark.parametrize("duration,expected", [(300, 950000), (600, 632000), (None, 2176000)])
def test_select_variant_budget(duration, expected):
    item = MediaItem(
        MediaKind.VIDEO,
        "u",
        duration=duration,
        variants=[Variant(f"v{b}", b) for b in (632000, 950000, 2176000)],
    )
    assert select_variant(item) == f"v{expected}"


def test_select_variant_without_variants_uses_url():
    assert select_variant(MediaItem(MediaKind.GIF, "https://video.twimg.com/g.mp4")) == "https://video.twimg.com/g.mp4"


async def test_fetch_maps_http_errors():
    def handler(req):
        assert req.headers["user-agent"] == "r2d2-telegram-bot"
        return httpx.Response(404 if req.url.path.endswith("/1") else 500, json={"code": 404})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
        with pytest.raises(NotFound):
            await fetch_fxtwitter(c, LINK("1"))
        with pytest.raises(ExtractError):
            await fetch_fxtwitter(c, LINK("2"))


async def test_fetch_parses_success_and_bad_json():
    def handler(req):
        if req.url.path == "/status/440322224407314432":
            return httpx.Response(200, json=load_fixture("fx_photo.json"))
        return httpx.Response(200, text="<html>not json</html>")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as c:
        p = await fetch_fxtwitter(c, LINK("440322224407314432"))
        assert p.author_handle == "TheEllenShow"
        with pytest.raises(ExtractError):
            await fetch_fxtwitter(c, LINK("3"))
