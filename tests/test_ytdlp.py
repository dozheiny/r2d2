from pathlib import Path

import pytest
from conftest import load_fixture

from r2d2.errors import ExtractError, LoginRequired, NoMedia, NotFound
from r2d2.extractors.ytdlp import YTDLP_FORMAT, fetch_ytdlp, post_from_info, ytdlp_error, ytdlp_options
from r2d2.models import Link, MediaKind, Site


def test_reel():
    p = post_from_info(
        load_fixture("ytdlp_ig_reel.json"),
        Link(Site.INSTAGRAM, "Chunk8-jurw", "https://www.instagram.com/p/Chunk8-jurw/"),
    )
    assert [(i.kind, i.local_path, i.width, i.height, i.url) for i in p.items] == [
        (MediaKind.VIDEO, Path("/JOB/1.mp4"), 720, 1280, None)
    ]
    assert (p.author_handle, p.author_name) == ("instagram", "Instagram")
    assert p.text.startswith("“Gingerton”") and p.url == "https://www.instagram.com/reel/Chunk8-jurw/"
    assert p.source == "yt-dlp"


def test_playlist():
    p = post_from_info(load_fixture("ytdlp_x_multi.json"), Link(Site.X, "1577719286659006464", "u"))
    assert [i.local_path.name for i in p.items] == ["1.mp4", "2.mp4", "3.mp4", "4.mp4"]
    assert [i.duration for i in p.items] == [4.266, 2.1, 4.766, 3.7]
    assert (p.text, p.author_handle, p.author_name) == ("Test https://t.co/Y3KEZD7Dad", "UltimaShadowX", "Ultima")


def test_playlist_text_falls_back_to_first_entry():
    info = load_fixture("ytdlp_x_multi.json")
    info["entries"][0]["description"] = info.pop("description")
    assert post_from_info(info, Link(Site.X, "1", "u")).text == "Test https://t.co/Y3KEZD7Dad"


def test_entries_without_download_are_skipped():
    info = load_fixture("ytdlp_x_multi.json")
    del info["entries"][1]["requested_downloads"]
    info["entries"].append(None)
    assert len(post_from_info(info, Link(Site.X, "1", "u")).items) == 3


@pytest.mark.parametrize(
    "msg,cls",
    [
        ("ERROR: [Instagram] BsOGulcndj-: There is no video in this post", NoMedia),
        ("ERROR: [twitter] 440322224407314432: No video could be found in this tweet", NoMedia),
        (
            "ERROR: [Instagram] x: Requested content is not available, rate-limit reached or login required",
            LoginRequired,
        ),
        ("ERROR: HTTP Error 404: Not Found", NotFound),
        ("ERROR: something odd", ExtractError),
    ],
)
def test_error_mapping(msg, cls):
    assert isinstance(ytdlp_error(Exception(msg)), cls)


def test_options(tmp_path):
    o = ytdlp_options(tmp_path, None)
    assert o["format"] == YTDLP_FORMAT and o["merge_output_format"] == "mp4" and "cookiefile" not in o
    assert o["outtmpl"] == str(tmp_path / "ytdlp_%(autonumber)s.%(ext)s")
    assert o["playlist_items"] == "1:10" and o["quiet"] is True
    assert ytdlp_options(tmp_path, Path("/c.txt"))["cookiefile"] == "/c.txt"


async def test_fetch_maps_download_error(monkeypatch, tmp_path):
    from r2d2.extractors import ytdlp as mod

    class FakeYDL:
        def __init__(self, opts):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def extract_info(self, url, download):
            raise Exception("ERROR: [twitter] 1: No video could be found in this tweet")

    monkeypatch.setattr(mod, "YoutubeDL", FakeYDL)
    with pytest.raises(NoMedia):
        await fetch_ytdlp(Link(Site.X, "1", "https://x.com/i/status/1"), tmp_path, None)


def test_options_route_messages_to_logging(tmp_path, caplog):
    import logging

    caplog.set_level(logging.DEBUG, logger="yt_dlp")
    logger = ytdlp_options(tmp_path, None)["logger"]
    logger.error("ERROR: [Instagram] x: There is no video in this post")
    logger.warning("slow")
    logger.debug("noise")
    assert [(r.name, r.levelname) for r in caplog.records] == [
        ("yt_dlp", "DEBUG"), ("yt_dlp", "DEBUG"), ("yt_dlp", "DEBUG")
    ]


async def test_readonly_cookie_file_is_not_written(monkeypatch, tmp_path):
    """yt-dlp saves its cookie jar on exit; the owner's (read-only, shared) file must stay untouched."""
    from yt_dlp import YoutubeDL

    cookie_dir = tmp_path / "cookies"
    cookie_dir.mkdir()
    cookies = cookie_dir / "instagram.txt"
    original = "# Netscape HTTP Cookie File\n"
    cookies.write_text(original)
    cookies.chmod(0o444)
    cookie_dir.chmod(0o555)
    workdir = tmp_path / "job"
    workdir.mkdir()

    monkeypatch.setattr(YoutubeDL, "extract_info", lambda self, url, download: load_fixture("ytdlp_ig_reel.json"))
    try:
        post = await fetch_ytdlp(Link(Site.INSTAGRAM, "Chunk8-jurw", "https://www.instagram.com/p/Chunk8-jurw/"), workdir, cookies)
    finally:
        cookie_dir.chmod(0o755)
    assert len(post.items) == 1
    assert cookies.read_text() == original


def test_options_include_proxy(tmp_path):
    assert ytdlp_options(tmp_path, None, "socks5h://127.0.0.1:1080")["proxy"] == "socks5h://127.0.0.1:1080"
    assert "proxy" not in ytdlp_options(tmp_path, None)


def test_ytdlp_goes_through_socks_proxy(socks_proxy, tmp_path):
    from yt_dlp import YoutubeDL

    with YoutubeDL(ytdlp_options(tmp_path, None, socks_proxy.url())) as ydl:
        assert ydl.urlopen("http://yt.example/").read() == b"ok"
    assert socks_proxy.seen == [("yt.example", 80)]


async def test_fetch_passes_proxy(monkeypatch, tmp_path):
    from yt_dlp import YoutubeDL

    seen = []

    def fake_extract(self, url, download):
        seen.append(self.params.get("proxy"))
        return load_fixture("ytdlp_ig_reel.json")

    monkeypatch.setattr(YoutubeDL, "extract_info", fake_extract)
    link = Link(Site.INSTAGRAM, "Chunk8-jurw", "https://www.instagram.com/p/Chunk8-jurw/")
    await fetch_ytdlp(link, tmp_path, None, proxy="socks5h://127.0.0.1:1080")
    assert seen == ["socks5h://127.0.0.1:1080"]
