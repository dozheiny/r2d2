import pytest

from r2d2.errors import TooLarge
from r2d2.media import (
    THUMB_MAX_BYTES,
    TG_FILE_LIMIT,
    TG_PHOTO_LIMIT,
    faststart,
    make_thumbnail,
    prepare,
    probe,
    shrink_bitrate,
    shrink_to_fit,
)
from r2d2.models import LocalMedia, MediaKind


def test_limits():
    assert (TG_FILE_LIMIT, TG_PHOTO_LIMIT, THUMB_MAX_BYTES) == (52_428_800, 10_485_760, 204_800)


async def test_probe(sample_video):
    info = await probe(sample_video)
    assert (info.width, info.height) == (640, 360) and abs(info.duration - 2.0) < 0.1


async def test_thumbnail(sample_video, tmp_path):
    t = await make_thumbnail(sample_video, tmp_path / "t.jpg", 2.0)
    assert t and t.stat().st_size <= THUMB_MAX_BYTES
    info = await probe(t)
    assert info.width <= 320 and info.height <= 320


async def test_thumbnail_failure_returns_none(tmp_path):
    bogus = tmp_path / "bogus.mp4"
    bogus.write_bytes(b"not a video")
    assert await make_thumbnail(bogus, tmp_path / "t.jpg", 2.0) is None


async def test_faststart_moves_moov_first(sample_video):
    original = sample_video.read_bytes()
    assert original.index(b"moov") > original.index(b"mdat")
    data = (await faststart(sample_video)).read_bytes()
    assert data.index(b"moov") < data.index(b"mdat")


def test_shrink_bitrate():
    assert shrink_bitrate(60) == int(52_428_800 * 47 / 50 * 8 / 60 - 128_000)
    assert shrink_bitrate(3600) is None and shrink_bitrate(0) is None


async def test_shrink_to_fit(sample_video):
    out = await shrink_to_fit(sample_video, 2.0, limit=2_000_000)
    assert out.stat().st_size <= 2_000_000 and out != sample_video
    with pytest.raises(TooLarge):
        await shrink_to_fit(sample_video, 2.0, limit=50_000)


async def test_prepare_video(sample_video, tmp_path):
    [m] = await prepare([LocalMedia(MediaKind.VIDEO, sample_video, from_ytdlp=True)], tmp_path)
    assert (m.width, m.height) == (640, 360) and abs(m.duration - 2.0) < 0.1
    assert m.thumbnail is not None and m.thumbnail.exists()
    assert m.path.name == "sample.fs.mp4"


async def test_prepare_cdn_video_not_remuxed(sample_video, tmp_path):
    [m] = await prepare([LocalMedia(MediaKind.GIF, sample_video)], tmp_path)
    assert m.path == sample_video and m.kind is MediaKind.GIF


@pytest.mark.parametrize(
    "w,h,size,doc",
    [
        (1080, 1350, 1000, False),
        (9000, 2000, 1000, True),
        (100, 2100, 1000, True),
        (1080, 1080, 11 * 1024 * 1024, True),
    ],
)
async def test_prepare_photo_rules(tmp_path, w, h, size, doc):
    p = tmp_path / "p.jpg"
    p.write_bytes(b"\0" * size)
    [m] = await prepare([LocalMedia(MediaKind.PHOTO, p, width=w, height=h)], tmp_path)
    assert m.as_document is doc


async def test_prepare_photo_probes_missing_dimensions(sample_video, tmp_path):
    jpg = await make_thumbnail(sample_video, tmp_path / "photo.jpg", 2.0)
    [m] = await prepare([LocalMedia(MediaKind.PHOTO, jpg)], tmp_path)
    assert m.width and m.height and m.as_document is False


async def test_prepare_drops_oversized_document(tmp_path):
    p = tmp_path / "huge.jpg"
    with p.open("wb") as fh:
        fh.truncate(TG_FILE_LIMIT + 1)
    assert await prepare([LocalMedia(MediaKind.PHOTO, p, width=100, height=100)], tmp_path) == []


async def test_prepare_keeps_order(sample_video, tmp_path):
    p = tmp_path / "p.jpg"
    p.write_bytes(b"\0" * 10)
    media = await prepare(
        [LocalMedia(MediaKind.PHOTO, p, width=10, height=10), LocalMedia(MediaKind.VIDEO, sample_video)], tmp_path
    )
    assert [m.kind for m in media] == [MediaKind.PHOTO, MediaKind.VIDEO]
