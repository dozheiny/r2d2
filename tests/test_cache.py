from pathlib import Path

import pytest

from r2d2.cache import FileCache, ops_from_json, ops_to_json
from r2d2.sender import OutMedia, SendOp

OPS = [
    SendOp("media_group", [OutMedia("photo", "fid-1"), OutMedia("video", "fid-2", 1280, 720, 4)], caption="cap"),
    SendOp("message", text="more"),
]


def test_json_round_trip():
    assert ops_from_json(ops_to_json(OPS)) == OPS


async def test_round_trip_and_persistence(tmp_path):
    db = tmp_path / "d" / "cache.sqlite3"
    await FileCache(db).put("x:1", OPS)
    assert await FileCache(db).get("x:1") == OPS


async def test_put_overwrites(tmp_path):
    c = FileCache(tmp_path / "c.sqlite3")
    await c.put("x:1", OPS)
    await c.put("x:1", OPS[:1])
    assert await c.get("x:1") == OPS[:1]


async def test_missing_and_delete(tmp_path):
    c = FileCache(tmp_path / "c.sqlite3")
    await c.put("x:1", OPS)
    await c.delete("x:1")
    assert await c.get("x:1") is None and await c.get("nope") is None


def test_rejects_paths():
    with pytest.raises(ValueError):
        ops_to_json([SendOp("photo", [OutMedia("photo", Path("a.jpg"))])])
