import pytest
from conftest import load_fixture
from gallery_dl import config as gdl_config
from gallery_dl import exception

from r2d2.errors import ExtractError, LoginRequired, NotFound
from r2d2.extractors.gallerydl import configure_gallerydl, fetch_gallerydl, gallerydl_error, parse_gallerydl
from r2d2.models import Link, MediaKind, Site

IG_LINK = Link(Site.INSTAGRAM, "DAbCdEfGhIj", "https://www.instagram.com/p/DAbCdEfGhIj/")


def test_instagram_carousel():
    p = parse_gallerydl(load_fixture("gdl_ig_carousel.json"), IG_LINK)
    assert [i.kind for i in p.items] == [MediaKind.PHOTO, MediaKind.VIDEO, MediaKind.PHOTO]
    assert p.items[1].url == "https://scontent.cdninstagram.com/o1/v/t16/2.mp4"
    assert (p.items[1].width, p.items[1].height) == (720, 1280)
    assert (p.author_handle, p.author_name) == ("some.user", "Some User")
    assert p.text.startswith("Day at the beach 🌊") and p.url == "https://www.instagram.com/p/DAbCdEfGhIj/"
    assert p.source == "gallery-dl"


def test_twitter_fallback_photo():
    p = parse_gallerydl(
        load_fixture("gdl_x_photo.json"),
        Link(Site.X, "440322224407314432", "https://x.com/i/status/440322224407314432"),
    )
    assert [(i.kind, i.url) for i in p.items] == [
        (MediaKind.PHOTO, "https://pbs.twimg.com/media/BhxWutnCEAAtEQ6?format=jpg&name=orig")
    ]
    assert (p.author_handle, p.author_name, p.text) == ("TheEllenShow", "The Ellen Show", "")
    assert p.url == "https://x.com/TheEllenShow/status/440322224407314432"


def test_twitter_gif_type():
    msgs = load_fixture("gdl_x_photo.json")
    msgs[1][2] = {**msgs[1][2], "type": "animated_gif", "extension": "mp4"}
    p = parse_gallerydl(msgs, Link(Site.X, "1", "https://x.com/i/status/1"))
    assert [i.kind for i in p.items] == [MediaKind.GIF]


def test_audio_and_ytdl_items_skipped():
    msgs = load_fixture("gdl_ig_carousel.json")
    msgs.append([3, "https://cdn/x.m4a", {**msgs[1][2], "extension": "m4a", "video_url": None}])
    msgs.append([3, "ytdl:https://www.instagram.com/p/DAbCdEfGhIj/2.mp4", {**msgs[2][2]}])
    assert len(parse_gallerydl(msgs, IG_LINK).items) == 3


def test_no_messages_gives_empty_post():
    p = parse_gallerydl([], IG_LINK)
    assert (p.items, p.text, p.url) == ([], "", IG_LINK.url)


def test_error_mapping():
    msg = load_fixture("gdl_ig_401.json")[0][1]["message"]
    assert isinstance(gallerydl_error(exception.HttpError(msg)), LoginRequired)
    assert isinstance(gallerydl_error(exception.HttpError("'403 Forbidden' for 'x'")), LoginRequired)
    assert isinstance(gallerydl_error(exception.AuthRequired()), LoginRequired)
    assert isinstance(gallerydl_error(exception.AuthenticationError()), LoginRequired)
    assert isinstance(gallerydl_error(exception.NotFoundError("post")), NotFound)
    assert isinstance(gallerydl_error(exception.HttpError("'404 Not Found' for 'x'")), NotFound)
    assert isinstance(gallerydl_error(exception.HttpError("'500 Server Error' for 'x'")), ExtractError)
    assert isinstance(gallerydl_error(RuntimeError("boom")), ExtractError)


def test_configure_sets_merged_videos_and_cookies(tmp_path):
    cookies = tmp_path / "ig.txt"
    configure_gallerydl(cookies, None)
    assert gdl_config.get(("extractor", "instagram"), "videos") == "merged"
    assert gdl_config.get(("extractor", "instagram"), "cookies") == str(cookies)


async def test_fetch_raises_mapped_error(monkeypatch):
    from r2d2.extractors import gallerydl as mod

    monkeypatch.setattr(mod, "run_gallerydl", lambda url: ([], exception.HttpError("'401 Unauthorized' for 'x'")))
    with pytest.raises(LoginRequired):
        await fetch_gallerydl(IG_LINK)


async def test_fetch_parses_messages(monkeypatch):
    from r2d2.extractors import gallerydl as mod

    monkeypatch.setattr(mod, "run_gallerydl", lambda url: (load_fixture("gdl_ig_carousel.json"), None))
    assert len((await fetch_gallerydl(IG_LINK)).items) == 3


def test_run_gallerydl_unsupported_url_returns_exception():
    from r2d2.extractors.gallerydl import run_gallerydl

    data, exc = run_gallerydl("https://example.invalid/nothing")
    assert data == [] and exc is not None


@pytest.mark.parametrize(
    "message",
    [
        "HTTP redirect to login page (https://www.instagram.com/accounts/login/?next=/p/x/)",
        "HTTP redirect to challenge page (https://www.instagram.com/challenge/)",
    ],
)
def test_login_redirect_is_login_required(message):
    assert isinstance(gallerydl_error(exception.AbortExtraction(message)), LoginRequired)


def test_other_abort_is_generic():
    assert isinstance(gallerydl_error(exception.AbortExtraction("'Unavailable'")), ExtractError)


def test_configure_bounds_waiting(tmp_path):
    configure_gallerydl(None, None)
    # Instagram's default pacing is 6-12 s between requests and 4 x 60 s on HTTP 429;
    # a group chat bot must answer in seconds, so wait less and give up sooner.
    assert gdl_config.get(("extractor", "instagram"), "sleep-request") == "2.0-4.0"
    assert gdl_config.get(("extractor",), "sleep-429") == 10
    assert gdl_config.get(("extractor",), "retries") == 1


def test_configure_sets_and_clears_proxy():
    configure_gallerydl(None, None, "socks5h://127.0.0.1:1080")
    assert gdl_config.get(("extractor",), "proxy") == "socks5h://127.0.0.1:1080"
    configure_gallerydl(None, None)
    assert gdl_config.get(("extractor",), "proxy") is None


def test_gallerydl_requests_go_through_socks_proxy(socks_proxy):
    from gallery_dl import extractor

    configure_gallerydl(None, None, socks_proxy.url())
    try:
        ex = extractor.find("https://www.instagram.com/p/DAbCdEfGhIj/")
        ex.initialize()
        assert ex.request("http://ig.example/", retries=0).text == "ok"
    finally:
        configure_gallerydl(None, None)
    assert socks_proxy.seen == [("ig.example", 80)]
